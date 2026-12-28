"""One-click preparation through the production routes, a synthetic form and a fake model."""

from __future__ import annotations

import json
import re
import threading
from collections import Counter

import pytest
from pypdf import PdfReader

import test_ai_foundation as foundation
from conftest import mock_form
from student_workspace import (
    applications,
    drafting,
    form_fill,
    form_scan,
    personal_details,
    preparation,
    state,
    submissions,
)
from student_workspace.preparation import _step
from student_workspace.state import WorkspaceStateError, atomic_json, read_json
from student_workspace.studio import tailoring
from student_workspace.studio.store import Studio
from test_ai_foundation import BASE, client, connect, message, post

root = foundation.root
wire = foundation.wire

FORM = b"""<!doctype html>
<body>
<form action="/receipt" method="post" enctype="multipart/form-data">
  <label>Why are you interested in this role? <textarea name="why" required></textarea></label>
  <label>Which lab instrument did you calibrate most recently?
    <textarea name="instrument" required></textarea></label>
  <label>Which project would you bring to the team? <textarea name="project" required></textarea></label>
  <label>Anything else you would like to share? <textarea name="extra"></textarea></label>
  <label>Home address <textarea name="address"></textarea></label>
  <label>Resume <input type="file" name="resume" required></label>
  <label>Cover letter <input type="file" name="letter"></label>
  <button type="submit">Submit application</button>
</form>
</body>"""
POSTING = "Synthetic sensor software intern. Python, bench testing and data logging. Include a cover letter."
WHY = "I enjoy building reliable data loggers for bench experiments."
ADDRESS = "47 Synthetic Needle Place\nFictional Borough"
READERS = ("resume_audience_reader", "resume_critical_reader")


class Model:
    """Answers each request by its output format, as the real model's structured output would."""

    def __init__(self, wire, plan):
        self.wire = wire
        self.plan = plan
        self.answers = {"Why are you interested": WHY, "Which lab instrument": "A synthetic oscilloscope."}
        self.answers["Which project"] = "The synthetic sensor rig."
        self.limit: set[str] = set()
        self.hold: dict[str, tuple[threading.Event, threading.Event]] = {}
        self.count: Counter[str] = Counter()

    def __bool__(self):
        return True

    def held(self, name):
        entered, release = threading.Event(), threading.Event()
        self.hold[name] = (entered, release)
        return entered, release

    def reply(self, body):
        name = body["text"]["format"]["name"]
        self.count[name] += 1
        if name in self.hold:
            entered, release = self.hold[name]
            entered.set()
            assert release.wait(60)
        if name in self.limit:
            return "limit"
        if name == "resume_author":
            return message(self.plan)
        if name in READERS:
            return message({"findings": []})
        if name == "application_document":
            self.document_material = json.loads(body["input"][0]["content"][0]["text"])
            return message({"title": "Cover letter", "text": "# Cover letter\nI log sensor data carefully."})
        if name == "application_answers":
            questions = json.loads(body["input"][0]["content"][0]["text"])["questions"]
            rows = [
                {"id": row["id"], "text": text}
                for row in questions
                for start, text in self.answers.items()
                if row["label"].startswith(start)
            ]
            return message({"answers": rows, "warnings": []})
        if name == "form_labels":
            return message({"labels": []})
        raise AssertionError(f"unexpected model request {name}")


def pinned_resume(root, name="Lab"):
    """A pinned one-bullet Studio version, and a plan that rewords its bullet."""
    with Studio(root) as studio:
        _resume_id, version_id = studio.create_resume(
            name, header={"name": "Sample Applicant", "contact": []}
        )
        section = studio.add_section(version_id, "Projects", "project")
        entry = studio.create_entry("project", "Synthetic Sensor Rig")
        studio.add_entry_to_section(section, entry)
        bullet = studio.add_bullet(version_id, entry, "Logged 40 readings a second.")
        studio.set_pinned(version_id, True)
        original = studio.version(version_id)
    text = "Logged 40 sensor readings a second with Python."
    plan = {
        "sections": [
            {
                "id": section,
                "entries": [
                    {"id": entry, "bullets": [{"id": bullet, "text": text, "evidence": [], "addresses": []}]}
                ],
            }
        ],
        "questions": [],
    }
    return version_id, original, plan


@pytest.fixture
def setup(root, wire, monkeypatch):
    monkeypatch.setattr(preparation, "_fetch_posting", lambda _root, _url: {"text": POSTING})
    version_id, original, plan = pinned_resume(root)
    model = Model(wire, plan)
    wire.output = model
    with mock_form(FORM) as site:
        try:
            yield client(root), model, site, version_id, original
        finally:
            # A failed test never leaves a worker waiting on a held model call.
            for _entered, release in model.hold.values():
                release.set()
            manager = preparation.manager_for(root)
            for app_id in list(manager._threads):
                manager.wait(app_id, timeout=60)


def jobs(root):
    return preparation.manager_for(root)


def route(app_id, action=""):
    return f"/api/applications/{app_id}/preparation" + (f"/{action}" if action else "")


def create(api, site, **extra):
    return post(
        api, "/api/applications", {"title": "Synthetic sensor role", "link": site.url + "/apply", **extra}
    )


def finished(api, root, app_id):
    jobs(root).wait(app_id)
    result = api.get(route(app_id)).json()
    assert result["job"]["active"] is False
    return result["job"]


def step(job, identifier):
    return next(row for row in job["steps"] if row["id"] == identifier)


def test_auto_start_prepares_one_package_for_review_and_never_confirms(root, setup):
    api, model, site, version_id, original = setup
    connect(api)
    detail = post(
        api, "/api/personal-details/home_address", {"revision": None, "value": ADDRESS, "may_include": True}
    )
    assert detail["revision"]
    assert post(api, "/api/preparation/settings", {"auto_prepare": True}) == {"auto_prepare": True}
    held, release = model.held("resume_author")
    app = create(api, site)
    app_id = app["application_id"]
    assert held.wait(60)
    running = api.get(route(app_id)).json()["job"]
    assert running["status"] == "running" and running["active"] and running["trigger"] == "automatic"
    # Starting again, or reading, returns the one job.
    assert post(api, route(app_id, "start"))["job"]["job_id"] == running["job_id"]
    release.set()
    job = finished(api, root, app_id)
    assert job["status"] == "ready_for_review", job
    assert job["questions"] == [] and job["error"] is None and job["paused"] is None
    assert {row["status"] for row in job["steps"]} <= {"done", "skipped"}
    assert job["progress"] == {"done": 8, "total": 8}
    assert post(api, route(app_id, "start"))["job"]["job_id"] == job["job_id"]

    tailored = job["links"]["resume_version"]["version_id"]
    assert tailored != version_id
    with Studio(root) as studio:
        assert studio.version(version_id) == original
    record = applications.find_application(root, app_id)
    assert record["resume"]["version_id"] == tailored
    assert record["posting"]["text"] == POSTING

    current = drafting.read(root, app_id)
    package = current["package"]
    fields = {row["name"]: row for row in package["fields"]}
    assert package["answers"][fields["why"]["id"]] == WHY
    assert package["answers"][fields["address"]["id"]] == "{{home_address}}"
    assert not package["answers"].get(fields["extra"]["id"])
    pdf = job["links"]["resume_pdf"]
    assert pdf.endswith(".pdf") and (root / pdf).is_file()
    assert pdf in [row["path"] for row in package["files"]]
    assert package["uploads"][fields["resume"]["id"]] == [pdf]
    assert job["links"]["package_hash"] == current["hash"]
    assert current["confirmed"] is False
    assert submissions.list_submissions(root, record) == []
    document = api.get(f"/api/applications/{app_id}/drafting/document").json()["document"]
    assert document["origin"] == "ai" and "sensor data" in document["text"]

    payloads = json.dumps([body for _auth, body in model.wire.calls])
    for line in ADDRESS.splitlines():
        assert line not in payloads
    assert model.count["resume_author"] == 1 and model.count["application_answers"] == 1

    summary = api.get(f"/api/applications/{app_id}").json()["preparation"]
    assert summary["job_id"] == job["job_id"] and summary["status"] == "ready_for_review"
    listed = next(
        row for row in api.get("/api/applications").json()["applications"] if row["application_id"] == app_id
    )
    assert listed["preparation"] == summary


def test_reading_never_starts_and_writes_need_the_request_header(root, setup):
    api, model, site, _version_id, _original = setup
    connect(api)
    app_id = create(api, site)["application_id"]
    post(api, "/api/preparation/settings", {"auto_prepare": True})
    for path in (
        f"/api/applications/{app_id}",
        "/api/applications",
        "/api/applications?for_home=true",
        route(app_id),
        f"/api/applications/{app_id}/drafting",
    ):
        assert api.get(path).status_code == 200
    assert api.get(route(app_id)).json() == {"job": None, "auto_prepare": True, "ai_connected": True}
    assert api.get(f"/api/applications/{app_id}").json()["preparation"] is None
    refused = api.post(route(app_id, "start"), json={}, headers={"origin": BASE})
    assert refused.status_code == 403
    refused = api.post("/api/preparation/settings", json={"auto_prepare": False}, headers={"origin": BASE})
    assert refused.status_code == 403
    assert api.get(route(app_id)).json()["job"] is None
    assert model.wire.calls == []
    # An application recorded as already submitted is not prepared.
    done = create(api, site, title="Already sent", applied_on="2026-12-01")
    assert api.get(route(done["application_id"])).json()["job"] is None


def test_job_view_waits_for_an_application_record_write(root, setup, monkeypatch):
    api, _model, site, _version_id, _original = setup
    app_id = create(api, site)["application_id"]
    manager = jobs(root)
    status = manager.provider.status
    read_record = applications._read_record
    started = threading.Event()
    reading = threading.Event()
    result = []

    def observed_status():
        started.set()
        return status()

    def observed_read(*args):
        reading.set()
        return read_record(*args)

    monkeypatch.setattr(manager.provider, "status", observed_status)
    monkeypatch.setattr(applications, "_read_record", observed_read)
    request = threading.Thread(target=lambda: result.append(api.get(route(app_id))))
    try:
        with state.workspace_lock(root, applications.FOLDER):
            request.start()
            assert started.wait(5)
            assert not reading.wait(0.2)
    finally:
        request.join(10)
    assert reading.is_set()
    assert result[0].status_code == 200 and result[0].json()["job"] is None


def test_without_ai_nothing_starts_and_a_started_job_pauses_only_the_ai_steps(root, setup):
    api, model, site, _version_id, _original = setup
    post(api, "/api/preparation/settings", {"auto_prepare": True})
    app_id = create(api, site)["application_id"]
    assert api.get(route(app_id)).json()["job"] is None
    started = post(api, route(app_id, "start"))
    assert started["ai_connected"] is False
    job = finished(api, root, app_id)
    assert job["status"] == "paused" and job["paused"]["reason"] == "disconnected"
    assert job["paused"]["actions"] == ["reconnect", "open_workspace"]
    assert {step(job, key)["status"] for key in ("posting", "form_scan", "resume_choice")} == {"done"}
    assert job["paused"]["steps"] == ["tailor", "documents", "answers", "attach", "package"]
    assert drafting.read(root, app_id)["package"] is not None
    assert model.wire.calls == []


def test_required_unknowns_are_asked_together_and_answering_resumes(root, setup):
    api, model, site, _version_id, _original = setup
    connect(api)
    del model.answers["Which lab instrument"], model.answers["Which project"]
    app_id = create(api, site)["application_id"]
    post(api, route(app_id, "start"))
    job = finished(api, root, app_id)
    assert job["status"] == "waiting_for_student"
    asked = {row["label"].split("?")[0] for row in job["questions"]}
    assert asked == {
        "Which lab instrument did you calibrate most recently",
        "Which project would you bring to the team",
    }
    assert step(job, "package")["status"] == "blocked"
    assert job["resume"] == {
        "available": False,
        "count": 1,
        "steps": ["package"],
        "paid_calls_expected": 0,
        "reason": "missing_answer",
    }
    instrument, project = sorted(job["questions"], key=lambda row: row["label"])
    view = post(
        api, route(app_id, "answer"), {"blocker_id": instrument["id"], "value": "A bench multimeter."}
    )
    assert view["job"]["status"] == "waiting_for_student" and len(view["job"]["questions"]) == 1
    post(api, route(app_id, "answer"), {"blocker_id": project["id"], "do_myself": True})
    job = finished(api, root, app_id)
    assert job["status"] == "ready_for_review" and job["questions"] == []
    answers = drafting.read(root, app_id)["package"]["answers"]
    assert answers[instrument["field_id"]] == "A bench multimeter."
    assert answers[project["field_id"]] == drafting.STUDENT
    assert model.count["application_answers"] == 1


def test_answering_the_last_question_on_the_page_makes_it_ready(root, setup):
    api, model, site, _version_id, _original = setup
    connect(api)
    del model.answers["Which lab instrument"]
    app_id = create(api, site)["application_id"]
    post(api, route(app_id, "start"))
    job = finished(api, root, app_id)
    assert job["status"] == "waiting_for_student"
    base = f"/api/applications/{app_id}/drafting"
    current = api.get(base).json()
    answers = {job["questions"][0]["field_id"]: "A bench multimeter."}
    files = [row["path"] for row in current["package"]["files"]]
    post(api, base + "/edit", {"binding": current["hash"], "answers": answers, "files": files})
    job = api.get(route(app_id)).json()["job"]
    assert job["status"] == "ready_for_review" and job["resume"]["steps"] == ["package"]
    record = applications.find_application(root, app_id)
    assert preparation.summary(root, record)["status"] == "ready_for_review"
    assert preparation.summary(root, record)["confirmed"] is drafting.read(root, app_id)["confirmed"]
    assert preparation.summary(root, {**record, "status": "submitted"}) is None  # Nothing left to ask.


def test_student_edit_during_drafting_is_kept_and_the_draft_is_recoverable(root, setup):
    api, model, site, _version_id, _original = setup
    connect(api)
    app_id = create(api, site)["application_id"]
    held, release = model.held("application_answers")
    post(api, route(app_id, "start"))
    assert held.wait(120)
    base = f"/api/applications/{app_id}/drafting"
    current = api.get(base).json()
    why = next(row["id"] for row in current["package"]["fields"] if row["name"] == "why")
    mine = "My own reason, written while preparation ran."
    post(api, base + "/edit", {"binding": current["hash"], "answers": {why: mine}, "files": []})
    release.set()
    job = finished(api, root, app_id)
    answers_step = step(job, "answers")
    assert answers_step["needs_review"]
    after = drafting.read(root, app_id)
    assert after["package"]["answers"][why] == mine
    recovered = [row for row in after["recovery"] if row["reason"] == "edited_during_preparation"]
    assert [(row["target_field_id"], row["value"]) for row in recovered] == [(why, WHY)]
    assert answers_step["produced"]["suggestions"] == len(recovered)
    assert "1 drafted answer was kept" in answers_step["message"]
    fields = {row["name"]: row["id"] for row in after["package"]["fields"]}
    assert after["package"]["answers"][fields["instrument"]] == model.answers["Which lab instrument"]
    assert after["package"]["answers"][fields["project"]] == model.answers["Which project"]
    assert job["status"] == "ready_for_review" and not job["questions"]
    assert job["links"]["resume_pdf"] in [row["path"] for row in after["package"]["files"]]


@pytest.mark.parametrize("authorization", [None, True, False])
def test_unrelated_edit_during_drafting_keeps_the_local_address_placeholder(
    root, setup, monkeypatch, authorization
):
    api, model, site, _version_id, _original = setup
    connect(api)
    post(api, "/api/personal-details/home_address", {"revision": None, "value": ADDRESS, "may_include": True})
    app_id = create(api, site)["application_id"]
    held, release = model.held("application_answers")
    post(api, route(app_id, "start"))
    assert held.wait(120)
    base = f"/api/applications/{app_id}/drafting"
    current = api.get(base).json()
    fields = {row["name"]: row["id"] for row in current["package"]["fields"]}
    post(api, base + "/edit", {"binding": current["hash"], "answers": {fields["extra"]: "My note."}})
    if authorization is not None:
        merge = drafting._keep_newer

        def changed_details(*args):
            details = personal_details.load(root)
            personal_details.save(
                root,
                "home_address",
                {
                    "revision": details.revision,
                    "value": "15 Synthetic Meadow Road",
                    "may_include": authorization,
                },
            )
            return merge(*args)

        monkeypatch.setattr(drafting, "_keep_newer", changed_details)
    release.set()
    assert finished(api, root, app_id)["status"] == "ready_for_review"
    after = drafting.read(root, app_id)
    expected = drafting.STUDENT if authorization is False else "{{home_address}}"
    assert after["package"]["answers"][fields["address"]] == expected
    assert after["package"]["details_revision"] == personal_details.load(root).revision
    assert not after["recovery"]


@pytest.mark.parametrize("replace_job", [False, True])
def test_stalled_answers_pause_and_late_response_cannot_write(root, setup, monkeypatch, replace_job):
    api, model, site, _version_id, _original = setup
    connect(api)
    app_id = create(api, site)["application_id"]
    held, release = model.held("application_answers")
    provider = jobs(root).provider
    respond = provider.respond
    returned = threading.Event()

    def observed(source, body):
        stalled = body["text"]["format"]["name"] in model.hold
        result = respond(source, body)
        if stalled:
            returned.set()
        return result

    monkeypatch.setattr(provider, "respond", observed)
    monkeypatch.setattr(preparation, "PROVIDER_TIMEOUT", 2, raising=False)
    post(api, route(app_id, "start"))
    assert held.wait(30)
    # All write locks must be available while the provider is waiting.
    for lock in (f"preparation-write-{app_id}", "application-drafting", preparation.STATE_LOCK):
        with state.workspace_lock(root, lock, wait=0):
            pass
    jobs(root).wait(app_id, timeout=5)
    assert not jobs(root).active(app_id)
    job = finished(api, root, app_id)
    assert job["paused"]["reason"] == "provider_error"
    assert job["resume"] == {
        "available": True,
        "count": 2,
        "steps": ["answers", "package"],
        "paid_calls_expected": 1,
        "reason": "provider_error",
    }
    current = drafting.read(root, app_id)
    why = next(row["id"] for row in current["package"]["fields"] if row["name"] == "why")
    post(
        api,
        f"/api/applications/{app_id}/drafting/edit",
        {"binding": current["hash"], "answers": {why: "My answer after the timeout."}},
    )
    before = drafting.read(root, app_id)
    old_attempt = job_file(root, app_id).read_bytes()
    model.hold.clear()
    if replace_job:
        post(api, route(app_id, "cancel"), {"job_id": job["job_id"]})
        new_job = post(api, route(app_id, "start"))["job"]
        assert new_job["job_id"] != job["job_id"]
        assert finished(api, root, app_id)["status"] == "ready_for_review"
        before = drafting.read(root, app_id)
        old_attempt = job_file(root, app_id).read_bytes()
    release.set()
    assert returned.wait(5)
    reopened = post(api, route(app_id, "start"))["job"]
    assert reopened["job_id"] == (new_job if replace_job else job)["job_id"]
    assert drafting.read(root, app_id)["hash"] == before["hash"]
    assert job_file(root, app_id).read_bytes() == old_attempt
    if not replace_job:
        post(api, route(app_id, "retry"), {"job_id": job["job_id"]})
    assert finished(api, root, app_id)["status"] == "ready_for_review"
    assert drafting.read(root, app_id)["package"]["answers"][why] == "My answer after the timeout."
    assert model.count["application_answers"] == 2
    assert model.count["resume_author"] == model.count["application_document"] == 1
    # The letter is written from the résumé, without the student's contact details.
    assert "Synthetic Sensor Rig" in json.dumps(model.document_material["resume"])


def test_resume_refreshes_the_pdf_after_a_student_edits_the_tailored_version(root, setup):
    api, model, site, _version_id, _original = setup
    connect(api)
    app_id = create(api, site)["application_id"]
    post(api, route(app_id, "start"))
    job = finished(api, root, app_id)
    spent = model.count.copy()
    version_id = job["links"]["resume_version"]["version_id"]
    with Studio(root) as studio:
        studio.set_header(version_id, {"name": "Edited Synthetic Applicant", "contact": []})
    view = api.get(route(app_id)).json()["job"]
    assert view["resume"]["steps"] == ["attach", "package"]
    assert view["resume"]["paid_calls_expected"] == 0
    assert step(view, "attach")["status"] == "stale"
    assert step(view, "attach")["input_revision"]["version_sha256"]
    assert model.count == spent
    post(api, route(app_id, "retry"), {"job_id": job["job_id"]})
    refreshed = finished(api, root, app_id)
    assert not refreshed["resume"]["available"]
    assert refreshed["links"]["resume_pdf"] != job["links"]["resume_pdf"]
    text = " ".join(page.extract_text() for page in PdfReader(root / refreshed["links"]["resume_pdf"]).pages)
    assert "Edited Synthetic Applicant" in text
    assert model.count == spent


def test_resume_rechecks_only_the_package_when_an_existing_answer_is_edited(root, setup):
    api, model, site, _version_id, _original = setup
    connect(api)
    app_id = create(api, site)["application_id"]
    post(api, route(app_id, "start"))
    job = finished(api, root, app_id)
    spent = model.count.copy()
    current = drafting.read(root, app_id)
    field_id = next(row["id"] for row in current["package"]["fields"] if row["name"] == "why")
    mine = "My revised answer about this synthetic project."
    post(
        api,
        f"/api/applications/{app_id}/drafting/edit",
        {"binding": current["hash"], "answers": {field_id: mine}},
    )
    view = api.get(route(app_id)).json()["job"]
    assert view["resume"]["steps"] == ["package"]
    assert view["resume"]["paid_calls_expected"] == 0
    assert mine not in json.dumps(view)
    post(api, route(app_id, "retry"), {"job_id": job["job_id"]})
    assert finished(api, root, app_id)["status"] == "ready_for_review"
    assert drafting.read(root, app_id)["package"]["answers"][field_id] == mine
    assert model.count == spent


def test_resume_asks_about_a_required_answer_the_student_cleared(root, setup):
    api, model, site, _version_id, _original = setup
    connect(api)
    app_id = create(api, site)["application_id"]
    post(api, route(app_id, "start"))
    job = finished(api, root, app_id)
    spent = model.count.copy()
    current = drafting.read(root, app_id)
    field_id = next(row["id"] for row in current["package"]["fields"] if row["name"] == "why")
    post(
        api,
        f"/api/applications/{app_id}/drafting/edit",
        {"binding": current["hash"], "answers": {field_id: ""}},
    )
    view = api.get(route(app_id)).json()["job"]
    assert view["resume"]["steps"] == ["answers", "package"]
    assert view["resume"]["paid_calls_expected"] == 0
    post(api, route(app_id, "retry"), {"job_id": job["job_id"]})
    waiting = finished(api, root, app_id)
    assert waiting["status"] == "waiting_for_student"
    assert waiting["questions"][0]["field_id"] == field_id
    assert drafting.read(root, app_id)["package"]["answers"][field_id] == ""
    assert model.count == spent


def test_unreadable_posting_reports_source_action_and_keeps_form_work(root, setup, monkeypatch):
    api, _model, site, _version_id, _original = setup
    connect(api)
    app_id = create(api, site)["application_id"]

    def unreadable(*_args):
        raise WorkspaceStateError("Synthetic source is unreachable.")

    monkeypatch.setattr(preparation, "_fetch_posting", unreadable)
    post(api, route(app_id, "start"))
    job = finished(api, root, app_id)
    assert job["error"]["reason"] == "bad_source"
    assert job["error"]["step"] == "posting"
    assert job["error"]["actions"] == ["edit_source", "fill_myself", "retry"]
    assert step(job, "form_scan")["status"] == "done"
    assert drafting.read(root, app_id)["package"]


def test_the_resume_the_student_chooses_is_the_one_that_is_sent(root, setup):
    api, model, site, version_id, _original = setup
    connect(api)
    with Studio(root) as studio:
        other = studio.new_version(version_id)

    def sent():
        package = drafting.read(root, app_id)["package"]
        (path,) = [item["path"] for item in package["files"]]
        assert [path] in package["uploads"].values()
        return package["resume"]["version_id"]

    # Chosen while the app still tailors: the tailored version is only offered.
    app_id = create(api, site)["application_id"]
    held, release = model.held("resume_author")
    post(api, route(app_id, "start"))
    assert held.wait(60)
    post(api, f"/api/applications/{app_id}/resume", {"version_id": other})
    release.set()
    job = finished(api, root, app_id)
    tailored = step(job, "tailor")["produced"]["version_id"]
    assert tailored != other and sent() == other
    assert step(job, "attach")["message"] == "Attached the résumé you chose to the package."

    # Chosen afterwards: the attached PDF follows at once.
    post(api, f"/api/applications/{app_id}/resume", {"version_id": tailored})
    assert sent() == tailored


def test_a_letter_the_student_edits_is_not_out_of_date(root, setup):
    api, _model, site, _version_id, _original = setup
    connect(api)
    app_id = create(api, site)["application_id"]
    post(api, route(app_id, "start"))
    assert step(finished(api, root, app_id), "documents")["status"] == "done"
    letter = {"title": "Cover letter", "text": "My own words.", "source": None}
    post(api, f"/api/applications/{app_id}/drafting/document/save", letter)
    assert step(api.get(route(app_id)).json()["job"], "documents")["status"] == "done"


def test_an_unmarked_resume_is_a_starting_point_until_one_is_marked(root, setup):
    _api, _model, _site, version_id, _original = setup
    with Studio(root) as studio:
        studio.set_pinned(version_id, False)
        studio.create_resume("Blank", header={"name": "Sample Applicant", "contact": []})
        tailored = studio.new_version(version_id, purpose="For one job")
    app = applications.start_application(root, title="One job")
    applications.link_resume(root, app["application_id"], tailored, label="For one job")
    # Not the empty one, and not the version made for an application.
    assert [row["id"] for row in tailoring.options(root)] == [version_id]


def test_retry_goes_on_once_a_starting_resume_exists(root, setup):
    api, _model, site, version_id, _original = setup
    connect(api)
    with Studio(root) as studio:
        studio.set_archived(studio.version(version_id)["resume_id"], True)
    app_id = create(api, site)["application_id"]
    post(api, route(app_id, "start"))
    job = finished(api, root, app_id)
    assert job["status"] == "waiting_for_student" and step(job, "resume_choice")["status"] == "blocked"
    # A résumé to choose is no question of the form's, so Home never calls it one.
    record = applications.find_application(root, app_id)
    assert preparation.summary(root, record)["questions"] == 0

    with Studio(root) as studio:
        studio.set_archived(studio.version(version_id)["resume_id"], False)
    post(api, route(app_id, "retry"), {"job_id": job["job_id"]})
    job = finished(api, root, app_id)
    assert step(job, "resume_choice")["status"] == step(job, "tailor")["status"] == "done"


def test_a_model_answer_for_a_replaced_posting_is_not_saved(root, setup):
    api, model, site, _version_id, _original = setup
    connect(api)
    app_id = create(api, site)["application_id"]
    held, release = model.held("application_answers")
    post(api, route(app_id, "start"))
    assert held.wait(30)
    post(api, f"/api/applications/{app_id}/posting", {"text": "A new synthetic research posting."})
    release.set()
    job = finished(api, root, app_id)
    assert job["error"]["step"] == "answers"
    assert not drafting.read(root, app_id)["package"]["answers"]
    assert "posting" in job["resume"]["steps"]


def test_cancel_mid_run_leaves_no_later_writes(root, setup):
    api, model, site, _version_id, _original = setup
    connect(api)
    app_id = create(api, site)["application_id"]
    held, release = model.held("resume_author")
    post(api, route(app_id, "start"))
    assert held.wait(120)
    cancelled = post(api, route(app_id, "cancel"))["job"]
    assert cancelled["status"] == "cancelled" and cancelled["cancel_requested"] is True
    assert step(cancelled, "tailor")["status"] == "pending"
    record = applications.find_application(root, app_id)
    job_file = applications.application_folder(root, record["path"]) / ".drafting" / "preparation.json"
    before = job_file.read_bytes()
    package_before = drafting.read(root, app_id)["hash"]
    with Studio(root) as studio:
        versions = len(studio.resumes()[0]["versions"])
    release.set()
    job = finished(api, root, app_id)
    assert job_file.read_bytes() == before
    assert job["status"] == "cancelled" and job["cancel_requested"] is False
    assert read_json(tailoring._path(root, app_id), {}) == {}
    assert drafting.read(root, app_id)["hash"] == package_before
    assert api.get(f"/api/applications/{app_id}/drafting/document").json()["document"] is None
    with Studio(root) as studio:
        assert len(studio.resumes()[0]["versions"]) == versions
    assert all(model.count[name] == 0 for name in (*READERS, "application_answers", "application_document"))
    # Starting again replaces the cancelled job with a new one.
    restarted = post(api, route(app_id, "start"))["job"]
    assert restarted["job_id"] != job["job_id"]
    assert finished(api, root, app_id)["status"] == "ready_for_review"


def test_usage_limit_pauses_then_restart_interrupts_and_retry_skips_finished_ai(root, setup):
    api, model, site, _version_id, _original = setup
    connect(api)
    app_id = create(api, site)["application_id"]
    model.limit.add("application_answers")
    post(api, route(app_id, "start"))
    job = finished(api, root, app_id)
    assert job["status"] == "paused" and job["paused"]["reason"] == "usage_limit"
    assert job["paused"]["steps"] == ["answers", "package"]
    assert {step(job, key)["status"] for key in ("tailor", "documents", "attach")} == {"done"}
    spent = Counter(model.count)

    # The app closed while answers were being drafted.
    record = applications.find_application(root, app_id)
    job_file = applications.application_folder(root, record["path"]) / ".drafting" / "preparation.json"
    stored = json.loads(job_file.read_text(encoding="utf-8"))
    stored["status"] = "running"
    next(row for row in stored["steps"] if row["id"] == "answers")["status"] = "running"
    job_file.write_text(json.dumps(stored), encoding="utf-8")
    assert preparation.recover(root) == [app_id]
    interrupted = api.get(route(app_id)).json()["job"]
    assert interrupted["status"] == "interrupted" and step(interrupted, "answers")["status"] == "failed"
    assert preparation.recover(root) == []

    model.limit.clear()
    post(api, route(app_id, "retry"))
    job = finished(api, root, app_id)
    assert job["status"] == "ready_for_review", job
    for name in ("resume_author", *READERS, "application_document"):
        assert model.count[name] == spent[name], name
    assert model.count["application_answers"] > spent["application_answers"]
    with pytest.raises(Exception, match="already finished"):
        jobs(root).retry(app_id)


# ---------- review regressions ----------

UNLABELED_FORM = b"""<!doctype html>
<body>
<form action="/receipt" method="post">
  <label>Why are you interested in this role? <textarea name="why"></textarea></label>
  <select placeholder="Street address">
    <option value="">Choose</option>
    <option value="12 Synthetic Lantern Row">Saved address A</option>
  </select>
  <select placeholder="Preferred start">
    <option value="term-code-ZX9">Next spring</option>
  </select>
  <button type="submit">Submit application</button>
</form>
</body>"""


class Crash(BaseException):
    """The app closing in the middle of a step: nothing in the worker handles it."""


def job_file(root, app_id):
    record = applications.find_application(root, app_id)
    return applications.application_folder(root, record["path"]) / ".drafting" / "preparation.json"


def form_requests(model):
    return [body for _auth, body in model.wire.calls if body["text"]["format"]["name"] == "form_labels"]


def test_labeling_never_sends_private_controls_or_option_values(root, setup):
    api, model, _site, _version_id, _original = setup
    connect(api)
    with mock_form(UNLABELED_FORM) as form:
        app_id = create(api, form)["application_id"]
        post(api, route(app_id, "start"))
        finished(api, root, app_id)
    # The private address control reaches no request; labeling sees no option text at all.
    payloads = json.dumps([body for _auth, body in model.wire.calls])
    assert "Synthetic Lantern" not in payloads
    labeling = json.dumps(form_requests(model))
    assert "Preferred start" in labeling
    assert "Next spring" not in labeling and "term-code-ZX9" not in labeling
    assert "Saved address A" not in labeling


CHOICES_FORM = """<!doctype html>
<body>
<form action="/receipt" method="post">
  <label>Why are you interested in this role? <textarea name="why"></textarea></label>
  <select placeholder="Preferred start">
    <option value="a">Next spring</option>
    <option value="b">88 Synthetic Harbor Lane</option>
  </select>
  <label>How did you hear about us? <select name="source">
    <option value="">Select...</option>
    <option value="1">Career fair</option>
    <option value="2">Online posting</option>
    <option value="3">Referral</option>
  </select></label>
  <label>Are you available for the full summer? <select name="summer">
    <option value="y">Yes</option>
    <option value="n">No</option>
  </select></label>
  <label>Which office do you prefer? <select name="office">
    <option>Remote</option><option>Hybrid</option><option>On-site</option>
  </select></label>
  <label>Expected salary band <select name="salary">
    <option>$40,000–$50,000</option><option>$50,000–$60,000</option><option>$60,000+</option>
  </select></label>
  <label>Graduation month <select name="grad_month">
    <option>May</option><option>June</option><option>December</option>
  </select></label>
  <label>Graduation year <select name="grad_year">
    <option>2026</option><option>2027</option><option>2028</option>
  </select></label>
  <label>Years of experience <select name="experience">
    <option>0-1 years</option><option>2-4 years</option><option>7+ years</option>
  </select></label>
  <label>Preferred schedule <select name="schedule">
    <option>Full-time</option><option>Part-time</option><option>12 rue des Lilas Synthétiques</option>
  </select></label>
  <label>Preferred season <select name="season">
    <option>Summer</option><option>Fall</option><option>15 de marzo de 2005</option>
  </select></label>
  <label>Which option applies? <select name="applies">
    <option>Yes</option><option>No</option><option>ZX-4471-9930</option>
  </select></label>
  <label>Preferred term <select name="term">
    <option>Spring</option><option>１２３４５６７８</option>
  </select></label>
  <label>Where are you based? <select name="based">
    <option>Synthetic Falls</option><option>Fictional Bay</option>
  </select></label>
  <label>Follow-up preference <select name="follow">
    <option>Yes</option><option>No</option><option>{{email}}</option>
  </select></label>
  <label>Year of birth <select name="birth_year">
    <option>2004</option><option>2005</option>
  </select></label>
  <button type="submit">Submit application</button>
</form>
</body>""".encode()
# Text that never reaches a model request, as it is and as JSON escapes it.
WITHHELD = (
    "88 Synthetic Harbor",
    "rue des Lilas",
    "marzo",
    "ZX-4471",
    "12345678",
    "１２３４５６７８",
    "\\uff11\\uff12\\uff13",
    "Synthetic Falls",
    "Fictional Bay",
    "{{email}}",
    "2004",
    "$50,000–$60,000",
    "7+ years",
    "Online posting",
)
ANSWER_FORMATS = {
    "How did you hear about us?": "referral",
    "Are you available for the full summer?": "yes or no",
    "Which office do you prefer?": "hybrid",
    "Expected salary band": "salary",
    "Graduation month": "graduation",
    "Graduation year": "graduation",
    "Years of experience": "years",
    "Preferred season": "season",
    "Preferred term": "term",
}
OWN_WORDS = (
    "Preferred schedule",
    "Which option applies?",
    "Where are you based?",
    "Follow-up preference",
    "Year of birth",
)
CHOSEN = {
    "source": "Career fair",
    "summer": "Yes",
    "office": "Hybrid",
    "salary": "$50,000–$60,000",
    "grad_month": "June",
    "grad_year": "2027",
    "experience": "2-4 years",
    # Options never sent: the model's own words are matched to an option locally.
    "schedule": "Part-time",
    "season": "Fall",
    "based": "Synthetic Falls",
    # No option fits, or the answer is a placeholder: the student picks.
    "applies": drafting.STUDENT,
    "follow": drafting.STUDENT,
}
# The scanner before 0.8.0 read a label's whole text, so a dropdown nested in it added its options.
OLD_READ_FIELDS = (
    form_scan.READ_FIELDS.replace(
        "references.map(id => referenceText(id, el)).filter(Boolean).join(' ')",
        "references.map(id => root.getElementById(id)?.textContent).join(' ')",
    )
    .replace(
        "Array.from(el.labels || [], part => labelWords(el, part)).join(' ')",
        "Array.from(el.labels || [], part => part.textContent).join(' ')",
    )
    .replace("        question: label,\n", "")
)


def choose(model):
    model.answers.update(
        {
            "How did you hear": "Career fair",
            "Are you available": "Yes",
            "Which office": "Hybrid",
            "Expected salary": "$50,000–$60,000",
            "Graduation month": "June",
            "Graduation year": "2027",
            "Years of experience": "2-4 years",
            "Preferred schedule": "Part-time.",
            "Preferred season": "fall",
            "Which option applies": "Maybe",
            "Where are you based": "Synthetic Falls",
            "Follow-up preference": "{{email}}",
        }
    )


def scanner(monkeypatch, which):
    assert OLD_READ_FIELDS != form_scan.READ_FIELDS
    if which == "pre-upgrade":
        monkeypatch.setattr(form_scan, "READ_FIELDS", OLD_READ_FIELDS)


def assert_choices_vetted(model, package):
    by_name = {row["name"]: row for row in package["fields"]}
    payloads = json.dumps([body for _auth, body in model.wire.calls], ensure_ascii=False)
    # Short numeric options can occur by chance inside a random application identifier.
    payloads = re.sub(r"\bapp_[0-9a-f]{16}\b", "<application id>", payloads)
    for text in WITHHELD:
        at = payloads.find(text)
        assert at == -1, (text, payloads[max(0, at - 400) : at + 100])
    labeling = json.dumps(form_requests(model))
    assert "Preferred start" in labeling and "Next spring" not in labeling
    asked = {row["label"]: row for request in answer_requests(model) for row in request["questions"]}
    for label, phrase in ANSWER_FORMATS.items():
        assert phrase in asked[label]["answer_format"].casefold(), label
    assert all("options" not in row for row in asked.values())
    for label in OWN_WORDS:
        assert "options" not in asked[label] and asked[label]["answer_in_own_words"], label
    answers = package["answers"]
    for name, chosen in CHOSEN.items():
        assert answers[by_name[name]["id"]] == chosen, name
    assert not answers.get(by_name["birth_year"]["id"])


def test_preparation_only_sends_app_owned_answer_formats(root, setup):
    api, model, _site, _version_id, _original = setup
    connect(api)
    post(api, "/api/personal-details/home_address", {"revision": None, "value": ADDRESS, "may_include": True})
    choose(model)
    with mock_form(CHOICES_FORM) as form:
        app_id = create(api, form)["application_id"]
        post(api, route(app_id, "start"))
        finished(api, root, app_id)
    assert_choices_vetted(model, drafting.read(root, app_id)["package"])


def test_manual_drafting_only_sends_app_owned_answer_formats(root, setup):
    api, model, _site, _version_id, _original = setup
    connect(api)
    post(api, "/api/personal-details/home_address", {"revision": None, "value": ADDRESS, "may_include": True})
    choose(model)
    with mock_form(CHOICES_FORM) as form:
        app_id = create(api, form)["application_id"]
        base = f"/api/applications/{app_id}/drafting"
        scanned = post(api, base + "/scan", {"url": form.url + "/apply"})
        drafted = post(api, base + "/draft", {**foundation.MODEL, "binding": scanned["hash"]})
    assert_choices_vetted(model, drafted["package"])


def test_grouped_checkbox_and_truncated_option_stay_local(root, setup):
    api, model, _site, _version_id, _original = setup
    connect(api)
    long_option = "X" * 1000 + "Synthetic option tail"
    html = f"""<form action="/receipt" method="post">
        <fieldset><legend>Which topic interests you?</legend>
          <label><input type="checkbox" name="topic" value="zx">Synthetic checkbox choice</label>
        </fieldset>
        <label>Preferred track <select name="track"><option>{long_option}</option></select></label>
        <label>Why are you interested? <textarea name="why"></textarea></label>
        <button type="submit">Submit application</button>
        </form>""".encode()
    with mock_form(html) as form:
        app_id = create(api, form)["application_id"]
        base = f"/api/applications/{app_id}/drafting"
        scanned = post(api, base + "/scan", {"url": form.url + "/apply"})
        package = post(api, base + "/draft", {**foundation.MODEL, "binding": scanned["hash"]})["package"]
    asked = json.dumps(answer_requests(model))
    assert "Synthetic checkbox choice" not in asked and "Synthetic option tail" not in asked
    by_name = {field["name"]: field for field in package["fields"]}
    assert "Synthetic checkbox choice" in by_name["topic"]["label"]
    assert package["answers"][by_name["topic"]["id"]] == drafting.STUDENT
    assert "Preferred track" in asked


def test_legacy_scan_requires_a_rescan_before_drafting(root, setup, monkeypatch):
    api, model, _site, _version_id, _original = setup
    connect(api)
    with mock_form(CHOICES_FORM) as form:
        app_id = create(api, form)["application_id"]
        base = f"/api/applications/{app_id}/drafting"
        with monkeypatch.context() as patch:
            scanner(patch, "pre-upgrade")
            scanned = post(api, base + "/scan", {"url": form.url + "/apply"})
        assert any("question" not in row for row in scanned["package"]["fields"])
        bad = post(api, base + "/draft", {**foundation.MODEL, "binding": scanned["hash"]}, status=400)
        assert "scan the form again" in bad["detail"].casefold()
        assert not form_requests(model) and not answer_requests(model)
        post(api, route(app_id, "start"))
        finished(api, root, app_id)
    assert answer_requests(model)


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ("Not Hybrid", drafting.STUDENT),
        ("Remotte", drafting.STUDENT),
        ("Hybrid", drafting.STUDENT),
        (" ＳＥＣＯＮＤ. ", drafting.STUDENT),
        (" ＲＥＭＯＴＥ. ", "Remote"),
    ],
)
def test_drafted_choice_requires_one_exact_match_and_keeps_its_value(root, setup, answer, expected):
    api, model, _site, _version_id, _original = setup
    connect(api)
    model.answers["Which office"] = answer
    model.answers["Do you have"] = "1"
    html = b"""<form action="/receipt" method="post">
        <label>Which office do you prefer? <select name="office" required>
          <option value="">Select...</option>
          <option value="first">Hybrid</option><option value="second">Hybrid</option>
          <option value="third">Remote</option>
        </select></label>
        <label>Do you have at least 2 years of experience with Python? <select name="python">
          <option value="1">Yes</option><option value="0">No</option>
        </select></label>
        <button type="submit">Submit application</button>
        </form>"""
    with mock_form(html) as form:
        app_id = create(api, form)["application_id"]
        base = f"/api/applications/{app_id}/drafting"
        scanned = post(api, base + "/scan", {"url": form.url + "/apply"})
        reviewed = post(api, base + "/draft", {**foundation.MODEL, "binding": scanned["hash"]})
    package = reviewed["package"]
    field = package["fields"][0]
    assert package["answers"][field["id"]] == expected
    assert form_fill._answer(field, field, "second") == "second"  # UI saved the duplicate label's value.
    assert form_fill._answer(field, field, "Remote") == "third"
    assert package["answers"][package["fields"][1]["id"]] == drafting.STUDENT


def test_auxiliary_question_gets_yes_no_format_before_experience(root, setup):
    api, model, _site, _version_id, _original = setup
    connect(api)
    html = b"""<form><label>Do you have at least 2 years of experience with Python?
      <select><option value="1">Yes</option><option value="0">No</option></select>
      </label></form>"""
    with mock_form(html) as form:
        app_id = create(api, form)["application_id"]
        base = f"/api/applications/{app_id}/drafting"
        scanned = post(api, base + "/scan", {"url": form.url + "/apply"})
        post(api, base + "/draft", {**foundation.MODEL, "binding": scanned["hash"]})
    assert "yes or no" in answer_requests(model)[0]["questions"][0]["answer_format"]


@pytest.mark.parametrize(
    ("controls", "asked", "withheld", "student_count"),
    [
        (
            '<label><input type="checkbox" name="topics" value="a">Synthetic topic A</label>'
            '<label><input type="checkbox" name="topics" value="b">Synthetic topic B</label>',
            [],
            ["Synthetic topic A", "Synthetic topic B"],
            0,  # Left empty, so the page asks the student.
        ),
        (
            '<div id="prompt">Preferred instrument</div>'
            '<div id="instrument" role="combobox" aria-labelledby="prompt instrument">'
            "Synthetic selected instrument</div>",
            ["Preferred instrument"],
            ["Synthetic selected instrument"],
            0,
        ),
        (
            '<div id="prompt">Preferred instrument</div>'
            '<div id="wrapper">Synthetic selected instrument'
            '<div role="combobox" aria-labelledby="prompt wrapper"></div></div>',
            ["Preferred instrument"],
            ["Synthetic selected instrument"],
            0,
        ),
        (
            '<fieldset><legend>Preferred track <span role="listbox" tabindex="-1">'
            '<span role="option">Synthetic listed track</span></span></legend>'
            '<label><input type="radio" name="track" value="a">Synthetic radio option</label></fieldset>',
            ["Preferred track"],
            ["Synthetic listed track", "Synthetic radio option"],
            0,
        ),
        (
            '<div id="prompt">Preferred area</div><div role="radiogroup" aria-labelledby="prompt">'
            '<label><input type="radio" name="InternalGroupKey" value="a">Synthetic area A</label>'
            '<label><input type="radio" name="InternalGroupKey" value="b">Synthetic area B</label></div>',
            ["Preferred area"],
            ["InternalGroupKey", "Synthetic area A", "Synthetic area B"],
            0,
        ),
        (
            '<label><input type="radio" name="InternalGroupKey" value="a">Synthetic area A</label>'
            '<label><input type="radio" name="InternalGroupKey" value="b">Synthetic area B</label>',
            [],
            ["InternalGroupKey", "Synthetic area A", "Synthetic area B"],
            1,
        ),
    ],
)
def test_only_isolated_questions_reach_the_model(root, setup, controls, asked, withheld, student_count):
    api, model, _site, _version_id, _original = setup
    connect(api)
    html = f'<form><label>Anything else? <textarea name="extra"></textarea></label>{controls}</form>'.encode()
    with mock_form(html) as form:
        app_id = create(api, form)["application_id"]
        base = f"/api/applications/{app_id}/drafting"
        scanned = post(api, base + "/scan", {"url": form.url + "/apply"})
        package = post(api, base + "/draft", {**foundation.MODEL, "binding": scanned["hash"]})["package"]
    payload = json.dumps([body for _auth, body in model.wire.calls])
    assert all(text not in payload for text in withheld)
    assert [row["label"] for req in answer_requests(model) for row in req["questions"]] == [
        "Anything else?",
        *asked,
    ]
    assert list(package["answers"].values()).count(drafting.STUDENT) == student_count


def test_preparation_choice_blocker_accepts_labels_only(root, setup):
    api, _model, _site, _version_id, _original = setup
    connect(api)
    html = b"""<form><label>Preferred shift <select name="shift" required>
      <option value="">Select...</option>
      <option value="codeAM">Morning</option><option value="codePM">Evening</option>
      <option value="codeNT" disabled>Night</option>
      </select></label></form>"""
    with mock_form(html) as form:
        app_id = create(api, form)["application_id"]
        post(api, route(app_id, "start"))
        (question,) = finished(api, root, app_id)["questions"]
        body = {"blocker_id": question["id"]}
        bad = post(api, route(app_id, "answer"), {**body, "value": "codeAM"}, status=400)
        assert "Morning" in bad["detail"] and "Evening" in bad["detail"] and "codeAM" not in bad["detail"]
        assert question["options"] == [{"label": "Morning"}, {"label": "Evening"}]
        post(api, route(app_id, "answer"), {**body, "value": "  MORNING. "})
        assert finished(api, root, app_id)["status"] == "ready_for_review"
    assert drafting.read(root, app_id)["package"]["answers"][question["field_id"]] == "Morning"


RESCAN_FORM = b"""<!doctype html>
<body>
<form action="/receipt" method="post">
  <label>Why are you interested in this role? <textarea name="why"></textarea></label>
  <label>Which office do you prefer? <select name="office">
    <option>Remote</option><option>Hybrid</option>
  </select></label>
  <label>Preferred schedule <select><option>Full-time</option><option>Part-time</option></select></label>
  <label>Are you authorized to work in the United States? <select name="authorized">
    <option value="">Select...</option><option>Yes</option><option>No</option>
  </select></label>
  <button type="submit">Submit application</button>
</form>
</body>"""


def test_a_package_saved_by_the_older_scanner_keeps_its_answers_when_rescanned(root, setup, monkeypatch):
    api, _model, _site, _version_id, _original = setup
    post(
        api,
        "/api/personal-details/work_authorization",
        {"revision": None, "value": "Synthetic authorization", "may_include": True},
    )
    monkeypatch.setattr(form_scan, "READ_FIELDS", OLD_READ_FIELDS)
    with mock_form(RESCAN_FORM) as form:
        app_id = create(api, form)["application_id"]
        base = f"/api/applications/{app_id}/drafting"
        old = post(api, base + "/scan", {"url": form.url + "/apply"})
        fields = {row["label"].split()[0]: row for row in old["package"]["fields"]}
        # The older scanner's labels hold the options' text; the unnamed dropdown is known by it.
        assert "Part-time" in fields["Preferred"]["label"] and "Hybrid" in fields["Which"]["label"]
        assert fields["Are"]["private"] == "work_authorization"
        chosen = {
            fields["Why"]["id"]: WHY,
            fields["Which"]["id"]: "Hybrid",
            fields["Preferred"]["id"]: "Part-time",
            fields["Are"]["id"]: "{{work_authorization}}",
        }
        post(api, base + "/edit", {"binding": old["hash"], "answers": chosen, "files": []})
        monkeypatch.undo()
        new = post(api, base + "/scan", {"url": form.url + "/apply"})
    labels = {row["id"]: row["label"] for row in new["package"]["fields"]}
    assert set(labels.values()) == {
        "Why are you interested in this role?",
        "Which office do you prefer?",
        "Preferred schedule",
        "Are you authorized to work in the United States?",
    }
    assert {labels[key]: value for key, value in new["package"]["answers"].items()} == {
        "Why are you interested in this role?": WHY,
        "Which office do you prefer?": "Hybrid",
        "Preferred schedule": "Part-time",
        "Are you authorized to work in the United States?": "{{work_authorization}}",
    }
    assert new["recovery"] == []
    assert not [text for text in new["package"]["warnings"] if text.startswith("Answer again")]


def confirm_first(monkeypatch, root):
    """The student confirms the package just before the next package edit takes its lock.

    These races are about a confirmed package, not about what confirming requires, so the
    required-answer check (tested in test_form_submission) is set aside here.
    """
    monkeypatch.setattr(drafting, "unresolved", lambda package: [])
    real = drafting.edit

    def edit(work_root, identifier, expected, *args, **kwargs):
        drafting.confirm(work_root, identifier, expected)
        monkeypatch.setattr(drafting, "edit", real)
        return real(work_root, identifier, expected, *args, **kwargs)

    monkeypatch.setattr(drafting, "edit", edit)


def test_preparation_never_changes_a_package_confirmed_while_it_attaches(root, setup, monkeypatch):
    api, _model, site, _version_id, _original = setup
    connect(api)
    app_id = create(api, site)["application_id"]
    confirm_first(monkeypatch, root)
    post(api, route(app_id, "start"))
    job = finished(api, root, app_id)
    after = drafting.read(root, app_id)
    assert after["confirmed"] is True
    assert after["package"]["files"] == []
    attach = step(job, "attach")
    assert attach["needs_review"] and "confirmed" in attach["message"]


def test_a_preparation_answer_never_changes_a_package_confirmed_meanwhile(root, setup, monkeypatch):
    api, model, site, _version_id, _original = setup
    connect(api)
    del model.answers["Which lab instrument"]
    app_id = create(api, site)["application_id"]
    post(api, route(app_id, "start"))
    question = finished(api, root, app_id)["questions"][0]
    confirm_first(monkeypatch, root)
    with pytest.raises(WorkspaceStateError, match="confirmed"):
        jobs(root).answer(app_id, question["id"], value="A bench multimeter.")
    after = drafting.read(root, app_id)
    assert after["confirmed"] is True
    assert not after["package"]["answers"].get(question["field_id"])


def test_preparation_never_rescans_over_a_package_confirmed_meanwhile(root, setup, monkeypatch):
    api, _model, site, _version_id, _original = setup
    connect(api)
    app_id = create(api, site)["application_id"]
    real = drafting.snapshot
    monkeypatch.setattr(drafting, "unresolved", lambda package: [])  # See confirm_first.

    def snapshot(work_root, identifier, url, *args, **kwargs):
        # The student scans and confirms after preparation read the package, before its scan.
        mine = real(work_root, identifier, url)
        drafting.confirm(work_root, identifier, mine["hash"])
        monkeypatch.setattr(drafting, "snapshot", real)
        return real(work_root, identifier, url, *args, **kwargs)

    monkeypatch.setattr(drafting, "snapshot", snapshot)
    post(api, route(app_id, "start"))
    job = finished(api, root, app_id)
    after = drafting.read(root, app_id)
    assert after["confirmed"] is True and after["package"]["files"] == []
    scan = step(job, "form_scan")
    assert scan["needs_review"] and "confirmed" in scan["message"]


def test_cancel_from_another_server_waits_for_a_write_already_checked(root, setup, monkeypatch):
    api, _model, site, _version_id, _original = setup
    app_id = create(api, site)["application_id"]
    real = applications._save
    entered, release = threading.Event(), threading.Event()
    events = []

    def slow(*args, **kwargs):
        # Saving the posting read from the link, after preparation checked the job.
        entered.set()
        assert release.wait(60)
        result = real(*args, **kwargs)
        events.append("write")
        return result

    monkeypatch.setattr(applications, "_save", slow)
    post(api, route(app_id, "start"))
    try:
        assert entered.wait(60)
        other = preparation.Preparations(root)  # Another server process's manager.

        def cancel():
            other.cancel(app_id)
            events.append("cancelled")

        thread = threading.Thread(target=cancel)
        thread.start()
        thread.join(0.5)
    finally:
        release.set()
    thread.join(60)
    jobs(root).wait(app_id)
    assert events == ["write", "cancelled"]
    assert api.get(route(app_id)).json()["job"]["status"] == "cancelled"


def test_a_start_that_read_no_job_keeps_the_job_another_server_ran(root, setup, monkeypatch):
    api, _model, site, _version_id, _original = setup
    app_id = create(api, site)["application_id"]
    first, other = jobs(root), preparation.Preparations(root)
    real = preparation.Preparations._run_lock
    ran = {}

    def late(application_id):
        # Another server starts and finishes a job between this start's read and its run lock.
        ran["job_id"] = other.start(application_id)["job"]["job_id"]
        other.wait(application_id)
        return real(first, application_id)

    monkeypatch.setattr(first, "_run_lock", late)
    view = first.start(app_id)
    first.wait(app_id)
    assert view["job"]["job_id"] == ran["job_id"]
    assert read_json(job_file(root, app_id), {})["job_id"] == ran["job_id"]


def test_a_resume_choice_from_another_server_is_refused_while_a_job_runs(root, setup):
    api, model, site, version_id, _original = setup
    connect(api)
    app_id = create(api, site)["application_id"]
    held, release = model.held("resume_author")
    post(api, route(app_id, "start"))
    try:
        assert held.wait(60)
        with pytest.raises(WorkspaceStateError, match="still running"):
            preparation.Preparations(root).choose_resume(app_id, version_id)
        assert read_json(job_file(root, app_id), {})["resume_choice"] is None
    finally:
        release.set()
    assert finished(api, root, app_id)["status"] == "ready_for_review"


def test_a_resume_choice_without_a_job_id_never_moves_to_a_job_that_replaced_the_one_read(
    root, setup, monkeypatch
):
    api, _model, site, version_id, _original = setup
    connect(api)
    app_id = create(api, site)["application_id"]
    post(api, route(app_id, "start"))
    finished(api, root, app_id)
    manager = jobs(root)
    real = preparation.Preparations._run_lock
    replaced = "prep_" + "1" * 16

    def late(application_id):
        # Another server replaces the job between this choice's read and its run lock.
        stored = read_json(job_file(root, app_id), {})
        atomic_json(job_file(root, app_id), {**stored, "job_id": replaced, "status": "cancelled"})
        return real(manager, application_id)

    monkeypatch.setattr(manager, "_run_lock", late)
    with pytest.raises(preparation.PreparationChanged):
        manager.choose_resume(app_id, version_id)
    stored = read_json(job_file(root, app_id), {})
    assert stored["job_id"] == replaced and stored["status"] == "cancelled"
    assert stored["resume_choice"] is None


def test_answers_saved_before_a_crash_are_not_paid_for_again(root, setup, monkeypatch):
    api, model, site, _version_id, _original = setup
    connect(api)
    real = drafting.draft

    def crash_after_saving(*args, **kwargs):
        real(*args, **kwargs)
        raise Crash

    monkeypatch.setattr(threading, "excepthook", lambda _args: None)
    monkeypatch.setattr(drafting, "draft", crash_after_saving)
    app_id = create(api, site)["application_id"]
    post(api, route(app_id, "start"))
    jobs(root).wait(app_id)
    stored = read_json(job_file(root, app_id), {})
    assert stored["status"] == "running" and step(stored, "answers")["status"] == "running"
    monkeypatch.setattr(drafting, "draft", real)
    assert preparation.recover(root) == [app_id]
    post(api, route(app_id, "retry"))
    job = finished(api, root, app_id)
    assert job["status"] == "ready_for_review", job
    # The optional question the model left blank is not a reason to call it again.
    assert model.count["application_answers"] == 1


def test_an_answer_call_cut_off_without_a_receipt_waits_for_retry(root, setup, monkeypatch):
    api, model, site, version_id, _original = setup
    connect(api)
    real = drafting.draft

    def crash_during_call(*_args, **_kwargs):
        raise Crash

    monkeypatch.setattr(threading, "excepthook", lambda _args: None)
    monkeypatch.setattr(drafting, "draft", crash_during_call)
    app_id = create(api, site)["application_id"]
    post(api, route(app_id, "start"))
    jobs(root).wait(app_id)
    monkeypatch.setattr(drafting, "draft", real)
    # Continuing for another reason never repeats a call whose outcome is unknown.
    jobs(root).choose_resume(app_id, version_id)
    job = finished(api, root, app_id)
    assert job["status"] == "interrupted", job
    assert step(job, "answers")["status"] == "failed" and "Retry" in step(job, "answers")["message"]
    assert model.count["application_answers"] == 0
    # Retry is the student's decision to call again.
    post(api, route(app_id, "retry"))
    assert finished(api, root, app_id)["status"] == "ready_for_review"
    assert model.count["application_answers"] == 1


def test_retry_after_failed_tailoring_attaches_the_resume(root, setup, monkeypatch):
    api, _model, site, _version_id, _original = setup
    connect(api)
    real = tailoring.tailor

    def fail(*_args, **_kwargs):
        raise WorkspaceStateError("Synthetic tailoring failure.")

    monkeypatch.setattr(tailoring, "tailor", fail)
    app_id = create(api, site)["application_id"]
    post(api, route(app_id, "start"))
    job = finished(api, root, app_id)
    assert job["status"] == "failed" and step(job, "tailor")["status"] == "failed"
    assert step(job, "attach")["status"] == "skipped"
    monkeypatch.setattr(tailoring, "tailor", real)
    post(api, route(app_id, "retry"))
    job = finished(api, root, app_id)
    assert job["status"] == "ready_for_review", job
    pdf = job["links"]["resume_pdf"]
    assert pdf and step(job, "attach")["status"] == "done"
    assert pdf in [row["path"] for row in drafting.read(root, app_id)["package"]["files"]]


def test_a_late_preparation_answer_keeps_the_students_newer_value(root, setup):
    api, model, site, _version_id, _original = setup
    connect(api)
    del model.answers["Which lab instrument"]
    app_id = create(api, site)["application_id"]
    post(api, route(app_id, "start"))
    question = finished(api, root, app_id)["questions"][0]
    base = f"/api/applications/{app_id}/drafting"
    current = api.get(base).json()
    files = [row["path"] for row in current["package"]["files"]]
    mine = "A synthetic spectrum analyser, entered on the application page."
    post(
        api,
        base + "/edit",
        {"binding": current["hash"], "answers": {question["field_id"]: mine}, "files": files},
    )
    post(api, route(app_id, "answer"), {"blocker_id": question["id"], "value": "An older answer."})
    after = drafting.read(root, app_id)
    assert after["package"]["answers"][question["field_id"]] == mine
    assert any(row["value"] == "An older answer." for row in after["recovery"])


def test_a_resume_proposal_made_during_preparation_is_kept(root, setup):
    api, model, site, version_id, _original = setup
    connect(api)
    app_id = create(api, site)["application_id"]
    held, release = model.held("resume_author")
    post(api, route(app_id, "start"))
    mine = {
        "starting_point": version_id,
        "posting_hash": "synthetic",
        "plan": {"sections": [], "questions": []},
        "checks": {"errors": ["Made by the student."], "warnings": []},
        "preview": False,
    }
    try:
        assert held.wait(60)
        atomic_json(tailoring._path(root, app_id), mine)  # Saved from the application page meanwhile.
    finally:
        release.set()
    job = finished(api, root, app_id)
    assert read_json(tailoring._path(root, app_id), {}) == mine
    tailored = step(job, "tailor")
    assert tailored["needs_review"] and "yours was kept" in tailored["message"]
    assert any(row["step"] == "tailor" and row.get("proposal") for row in job["suggestions"])


def test_the_working_resume_is_in_the_payload_as_soon_as_tailor_finishes_and_when_it_needs_review(
    root, setup
):
    api, model, site, version_id, _original = setup
    connect(api)
    held, release = model.held("application_document")
    app_id = create(api, site)["application_id"]
    post(api, route(app_id, "start"))
    assert held.wait(60)
    try:
        running = api.get(route(app_id)).json()["job"]
        assert running["status"] == "running"
        assert step(running, "tailor")["status"] == "done"
        tailored = running["links"]["resume_version"]["version_id"]
        assert tailored != version_id and tailored == step(running, "tailor")["produced"]["version_id"]
        # Wording changes waiting for review keep the step done, with the version still linked.
        reviewing = jobs(root)._change(
            applications.find_application(root, app_id),
            lambda job: _step(job, "tailor").update(needs_review=True, message="2 wording change(s)"),
            attempt=None,
        )
        assert _step(reviewing, "tailor")["needs_review"]
        shown = api.get(route(app_id)).json()["job"]
        assert step(shown, "tailor")["status"] == "done" and step(shown, "tailor")["needs_review"]
        label = step(shown, "tailor")["produced"]["label"]
        assert shown["links"]["resume_version"] == {"version_id": tailored, "label": label}
    finally:
        release.set()
    assert finished(api, root, app_id)["links"]["resume_version"]["version_id"] == tailored


def test_a_resume_chosen_while_the_job_still_runs_is_tailored_in_the_same_run(root, setup):
    api, model, site, version_id, _original = setup
    connect(api)
    del model.answers["Which lab instrument"]  # Another question stays open; the résumé doesn't wait for it.
    with Studio(root) as studio:
        studio.set_archived(studio.version(version_id)["resume_id"], True)
    held, release = model.held("application_answers")
    app_id = create(api, site)["application_id"]
    job_id = post(api, route(app_id, "start"))["job"]["job_id"]
    body = {"version_id": version_id, "job_id": job_id}
    try:
        assert held.wait(60)
        with Studio(root) as studio:
            studio.set_archived(studio.version(version_id)["resume_id"], False)
        chosen = post(api, route(app_id, "resume-choice"), body)["job"]
        assert chosen["status"] == "running" and chosen["job_id"] == job_id
        assert not [row for row in chosen["questions"] if row["kind"] == "resume"]
        # The question is settled; another change of mind waits for the run to finish.
        refused = post(api, route(app_id, "resume-choice"), body, status=400)
        assert "still running" in refused["detail"]
    finally:
        release.set()
    job = finished(api, root, app_id)
    assert job["status"] == "waiting_for_student", job
    assert [row["kind"] for row in job["questions"]] == ["question"]
    assert step(job, "resume_choice")["produced"]["version_id"] == version_id
    assert job["links"]["resume_version"]["version_id"] != version_id
    assert step(job, "attach")["status"] == "done"
    assert model.count["application_document"] == model.count["application_answers"] == 1


# ---------- second review round ----------

# An unlabeled dropdown whose option values hold a street address: nothing names its purpose.
UNKNOWN_FORM = b"""<!doctype html>
<body>
<form action="/receipt" method="post">
  <label>Why are you interested in this role? <textarea name="why"></textarea></label>
  <select>
    <option value="">Choose</option>
    <option value="12 Synthetic Lantern Row">Saved address A</option>
  </select>
  <button type="submit">Submit application</button>
</form>
</body>"""


def answer_requests(model):
    return [
        json.loads(body["input"][0]["content"][0]["text"])
        for _auth, body in model.wire.calls
        if body["text"]["format"]["name"] == "application_answers"
    ]


def unknown_control(package):
    return next(row for row in package["fields"] if row["kind"].startswith("select"))


def assert_unknown_control_stayed_local(model, package):
    payloads = json.dumps([body for _auth, body in model.wire.calls])
    assert "Synthetic Lantern" not in payloads
    unknown = unknown_control(package)
    assert unknown["needs_label"]
    asked = [row["id"] for request in answer_requests(model) for row in request["questions"]]
    assert asked and unknown["id"] not in asked
    assert package["answers"][unknown["id"]] == drafting.STUDENT


def test_a_control_still_unlabeled_after_labeling_never_reaches_the_answer_request(root, setup):
    api, model, _site, _version_id, _original = setup
    connect(api)
    with mock_form(UNKNOWN_FORM) as form:
        app_id = create(api, form)["application_id"]
        post(api, route(app_id, "start"))
        finished(api, root, app_id)
    assert form_requests(model), "the control was offered for labeling"
    assert_unknown_control_stayed_local(model, drafting.read(root, app_id)["package"])


def test_manual_drafting_keeps_an_unlabeled_control_out_of_the_answer_request(root, setup):
    api, model, _site, _version_id, _original = setup
    connect(api)
    with mock_form(UNKNOWN_FORM) as form:
        app_id = create(api, form)["application_id"]
        base = f"/api/applications/{app_id}/drafting"
        scanned = post(api, base + "/scan", {"url": form.url + "/apply"})
        drafted = post(api, base + "/draft", {**foundation.MODEL, "binding": scanned["hash"]})
    assert_unknown_control_stayed_local(model, drafted["package"])
    # Every choice a model sees is a display label, never an option's value.
    for request in answer_requests(model):
        for row in request["questions"]:
            assert all(isinstance(choice, str) for choice in row.get("options") or [])


def test_stale_controls_never_act_on_the_job_that_replaced_theirs(root, setup):
    api, model, site, version_id, _original = setup
    connect(api)
    del model.answers["Which lab instrument"]
    app_id = create(api, site)["application_id"]
    post(api, route(app_id, "start"))
    first = finished(api, root, app_id)
    question = first["questions"][0]
    stale = {"job_id": first["job_id"]}
    # Another tab cancels the job and starts a new one; this page still shows the first.
    post(api, route(app_id, "cancel"), stale)
    held, release = model.held("application_answers")
    second = post(api, route(app_id, "start"))["job"]
    try:
        assert held.wait(60)
        post(api, route(app_id, "cancel"), stale, status=409)
        post(
            api, route(app_id, "answer"), {**stale, "blocker_id": question["id"], "value": "Old."}, status=409
        )
        assert api.get(route(app_id)).json()["job"]["status"] == "running"
    finally:
        release.set()
    replacement = finished(api, root, app_id)
    assert replacement["job_id"] == second["job_id"] and replacement["status"] == "waiting_for_student"
    refused = post(
        api, route(app_id, "answer"), {**stale, "blocker_id": question["id"], "value": "Old."}, status=409
    )
    assert refused["detail"] == preparation.CHANGED
    post(api, route(app_id, "retry"), stale, status=409)
    post(api, route(app_id, "resume-choice"), {**stale, "version_id": version_id}, status=409)
    assert not drafting.read(root, app_id)["package"]["answers"].get(question["field_id"])
    assert api.get(route(app_id)).json()["job"]["status"] == "waiting_for_student"
    # The page that shows the current job answers it.
    current = {"job_id": second["job_id"], "blocker_id": question["id"], "value": "A bench multimeter."}
    post(api, route(app_id, "answer"), current)
    assert finished(api, root, app_id)["status"] == "ready_for_review"


def test_an_answer_checks_its_job_again_just_before_saving(root, setup, monkeypatch):
    api, model, site, _version_id, _original = setup
    connect(api)
    del model.answers["Which lab instrument"]
    app_id = create(api, site)["application_id"]
    post(api, route(app_id, "start"))
    first = finished(api, root, app_id)
    question = first["questions"][0]
    real = drafting.read
    replaced = {}

    def read(*args, **kwargs):
        result = real(*args, **kwargs)
        if not replaced:
            # Another server replaces the job after this answer read it, before it saves.
            stored = read_json(job_file(root, app_id), {})
            replaced["job_id"] = "prep_" + "0" * 16
            atomic_json(job_file(root, app_id), {**stored, "job_id": replaced["job_id"]})
        return result

    monkeypatch.setattr(drafting, "read", read)
    with pytest.raises(preparation.PreparationChanged):
        jobs(root).answer(app_id, question["id"], value="A bench multimeter.", job_id=first["job_id"])
    monkeypatch.setattr(drafting, "read", real)
    assert not drafting.read(root, app_id)["package"]["answers"].get(question["field_id"])
    stored = read_json(job_file(root, app_id), {})
    assert stored["job_id"] == replaced["job_id"]
    assert not next(row for row in stored["blockers"] if row["id"] == question["id"])["resolved"]


def resume_field(package):
    return next(row["id"] for row in package["fields"] if row["name"] == "resume")


def test_a_second_starting_resume_takes_the_place_of_the_pdf_preparation_attached(root, setup):
    api, model, site, _version_id, _original = setup
    connect(api)
    app_id = create(api, site)["application_id"]
    post(api, route(app_id, "start"))
    first = finished(api, root, app_id)
    first_pdf = first["links"]["resume_pdf"]
    second_version, _second_original, model.plan = pinned_resume(root, "Bench")
    post(api, route(app_id, "resume-choice"), {"version_id": second_version, "job_id": first["job_id"]})
    job = finished(api, root, app_id)
    assert job["status"] == "ready_for_review", job
    second_pdf = job["links"]["resume_pdf"]
    assert second_pdf and second_pdf != first_pdf
    package = drafting.read(root, app_id)["package"]
    assert package["uploads"][resume_field(package)] == [second_pdf]
    assert package["resume"]["path"] == second_pdf and not package["resume"]["marked"]
    assert first_pdf not in [row["path"] for row in package["files"]]
    assert not step(job, "attach")["needs_review"]


def test_choosing_a_new_starting_resume_returns_the_attachment_to_preparation(root, setup):
    api, model, site, _version_id, _original = setup
    connect(api)
    app_id = create(api, site)["application_id"]
    post(api, route(app_id, "start"))
    first = finished(api, root, app_id)
    first_pdf = first["links"]["resume_pdf"]
    # The student takes the résumé out of its upload field and marks it themselves.
    base = f"/api/applications/{app_id}/drafting"
    current = api.get(base).json()
    files = [row["path"] for row in current["package"]["files"]]
    mine = post(
        api,
        base + "/edit",
        {"binding": current["hash"], "answers": {}, "files": files, "uploads": {}, "resume": first_pdf},
    )
    assert mine["package"]["student_resume_choice"]
    second_version, _second_original, model.plan = pinned_resume(root, "Bench")
    post(api, route(app_id, "resume-choice"), {"version_id": second_version, "job_id": first["job_id"]})
    job = finished(api, root, app_id)
    second_pdf = job["links"]["resume_pdf"]
    assert second_pdf and second_pdf != first_pdf and (root / second_pdf).is_file()
    after = drafting.read(root, app_id)
    package = after["package"]
    assert not package.get("student_resume_choice")
    assert package["uploads"][resume_field(package)] == [second_pdf]
    assert package["resume"]["path"] == second_pdf
    assert not after["confirmed"]


def test_resume_choice_reset_is_protected_and_returns_the_draft_view(root, setup, monkeypatch):
    api, _model, site, _version_id, _original = setup
    connect(api)
    app_id = create(api, site)["application_id"]
    post(api, route(app_id, "start"))
    first = finished(api, root, app_id)
    first_pdf = first["links"]["resume_pdf"]
    # The student only takes the résumé out of its upload field.
    base = f"/api/applications/{app_id}/drafting"
    current = api.get(base).json()
    files = [row["path"] for row in current["package"]["files"]]
    mine = post(
        api, base + "/edit", {"binding": current["hash"], "answers": {}, "files": files, "uploads": {}}
    )
    assert mine["package"]["student_resume_choice"]
    reset = base + "/resume-choice/reset"
    receipt = drafting.answer_receipt(root, app_id)
    response = api.post(reset, json={"binding": mine["hash"]})
    assert response.status_code == 403
    post(api, reset, {"binding": current["hash"]}, status=400)
    write = drafting.atomic_json

    def write_under_preparation_lock(path, document):
        if document["package"].get("student_resume_choice") is False:
            with (
                pytest.raises(WorkspaceStateError),
                state.workspace_lock(root, f"preparation-write-{app_id}", wait=0),
            ):
                pass
        write(path, document)

    with monkeypatch.context() as patch:
        patch.setattr(drafting, "atomic_json", write_under_preparation_lock)
        released = post(api, reset, {"binding": mine["hash"]})
    package = released["package"]
    assert not package.get("student_resume_choice") and released["hash"] != mine["hash"]
    assert package["uploads"] == {} and [row["path"] for row in package["files"]] == files
    assert package["resume"]["path"] == first_pdf
    assert drafting.answer_receipt(root, app_id) == receipt
    reassigned = post(
        api,
        base + "/edit",
        {"binding": released["hash"], "files": files, "uploads": {resume_field(package): [first_pdf]}},
    )
    assert reassigned["package"]["student_resume_choice"]
    binding = post(api, base + "/confirm", {"binding": reassigned["hash"]})["hash"]
    post(api, reset, {"binding": binding}, status=400)
    assert drafting.read(root, app_id)["confirmed"]


def test_a_removed_resume_stays_out_when_a_replacement_job_follows_a_cancelled_one(root, setup):
    api, model, site, _version_id, _original = setup
    connect(api)
    model.answers.pop("Which project")
    app_id = create(api, site)["application_id"]
    post(api, route(app_id, "start"))
    first = finished(api, root, app_id)
    first_pdf = first["links"]["resume_pdf"]
    # The student takes the résumé out of the package altogether.
    base = f"/api/applications/{app_id}/drafting"
    current = api.get(base).json()
    files = [row["path"] for row in current["package"]["files"] if row["path"] != first_pdf]
    mine = post(
        api, base + "/edit", {"binding": current["hash"], "answers": {}, "files": files, "uploads": {}}
    )
    assert mine["package"]["student_resume_choice"] is True
    # The next tailoring run is cancelled before it attaches anything...
    version, _original_version, model.plan = pinned_resume(root, "Desk")
    applications.link_resume(root, app_id, version, "Desk")
    held, release = model.held("resume_author")
    post(api, route(app_id, "cancel"), {"job_id": first["job_id"]})
    pending = post(api, route(app_id, "start"))["job"]
    assert held.wait(30)
    post(api, route(app_id, "cancel"), {"job_id": pending["job_id"]})
    release.set()
    jobs(root).wait(app_id)
    del model.hold["resume_author"]
    assert not read_json(job_file(root, app_id), {}).get("student_attachment")
    # ...and a replacement job, which never saw the student's change, leaves the package as set.
    second = post(api, route(app_id, "start"))["job"]
    assert second["job_id"] != first["job_id"]
    job = finished(api, root, app_id)
    assert step(job, "attach")["message"] == preparation.KEPT_ATTACHMENT
    after = drafting.read(root, app_id)
    assert after["hash"] == mine["hash"]
    assert [row["path"] for row in after["package"]["files"]] == files
    assert after["package"]["uploads"] == {} and not after["package"]["resume"]
    # A rescan of the same form keeps the decision.
    rescanned = post(api, base + "/scan", {"url": site.url + "/apply"})
    assert rescanned["package"]["student_resume_choice"] is True


def test_preparations_own_attachment_is_not_a_student_choice(root, setup):
    api, _model, site, _version_id, _original = setup
    connect(api)
    app_id = create(api, site)["application_id"]
    post(api, route(app_id, "start"))
    finished(api, root, app_id)
    package = drafting.read(root, app_id)["package"]
    assert package["uploads"][resume_field(package)] and "student_resume_choice" not in package
    # An answer-only edit by the student is not a résumé decision either.
    base = f"/api/applications/{app_id}/drafting"
    current = api.get(base).json()
    extra = next(row["id"] for row in package["fields"] if row["name"] == "extra")
    saved = post(
        api,
        base + "/edit",
        {
            "binding": current["hash"],
            "answers": {extra: "Synthetic note."},
            "files": [row["path"] for row in package["files"]],
        },
    )
    assert "student_resume_choice" not in saved["package"]


def test_an_error_after_the_answers_were_saved_never_pays_for_them_again(root, setup, monkeypatch):
    api, model, site, _version_id, _original = setup
    connect(api)
    real = drafting.draft

    def saved_then_failed(*args, **kwargs):
        real(*args, **kwargs)
        raise OSError("A synthetic disk error after the answers were saved.")

    monkeypatch.setattr(drafting, "draft", saved_then_failed)
    app_id = create(api, site)["application_id"]
    post(api, route(app_id, "start"))
    job = finished(api, root, app_id)
    assert job["status"] == "failed" and step(job, "answers")["status"] == "failed"
    monkeypatch.setattr(drafting, "draft", real)
    post(api, route(app_id, "retry"), {"job_id": job["job_id"]})
    job = finished(api, root, app_id)
    assert job["status"] == "ready_for_review", job
    assert model.count["application_answers"] == 1


def test_cancel_from_another_server_never_waits_for_the_drafting_lock(root, setup, monkeypatch):
    api, model, site, _version_id, _original = setup
    connect(api)
    app_id = create(api, site)["application_id"]
    held, release = model.held("application_answers")
    post(api, route(app_id, "start"))
    assert held.wait(120)
    real_lock = drafting.workspace_lock
    waiting = threading.Event()

    def lock(work_root, name, **kwargs):
        if name == "application-drafting" and threading.current_thread().name.startswith("prepare-"):
            waiting.set()
        return real_lock(work_root, name, **kwargs)

    monkeypatch.setattr(drafting, "workspace_lock", lock)
    cancelled = threading.Event()

    def cancel():
        preparation.Preparations(root).cancel(app_id)  # Another server process's manager.
        cancelled.set()

    # A manual edit holds the drafting lock when the drafted answers are ready to save.
    with state.workspace_lock(root, "application-drafting"):
        release.set()
        assert waiting.wait(60)
        thread = threading.Thread(target=cancel)
        thread.start()
        assert cancelled.wait(3), "cancel waited for the drafting lock"
    thread.join(60)
    job = finished(api, root, app_id)
    assert job["status"] == "cancelled"
    package = drafting.read(root, app_id)["package"]
    assert not package["answers"].get(next(row["id"] for row in package["fields"] if row["name"] == "why"))


def test_a_required_upload_without_a_file_is_not_ready_for_review(monkeypatch, tmp_path):
    def field(name, **extra):
        return {"id": name, "label": f"{name} *", "kind": "file", "required": True, **extra}

    fields = [field("Résumé", resume_upload=True), field("Transcript"), field("Old", hidden=True)]
    package = {"fields": [*fields, field("Letter", required=False)], "uploads": {}}
    monkeypatch.setattr(drafting, "saved", lambda *_args: {"package": package})
    job = {"application_id": "app_1", "status": "ready_for_review"}
    assert preparation._missing_files(tmp_path, job) == ["Transcript"]
    assert preparation._missing_files(tmp_path, {**job, "status": "running"}) == []
    package["uploads"]["Transcript"] = ["applications/a/transcript.pdf"]
    assert preparation._missing_files(tmp_path, job) == []


def test_an_application_whose_form_could_not_be_read_is_not_ready_for_review(monkeypatch, tmp_path):
    saved = {"package": None}
    monkeypatch.setattr(drafting, "saved", lambda *_args: saved)
    scan = {"id": "form_scan", "failure": {"reason": "bad_source"}}
    job = {"application_id": "app_1", "status": "ready_for_review", "steps": [scan]}
    assert preparation._form_unread(tmp_path, job)
    saved["package"] = {"fields": []}  # Read since, from the application page.
    assert not preparation._form_unread(tmp_path, job)
    saved["package"] = None
    assert not preparation._form_unread(tmp_path, {**job, "steps": [{**scan, "failure": None}]})


def test_a_statement_to_confirm_counts_as_a_question_left_for_the_student() -> None:
    """The preparation, the page and the final check agree on what still needs an answer."""
    base = {
        **dict.fromkeys(("never_held", "voluntary", "hidden", "offscreen", "disabled", "private"), False),
        "required": True,
        "needs_label": False,
        "student_only": False,
        "agreement": False,
        "attestation": False,
        "group": None,
        "kind": "text",
    }
    fields = [
        {**base, "id": "dates", "label": "What are your ideal dates?"},
        {**base, "id": "ack", "label": "Confirm that this is a spring internship", "attestation": True},
        {**base, "id": "own", "label": "Signature", "student_only": True},
        {**base, "id": "cv", "label": "Resume", "kind": "file"},
    ]
    package = {"fields": fields, "answers": {}, "uploads": {}}
    assert preparation._open_questions(package) == {"dates", "ack"}
    package["answers"] = {"dates": "June to August", "ack": "Yes"}
    assert preparation._open_questions(package) == set()
