"""How common job sites draw their forms: what is read, and what an Ashby form may save."""

import json
from types import SimpleNamespace

import pytest

import test_ai_foundation as foundation
import test_multistep_fill as multistep
from conftest import mock_form
from student_workspace import ashby, drafting, form_scan, greenhouse_transport
from student_workspace.state import WorkspaceStateError
from test_multistep_fill import prepare, start

root = foundation.root
switch = multistep.switch

LISTING = b"""<!doctype html><title>Role</title><h1>Synthetic role</h1>
<a class="btn template-btn-submit" href="/apply">Apply for this job</a>"""

FORM = """<!doctype html><title>Apply</title><style>.away { opacity: 0; position: absolute; }</style>
<form action="/submit" method="post"><ul>
<li><label><div>Resume</div><div><a href="#">ATTACH
  <input class="away" type="file" name="resume"></a><span>Couldn't read it.</span></div></label></li>
<li><div><div><div>Which project fits this role?<span>*</span></div></div>
  <div><textarea name="cards[1][field0]"></textarea></div></div></li>
<li><div>Which school do you attend?</div><div><select name="school" class="select2-hidden-accessible"
  aria-hidden="true" style="position: absolute; width: 1px; height: 1px; opacity: 0">
  <option value="">Select</option>SCHOOLS</select>
  <span class="select2 select2-container"><span role="combobox">Select</span></span></div></li>
<li><div>Can you start in June?</div><div role="group">
  <button type="button" aria-pressed="false">Yes</button>
  <button type="button" aria-pressed="false">No</button>
  <input type="checkbox" name="june" style="display: none"></div></li>
<li><fieldset><label>Which shift?</label>
  <div><label><input type="radio" name="shift"> Day</label></div>
  <div><label><input type="radio" name="shift"> Night</label></div></fieldset></li>
<li><label for="place">Current location <span style="display: none">VISIT</span></label>
  <input id="place" name="location"><div id="found"></div></li>
</ul><button type="submit">Submit application</button></form><script>
for (const button of document.querySelectorAll('[role=group] button')) button.onclick = () => {
  for (const other of document.querySelectorAll('[role=group] button')) other.ariaPressed = other === button;
};
const place = document.querySelector('[name=location]');
place.onkeydown = () => setTimeout(() => {
  found.innerHTML = ['Ohio', 'Illinois'].map(state =>
    '<div>Springfield, ' + state + ', United States</div>').join('');
}, 50);
found.onclick = event => { place.value = event.target.innerText; found.innerHTML = ''; };
</script>""".replace("SCHOOLS", "".join(f"<option>School {n}</option>" for n in range(400)))


@pytest.mark.parametrize("mirror", [None, "", "i", "wrong", "other", "token", "previous"])
def test_custom_radio_group_offers_labels_and_fills_the_confirmed_choice(root, switch, mirror):
    hidden = b'<input type="hidden" name="skill" value="">' if mirror is not None else b""
    if mirror in ("token", "previous"):
        hidden = hidden.replace(b'value=""', b'value="token"' if mirror == "token" else b'value="b"')
    page = b"""<title>Apply</title><form method="post">
    <label>Full name <input name="name"></label>
    <div role="radiogroup" aria-label="Technical Skill Level" aria-required="true">
      <button type="button" role="radio" aria-checked="true" data-value="b">Beginner</button>
      <button type="button" role="radio" aria-checked="false" id="mid" data-value="i"></button>
      <label for="mid">Intermediate</label>
      <button type="button" role="radio" aria-label="Advanced" aria-disabled="true"></button>
    HIDDEN</div><button type="submit">Submit application</button></form>
    <script>mid.onclick = () => {
      document.querySelector('[role=radio]').setAttribute('aria-checked','false');
      mid.setAttribute('aria-checked','true');
      MIRROR
    };</script>""".replace(b"HIDDEN", hidden)
    change = b""
    if mirror == "other":
        page = page.replace(b"</div>", b'</div><input type="hidden" name="other">')
        change = b"document.querySelector('[name=other]').value = 'i';"
    elif mirror:
        value = "wrong" if mirror == "wrong" else "i"
        change = f"document.querySelector('[name=skill]').value = '{value}';".encode()
    page = page.replace(b"MIRROR", change)
    with mock_form(page) as site:
        answers = {"Full name": "Sample Student", "Technical Skill Level": "Intermediate"}
        api, base, package = prepare(root, site.url, answers)
        field = next(f for f in package["package"]["fields"] if f["role"] == "radiogroup")
        if hidden:
            assert any(f["kind"] == "hidden" and f["hidden"] for f in package["package"]["fields"])
        assert field["options"] == [
            {"value": "b", "label": "Beginner", "disabled": False},
            {"value": "i", "label": "Intermediate", "disabled": False},
            {"value": "Advanced", "label": "Advanced", "disabled": True},
        ]
        result = start(api, base, package)
        if mirror in ("wrong", "other", "token"):
            assert result["state"] == "blocked", result
            assert "hidden" in result["differences"][0]["detail"]
        else:
            assert result["state"] == "manual_submit", result
        assert not site.posts


def test_a_form_drawn_with_styled_controls_is_read_and_filled(root, switch):
    visits = iter(range(100))

    def get(path):
        # The form ends a label with a hidden code that is new at every visit.
        code = f"b21a1{next(visits):03}"
        return (200, LISTING) if path.startswith("/job") else (200, FORM.replace("VISIT", code).encode())

    with mock_form(b"", get=get) as site:
        answers = {
            "Which project fits this role?*": "A sensor.",
            "Which school do you attend?": "School 399",
            "Can you start in June?": "No",
            "Which shift?": "Night",
            "Current location": "Springfield, IL",
        }
        plain = {label.rstrip("*"): text for label, text in answers.items()}
        api, base, package = prepare(root, site.url + "/job", plain)
        fields = {field["label"]: field for field in package["package"]["fields"]}
        assert fields["Resume"]["kind"] == "file" and not fields["Resume"]["hidden"]
        assert len(fields["Which school do you attend?"]["options"]) == 401
        assert [o["value"] for o in fields["Which shift?"]["options"]] == ["Day", "Night"]
        assert not any(field["hidden"] for field in fields.values())
        ready = start(api, base, package)
        assert ready["state"] in {"manual_submit", "handoff"}, ready
        assert [row["field"] for row in ready.get("differences") or []] in ([], ["Resume"]), ready
        assert switch.seen["form"]["school"] == "School 399"
        assert switch.seen["form"]["cards[1][field0]"] == "A sensor."
        assert switch.seen["form"]["location"] == "Springfield, Illinois, United States"
        assert not site.posts


SAVING = b"""<!doctype html><title>Apply</title><h1>Application</h1><form action="/submit" method="post">
<label>Project <input name="project"></label><label>Notes <input name="notes"></label>
<button type="submit">Submit application</button></form><script>
for (const input of document.querySelectorAll('input')) input.onchange = () =>
  fetch('/api/non-user-graphql?op=ApiSetFormValue', {method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({operationName: 'ApiSetFormValue',
      variables: {path: input.name, value: input.name === 'notes' && window.extra || input.value}})});
</script>"""


@pytest.mark.parametrize("extra", ["", "something else"])
def test_a_site_that_saves_as_it_is_filled_gets_only_confirmed_answers(root, switch, monkeypatch, extra):
    monkeypatch.setattr(ashby, "hosts", lambda _url: True)

    def save(_path):
        return 200, b'{"data": {}}', "application/json"

    with mock_form(b"", get=lambda _path: (200, SAVING), post=save) as site:
        api, base, package = prepare(root, site.url + "/apply", {"Project": "A sensor.", "Notes": "None."})
        assert ashby.NOTICE in package["package"]["warnings"]
        assert not site.posts
        switch.change = f"() => {{ window.extra = {json.dumps(extra)}; }}"
        outcome = start(api, base, package)
        saved = {json.loads(body)["variables"]["value"] for _path, body in site.posts}
        if extra:
            assert outcome["state"] == "handoff" and "did not save everything" in outcome["message"]
            assert saved == {"A sensor."}
        else:
            assert outcome["state"] == "manual_submit", outcome
            assert saved == {"A sensor.", "None."}


def test_an_upload_leaves_only_with_the_confirmed_file():
    by_hand = [False]
    sent = [[("resume.pdf", "abc")]]
    saves = ashby.Saves(
        lambda text: False, {("resume.pdf", "abc")}, lambda _request: sent[0], lambda: by_hand[0]
    )

    def ask(name, **variables):
        body = json.dumps({"operationName": name, "variables": variables}).encode()
        return SimpleNamespace(url=f"https://{ashby.HOST}{ashby.API}?op={name}", post_data_buffer=body)

    announce = ask("ApiCreateFileUploadHandle", filename="resume.pdf")
    assert saves.permits(announce)
    given = {"handle": "h1", "url": "https://storage.example/up", "fields": {}}
    reply = SimpleNamespace(ok=True, body=lambda: json.dumps({"data": {"fileUploadHandle": given}}).encode())
    saves.observe(announce, reply)
    upload = SimpleNamespace(url="https://storage.example/up", post_data_buffer=b"")
    assert saves.permits(upload) and saves.missing()
    assert saves.permits(ask("ApiSetFormValueToFile", fileHandle="h1")) and not saves.missing()
    sent[0] = [("resume.pdf", "changed")]
    assert not saves.permits(upload) and saves.missing()
    assert not saves.permits(ask("ApiSetFormValueToFile", fileHandle="other"))
    assert not saves.permits(ask("ApiSetFormValue", value="typed by the page"))
    by_hand[0] = True
    assert saves.permits(ask("ApiSetFormValue", value="typed by the student"))
    assert not saves.permits(ask("ApiSubmitSingleApplicationFormAction"))


@pytest.mark.parametrize(
    ("answer", "shown", "same"),
    [
        ("Los Angeles, CA", "Los Angeles, California, United States", True),
        ("Los Angeles, California", "Los Angeles, CA, USA", True),
        ("Portland, ME", "Portland, Oregon, United States", False),
        ("Los Angeles", "East Los Angeles, California, United States", False),
    ],
)
def test_a_listed_place_is_the_one_an_answer_names(answer, shown, same):
    assert greenhouse_transport.same_place(answer, shown) is same


def test_a_removed_posting_is_said_plainly(root):
    from test_multistep_fill import client, post

    with mock_form(b"", get=lambda _path: (404, b"gone")) as site:
        api = client(root)
        app = post(api, "/api/applications", {"title": "Synthetic role", "link": site.url + "/job"})
        base = f"/api/applications/{app['application_id']}/drafting"
        reply = post(api, base + "/scan", {"url": site.url + "/job"}, status=400)
        assert reply["detail"].startswith(form_scan.REMOVED)


def test_a_long_forms_last_questions_are_on_the_form():
    radio = '<label style="position: relative"><input type="radio" name="{0}" value="{1}" STYLE>{1}</label>'
    pair = "".join(radio.format("authorized", value) for value in ("Yes", "No"))
    form = f"""<!doctype html><title>Apply</title><form action="/submit" method="post">
<label>Name <input name="name"></label><div style="height: 9000px"></div>
<div><div>Are you authorized to work?</div>{pair.replace("STYLE", 'style="position: absolute"')}</div>
<input name="trap" aria-label="Leave this empty" style="position: absolute; top: 60000px">
<button type="submit">Submit application</button></form>"""
    with mock_form(b"", get=lambda _path: (200, form.encode())) as site:
        fields, _ = form_scan.scan(site.url + "/apply")
    assert {field["name"]: field["offscreen"] for field in fields} == {
        "name": False,
        "authorized": False,
        "trap": True,
    }


def test_consent_to_a_check_is_the_students_tick_and_not_a_detail_to_hold():
    row = {"id": "field-1", "name": "ok", "hint": "", "role": "", "kind": "checkbox", "description": ""}
    consent = drafting._purpose({**row, "label": "We run a background check.: I acknowledge"})
    assert consent["agreement"] and not consent["never_held"]
    history = drafting._purpose({**row, "label": "Do you have a criminal history?: Yes"})
    assert history["never_held"] and not history["agreement"]


def test_a_robot_check_before_the_page_turns_the_app_away():
    assert form_scan.turned_away(403, {})
    assert form_scan.turned_away(202, {"x-amzn-waf-action": "challenge"})
    assert not form_scan.turned_away(200, {"content-type": "text/html"})


@pytest.mark.parametrize(("status", "said"), [(403, form_scan.TURNED_AWAY), (410, form_scan.REMOVED)])
def test_a_page_that_does_not_open_says_why(status, said):
    page = mock_form(b"", get=lambda _path: (status, b"<p>Checking your browser</p>"))
    with page as site, pytest.raises(WorkspaceStateError) as raised:
        form_scan.scan(site.url + "/apply")
    assert str(raised.value) == said


def _yes_or_no(number, question):
    return f"""<div><div><label for="answer_{number}">{question}</label><div>
<div><div id="q{number}-yes" style="display: none">{question} yes</div>
  <input type="radio" id="a{number}y" name="answers[{number}]" required
    aria-labelledby="q{number}-yes" value="true">
  <label for="a{number}y">Yes</label></div>
<div><div id="q{number}-no" style="display: none">{question} no</div>
  <input type="radio" id="a{number}n" name="answers[{number}]" required
    aria-labelledby="q{number}-no" value="false">
  <label for="a{number}n">No</label></div></div></div></div>"""


def test_a_sections_title_is_not_read_as_its_questions():
    first, second = "Can you relocate?", "Are you legally authorized to work in the United States?"
    form = f"""<!doctype html><title>Apply</title><form action="/submit" method="post">
<fieldset><legend>3.Questions</legend>{_yes_or_no(0, first)}{_yes_or_no(1, second)}</fieldset>
<fieldset><legend>4. Submit</legend><input type="checkbox" id="ok" name="ok" value="1" required>
<label for="ok">Allow us to process your personal information.</label></fieldset>
<button type="submit">Submit application</button></form>"""
    with mock_form(b"", get=lambda _path: (200, form.encode())) as site:
        fields, _ = form_scan.scan(site.url + "/apply")
    asked = [field for field in fields if field["kind"] == "radio"]
    assert [field["label"] for field in asked] == [first, second]
    assert [option["label"] for option in asked[0]["options"]] == ["Yes", "No"]
    assert drafting._purpose(asked[1])["private"] == "work_authorization"
    # Agreeing to how the company uses personal details is the student's own tick.
    assert drafting._purpose(fields[-1])["agreement"]


def _box(name, option):
    return f'<label><input type="checkbox" name="{name}" value="{option}">{option}</label>'


def test_boxes_uploads_and_dates_take_their_own_questions():
    form = f"""<!doctype html><title>Apply</title><form action="/submit" method="post">
<ul><li>{_box("pronouns", "He/him")}</li><li>{_box("pronouns", "She/her")}</li></ul>
<div><div>Which languages do you know?*</div><div><ul>
  <li>{_box("card", "Python")}</li><li>{_box("card", "Rust")}</li></ul></div></div>
<div><div>Are you a U.S. person?</div><div>{_box("q-12-1", "Yes")}{_box("q-12-2", "No")}</div></div>
<div><div>We run a background check.</div><div>{_box("check", "I acknowledge")}</div></div>
<div><p>Cover Letter</p><div><button type="button">Choose File</button><p>No file selected</p>
  <input type="file" aria-label="file-input"></div></div>
<div><p>Resume*</p><div><label>Attach<input type="file"></label></div></div>
<div><div>Transcript*</div><p><a href="#">Attach transcript</a> or <a href="#">Paste it</a></p>
  <div style="display: none"><p>As .pdf or paste it</p><input type="file" name="transcript"></div></div>
<div data-field-path="education"><label for="education">Education History</label>
  <div><label for="start">Start Date</label><div id="start">
    <div><select><option>Month...</option><option>May</option></select></div>
    <div><select><option>Year...</option><option>2027</option></select></div></div></div>
  <div><label for="end">End Date</label><div id="end">
    <div><select><option>Month...</option><option>May</option></select></div></div></div></div>
<label>Link to this job <input readonly value="https://jobs.example/1"></label>
<button type="submit">Submit application</button></form>"""
    with mock_form(b"", get=lambda _path: (200, form.encode())) as site:
        fields, _ = form_scan.scan(site.url + "/apply")
    boxes = [field for field in fields if field["kind"] == "checkbox"]
    assert [field["label"] for field in boxes] == [
        "He/him",
        "She/her",
        "Which languages do you know?: Python",
        "Which languages do you know?: Rust",
        "Are you a U.S. person?: Yes",
        "Are you a U.S. person?: No",
        "We run a background check.: I acknowledge",
    ]
    assert [field["group"]["question"] for field in boxes[:6:2]] == [
        "Pronouns",
        "Which languages do you know?",
        "Are you a U.S. person?",
    ]
    assert [field["label"] for field in fields if field["kind"] == "file"] == [
        "Cover Letter",
        "Resume*",
        "Transcript*",
    ]
    assert not any(field["hidden"] for field in fields if field["kind"] == "file")
    dates = [field["label"] for field in fields if field["kind"] == "select-one"]
    assert dates == ["Start Date (month)", "Start Date (year)", "End Date (month)"]
    assert not any("Link to this job" in field["label"] for field in fields)


@pytest.mark.parametrize(
    ("asked", "shown", "gone"),
    [
        ("https://jobs.example/acme/jobs/5442210008", "https://jobs.example/acme?error=true", True),
        ("https://acme.example/en/postings/66981a77-8e79", "https://acme.example/", True),
        ("https://jobs.example/old/j/772CD136FF/", "https://jobs.example/new/?not_found=true", True),
        (
            "https://jobs.example/acme/jobs/5442210008/apply",
            "https://jobs.example/acme/jobs/5442210008",
            False,
        ),
        ("https://jobs.example/acme/5442210008", "https://jobs.example/apply/5442210008", False),
        ("https://jobs.example/acme/5442210008", "https://sign-in.example/", False),
        ("https://acme.example/careers/engineer", "https://acme.example/careers", False),
    ],
)
def test_a_link_that_leads_up_to_the_job_list_is_a_removed_posting(asked, shown, gone):
    assert form_scan.moved_on(asked, shown) is gone
