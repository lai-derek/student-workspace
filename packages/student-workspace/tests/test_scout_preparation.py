"""The scout inside preparation and the scan route: both entry points, pauses and what a model sees."""

from __future__ import annotations

import json

import pytest

import test_ai_foundation as foundation
from scout_sites import site
from student_workspace import applications, drafting, preparation, scout
from student_workspace.state import WorkspaceStateError
from test_ai_foundation import client, connect, message, post

root = foundation.root
wire = foundation.wire

MARKER = "Zephyrine-private-marker-7731"
ADDRESS = "47 Synthetic Needle Place"


class ScoutModel:
    """The fake provider: answers the scout about each page, and the drafting steps with nothing."""

    def __init__(self, wire, *, picks=()):
        self.wire = wire
        self.picks = list(picks)
        self.formats = []

    def __bool__(self):
        return True

    def reply(self, body):
        name = body["text"]["format"]["name"]
        self.formats.append(name)
        if name == "scout_page":
            page = json.loads(body["input"][0]["content"][0]["text"])
            wanted = "" if page["fields"] else self.picks.pop(0) if self.picks else "Join the team"
            return message(
                {
                    "page": "application" if page["fields"] else "before",
                    "leave_out": [],
                    "fills_from_resume": None,
                    "open": [c["ref"] for c in page["controls"] if c["name"] == wanted],
                    "next": None,
                    "submit": None,
                }
            )
        if name == "application_answers":
            return message({"answers": [], "warnings": []})
        if name == "form_labels":
            return message({"labels": []})
        raise AssertionError(f"unexpected model request {name}")


@pytest.fixture
def employer(monkeypatch):
    def unreadable(_root, _url):
        raise WorkspaceStateError("the page is drawn by scripts")

    monkeypatch.setattr(preparation, "_fetch_posting", unreadable)
    with site() as running:
        yield running


def route(app_id, action=""):
    return f"/api/applications/{app_id}/preparation" + (f"/{action}" if action else "")


def create(api, url, **extra):
    return post(api, "/api/applications", {"title": "Synthetic role", "link": url, **extra})["application_id"]


def finished(api, root, app_id):
    preparation.manager_for(root).wait(app_id, timeout=120)
    job = api.get(route(app_id)).json()["job"]
    assert job["active"] is False
    return job


def step(job, identifier):
    return next(row for row in job["steps"] if row["id"] == identifier)


def test_starting_an_application_runs_the_scout_from_a_listing_link(root, wire, employer, monkeypatch):
    """Entry point one: Start application on a posting whose link is a listing, not the form."""
    api = client(root)
    connect(api)
    wire.output = ScoutModel(wire)
    assert post(api, "/api/preparation/settings", {"auto_prepare": True}) == {"auto_prepare": True}
    app_id = create(api, employer.url + "/listing-basic")  # Starting it starts preparation.
    job = finished(api, root, app_id)
    scanned = step(job, "form_scan")
    assert scanned["status"] == "done", scanned
    assert scanned["message"].startswith("Read the form: 1 step, 4 fields")
    package = drafting.read(root, app_id)["package"]
    assert [row["label"] for row in package["fields"]] == ["Full name", "Email", "Resume", "Why this role?"]
    assert package["url"] == employer.url + "/listing-basic"
    assert any("the way it read it" in warning for warning in package["warnings"])
    # The page text it read replaced the missing posting, and the posting step rests on that copy.
    record = applications.find_application(root, app_id)
    assert record["posting"]["kind"] == "full" and "reliable lab software" in record["posting"]["text"]
    posting = step(job, "posting")
    assert posting["status"] == "done" and posting["message"] == "Read the posting from the listing page."
    assert job["error"] is None
    mapped = api.get(f"/api/applications/{app_id}/drafting/form-map").json()["map"]
    assert mapped["status"] == "complete" and mapped["final_submit"]["label"] == "Submit application"
    assert [f["required"] for f in mapped["steps"][0]["fields"]] == [True, True, True, False]
    assert mapped["steps"][0]["fields"][2]["upload"] == "resume"
    assert employer.posts() == []


def excerpt_application(api, root, url):
    app_id = create(api, url)
    applications.set_posting(root, app_id, "Software Intern. Short excerpt.", kind="excerpt")
    return app_id


def test_continue_on_a_paste_the_full_posting_application_scans_through_the_scout(root, employer):
    """Entry point two: the application page's Continue goes to scanning, which now follows Apply."""
    api = client(root)
    app_id = excerpt_application(api, root, employer.url + "/listing-basic")
    assert api.get(f"/api/applications/{app_id}").json()["suggested_action"] == "Paste the full posting"
    base = f"/api/applications/{app_id}/drafting"
    scanned = post(api, base + "/scan", {"url": employer.url + "/listing-basic"})
    assert [row["label"] for row in scanned["package"]["fields"]] == [
        "Full name",
        "Email",
        "Resume",
        "Why this role?",
    ]
    assert api.get(f"/api/applications/{app_id}").json()["suggested_action"] == "Choose a resume"
    assert applications.find_application(root, app_id)["posting"]["kind"] == "full"
    assert api.get(base + "/form-map").json()["map"]["form_url"].endswith("/form-basic")
    assert employer.posts() == []


def test_prepare_on_a_paste_the_full_posting_application_uses_the_scout_too(root, employer):
    api = client(root)
    app_id = excerpt_application(api, root, employer.url + "/listing-basic")
    post(api, route(app_id, "start"))
    job = finished(api, root, app_id)
    assert step(job, "form_scan")["status"] == "done"
    assert drafting.read(root, app_id)["package"]["fields"][0]["label"] == "Full name"
    assert api.get(f"/api/applications/{app_id}").json()["suggested_action"] == "Choose a resume"


def test_asking_for_a_paste_only_when_the_scout_cannot_read_the_page(root, employer):
    api = client(root)
    app_id = excerpt_application(api, root, employer.url + "/missing")
    refused = post(
        api,
        f"/api/applications/{app_id}/drafting/scan",
        {"url": employer.url + "/missing"},
        status=400,
    )
    assert "Paste the posting" in refused["detail"]
    assert api.get(f"/api/applications/{app_id}").json()["suggested_action"] == "Paste the full posting"
    post(api, route(app_id, "start"))
    job = finished(api, root, app_id)
    scanned = step(job, "form_scan")
    assert scanned["status"] == "skipped" and "Paste the posting" in scanned["message"]


def test_sign_in_pauses_preparation_and_continue_picks_up_in_the_same_browser(root, employer):
    api = client(root)
    app_id = create(api, employer.url + "/listing-login")
    post(api, route(app_id, "start"))
    job = finished(api, root, app_id)
    assert job["status"] == "paused" and job["paused"]["reason"] == "needs_sign_in"
    assert job["paused"]["actions"] == ["continue", "fill_myself"]
    assert "never types a password" in job["paused"]["message"]
    scanned = step(job, "form_scan")
    assert scanned["status"] == "paused" and scanned["message"].startswith("The site asks you to sign in")
    assert job["resume"]["available"] and "form_scan" in job["resume"]["steps"]
    employer.state.signed_in = True  # The student signs in, in the open browser window.
    post(api, route(app_id, "retry"), {"job_id": job["job_id"]})
    job = finished(api, root, app_id)
    # The scout is done; what is left waits only for an AI connection, which this test has none of.
    assert step(job, "form_scan")["status"] == "done" and job["paused"]["reason"] == "disconnected"
    assert [row["label"] for row in drafting.read(root, app_id)["package"]["fields"]][:2] == [
        "Full name",
        "Email",
    ]
    assert employer.posts() == []


def test_cancelling_a_paused_scout_closes_its_browser(root, employer):
    api = client(root)
    app_id = create(api, employer.url + "/listing-login")
    post(api, route(app_id, "start"))
    job = finished(api, root, app_id)
    assert job["status"] == "paused" and scout._HANDLES
    post(api, route(app_id, "cancel"), {"job_id": job["job_id"]})
    assert not scout._HANDLES


def test_call_cap_pauses_preparation_and_continue_allows_more(root, wire, employer, monkeypatch):
    monkeypatch.setattr(scout, "CALL_LIMIT", 1)
    api = client(root)
    connect(api)
    model = ScoutModel(wire, picks=["Not a control", "Join the team"])
    wire.output = model
    app_id = create(api, employer.url + "/listing-icon")
    post(api, route(app_id, "start"))
    job = finished(api, root, app_id)
    assert job["status"] == "paused" and job["paused"]["reason"] == "call_limit"
    assert model.formats.count("scout_page") == 1
    monkeypatch.setattr(scout, "CALL_LIMIT", 40)
    post(api, route(app_id, "retry"), {"job_id": job["job_id"]})
    job = finished(api, root, app_id)
    assert step(job, "form_scan")["status"] == "done"
    assert model.formats.count("scout_page") == 3


def test_a_job_that_is_gone_ends_preparation_there_and_a_new_link_starts_it_again(root, wire, employer):
    api = client(root)
    connect(api)
    pinned_resume(root)
    app_id = create(api, employer.url + "/missing")
    post(api, route(app_id, "start"))
    job = finished(api, root, app_id)
    assert job["status"] == "waiting_for_student" and job["error"]["actions"] == ["edit_source", "retry"]
    later = job["steps"][2:]
    assert {row["status"] for row in later} == {"skipped"}
    assert {row["message"] for row in later} == {"Not needed: the job is gone."} and wire.calls == []
    assert job["resume"]["steps"] == [row["id"] for row in job["steps"]]


def test_scout_model_calls_carry_no_private_data(root, wire, employer):
    api = client(root)
    connect(api)
    post(api, "/api/personal-details/home_address", {"revision": None, "value": ADDRESS, "may_include": True})
    (root / "knowledge").mkdir(exist_ok=True)
    (root / "knowledge" / "PROFILE.md").write_text(
        f"# Profile\n{MARKER}\nLinkedIn: https://www.linkedin.com/in/sample-student\n", encoding="utf-8"
    )
    model = ScoutModel(wire)
    wire.output = model
    app_id = create(api, employer.url + "/listing-icon")
    post(api, route(app_id, "start"))
    job = finished(api, root, app_id)
    assert step(job, "form_scan")["status"] == "done"
    sent = [body for _auth, body in wire.calls if body["text"]["format"]["name"].startswith("scout_")]
    assert sent
    text = json.dumps(sent)
    for private in (MARKER, ADDRESS, "sample-student", "Sample Applicant"):
        assert private not in text
    # Only the page's own words and the names of its fields and controls were sent.
    first = json.loads(sent[0]["input"][0]["content"][0]["text"])
    assert set(first) == {"page", "fields", "controls"} and "Join the team" in text
    assert scout.public_links(root) == {"linkedin": "https://www.linkedin.com/in/sample-student"}


def test_a_greenhouse_link_keeps_its_own_reader(root, employer, monkeypatch):
    assert scout.applies("https://example.com/careers/1")
    assert not scout.applies("https://job-boards.greenhouse.io/acme/jobs/12345")
    assert not scout.applies("file:///C:/form.html")


def pinned_resume(root):
    from student_workspace.studio.store import Studio

    with Studio(root) as studio:
        _resume_id, version_id = studio.create_resume(
            "Lab", header={"name": "Sample Applicant", "contact": []}
        )
        section = studio.add_section(version_id, "Projects", "project")
        entry = studio.create_entry("project", "Synthetic Sensor Rig")
        studio.add_entry_to_section(section, entry)
        studio.add_bullet(version_id, entry, "Logged 40 readings a second.")
        studio.set_pinned(version_id, True)
    return version_id


def test_ashby_style_listing_through_preparation_uploads_only_the_pinned_resume(root, employer):
    api = client(root)
    pinned_resume(root)
    app_id = create(api, employer.url + "/ashby/acme/1234")
    post(api, route(app_id, "start"))
    job = finished(api, root, app_id)
    scanned = step(job, "form_scan")
    assert scanned["status"] == "done", scanned
    assert "The site's autofill filled 2 fields from your résumé." in scanned["message"]
    # The résumé PDF is the only request that wrote anything, and no placeholder or answer did.
    assert [path for path, _body in employer.posts()] == ["/parse"]
    mapped = api.get(f"/api/applications/{app_id}/drafting/form-map").json()["map"]
    fields = {field["label"]: field for field in mapped["steps"][0]["fields"]}
    assert fields["Name"]["required"] and fields["Email"]["required"] and fields["Location"]["required"]
    assert not fields["Anything else?"]["required"]
    assert mapped["autofill"]["fields"] == ["Name", "Email"]
    saved = applications.find_application(root, app_id)
    assert saved["posting"]["kind"] == "full" and saved["deadline"] is None
    assert api.get(f"/api/applications/{app_id}").json()["posting"]["text"].startswith("Software Intern")
