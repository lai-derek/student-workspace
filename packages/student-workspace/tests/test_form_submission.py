"""The actual local app routes with Chromium, a synthetic site, and fake Responses."""

from __future__ import annotations

import hashlib
import json
import time
from types import SimpleNamespace

import pytest

import test_ai_foundation as foundation
from conftest import mock_form
from student_workspace import form_browser, greenhouse, greenhouse_transport
from student_workspace.application_browser import browser_for
from student_workspace.form_fill import ApplicationForm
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
  <label>City <input role="combobox" aria-controls="cities" name="city" id="city" required></label>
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
        context = playwright.chromium.launch_persistent_context(
            profile,
            channel=chosen,
            headless=True,
            service_workers="block",
            accept_downloads=False,
            viewport={"width": 1160, "height": 900},
        )
        launched.append(profile)
        return context, chosen

    real = ApplicationForm.recheck
    tick = ApplicationForm.tick
    switch = SimpleNamespace(change=None, student_click=False)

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
        return tick(session, wait=wait)

    monkeypatch.setattr(form_browser, "launch", launch)
    monkeypatch.setattr(ApplicationForm, "recheck", apply_change)
    monkeypatch.setattr(ApplicationForm, "tick", student_tick)
    try:
        yield switch, chosen, launched
    finally:
        browser_for(root).shutdown()


def prepared(root, api, site, *, path="/apply"):
    url = site.url + path
    app = post(api, "/api/applications", {"title": "Synthetic role", "link": url})
    base = f"/api/applications/{app['application_id']}/drafting"
    scan = post(api, base + "/scan", {"url": url})
    fields = {row["name"]: row["id"] for row in scan["package"]["fields"]}
    attachment = app["path"] + "/resume.pdf"
    data = b"%PDF-1.4\nSynthetic resume fixture"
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


def helper_call(name, args):
    return [call(name, args)]


@pytest.mark.parametrize(("system", "method"), SEND_METHODS)
def test_browser_sets_all_standard_and_custom_controls_and_records_exact_receipt(
    root,
    wire,
    browser,
    forms,
    monkeypatch,
    system,
    method,
):
    switch, channel, profiles = browser
    if system == "checked":
        monkeypatch.setattr(greenhouse, "posting", lambda _url: ("mock", "123"))
        monkeypatch.setattr(greenhouse, "seed", lambda _url, _rows: None)
    api = client(root)
    connect(api)
    app, base, approved, data = prepared(
        root, api, forms, path="/scripted" if system == "scripted" else "/apply"
    )
    binding = approved["hash"]
    image_fallback = system == "checked" and channel == "msedge"
    wire.output.append(helper_call("click_reference", {"ref": "field"}))
    if image_fallback:
        wire.output.extend(
            [
                message("I need a screenshot of the open menu."),
                helper_call("click_crop", {"crop": "options", "x": 10, "y": 9}),
            ]
        )
    else:
        wire.output.append(helper_call("click_reference", {"ref": "option-1"}))
    ready = post(api, base + "/browser/start", {**MODEL, "binding": binding})
    assert ready["browser"] == channel and profiles[0].parent.name == "Application browser"
    assert profiles[0].exists() and not profiles[0].is_relative_to(root)
    assert len(wire.calls) == (3 if image_fallback else 2) and all(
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
            if outcome.get("state") == "student_control" and forms.posts:
                break
            time.sleep(0.1)
        assert outcome["state"] == "student_control", outcome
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
    assert (record_dir / "resume.pdf").read_bytes() == data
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
    assert post(api, base + "/browser/start", {**MODEL, "binding": binding})["state"] == "ready"
    if change is None:
        field = next(row["id"] for row in approved["package"]["fields"] if row["name"] == "project")
        post(api, base + "/edit", {"binding": binding, "answers": {field: "The wording changed."}})
        outcome = post(api, base + "/browser/submit", {"binding": binding}, status=400)
    else:
        switch.change = change
        outcome = post(api, base + "/browser/submit", {"binding": binding})
        assert outcome["state"] == "blocked", outcome
    assert expected in json.dumps(outcome)
    assert not forms.posts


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
    assert outcome["state"] == "handoff", outcome
    assert any(row["field"] == "City" for row in outcome["differences"])
    assert not forms.posts


def test_unchecked_page_cannot_submit_without_a_trusted_browser_click(root, wire, browser, forms):
    switch, _, _ = browser
    api = client(root)
    connect(api)
    _, base, package, _ = prepared(root, api, forms)
    binding = package["hash"]
    wire.output.extend(
        [
            helper_call("click_reference", {"ref": "field"}),
            helper_call("click_reference", {"ref": "option-1"}),
        ]
    )
    outcome = post(api, base + "/browser/start", {**MODEL, "binding": binding})
    assert outcome["state"] == "manual_submit", outcome
    switch.change = """async () => {
      const form = document.querySelector('form');
      try { await fetch(form.action, {method: 'POST', body: new FormData(form)}); }
      catch { /* The browser guard aborts the request. */ }
    }"""
    post(api, base + "/browser/recheck", {"binding": binding})
    assert not forms.posts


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
  const response = await fetch(config.url, {method:'POST',body:form});
  if (response.ok) {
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
      demographic_answers:[], data_compliance:{}, attachments:{}, employments:[], mapped_url_token:null,
      appcast_click_id:null, time_zone:Intl.DateTimeFormat().resolvedOptions().timeZone,
    },
  };
  const original = JSON.stringify(body);
  const altered = document.body.dataset.mode === 'json';
  if (altered) body.job_application.answers_attributes[42].text_value = 'changed';
  if (document.body.dataset.mode === 'reference') body.job_application.resume_url += '-other';
  const destination = document.body.dataset.mode === 'destination' ? '/different' : submitPath;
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
    rows = [{"name": "question_1", "options": []}, {"name": "different", "options": []}]
    greenhouse.seed("https://job-boards.greenhouse.io/example/jobs/123", rows)
    assert asked == ["https://boards-api.greenhouse.io/v1/boards/example/jobs/123?questions=true"]
    assert rows[0]["options"] == [{"label": "Red", "value": "42", "disabled": False}]
    assert rows[1]["options"] == []
    assert greenhouse.posting("https://job-boards.greenhouse.io.example.invalid/example/jobs/123") is None
