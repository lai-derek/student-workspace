"""Synthetic employer sites for the form scout, served on 127.0.0.1 (never the network)."""

from __future__ import annotations

import json
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from types import SimpleNamespace
from urllib.parse import urlsplit

DESCRIPTION = (
    "<p>"
    + "</p><p>".join(f"Paragraph {n}: we build reliable lab software for students." for n in range(60))
    + "</p>"
)
ROLE = (
    "<h1>Software Intern</h1><p>Location: Springfield, Remote</p><p>Pay: $30 - $35 per hour</p>"
    "<p>Apply by March 15, 2099.</p><p>Requirements: Python, testing and clear writing.</p>"
)

FORM = """<!doctype html><title>Apply</title>
<form action="/submit" method="post" enctype="multipart/form-data">
  <label>Full name <input name="name" required></label>
  <label>Email <input type="email" name="email" required></label>
  <label>Resume <input type="file" name="resume" required></label>
  <label>Why this role? <textarea name="why"></textarea></label>
  <button type="submit">Submit application</button>
</form>"""

LISTING = "<!doctype html><title>Role</title><body>" + ROLE + DESCRIPTION + "{extra}</body>"

WIZARD = """<!doctype html><title>Apply</title><div id="app"></div>
<script>
const data = {};
const steps = [
  `<h2>Your details</h2><label>First name * <input id="first" required></label>
   <label>Email * <input id="email" type="email" required></label><button id="go">Next</button>`,
  `<h2>Experience</h2><label>Level * <select id="level" required><option value="">Select</option>
   <option value="a">Student</option><option value="b">Graduate</option></select></label>
   <fieldset><legend>Schedule *</legend><label>Day <input type="radio" name="when" value="day" required></label>
   <label>Night <input type="radio" name="when" value="night"></label></fieldset>
   <label>Tell us about a project <textarea id="project" maxlength="400"></textarea></label>
   <button id="back">Back</button><button id="go">Continue</button>`,
  `<h2>Review</h2><label><input type="checkbox" id="agree" required> I agree to the privacy policy</label>
   <label>Cover letter <input type="file" id="letter"></label>
   <button id="back">Back</button><button id="submit">Submit application</button>`,
];
let at = 0;
function show() {
  document.querySelector('#app').innerHTML = `<p>Step ${at + 1} of ${steps.length}</p>` + steps[at];
  const go = document.querySelector('#go');
  if (go) go.onclick = () => {
    if (SAVES) {
      fetch('/save-step', {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({first: document.querySelector('#first')?.value})
      }).then(r => { if (r.ok) { at++; show(); } }).catch(() => {});
      return;
    }
    const bad = Array.from(document.querySelectorAll('[required]')).some(el =>
      el.type === 'radio' ? !document.querySelector('input[name=when]:checked') : el.type === 'checkbox' ? !el.checked : !el.value);
    if (bad) return;
    at++; show();
  };
  const back = document.querySelector('#back');
  if (back) back.onclick = () => { at--; show(); };
  const submit = document.querySelector('#submit');
  if (submit) submit.onclick = () => fetch('/submit', {method: 'POST', body: 'done'});
}
show();
</script>"""

ASHBY = """<!doctype html><title>Software Intern</title><body><div id="app"></div>
<script>
const base = location.pathname.replace(/\\/application$/, '');
const tabs = (active) => `<nav><a role="tab" href="${base}" data-go="overview" aria-selected="${active === 'overview'}">Overview</a>
  <a role="tab" href="${base}/application" data-go="application" aria-selected="${active === 'application'}">Application</a></nav>`;
const overview = () => tabs('overview') + `<h1>Software Intern</h1><p>Location: Springfield, Remote</p>
  <p>Pay: $30 - $35 per hour</p>${PARAGRAPHS}<a class="button" href="${base}/application" data-go="application">Apply for this job</a>`;
const application = () => tabs('application') + `<form onsubmit="return false">
  <section><h3>Autofill from resume</h3><p>Upload your resume and we will fill in the rest.</p>
   <button type="button" id="upload">Upload file</button><input type="file" id="autofill" hidden></section>
  <label>Name <span aria-hidden="true">✱</span><input id="name"></label>
  <label>Email <span aria-hidden="true">✱</span><input id="email" type="email"></label>
  <label>Location <span aria-hidden="true">✱</span><input id="where" role="combobox" aria-autocomplete="list"
     aria-controls="places" placeholder="Start typing..."></label>
  <div id="places" role="listbox" hidden><div role="option">Springfield</div><div role="option">Shelbyville</div></div>
  <label>LinkedIn Profile <span aria-hidden="true">✱</span><input id="linkedin" type="url"></label>
  <label>Resume <span aria-hidden="true">✱</span><input id="resume" type="file"></label>
  <fieldset><legend>Are you authorized to work here? <span aria-hidden="true">✱</span></legend>
   <label>Yes <input type="radio" name="auth" value="y"></label><label>No <input type="radio" name="auth" value="n"></label></fieldset>
  <label>Anything else? <textarea id="more"></textarea></label>
  <button type="submit" id="send">Submit Application</button></form>`;
function render() {
  const onApplication = location.pathname.endsWith('/application');
  document.querySelector('#app').innerHTML = onApplication ? application() : overview();
  document.querySelectorAll('[data-go]').forEach(link => link.onclick = event => {
    event.preventDefault();
    history.pushState({}, '', link.dataset.go === 'application' ? base + '/application' : base);
    render();
    scrollTo(0, 0);
  });
  const upload = document.querySelector('#upload');
  if (upload) {
    upload.onclick = () => document.querySelector('#autofill').click();
    document.querySelector('#autofill').onchange = async event => {
      const body = new FormData(); body.append('file', event.target.files[0]);
      const parsed = await (await fetch('/parse', {method: 'POST', body})).json();
      document.querySelector('#name').value = parsed.name;
      document.querySelector('#email').value = parsed.email;
    };
    const where = document.querySelector('#where');
    where.onfocus = () => document.querySelector('#places').hidden = false;
    document.querySelectorAll('[role=option]').forEach(option => option.onclick = () => {
      where.value = option.textContent; document.querySelector('#places').hidden = true; });
  }
}
addEventListener('popstate', render);
render();
</script></body>""".replace("${PARAGRAPHS}", DESCRIPTION)

# A single-page employer in the shape of a real hosted-jobs site: the posting and the form come
# from POST reads (GraphQL-style), the form's labels do not always point at their controls, a
# required field is marked by a CSS asterisk on a class containing "required", and captcha
# plumbing sits in the form.
SPA = """<!doctype html><title>Software Intern</title>
<style>._required_x1::after { content: "*"; margin-left: 2px; }</style><body><div id="app"></div>
<script>
const base = location.pathname.replace(/\\/application$/, '');
const read = op => fetch('/api/non-user-graphql?op=' + op, {method: 'POST',
  headers: {'Content-Type': 'application/json'},
  body: JSON.stringify({operationName: op, variables: {board: 'acme', posting: '1234'},
    query: 'query ' + op + '($board: String!, $posting: String!) { jobPosting(board: $board, id: $posting) { id } }'})
}).then(reply => { if (!reply.ok) throw new Error('read failed'); return reply.json(); });
const tabs = () => `<nav><a role="tab" href="${base}" data-go="overview">Overview</a>
  <a role="tab" href="${base}/application" data-go="application">Application</a></nav>`;
const overview = () => tabs() + `<h1>Software Intern</h1><p>Location: Springfield, Remote</p>
  <p>Pay: $30 - $35 per hour</p>${PARAGRAPHS}<a class="button" href="${base}/application" data-go="application">Apply for this job</a>`;
const question = (id, text) => `<div data-field-path="${id}"><fieldset><label for="${id}" class="_label_q9 _required_x1">${text}</label>
  <div><span><span></span><input type="radio" id="g_${id}-labeled-radio-0" name="g_${id}"></span><label for="g_${id}-labeled-radio-0">Yes</label></div>
  <div><span><span></span><input type="radio" id="g_${id}-labeled-radio-1" name="g_${id}"></span><label for="g_${id}-labeled-radio-1">No</label></div></fieldset></div>`;
const application = () => tabs() + `<form onsubmit="return false">
  <section><h3>Autofill from resume</h3><p>Upload your resume and we will fill in the rest.</p>
   <button type="button" id="upload">Upload file</button><input type="file" id="autofill" hidden></section>
  <div data-field-path="_systemfield_name"><label for="_systemfield_name" class="_label_q9 _required_x1">Name</label><div><input placeholder="Type here..." name="_systemfield_name" required id="_systemfield_name" type="text"></div></div>
  <div data-field-path="_systemfield_email"><label for="_systemfield_email" class="_label_q9 _required_x1">Email</label><div><input placeholder="Type here..." name="_systemfield_email" required id="_systemfield_email" type="email"></div></div>
  <div data-field-path="_systemfield_location"><label for="_systemfield_location" class="_label_q9 _required_x1">Location</label><div><input placeholder="Start typing..." aria-autocomplete="list" aria-expanded="false" aria-haspopup="listbox" role="combobox" value=""><button type="button"><svg width="8" height="8"></svg></button></div></div>
  ${question('auth-1', 'Are you legally authorized to work in the country&nbsp; where you are applying?')}
  ${question('visa-2', 'Will you now or in the future require sponsorship for employment visa status?')}
  <div data-field-path="lk-3"><label for="lk-3" class="_label_q9 _required_x1">LinkedIn Profile</label><div><input name="lk-3" id="lk-3" required type="text"></div></div>
  <div data-field-path="resume-4"><label for="resume-4" class="_label_q9 _required_x1">Resume</label><div><input type="file" id="resume-4" name="resume-4"></div></div>
  <div data-field-path="more-5"><label for="more-5" class="_label_q9">Anything else?</label><div><textarea id="more-5" name="more-5"></textarea></div></div>
  <textarea name="g-recaptcha-response" id="g-recaptcha-response" style="display:none"></textarea>
  <input type="hidden" name="recaptcha-token" value="synthetic-token"><input type="hidden" name="source" value="board">
  <button type="submit" id="send">Submit Application</button></form>`;
async function render() {
  const onApplication = location.pathname.endsWith('/application');
  const app = document.querySelector('#app');
  if (onApplication) {
    app.innerHTML = tabs() + '<p>Loading</p>';
    try { await read('ApiOrganizationFromHostedJobsPageName'); await read('ApiJobPosting'); }
    catch (error) { return; }
    app.innerHTML = application();
  } else app.innerHTML = overview();
  document.querySelectorAll('[data-go]').forEach(link => link.onclick = event => {
    event.preventDefault();
    history.pushState({}, '', link.dataset.go === 'application' ? base + '/application' : base);
    render();
    scrollTo(0, 0);
  });
}
addEventListener('popstate', render);
render();
</script></body>""".replace("${PARAGRAPHS}", DESCRIPTION)


def pages(state):
    """Every page of the synthetic employer, by path."""
    base = {
        "/listing-basic": LISTING.format(extra='<p><a href="/form-basic">Apply now</a></p>'),
        "/listing-newtab": LISTING.format(extra='<p><a href="/form-basic" target="_blank">Apply</a></p>'),
        "/listing-modal": LISTING.format(
            extra="""<input type="search" placeholder="Search jobs">
            <footer><form><input name="news" placeholder="Newsletter email"><button>Subscribe</button></form></footer>
            <button id="open">Apply</button>
            <div id="panel" role="dialog" aria-label="Apply" hidden>
              <label>Full name <input name="name" required></label>
              <label>Email <input type="email" name="email" required></label>
              <label>Why this role? <textarea name="why"></textarea></label>
              <button type="submit">Send application</button></div>
            <script>document.querySelector('#open').onclick = () => document.querySelector('#panel').hidden = false;</script>"""
        ),
        "/listing-iframe": LISTING.format(
            extra=f"""<button id="open">Apply</button><div id="slot"></div>
            <script>document.querySelector('#open').onclick = () => {{
              document.querySelector('#slot').innerHTML =
                '<iframe title="Application" src="http://localhost:{state.port}/form-basic" width="800" height="600"></iframe>';
            }};</script>"""
        ),
        "/listing-cookie": LISTING.format(
            extra="""<div id="banner" role="dialog" aria-label="Cookie consent">We use cookies for analytics.
              <button onclick="fetch('/ping?choice=accept').then(()=>banner.remove())">Accept all</button>
              <button onclick="fetch('/ping?choice=reject').then(()=>banner.remove())">Reject all</button></div>
              <p><a href="/form-basic">Apply now</a></p>"""
        ),
        "/listing-linkedin": LISTING.format(
            extra='<p><a href="/linkedin">Apply with LinkedIn</a> <a href="/form-basic">Apply manually</a></p>'
        ),
        "/listing-icon": LISTING.format(extra='<p><a href="/form-basic">Join the team</a></p>'),
        "/listing-none": LISTING.format(extra="<p>This role is no longer open.</p>"),
        "/listing-submit": LISTING.format(
            extra='<form action="/submit" method="post"><button type="submit">Submit application</button></form>'
        ),
        "/listing-login": LISTING.format(extra='<p><a href="/login">Apply now</a></p>'),
        "/form-basic": FORM,
        "/form-advert": FORM + '<iframe name="advert" srcdoc="<p>Advert</p>"></iframe>',
        "/listing-email-first": LISTING.format(extra='<p><a href="/email-first">Apply now</a></p>'),
        "/email-first": """<!doctype html><title>Apply</title><h1>Job application form</h1>
            <h1>Authentication screen.<br>You don't need to have an account</h1>
            <label>Email Address <input type="email" name="primary-email"></label>
            <label><input type="checkbox"> I agree with the terms and conditions</label><button>Next</button>""",
        "/listing-match": LISTING.format(
            extra='<label>See how well you match <input type="file"></label>'
            '<p><a href="/form-basic">Apply now</a></p>'
        ),
        "/listing-lead": LISTING.format(
            extra='<label>See how well you match <input type="file"></label>'
            "<p><a href=\"#\" onclick=\"document.title = 'Join us'; this.after(' Join to apply')\">Apply now</a></p>"
        ),
        "/listing-bar": LISTING.format(
            extra='<label>See how well you match <input type="file"></label>'
            '<p><a href="#bar" onclick="bar.hidden = false">Apply to job</a></p><form id="bar" method="post" hidden>'
            "<label>First name <input></label><label>Last name <input></label><label>Email <input></label>"
            '<button aria-label="Apply to job">Continue</button></form>'
        ),
        "/listing-account": LISTING.format(extra='<p><a href="/account">Apply now</a></p>'),
        "/account": "<!doctype html><title>Apply</title><h2>Already Have an Account?</h2><button>Sign In</button>",
        "/listing-late": """<!doctype html><title>Role</title><body><p>Loading</p><script>setTimeout(() => {
            document.body.innerHTML = '<h1>Role</h1><a href="/form-basic">Apply now</a>'; }, 2500);</script>""",
        "/listing-checked": LISTING.format(extra='<p><a href="/bot-check">Apply now</a></p>'),
        "/bot-check": """<!doctype html><title>Jobs</title>
            <iframe src="/captcha-delivery.com/captcha" width="400" height="300"></iframe>""",
        "/hidden-only": """<!doctype html><title>Role</title><h1>Role</h1>
            <form><input type="hidden" name="__RequestVerificationToken" value="x"></form>""",
        "/login": """<!doctype html><title>Sign in</title><h1>Sign in</h1>
            <label>Email <input type="email" name="email"></label>
            <label>Password <input type="password" name="password"></label><button>Sign in</button>
            <script>setInterval(async () => { if ((await (await fetch('/whoami')).json()).in) location = '/form-basic'; }, 200);</script>""",
        "/staged": """<!doctype html><title>Apply</title><form action="/submit" method="post">
            <section><label>Name <input name="name" required></label>
              <label>Email <input type="email" name="email" required></label></section>
            <section hidden><label>Level <select name="level"><option value="a">Student</option>
              <option value="b">Graduate</option></select></label>
              <label>Notes <textarea name="notes"></textarea></label></section>
            <button type="button" onclick="const [a, b] = document.querySelectorAll('section');
              a.hidden = true; b.hidden = false;">Next</button>
            <button type="submit">Submit application</button></form>""",
        "/wizard": WIZARD.replace("SAVES", "false"),
        "/saving-wizard": WIZARD.replace("SAVES", "true"),
    }
    return {path: html.encode() for path, html in base.items()}


@contextmanager
def site():
    """The synthetic employer. `log` lists every request; `state` is what a test changes mid-run."""
    log: list[tuple[str, str, bytes]] = []
    state = SimpleNamespace(port=0, signed_in=False, pages={})

    class Handler(BaseHTTPRequestHandler):
        def send(self, status, body, kind="text/html; charset=utf-8"):
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = urlsplit(self.path).path
            log.append(("GET", self.path, b""))
            if path == "/whoami":
                return self.send(200, json.dumps({"in": state.signed_in}).encode(), "application/json")
            if path == "/ping":
                return self.send(200, b"ok", "text/plain")
            if path.startswith("/ashby/"):
                return self.send(200, ASHBY.encode())
            if path.startswith("/spa/"):
                return self.send(200, SPA.encode())
            if path == "/favicon.ico":
                return self.send(404, b"")
            body = state.pages.get(path)
            if body is None:
                return self.send(404, b"not found")
            self.send(200, body)

        def do_POST(self):
            raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            log.append(("POST", self.path, raw))
            if urlsplit(self.path).path == "/parse":
                return self.send(
                    200,
                    json.dumps({"name": "Sample Applicant", "email": "sample@example.invalid"}).encode(),
                    "application/json",
                )
            if urlsplit(self.path).path == "/api/non-user-graphql":
                return self.send(200, b'{"data": {"jobPosting": {"id": "1234"}}}', "application/json")
            self.send(200, b'{"ok": true}', "application/json")

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        state.port = server.server_port
        state.pages = pages(state)
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            yield SimpleNamespace(
                url=f"http://127.0.0.1:{server.server_port}",
                log=log,
                state=state,
                posts=lambda: [(path, body) for method, path, body in log if method == "POST"],
            )
        finally:
            server.shutdown()
            thread.join()
