"""Plans mark overlapping opportunities; only confirmed rules leave them out."""

import json
from types import SimpleNamespace

import pytest
from student_workspace import context
from student_workspace.applications import start_application
from student_workspace.changes import confirm, propose, undo
from student_workspace.state import WorkspaceStateError
from student_workspace.tools import register_tool

from opportunity_discovery import availability, screening_worker
from opportunity_discovery.availability import load_availability, opportunity_windows, term_windows
from opportunity_discovery.constraints import compact_review_batch
from opportunity_discovery.discovery import list_curated_home, list_explore
from opportunity_discovery.review import apply_workspace_review
from opportunity_discovery.screening import list_personal_feed, screen_collection, set_screening_profile
from tests.section import section
from tests.test_discovery import PROMOTED, RESEARCH, UNREVIEWED, add_review_queue
from tests.test_review import make_generation, make_workspace, materialize_review
from tests.test_screening import PROFILE, lead, setup


def plan(status="tentative", term="Fall 2032", start=None, end=None, title="Semester abroad"):
    return {
        "id": f"plan/{title.lower().replace(' ', '-')}",
        "title": title,
        "kind": "plan",
        "status": status,
        "summary": term or f"{start} to {end}",
        "path": "knowledge/demo/plans.json",
        "details": {"term": term, "start": start, "end": end},
    }


def connect(root, tmp_path, monkeypatch, *plans, records=None):
    """Register this tool and a tool that publishes plans."""
    for name, owned in (
        ("opportunity-discovery", [".student-workspace/opportunity-discovery/"]),
        ("planner", ["knowledge/demo/"]),
    ):
        folder = tmp_path / "packages" / name
        folder.mkdir(parents=True, exist_ok=True)
        monkeypatch.setenv("STUDENT_WORKSPACE_PACKAGES", str(folder.parent))
        manifest = {
            "schema_version": "1.0",
            "name": name,
            "display_name": name,
            "package": "opportunity-discovery",
            "owned_paths": owned,
        }
        (folder / "student-workspace-tool.json").write_text(json.dumps(manifest), encoding="utf-8")
        register_tool(root, name, run_setup=False)
    planner = SimpleNamespace(
        INTERFACE_VERSION=1, records=records or (lambda _root: {"records": list(plans), "superseded": []})
    )
    points = [
        SimpleNamespace(name="opportunity-discovery", load=lambda: availability),
        SimpleNamespace(name="planner", load=lambda: planner),
    ]
    monkeypatch.setattr(context, "_entry_points", lambda: points)
    # The faked planner exists only in this process, so screening runs here instead of in its worker.
    monkeypatch.setattr(
        screening_worker,
        "run",
        lambda operation, root, **options: screening_worker._compute(operation, str(root), options),
    )


def exclude(root, **overrides):
    payload = {
        "id": "fall-2032",
        "title": "No Fall 2032 roles",
        "term": "Fall 2032",
        "statement": "Stop recommending fall roles, I won't be here.",
        **overrides,
    }
    return propose(root, "opportunity-discovery", "exclude-window", payload)


FALL = lead(1, title="Physics Internship, Fall 2032")
SUMMER = lead(2, title="Physics Internship, Summer 2032")
UNDATED = lead(3)
EITHER = lead(4, title="Physics Internship (Summer 2032 or Fall 2032)")


def feed(root, manifest, **kwargs):
    return list_personal_feed(root, manifest, uncapped=True, **kwargs)


def titles(page):
    return {item["title"] for item in page["items"]}


@pytest.mark.parametrize("status", ["tentative", "committed"])
def test_a_plan_marks_overlaps_and_hides_nothing(tmp_path, monkeypatch, status):
    root, manifest = setup(tmp_path, [FALL, SUMMER, UNDATED, EITHER])
    before = feed(root, manifest)
    connect(root, tmp_path, monkeypatch, plan(status))
    after = feed(root, manifest)
    assert [item["opportunity_id"] for item in after["items"]] == [
        item["opportunity_id"] for item in before["items"]
    ]
    marked = {item["title"]: item["plan_overlaps"] for item in after["items"]}
    assert marked[FALL["title"]] == [
        {
            "plan_id": "planner/plan/semester-abroad",
            "title": "Semester abroad",
            "status": status,
            "plan_dates": "Fall 2032",
            "opportunity_dates": "Fall 2032",
            "certain": False,
        }
    ]
    assert marked[EITHER["title"]] and not marked[SUMMER["title"]] and not marked[UNDATED["title"]]
    assert (after["overlapping_plans"], after["excluded_by_rules"]) == (2, 0)
    assert after["coverage"] == before["coverage"]


def test_a_cancelled_plan_marks_nothing(tmp_path, monkeypatch):
    root, manifest = setup(tmp_path, [FALL])
    connect(root, tmp_path, monkeypatch, plan("cancelled"))
    assert feed(root, manifest)["overlapping_plans"] == 0


def test_a_plan_does_not_discard_saved_screening(tmp_path, monkeypatch):
    root, manifest = setup(tmp_path, [FALL, SUMMER])
    screen_collection(root, manifest)
    connect(root, tmp_path, monkeypatch, plan())
    confirm(root, exclude(root)["change_id"], reply="yes")
    assert feed(root, manifest)["coverage"]["unsaved_screening"] == 0
    assert screen_collection(root, manifest)["carried_forward"] == 2


def test_an_exclusion_waits_for_confirmation_even_with_autosave_on(tmp_path, monkeypatch):
    from student_workspace.changes import set_autosave

    root, manifest = setup(tmp_path, [FALL, SUMMER, UNDATED, EITHER])
    connect(root, tmp_path, monkeypatch)
    set_autosave(root, True)
    change = exclude(root)
    assert change["status"] == "proposed" and change["consequential"]
    assert "Fall 2032 (2032-08-25 to 2032-12-31)" in change["summary"]
    assert FALL["title"] in titles(feed(root, manifest))

    confirm(root, change["change_id"], reply="Yes")
    page = feed(root, manifest)
    # Other dates, unknown dates and roles that also offer another term stay.
    assert titles(page) == {SUMMER["title"], UNDATED["title"], EITHER["title"]}
    assert page["excluded_by_rules"] == 1

    undo(root, change["change_id"])
    assert FALL["title"] in titles(feed(root, manifest))


def test_removing_a_rule_is_confirmed_too(tmp_path, monkeypatch):
    root, manifest = setup(tmp_path, [FALL])
    connect(root, tmp_path, monkeypatch)
    confirm(root, exclude(root)["change_id"], reply="yes")
    change = propose(root, "opportunity-discovery", "remove-exclusion", {"id": "fall-2032"})
    assert change["status"] == "proposed" and titles(feed(root, manifest)) == set()
    confirm(root, change["change_id"], reply="yes")
    assert titles(feed(root, manifest)) == {FALL["title"]}
    with pytest.raises(WorkspaceStateError, match="saved rule"):
        propose(root, "opportunity-discovery", "remove-exclusion", {"id": "fall-2032"})


def test_excluded_leads_leave_review_but_stay_recoverable(tmp_path, monkeypatch):
    root, manifest = setup(tmp_path, [FALL, SUMMER])
    set_screening_profile(root, {**PROFILE, "term_time_work": True})
    connect(root, tmp_path, monkeypatch)
    assert titles(feed(root, manifest, review_only=True)) == {FALL["title"], SUMMER["title"]}
    assert feed(root, manifest)["coverage"]["selected_for_review"] == 2
    confirm(root, exclude(root)["change_id"], reply="yes")
    assert feed(root, manifest)["coverage"]["selected_for_review"] == 1
    assert titles(feed(root, manifest, review_only=True)) == {SUMMER["title"]}
    assert titles(feed(root, manifest, state_filter="worth-investigating")) == {SUMMER["title"]}
    for kept in (
        feed(root, manifest, state_filter="all"),
        feed(root, manifest, review_action="excluded-window"),
    ):
        item = next(item for item in kept["items"] if item["title"] == FALL["title"])
        assert item["excluded_by"] == {"rule_id": "fall-2032", "title": "No Fall 2032 roles"}
        assert item["review_selection"]["action"] == "excluded-window"
    compact = compact_review_batch(feed(root, manifest, state_filter="all"))
    assert {item["excluded_by"] is not None for item in compact["items"]} == {True, False}


def test_a_rule_covers_only_its_opportunity_types(tmp_path, monkeypatch):
    event = lead(5, title="Physics Conference, Fall 2032", engagement_type="event")
    root, manifest = setup(tmp_path, [FALL, event])
    connect(root, tmp_path, monkeypatch)
    confirm(root, exclude(root)["change_id"], reply="yes")
    assert event["title"] in titles(feed(root, manifest, state_filter="all"))
    assert feed(root, manifest)["excluded_by_rules"] == 1
    confirm(root, exclude(root, engagement_types=["event"])["change_id"], reply="yes")
    assert FALL["title"] in titles(feed(root, manifest))


@pytest.mark.parametrize(
    ("overrides", "hidden"),
    [
        ({"title": "Physics Intern - Fall 2032"}, True),
        ({"title": "2032 Autumn Physics Internship"}, True),
        (
            {"title": "Physics Workshop", "event_start_date": "2032-10-02", "event_end_date": "2032-10-02"},
            True,
        ),
        ({"title": "Physics Internship", "event_start_date": "2032-10-02"}, False),
        ({"title": "Physics Co-op (Summer/Fall 2032)"}, False),
        ({"title": "Physics Intern - Spring/Summer/Fall 2032"}, False),
        ({"title": "Physics Co-op - Summer & Fall 2032"}, False),
        ({"title": "Physics Co-op, Fall 2032 or Spring"}, False),
        ({"title": "Physics Co-op, Fall 2032 - Spring 2033"}, False),
        # A season the collector inferred, and terms that date something else.
        ({"title": "Physics Internship", "season": "fall-2032"}, False),
        ({"title": "Physics Research Program 2032, Deadline: November 1", "season": "fall-2032"}, False),
        ({"title": "Physics Internship (apply by Fall 2032)"}, False),
        ({"title": "Career Scholars Co-op, Incoming Freshmen (Fall 2032)"}, False),
        ({"title": "Physics Internship for Fall 2032 graduates"}, False),
    ],
)
def test_only_firm_dates_leave_a_role_out_and_every_overlap_is_marked(
    tmp_path, monkeypatch, overrides, hidden
):
    root, _manifest = setup(tmp_path, [FALL])
    connect(root, tmp_path, monkeypatch, plan())
    confirm(root, exclude(root)["change_id"], reply="yes")
    fit = load_availability(root).apply(lead(**overrides))
    assert fit["plan_overlaps"] and bool(fit["excluded_by"]) is hidden


def test_a_rule_can_use_exact_dates(tmp_path, monkeypatch):
    inside = lead(6, title="Physics Workshop", event_start_date="2032-10-02", event_end_date="2032-10-03")
    outside = lead(7, title="Physics Camp", event_start_date="2032-11-02")
    root, manifest = setup(tmp_path, [inside, outside])
    connect(root, tmp_path, monkeypatch, plan(term=None, start="2032-10-03", end="2032-10-20"))
    page = feed(root, manifest)
    overlaps = {item["title"]: item["plan_overlaps"] for item in page["items"]}
    assert overlaps["Physics Workshop"][0]["certain"] is True and overlaps["Physics Camp"] == []
    rule = exclude(root, term=None, start="2032-10-01", end="2032-10-31")
    confirm(root, rule["change_id"], reply="yes")
    assert titles(feed(root, manifest)) == {"Physics Camp"}


@pytest.mark.parametrize(
    ("role", "window"),
    [
        (
            {"event_start_date": "2032-06-01", "event_end_date": "2033-06-30"},
            {"term": None, "start": "2032-09-01", "end": "2032-09-05"},
        ),
        (
            {"event_start_date": "2032-05-01", "event_end_date": "2032-09-30"},
            {"term": "Fall 2032"},
        ),
        ({"title": "Physics Internship, Spring 2032"}, {"term": "Winter 2032"}),
        (
            {"title": "Physics Internship, Fall 2032"},
            {"term": None, "start": "2032-10-01", "end": "2032-10-01"},
        ),
        (
            {"event_start_date": "2032-10-01"},
            {"term": None, "start": "2032-10-01", "end": "2032-10-01"},
        ),
    ],
)
def test_overlap_without_containment_marks_the_role_but_keeps_it(tmp_path, monkeypatch, role, window):
    candidate = lead(**role)
    root, manifest = setup(tmp_path, [candidate])
    connect(root, tmp_path, monkeypatch, plan(**window))
    confirm(root, exclude(root, **window)["change_id"], reply="yes")
    page = feed(root, manifest)
    assert page["excluded_by_rules"] == 0
    assert titles(page) == {candidate["title"]}
    assert page["items"][0]["plan_overlaps"]
    if role.get("event_start_date") and not role.get("event_end_date"):
        assert page["items"][0]["plan_overlaps"][0]["certain"] is False


def test_without_a_screening_profile_the_same_rules_apply(tmp_path, monkeypatch):
    root = make_workspace(tmp_path)
    manifest = make_generation(tmp_path)
    path = manifest.parent / "candidates.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    target = next(row for row in rows if row["opportunity_id"] == UNREVIEWED)
    target.update(title="Embedded Firmware Internship Fall 2032", engagement_type="internship")
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8", newline="\n")
    add_review_queue(manifest)
    connect(root, tmp_path, monkeypatch, plan())
    items = {item["opportunity_id"]: item for item in list_explore(root, manifest)["items"]}
    assert items[UNREVIEWED]["plan_overlaps"]
    confirm(root, exclude(root)["change_id"], reply="yes")
    page = list_explore(root, manifest)
    assert UNREVIEWED not in {item["opportunity_id"] for item in page["items"]}
    assert (page["total"], page["excluded_by_rules"]) == (len(items) - 1, 1)


def test_home_leaves_out_excluded_roles_but_not_applications_in_progress(tmp_path, monkeypatch):
    root = make_workspace(tmp_path)
    manifest = make_generation(tmp_path)
    apply_workspace_review(root, materialize_review(tmp_path), manifest_path=manifest)
    board_path = root / ".student-workspace" / "board.json"
    board = json.loads(board_path.read_text(encoding="utf-8"))
    for identifier in (PROMOTED, RESEARCH):
        snapshot = board["opportunities"][identifier]["collector_snapshot"]
        snapshot.update(title=f"{snapshot['title']} Fall 2032", engagement_type="internship")
    board_path.write_text(json.dumps(board), encoding="utf-8")
    connect(root, tmp_path, monkeypatch, plan())
    home = list_curated_home(root)
    assert {item["opportunity_id"] for item in home["items"]} == {PROMOTED, RESEARCH}
    assert all(item["plan_overlaps"] for item in home["items"])

    start_application(root, opportunity_id=PROMOTED)
    confirm(root, exclude(root)["change_id"], reply="yes")
    home = list_curated_home(root)
    assert [item["opportunity_id"] for item in home["items"]] == [PROMOTED]
    assert home["excluded_by_rules"] == 1
    assert board_path.read_text(encoding="utf-8").count("Fall 2032") >= 2


def test_the_app_shows_the_overlap_and_the_rule(tmp_path, monkeypatch):
    root, manifest = setup(tmp_path, [FALL, SUMMER])
    connect(root, tmp_path, monkeypatch, plan())
    with section(root, manifest) as app:
        items = {item["title"]: item for item in app.get("/items", view="explore")["items"]}
        [overlap] = items[FALL["title"]]["plan_overlaps"]
        assert (overlap["status"], overlap["title"]) == ("tentative", "Semester abroad")
        assert overlap["plan_dates"] == "Fall 2032" and overlap["certain"] is False
        # Overlaps stay visible after the posting moves to the board, in every view and its detail.
        app.post("/add/collected", {"opportunity_id": items[FALL["title"]]["opportunity_id"]})
        [saved] = app.get("/items", view="active")["items"]
        assert saved["plan_overlaps"] == [overlap]
        assert app.get(f"/items/{saved['opportunity_id']}")["plan_overlaps"] == [overlap]
        confirm(root, exclude(root, title="No fall roles")["change_id"], reply="yes")
        page = app.get("/items", view="explore")
        assert FALL["title"] not in {item["title"] for item in page["items"]}
        assert page["excluded_by_rules"] == 1
        page = app.get("/items", view="explore", screening_state="all")
        rule = next(item["excluded_by"] for item in page["items"] if item["title"] == FALL["title"])
        assert rule["title"] == "No fall roles"
        # A saved item is only marked: a rule never hides what the student put on the board.
        assert app.get("/items", view="active")["items"][0]["excluded_by"]["title"] == "No fall roles"


def test_unreadable_plans_are_reported_rather_than_read_as_none(tmp_path, monkeypatch):
    def broken(_root):
        raise ValueError("plans.json is damaged")

    root, manifest = setup(tmp_path, [FALL])
    connect(root, tmp_path, monkeypatch, records=broken)
    page = feed(root, manifest)
    assert titles(page) == {FALL["title"]}
    assert "overlaps may be missing: plans.json is damaged" in page["availability_notes"][0]
    with section(root, manifest) as app:
        notes = app.get("/items", view="explore")["availability_notes"]
    assert "plans.json is damaged" in notes[0]


def test_a_plan_with_dates_that_cannot_be_compared_is_reported(tmp_path, monkeypatch):
    root, manifest = setup(tmp_path, [FALL])
    connect(root, tmp_path, monkeypatch, plan(term="Michaelmas 2032"))
    assert "could not be compared" in feed(root, manifest)["availability_notes"][0]


def test_damaged_rules_stop_the_feed_instead_of_dropping_the_rule(tmp_path, monkeypatch):
    root, manifest = setup(tmp_path, [FALL])
    connect(root, tmp_path, monkeypatch)
    confirm(root, exclude(root)["change_id"], reply="yes")
    path = root / availability.RULES_PATH
    document = json.loads(path.read_text(encoding="utf-8"))
    document["records"]["fall-2032"]["term"] = "someday"
    path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(WorkspaceStateError, match="one term"):
        feed(root, manifest)


def test_rules_are_listed_as_records(tmp_path, monkeypatch):
    root, _manifest = setup(tmp_path, [FALL])
    connect(root, tmp_path, monkeypatch, plan())
    confirm(root, exclude(root)["change_id"], reply="yes")
    result = context.overview(root)
    assert [(row["id"], row["status"]) for row in result["rules"]] == [
        ("opportunity-discovery/exclusion/fall-2032", "confirmed")
    ]
    assert len(load_availability(root).rules) == 1


@pytest.mark.parametrize(
    "overrides",
    [
        {"term": None},
        {"term": "Fall"},
        {"term": ["Fall 2032"]},
        {"term": "Fall 2032 and Spring 2033"},
        {"start": "2032-10-01"},
        {"start": "2032-10-02", "end": "2032-10-01"},
        {"start": "2032-13-01", "end": "2032-13-02"},
        {"start": 20321001, "end": 20321002},
        {"engagement_types": []},
        {"engagement_types": ["anything"]},
        {"statement": " "},
        {"title": ""},
        {"id": "Not Portable"},
        {"unknown": 1},
    ],
)
def test_invalid_rules_are_refused(tmp_path, monkeypatch, overrides):
    root, _manifest = setup(tmp_path, [FALL])
    connect(root, tmp_path, monkeypatch)
    with pytest.raises(WorkspaceStateError):
        exclude(root, **overrides)


@pytest.mark.parametrize(
    ("text", "labels"),
    [
        ("Internship, Fall 2032", ["Fall 2032"]),
        ("2032 Summer Analyst", ["Summer 2032"]),
        ("fall-2032", ["Fall 2032"]),
        ("Autumn 2032 placement", ["Fall 2032"]),
        ("Summer 2032 / Fall 2032", ["Summer 2032", "Fall 2032"]),
        ("Co-op: Spring 2033 - Summer 2033", ["Spring 2033", "Summer 2033"]),
        ("Co-op (Summer / Fall 2032)", ["Summer 2032", "Fall 2032"]),
        ("Intern - Spring/Summer/Fall 2032", ["Spring 2032", "Summer 2032", "Fall 2032"]),
        ("2032 Summer & Fall Co-op", ["Summer 2032", "Fall 2032"]),
        ("Fall and Winter 2032", ["Fall 2032", "Winter 2032"]),
        ("Fall internship", []),
        ("Rainfall 2032 study", []),
        ("Fall 1932", []),
        ("", []),
    ],
)
def test_terms_are_read_only_when_a_year_is_stated(text, labels):
    assert [window.label for window in term_windows(text)] == labels


def test_neighboring_terms_do_not_overlap():
    spring, summer, fall = (term_windows(f"{name} 2032")[0] for name in ("Spring", "Summer", "Fall"))
    assert not spring.overlaps(summer) and not summer.overlaps(fall) and fall.overlaps(fall)


def test_a_few_shared_days_with_an_approximate_term_are_not_an_overlap():
    summer = term_windows("Summer 2032")[0]
    for start, end, expected in (
        ("2032-08-20", "2032-12-20", False),
        ("2032-08-01", "2032-12-20", True),
        ("2032-07-01", "2032-07-03", True),
    ):
        period = availability._window(None, start, end)
        assert period.overlaps(summer) is summer.overlaps(period) is expected


@pytest.mark.parametrize(
    ("overrides", "labels"),
    [
        ({"title": "Internship Summer 2032", "season": "fall-2032"}, ["Summer 2032"]),
        ({"title": "Internship", "season": "fall-2032"}, ["Fall 2032"]),
        # The season was read from a description that mentions another term.
        ({"title": "Summer Internship", "season": "fall-2032"}, []),
        ({"title": "Fall Internship", "season": "fall-2032"}, ["Fall 2032"]),
        ({"event_start_date": "2032-10-01"}, ["starts 2032-10-01 (end unknown)"]),
        (
            {"event_start_date": "2032-10-01", "event_end_date": "2032-09-01"},
            ["starts 2032-10-01 (end unknown)"],
        ),
        ({"event_start_date": "unknown", "season": None}, []),
    ],
)
def test_the_most_specific_stated_dates_are_used(overrides, labels):
    assert [window.label for window in opportunity_windows(lead(**overrides))] == labels
