"""Opportunity Discovery's section of the app: every view and action the old dashboard had."""

import json
import os
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event, Lock

import pytest
from student_workspace.applications import find_application, list_applications, set_archived, set_status

from opportunity_discovery.board import list_workspace_board
from opportunity_discovery.review import apply_workspace_review
from tests.section import section
from tests.test_discovery import add_review_queue
from tests.test_review import make_generation, make_workspace, materialize_review

SCENARIO = json.loads(
    (Path(__file__).parent / "fixtures" / "demo" / "phase6-board-scenario.json").read_text(encoding="utf-8")
)
PROMOTED = SCENARIO["opportunity_ids"]["promoted"]
RESEARCH = SCENARIO["opportunity_ids"]["research"]
UNREVIEWED = "opp_3cf744c778c9ceccceb50d064383d337"


def _freeze_cache_stamps(monkeypatch):
    """Freeze both minute-resolution stamp clocks to one mutable clock.

    ``web._explore_state_stamp`` reads ``web.datetime.now`` and
    ``web._recommendations_state_stamp`` reads ``home._default_now``;
    freezing both keeps a wall-clock minute boundary from spuriously
    invalidating a cache mid-test. Returns the clock dict; advance
    ``clock["now"]`` by a minute to prove the minute is part of the key.
    """
    from opportunity_discovery import home as home_module
    from opportunity_discovery import web as section_web

    clock = {"now": datetime.now(UTC)}
    monkeypatch.setattr(home_module, "_default_now", lambda: clock["now"])

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            current = clock["now"]
            return current.astimezone(tz) if tz is not None else current.replace(tzinfo=None)

    monkeypatch.setattr(section_web, "datetime", FrozenDateTime)
    return clock


@pytest.fixture
def board(tmp_path):
    root = make_workspace(tmp_path)
    manifest = make_generation(tmp_path)
    add_review_queue(manifest)
    apply_workspace_review(root, materialize_review(tmp_path), manifest_path=manifest)
    with section(root, manifest) as app:
        yield root, app


def test_every_view_has_its_list_counts_and_notes(board):
    root, app = board
    counts = app.get("/counts")
    assert counts["explore"] == 5
    assert {key: counts[key] for key in ("active", "waiting", "dismissed", "history")} == {
        view: list_workspace_board(root, view=view)["total"]
        for view in ("active", "waiting", "dismissed", "history")
    }
    recommended = app.get("/items", view="recommended")
    assert recommended["total"] == counts["recommended"] == counts["home"]
    assert app.get("/items", view="home")["total"] == recommended["total"]
    saved = app.get("/items", view="active")
    # Saved lists what a review promoted before what still needs research.
    states = [item["board_state"] for item in saved["items"]]
    assert states == sorted(states, key=lambda state: state != "active")
    explore = app.get("/items", view="explore")
    assert UNREVIEWED in {item["opportunity_id"] for item in explore["items"]}
    assert explore["summary"]["queue_count"] == 5
    assert app.get("/summary")["reviewed_count"] == 4
    assert app.get("/history") and app.get("/items", view="bogus", status=400)
    options = app.get("/options")
    assert "in-progress" in options["statuses"] and "essay" in options["artifact_types"]


def test_board_filters_search_and_paging(board):
    root, app = board
    assert app.ids(view="all", search="Firmware") == [
        item["opportunity_id"] for item in list_workspace_board(root, view="all", search="Firmware")["items"]
    ]
    assert app.get("/items", view="all", availability="open")["total"] >= 1
    assert app.get("/items", view="all", board_state="dismissed")["total"] >= 1
    assert app.get("/items", view="all", application_status="interview")["total"] == 0
    page = app.get("/items", view="all", offset=3)
    assert page["offset"] == 3 and page["next_offset"] is None
    assert app.get("/items", view="explore", engagement_type="not-a-type")["total"] == 5  # ignored


def test_detail_shows_the_review_facts_and_provenance(board):
    _root, app = board
    item = app.get(f"/items/{PROMOTED}")
    assert item["official_url"] == "https://synthetic.example/official/intern-open"
    assert item["verified_facts"]["checked_at"] and item["review"]["disposition"] == "promote"
    assert item["provenance"][0]["source_id"] == "synthetic-demo"
    assert item["application"] is None and item["application_status"] == "not-started"
    assert item["requests"] == [] and item["added"] is None
    app.get("/items/opp_" + "0" * 32, status=400)
    app.get("/items/../board", status=404)


def test_done_delete_restore_wait_and_resume(board):
    root, app = board
    item = app.post(f"/items/{PROMOTED}/actions/done", {"reason_code": "timing"})
    assert item["lane"] == "history" and item["user_status"] == "done"
    assert app.post(f"/items/{PROMOTED}/actions/restore")["lane"] == "active"
    item = app.post(f"/items/{RESEARCH}/actions/delete", {"reason_text": "Synthetic location mismatch"})
    assert item["lane"] == "dismissed"
    app.post(f"/items/{RESEARCH}/actions/restore")
    app.post(f"/items/{PROMOTED}/actions/wait", {"wait_reason": "", "wait_until": ""}, status=400)
    item = app.post(
        f"/items/{PROMOTED}/actions/wait", {"wait_reason": "Next cycle", "wait_until": "2027-01-10"}
    )
    assert item["lane"] == "waiting" and item["waiting"]["until"] == "2027-01-10"
    assert app.post(f"/items/{PROMOTED}/actions/resume")["lane"] == "active"
    app.post(f"/items/{PROMOTED}/actions/done", {"reason_code": "not-a-code"}, status=400)
    app.post(f"/items/{PROMOTED}/actions/pipeline", status=400)  # status is the application's now
    assert (
        list_workspace_board(root, view="history")["total"]
        == SCENARIO["after_phase4_feedback"]["history"] - 1
    )


def test_writes_need_the_apps_request_checks(board):
    _root, app = board
    url = f"/api/tools/opportunity-discovery/items/{PROMOTED}/actions/done"
    assert app.client.post(url, json={}).status_code == 403
    assert (
        app.client.post(
            url, json={}, headers={"origin": "http://evil.example", "X-Student-Workspace": "1"}
        ).status_code
        == 403
    )


def test_the_application_and_the_board_show_one_status(board):
    root, app = board
    started = app.post("", {"opportunity_id": PROMOTED}, prefix="/api/applications")
    assert started["path"] == "applications/embedded-firmware-intern"
    item = app.get(f"/items/{PROMOTED}")
    assert item["application"]["application_id"] == started["application_id"]
    # A change in the application section shows on the board ...
    app.post(f"/{started['application_id']}/status", {"status": "submitted"}, prefix="/api/applications")
    assert app.get(f"/items/{PROMOTED}")["lane"] == "waiting"
    assert PROMOTED in app.ids(view="waiting")
    # ... and the board's status control writes the same record.
    set_status(root, started["application_id"], "offered")
    item = app.get(f"/items/{PROMOTED}")
    assert (item["lane"], item["application_status"]) == ("active", "offered")
    # Done on the board never changes the application; the application shows a note.
    app.post(f"/items/{PROMOTED}/actions/done")
    application = app.get(f"/{started['application_id']}", prefix="/api/applications")
    assert application["status"] == "offered"
    assert "This opportunity is marked Done on the board." in application["notes"]
    # Rejected or withdrawn moves to history, and another application can be started.
    app.post(f"/items/{PROMOTED}/actions/restore")
    set_status(root, started["application_id"], "rejected")
    assert app.get(f"/items/{PROMOTED}")["lane"] == "history"
    again = app.post("", {"opportunity_id": PROMOTED}, status=409, prefix="/api/applications")
    folder = again["folder_taken"]["alternative"]
    second = app.post("", {"opportunity_id": PROMOTED, "folder": folder}, prefix="/api/applications")
    item = app.get(f"/items/{PROMOTED}")
    assert item["application"]["application_id"] == second["application_id"]
    assert [row["application_id"] for row in item["earlier_applications"]] == [started["application_id"]]
    set_archived(root, second["application_id"], True)
    assert app.get(f"/items/{PROMOTED}")["lane"] == "history"


def test_i_already_applied_puts_the_item_under_waiting(board):
    _root, app = board
    made = app.post("", {"opportunity_id": RESEARCH, "applied_on": "2026-11-20"}, prefix="/api/applications")
    assert made["status"] == "submitted" and made["history"][0]["on"] == "2026-11-20"
    assert RESEARCH in app.ids(view="waiting")


def test_a_damaged_application_is_shown_on_its_board_item(board):
    root, app = board
    started = app.post("", {"opportunity_id": PROMOTED}, prefix="/api/applications")
    path = root / started["path"] / "application.json"
    path.write_text(path.read_text(encoding="utf-8").replace('"status"', '"stat'), encoding="utf-8")
    item = app.get(f"/items/{PROMOTED}")
    assert item["application"] is None and "can't be read" in item["application_error"]
    app.post(
        "", {"opportunity_id": PROMOTED, "folder": "applications/x"}, status=400, prefix="/api/applications"
    )
    app.get(f"/items/{PROMOTED}/forget", status=400)  # forget can't find what to remove


def test_requests_and_forget_completely(board):
    root, app = board
    started = app.post("", {"opportunity_id": RESEARCH}, prefix="/api/applications")
    made = app.post(
        f"/items/{RESEARCH}/requests",
        {"artifact_type": "essay", "request_text": "Draft it", "references": []},
    )
    early = app.post(
        f"/items/{PROMOTED}/requests", {"artifact_type": "essay", "request_text": "Before applying"}
    )
    later = app.post("", {"opportunity_id": PROMOTED}, prefix="/api/applications")
    assert [row["path"] for row in later["requests"]] == [early["request_path"]]
    links = made["item"]["requests"][0]["links"]
    assert {"kind": "application", "id": started["application_id"]} in links
    old = root / "applications" / RESEARCH
    old.mkdir()
    (old / "notes.md").write_text("an older folder named by the opportunity", encoding="utf-8")
    (root / "opportunities" / RESEARCH).mkdir()
    plan = app.get(f"/items/{RESEARCH}/forget")
    assert [row["folder"] for row in plan["applications"]] == [started["path"]]
    assert plan["applications"][0]["requests"] == [made["request_path"]]
    assert set(plan["folders"]) == {f"opportunities/{RESEARCH}", f"applications/{RESEARCH}"}
    app.post(f"/items/{RESEARCH}/forget", {"confirm": "forget"}, status=400)
    assert (root / started["path"]).exists()
    app.post(f"/items/{RESEARCH}/forget", {"confirm": "FORGET"})
    assert not (root / started["path"]).exists() and not old.exists()
    assert not (root / made["request_path"]).exists()
    assert [a["opportunity_id"] for a in list_applications(root)["applications"]] == [PROMOTED]
    app.get(f"/items/{RESEARCH}", status=400)
    with pytest.raises(Exception, match="not found"):
        find_application(root, started["application_id"])


def test_adding_through_the_app(board):
    root, app = board
    draft = app.post("/add/drafts", {"text": "A posting pasted by the student."})
    assert app.get("/add/drafts")[0]["draft_id"] == draft["draft_id"]
    original = app.client.get(f"/api/tools/opportunity-discovery/add/drafts/{draft['draft_id']}/original")
    assert original.text == "A posting pasted by the student."
    result = app.post(f"/add/drafts/{draft['draft_id']}/finish", {"name": "Pasted posting"})
    item = app.get(f"/items/{result['opportunity_id']}")
    assert item["added"]["method"] == "text" and item["added_text"].startswith("A posting")
    assert result["opportunity_id"] in app.ids(view="active")
    image = app.post("/add/drafts", {"image_base64": "not base64!"}, status=400)
    assert "could not be read" in image["detail"]
    on_board = app.post("/add/collected", {"opportunity_id": UNREVIEWED})
    assert on_board["status"] == "added" and UNREVIEWED in app.ids(view="all")
    assert app.post("/add/link", {"link": "ftp://synthetic.example"}, status=400)


def test_the_stage_is_saved_alone(board):
    root, app = board
    from opportunity_discovery.screening import load_profile, set_screening_profile
    from tests.test_screening import PROFILE

    assert app.get("/stage") == {"stage": None}
    set_screening_profile(root, PROFILE)
    before = load_profile(root)
    assert app.post("/stage", {"stage": "new-grad"}) == {"stage": "new-grad"}
    assert app.get("/stage") == {"stage": "new-grad"}
    assert load_profile(root) == {**before, "opportunity_focus": "new-grad"}
    assert app.post("/stage", {"stage": "anything"}, status=400)


def test_settings_say_when_daily_collection_runs_for_another_workspace(board, tmp_path, monkeypatch):
    from opportunity_discovery import tool_setup
    from opportunity_discovery import web as section_web

    root, app = board
    task: dict[str, str] | None = None
    monkeypatch.setattr(tool_setup, "scheduled_task", lambda: task)

    def move_task(_root, enabled):  # the one task moves to whichever workspace turns it on
        nonlocal task
        task = {"script": "run.ps1", "workspace": str(root), "python": "python.exe"} if enabled else None
        return enabled

    monkeypatch.setattr(section_web, "set_daily_collection", move_task)

    assert app.get("/daily-collection") == {"enabled": False, "other_workspace": None}
    other = str(tmp_path / "other-workspace")
    task = {"script": "run.ps1", "workspace": other, "python": "python.exe"}
    assert app.get("/daily-collection") == {"enabled": False, "other_workspace": other}
    assert app.post("/daily-collection", {"enabled": True}) == {"enabled": True, "other_workspace": None}
    assert app.get("/daily-collection") == {"enabled": True, "other_workspace": None}


def test_counts_skips_screening_and_summary_explore_share_cache_with_invalidation(board, monkeypatch):
    from opportunity_discovery import screening_worker
    from opportunity_discovery.screening import set_screening_profile

    _freeze_cache_stamps(monkeypatch)
    root, app = board
    profile = json.loads(
        (Path(__file__).parent / "fixtures" / "demo" / "screening-profile.json").read_text(encoding="utf-8")
    )
    set_screening_profile(root, profile)

    calls = 0
    real_run = screening_worker.run

    def counted_explore(operation, *args, **kwargs):
        nonlocal calls
        calls += operation == "explore"
        return real_run(operation, *args, **kwargs)

    monkeypatch.setattr(screening_worker, "run", counted_explore)

    # /counts must not invoke list_explore (or personal screening) at all.
    counts = app.get("/counts")
    assert counts["explore"] == 5
    assert calls == 0

    # /summary followed by default /items?view=explore shares the state-stamped result.
    summary = app.get("/summary")
    assert summary["queue_count"] == 5
    assert calls == 1
    explore = app.get("/items", view="explore")
    assert explore["summary"]["queue_count"] == 5
    assert calls == 1

    # An application save during Explore invalidates the cache cleanly.
    saved_app = app.post("", {"opportunity_id": RESEARCH}, prefix="/api/applications")
    app.post(f"/{saved_app['application_id']}/status", {"status": "submitted"}, prefix="/api/applications")
    app.get("/items", view="explore")
    assert calls == 2

    # A board action also invalidates the cache.
    app.post(f"/items/{PROMOTED}/actions/done", {"reason_code": "timing"})
    after_done = app.get("/items", view="explore")
    assert calls == 3
    assert PROMOTED not in {item["opportunity_id"] for item in after_done["items"]}


def test_concurrent_summary_and_explore_share_work_without_blocking_application_save(board, monkeypatch):
    from opportunity_discovery import screening_worker
    from opportunity_discovery import web as section_web

    _freeze_cache_stamps(monkeypatch)
    _root, app = board
    started = Event()
    waiting = Event()
    release = Event()
    calls = 0
    waiters = 0
    waiter_lock = Lock()
    real_run = screening_worker.run

    class ObservedFuture(Future):
        def result(self, timeout=None):
            nonlocal waiters
            with waiter_lock:
                waiters += 1
                if waiters == 3:
                    waiting.set()
            return super().result(timeout)

    def delayed_explore(*args, **kwargs):
        nonlocal calls
        calls += 1
        started.set()
        assert release.wait(30), "Explore did not resume"
        return real_run(*args, **kwargs)

    monkeypatch.setattr(section_web, "Future", ObservedFuture)
    monkeypatch.setattr(screening_worker, "run", delayed_explore)
    with ThreadPoolExecutor(max_workers=5) as pool:
        summary = pool.submit(app.get, "/summary")
        try:
            assert started.wait(10)
            items = [pool.submit(app.get, "/items", view="explore") for _ in range(3)]
            assert waiting.wait(10)
            saved = pool.submit(app.post, "", {"opportunity_id": RESEARCH}, prefix="/api/applications")
            assert saved.result(timeout=10)["opportunity_id"] == RESEARCH
            assert calls == 1 and not summary.done() and all(not future.done() for future in items)
        finally:
            release.set()
        total = summary.result(timeout=10)["queue_count"]
        assert all(future.result(timeout=10)["summary"]["queue_count"] == total for future in items)
    assert calls == 1
    assert app.get("/items", view="explore")["summary"]["queue_count"] == 5
    assert calls == 2


def test_screening_worker_uses_a_separate_process_and_recovers_after_exit(tmp_path, monkeypatch):
    from opportunity_discovery import home, screening, screening_worker
    from opportunity_discovery.discovery import default_manifest_path, list_explore
    from tests.test_home import NOW, candidate, publish
    from tests.test_screening import PROFILE

    root = make_workspace(tmp_path)
    publish(root, [candidate(1), candidate(2)])
    screening.set_screening_profile(root, PROFILE)
    manifest = default_manifest_path(root)
    screening.screen_collection(root, manifest)
    expected_explore = list_explore(root, manifest)
    expected_filtered = list_explore(root, manifest, search="engineering")
    expected_home = home.recommendations(root, now=NOW)

    def refuse_in_server(*args, **kwargs):
        pytest.fail("The server ran candidate screening.")

    monkeypatch.setattr(screening, "screen_candidate", refuse_in_server)
    monkeypatch.setattr(home, "_default_now", lambda: NOW)
    with section(root) as app:
        page = app.get("/items", view="explore")
        assert page["items"] == expected_explore["items"]
        assert page["total"] == expected_explore["total"]
        assert app.get("/home")["items"] == expected_home["items"][: home.settings(root).shortlist_count]

        worker = screening_worker._process
        assert worker is not None and worker.pid != os.getpid()
        worker.kill()
        worker.wait(timeout=10)
        failed = app.get("/items", view="explore", search="engineering")
        assert failed["summary"]["error"] == screening_worker.UNAVAILABLE
        recovered = app.get("/items", view="explore", search="engineering")
        assert recovered["summary"]["error"] is None
        assert recovered["items"] == expected_filtered["items"]
        assert screening_worker._process is not worker


def test_recommendations_cache_shared_across_counts_items_home_and_invalidates_on_board_change(
    board, monkeypatch
):
    from opportunity_discovery import screening_worker

    clock = _freeze_cache_stamps(monkeypatch)
    _root, app = board
    calls = 0
    real_run = screening_worker.run

    def counted_recommendations(operation, *args, **kwargs):
        nonlocal calls
        calls += operation == "recommendations"
        return real_run(operation, *args, **kwargs)

    monkeypatch.setattr(screening_worker, "run", counted_recommendations)

    counts = app.get("/counts", window="3d")
    rec_items = app.get("/items", view="recommended", window="3d")
    home_data = app.get("/home", window="3d")
    assert counts["recommended"] == counts["home"] == rec_items["total"]
    assert len(home_data["items"]) <= rec_items["total"]
    assert calls == 1

    # Window change misses once and reuses across endpoints.
    counts_24h = app.get("/counts", window="24h")
    assert app.get("/items", view="recommended", window="24h")["total"] == counts_24h["recommended"]
    assert calls == 2

    # Board action invalidates counts and recommendations.
    app.post(f"/items/{PROMOTED}/actions/delete", {"reason_code": "timing"})
    after_delete = app.get("/counts", window="3d")
    assert after_delete["dismissed"] == counts["dismissed"] + 1
    assert calls == 3

    # Advancing the frozen minute invalidates even with no state change.
    clock["now"] += timedelta(minutes=1)
    app.get("/counts", window="3d")
    assert calls == 4


def test_stuck_screening_worker_times_out_and_is_replaced(tmp_path, monkeypatch):
    import sys
    import time

    from student_workspace.state import WorkspaceStateError

    from opportunity_discovery import screening_worker

    stuck = "import sys, time; sys.stdin.readline(); time.sleep(60)"
    monkeypatch.setattr(screening_worker, "python_command", lambda: [sys.executable, "-c", stuck])
    monkeypatch.setattr(screening_worker, "TIMEOUT_SECONDS", 1.0)
    monkeypatch.setattr(screening_worker, "_process", None)
    started = time.monotonic()
    with pytest.raises(WorkspaceStateError, match="could not finish"):
        screening_worker.run("explore_count", tmp_path)
    assert time.monotonic() - started < 10
    assert screening_worker._process is None
    assert not screening_worker._lock.locked()
