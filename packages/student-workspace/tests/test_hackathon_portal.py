"""A synthetic hackathon portal: sign-in, three hidden pages, autosave and a draft that reloads.

The portal is unchecked and submits with JavaScript, so the student clicks Submit. The run goes
through the app's real routes, the application browser in Chrome and Edge, and fake Responses.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from collections import deque
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from types import SimpleNamespace
from urllib.parse import parse_qs

import pytest

import test_ai_foundation as foundation
import test_form_submission as form_tests
from student_workspace import drafting, form_scan, recovery, sources
from student_workspace.form_fill import ApplicationForm
from test_ai_foundation import APP, MODEL, call, client, connect, message, post

root = foundation.root
wire = foundation.wire
browser = form_tests.browser

TRACKS = ["Hardware", "Climate", "Health", "Education", "Fintech", "Open source"]
SIGN_IN = b"""<!doctype html><title>Sign in</title><body>
<h1>Sign in to continue your application</h1>
<form method="post" action="/signin">
  <label>Email <input type="email" name="email" required></label>
  <label>Password <input type="password" name="password" required></label>
  <button type="submit">Sign in</button>
</form></body>"""


def _essay(name: str, question: str) -> str:
    return f"""
  <label for="{name}">{question}</label>
  <p id="{name}_hint">Up to 200 words.</p>
  <textarea id="{name}" name="{name}" data-words="200" required
    aria-describedby="{name}_hint {name}_count"></textarea>
  <p id="{name}_count" aria-live="polite">0 / 200 words</p>"""


def _radios(name: str, legend: str, options: list[tuple[str, str]], *, required: bool = False) -> str:
    flag = " required" if required else ""
    choices = "".join(
        f'<label><input type="radio" name="{name}" value="{value}"{flag}> {label}</label>'
        for value, label in options
    )
    return f"<fieldset><legend>{legend}</legend>{choices}</fieldset>"


def _select(name: str, label: str, options: list[tuple[str, str]], *, required: bool = False) -> str:
    flag = " required" if required else ""
    choices = "".join(f'<option value="{value}">{text}</option>' for value, text in options)
    empty = '<option value="">Choose</option>'
    return f'<label>{label} <select name="{name}"{flag}>{empty}{choices}</select></label>'


TRACK_OPTIONS = [(track.lower().replace(" ", "-"), track) for track in TRACKS]
PAGES = f"""
<section data-page="1">
  <h2>About you</h2>
  {
    _select(
        "hackathons",
        "How many hackathons have you attended?",
        [("0", "None yet"), ("1-2", "1–2"), ("3-5", "3–5"), ("6+", "6 or more")],
        required=True,
    )
}
  {
    _radios(
        "first_time",
        "Is this your first time applying to Fernhill Hacks?",
        [("yes", "Yes"), ("no", "No")],
        required=True,
    )
}
  <fieldset><legend>Which tracks interest you?</legend>
    {
    "".join(
        f'<label><input type="checkbox" name="tracks" value="{value}"> {text}</label>'
        for value, text in TRACK_OPTIONS
    )
}
  </fieldset>
  {_essay("essay_build", "What would you like to build at Fernhill Hacks, and why?")}
  {_essay("essay_team", "Describe a time you worked through a disagreement on a team.")}
  {_essay("essay_learn", "What is something you taught yourself recently?")}
  <label>Résumé (PDF, 4 MB max)
    <input type="file" name="resume" accept=".pdf,application/pdf" required></label>
  <button type="submit" value="next">Next</button>
</section>
<section data-page="2" hidden>
  <h2>Your interests</h2>
  {_select("top_track", "Which track is your top choice?", TRACK_OPTIONS, required=True)}
  <label>Describe yourself in a few words <input name="describe" maxlength="80" required></label>
  <label for="fun_fact">Tell us a fun fact about yourself</label>
  <textarea id="fun_fact" name="fun_fact" required></textarea>
  <label for="anything_else">Anything else you would like us to know? (optional)</label>
  <textarea id="anything_else" name="anything_else"></textarea>
  <label for="links">Links to your projects</label>
  <p id="links_hint">Separate links with spaces. Maximum 100 words.</p>
  <textarea id="links" name="links" data-words="100" aria-describedby="links_hint links_count"></textarea>
  <p id="links_count" aria-live="polite">0 / 100 words</p>
  {
    _radios(
        "interest",
        "How interested are you in attending in person?",
        [("very", "Very interested"), ("somewhat", "Somewhat"), ("remote", "Only remotely")],
        required=True,
    )
}
  {
    _radios(
        "rating",
        "How confident are you with hardware, from 1 to 10?",
        [(str(number), str(number)) for number in range(1, 11)],
        required=True,
    )
}
  <label for="mentor">What would you want from a mentor? (optional)</label>
  <p id="mentor_hint">Up to 100 words.</p>
  <textarea id="mentor" name="mentor" data-words="100" aria-describedby="mentor_hint mentor_count"></textarea>
  <p id="mentor_count" aria-live="polite">0 / 100 words</p>
  <button type="submit" value="back">Back</button>
  <button type="submit" value="next">Next</button>
</section>
<section data-page="3" hidden>
  <h2>Logistics</h2>
  {
    _radios(
        "team",
        "Are you applying with a team?",
        [("solo", "Applying alone"), ("team", "With a team"), ("matching", "Want team matching")],
        required=True,
    )
}
  {_select("tshirt", "T-shirt size", [(size, size) for size in ("XS", "S", "M", "L", "XL")], required=True)}
  <label>Dietary restrictions <input name="dietary"></label>
  {_radios("travel", "Do you need travel reimbursement?", [("yes", "Yes"), ("no", "No")], required=True)}
  <label>Which city would you travel from? <input name="travel_city"></label>
  {
    _select(
        "heard",
        "How did you hear about Fernhill Hacks?",
        [("friend", "A friend"), ("school", "My school"), ("social", "Social media")],
    )
}
  <label>Referral email (optional) <input type="email" name="referral_email"></label>
  <fieldset><legend>Optional demographic questions</legend>
    {
    _select(
        "gender",
        "Gender identity",
        [
            ("woman", "Woman"),
            ("man", "Man"),
            ("nonbinary", "Non-binary"),
            ("undisclosed", "Prefer not to say"),
        ],
    )
}
    {_select("ethnicity", "Race or ethnicity", [("undisclosed", "Prefer not to say"), ("other", "Other")])}
  </fieldset>
  <label><input type="checkbox" name="coc" required> I agree to the Fernhill Hacks Code of Conduct</label>
  <button type="submit" value="back">Back</button>
  <button type="submit" value="review">Review my answers</button>
</section>
<section data-page="review" hidden>
  <h2>Review your application</h2>
  <dl id="summary"></dl>
  <button type="submit" value="edit">Edit answers</button>
  <button type="submit" value="submit">Submit application</button>
</section>
"""
SCRIPT = """
const form = document.querySelector('#application');
const pages = Array.from(form.querySelectorAll('section[data-page]'));
const status = text => document.querySelector('#save-status').textContent = text;
window.portalLog = [];
let current = 0;
const show = index => { pages.forEach((page, i) => page.hidden = i !== index); current = index; };
const named = () => Array.from(form.elements).filter(el => el.name && el.type !== 'file');
const values = () => {
  const result = {};
  for (const el of named()) {
    if (el.type === 'radio') { if (el.checked) result[el.name] = el.value; }
    else if (el.type === 'checkbox' && el.name === 'tracks') {
      result.tracks = result.tracks || [];
      if (el.checked) result.tracks.push(el.value);
    } else if (el.type === 'checkbox') result[el.name] = el.checked;
    else result[el.name] = el.value;
  }
  return result;
};
const count = el => el.value.split(/\\s+/).filter(Boolean).length;
const counters = () => form.querySelectorAll('[data-words]').forEach(el =>
  document.querySelector('#' + el.id + '_count').textContent =
    count(el) + ' / ' + el.dataset.words + ' words');
for (const el of named()) {
  if (el.type === 'radio') el.checked = window.SAVED[el.name] === el.value;
  else if (el.type === 'checkbox' && el.name === 'tracks')
    el.checked = (window.SAVED.tracks || []).includes(el.value);
  else if (el.type === 'checkbox') el.checked = !!window.SAVED[el.name];
  else if (el.name in window.SAVED) el.value = window.SAVED[el.name];
}
counters();
const autosave = () => {
  counters();
  const headers = {'Content-Type': 'application/json'};
  fetch('/draft', {method: 'POST', headers, body: JSON.stringify(values())})
    .then(() => status('Draft saved'), () => status('Draft not saved'));
};
form.addEventListener('input', autosave);
form.addEventListener('change', autosave);
form.addEventListener('submit', async event => {
  event.preventDefault();
  const action = event.submitter?.value;
  window.portalLog.push(action);
  if (action === 'next' || action === 'review') {
    const page = pages[current];
    if (Array.from(page.querySelectorAll('input, select, textarea')).some(el => !el.checkValidity())
        || Array.from(page.querySelectorAll('[data-words]'))
             .some(el => count(el) > Number(el.dataset.words))) {
      status('Complete this page before continuing.');
      return;
    }
    // The site refreshes its session once on the way to the last page and reloads the saved draft.
    if (action === 'next' && current === 1 && !sessionStorage.getItem('portal-refreshed')) {
      sessionStorage.setItem('portal-refreshed', '1');
      location.reload();
      return;
    }
    if (action === 'review') {
      document.querySelector('#summary').textContent = JSON.stringify(values());
      show(3);
    } else show(current + 1);
  } else if (action === 'back') show(current - 1);
  else if (action === 'edit') show(2);
  else if (action === 'submit') {
    const body = new FormData();
    body.append('answers', JSON.stringify(values()));
    body.append('resume', form.elements.resume.files[0]);
    const response = await fetch('/submit', {method: 'POST', body});
    if (response.ok) document.body.innerHTML = '<h1>Application submitted</h1><p>Thank you for applying.</p>';
  }
});
"""
# The student's earlier session left a saved draft: an old answer and a note the student later cleared.
EARLIER_DRAFT = {
    "hackathons": "0",
    "essay_build": "An early outline.",
    "anything_else": "An old note that was cleared before.",
}


def _application(saved: dict[str, object]) -> bytes:
    return (
        "<!doctype html><title>Fernhill Hacks 2027 application</title><body>"
        "<h1>Fernhill Hacks 2027</h1><p id='save-status' role='status'></p>"
        f"<script>window.SAVED = {json.dumps(saved)};</script>"
        '<form id="application" novalidate>'
        '<input type="hidden" name="portal_version" value="2027.1">'
        f"{PAGES}</form><script>{SCRIPT}</script></body>"
    ).encode()


@contextmanager
def portal_site():
    site = SimpleNamespace(
        sessions=set(), saved=dict(EARLIER_DRAFT), drafts=[], submissions=[], sign_ins=[], loads=0
    )

    class Portal(BaseHTTPRequestHandler):
        def _session(self):
            cookies = dict(
                part.strip().split("=", 1)
                for part in self.headers.get("Cookie", "").split(";")
                if "=" in part
            )
            return cookies.get("portal_session") in site.sessions

        def do_GET(self):  # noqa: N802
            if self.path != "/apply":
                self.reply(404, b"Missing")
            elif not self._session():
                self.reply(200, SIGN_IN)
            else:
                site.loads += 1
                self.reply(200, _application(site.saved))

        def do_POST(self):  # noqa: N802
            raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            if self.path == "/signin":
                form = {key: value[0] for key, value in parse_qs(raw.decode()).items()}
                site.sign_ins.append(form["email"])
                token = secrets.token_hex(8)
                site.sessions.add(token)
                self.reply(
                    303,
                    b"",
                    headers={"Location": "/apply", "Set-Cookie": f"portal_session={token}; Path=/; HttpOnly"},
                )
            elif not self._session():
                self.reply(401, b"Sign in first")
            elif self.path == "/draft":
                site.drafts.append(json.loads(raw))
                site.saved = json.loads(raw)
                self.reply(200, b"{}", "application/json")
            elif self.path == "/submit":
                site.submissions.append((self.headers["Content-Type"], raw))
                self.reply(200, b'{"status": "submitted"}', "application/json")
            else:
                self.reply(404, b"Missing")

        def reply(self, status, content, media_type="text/html; charset=utf-8", headers=None):
            self.send_response(status)
            self.send_header("Content-Type", media_type)
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Portal) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        site.url = f"http://127.0.0.1:{server.server_port}"
        try:
            yield site
        finally:
            server.shutdown()
            thread.join()


@pytest.fixture
def portal():
    with portal_site() as site:
        yield site


@pytest.fixture
def student(browser, monkeypatch):
    """What the student does in the application browser, run on the browser's own thread."""
    actions: deque = deque()
    extract, tick = form_scan._extract, ApplicationForm.tick

    def perform(page):
        while actions:
            actions.popleft()(page)

    def reading(page, saved, **options):
        perform(page)
        return extract(page, saved, **options)

    def ticking(session, **options):
        if actions and not session.page.is_closed():
            perform(session.page)
        return tick(session, **options)

    monkeypatch.setattr(form_scan, "_extract", reading)
    monkeypatch.setattr(ApplicationForm, "tick", ticking)
    return actions


def _wait(actions, api, base):
    deadline = time.monotonic() + 30
    while actions and time.monotonic() < deadline:
        api.get(base + "/browser")
        time.sleep(0.1)
    assert not actions, "the student's browser actions did not run"
    return api.get(base + "/browser").json()


def _sign_in(page):
    page.get_by_label("Email").fill("sample.student@example.invalid")
    page.get_by_label("Password").fill("synthetic-password-only")
    page.get_by_role("button", name="Sign in").click()
    page.wait_for_url("**/apply")
    page.wait_for_load_state("load")


ESSAYS = {
    "essay_build": "A soil moisture logger that texts a community garden when beds need water.",
    "essay_team": "Our robotics team split on sensor choices. We tested both and kept the cheaper one.",
    "essay_learn": "I taught myself to solder surface-mount parts from a library kit.",
}


def test_hackathon_portal_from_sign_in_to_student_submit(root, wire, browser, portal, student):
    switch, channel, profiles = browser
    api = client(root)
    connect(api)
    url = portal.url + "/apply"

    # 1. The student adds the opportunity by hand, with a deadline.
    app = post(api, "/api/applications", {"title": "Fernhill Hacks 2027", "link": url})
    aid = app["application_id"]
    post(
        api,
        f"/api/applications/{aid}/details",
        {"deadline": {"date": "2027-02-14", "time": "23:59", "time_zone": "America/Chicago"}},
    )
    assert api.get(f"/api/applications/{aid}").json()["deadline"]["date"] == "2027-02-14"
    base = f"/api/applications/{aid}/drafting"

    # Sign-in happens in the app's browser through the student handoff, never through an agent tool.
    opened = post(api, base + "/browser/open")
    assert opened["state"] == "sign_in" and opened["browser"] == channel
    assert not portal.sign_ins
    student.append(_sign_in)

    # 2. Scan every field on all three pages, with limits and required flags.
    scan = post(api, base + "/scan", {"url": url, "browser": True})
    assert portal.sign_ins == ["sample.student@example.invalid"] and not wire.calls
    fields = scan["package"]["fields"]
    assert "synthetic-password-only" not in json.dumps(scan)
    by_name: dict[str, list[dict]] = {}
    for row in fields:
        by_name.setdefault(row["name"], []).append(row)
    field = {name: rows[0] for name, rows in by_name.items()}
    assert len(by_name["tracks"]) == 6 and len(field["rating"]["options"]) == 10
    page_of = {name: row["step"] for name, row in field.items()}
    assert {page_of[name] for name in ("hackathons", "first_time", "essay_build", "resume")} == {1}
    assert {page_of[name] for name in ("top_track", "anything_else", "links", "rating", "mentor")} == {2}
    assert {page_of[name] for name in ("team", "tshirt", "travel", "gender", "coc")} == {3}
    assert not any(row["hidden"] for row in fields if row["name"] != "portal_version")
    assert field["portal_version"]["hidden"]
    assert all(field[name]["max_words"] == 200 for name in ESSAYS)
    assert field["links"]["max_words"] == 100 and field["mentor"]["max_words"] == 100
    assert field["resume"]["max_bytes"] == 4_000_000 and ".pdf" in field["resume"]["accept"]
    assert field["describe"]["max_length"] == 80
    required = {name for name, row in field.items() if row["required"]}
    assert required == {
        "hackathons", "first_time", *ESSAYS, "resume", "top_track", "describe", "fun_fact",
        "interest", "rating", "team", "tshirt", "travel", "coc",
    }  # fmt: skip
    assert by_name["tracks"][0]["label"] == "Which tracks interest you?: Hardware"

    # 3. Labels: demographics, T-shirt, travel, the referral contact and the agreement are the student's.
    for name in ("tshirt", "travel", "travel_city", "referral_email"):
        assert field[name]["student_only"], name
    assert field["referral_email"]["private"] is None
    assert field["coc"]["agreement"] and field["coc"]["attestation"]
    assert field["gender"]["voluntary"] and field["ethnicity"]["voluntary"]

    # 4. Draft from fake Responses, then the student attaches the résumé and confirms.
    ids = {name: row["id"] for name, row in field.items()}
    drafted_answers = {
        "hackathons": "1–2",
        "first_time": "Yes",
        **ESSAYS,
        "top_track": "Climate",
        "describe": "Curious builder",
        "fun_fact": "I once repaired a radio with a paper clip.",
        "links": "https://example.invalid/logger https://example.invalid/kit",
        "interest": "Very interested",
        "rating": "7",
        "team": "Want team matching",
        "dietary": "None",
        # A model that ignores the rules is still refused for these.
        "tshirt": "M",
        "coc": "Check",
        "gender": "woman",
    }
    answers = [{"id": ids[name], "text": text} for name, text in drafted_answers.items()]
    answers += [{"id": row["id"], "text": "Check"} for row in by_name["tracks"][:2]]
    wire.output.append(message({"answers": answers, "warnings": []}))
    drafted = post(api, base + "/draft", {**MODEL, "binding": scan["hash"]})
    asked = json.loads(wire.calls[-1][1]["input"][-1]["content"][0]["text"])["questions"]
    asked_ids = {row["id"] for row in asked}
    for name in ("tshirt", "travel", "travel_city", "referral_email", "coc", "gender", "ethnicity"):
        assert ids[name] not in asked_ids, name
    package_answers = drafted["package"]["answers"]
    for name in ("tshirt", "travel", "travel_city", "referral_email", "coc"):
        assert package_answers[ids[name]] == drafting.STUDENT, name
    assert ids["gender"] not in package_answers
    assert "anything_else" not in {name for name, key in ids.items() if package_answers.get(key)}

    resume = app["path"] + "/resume.pdf"
    data = b"%PDF-1.4\nA synthetic one-page resume for Sample Student."
    (root / resume).write_bytes(data)
    refused = api.post(
        base + "/edit",
        json={"binding": drafted["hash"], "answers": {ids["coc"]: "Check"}, "files": [resume]},
        headers=foundation.HEADERS,
    )
    assert refused.status_code == 400 and "agreement yourself" in refused.text
    refused = api.post(
        base + "/edit",
        json={"binding": drafted["hash"], "answers": {ids["essay_learn"]: "word " * 201}, "files": [resume]},
        headers=foundation.HEADERS,
    )
    assert refused.status_code == 400 and "200 words" in refused.text
    edited = post(api, base + "/edit", {"binding": drafted["hash"], "answers": {}, "files": [resume]})
    assert edited["package"]["uploads"] == {ids["resume"]: [resume]}
    approved = post(api, base + "/confirm", {"binding": edited["hash"]})
    binding = approved["hash"]
    package_answers = approved["package"]["answers"]

    # 5. Fill across the pages. The site reloads once and restores its earlier draft without the file.
    started = post(api, base + "/browser/start", {"binding": binding})
    assert portal.loads >= 3, "the site did not reload during filling"
    assert started["state"] == "handoff", started
    notes = " ".join(started["notes"])
    assert "reloaded" in notes and "Résumé" in notes and "Anything else" in notes
    waiting = {item["field"] for item in started["differences"]}
    assert waiting == {field["tshirt"]["label"], field["travel"]["label"], field["coc"]["label"]}
    assert all(item["detail"].startswith("Complete this yourself") for item in started["differences"])
    assert not portal.drafts and not portal.submissions
    seen: dict[str, object] = {}
    student.append(lambda page: seen.update(log=page.evaluate("window.portalLog")))
    _wait(student, api, base)
    assert "review" not in seen["log"] and "submit" not in seen["log"]
    post(api, base + "/browser/submit", {"binding": binding}, status=400)

    # 6. The student completes their own fields. A changed answer blocks the handover.
    def complete(page):
        page.get_by_label("T-shirt size").select_option("M")
        page.get_by_role("group", name="Do you need travel reimbursement?").get_by_label("No").check()
        page.get_by_label("Gender identity").select_option("undisclosed")
        page.get_by_label("I agree to the Fernhill Hacks Code of Conduct").check()
        page.evaluate("() => document.querySelector('#essay_team').value = 'A different answer.'")

    student.append(complete)
    _wait(student, api, base)
    blocked = post(api, base + "/browser/recheck", {"binding": binding})
    assert blocked["state"] == "handoff", blocked
    assert [item["field"] for item in blocked["differences"]] == [field["essay_team"]["label"]]
    student.append(
        lambda page: page.evaluate(
            "text => document.querySelector('#essay_team').value = text", ESSAYS["essay_team"]
        )
    )
    _wait(student, api, base)
    ready = post(api, base + "/browser/recheck", {"binding": binding})
    assert ready["state"] == "manual_submit", ready
    post(api, base + "/browser/record", {"binding": binding}, status=400)

    # Review is not Submit. Only the student's Submit click hands the browser over.
    student.append(lambda page: page.get_by_role("button", name="Review my answers").click())
    assert _wait(student, api, base)["state"] == "manual_submit"
    assert not portal.submissions and not portal.drafts
    student.append(lambda page: page.get_by_role("button", name="Submit application").click())
    deadline = time.monotonic() + 20
    outcome = {}
    while time.monotonic() < deadline and not (
        outcome.get("state") == "student_control" and portal.submissions
    ):
        outcome = _wait(student, api, base)
        time.sleep(0.1)
    assert outcome["state"] == "student_control", outcome
    media, raw = portal.submissions[0]
    assert media.startswith("multipart/form-data") and data in raw
    assert ESSAYS["essay_team"].encode() in raw and b'"tshirt":"M"' in raw

    # 7. The record says the student submitted it, with the compared values and the frozen résumé.
    recorded = post(api, base + "/browser/record", {"binding": binding})
    assert recorded["state"] == "submitted", recorded
    submission = api.get(f"/api/applications/{aid}").json()["submissions"][0]
    assert submission["method"] == "student" and submission["confirmation_source"] == "student"
    folder = root / submission["path"]
    assert (folder / "resume.pdf").read_bytes() == data
    snapshot = json.loads((folder / "confirmed-package.json").read_text("utf-8"))
    assert snapshot["observation_stage"] == "before_handover"
    observed = snapshot["observed"]
    assert observed[ids["essay_team"]] == {"answer": ESSAYS["essay_team"]}
    assert observed[ids["resume"]] == {"files": [["resume.pdf", hashlib.sha256(data).hexdigest()]]}
    for name in ("tshirt", "travel", "coc", "gender"):
        assert observed[ids[name]] == {"entered_by": "student"}, name
    assert package_answers[ids["coc"]] == drafting.STUDENT
    assert switch.change is None and profiles


def test_agent_tools_cannot_change_a_registered_source_and_save_a_new_note(root, wire):
    api = client(root)
    connect(api)
    post(api, APP + "/autosave", {"enabled": True})
    original = root / "notes-to-import.md"
    original.write_text("# Synthetic hackathon notes\n\nBuilt a soil sensor.\n", encoding="utf-8")
    stored = sources.import_source(root, original, folder="markdown")["stored_path"]
    path = root / stored
    before = path.read_bytes()
    update = (
        f"*** Begin Patch\n*** Update File: {stored}\n@@\n Built a soil sensor.\n"
        "+Won second place.\n*** End Patch"
    )
    add = f"*** Begin Patch\n*** Add File: {stored}.new.md\n+Won second place.\n*** End Patch"
    wire.output.extend(
        [
            [
                call("read_file", {"path": stored, "offset": None, "limit": None}, 1),
                call("apply_patch", {"patch": update}, 2),
                call("apply_patch", {"patch": add}, 3),
            ],
            [call("save_note", {"text": "The soil sensor project won second place."}, 4)],
            message("Saved the new information as a separate note."),
        ]
    )
    run = post(api, APP + "/runs", {**MODEL, "prompt": "Add that my soil sensor won second place."})
    outputs = [
        item["output"] for item in wire.calls[1][1]["input"] if item.get("type") == "function_call_output"
    ]
    assert len(outputs) == 3 and all("eligible workspace text" in text for text in outputs)
    assert [item["status"] for item in run["proposals"]] == ["applied"]
    note = run["proposals"][0]["output"]
    assert not note.startswith("sources/")
    assert "won second place" in (root / note).read_text("utf-8")
    assert path.read_bytes() == before
    assert not (root / (stored + ".new.md")).exists()
    findings = recovery.audit_workspace(root).findings
    assert not [item for item in findings if item.rule == "source-hash-mismatch"]
