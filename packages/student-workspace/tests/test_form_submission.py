"""The actual local app routes with Chromium, a synthetic site, and fake Responses."""

from __future__ import annotations

import hashlib
import json
import time
from types import SimpleNamespace

import pytest
import typst

import test_ai_foundation as foundation
from conftest import mock_form
from student_workspace import (
    applications,
    drafting,
    form_browser,
    form_scan,
    greenhouse,
    greenhouse_transport,
    scout,
)
from student_workspace.application_browser import browser_for
from student_workspace.form_fill import ApplicationForm
from student_workspace.form_widget import Widget
from student_workspace.studio.store import Studio
from test_ai_foundation import MODEL, call, client, connect, message, post

root = foundation.root
wire = foundation.wire

HTML = b"""<!doctype html>
<body>
<form action="/receipt" method="post" enctype="multipart/form-data">
  <label>First name <input id="first" name="first" required></label>
  <label>Project <textarea id="project" name="project" required></textarea></label>
  <label>Choice <select name="choice" required><option value="">Select</option><option value="a">A</option>
    <option value="b">B</option></select></label>
  <label>Tools <select name="tools" multiple>
    <option value="python">Python</option><option value="c">C</option></select></label>
  <label>I certify this information is accurate <input type="checkbox" name="certify" required></label>
  <fieldset><legend>Schedule</legend><label>Morning<input type="radio" name="schedule" value="am"></label>
    <label>Evening<input type="radio" name="schedule" value="pm"></label></fieldset>
  <label>Available <input type="date" name="available"></label>
  <label>Website <input type="url" name="website"></label>
  <label>Count <input type="number" name="count"></label>
  <label>City <input role="combobox" aria-controls="cities" name="city" id="city" required
    aria-describedby="city-prompt"></label><span id="city-prompt">Select...</span>
  <div role="listbox" id="cities" style="width:300px" hidden>
    <div role="option" id="springfield">Springfield</div>
  </div>
  <label>Resume <input type="file" name="resume" required></label>
  <input type="hidden" name="source" id="source" value="synthetic-board">
  <label style="position:absolute;left:-9999px">Leave empty <input name="offscreen"></label>
  <button type="submit">Submit application</button>
</form>
<script>
 const city = document.querySelector('#city');
 if (location.pathname === '/scripted') {
   document.querySelector('form').onsubmit = async event => {
     event.preventDefault();
     await fetch('/scripted-receipt', {method:'POST', body:new FormData(event.target)});
   };
 }
 city.onclick = () => document.querySelector('#cities').hidden = false;
 document.querySelector('#springfield').onclick = () => {
    city.value = 'Springfield';
    // As React Select does: the prompt goes and the typing box turns transparent.
    city.style.opacity = 0;
    document.querySelector('#city-prompt').remove();
    document.querySelector('#cities').hidden = true;
 };
 if (location.pathname === '/unsafe') {
   const option = document.createElement('button');
   option.setAttribute('role', 'option');
   option.textContent = 'Springfield';
   option.onclick = event => {
     event.preventDefault();
     city.value = 'Springfield';
   };
   document.querySelector('#springfield').replaceWith(option);
 }
 if (location.pathname === '/dynamic') {
   document.querySelector('#project').addEventListener('input', () => {
      if (!document.querySelector('#extra')) {
        const label = document.createElement('label');
        label.innerHTML = 'What instrument did you use? ' +
          '<textarea id="extra" name="extra" required></textarea>';
        document.querySelector('form').append(label);
      }
   });
 }
</script>
</body>"""
SEND_METHODS = [("checked", "automated"), ("unchecked", "student"), ("scripted", "student")]
RESUME_TEXT = "Sample Applicant, synthetic sensor rig"


@pytest.fixture
def forms():
    with mock_form(HTML) as site:
        yield site


@pytest.fixture(params=["chrome", "msedge"])
def browser(request, root, monkeypatch):
    chosen = request.param
    launched = []

    def launch(playwright, path):
        profile = form_browser.profile_for(path)
        context = form_browser.open_profile(
            playwright,
            profile,
            channel=chosen,
            headless=True,
            service_workers="block",
            accept_downloads=False,
            viewport={"width": 1160, "height": 900},
            # The synthetic storage is on this computer; the real one is a public site.
            args=["--disable-features=LocalNetworkAccessChecks"],
        )
        launched.append(profile)
        return context, chosen

    real = ApplicationForm.recheck
    tick = ApplicationForm.tick
    switch = SimpleNamespace(change=None, student_click=False, close_window=False)

    def apply_change(session):
        if switch.change:
            change, switch.change = switch.change, None
            session.page.evaluate(change)
        return real(session)

    def student_tick(session, *, wait=False):
        if switch.student_click and session.state["state"] == "manual_submit":
            switch.student_click = False
            session.page.get_by_role("button", name="Submit application", exact=True).click(timeout=4000)
            wait = True
        if switch.close_window:
            switch.close_window = False
            session.page.close()
        return tick(session, wait=wait)

    monkeypatch.setattr(form_browser, "launch", launch)
    monkeypatch.setattr(ApplicationForm, "recheck", apply_change)
    monkeypatch.setattr(ApplicationForm, "tick", student_tick)
    try:
        yield switch, chosen, launched
    finally:
        browser_for(root).shutdown()


def studio_resume(root, application_id):
    """A one-bullet Studio version linked to the application; returns its version ID."""
    with Studio(root) as studio:
        _resume_id, version_id = studio.create_resume(
            "Lab", header={"name": "Sample Applicant", "contact": []}
        )
        section = studio.add_section(version_id, "Projects", "project")
        entry = studio.create_entry("project", "Synthetic Sensor Rig")
        studio.add_entry_to_section(section, entry)
        studio.add_bullet(version_id, entry, "Logged 40 readings a second.")
    applications.link_resume(root, application_id, version_id, "Lab · Version 1")
    return version_id


@pytest.fixture(autouse=True)
def read_by_rules(monkeypatch):
    """These tests are about filling a form in: reading it asks the model nothing."""
    real = scout.student_job

    def job(root, application_id):
        found, _ask = real(root, application_id)
        found.ask = None
        return found, None

    monkeypatch.setattr(scout, "student_job", job)


def prepared(root, api, site, *, path="/apply", studio=False):
    url = site.url + path
    app = post(api, "/api/applications", {"title": "Synthetic role", "link": url})
    base = f"/api/applications/{app['application_id']}/drafting"
    scan = post(api, base + "/scan", {"url": url})
    fields = {row["name"]: row["id"] for row in scan["package"]["fields"]}
    assert [row["name"] for row in scan["package"]["fields"] if row["resume_upload"]] == ["resume"]
    if studio:
        version_id = studio_resume(root, app["application_id"])
        attachment = post(api, base + "/resume-pdf", {"version_id": version_id})["attached"]
        data = (root / attachment).read_bytes()
    else:
        attachment = app["path"] + "/resume.pdf"
        data = typst.compile(RESUME_TEXT.encode())
        (root / attachment).write_bytes(data)
    values = {
        "first": "Sample Applicant",
        "project": "Tested a sensor.",
        "choice": "b",
        "tools": "python\nc",
        "certify": "Check",
        "schedule": "am",
        "available": "2027-05-06",
        "website": "https://example.invalid/",
        "count": "2",
        "city": "Springfield",
    }
    edited = post(
        api,
        base + "/edit",
        {
            "binding": scan["hash"],
            "answers": {fields[key]: val for key, val in values.items()},
            "files": [attachment],
            "uploads": {fields["resume"]: [attachment]},
        },
    )
    return app, base, post(api, base + "/confirm", {"binding": edited["hash"]}), data


def test_expired_session_before_fill_hands_login_to_student_then_rechecks(root, browser):
    api = client(root)
    signed_in = True
    redirect = "/account/access?redirect=%2Fapply"
    page = b"""<form method="post" action="/receipt">
      <label>Project <textarea name="project"></textarea></label>
      <button type="submit">Submit application</button></form>"""

    def get(path):
        if path == "/apply" and not signed_in:
            return 302, b"", "text/html", "/session/start"
        if path == "/session/start":
            return 303, b"", "text/html", redirect
        if path.startswith("/account/access"):
            return (
                200,
                b"""<h1>Sign in</h1><input type="password">
              <script>setInterval(async () => {
                if (await (await fetch('/session')).text() === 'yes') location = '/apply';
              }, 100)</script>""",
            )
        if path == "/session":
            return 200, b"yes" if signed_in else b"no"
        return 200, page

    with mock_form(page, get=get) as site:
        url = site.url + "/apply"
        app = post(api, "/api/applications", {"title": "Synthetic role", "link": url})
        base = f"/api/applications/{app['application_id']}/drafting"
        scan = post(api, base + "/scan", {"url": url})
        field = scan["package"]["fields"][0]
        edited = post(api, base + "/edit", {"binding": scan["hash"], "answers": {field["id"]: "Sensor"}})
        binding = {"binding": post(api, base + "/confirm", {"binding": edited["hash"]})["hash"]}
        signed_in = False
        outcome = post(api, base + "/browser/start", binding)
        assert outcome["state"] == "handoff", outcome
        assert post(api, base + "/browser/recheck", binding)["state"] == "handoff"
        signed_in = True
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            time.sleep(0.25)
            outcome = post(api, base + "/browser/recheck", binding)
            if outcome["state"] != "handoff":
                break
        assert outcome["state"] == "manual_submit", outcome
        assert not site.posts

        # The same fields at another destination still require a fresh review.
        signed_in = False
        redirect = "/different-form"
        outcome = post(api, base + "/browser/start", binding)
        assert outcome["state"] == "blocked", outcome
        assert not site.posts


@pytest.mark.parametrize("browser", ["chrome"], indirect=True)
def test_ambiguous_saved_choice_tells_the_student_to_edit_the_draft(root, browser):
    api = client(root)
    html = b"""<form action="/receipt" method="post">
      <label>Preferred shift <select name="shift"><option value="">Choose</option>
        <option value="a">Morning</option><option value="b">Morning</option>
      </select></label><button type="submit">Submit application</button></form>"""
    with mock_form(html) as site:
        url = site.url + "/apply"
        app = post(api, "/api/applications", {"title": "Synthetic role", "link": url})
        base = f"/api/applications/{app['application_id']}/drafting"
        scan = post(api, base + "/scan", {"url": url})
        (field,) = scan["package"]["fields"]
        edited = post(api, base + "/edit", {"binding": scan["hash"], "answers": {field["id"]: "Morning"}})
        approved = post(api, base + "/confirm", {"binding": edited["hash"]})
        outcome = post(api, base + "/browser/start", {"binding": approved["hash"]})
        assert any(
            "Fill this in myself" in row["detail"] and "draft" in row["detail"]
            for row in outcome["differences"]
        )


def helper_call(name, args):
    # The helper's tools are plain functions, so the model names one without a namespace.
    return [call(name, args, namespace=None)]


def assert_resume_recorded(root, record, data, *, studio):
    """The record names the sent résumé and keeps its structure, as a manual record does."""
    record_dir = root / record["path"]
    resume = record["resume"]
    assert (record_dir / resume["file"]).read_bytes() == data
    structure = json.loads((record_dir / resume["structure"]).read_text("utf-8"))
    if studio:
        assert resume["kind"] == "studio" and resume["label"].startswith("Lab · ")
        assert structure["kind"] == "studio" and structure["version_id"] == resume["version_id"]
        bullet = structure["sections"][0]["entries"][0]["bullets"][0]
        assert bullet["text"] == "Logged 40 readings a second."
    else:
        assert resume == {"kind": "file", "file": "resume.pdf", "structure": "resume-structure.json"}
        assert structure["kind"] == "text" and structure["lines"] == [RESUME_TEXT]


@pytest.mark.parametrize(("system", "method"), SEND_METHODS)
@pytest.mark.parametrize(
    ("browser", "studio"), [("chrome", False), ("msedge", False), ("chrome", True)], indirect=["browser"]
)
def test_browser_sets_all_standard_and_custom_controls_and_records_exact_receipt(
    root,
    wire,
    browser,
    forms,
    monkeypatch,
    system,
    method,
    studio,
):
    switch, channel, profiles = browser
    if system == "checked":
        monkeypatch.setattr(greenhouse, "posting", lambda _url: ("mock", "123"))
        monkeypatch.setattr(greenhouse, "seed", lambda _url, _rows: None)
    api = client(root)
    connect(api)
    app, base, approved, data = prepared(
        root, api, forms, path="/scripted" if system == "scripted" else "/apply", studio=studio
    )
    assert approved["package"]["resume"]["marked"] is False
    assert ("version_id" in approved["package"]["resume"]) is studio
    binding = approved["hash"]
    # A plain match needs no AI. In Edge the list has none, so the AI picks.
    helped = channel == "msedge"
    image_fallback = system == "checked" and helped
    if helped:
        monkeypatch.setattr(Widget, "choose", lambda *_args, **_options: False)
        wire.output.append(helper_call("click_reference", {"ref": "field"}))
    if image_fallback:
        wire.output.extend(
            [
                message("I need a screenshot of the open menu."),
                helper_call("click_crop", {"crop": "options", "x": 10, "y": 9}),
            ]
        )
    elif helped:
        wire.output.append(helper_call("click_reference", {"ref": "option-1"}))
    ready = post(api, base + "/browser/start", {**MODEL, "binding": binding})
    assert ready["browser"] == channel and profiles[0].parent.name == "Application browser"
    assert profiles[0].exists() and not profiles[0].is_relative_to(root)
    assert len(wire.calls) == (3 if image_fallback else 2 if helped else 0) and all(
        not any(tool["name"] in {"attach", "submit"} for tool in body["tools"]) for _, body in wire.calls
    )
    if method == "student":
        assert ready["state"] == "manual_submit", ready
        post(api, base + "/browser/submit", {"binding": binding}, status=400)
        post(api, base + "/browser/record", {"binding": binding}, status=400)
        assert not forms.posts
        switch.student_click = True
        deadline = time.monotonic() + 20
        outcome = {}
        while time.monotonic() < deadline:
            outcome = api.get(base + "/browser").json()
            if forms.posts and outcome.get("state") == (
                "submitted" if system == "unchecked" else "student_control"
            ):
                break
            time.sleep(0.1)
        if system == "scripted":
            # This site never says it received the application, so the student does, even after
            # closing the browser window.
            assert outcome["state"] == "student_control", outcome
            switch.close_window = True
            while switch.close_window and time.monotonic() < deadline:
                time.sleep(0.1)
            assert not switch.close_window
            assert api.get(base + "/browser").json()["state"] == "student_control"
            assert not api.get(f"/api/applications/{app['application_id']}").json()["submissions"]
            outcome = post(api, base + "/browser/record", {"binding": binding})
    else:
        assert ready["state"] == "ready", ready
        assert not forms.posts
        if channel == "msedge":
            wire.output.extend(
                [
                    [call("submit_confirmed_application", {"package_id": binding})],
                    message("The confirmed application was submitted."),
                ]
            )
            post(api, "/api/ai/runs", {**MODEL, "kind": "chat", "prompt": "Submit this confirmed package."})
            outcome = api.get(base + "/browser").json()
        else:
            outcome = post(api, base + "/browser/submit", {"binding": binding})
    assert outcome["state"] == "submitted", outcome
    assert len(forms.posts) == 1
    raw = forms.posts[0][1]
    for value in (b"Sample Applicant", b"Tested a sensor.", b"Springfield", b"2027-05-06", data):
        assert value in raw
    submissions = api.get(f"/api/applications/{app['application_id']}").json()["submissions"]
    assert len(submissions) == 1 and submissions[0]["method"] == method
    record_dir = root / submissions[0]["path"]
    assert_resume_recorded(root, submissions[0], data, studio=studio)
    assert hashlib.sha256(data).hexdigest() in (record_dir / "confirmed-package.json").read_text("utf-8")
    snapshot = json.loads((record_dir / "confirmed-package.json").read_text("utf-8"))
    assert "observed" in snapshot
    if method == "student":
        assert submissions[0]["confirmation_source"] == "student"
        assert snapshot["observation_stage"] == "before_handover"
    if method == "automated":
        post(api, base + "/browser/submit", {"binding": binding})
        assert len(forms.posts) == 1
    post(api, base + "/browser/close")


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ("() => document.querySelector('#source').value = 'injected'", "hidden"),
        ("() => history.pushState({}, '', '/changed')", "URL changed"),
        ("() => document.querySelector('form').action = '/different'", "action"),
        (None, "package"),
        ("resume", "package"),
    ],
)
def test_checked_submit_refuses_an_altered_page_or_package(
    root, wire, browser, forms, monkeypatch, change, expected
):
    switch, _, _ = browser
    monkeypatch.setattr(greenhouse, "posting", lambda _url: ("mock", "123"))
    monkeypatch.setattr(greenhouse, "seed", lambda _url, _rows: None)
    api = client(root)
    connect(api)
    _, base, approved, _ = prepared(root, api, forms)
    binding = approved["hash"]
    wire.output.extend(
        [
            helper_call("click_reference", {"ref": "field"}),
            helper_call("click_reference", {"ref": "option-1"}),
        ]
    )
    opened = post(api, base + "/browser/start", {**MODEL, "binding": binding})
    assert opened["state"] == "ready", opened
    if change is None:
        field = next(row["id"] for row in approved["package"]["fields"] if row["name"] == "project")
        post(api, base + "/edit", {"binding": binding, "answers": {field: "The wording changed."}})
        outcome = post(api, base + "/browser/submit", {"binding": binding}, status=400)
    elif change == "resume":
        # Unmarking the résumé changes what was confirmed, so Submit waits for a new confirmation.
        files = [item["path"] for item in approved["package"]["files"]]
        edited = post(api, base + "/edit", {"binding": binding, "files": files, "resume": ""})
        assert edited["hash"] != binding and not edited["confirmed"]
        outcome = post(api, base + "/browser/submit", {"binding": binding}, status=400)
        post(api, base + "/browser/submit", {"binding": edited["hash"]}, status=400)
    else:
        switch.change = change
        outcome = post(api, base + "/browser/submit", {"binding": binding})
        assert outcome["state"] == "blocked", outcome
    assert expected in json.dumps(outcome)
    assert not forms.posts


@pytest.mark.parametrize("studio", [False, True])
def test_copy_sheet_record_keeps_the_resume_and_refuses_one_outside_the_package(root, forms, studio):
    api = client(root)
    app, base, approved, data = prepared(root, api, forms, studio=studio)
    files = [item["path"] for item in approved["package"]["files"]]
    outside = app["path"] + "/other.pdf"
    (root / outside).write_bytes(typst.compile(b"Synthetic other file"))
    refused = api.post(
        base + "/edit",
        json={"binding": approved["hash"], "files": files, "resume": outside},
        headers=foundation.HEADERS,
    )
    assert refused.status_code == 400 and "attachments as the résumé" in refused.json()["detail"]
    # Only the application's linked résumé or the tailored one can be frozen into its folder.
    post(api, base + "/resume-pdf", {"version_id": "ver_unlinked"}, status=400)
    if studio:
        linked = approved["package"]["resume"]["version_id"]
        # Attaching the unchanged version again reuses its PDF instead of adding a copy.
        assert post(api, base + "/resume-pdf", {"version_id": linked})["attached"] == files[0]
        with Studio(root) as store:
            tailored = store.new_version(linked)
        (root / app["path"] / ".drafting" / "tailored-resume.json").write_text(
            json.dumps({"saved": {"version": tailored, "wording_reviews": []}}), encoding="utf-8"
        )
        offered = api.get(base).json()["resume_versions"]
        assert [row["version_id"] for row in offered] == [linked, tailored]
        with Studio(root) as store:
            original = store.version(linked)["sections"][0]["entries"][0]["id"]
            store.update_entry(original, title="Edited after attaching the résumé")
    assert api.get(base + "/copy-sheet").status_code == 200
    saved = post(api, base + "/record", {"binding": approved["hash"], "sent": True})
    assert saved["method"] == "manual"
    assert_resume_recorded(root, saved, data, studio=studio)
    practice = api.get(f"/api/applications/{app['application_id']}/interview-prep/{saved['submission_id']}")
    assert practice.status_code == 200
    if studio:
        assert practice.json()["sections"] == [{"title": "Projects", "entries": ["Synthetic Sensor Rig"]}]
    else:
        assert practice.json() == {"kind": "lines", "lines": [RESUME_TEXT], "corrected": False}
    package = json.loads((root / saved["path"] / "confirmed-package.json").read_text("utf-8"))
    assert package["resume"]["path"] == files[0]


@pytest.mark.parametrize("same_bytes", [False, True])
def test_drafting_read_flags_a_studio_resume_edited_after_it_was_attached(
    root, forms, monkeypatch, same_bytes
):
    from student_workspace.studio import export

    api = client(root)
    app, base, approved, data = prepared(root, api, forms, studio=True)
    version_id = approved["package"]["resume"]["version_id"]
    assert api.get(base).json()["resume_stale"] is False
    with Studio(root) as store:
        bullet = store.version(version_id)["sections"][0]["entries"][0]["bullets"][0]["id"]
        store.edit_bullet(version_id, bullet, "Logged 99 readings a second.")
    # The frozen file is unchanged, but it no longer matches the working version the
    # package names, so the review must say so instead of presenting the live preview.
    current = api.get(base).json()
    assert current["resume_stale"] is True
    assert current["hash"] == approved["hash"]
    if same_bytes:
        # The application may have changed its linked starting point after this package was saved.
        applications.link_resume(root, app["application_id"], None)
        monkeypatch.setattr(export, "build", lambda *_args: data)
    previous = approved["package"]["resume"]["path"]
    attached = post(api, base + "/resume-pdf", {"version_id": version_id, "replace_path": previous})[
        "attached"
    ]
    assert attached != previous
    assert ((root / attached).read_bytes() == data) is same_bytes
    assert (root / previous).read_bytes() == data
    (upload,) = current["package"]["uploads"]
    saved = post(
        api,
        base + "/edit",
        {
            "binding": current["hash"],
            "files": [attached],
            "resume": attached,
            "uploads": {upload: [attached]},
        },
    )
    assert saved["resume_stale"] is False
    assert saved["hash"] != current["hash"]
    assert saved["confirmed"] is False
    assert saved["package"]["resume"]["path"] == attached
    assert saved["package"]["uploads"] == {upload: [attached]}
    # A résumé that is not a frozen Studio file is never stale in this sense.
    url = forms.url + "/apply"
    other = post(api, "/api/applications", {"title": "Other synthetic role", "link": url})
    base2 = f"/api/applications/{other['application_id']}/drafting"
    scan = post(api, base2 + "/scan", {"url": url})
    attachment = other["path"] + "/resume.pdf"
    (root / attachment).write_bytes(typst.compile(b"Synthetic file resume"))
    resume_field = next(row["id"] for row in scan["package"]["fields"] if row["resume_upload"])
    post(
        api,
        base2 + "/edit",
        {"binding": scan["hash"], "files": [attachment], "uploads": {resume_field: [attachment]}},
    )
    assert api.get(base2).json()["resume_stale"] is False


def test_drafting_read_checks_a_studio_resume_without_rendering_it(root, forms, monkeypatch):
    from student_workspace.studio import export, render

    api = client(root)
    app, base, approved, _data = prepared(root, api, forms, studio=True)
    version_id = approved["package"]["resume"]["version_id"]

    def refuse(*_args, **_kwargs):
        raise AssertionError("reading the package must not render the résumé")

    monkeypatch.setattr(export, "build", refuse)
    monkeypatch.setattr(export, "compile_source", refuse)
    monkeypatch.setattr(render, "compile_source", refuse)
    assert drafting.read(root, app["application_id"])["resume_stale"] is False
    with Studio(root) as store:
        bullet = store.version(version_id)["sections"][0]["entries"][0]["bullets"][0]["id"]
        store.edit_bullet(version_id, bullet, "Logged 99 readings a second.")
    assert drafting.read(root, app["application_id"])["resume_stale"] is True
    assert api.get(base).json()["resume_stale"] is True
    # A file attached before the version's source was recorded is never reported stale.
    listed = drafting._studio_pdfs_path(root, app["application_id"])
    rows = json.loads(listed.read_text("utf-8"))
    for row in rows.values():
        del row["source_sha256"]
    listed.write_text(json.dumps(rows), "utf-8")
    assert drafting.read(root, app["application_id"])["resume_stale"] is False


def test_confirm_refuses_a_package_with_a_required_answer_or_upload_missing(root, forms):
    api = client(root)
    _app, base, approved, _data = prepared(root, api, forms)
    fields = {row["name"]: row for row in approved["package"]["fields"]}
    files = [item["path"] for item in approved["package"]["files"]]
    uploads = approved["package"]["uploads"]
    project = fields["project"]["id"]
    # A direct API call (or an agent) cannot confirm what the review would refuse.
    cleared = post(
        api,
        base + "/edit",
        {"binding": approved["hash"], "answers": {project: ""}, "files": files, "uploads": uploads},
    )
    assert cleared["confirmed"] is False and cleared["hash"] != approved["hash"]
    refused = api.post(base + "/confirm", json={"binding": cleared["hash"]}, headers=foundation.HEADERS)
    assert refused.status_code == 400 and "Answer Project" in refused.json()["detail"]
    assert api.get(base).json()["confirmed"] is False
    # Choosing to fill it in yourself settles it, and so does an answer.
    manual = post(
        api,
        base + "/edit",
        {
            "binding": cleared["hash"],
            "answers": {project: drafting.STUDENT},
            "files": files,
            "uploads": uploads,
        },
    )
    assert post(api, base + "/confirm", {"binding": manual["hash"]})["confirmed"] is True
    filled = post(
        api,
        base + "/edit",
        {
            "binding": manual["hash"],
            "answers": {project: "Tested a sensor."},
            "files": files,
            "uploads": uploads,
        },
    )
    assert filled["confirmed"] is False
    assert post(api, base + "/confirm", {"binding": filled["hash"]})["confirmed"] is True
    # A required upload left empty is refused the same way.
    unattached = post(api, base + "/edit", {"binding": filled["hash"], "files": []})
    refused = api.post(base + "/confirm", json={"binding": unattached["hash"]}, headers=foundation.HEADERS)
    assert refused.status_code == 400 and "Attach a file for Resume" in refused.json()["detail"]


def test_the_student_marks_the_resume_and_a_new_mark_needs_confirming_again(root, forms):
    api = client(root)
    app, base, approved, _data = prepared(root, api, forms)
    cover = app["path"] + "/cover.pdf"
    (root / cover).write_bytes(typst.compile(b"Synthetic cover letter"))
    files = [item["path"] for item in approved["package"]["files"]] + [cover]
    marked = post(api, base + "/edit", {"binding": approved["hash"], "files": files, "resume": cover})
    assert marked["package"]["resume"] == {"path": cover, "name": "cover.pdf", "marked": True}
    assert marked["hash"] != approved["hash"] and not marked["confirmed"]
    post(api, base + "/record", {"binding": approved["hash"], "sent": True}, status=400)
    # The mark stays when the package is saved again without one.
    assert post(api, base + "/edit", {"binding": marked["hash"], "files": files})["hash"] == marked["hash"]
    post(api, base + "/confirm", {"binding": marked["hash"]})
    saved = post(api, base + "/record", {"binding": marked["hash"], "sent": True})
    assert saved["resume"]["file"] == "cover.pdf"
    unmarked = post(api, base + "/edit", {"binding": marked["hash"], "files": files, "resume": ""})
    assert unmarked["package"]["resume"] == {"path": None, "marked": True}
    post(api, base + "/confirm", {"binding": unmarked["hash"]})
    saved = post(api, base + "/record", {"binding": unmarked["hash"], "sent": True})
    assert saved["resume"] is None and {"resume.pdf", "cover.pdf"} <= {row["name"] for row in saved["files"]}
    assert not any(row["name"] == "resume-structure.json" for row in saved["files"])


def test_unsafe_helper_calls_are_rejected_and_failed_field_goes_to_student(root, wire, browser, forms):
    switch, _, _ = browser
    api = client(root)
    connect(api)
    _, base, package, _ = prepared(root, api, forms, path="/unsafe")
    binding = package["hash"]
    wire.output.extend(
        [
            helper_call("navigate", {"url": forms.url + "/wrong"}),
            helper_call("address_bar", {"text": "example.invalid"}),
            helper_call("click_reference", {"ref": "field"}),
            helper_call("click_reference", {"ref": "option-1"}),
            helper_call("click_crop", {"crop": "options", "x": 10, "y": 9}),
            message("The field is incomplete."),
        ]
    )
    outcome = post(api, base + "/browser/start", {**MODEL, "binding": binding})
    assert outcome["state"] == "handoff", outcome
    assert any(item["field"] == "City" for item in outcome["differences"])
    assert len(wire.calls) == 6
    for request_index in (1, 2, 5):
        assert wire.calls[request_index][1]["input"][-2]["output"] == "Action refused."
    assert any(
        item["type"] == "input_text" and item["text"].startswith("options crop")
        for item in wire.calls[4][1]["input"][-1]["content"]
    )
    assert not forms.posts
    switch.change = """() => {
      document.querySelector('#city').value = 'Springfield';
      document.querySelector('#cities').hidden = true;
    }"""
    outcome = post(api, base + "/browser/recheck", {"binding": binding})
    assert outcome["state"] == "manual_submit", outcome
    assert not forms.posts


def test_new_question_returns_to_drafting_and_requires_new_confirmation(root, wire, browser, forms):
    api = client(root)
    connect(api)
    _, base, package, _ = prepared(root, api, forms, path="/dynamic")
    binding = package["hash"]
    outcome = post(api, base + "/browser/start", {"binding": binding})
    assert outcome["state"] == "review", outcome
    view = outcome["draft"]
    assert not view["confirmed"] and view["hash"] != binding
    field = next(row for row in view["package"]["fields"] if row["name"] == "extra")
    wire.output.append(message({"answers": [{"id": field["id"], "text": "A voltmeter."}], "warnings": []}))
    drafted = post(api, base + "/draft", {**MODEL, "binding": view["hash"]})
    assert drafted["package"]["answers"][field["id"]] == "A voltmeter."
    assert drafted["confirmed"] is False and not forms.posts


def test_captcha_hands_control_to_student_without_helper(root, wire, browser, forms):
    switch, _, _ = browser
    api = client(root)
    connect(api)
    _, base, package, _ = prepared(root, api, forms)
    binding = package["hash"]
    switch.change = """() => {
      const panel = document.createElement('div');
      panel.setAttribute('data-captcha-challenge','');
      panel.style.height = '250px';
      panel.textContent = 'Verify you are human';
      document.body.prepend(panel);
    }"""
    outcome = post(api, base + "/browser/start", {**MODEL, "binding": binding})
    assert outcome["state"] == "captcha", outcome
    assert not wire.calls and not forms.posts


def test_cookie_banner_is_handed_off_and_optional_cookies_can_be_declined(root, browser, forms):
    switch, _, _ = browser
    api = client(root)
    _, base, package, _ = prepared(root, api, forms)
    binding = package["hash"]
    switch.change = """() => {
      const dialog = document.createElement('section');
      dialog.setAttribute('role', 'dialog');
      dialog.setAttribute('aria-label', 'Cookie Consent');
      dialog.innerHTML = '<button type="button">Accept all</button>';
      document.body.prepend(dialog);
    }"""
    outcome = post(api, base + "/browser/start", {"binding": binding})
    assert outcome["state"] == "cookies", outcome
    switch.change = """() => {
      const dialog = document.querySelector('[role=dialog]');
      const decline = document.createElement('button');
      decline.type = 'button';
      decline.textContent = 'Decline all';
      decline.onclick = () => dialog.remove();
      dialog.append(decline);
    }"""
    outcome = post(api, base + "/browser/recheck", {"binding": binding})
    assert outcome["state"] == "manual_submit", outcome
    assert not forms.posts


def test_unchecked_page_cannot_submit_without_a_trusted_browser_click(root, browser, forms):
    switch, _, _ = browser
    api = client(root)
    _, base, package, _ = prepared(root, api, forms)
    binding = package["hash"]
    outcome = post(api, base + "/browser/start", {"binding": binding})
    assert outcome["state"] == "manual_submit", outcome
    switch.change = """async () => {
      const form = document.querySelector('form');
      try { await fetch(form.action, {method: 'POST', body: new FormData(form)}); }
      catch { /* The browser guard aborts the request. */ }
    }"""
    post(api, base + "/browser/recheck", {"binding": binding})
    assert not forms.posts


def test_browser_fills_the_reviewed_value_when_two_options_share_a_label(root, wire, browser):
    switch, _, _ = browser
    api = client(root)
    connect(api)
    html = b"""<form action="/receipt" method="post">
        <label>Which office do you prefer? <select name="office" required>
          <option value="">Select...</option>
          <option value="first">Hybrid</option><option value="second">Hybrid</option>
        </select></label>
        <button type="submit">Submit application</button>
        </form>"""
    with mock_form(html) as site:
        url = site.url + "/apply"
        app = post(api, "/api/applications", {"title": "Synthetic role", "link": url})
        base = f"/api/applications/{app['application_id']}/drafting"
        scanned = post(api, base + "/scan", {"url": url})
        field_id = scanned["package"]["fields"][0]["id"]
        wire.output.append(message({"answers": [{"id": field_id, "text": "second"}], "warnings": []}))
        drafted = post(api, base + "/draft", {**MODEL, "binding": scanned["hash"]})
        assert drafted["package"]["answers"][field_id] == drafting.STUDENT
        edited = post(api, base + "/edit", {"binding": drafted["hash"], "answers": {field_id: "second"}})
        reviewed = post(api, base + "/confirm", {"binding": edited["hash"]})
        binding = reviewed["hash"]
        assert post(api, base + "/browser/start", {"binding": binding})["state"] == "manual_submit"
        switch.change = """() => {
            if (document.querySelector('select').value !== 'second') {
                throw new Error('Browser selected the wrong Hybrid option');
            }
        }"""
        assert post(api, base + "/browser/recheck", {"binding": binding})["state"] == "manual_submit"
        assert switch.change is None
        assert site.posts == []


def test_a_form_with_no_place_for_the_resume_is_filled_without_it(root, browser):
    switch, _, _ = browser
    api = client(root)
    html = b"""<form action="/receipt" method="post"><label>Nickname <input name="nick" required></label>
        <button type="submit">Submit application</button></form>"""
    with mock_form(html) as site:
        url = site.url + "/apply"
        app = post(api, "/api/applications", {"title": "Synthetic role", "link": url})
        base = f"/api/applications/{app['application_id']}/drafting"
        scanned = post(api, base + "/scan", {"url": url})
        attached = post(
            api, base + "/resume-pdf", {"version_id": studio_resume(root, app["application_id"])}
        )["attached"]
        field = scanned["package"]["fields"][0]["id"]
        edited = post(
            api, base + "/edit", {"binding": scanned["hash"], "answers": {field: "Sam"}, "files": [attached]}
        )
        binding = post(api, base + "/confirm", {"binding": edited["hash"]})["hash"]
        assert post(api, base + "/browser/start", {**MODEL, "binding": binding})["state"] == "manual_submit"
        switch.student_click = True
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if api.get(base + "/browser").json().get("state") == "submitted":
                break
            time.sleep(0.1)
        assert len(site.posts) == 1
    (sent,) = api.get(f"/api/applications/{app['application_id']}").json()["submissions"]
    # The record says what went: no résumé.
    assert sent["method"] == "student" and not sent.get("resume")
    assert not list((root / sent["path"]).glob("*.pdf"))


@pytest.mark.parametrize("browser", ["chrome"], indirect=True)
@pytest.mark.parametrize("scroller", ["page", "panel"])
@pytest.mark.parametrize("late", [True, False])
def test_a_long_form_whose_list_search_comes_and_goes_is_filled(root, browser, scroller, late):
    """Filling scrolls the first questions out of view, and a phone list loads its hidden search late."""
    api = client(root)
    panel = 'style="height:600px;overflow:auto"' if scroller == "panel" else ""
    questions = "".join(
        f'<p style="margin-bottom:700px"><label>Question {n} <input name="q{n}" required></label></p>'
        for n in range(6)
    )
    search = '<input type="search" id="list-search" aria-label="Search" style="display:none">'
    shown = {"search": not late}

    def page(_path):
        return 200, (
            f'<div {panel}><form action="/receipt" method="post">{questions}'
            f"{search if shown['search'] else ''}"
            '<button type="submit">Submit application</button></form></div>'
        ).encode()

    with mock_form(b"", get=page) as site:
        url = site.url + "/apply"
        app = post(api, "/api/applications", {"title": "Synthetic role", "link": url})
        base = f"/api/applications/{app['application_id']}/drafting"
        scan = post(api, base + "/scan", {"url": url})
        answers = {row["id"]: "Synthetic" for row in scan["package"]["fields"] if row["name"].startswith("q")}
        assert len(answers) == 6
        edited = post(api, base + "/edit", {"binding": scan["hash"], "answers": answers})
        binding = post(api, base + "/confirm", {"binding": edited["hash"]})["hash"]
        shown["search"] = late
        outcome = post(api, base + "/browser/start", {"binding": binding})
        assert outcome["state"] == "manual_submit", outcome
        assert site.posts == []
        # Closing the browser ends form filling, so the app may close without a warning.
        assert api.get("/api/app/busy").json()["form_filling"] is True
        assert post(api, base + "/browser/close", {})["state"] == "closed"
        deadline = time.monotonic() + 5
        while (busy := api.get("/api/app/busy").json()["form_filling"]) and time.monotonic() < deadline:
            time.sleep(0.1)
        assert busy is False


def test_unchecked_scripted_handoff_blocks_a_changed_hidden_field(root, browser, forms):
    switch, _, _ = browser
    api = client(root)
    _, base, package, _ = prepared(root, api, forms, path="/scripted")
    switch.change = "() => document.querySelector('#source').value = 'changed'"
    outcome = post(api, base + "/browser/start", {"binding": package["hash"]})
    assert outcome["state"] == "blocked", outcome
    assert "hidden, disabled, or off-screen value changed" in json.dumps(outcome)
    assert not forms.posts


HOSTED_PAGE = b"""<!doctype html><body>
<form id="application-form" method="get" action="/mock/jobs/123">
  <label>First Name <input id="first_name" required></label>
  <label>Project <textarea id="question_42" required></textarea></label>
  <label>Technology <select id="question_43" required><option value="">Choose</option>
    <option value="17">Python</option></select></label>
  <div class="file-upload" role="group" aria-labelledby="upload-label-resume" aria-required="true">
    <div id="upload-label-resume">Resume</div>
    <input id="resume" type="file" style="position:absolute;clip:rect(0,0,0,0)" required>
  </div>
  <input type="hidden" id="source" value="original">
  <button type="submit">Submit application</button>
</form>
<script>
let attachment;
const loaders = window.__remixContext.state.loaderData;
const submitPath = loaders['routes/$url_token_.jobs_.$job_post_id'].submitPath;
const policy = fetch(loaders.root.ENV.JBEN_URL +
  '/uncacheable_attributes/presigned_fields?fields%5B%5D=resume').then(r => r.json());
const field = document.querySelector('#resume');
field.onchange = async () => {
  const form = new FormData();
  const config = await policy;
  const key = config.resume.key.replace('{timestamp}', String(Date.now())).replace('{unique_id}', 'abc123');
  const file = field.files[0];
  form.append('utf8', '\xe2\x9c\x93');
  for (const [name,value] of Object.entries(config.resume.fields)) form.append(name, value);
  form.append('key', key);
  form.append('authenticity_token', '1234');
  form.append('Content-Type', 'application/octet-stream');
  form.append('file', document.body.dataset.mode === 'upload' ? new File(['changed'], file.name) : file);
  const uploader = field.closest('.file-upload');
  field.remove();
  // As the hosted form does: the file counts as attached once its progress was seen.
  let sent = 0;
  const status = await new Promise(done => {
    const xhr = new XMLHttpRequest();
    xhr.upload.onprogress = event => { sent = event.loaded / event.total; };
    xhr.onloadend = () => done(xhr.status);
    xhr.open('POST', config.url);
    xhr.send(form);
  });
  if (status >= 200 && status < 300 && sent >= 1) {
    attachment = {name:file.name, url:config.url + '/' + key};
    const label = document.createElement('div');
    label.className = 'file-upload__filename';
    label.textContent = file.name;
    uploader.append(label);
  }
};
document.querySelector('form').onsubmit = async event => {
  event.preventDefault();
  if (!attachment) return;
  const body = {
    fingerprint: 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',
    job_application: {
      first_name: document.querySelector('#first_name').value,
      last_name: '', email: '', from_job_board_renderer: true,
      resume_url: attachment.url, resume_url_filename: attachment.name,
      answers_attributes: {
        42: {question_id:'42', priority:0, text_value:document.querySelector('#question_42').value},
        43: {question_id:'43', priority:1, answer_selected_options_attributes:{
          0:{question_option_id:document.querySelector('#question_43').value}
        }},
      },
      demographic_answers:[], data_compliance:{}, attachments:{}, mapped_url_token:null,
      employments:[{start_date:{month:null,year:null}, end_date:{month:null,year:null}, current:false}],
      educations:[{school_name_id:null, degree_id:null, discipline_id:null}],
      appcast_click_id:null, time_zone:Intl.DateTimeFormat().resolvedOptions().timeZone,
    },
  };
  const original = JSON.stringify(body);
  const altered = document.body.dataset.mode === 'json';
  if (altered) body.job_application.answers_attributes[42].text_value = 'changed';
  if (document.body.dataset.mode === 'reference') body.job_application.resume_url += '-other';
  const destination = document.body.dataset.mode === 'destination' ? '/different' : submitPath;
  body['g-recaptcha-enterprise-token'] = 'synthetic token';
  const send = text => fetch(destination, {
    method:'POST', headers:{'Content-Type':'application/json'}, body:text
  });
  const response = await send(JSON.stringify(body)).catch(() => altered ? send(original) : null);
  if (response?.ok) location.assign('/mock/jobs/123/confirmation');
};
</script></body>"""


@pytest.fixture
def hosted_form(monkeypatch):
    received = []

    def board_get(path):
        if path.startswith("/uncacheable_attributes/presigned_fields?"):
            return (
                200,
                json.dumps(
                    {
                        "url": storage.url + "/storage",
                        "resume": {
                            "key": "fixture/uploads/resume/{timestamp}-{unique_id}",
                            "fields": {
                                "policy": "synthetic policy",
                                "x-amz-signature": "synthetic signature",
                            },
                        },
                    }
                ).encode(),
                "application/json",
            )
        return 404, b"Missing"

    def posting_get(path):
        if path == "/mock/jobs/123/confirmation":
            return 200, b"<p>Thank you for applying.</p>"
        payload = {
            "state": {
                "loaderData": {
                    "root": {"ENV": {"JBEN_URL": board.url}},
                    "routes/$url_token_.jobs_.$job_post_id": {
                        "jobPostId": "123",
                        "urlToken": "mock",
                        "submitPath": board.url + "/mock/jobs/123",
                        "confirmationPath": "/mock/jobs/123/confirmation",
                        "jobPost": {
                            "fingerprint": "a" * 40,
                            "questions": [
                                {"fields": [{"name": "first_name", "type": "input_text"}]},
                                {"fields": [{"name": "question_42", "type": "textarea"}]},
                                {"fields": [{"name": "question_43", "type": "multi_value_single_select"}]},
                                {"fields": [{"name": "resume", "type": "input_file"}]},
                            ],
                        },
                    },
                }
            },
        }
        page = HOSTED_PAGE.replace(
            b"<body>",
            b"<body><script>window.__remixContext = " + json.dumps(payload).encode() + b";</script>",
            1,
        )
        return 200, page

    with (
        mock_form(b"", post=lambda _path: (201, b""), posts=received, cors=True) as storage,
        mock_form(
            b"", get=board_get, post=lambda _path: (200, b"{}", "application/json"), posts=received, cors=True
        ) as board,
        mock_form(b"", get=posting_get, posts=received) as site,
    ):
        monkeypatch.setattr(greenhouse, "posting", lambda _url: ("mock", "123"))
        monkeypatch.setattr(greenhouse, "seed", lambda _url, _rows: None)
        monkeypatch.setattr(
            greenhouse_transport, "target_for", lambda _url: (board.url, "mock", "123", "/mock/jobs/123")
        )
        monkeypatch.setattr(greenhouse_transport, "storage_url", lambda url: url == storage.url + "/storage")
        yield site


@pytest.mark.parametrize(
    ("change", "messages", "requests"),
    [
        ("exact", "confirmed receipt", ["/storage", "/mock/jobs/123"]),
        ("upload", "upload file or SHA-256 differs", []),
        ("json", "JSON differs", ["/storage"]),
        ("reference", "JSON differs", ["/storage"]),
        ("destination", "destination differs", ["/storage"]),
        ("hidden", "hidden, disabled, or off-screen value changed", []),
    ],
)
def test_hosted_greenhouse_compares_upload_and_application_json(
    root, browser, hosted_form, change, messages, requests
):
    switch, _, _ = browser
    api = client(root)
    url = hosted_form.url + "/mock/jobs/123"
    app = post(api, "/api/applications", {"title": "Synthetic role", "link": url})
    base = f"/api/applications/{app['application_id']}/drafting"
    draft = post(api, base + "/scan", {"url": url})
    assert draft["package"]["submit_url"] != url
    fields = {row["name"]: row["id"] for row in draft["package"]["fields"]}
    attachment = app["path"] + "/resume.pdf"
    data = b"%PDF-1.4\nsynthetic hosted resume"
    (root / attachment).write_bytes(data)
    edited = post(
        api,
        base + "/edit",
        {
            "binding": draft["hash"],
            "answers": {
                fields["first_name"]: "Sample",
                fields["question_42"]: "Synthetic project",
                fields["question_43"]: "17",
            },
            "files": [attachment],
            "uploads": {fields["resume"]: [attachment]},
        },
    )
    approved = post(api, base + "/confirm", {"binding": edited["hash"]})
    binding = approved["hash"]
    outcome = post(api, base + "/browser/start", {"binding": binding})
    assert outcome["state"] == "ready", outcome
    assert not hosted_form.posts
    switch.change = (
        "() => document.querySelector('#source').value = 'changed'"
        if change == "hidden"
        else f"() => document.body.dataset.mode = {json.dumps(change)}"
    )
    outcome = post(api, base + "/browser/submit", {"binding": binding})
    assert outcome["state"] == ("submitted" if change == "exact" else "blocked"), outcome
    assert messages in json.dumps(outcome)
    assert [path for path, _ in hosted_form.posts] == requests
    if change == "exact":
        assert data in hosted_form.posts[0][1]
        record = api.get(f"/api/applications/{app['application_id']}").json()["submissions"][0]
        assert record["method"] == "automated"
        assert (root / record["path"] / "resume.pdf").read_bytes() == data
        snapshot = json.loads((root / record["path"] / "confirmed-package.json").read_text("utf-8"))
        assert snapshot["submit_url"] == draft["package"]["submit_url"]


def test_greenhouse_api_seeds_closed_options(monkeypatch):
    from io import BytesIO

    asked = []
    fixture = {
        "questions": [
            {
                "fields": [
                    {
                        "name": "question_1",
                        "type": "multi_value_single_select",
                        "values": [{"label": "Red", "value": 42}],
                    }
                ]
            }
        ],
        "location_questions": [],
    }

    def fetch(url, *, timeout):
        asked.append(url)
        return BytesIO(json.dumps(fixture).encode())

    monkeypatch.setattr(greenhouse, "build_opener", lambda *_: SimpleNamespace(open=fetch))
    rows = [
        {"name": "question_1", "options": []},
        {"name": "different", "options": []},
        {"name": "question_1", "options": [], "kind": "checkbox"},
    ]
    greenhouse.seed("https://job-boards.greenhouse.io/example/jobs/123", rows)
    assert asked == ["https://boards-api.greenhouse.io/v1/boards/example/jobs/123?questions=true"]
    assert rows[0]["options"] == [{"label": "Red", "value": "42", "disabled": False}]
    assert rows[1]["options"] == rows[2]["options"] == []
    assert greenhouse.posting("https://job-boards.greenhouse.io.example.invalid/example/jobs/123") is None


def test_greenhouse_degrees_are_offered_and_option_numbers_are_kept(monkeypatch):
    from io import BytesIO

    def fetch(url, *, timeout):
        items = [{"id": 7980000001, "text": "Bachelor's Degree"}]
        return BytesIO(json.dumps({"items": items} if "education" in url else {"questions": []}).encode())

    monkeypatch.setattr(greenhouse, "build_opener", lambda *_: SimpleNamespace(open=fetch))
    rows = [{"name": "degree--0", "options": []}]
    greenhouse.seed("https://job-boards.greenhouse.io/example/jobs/123", rows)
    rows.append({"name": "discipline--0", "options": []})
    greenhouse.seed("https://job-boards.greenhouse.io/example/jobs/123", rows)
    assert rows.pop()["options"]
    # Ten digits look like a phone number, and the site's own number must survive.
    (cleaned,) = drafting._clean_rows(rows)
    assert cleaned["options"] == [{"label": "Bachelor's Degree", "value": "7980000001", "disabled": False}]


def test_a_school_list_is_searched_only_for_a_confirmed_answer():
    hosted = greenhouse_transport.Hosted.for_page("https://job-boards.greenhouse.io/example/jobs/123")
    hosted.lookups = {"example state university"}
    schools = "https://boards.greenhouse.io/v1/boards/example/education/schools"
    assert hosted._looks_up(schools + "?page=1")
    assert hosted._looks_up(schools + "?term=Example+State&page=1")
    for address in (
        schools + "?term=someone%40example.test&page=1",
        schools + "?term=Example&page=1&extra=1",
        schools.replace("/example/", "/other/") + "?page=1",
        "https://elsewhere.example/v1/boards/example/education/schools?page=1",
    ):
        assert not hosted._looks_up(address)


@pytest.mark.parametrize(
    ("saved", "shown", "same"),
    [
        ("3105550100", "(310) 555-0100", True),
        ("3105550100", "+1 310 555 0100", True),
        ("3105550100", "(310) 555-0101", False),
        ("0100", "3105550100", False),
    ],
)
def test_a_phone_number_is_the_same_however_the_site_spaces_it(saved, shown, same):
    assert greenhouse_transport.same_phone(saved, shown) is same


def test_schooling_is_sent_with_the_ids_the_boards_lists_gave():
    hosted = greenhouse_transport.Hosted.for_page("https://job-boards.greenhouse.io/example/jobs/123")
    hosted.lookups = {"example state university"}
    reply = SimpleNamespace(
        status=200,
        body=lambda: json.dumps({"items": [{"id": 71, "text": "Example State - University"}]}).encode(),
    )
    address = "https://boards.greenhouse.io/v1/boards/example/education/schools?term=Example"
    hosted.read_response(SimpleNamespace(url=address, method="GET"), reply)
    values = {
        "school--0": "Example State University",
        "degree--0": "42",
        "end-month--0": "June",
        "end-year--0": "2029",
    }
    expected = hosted.expected(values, "UTC")["job_application"]
    assert expected["educations"] == [
        {"school_name_id": "71", "degree_id": "42", "end_date": {"month": 6, "year": "2029"}}
    ]
    with pytest.raises(greenhouse_transport.WorkspaceStateError, match="could not be verified"):
        hosted.expected({"discipline--0": "Unlisted"}, "UTC")


def _city(region, short, longitude, country="United States", code="US"):
    return {
        "geometry": {"coordinates": [longitude, 34.5]},
        "properties": {
            "label": f"Springfield, {short}, {code}",
            "region": region,
            "region_a": short,
            "country": country,
            "country_code": code,
        },
    }


def test_a_city_is_looked_up_and_sent_as_the_page_lists_it():
    hosted = greenhouse_transport.Hosted.for_page("https://job-boards.greenhouse.io/example/jobs/123")
    hosted.lookups = {"springfield, il"}
    address = greenhouse_transport.PLACES + "?api_key=synthetic&layers=locality&lang=en&text=Springfield"
    assert hosted._finds_place(address)
    assert not hosted._finds_place(address.replace("Springfield", "someone%40example.test"))
    assert not hosted._finds_place(address + "&extra=1")
    assert not hosted._finds_place(address.replace("greenhouse.io", "elsewhere.example"))
    features = [
        _city("Missouri", "MO", -93.5),
        _city("Illinois", "IL", -89.5),
        _city("Illinois", "IL", -89.6),
    ]
    reply = SimpleNamespace(status=200, body=lambda: json.dumps({"features": features}).encode())
    hosted.read_response(SimpleNamespace(url=address, method="GET"), reply)
    assert hosted.place("Springfield") == "Springfield, Missouri, United States"
    assert hosted.place("Springfield, IL") == "Springfield, Illinois, United States"
    assert hosted.place("Springfield, Ohio") == ""

    expected = hosted.expected({"candidate-location": "Springfield, IL"}, "UTC")

    def send(**change):
        spot = {"latitude": "34.5", "longitude": "-89.6", "country_short_name": "US", **change}
        body = {"job_application": {**expected["job_application"], **spot}}
        request = SimpleNamespace(
            url=hosted.destination,
            headers={"content-type": "application/json"},
            post_data_buffer=json.dumps(body).encode(),
        )
        hosted.check_submission(request, expected)

    send()
    for change in ({"longitude": "-93.5"}, {"latitude": ""}, {"location": "Springfield, Missouri"}):
        with pytest.raises(greenhouse_transport.WorkspaceStateError):
            send(**change)


@pytest.mark.parametrize(("visibility", "state"), [("hidden", "manual_submit"), ("visible", "captcha")])
def test_only_a_challenge_in_sight_is_a_security_check(root, browser, forms, visibility, state):
    switch, _, _ = browser
    api = client(root)
    _, base, package, _ = prepared(root, api, forms)
    # reCAPTCHA keeps its challenge ready in a hidden frame long before it asks anything.
    switch.change = f"""() => {{
      const box = document.createElement('div');
      box.style.visibility = '{visibility}';
      box.innerHTML = '<iframe title="recaptcha challenge" width="400" height="150"></iframe>';
      document.body.append(box);
    }}"""
    ready = post(api, base + "/browser/start", {"binding": package["hash"]})
    assert ready["state"] == state, ready


def test_a_dropdown_that_takes_several_answers_gets_each_of_them(root, browser):
    api = client(root)
    html = b"""<form action="/receipt" method="post">
        <label for="terms[]">Which terms can you work?</label>
        <div class="select__control"><div class="select__value-container select__value-container--is-multi">
          <span id="chips"></span>
          <input id="terms[]" role="combobox" aria-expanded="false" aria-controls="terms[]-listbox">
        </div></div>
        <div id="terms[]-listbox" role="listbox" hidden>
          <div role="option">Spring</div><div role="option">Summer</div><div role="option">Fall</div>
        </div>
        <button type="submit">Submit application</button>
        </form><script>
        const input = document.querySelector('input'), list = document.querySelector('[role=listbox]');
        const show = open => { list.hidden = !open; input.setAttribute('aria-expanded', open); };
        input.onkeydown = event => { if (event.key === 'ArrowDown') show(true); };
        list.onclick = event => {
          const chip = document.createElement('div');
          chip.className = 'select__multi-value__label';
          chip.textContent = event.target.textContent;
          chips.append(chip);
          event.target.remove();
          show(false);
        };
        </script>"""
    with mock_form(html) as site:
        url = site.url + "/apply"
        app = post(api, "/api/applications", {"title": "Synthetic role", "link": url})
        base = f"/api/applications/{app['application_id']}/drafting"
        scanned = post(api, base + "/scan", {"url": url})
        (field,) = scanned["package"]["fields"]
        assert field["multiple"]
        answers = {field["id"]: "Spring\nFall"}
        edited = post(api, base + "/edit", {"binding": scanned["hash"], "answers": answers})
        binding = post(api, base + "/confirm", {"binding": edited["hash"]})["hash"]
        ready = post(api, base + "/browser/start", {"binding": binding})
        assert ready["state"] == "manual_submit", ready
        assert not site.posts


def test_a_question_named_anew_at_every_visit_is_still_the_same_question():
    question = "c0359346-cf36-42bd-b8b6-8020d898e658"
    visits = ("d85c868e-b296-4fb6-8a56-561bf36d6ff6_", "9d4171cb-6ccc-4776-a362-9768a85b60f0_")
    assert {form_scan._VISIT.sub("", visit + question) for visit in visits} == {question}
    assert form_scan._VISIT.sub("", question) == question
    assert form_scan._VISIT.sub("", visits[0] + "email") == visits[0] + "email"


@pytest.mark.parametrize(
    ("change", "refused"),
    [({}, False), ({"phone": "+13105550199"}, True), ({"educations": [{"degree_id": "9"}]}, True)],
)
def test_the_sent_application_may_differ_only_in_form(change, refused):
    hosted = greenhouse_transport.Hosted.for_page("https://job-boards.greenhouse.io/example/jobs/123")
    expected = hosted.expected({"first_name": "Sample", "phone": "3105550100"}, "UTC")
    sent = {
        "job_application": {
            **expected["job_application"],
            "phone": "+13105550100",
            "employments": [{"start_date": {"month": None, "year": None}, "current": False}],
            **change,
        },
        "g-recaptcha-enterprise-token": "synthetic",
    }
    request = SimpleNamespace(
        url=hosted.destination,
        headers={"content-type": "application/json"},
        post_data_buffer=json.dumps(sent).encode(),
    )
    if refused:
        with pytest.raises(greenhouse_transport.WorkspaceStateError, match="JSON differs"):
            hosted.check_submission(request, expected)
    else:
        hosted.check_submission(request, expected)


def test_a_profile_still_held_by_a_closing_browser_is_waited_for(tmp_path, monkeypatch):
    monkeypatch.setattr(form_browser.time, "sleep", lambda _seconds: None)
    held = form_browser.Error("Failed to create a ProcessSingleton for your profile directory.")
    answers = [held, held, "context"]

    def launch_persistent_context(_profile, **_options):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    chromium = SimpleNamespace(launch_persistent_context=launch_persistent_context)
    assert form_browser.open_profile(SimpleNamespace(chromium=chromium), tmp_path) == "context"
    answers.append(form_browser.Error("Executable doesn't exist"))
    with pytest.raises(form_browser.Error, match="Executable"):
        form_browser.open_profile(SimpleNamespace(chromium=chromium), tmp_path)
