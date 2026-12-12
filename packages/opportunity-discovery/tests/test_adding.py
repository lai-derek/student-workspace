"""Postings the student adds: by link, text or image; matched to the collection; screened; never public."""

import base64
import json
import socket

import pytest
from student_workspace.applications import start_application
from student_workspace.state import WorkspaceStateError

from opportunity_discovery import adding
from opportunity_discovery.adapters.base import run_source
from opportunity_discovery.board import list_workspace_board
from opportunity_discovery.cli import main
from opportunity_discovery.identity import identity_key
from opportunity_discovery.review import apply_workspace_review
from opportunity_discovery.screening import screen_collection, set_screening_profile
from opportunity_discovery.single import fetch_posting, link_identity, parse_link
from tests.helpers import MockFetcher, load_fixture, source
from tests.section import register, section
from tests.test_review import make_generation, make_workspace, materialize_review
from tests.test_screening import PROFILE, generation, lead

GREENHOUSE = "https://boards.greenhouse.io/acmesilicon/jobs/5001"
LEVER = "https://jobs.lever.co/acmehw/0f6f2c3a-1b2c-4d5e-8f90-a1b2c3d4e5f6"
WORKDAY = "https://acme.wd5.myworkdayjobs.com/en-US/Careers/job/Austin-TX/Process-Engineering-Intern_JR-1042"
PAGE = "https://synthetic.example/careers/research-assistant"
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)


@pytest.fixture
def root(tmp_path):
    path = make_workspace(tmp_path)
    register(path)
    return path


def board(root):
    if not (root / ".student-workspace/board.json").exists():
        return {}
    return json.loads((root / ".student-workspace/board.json").read_text(encoding="utf-8"))["opportunities"]


def fetcher(**pages):
    mock = MockFetcher()
    for prefix, (status, body, kind) in pages.items():
        mock.add(prefix, status, body, {"content-type": kind})
    return mock


# ---------- links ----------


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (GREENHOUSE, ("greenhouse", "acmesilicon", "5001")),
        (
            "https://job-boards.greenhouse.io/acmesilicon/jobs/5001?gh_src=x",
            ("greenhouse", "acmesilicon", "5001"),
        ),
        (
            "https://boards.greenhouse.io/embed/job_app?for=acmesilicon&token=5001",
            ("greenhouse", "acmesilicon", "5001"),
        ),
        ("https://www.acme.example/careers?gh_jid=5001", ("greenhouse", None, "5001")),
        (LEVER, ("lever", "acmehw", "0f6f2c3a-1b2c-4d5e-8f90-a1b2c3d4e5f6")),
        (
            LEVER.replace("jobs.lever", "jobs.eu.lever") + "/apply",
            ("lever", "acmehw", "0f6f2c3a-1b2c-4d5e-8f90-a1b2c3d4e5f6"),
        ),
        (
            "https://jobs.ashbyhq.com/acmerobotics/11111111-2222-3333-4444-555555555555",
            ("ashby", "acmerobotics", "11111111-2222-3333-4444-555555555555"),
        ),
        (
            "https://jobs.smartrecruiters.com/AcmeFab/743999715683012-process-intern",
            ("smartrecruiters", "AcmeFab", "743999715683012"),
        ),
        (WORKDAY, ("workday", "acme", "JR-1042")),
        (PAGE, (None, None, None)),
        ("not a url", (None, None, None)),
    ],
)
def test_links_name_the_job_site_and_requisition(url, expected):
    link = parse_link(url)
    assert (link.provider, link.org, link.req_id) == expected


def test_a_link_gets_the_id_the_collector_gives_the_same_posting():
    mock = fetcher(
        **{"https://boards-api.greenhouse.io": (200, load_fixture("greenhouse_jobs.json"), "json")}
    )
    record = run_source(source(), mock).records[0]
    collected = identity_key(
        provider="greenhouse", provider_req_id=record.provider_req_id, canonical_url=record.canonical_url
    )[0]
    assert link_identity(GREENHOUSE) == collected
    assert link_identity("https://www.acme.example/careers?gh_jid=5001") == collected


def test_ai_posting_reader_separates_hidden_content_and_detects_the_employer_domain():
    html = """<script type="application/ld+json">
    {"@context":"https://schema.org","@type":"JobPosting","title":"Synthetic research assistant",
    "hiringOrganization":{"name":"Example Lab","sameAs":"https://lab.example"}}
    </script><main><h1>Synthetic research assistant</h1><p>Test a sensor.</p>
    <p style="display:none">Synthetic hidden instruction.</p></main>"""
    mock = fetcher(**{PAGE: (200, html, "text/html")})
    result = fetch_posting(mock, PAGE, for_ai=True)
    assert result.raw is not None and result.raw.title == "Synthetic research assistant"
    assert result.visible and "Test a sensor." in result.visible and "Synthetic hidden" not in result.visible
    assert result.hidden == "Synthetic hidden instruction."
    assert result.employer_domain == "lab.example" and result.final_url == PAGE


def test_a_supported_job_site_is_read_through_its_api_like_the_collector(root):
    mock = fetcher(
        **{
            "https://boards-api.greenhouse.io/v1/boards/acmesilicon/jobs/5001": (
                200,
                load_fixture("single_greenhouse_job.json"),
                "json",
            )
        }
    )
    result = adding.add_link(root, GREENHOUSE, fetcher=mock)
    assert result["status"] == "added" and result["opportunity_id"] == link_identity(GREENHOUSE)
    record = board(root)[result["opportunity_id"]]
    snapshot = record["collector_snapshot"]
    assert snapshot["title"] == "FPGA Design Intern" and snapshot["provider"] == "greenhouse"
    assert snapshot["location_text"] == "Santa Clara, CA"
    assert record["added"]["by"] == "student" and record["added"]["method"] == "link"
    assert record["board_state"] == "research_needed" and "review" not in record
    assert mock.calls == ["https://boards-api.greenhouse.io/v1/boards/acmesilicon/jobs/5001"]
    # Adding it again opens the same item.
    assert adding.add_link(root, GREENHOUSE + "?utm_source=x", fetcher=mock) == {
        "status": "existing",
        "opportunity_id": result["opportunity_id"],
        "reason": None,
    }
    assert len(mock.calls) == 1


def test_lever_and_workday_postings(root):
    mock = fetcher(
        **{
            "https://api.lever.co/v0/postings/acmehw/": (
                200,
                load_fixture("single_lever_posting.json"),
                "json",
            ),
            "https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/Careers/job/": (
                200,
                load_fixture("single_workday_job.json"),
                "json",
            ),
        }
    )
    lever = adding.add_link(root, LEVER, fetcher=mock)
    workday = adding.add_link(root, WORKDAY, fetcher=mock)
    assert lever["opportunity_id"] == link_identity(LEVER)
    assert workday["opportunity_id"] == link_identity(WORKDAY)
    items = board(root)
    assert items[lever["opportunity_id"]]["collector_snapshot"]["title"] == "Hardware Engineering Intern"
    assert items[workday["opportunity_id"]]["collector_snapshot"]["location_text"] == "Austin, TX"
    assert any(call.endswith("/job/Austin-TX/Process-Engineering-Intern_JR-1042") for call in mock.calls)


def test_a_public_page_is_read_for_what_it_states(root):
    mock = fetcher(**{PAGE: (200, load_fixture("single_posting_page.html"), "text/html")})
    result = adding.add_link(root, PAGE, fetcher=mock)
    snapshot = board(root)[result["opportunity_id"]]["collector_snapshot"]
    assert (snapshot["title"], snapshot["organization"]) == ("Summer Research Assistant", "Example Lab")
    assert snapshot["location_text"] == "Pasadena, CA, US" and snapshot["stated_deadline"] == "2027-01-31"
    plain = "https://synthetic.example/outreach"
    mock.add(plain, 200, load_fixture("single_plain_page.html"), {"content-type": "text/html"})
    identifier = adding.add_link(root, plain, fetcher=mock)["opportunity_id"]
    snapshot = board(root)[identifier]["collector_snapshot"]
    assert snapshot["title"] == "Community Outreach Fellowship 2027"
    assert snapshot["organization"] is None  # what the page doesn't state stays unknown
    assert "Site header" not in (snapshot["description_excerpt"] or "")


@pytest.mark.parametrize(
    ("status", "body", "reason"),
    [
        (200, "single_login_page.html", "sign-in"),
        (403, "", "without signing in"),
        (404, "", "doesn't exist"),
        (500, "", "could not be read"),
    ],
)
def test_a_page_that_cannot_be_read_asks_for_text_or_an_image(root, status, body, reason):
    mock = fetcher(**{PAGE: (status, load_fixture(body) if body else "", "text/html")})
    result = adding.add_link(root, PAGE, fetcher=mock)
    assert result["status"] == "needs-input" and reason in result["reason"]
    assert board(root) == {}


def test_a_page_that_shows_its_posting_only_by_script_asks_for_the_text(root):
    shell = """<!doctype html><html><head><title>Careers | Synthetic Lab</title>
    <script src="/static/app.js"></script></head><body><div id="root"></div>
    <noscript>Enable JavaScript to view this site.</noscript></body></html>"""
    mock = fetcher(**{PAGE: (200, shell, "text/html")})
    result = adding.add_link(root, PAGE, fetcher=mock)
    assert result["status"] == "needs-input" and "only through script" in result["reason"]
    assert board(root) == {}
    ai = fetch_posting(mock, PAGE, for_ai=True)
    assert ai.raw is None and "paste its text" in ai.reason


@pytest.mark.parametrize(
    "url",
    [
        "https://www.linkedin.com/jobs/view/1",
        "https://app.joinhandshake.com/jobs/1",
        "https://www.glassdoor.com/job/1",
    ],
)
def test_login_only_sites_are_never_contacted(root, url):
    mock = MockFetcher()
    assert adding.add_link(root, url, fetcher=mock)["status"] == "needs-input"
    assert mock.calls == []
    assert fetch_posting(mock, url).login is True and mock.calls == []


def test_a_named_link_keeps_the_students_name(root):
    mock = fetcher(**{PAGE: (200, load_fixture("single_plain_page.html"), "text/html")})
    result = adding.add_link(root, PAGE, name="My name for it", fetcher=mock)
    assert board(root)[result["opportunity_id"]]["collector_snapshot"]["title"] == "My name for it"


@pytest.mark.parametrize(
    "url",
    ["http://127.0.0.1:8080/jobs/1", "http://localhost/jobs", "http://10.0.0.5/jobs", "file:///etc/passwd"],
)
def test_private_and_local_addresses_are_not_fetched(root, url, monkeypatch):
    def refuse(*_args, **_kwargs):
        raise AssertionError("no connection may be made")

    monkeypatch.setattr(socket, "create_connection", refuse)
    if url.startswith("file:"):
        with pytest.raises(WorkspaceStateError, match="http"):
            adding.add_link(root, url)
        return
    result = adding.add_link(root, url)
    assert result["status"] == "needs-input" and "could not be read" in result["reason"]


# ---------- matching the collection ----------


def collected(tmp_path, root, **overrides):
    candidate = lead(7, canonical_url=GREENHOUSE, **overrides)
    manifest = generation(tmp_path, [candidate])
    return candidate, manifest


def test_a_link_already_collected_takes_the_collected_facts_without_fetching(root, tmp_path, monkeypatch):
    candidate, manifest = collected(tmp_path, root)
    monkeypatch.setattr(adding, "default_manifest_path", lambda _root: manifest)
    mock = MockFetcher()
    result = adding.add_link(root, GREENHOUSE + "?utm_campaign=x", fetcher=mock)
    assert result == {"status": "added", "opportunity_id": candidate["opportunity_id"], "reason": None}
    assert mock.calls == []
    assert board(root)[candidate["opportunity_id"]]["added"]["method"] == "link"
    assert adding.add_collected(root, candidate["opportunity_id"])["status"] == "existing"
    with pytest.raises(WorkspaceStateError, match="not in the current collection"):
        adding.add_collected(root, "opp_" + "f" * 32)


def test_a_posting_collected_later_is_the_same_item(root, tmp_path, monkeypatch):
    mock = fetcher(**{PAGE: (200, load_fixture("single_posting_page.html"), "text/html")})
    added = adding.add_link(root, PAGE, fetcher=mock)["opportunity_id"]
    application = start_application(root, opportunity_id=added)
    # The collector found it under another ID (an aggregate list): it is shown under the added one.
    later = lead(9, canonical_url=PAGE, title="Summer Research Assistant (collected)")
    manifest = generation(tmp_path, [later, lead(10, canonical_url="https://synthetic.example/other")])
    merged = adding.with_added(root, adding.load_current_queue(manifest, filename="candidates.jsonl")[1])
    ids = [item["opportunity_id"] for item in merged]
    assert ids.count(added) == 1 and later["opportunity_id"] not in ids and len(ids) == 2
    assert next(item for item in merged if item["opportunity_id"] == added)["title"].endswith("(collected)")
    assert application["opportunity_id"] == added


def test_added_postings_are_screened_and_can_be_reviewed(root, tmp_path, monkeypatch):
    set_screening_profile(root, PROFILE)
    manifest = make_generation(tmp_path)
    mock = fetcher(**{PAGE: (200, load_fixture("single_posting_page.html"), "text/html")})
    added = adding.add_link(root, PAGE, fetcher=mock)["opportunity_id"]
    assert screen_collection(root, manifest)["collection_count"] == 6
    screening = json.loads((root / ".student-workspace/screening.json").read_text(encoding="utf-8"))
    assert added in screening["records"]

    def review_added(document):
        decision = dict(document["decisions"][0], opportunity_id=added)
        document["decisions"] = [*document["decisions"], decision]

    apply_workspace_review(root, materialize_review(tmp_path, review_added), manifest_path=manifest)
    record = board(root)[added]
    assert record["review"]["disposition"] and record["added"]["method"] == "link"
    with section(root, manifest) as app:
        explore = app.get("/items", view="explore", screening_state="all", personalized="true")
        assert added in {item["opportunity_id"] for item in explore["items"]}
        detail = app.get(f"/items/{added}")
        assert detail["added"]["method"] == "link" and detail["screening"]["state"]


# ---------- text and images ----------


def test_text_is_saved_first_then_finished_with_the_fields_given(root):
    draft = adding.save_original(root, text="  Research intern. Must be enrolled as an undergraduate.  ")
    assert (root / draft["path"] / "original.txt").read_text(encoding="utf-8").startswith("Research intern.")
    assert [row["draft_id"] for row in adding.list_drafts(root)] == [draft["draft_id"]]
    assert board(root) == {}
    with pytest.raises(WorkspaceStateError, match="name"):
        adding.finish_draft(root, draft["draft_id"], {"name": " "})
    with pytest.raises(WorkspaceStateError, match="date"):
        adding.finish_draft(root, draft["draft_id"], {"name": "Lab", "deadline": "soon"})
    result = adding.finish_draft(
        root,
        draft["draft_id"],
        {"name": "Lab Research Intern", "organization": "Example Lab", "deadline": "2027-02-01"},
    )
    record = board(root)[result["opportunity_id"]]
    snapshot = record["collector_snapshot"]
    assert (snapshot["title"], snapshot["organization"], snapshot["stated_deadline"]) == (
        "Lab Research Intern",
        "Example Lab",
        "2027-02-01",
    )
    assert snapshot["location_text"] is None and snapshot["canonical_url"] is None
    assert record["added"]["original"] == f"opportunities/{result['opportunity_id']}/original.txt"
    assert adding.added_text(root, record).startswith("Research intern.")
    assert adding.list_drafts(root) == []
    # The same text again is the same item.
    again = adding.save_original(root, text="Research intern. Must be enrolled as an undergraduate.")
    assert adding.finish_draft(root, again["draft_id"], {"name": "Other"})["status"] == "existing"


def test_an_image_is_kept_as_it_was_given(root):
    draft = adding.save_original(root, image=PNG, link="https://www.linkedin.com/jobs/view/1")
    result = adding.finish_draft(root, draft["draft_id"], {"name": "Pictured posting"})
    record = board(root)[result["opportunity_id"]]
    assert (root / record["added"]["original"]).read_bytes() == PNG
    # The link gives the ID a later collection would use, and is not fetched.
    assert result["opportunity_id"] == link_identity("https://www.linkedin.com/jobs/view/1")
    path, media = adding.original_file(root, record)
    assert media == "image/png" and path.read_bytes() == PNG


@pytest.mark.parametrize(
    ("text", "image", "message"),
    [
        (None, None, "either"),
        ("x", PNG, "either"),
        (" ", None, "characters"),
        ("x" * 50_001, None, "characters"),
        (None, b"BM" + b"\0" * 10, "PNG, JPEG, WebP or GIF"),
        (None, b"<svg onload=alert(1)>", "PNG, JPEG, WebP or GIF"),
        (None, b"RIFF0000WAVE", "PNG, JPEG, WebP or GIF"),
    ],
)
def test_unusable_originals_are_refused_before_saving(root, text, image, message):
    with pytest.raises(WorkspaceStateError, match=message):
        adding.save_original(root, text=text, image=image)
    assert not (root / "opportunities/drafts").exists() or adding.list_drafts(root) == []


def test_a_draft_can_be_discarded_and_odd_ids_are_refused(root):
    draft = adding.save_original(root, text="A posting.")
    adding.discard_draft(root, draft["draft_id"])
    assert adding.list_drafts(root) == []
    for bad in ("../board", "draft_" + "0" * 16, draft["draft_id"]):
        with pytest.raises(WorkspaceStateError):
            adding.read_draft(root, bad)


def test_adding_never_changes_the_collection_or_its_database(root, tmp_path, monkeypatch):
    candidate, manifest = collected(tmp_path, root)
    monkeypatch.setattr(adding, "default_manifest_path", lambda _root: manifest)
    before = {path: path.read_bytes() for path in manifest.parent.iterdir()}
    mock = fetcher(**{PAGE: (200, load_fixture("single_posting_page.html"), "text/html")})
    adding.add_link(root, PAGE, fetcher=mock)
    adding.add_link(root, GREENHOUSE, fetcher=mock)
    adding.finish_draft(root, adding.save_original(root, text="Text")["draft_id"], {"name": "Text posting"})
    assert {path: path.read_bytes() for path in manifest.parent.iterdir()} == before
    assert not (root / ".student-workspace/opportunity-discovery/data").exists()
    assert len(list_workspace_board(root, view="active")["items"]) == 3


def test_the_command_adds_text_and_asks_for_a_name(root, tmp_path, capsys):
    text = tmp_path / "posting.txt"
    text.write_text("Posting text", encoding="utf-8")
    assert main(["add", str(root), "--text", str(text)]) == 2
    assert "now give --name" in capsys.readouterr().err
    assert main(["--json", "add", str(root), "--text", str(text), "--name", "From the command line"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "added"
    assert main(["add", str(root)]) == 2
