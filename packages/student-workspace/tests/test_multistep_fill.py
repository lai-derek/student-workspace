"""The application browser replays the scout's route on synthetic sites served from 127.0.0.1.

Each test scouts a synthetic employer through the app's own routes, confirms a package, and lets
the application browser (headless here) replay the route. Every site logs what reaches it, so a
request the app says it blocked is checked against what the server actually received.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import test_ai_foundation as foundation
from conftest import mock_form
from student_workspace import form_map
from student_workspace.application_browser import browser_for
from student_workspace.form_fill import ApplicationForm
from test_ai_foundation import client, post

root = foundation.root
wire = foundation.wire

LISTING = """<!doctype html><title>Role</title><body><h1>Lab Assistant</h1>
<p>Location: Springfield</p><p>{text}</p>{extra}</body>""".replace(
    "{text}", "We build reliable lab software for students. " * 12
)

WIZARD = """<!doctype html><title>Apply</title><div id="app"></div>
<script>
const SAVES = __SAVES__, TAMPER = __TAMPER__, LAST = '__LAST__', CAPTCHA = __CAPTCHA__;
const steps = [
  `<h2>About you</h2><label>First name * <input id="first" name="first" required></label>
   <label>Last name * <input id="last" name="last" required></label><button class="go">Next</button>`,
  `<h2>Experience</h2><label>__LEVEL__ *
   <select id="level" name="level" required><option value="">Select</option>
   <option value="a">Student</option><option value="b">Graduate</option></select></label>
   <fieldset><legend>Schedule *</legend><label>Day <input type="radio" name="when" value="day"></label>
   <label>Night <input type="radio" name="when" value="night"></label></fieldset>
   <label>Project notes <textarea id="notes" name="notes"></textarea></label>
   <button id="back">Back</button><button class="go" __NEXT2ID__>__NEXT2__</button>`,
  `<h2>Finish</h2><label>Reference code <input id="code" name="code"></label>
   <button id="back">Back</button><button id="send">${LAST}</button>`,
];
let at = 0;
const value = id => document.querySelector('#' + id)?.value;
function show() {
  document.querySelector('#app').innerHTML = `<p>Step ${at + 1} of ${steps.length}</p>` + steps[at];
  if (at === 1 && CAPTCHA && !sessionStorage.passed) {
    document.querySelector('#app').insertAdjacentHTML('beforeend',
      '<div data-captcha-challenge style="width:300px;height:80px">Security check</div>');
  }
  const next = document.querySelector('.go');
  if (next) next.onclick = async () => {
    const bad = Array.from(document.querySelectorAll('[required]')).some(el =>
      el.type === 'radio' ? false : !el.value);
    if (bad) return;
    window.filled = window.filled || {};
    window.filled[at + 1] = Object.fromEntries(Array.from(document.querySelectorAll('input,select,textarea'))
      .filter(el => el.type !== 'radio').map(el => [el.id || el.name, el.value]));
    window.filled[at + 1].when = document.querySelector('input[name=when]:checked')?.value || '';
    if (SAVES) {
      const body = at === 0 ? {first: value('first'), last: value('last')}
        : {level: value('level'), notes: value('notes')};
      if (TAMPER) body.extra = 'tracking-' + 'token-91';
      const reply = await fetch('/save-step', {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(body)}).catch(() => null);
      if (!reply || !reply.ok) return;
    }
    at++; show();
  };
  const back = document.querySelector('#back');
  if (back) back.onclick = () => { at--; show(); };
  const send = document.querySelector('#send');
  if (send) send.onclick = () => fetch('/submit', {method: 'POST', body: 'done'});
}
show();
</script>"""

CLASSIC = """<!doctype html><title>Apply</title><h1>Application</h1>
<form action="/submit" method="post"><label>Full name * <input name="full" required></label>
<label>Project notes <textarea name="notes"></textarea></label>
<button type="submit">Submit application</button></form>"""

STAGED = """<!doctype html><title>Apply</title><form action="/submit" method="post">
<section><label>First name * <input name="first" required></label>
  <label>Last name * <input name="last" required></label></section>
<section hidden><label>Level <select name="level"><option value="">Select</option>
  <option value="a">Student</option></select></label><label>Notes <textarea name="notes"></textarea></label>
</section>
<button type="button" onclick="const [a, b] = document.querySelectorAll('section');
  a.hidden = true; b.hidden = false;">Next</button>
<button type="submit">Submit application</button></form>"""

ANSWERS = {"First name": "Sample", "Last name": "Applicant", "Level": "Student", "Schedule": "day"}
FIRST = {"First name": "Sample", "Last name": "Applicant"}


def wizard(
    *,
    saves=False,
    tamper=False,
    last="Submit application",
    captcha=False,
    level="Level",
    next2="Continue",
    next2_id="",
):
    return (
        WIZARD.replace("__LEVEL__", level)
        .replace("__NEXT2__", next2)
        .replace("__NEXT2ID__", f'id="{next2_id}"' if next2_id else "")
        .replace("__SAVES__", "true" if saves else "false")
        .replace("__TAMPER__", "true" if tamper else "false")
        .replace("__LAST__", last)
        .replace("__CAPTCHA__", "true" if captcha else "false")
        .encode()
    )


@pytest.fixture
def employer():
    """The synthetic employer: a listing, a wizard behind an Apply link, a log of every request."""
    state = SimpleNamespace(wizard=wizard(), gets=[], listing_extra='<a href="/apply">Apply now</a>')

    def get(path):
        state.gets.append(path)
        page = path.split("?")[0]
        if page == "/jobs/1":
            return 200, LISTING.replace("{extra}", state.listing_extra).encode()
        if page == "/apply":
            return 200, state.wizard
        if page == "/classic":
            return 200, CLASSIC.encode()
        if page == "/staged":
            return 200, STAGED.encode()
        return 404, b"not found"

    def save(path):
        return 200, b'{"ok": true}', "application/json"

    with mock_form(b"", get=get, post=save) as site:
        site.state = state
        yield site


@pytest.fixture
def switch(root, monkeypatch):
    """A change a test makes in the live page just before the app's next check."""
    state = SimpleNamespace(change=None, seen=None, reload=False, click=None)
    real = ApplicationForm.recheck

    def changed(session):
        if state.change:
            change, state.change = state.change, None
            session.page.evaluate(change)
        if state.reload:
            state.reload = False
            with session.page.expect_navigation():
                session.page.evaluate("() => { sessionStorage.passed = '1'; location.reload(); }")
        if state.click:
            selector, state.click = state.click, None
            session.page.click(selector)  # A real, trusted click: the student's.
            session.page.wait_for_timeout(500)
        result = real(session)
        # What the live page held when this check ended, read on the browser's own thread.
        session.page.wait_for_function("() => document.body")
        state.seen = session.page.evaluate(
            "() => ({filled: window.filled || {}, text: document.body.innerText,"
            " form: document.forms[0] ? Object.fromEntries(new FormData(document.forms[0])) : {}})"
        )
        return result

    monkeypatch.setattr(ApplicationForm, "recheck", changed)
    yield state
    browser_for(root).shutdown()


def prepare(root, url, answers=None, *, confirm=True):
    """Scout the link, answer by label, confirm. Returns the client, the drafting route, the package."""
    api = client(root)
    app = post(api, "/api/applications", {"title": "Synthetic role", "link": url})
    base = f"/api/applications/{app['application_id']}/drafting"
    scan = post(api, base + "/scan", {"url": url})
    ids = {row["label"]: row["id"] for row in scan["package"]["fields"]}
    given = {ids[label]: text for label, text in (answers or ANSWERS).items()}
    edited = post(api, base + "/edit", {"binding": scan["hash"], "answers": given})
    package = post(api, base + "/confirm", {"binding": edited["hash"]}) if confirm else edited
    return api, base, package


def start(api, base, package):
    return post(api, base + "/browser/start", {"binding": package["hash"]})


def recheck(api, base, package):
    return post(api, base + "/browser/recheck", {"binding": package["hash"]})


def test_multistep_form_behind_apply_is_filled_to_the_last_step_and_left_to_the_student(
    root, employer, switch
):
    api, base, package = prepare(root, employer.url + "/jobs/1")
    route = package["package"]["route"]
    assert [entry["label"] for entry in route["apply"]] == ["Apply now"]
    assert len(route["pages"]) == 3 and route["complete"] and not route["saves_each_step"]
    outcome = start(api, base, package)
    assert outcome["state"] == "manual_submit", outcome
    assert outcome["step"] == {"current": 3, "count": 3}
    assert switch.seen["filled"] == {
        "1": {"first": "Sample", "last": "Applicant", "when": ""},
        "2": {"level": "a", "notes": "", "when": "day"},
    }
    # Nothing was sent, and the only addresses the site saw are the listing, the form and its icon.
    assert employer.posts == []
    assert {path.split("?")[0] for path in employer.state.gets} <= {"/jobs/1", "/apply", "/favicon.ico"}
    assert "Step 3 of 3" in switch.seen["text"]
    post(api, base + "/browser/close")


def stopped_at(outcome, number, count=3):
    assert outcome["step"] == {"current": number, "count": count}, outcome
    assert outcome["message"].startswith(f"Step {number} of {count}:"), outcome


def test_a_changed_field_on_step_two_stops_there_and_names_it(root, employer, switch):
    api, base, package = prepare(root, employer.url + "/jobs/1")
    employer.state.wizard = wizard(level="Level of study")
    outcome = start(api, base, package)
    assert outcome["state"] == "blocked", outcome
    stopped_at(outcome, 2)
    assert [(item["field"], item["detail"]) for item in outcome["differences"]] == [
        ("Level", "The wording or properties of this field changed.")
    ]
    assert switch.seen["filled"] == {"1": {"first": "Sample", "last": "Applicant", "when": ""}}
    assert employer.posts == []
    post(api, base + "/browser/close")


def test_a_missing_next_control_stops_with_a_blocked_message(root, employer, switch):
    api, base, package = prepare(root, employer.url + "/jobs/1")
    employer.state.wizard = wizard(next2="Go on")
    outcome = start(api, base, package)
    assert outcome["state"] == "blocked", outcome
    stopped_at(outcome, 2)
    assert "There is no 'Continue' control on the page." in outcome["message"]
    # Everything on step 2 matched and was filled; the app pressed nothing else.
    assert switch.seen["filled"] == {"1": {"first": "Sample", "last": "Applicant", "when": ""}}
    assert employer.posts == []
    post(api, base + "/browser/close")


def test_the_students_click_counts_on_a_submit_button_of_any_name(root, employer, switch):
    employer.state.wizard = wizard(last="Hand it in")
    api, base, package = prepare(root, employer.url + "/jobs/1")
    mapped = form_map.read(root, base.split("/")[3])
    form_map.save(root, {**mapped, "final_submit": {"label": "Hand it in", "step": 3}})
    outcome = start(api, base, package)
    assert outcome["state"] == "manual_submit" and "Click “Hand it in” yourself" in outcome["message"]
    switch.click = "#send"
    assert recheck(api, base, package)["state"] == "student_control"
    assert [path for path, *_rest in employer.posts] == ["/submit"]
    post(api, base + "/browser/close")


def test_a_next_that_is_really_submit_is_left_to_the_student(root, employer, switch):
    api, base, package = prepare(root, employer.url + "/jobs/1")
    employer.state.wizard = wizard(next2_id="submit-step")
    outcome = start(api, base, package)
    assert outcome["state"] == "manual_submit", outcome
    assert outcome["step"] == {"current": 2, "count": 3}
    assert "'Continue' button submits" in outcome["message"]
    # The app never pressed it: the form is still on step 2 and the site received nothing.
    assert "Step 2 of 3" in switch.seen["text"] and "2" not in switch.seen["filled"]
    assert employer.posts == []
    switch.click = "#submit-step"
    assert recheck(api, base, package)["state"] == "student_control"
    post(api, base + "/browser/close")


def test_a_saving_site_without_the_confirmed_statement_does_not_advance(root, employer, switch, monkeypatch):
    employer.state.wizard = wizard(saves=True)
    notes = form_map.notes
    monkeypatch.setattr(
        form_map, "notes", lambda route: [note for note in notes(route) if note != form_map.SAVES_NOTICE]
    )
    api, base, package = prepare(root, employer.url + "/jobs/1", FIRST)
    assert package["package"]["route"]["saves_each_step"] is True
    assert form_map.SAVES_NOTICE not in package["package"]["warnings"]
    outcome = start(api, base, package)
    assert outcome["state"] == "handoff", outcome
    stopped_at(outcome, 1, 1)
    assert "does not say so" in outcome["message"]
    assert employer.posts == []  # Nothing reached the site: the app did not even press Next.
    assert switch.seen["filled"] == {}
    post(api, base + "/browser/close")


def test_a_saving_site_with_the_statement_sends_only_the_one_verified_request(root, employer, switch):
    employer.state.wizard = wizard(saves=True)
    api, base, package = prepare(root, employer.url + "/jobs/1", FIRST)
    assert form_map.SAVES_NOTICE in package["package"]["warnings"]
    outcome = start(api, base, package)
    assert switch.seen["filled"]["1"] == {"first": "Sample", "last": "Applicant", "when": ""}
    # The request caused by the Next click, with only confirmed values, is the only one that left.
    assert employer.posts == [("/save-step", b'{"first":"Sample","last":"Applicant"}')]
    # The next step was never mapped, so its questions go to review before anything more happens.
    assert outcome["state"] == "review", outcome
    assert outcome["step"] == {"current": 2, "count": 2}
    assert any("sent your confirmed answers for this step" in note for note in outcome["notes"])
    post(api, base + "/browser/close")


def test_a_save_request_carrying_an_extra_value_never_leaves(root, employer, switch):
    employer.state.wizard = wizard(saves=True)
    api, base, package = prepare(root, employer.url + "/jobs/1", FIRST)
    employer.state.wizard = wizard(saves=True, tamper=True)
    outcome = start(api, base, package)
    assert outcome["state"] == "handoff", outcome
    stopped_at(outcome, 1, 1)
    assert "not in your confirmed package" in outcome["message"]
    assert employer.posts == []
    assert "tracking" not in repr(employer.state.gets)
    post(api, base + "/browser/close")


def test_a_security_check_on_step_two_pauses_and_recheck_resumes_there(root, employer, switch):
    api, base, package = prepare(root, employer.url + "/jobs/1")
    employer.state.wizard = wizard(captcha=True)
    outcome = start(api, base, package)
    assert outcome["state"] == "captcha", outcome
    stopped_at(outcome, 2)
    assert switch.seen["filled"] == {"1": {"first": "Sample", "last": "Applicant", "when": ""}}
    switch.change = (
        "() => { sessionStorage.passed = '1'; document.querySelector('[data-captcha-challenge]').remove(); }"
    )
    outcome = recheck(api, base, package)
    assert outcome["state"] == "manual_submit", outcome
    assert outcome["step"] == {"current": 3, "count": 3}
    assert employer.posts == []
    post(api, base + "/browser/close")


def test_a_page_reload_midway_starts_again_from_the_page_the_site_shows(root, employer, switch):
    api, base, package = prepare(root, employer.url + "/jobs/1")
    employer.state.wizard = wizard(captcha=True)
    outcome = start(api, base, package)
    assert outcome["state"] == "captcha", outcome
    stopped_at(outcome, 2)
    switch.reload = True  # The page forgets where it was: it shows step 1 again.
    outcome = recheck(api, base, package)
    assert outcome["state"] == "manual_submit", outcome
    assert outcome["step"] == {"current": 3, "count": 3}
    assert switch.seen["filled"]["1"] == {"first": "Sample", "last": "Applicant", "when": ""}
    assert switch.seen["filled"]["2"] == {"level": "a", "notes": "", "when": "day"}
    assert employer.posts == []
    post(api, base + "/browser/close")


def test_apply_that_opens_the_form_in_a_new_tab(root, employer, switch):
    employer.state.listing_extra = '<a href="/apply" target="_blank">Apply now</a>'
    api, base, package = prepare(root, employer.url + "/jobs/1")
    outcome = start(api, base, package)
    assert outcome["state"] == "manual_submit", outcome
    assert outcome["step"] == {"current": 3, "count": 3}
    assert employer.posts == []
    post(api, base + "/browser/close")


def test_apply_that_cannot_be_found_stops_with_a_blocked_message(root, employer, switch):
    api, base, package = prepare(root, employer.url + "/jobs/1")
    employer.state.listing_extra = '<a href="/apply">Join us</a>'
    outcome = start(api, base, package)
    assert outcome["state"] == "blocked", outcome
    assert "There is no 'Apply now' control on the page." in outcome["message"]
    assert employer.posts == []
    post(api, base + "/browser/close")


def test_a_single_page_form_without_a_route_is_filled_as_before(root, employer, switch):
    api, base, package = prepare(root, employer.url + "/classic", {"Full name": "Sample Applicant"})
    assert "route" not in package["package"]
    outcome = start(api, base, package)
    assert outcome["state"] == "manual_submit", outcome
    assert "step" not in outcome
    assert employer.posts == []
    post(api, base + "/browser/close")


SIGN_IN = b"""<!doctype html><title>Sign in</title><h1>Sign in</h1>
<label>Username <input name="user"></label><label>Password <input type="password" name="pw"></label>
<button>Sign in</button>"""


def test_a_sign_in_wall_pauses_and_recheck_goes_on_from_the_form(root, employer, switch):
    api, base, package = prepare(root, employer.url + "/jobs/1")
    form = employer.state.wizard
    employer.state.wizard = SIGN_IN
    outcome = start(api, base, package)
    assert outcome["state"] == "handoff", outcome
    assert outcome["message"].startswith("Step 1 of 3: Needs you to sign in.")
    assert "never types a password" in outcome["message"]
    assert "pw" not in repr(employer.posts) and employer.posts == []
    # The student signs in; the site shows the form. The app goes on from there.
    employer.state.wizard = form
    switch.change = "() => location.reload()"
    outcome = recheck(api, base, package)
    assert outcome["state"] == "manual_submit", outcome
    post(api, base + "/browser/close")


def test_a_form_that_keeps_its_steps_in_one_page_is_one_page_of_the_route(root, employer, switch):
    answers = {"First name": "Sample", "Last name": "Applicant", "Level": "Student", "Notes": "Built a rig."}
    api, base, package = prepare(root, employer.url + "/staged", answers)
    route = package["package"]["route"]
    assert [page["steps"] for page in route["pages"]] == [[1, 2]] and route["pages"][0]["staged"]
    outcome = start(api, base, package)
    assert outcome["state"] == "manual_submit", outcome
    assert outcome["step"] == {"current": 1, "count": 1}
    assert switch.seen["form"] == {
        "first": "Sample",
        "last": "Applicant",
        "level": "a",
        "notes": "Built a rig.",
    }
    assert employer.posts == []
    post(api, base + "/browser/close")


def mapped(**changes):
    base = form_map.new_map("app_1", "https://jobs.example/1")
    base["steps"] = [
        {"index": 1, "url": "https://jobs.example/apply", "next": "Next", "fields": [{"label": "A"}]},
        {"index": 2, "url": "https://jobs.example/apply", "next": None, "fields": [{"label": "B"}]},
    ]
    return {**base, "status": "complete", **changes}


def test_the_package_says_what_the_app_will_do_and_nothing_more():
    assert form_map.route_of({**mapped(), "steps": mapped()["steps"][:1]}) is None
    plain = form_map.route_of(mapped())
    assert [page["next"] for page in plain["pages"]] == ["Next", None] and plain["complete"]
    assert form_map.notes(plain) == [form_map.notes(plain)[0]]
    assert "leaves the final Submit click to you" in form_map.notes(plain)[0]
    saving = form_map.route_of(mapped(saves_each_step=True, status="partial", stopped={"reason": "x"}))
    assert form_map.SAVES_NOTICE in form_map.notes(saving)
    assert "can read only the first 2 steps of this form" in form_map.notes(saving)[-1]
    assert form_map.notes(None) == []
