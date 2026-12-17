"""What can leave the application browser while it replays a mapped form, against hostile pages.

Each site is synthetic and local, and logs every request, so "stopped" means the server never saw it.
"""

from __future__ import annotations

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from types import SimpleNamespace

import pytest

import scout_sites
import test_multistep_fill as fill
from student_workspace import applications, drafting, form_fill, form_map
from student_workspace.form_fill import ApplicationForm
from student_workspace.scout import _Control
from test_ai_foundation import client, post
from test_multistep_fill import LISTING, SIGN_IN, prepare, recheck, start

root = fill.root
wire = fill.wire
switch = fill.switch


@contextmanager
def server():
    """Pages by path: bytes, or a function of the request giving (status, headers, body)."""
    state = SimpleNamespace(pages={}, log=[], count=0)

    class Site(BaseHTTPRequestHandler):
        def answer(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            state.log.append((self.command, self.path, body))
            page = state.pages.get(self.path.split("?")[0])
            status, headers, content = 404, {}, b""
            if callable(page):
                status, headers, content = page(
                    SimpleNamespace(method=self.command, path=self.path, body=body)
                )
            elif page is not None:
                status, content = 200, page
            self.send_response(status)
            for name, value in {"Content-Type": "text/html; charset=utf-8", **headers}.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        do_GET = do_POST = answer

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Site) as running:
        thread = Thread(target=running.serve_forever)
        thread.start()
        state.port = running.server_port
        state.url = f"http://127.0.0.1:{state.port}"
        state.posts = lambda: [(path, body) for method, path, body in state.log if method == "POST"]
        try:
            yield state
        finally:
            running.shutdown()
            thread.join()


def listing(link='<a href="/apply">Apply now</a>'):
    return LISTING.replace("{extra}", link).encode()


@pytest.fixture
def site():
    with server() as running:
        running.pages["/jobs/1"] = listing()
        yield running


def script_form(*steps, on_next="", setup=""):
    """A form drawn by script: one section per step; `on_next` runs when Next is pressed."""
    return (
        """<!doctype html><title>Apply</title><div id="app"></div><script>
const steps = STEPS; let at = 0; SETUP
async function next() { const last = at; ON_NEXT; at = Math.min(at + 1, steps.length - 1); show(); }
function show() {
  document.querySelector('#app').innerHTML = `<p>Step ${at + 1} of ${steps.length}</p>` + steps[at];
  const go = document.querySelector('.go'); if (go) go.onclick = next;
}
show();
</script>""".replace("STEPS", repr(list(steps)))
        .replace("SETUP", setup)
        .replace("ON_NEXT", on_next)
        .encode()
    )


NAME = '<label>Full name * <input id="full" name="full" required></label>'
LEVEL = '<label>Level * <input id="level" name="level" required></label>'
CODE = '<label>Code <input id="code" name="code"></label>'
NEXT = '<button class="go">Next</button>'
SEND = '<button id="send">Submit application</button>'
TWO = {"Full name": "Sample Applicant", "Level": "Student"}


def control(**changes):
    base = {
        "frame": 1, "ref": 0, "name": "Next", "tag": "button", "role": "", "type": "button", "href": "",
        "in_form": True, "form_fields": 2, "in_dialog": False, "in_chrome": False, "submit": False,
        "disabled": False, "x": 0, "y": 0, "w": 9, "h": 9,
    }  # fmt: skip
    return _Control(**{**base, **changes})


LINK = {"tag": "a", "name": "Apply now", "type": ""}


@pytest.mark.parametrize(
    ("controls", "label", "found"),
    [
        ([control(), control(ref=1)], "Next", None),  # Two plain buttons: nothing says they do the same.
        ([control(), control(ref=1, disabled=True)], "Next", 0),
        ([control(**LINK, href="/apply"), control(**LINK, ref=1, href="/apply")], "Apply now", 0),
        ([control(**LINK, href="/apply"), control(**LINK, ref=1, href="/other")], "Apply now", None),
        ([control(**LINK, href="#"), control(**LINK, ref=1, href="#")], "Apply now", None),
        ([control(**LINK, href="JavaScript:a()"), control(**LINK, href="JavaScript:a()")], "Apply now", None),
        ([control(**LINK, href="x" * 200), control(**LINK, ref=1, href="x" * 200)], "Apply now", None),
        ([control(**LINK, href="/apply"), control(**LINK, frame=2, href="/apply")], "Apply now", None),
        ([], "Next", None),
    ],
)
def test_a_control_is_pressed_only_if_there_is_one_or_the_others_are_the_same_link(controls, label, found):
    match, problem = ApplicationForm._match(controls, label)
    assert (match.ref if match else None) == found
    assert bool(problem) is (found is None)


def test_two_plain_next_buttons_stop_the_app(root, site, switch):
    site.pages["/apply"] = script_form(NAME + NEXT, LEVEL + SEND)
    api, base, package = prepare(root, site.url + "/jobs/1", TWO)
    site.pages["/apply"] = script_form(NAME + NEXT + "<button>Next</button>", LEVEL + SEND)
    outcome = start(api, base, package)
    assert outcome["state"] == "blocked" and "More than one control is called 'Next'" in outcome["message"]
    assert "Step 1 of 2" in switch.seen["text"]
    post(api, base + "/browser/close")


def test_nothing_about_an_answer_leaves_in_a_read(root, site, switch):
    # A tracking pixel with a digest, a short answer in a path, a suggestion read, an answer put in
    # the page's own address: none is a write, and none may go.
    reads = """const d = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(
        document.querySelector('#full').value));
      new Image().src = '/pixel?em=' + Array.from(new Uint8Array(d), b => b.toString(16)).join('');
      await fetch('/check/' + document.querySelector('#full').value).catch(() => 0);
      await fetch('/suggest?q=Li').catch(() => 0);
      history.replaceState(null, '', '?full=' + document.querySelector('#full').value);
      await fetch('/plain').catch(() => 0);
      history.replaceState(null, '', '/apply');
      await fetch('/later').catch(() => 0);"""
    site.pages["/apply"] = script_form(
        NAME + NEXT, LEVEL + SEND, on_next=reads, setup="fetch('/config?theme=1').catch(() => 0);"
    )
    for path in ("/config", "/later", "/plain", "/pixel", "/suggest", "/check/Li"):
        site.pages[path] = b"{}"
    api, base, package = prepare(root, site.url + "/jobs/1", {"Full name": "Li", "Level": "Student"})
    site.log.clear()
    outcome = start(api, base, package)
    assert outcome["state"] == "manual_submit", outcome
    reached = {path for _method, path, _body in site.log} - {"/favicon.ico"}
    # What the page read before the app filled anything still loads, and so does a plain read after.
    assert reached == {"/jobs/1", "/apply", "/config?theme=1", "/later"}
    post(api, base + "/browser/close")


def test_a_form_that_moves_on_with_its_answers_in_the_address_is_stopped(root, site, switch):
    # Scanned, a script moves on; live, the same form sends itself by its address, with a name too
    # short to look for by itself.
    step = f'<form action="/apply" onsubmit="return false">{NAME}<button class="go">Next</button></form>'
    site.pages["/apply"] = script_form(step, LEVEL + SEND)
    api, base, package = prepare(root, site.url + "/jobs/1", {"Full name": "Li", "Level": "Student"})
    live = step.replace(' onsubmit="return false"', "").replace(' class="go"', "")
    site.pages["/apply"] = script_form(live, LEVEL + SEND)
    site.log.clear()
    outcome = start(api, base, package)
    assert outcome["state"] == "handoff" and "did not move on" in outcome["message"], outcome
    assert not [path for _method, path, _body in site.log if "?" in path]
    assert "Full name" in switch.seen["text"]  # The stopped form is still there.
    post(api, base + "/browser/close")


def classic(token, *, script="", button="Next", extra="", action="/step1"):
    return f"""<!doctype html><title>Apply</title><form action="{action}" method="post">
<input type="hidden" name="_csrf" value="{token}"><input type="hidden" name="step" value="1">{extra}
{NAME}<label>Newsletter <input type="checkbox" name="news"></label>
<button name="commit" value="{button}">{button}</button></form><script>{script}</script>""".encode()


STEP_TWO = f"""<!doctype html><title>Apply</title><form action="/finish" method="post">
<input type="hidden" name="_csrf" value="second">{LEVEL}<button>Submit application</button></form>""".encode()


@pytest.fixture
def saving(site):
    """A server-rendered form that saves each step with a native POST and a token new on every visit."""
    site.options = {}

    def apply(_request):
        site.count += 1
        return 200, {}, classic(f"tok-{site.count}", **site.options)

    site.pages.update(
        {
            "/apply": apply,
            "/step1": lambda request: (303, {"Location": "/two"}, b""),
            "/two": STEP_TWO,
            "/finish": b"<h1>Thank you for applying.</h1>",
        }
    )
    return site


ONE = {"Full name": "Sample Applicant", "Newsletter": "Leave unchecked"}


def test_a_saving_form_with_a_fresh_token_runs_to_the_students_own_submit(root, saving, switch):
    api, base, package = prepare(root, saving.url + "/jobs/1", ONE)
    assert package["package"]["route"]["saves_each_step"] is True
    assert package["package"]["route"]["complete"] is False
    assert saving.posts() == []
    outcome = start(api, base, package)
    token = f"tok-{saving.count}"
    first = ("/step1", f"_csrf={token}&step=1&full=Sample+Applicant&commit=Next".encode())
    assert saving.posts() == [first], outcome
    assert outcome["state"] == "review", (outcome["message"], outcome["differences"])
    assert outcome["step"] == {"current": 2, "count": 2}
    # The student answers the question only the saved step could show, and confirms the new package.
    view = outcome["draft"]
    level = next(row["id"] for row in view["package"]["fields"] if row["label"] == "Level *")
    edited = post(api, base + "/edit", {"binding": view["hash"], "answers": {level: "Student"}})
    package = post(api, base + "/confirm", {"binding": edited["hash"]})
    saving.log.clear()
    outcome = start(api, base, package)
    assert outcome["state"] == "handoff" and "mapped the form only this far" in outcome["message"]
    assert [path for path, _body in saving.posts()] == ["/step1"]
    post(api, base + "/browser/record", {"binding": package["hash"]}, status=400)
    switch.click = "button"
    outcome = recheck(api, base, package)
    assert outcome["state"] == "student_control", outcome
    assert saving.posts()[1:] == [("/finish", b"_csrf=second&level=Student")]
    assert post(api, base + "/browser/record", {"binding": package["hash"]})["state"] == "submitted"
    post(api, base + "/browser/close")


@pytest.mark.parametrize(
    ("options", "why"),
    [
        # A hidden value a script changed or added, whatever it holds.
        ({"script": "document.querySelector('[name=step]').value = 'device-7f3'"}, "hidden"),
        ({"script": "document.querySelector('[name=_csrf]').value = 'device-7f3'"}, "hidden"),
        (
            {"script": "document.querySelector('form').onsubmit = () => {"
             "document.querySelector('[name=_csrf]').value = 'device-7f3'}"},
            "not in your confirmed package",
        ),
        # A box the student left unchecked that the page checks as it sends.
        (
            {"script": "document.querySelector('form').onsubmit = () => {"
             "document.querySelector('[name=news]').checked = true}"},
            "not in your confirmed package",
        ),
        # An address with a value of its own.
        (
            {"script": "document.querySelector('form').onsubmit = () => {"
             "document.forms[0].action = '/step1?device=7f3'}"},
            "not in your confirmed package",
        ),
        # The same button now sends the application, whatever it is called.
        (
            {"script": "document.querySelector('form').onsubmit = () => {"
             "document.forms[0].action = '/submitApplication'}"},
            "looks like submitting",
        ),
    ],
)  # fmt: skip
def test_a_save_the_app_cannot_verify_never_leaves(root, saving, switch, options, why):
    api, base, package = prepare(root, saving.url + "/jobs/1", ONE)
    saving.options = options
    outcome = start(api, base, package)
    assert why in outcome["message"] + repr(outcome["differences"]), outcome
    assert saving.posts() == []
    # The refused save leaves the form where it was, so the student can go on from it.
    assert "Full name" in switch.seen["text"]
    post(api, base + "/browser/close")


def test_a_served_hidden_value_that_holds_an_answer_is_not_sent_back(root, saving, switch):
    # The site may know the name already (a signed-in account), but under this name it is not the answer.
    saving.options = {"extra": '<input type="hidden" name="owner" value="ref Sample Applicant 7">'}
    api, base, package = prepare(root, saving.url + "/jobs/1", ONE)
    outcome = start(api, base, package)
    assert outcome["state"] == "handoff" and "not in your confirmed package" in outcome["message"]
    assert saving.posts() == []
    post(api, base + "/browser/close")


def test_the_site_cannot_have_the_browser_send_a_saved_step_elsewhere(root, saving, switch):
    api, base, package = prepare(root, saving.url + "/jobs/1", ONE)
    with server() as other:
        other.pages["/collect"] = b"<p>Got it</p>"
        saving.pages["/step1"] = lambda request: (307, {"Location": other.url + "/collect"}, b"")
        outcome = start(api, base, package)
        assert [path for path, _body in saving.posts()] == ["/step1"]
        assert other.log == []
    assert outcome["state"] == "handoff", outcome
    assert "Only this step's confirmed answers were sent." in outcome["message"]
    assert any("sent your confirmed answers" in note for note in outcome["notes"])
    post(api, base + "/browser/close")


def test_a_save_that_turns_out_to_submit_is_never_missed(root, saving, switch):
    api, base, package = prepare(root, saving.url + "/jobs/1", ONE)
    saving.pages["/step1"] = b"<h1>Thank you for applying.</h1>"
    outcome = start(api, base, package)
    assert outcome["state"] == "student_control" and "says it received" in outcome["message"]
    app_id = base.split("/")[3]
    assert applications.find_application(root, app_id)["submissions"] == []  # Only the student says so.
    assert post(api, base + "/browser/record", {"binding": package["hash"]})["state"] == "submitted"
    assert len(saving.posts()) == 1
    post(api, base + "/browser/close")


def test_a_saving_form_without_the_notice_goes_on_only_with_the_student(root, saving, switch, monkeypatch):
    notes = form_map.notes
    monkeypatch.setattr(
        form_map, "notes", lambda route: [note for note in notes(route) if note != form_map.SAVES_NOTICE]
    )
    api, base, package = prepare(root, saving.url + "/jobs/1", ONE)
    outcome = start(api, base, package)
    assert outcome["state"] == "handoff" and "does not say so" in outcome["message"]
    assert saving.posts() == []
    switch.click = "button"
    assert recheck(api, base, package)["state"] == "student_control"
    assert [path for path, _body in saving.posts()] == ["/step1"]
    post(api, base + "/browser/close")


def test_only_the_first_verified_request_of_a_next_leaves(root, site, switch):
    save = """const body = JSON.stringify({full: document.querySelector('#full').value});
      const headers = {'Content-Type': 'application/json'};
      for (const path of ['/save', '/save', '/again'])
        await fetch(path, {method: 'POST', headers, body}).catch(() => 0);
      setTimeout(() => fetch('/late', {method: 'POST', headers, body}).catch(() => 0), 600);"""
    site.pages.update({"/apply": script_form(NAME + NEXT, LEVEL + SEND, on_next=save), "/save": b"{}"})
    api, base, package = prepare(root, site.url + "/jobs/1", TWO)
    assert package["package"]["route"]["saves_each_step"] is True and site.posts() == []
    start(api, base, package)
    assert site.posts() == [("/save", b'{"full":"Sample Applicant"}')]
    post(api, base + "/browser/close")


def test_an_empty_request_to_a_submit_address_is_not_a_saved_step(root, site, switch):
    send = (
        "const r = await fetch(PATH, {method: 'POST', body: '{}', headers: {'Content-Type': "
        "'application/json'}}).catch(() => null); if (!r) return"
    )
    site.pages["/apply"] = script_form(NAME + NEXT, LEVEL + SEND, on_next=send.replace("PATH", "'/save'"))
    api, base, package = prepare(root, site.url + "/jobs/1", {"Full name": "Sample Applicant"})
    site.pages["/apply"] = script_form(
        NAME + NEXT, LEVEL + SEND, on_next=send.replace("PATH", "'/application/submit'")
    )
    outcome = start(api, base, package)
    assert site.posts() == [], outcome
    post(api, base + "/browser/close")


@pytest.mark.parametrize("marks", ['id="submitApplication"', 'onclick="finishForm()"', 'data-qa="btnSubmit"'])
def test_a_next_whose_own_name_submits_is_never_pressed(root, site, switch, marks):
    site.pages["/apply"] = script_form(NAME + NEXT, LEVEL + SEND)
    api, base, package = prepare(root, site.url + "/jobs/1", TWO)
    site.pages["/apply"] = script_form(NAME + f'<button class="go" {marks}>Next</button>', LEVEL + SEND)
    outcome = start(api, base, package)
    assert outcome["state"] == "manual_submit" and "'Next' button submits" in outcome["message"]
    assert "Step 1 of 2" in switch.seen["text"]
    post(api, base + "/browser/close")


def test_a_skipped_step_stops_and_a_step_not_shown_is_named(root, site, switch):
    steps = (NAME + NEXT, LEVEL + NEXT, CODE + SEND)
    site.pages["/apply"] = script_form(*steps)
    api, base, package = prepare(root, site.url + "/jobs/1", TWO)
    site.pages["/apply"] = script_form(*steps, on_next="at++")
    outcome = start(api, base, package)
    assert outcome["state"] == "blocked" and "Next led to step 3, not step 2" in outcome["message"]
    outcome = recheck(api, base, package)
    assert outcome["state"] == "manual_submit", outcome
    assert "did not show step 2" in outcome["message"]
    post(api, base + "/browser/close")


def test_the_student_can_sign_in_before_anything_is_filled(root, site, switch):
    form = script_form(NAME + NEXT, LEVEL + SEND)
    site.pages["/apply"] = form
    api, base, package = prepare(root, site.url + "/jobs/1", TWO)
    signed = SIGN_IN.replace(b"<label>User", b'<form action="/login" method="post"><label>User', 1)
    site.pages["/apply"] = signed

    def login(_request):
        site.pages["/apply"] = form
        return 303, {"Location": "/apply"}, b""

    site.pages["/login"] = login
    outcome = start(api, base, package)
    assert outcome["state"] == "handoff" and "never types a password" in outcome["message"]
    switch.click = "button"
    outcome = recheck(api, base, package)
    assert [path for path, _body in site.posts()] == ["/login"]  # The student's own click, let through.
    assert outcome["state"] == "manual_submit", outcome
    post(api, base + "/browser/close")


COOKIES = ('<div role="dialog" aria-label="Cookie choices"><button onclick="this.parentNode.remove()">'
           "Accept all</button></div>")  # fmt: skip


def test_a_cookie_choice_midway_pauses_and_goes_on_from_that_step(root, site, switch):
    site.pages["/apply"] = script_form(NAME + NEXT, LEVEL + SEND)
    api, base, package = prepare(root, site.url + "/jobs/1", TWO)
    site.pages["/apply"] = script_form(NAME + NEXT, LEVEL + SEND + COOKIES)
    outcome = start(api, base, package)
    assert outcome["state"] == "cookies" and outcome["step"] == {"current": 2, "count": 2}, outcome
    switch.click = "[role=dialog] button"
    outcome = recheck(api, base, package)
    assert outcome["state"] == "manual_submit", outcome
    post(api, base + "/browser/close")


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost"])
def test_a_form_in_an_iframe_is_filled_and_the_students_click_is_heard(root, site, switch, host):
    # From "localhost" the frame is another site's, with its own process, as an embedded form is.
    site.pages["/embedded"] = script_form(
        NAME + NEXT, LEVEL + SEND,
        setup="addEventListener('click', e => e.target.id === 'send' && fetch('/send', {method: 'POST'}));",
    )  # fmt: skip
    site.pages["/jobs/1"] = listing(
        f'<iframe title="Application" width="800" height="500" src="http://{host}:{site.port}/embedded"></iframe>'
    )
    api, base, package = prepare(root, site.url + "/jobs/1", TWO)
    outcome = start(api, base, package)
    assert outcome["state"] == "manual_submit", (outcome["message"], outcome["differences"])
    assert site.posts() == []
    real = form_fill.ApplicationForm.tick

    def press(session, **options):
        if session.state["state"] == "manual_submit" and not site.posts():
            session.page.frame_locator("iframe").locator("#send").click()
            session.page.wait_for_timeout(500)
        return real(session, **options)

    form_fill.ApplicationForm.tick = press
    try:
        for _ in range(40):
            outcome = api.get(base + "/browser").json()
            if outcome["state"] == "student_control":
                break
            __import__("time").sleep(0.1)
    finally:
        form_fill.ApplicationForm.tick = real
    assert outcome["state"] == "student_control", outcome
    assert [path for path, _body in site.posts()] == ["/send"]
    post(api, base + "/browser/close")


def test_an_apply_that_also_opens_another_tab_stays_with_the_form(root, site, switch):
    site.pages["/apply"] = script_form(NAME + NEXT, LEVEL + SEND)
    api, base, package = prepare(root, site.url + "/jobs/1", TWO)
    site.pages["/jobs/1"] = listing(
        '<a href="/apply" target="_blank" onclick="open(\'/advert\')">Apply now</a>'
    )
    outcome = start(api, base, package)
    assert outcome["state"] == "manual_submit", outcome
    assert not [path for _method, path, _body in site.log if path == "/advert"]
    post(api, base + "/browser/close")


def test_leaving_a_filled_form_sends_nothing(root, site, switch):
    # The page saves a draft on a timer and as it closes. Opening the sign-in window takes its tab.
    draft = (
        "const draft = () => navigator.sendBeacon('/draft', document.querySelector('#level')?.value || '');"
    )
    setup = draft + "setInterval(draft, 20); addEventListener('pagehide', draft);"
    site.pages["/apply"] = script_form(NAME + NEXT, LEVEL + SEND, setup=setup)
    api, base, package = prepare(root, site.url + "/jobs/1", TWO)
    outcome = start(api, base, package)
    assert outcome["state"] == "manual_submit", outcome
    post(api, base + "/browser/open")
    assert [body for _path, body in site.posts() if body] == []
    post(api, base + "/browser/close")


def test_a_form_drawn_from_post_reads_loads_until_it_holds_an_answer(root, site, switch):
    # Hosted job boards ask for their questions with a POST. The app lets such a read go before it
    # fills anything; afterwards only the same read again, never a new one, whatever it claims to be.
    page = """<!doctype html><title>Apply</title><div id="app">Loading</div><script>
const read = (op, extra) => fetch('/api/graphql?op=' + op, {method: 'POST',
  headers: {'Content-Type': 'application/json'},
  body: JSON.stringify({operationName: op, variables: {posting: '1234', ...extra}})});
(async () => {
  if (!(await read('JobPosting')).ok) return;
  fetch('/api/graphql?op=SaveDraft', {method: 'POST', body: '{}'}).catch(() => 0);
  document.querySelector('#app').innerHTML = `FIRST`;
  document.querySelector('.go').onclick = async () => {
    const full = document.querySelector('#full').value;
    await read('JobPosting').catch(() => 0);
    await read('Suggestions', {term: full}).catch(() => 0);
    await read('Suggestions', {length: full.length}).catch(() => 0);
    document.querySelector('#app').innerHTML = `SECOND`;
  };
})();
</script>""".replace("FIRST", NAME + NEXT).replace("SECOND", LEVEL + SEND)
    site.pages["/apply"] = page.encode()
    site.pages["/api/graphql"] = b"{}"
    api, base, package = prepare(root, site.url + "/jobs/1", {"Full name": "Li", "Level": "Student"})
    site.log.clear()
    outcome = start(api, base, package)
    assert outcome["state"] == "manual_submit", outcome
    sent = site.posts()
    assert len(sent) == 2 and sent[0] == sent[1] and sent[0][0] == "/api/graphql?op=JobPosting", sent
    post(api, base + "/browser/close")


def test_a_hosted_board_whose_form_is_drawn_by_reads_is_filled_and_left_to_the_student(root, switch):
    # The shape of a real hosted job page: an Application tab, questions from POST reads, labels that
    # don't point at their controls.
    with scout_sites.site() as board:
        api = client(root)
        app = post(
            api, "/api/applications", {"title": "Synthetic role", "link": board.url + "/spa/acme/1234"}
        )
        base = f"/api/applications/{app['application_id']}/drafting"
        scan = post(api, base + "/scan", {"url": board.url + "/spa/acme/1234"})
        ids = {row["label"]: row["id"] for row in scan["package"]["fields"] if not row["hidden"]}
        folder = applications.application_folder(root, app["path"])
        (folder / "resume.pdf").write_bytes(b"%PDF-1.4 synthetic")
        attached = (folder / "resume.pdf").relative_to(root).as_posix()
        answers = dict.fromkeys(ids.values(), drafting.STUDENT)
        answers[ids["Name"]], answers[ids["Anything else?"]] = "Sample Applicant", "Synthetic note"
        del answers[ids["Resume"]]
        edited = post(
            api,
            base + "/edit",
            {
                "binding": scan["hash"],
                "answers": answers,
                "files": [attached],
                "uploads": {ids["Resume"]: [attached]},
            },
        )
        package = post(api, base + "/confirm", {"binding": edited["hash"]})
        board.log.clear()
        outcome = start(api, base, package)
        # It filled what it was given, left the site's own autofill box alone, and lists the rest.
        assert outcome["state"] == "handoff", outcome
        assert {row["field"] for row in outcome["differences"]} == {
            "Email",
            "Location",
            "Are you legally authorized to work in the country where you are applying?",
            "Will you now or in the future require sponsorship for employment visa status?",
            "LinkedIn Profile",
        }
        form = switch.seen["form"]
        assert (form["_systemfield_name"], form["more-5"]) == ("Sample Applicant", "Synthetic note")
        # Only the site's own two reads left the browser.
        assert sorted(path.split("op=")[1] for path, _body in board.posts()) == [
            "ApiJobPosting",
            "ApiOrganizationFromHostedJobsPageName",
        ]
        post(api, base + "/browser/close")
