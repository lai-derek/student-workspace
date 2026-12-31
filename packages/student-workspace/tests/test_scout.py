"""The form scout against synthetic employer sites on 127.0.0.1, with a fake model."""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import test_ai_foundation as foundation
from scout_sites import site
from student_workspace import applications, form_map, scout
from student_workspace.state import WorkspaceStateError
from test_ai_foundation import client, post

root = foundation.root
wire = foundation.wire


@pytest.fixture
def employer():
    with site() as running:
        yield running


def start(root, url):
    api = client(root)
    app = post(api, "/api/applications", {"title": "Synthetic role", "link": url})
    return api, app["application_id"]


def run_scout(root, url, **hooks):
    _api, identifier = start(root, url)
    job = scout.ScoutJob(**hooks)
    return identifier, scout.scan_application(root, identifier, url, job)


def labels(result):
    return [row["label"] for row in result.rows]


def test_apply_link_in_the_same_tab_reaches_the_form(root, employer):
    identifier, result = run_scout(root, employer.url + "/listing-basic")
    assert labels(result)[:3] == ["Full name", "Email", "Resume"]
    mapped = result.form_map
    assert mapped["status"] == "complete" and len(mapped["steps"]) == 1
    assert mapped["steps"][0]["fields"][0]["required"] is True
    assert mapped["final_submit"]["label"] == "Submit application"
    assert [step["action"] for step in mapped["route"]] == ["open", "apply"]
    assert employer.posts() == []
    saved = applications.find_application(root, identifier)
    assert saved["posting"]["kind"] == "full" and "reliable lab software" in saved["posting"]["text"]
    assert saved["deadline"]["date"] == "2099-03-15" and saved["deadline"]["source"] == "stated"
    assert mapped["listing"]["pay"].startswith("$30") and mapped["listing"]["location"].startswith(
        "Springfield"
    )
    assert form_map.read(root, identifier)["map_id"] == mapped["map_id"]


def test_apply_that_opens_a_new_tab(root, employer):
    _identifier, result = run_scout(root, employer.url + "/listing-newtab")
    assert labels(result)[:2] == ["Full name", "Email"]
    assert [step["action"] for step in result.form_map["route"]] == ["open", "apply"]


def test_apply_that_opens_a_modal_and_ignores_the_pages_other_forms(root, employer):
    _identifier, result = run_scout(root, employer.url + "/listing-modal")
    assert labels(result) == ["Full name", "Email", "Why this role?"]
    assert result.form_map["final_submit"]["label"] == "Send application"
    assert employer.posts() == []


def test_form_inside_a_cross_origin_iframe(root, employer):
    _identifier, result = run_scout(root, employer.url + "/listing-iframe")
    assert labels(result)[:3] == ["Full name", "Email", "Resume"]
    assert result.rows[0]["frame"] > 1


def test_cookie_banner_is_rejected_not_accepted(root, employer):
    _identifier, result = run_scout(root, employer.url + "/listing-cookie")
    assert labels(result)[:2] == ["Full name", "Email"]
    choices = [path for _method, path, _body in employer.log if path.startswith("/ping")]
    assert choices == ["/ping?choice=reject"]


def test_apply_manually_is_chosen_over_apply_with_linkedin(root, employer):
    _identifier, result = run_scout(root, employer.url + "/listing-linkedin")
    assert labels(result)[:2] == ["Full name", "Email"]
    assert [step["action"] for step in result.form_map["route"]] == ["open", "choose_manual"]
    assert not any(path == "/linkedin" for _method, path, _body in employer.log)


def test_listing_without_a_form_or_apply_control_says_so(root, employer):
    with pytest.raises(Exception, match="couldn't find the application form"):
        run_scout(root, employer.url + "/listing-none")


def test_wizard_placeholders_advance_and_nothing_is_sent(root, employer):
    _identifier, result = run_scout(root, employer.url + "/wizard")
    mapped = result.form_map
    assert [len(step["fields"]) for step in mapped["steps"]] == [2, 3, 2]
    assert mapped["status"] == "complete" and mapped["saves_each_step"] is False
    assert [step["reached_by"]["action"] for step in mapped["steps"]] == ["open", "next", "next"]
    first, second, third = mapped["steps"]
    assert [(f["label"], f["required"]) for f in first["fields"]] == [("First name", True), ("Email", True)]
    by_label = {f["label"]: f for f in second["fields"]}
    assert by_label["Level"]["required"] and [o["label"] for o in by_label["Level"]["options"]] == [
        "Select",
        "Student",
        "Graduate",
    ]
    assert by_label["Schedule"]["required"] and by_label["Tell us about a project"]["max_length"] == 400
    assert not by_label["Tell us about a project"]["required"]
    assert [f["required"] for f in third["fields"]] == [True, False]
    assert mapped["final_submit"] == {"label": "Submit application", "step": 3}
    assert employer.posts() == []
    assert "Placeholder" not in json.dumps(mapped) and "example.invalid" not in json.dumps(mapped)
    assert [row["step"] for row in result.rows] == [1, 1, 2, 2, 2, 3, 3]
    assert len({row["identity"] for row in result.rows}) == len(result.rows)


def test_step_that_saves_its_data_is_blocked_and_recorded(root, employer):
    _identifier, result = run_scout(root, employer.url + "/saving-wizard")
    mapped = result.form_map
    assert mapped["saves_each_step"] is True and mapped["status"] == "partial"
    assert mapped["stopped"]["reason"] == "saves_each_step"
    assert [len(step["fields"]) for step in mapped["steps"]] == [2]
    assert employer.posts() == []
    assert "Placeholder" not in json.dumps(mapped)


def test_values_the_page_filled_in_never_leave_either(root, employer):
    # A signed-in account (or the site's autofill) put real details in the form: the scout typed
    # nothing, yet the step's request carries them, so it is stopped like a placeholder.
    from scout_sites import WIZARD

    page = (
        WIZARD.replace("SAVES", "true")
        .replace("'/save-step'", "'/api/candidates'")
        .replace('<input id="first" required>', '<input id="first" required value="Sample Applicant">')
        .replace(
            '<input id="email" type="email" required>',
            '<input id="email" type="email" required value="sample@example.invalid">',
        )
    )
    employer.state.pages["/prefilled-wizard"] = page.encode()
    _identifier, result = run_scout(root, employer.url + "/prefilled-wizard")
    assert result.form_map["stopped"]["reason"] == "saves_each_step"
    assert employer.posts() == []


def test_a_step_request_holding_only_choices_the_scout_made_is_stopped(root, employer):
    # No typed value, no write word, and a fetch rather than a form post: only the select the
    # scout chose and the radio it checked. It is still the student's form data, so it never leaves.
    page = """<!doctype html><title>Apply</title><div id="app"></div><script>
    document.querySelector('#app').innerHTML = `<p>Step 1 of 2</p>
      <label>Level * <select id="level" name="q_level" required><option value="">Select</option>
        <option value="grad">Graduate</option></select></label>
      <fieldset><legend>Schedule *</legend>
        <label>Night <input type="radio" name="q_when" value="night"></label>
      </fieldset><button id="go">Next</button>`;
    document.querySelector('#go').onclick = () => fetch('/api/progress', {method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({q_level: document.querySelector('#level').value,
        q_when: document.querySelector('input[name=q_when]:checked')?.value})
    }).then(r => { if (r.ok) document.querySelector('#app').innerHTML = '<p>Step 2 of 2</p>' +
      '<label>Notes <input name="notes"></label><label>Code <input name="code"></label>' +
      '<label>Extra <input name="extra"></label>'; });
    </script>"""
    employer.state.pages["/choices"] = page.encode()
    _identifier, result = run_scout(root, employer.url + "/choices")
    assert result.form_map["saves_each_step"] is True
    assert result.form_map["stopped"]["reason"] == "saves_each_step"
    assert employer.posts() == []


def test_a_short_choice_of_a_custom_list_and_a_closing_page_s_draft_never_leave(root, employer):
    # The list keeps its choice in a text box, too short to recognise by itself. The page also sends
    # a draft as it closes, which the browser would do without asking the boundary.
    page = """<!doctype html><title>Apply</title><p>Step 1 of 2</p>
    <label>Full name * <input id="who" name="who" required></label>
    <label>Authorized *
      <input id="q_auth" name="q_auth" role="combobox" aria-controls="list" required></label>
    <div role="listbox" id="list" style="width:300px"><div role="option">Yes</div></div>
    <button id="go">Next</button><script>
    document.querySelector('[role=option]').onclick = () => document.querySelector('#q_auth').value = 'Yes';
    document.querySelector('#go').onclick = () => fetch('/api/progress', {method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({q_auth: document.querySelector('#q_auth').value})}).catch(() => 0);
    addEventListener('pagehide', () => navigator.sendBeacon('/draft', document.querySelector('#who').value));
    </script>"""
    employer.state.pages["/custom"] = page.encode()
    _identifier, result = run_scout(root, employer.url + "/custom")
    assert result.form_map["saves_each_step"] is True
    assert employer.posts() == []


def starting_resume():
    import hashlib

    import typst

    data = typst.compile(b"Sample Applicant, synthetic sensor rig")
    return scout.Resume("resume.pdf", data, hashlib.sha256(data).hexdigest())


def test_ashby_style_application_tab_with_autofill_and_required_marks(root, employer):
    """An overview tab with the description and, far below, Apply; the Application tab is the same page."""
    pdf = starting_resume()
    _identifier, result = run_scout(
        root,
        employer.url + "/ashby/acme/1234",
        resume=lambda: pdf,
        links={"linkedin": "https://www.linkedin.com/in/sample"},
    )
    mapped = result.form_map
    assert [step["action"] for step in mapped["route"]] == ["open", "apply"]
    assert mapped["form_url"].endswith("/ashby/acme/1234/application")
    fields = {row["label"]: row for row in result.rows}
    assert {name: fields[name]["required"] for name in fields} == {
        "Name": True,
        "Email": True,
        "Location": True,
        "LinkedIn Profile": True,
        "Resume": True,
        "Are you authorized to work here?": True,
        "Anything else?": False,
    }
    assert fields["Location"]["role"] == "combobox"
    assert mapped["autofill"] == {"offered": True, "uploaded": True, "fields": ["Name", "Email"]}
    assert mapped["final_submit"]["label"] == "Submit Application"
    # The résumé PDF was the only thing sent; the site's autofill answer is never saved in the map.
    assert [path for path, _body in employer.posts()] == ["/parse"]
    assert "Sample Applicant" not in json.dumps(mapped)
    assert "sample@example.invalid" not in json.dumps(mapped)
    assert mapped["listing"]["pay"].startswith("$30")


def test_single_page_site_with_post_reads_and_labels_that_do_not_point_at_their_controls(root, employer):
    """The form appears only after read-only POSTs succeed; labels, questions and required marks are
    read from the field containers, and captcha plumbing is not a field."""
    _identifier, result = run_scout(root, employer.url + "/spa/acme/1234")
    mapped = result.form_map
    assert mapped["form_url"].endswith("/spa/acme/1234/application")
    question = "Are you legally authorized to work in the country where you are applying?"
    visa = "Will you now or in the future require sponsorship for employment visa status?"
    shown = [row for row in result.rows if not row["hidden"]]
    assert [row["label"] for row in shown] == [
        "Name",
        "Email",
        "Location",
        question,
        visa,
        "LinkedIn Profile",
        "Resume",
        "Anything else?",
    ]
    assert [(row["label"], row["required"]) for row in shown] == [
        (row["label"], row["label"] != "Anything else?") for row in shown
    ]
    by_label = {row["label"]: row for row in shown}
    assert by_label["Location"]["role"] == "combobox"
    for text in (question, visa):
        assert by_label[text]["kind"] == "radio" and by_label[text]["question"] == text
        assert [option["label"] for option in by_label[text]["options"]] == ["Yes", "No"]
    # Captcha plumbing is no field at all; the page's other hidden input stays a protected, hidden row.
    assert [row["name"] for row in result.rows if row["hidden"]] == ["source"]
    assert "recaptcha" not in json.dumps(mapped) and "synthetic-token" not in json.dumps(mapped)
    assert mapped["final_submit"]["label"] == "Submit Application"
    # Only the site's own reads left the browser: no form data, nothing that names a write.
    paths = [path for path, _body in employer.posts()]
    assert paths and {path.split("?")[0] for path in paths} == {"/api/non-user-graphql"}
    assert {path.split("op=")[1] for path in paths} <= {
        "ApiJobPosting",
        "ApiOrganizationFromHostedJobsPageName",
    }


def test_autofill_is_only_offered_when_there_is_no_starting_resume(root, employer):
    _identifier, result = run_scout(root, employer.url + "/ashby/acme/1234")
    assert result.form_map["autofill"] == {"offered": True, "uploaded": False, "fields": []}
    assert employer.posts() == []


def test_sign_in_wall_pauses_with_the_browser_open_and_continue_resumes(root, employer):
    url = employer.url + "/listing-login"
    _api, identifier = start(root, url)
    notes = []
    with pytest.raises(scout.ScoutPaused) as paused:
        scout.scan_application(root, identifier, url, scout.ScoutJob(progress=notes.append))
    assert paused.value.reason == "needs_sign_in" and str(paused.value) == "Needs you to sign in"
    assert "Needs you to sign in" in notes and "Opening the application" in notes
    employer.state.signed_in = True  # The student signs in, in the open browser window.
    result = scout.scan_application(root, identifier, url, scout.ScoutJob(progress=notes.append))
    assert labels(result)[:2] == ["Full name", "Email"]
    assert "Continuing" in notes
    assert employer.posts() == [] and result.form_map["status"] == "complete"


def test_sign_in_requests_finish_before_continue_while_submission_stays_blocked(root, employer):
    url = employer.url + "/login"
    employer.state.pages["/login"] = b"""<h1>Sign in</h1><input type="password">
        <script>
        async function signIn() {
          if (!(await (await fetch('/whoami')).json()).in) return setTimeout(signIn, 100);
          await fetch('/submit', {method:'POST', body:'blocked'}).catch(() => {});
          const response = await fetch('/api/login', {method:'POST', body:'synthetic'});
          if (response.ok) location = '/form-basic';
        }
        signIn();
        </script>"""
    _api, identifier = start(root, url)
    with pytest.raises(scout.ScoutPaused) as paused:
        scout.scan_application(root, identifier, url, scout.ScoutJob())
    assert paused.value.reason == "needs_sign_in"
    employer.state.signed_in = True
    deadline = time.monotonic() + 5
    while not any(path == "/form-basic" for _, path, _ in employer.log):
        assert time.monotonic() < deadline, "the sign-in page stalled while the scout was paused"
        time.sleep(0.05)
    assert [path for method, path, _ in employer.log if method == "POST"] == ["/api/login"]
    result = scout.scan_application(root, identifier, url, scout.ScoutJob())
    assert labels(result)[:2] == ["Full name", "Email"]


def test_an_email_and_terms_page_before_the_form_is_left_to_the_student(root, employer):
    with pytest.raises(scout.ScoutPaused) as paused:
        run_scout(root, employer.url + "/listing-email-first")
    assert paused.value.reason == "needs_sign_in" and employer.posts() == []


def test_a_listing_its_own_scripts_draw_late_is_waited_for(root, employer):
    _identifier, result = run_scout(root, employer.url + "/listing-late")
    assert labels(result)[:2] == ["Full name", "Email"]


def test_a_bot_check_that_replaces_the_form_is_left_to_the_student(root, employer):
    with pytest.raises(scout.ScoutPaused) as paused:
        run_scout(root, employer.url + "/listing-checked")
    assert paused.value.reason == "human_check"


def test_a_page_with_only_hidden_fields_is_not_a_form(root, employer):
    with pytest.raises(Exception, match="couldn't find the application form"):
        run_scout(root, employer.url + "/hidden-only")


def reader(*answers):
    """A fake model that reads one page after another; each answer names things by their visible text.
    After the last one, a page with fields is the application and its own names say the rest."""
    left, seen = list(answers), []

    def ask(instructions, name, output, content):
        page = json.loads(content[0]["text"])
        seen.append({"name": name, "page": page, "kinds": [item["type"] for item in content]})
        said = left.pop(0) if left else {"page": "application" if page["fields"] else "before"}
        fields = {row["label"]: row["id"] for row in page["fields"]}
        controls = {row["name"]: row["ref"] for row in page["controls"]}
        return {
            "page": said["page"],
            "leave_out": [fields[label] for label in said.get("leave_out", [])],
            "fills_from_resume": fields.get(said.get("fills_from_resume")),
            "open": [controls[label] for label in said.get("open", [])],
            "next": controls.get(said.get("next")),
            "submit": controls.get(said.get("submit")),
        }

    ask.seen = seen
    return ask


def test_the_model_opens_an_application_no_rule_would_recognise(root, employer):
    ask = reader({"page": "before", "open": ["Join the team"]})
    _identifier, result = run_scout(root, employer.url + "/listing-icon", ask=ask)
    assert labels(result)[:2] == ["Full name", "Email"]
    assert [call["name"] for call in ask.seen] == ["scout_page"] * 2
    assert all(call["kinds"] == ["input_text"] for call in ask.seen)
    assert result.form_map["model_calls"] == 2


def test_a_picture_is_the_second_look_and_the_call_cap_pauses_then_continues(root, employer, monkeypatch):
    monkeypatch.setattr(scout, "CALL_LIMIT", 1)
    url = employer.url + "/listing-icon"
    _api, identifier = start(root, url)
    ask = reader({"page": "other"}, {"page": "before", "open": ["Join the team"]})
    for calls in (1, 2):
        with pytest.raises(scout.ScoutPaused) as paused:
            scout.scan_application(root, identifier, url, scout.ScoutJob(ask=ask))
        assert paused.value.reason == "call_limit" and len(ask.seen) == calls
    result = scout.scan_application(root, identifier, url, scout.ScoutJob(ask=ask))
    assert labels(result)[:2] == ["Full name", "Email"] and result.form_map["model_calls"] == 3
    assert [call["kinds"] for call in ask.seen[:2]] == [["input_text"], ["input_text", "input_image"]]


def test_model_trouble_leaves_the_scout_to_its_own_rules(root, employer):
    from student_workspace.agent.provider import ProviderError

    def broken(*args):
        raise ProviderError("down")

    with pytest.raises(Exception, match="couldn't find the application form"):
        run_scout(root, employer.url + "/listing-icon", ask=broken)


def test_the_model_can_never_have_a_submit_control_pressed(root, employer):
    ask = reader(*[{"page": "before", "open": ["Submit application"]}] * 2)
    with pytest.raises(Exception, match="couldn't find the application form"):
        run_scout(root, employer.url + "/listing-submit", ask=ask)
    assert len(ask.seen) == 2 and employer.posts() == []


def test_a_next_that_reads_as_a_submit_is_the_submit(root, employer):
    ask = reader({"page": "application", "next": "Submit application"})
    _identifier, result = run_scout(root, employer.url + "/form-basic", ask=ask)
    assert result.form_map["steps"][0]["next"] is None and employer.posts() == []
    assert result.form_map["final_submit"]["label"] == "Submit application"


def test_what_the_model_calls_the_submit_is_not_pressed_whatever_its_name(root, employer):
    ask = reader({"page": "application", "submit": "Next"})
    _identifier, result = run_scout(root, employer.url + "/wizard", ask=ask)
    assert len(result.form_map["steps"]) == 1 and result.form_map["final_submit"]["label"] == "Next"


def test_the_model_reads_every_step_without_page_text_once_placeholders_are_in(root, employer):
    ask = reader({"page": "application", "next": "Next"}, {"page": "application", "next": "Continue"})
    _identifier, result = run_scout(root, employer.url + "/wizard", ask=ask)
    assert [len(step["fields"]) for step in result.form_map["steps"]] == [2, 3, 2]
    assert result.form_map["final_submit"] == {"label": "Submit application", "step": 3}
    first, *later = [call["page"] for call in ask.seen]
    assert "Your details" in first["page"]["text"]
    assert len(later) == 2 and all(set(page["page"]) == {"address"} for page in later)
    assert not any("around" in field for page in later for field in page["fields"])
    assert "Placeholder" not in json.dumps(ask.seen) and employer.posts() == []


def test_form_that_keeps_all_its_pages_in_the_page_is_read_at_once(root, employer):
    _identifier, result = run_scout(root, employer.url + "/staged")
    mapped = result.form_map
    assert [[f["label"] for f in step["fields"]] for step in mapped["steps"]] == [
        ["Name", "Email"],
        ["Level", "Notes"],
    ]
    assert [step["reached_by"]["label"] for step in mapped["steps"]] == ["", "Next"]
    assert mapped["final_submit"]["label"] == "Submit application" and employer.posts() == []


@pytest.mark.parametrize(
    ("name", "in_form", "submit", "final"),
    [
        ("Submit application", True, True, True),
        ("Send application", False, False, True),
        ("Finish", True, False, True),
        ("Review and submit", False, False, True),
        ("Apply", True, True, True),
        ("Apply now", False, False, False),
        ("Apply for this job", False, False, False),
        ("Next", True, True, False),
        ("Continue to review", False, False, False),
        ("Save and continue", True, True, False),
    ],
)
def test_only_controls_that_end_a_form_are_final(name, in_form, submit, final):
    control = scout._Control(
        1, 0, name, "button", "", "", "", in_form, 0, False, False, submit, False, 0, 0, 9, 9
    )
    assert control.final is final


def test_the_scout_refuses_to_click_a_final_control(root, employer):
    control = scout._Control(
        1, 0, "Submit application", "button", "", "submit", "", True, 3, False, False, True, False, 0, 0, 9, 9
    )
    with pytest.raises(Exception, match="never clicks"):
        scout.Scout.click(None, control)


def test_a_busy_app_browser_falls_back_to_reading_the_saved_links_own_page(root, employer, monkeypatch):
    from student_workspace import form_browser

    def busy(playwright, folder):
        raise WorkspaceStateError("Chrome and Edge could not open the app's application browser.")

    monkeypatch.setattr(form_browser, "launch", busy)
    _identifier, result = run_scout(root, employer.url + "/form-basic")
    assert labels(result)[:2] == ["Full name", "Email"] and result.form_map == {}


def test_single_page_form_rows_are_the_scans_own_rows(root, employer):
    from student_workspace import form_scan

    url = employer.url + "/form-basic"
    _identifier, result = run_scout(root, url)
    classic, fee = form_scan.scan(url)
    assert result.rows == classic and result.fee == fee


def test_two_applications_are_read_one_after_the_other(root, employer):
    said: list[str] = []

    def read(title, page, **hooks):
        identifier = applications.start_application(root, title=title)["application_id"]
        return scout.scan_application(root, identifier, employer.url + page, scout.ScoutJob(**hooks))

    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(read, "First role", "/wizard")
        while not scout._HANDLES and not first.done():
            time.sleep(0.01)
        second = pool.submit(read, "Second role", "/listing-modal", progress=said.append)
        assert len(first.result(60).form_map["steps"]) == 3
        assert labels(second.result(60)) == ["Full name", "Email", "Why this role?"]
    assert "Waiting for another form to be read" in said and not scout._HANDLES


def test_a_scan_closed_before_it_began_does_not_break_the_next_one(root, employer):
    identifier = applications.start_application(root, title="Synthetic role")["application_id"]
    url = employer.url + "/listing-modal"
    unstarted = scout._Handle(root.resolve(), identifier, url, scout.ScoutJob())
    scout._HANDLES[root.resolve()] = unstarted
    assert labels(scout.scan_application(root, identifier, url, scout.ScoutJob()))[0] == "Full name"
    unstarted.thread.start()
    assert unstarted.events.get(timeout=5) == ("stopped", None)


MATCH = "See how well you match"


def test_an_upload_that_only_compares_a_resume_is_not_the_application(root, employer):
    ask = reader({"page": "before", "open": ["Apply now"]})
    _identifier, result = run_scout(root, employer.url + "/listing-match", ask=ask)
    assert labels(result)[:3] == ["Full name", "Email", "Resume"]


def test_nor_when_apply_leads_nowhere(root, employer):
    ask = reader(*[{"page": "before", "open": ["Apply now"]}] * 9)
    with pytest.raises(WorkspaceStateError, match="couldn't find the application form"):
        run_scout(root, employer.url + "/listing-lead", ask=ask)


def test_that_upload_is_not_part_of_a_form_that_opens_beside_it(root, employer):
    ask = reader(
        {"page": "before", "open": ["Apply to job"]},
        {"page": "application", "leave_out": [MATCH], "next": "Continue"},
    )
    _identifier, result = run_scout(root, employer.url + "/listing-bar", ask=ask)
    assert labels(result) == ["First name", "Last name", "Email"]
    # The button shows "Continue", whatever it tells a screen reader: there is more after it.
    assert result.form_map["steps"][0]["next"] == "Continue" and result.form_map["final_submit"] is None
    assert len(result.form_map["left_out"]) == 1
    assert form_map.route_of(result.form_map)["skip"] == result.form_map["left_out"]


def test_a_step_that_refuses_the_stand_ins_gets_made_up_values_that_fit(root, employer):
    employer.state.pages[
        "/picky"
    ] = b"""<title>Apply</title><div id="app"><label>Nickname (required) <input id="nick"></label>
      <label>ZIP code * <input id="zip"></label><button id="go">Next</button></div><script>
      go.onclick = () => { if (nick.value && /^[0-9]{5}$/.test(zip.value)) app.innerHTML =
        '<label>Why us? <textarea></textarea></label><label>Notes <input></label><button>Submit</button>'; };
      </script>"""
    judge = reader({"page": "application", "next": "Next"})
    asked = []

    def ask(instructions, name, output, content):
        if name == "scout_page":
            return judge(instructions, name, output, content)
        asked.append(json.loads(content[0]["text"]))
        return {"values": [{"id": row["id"], "value": "90001"} for row in asked[-1]["fields"][1:]]}

    _identifier, result = run_scout(root, employer.url + "/picky", ask=ask)
    assert [len(step["fields"]) for step in result.form_map["steps"]] == [2, 2]
    assert [row["label"] for row in asked[0]["fields"]] == ["Nickname (required)", "ZIP code *"]
    assert "90001" not in json.dumps(result.form_map) and employer.posts() == []


def test_a_list_that_opens_slowly_and_redraws_the_page_is_still_chosen_from(root, employer):
    employer.state.pages["/slow-list"] = b"""<title>Apply</title><div id="app"><label>Texts (required)
      <input id="ok" role="combobox" readonly></label><div id="list"></div>
      <label>Name (required) <input id="who"></label>
      <button id="go">Next</button></div><script>
      ok.onclick = () => setTimeout(() => { list.innerHTML =
        '<input><div role="option">--</div><div role="option">Yes</div>';
        list.lastChild.onclick = () => { ok.value = 'Yes'; list.innerHTML = '<input>'; }; }, 600);
      go.onclick = () => { if (ok.value === 'Yes' && who.value) app.innerHTML =
        '<label>Why us? <textarea></textarea></label><label>Notes <input></label><button>Submit</button>'; };
      </script>"""
    _identifier, result = run_scout(root, employer.url + "/slow-list")
    assert len(result.form_map["steps"]) == 2 and employer.posts() == []


def test_a_field_of_the_applications_own_form_is_never_left_out(root, employer):
    ask = reader({"page": "application", "leave_out": ["Email", "Why this role?"]})
    _identifier, result = run_scout(root, employer.url + "/form-basic", ask=ask)
    assert labels(result) == ["Full name", "Email", "Resume", "Why this role?"]


def test_a_page_that_draws_its_way_on_late_gets_a_second_look(root, employer):
    employer.state.pages[
        "/listing-slow"
    ] = b"""<title>Role</title><h1>Role</h1><label>Join <input></label><script>setTimeout(() => {
        document.body.innerHTML = '<a href="/form-basic">Come aboard</a>'; }, 2500);</script>"""
    ask = reader({"page": "other"}, {"page": "before", "open": ["Come aboard"]})
    _identifier, result = run_scout(root, employer.url + "/listing-slow", ask=ask)
    assert labels(result)[:2] == ["Full name", "Email"] and len(ask.seen) == 3


def test_a_button_inside_a_web_component_is_pressed(root, employer):
    employer.state.pages[
        "/listing-component"
    ] = b"""<title>Role</title><h1>Role</h1><fancy-button>Apply now</fancy-button><script>
        customElements.define('fancy-button', class extends HTMLElement { connectedCallback() {
          this.attachShadow({mode: 'open'}).innerHTML = '<button><slot></slot></button>';
          this.shadowRoot.firstChild.onclick = () => location = '/form-basic'; }});</script>"""
    _identifier, result = run_scout(root, employer.url + "/listing-component")
    assert labels(result)[:2] == ["Full name", "Email"]
    assert result.form_map["route"][-1]["label"] == "Apply now"


def test_closed_dialogs_are_not_pages_of_the_form(root, employer):
    dialog = "<div role='dialog' hidden><input type='file'><textarea></textarea></div>"
    page = (
        "<title>Apply</title><form><div><label>Full name <input></label><label>Email <input></label>"
        f"</div>{dialog}{dialog}<button type='button'>Next</button></form>"
    )
    employer.state.pages["/dialogs"] = page.encode()
    _identifier, result = run_scout(root, employer.url + "/dialogs")
    assert [row["label"] for row in result.rows if not row["hidden"]] == ["Full name", "Email"]
    assert not any(row["step"] for row in result.rows)


def test_a_job_that_is_gone_is_said_to_be_gone(root, employer):
    ask = reader(*[{"page": "gone", "open": ["Apply now"]}] * 2)
    with pytest.raises(WorkspaceStateError, match="no longer shows the job"):
        run_scout(root, employer.url + "/listing-basic", ask=ask)
    assert ask.seen[0]["page"]["page"]["looking_for"][0] == "Synthetic role"


def test_a_newsletter_beside_the_application_is_left_out_with_its_hidden_fields(root, employer):
    employer.state.pages["/form-news"] = (
        employer.state.pages["/form-basic"]
        + b"""<form action="/news"><input type="hidden" name="token" value="x">
        <label>Your e-mail for our newsletter <input name="news" required></label>
        <button>Join</button></form>"""
    )
    ask = reader({"page": "application", "leave_out": ["Your e-mail for our newsletter"]})
    _identifier, result = run_scout(root, employer.url + "/form-news", ask=ask)
    assert labels(result) == ["Full name", "Email", "Resume", "Why this role?"]
    assert len(result.form_map["left_out"]) == 2


def test_the_model_can_say_a_page_wants_a_sign_in_first(root, employer):
    url = employer.url + "/listing-icon"
    _api, identifier = start(root, url)
    ask = reader({"page": "sign_in"}, {"page": "before", "open": ["Join the team"]})
    with pytest.raises(scout.ScoutPaused) as paused:
        scout.scan_application(root, identifier, url, scout.ScoutJob(ask=ask))
    assert paused.value.reason == "needs_sign_in"
    result = scout.scan_application(root, identifier, url, scout.ScoutJob(ask=ask))
    assert labels(result)[:2] == ["Full name", "Email"]


def test_a_page_that_only_offers_an_account_needs_a_sign_in(root, employer):
    with pytest.raises(scout.ScoutPaused) as paused:
        run_scout(root, employer.url + "/listing-account")
    assert paused.value.reason == "needs_sign_in"


def test_a_frame_the_page_took_away_does_not_hide_the_form(monkeypatch, root, employer):
    from playwright.sync_api import Error, Frame

    original = Frame.evaluate

    def evaluate(self, expression, arg=None):
        if self.name == "advert" and expression is scout.form_scan.READ_FIELDS:
            raise Error("Frame.evaluate: Frame has been detached.")
        return original(self, expression, arg)

    monkeypatch.setattr(Frame, "evaluate", evaluate)
    _identifier, result = run_scout(root, employer.url + "/form-advert")
    assert labels(result)[:2] == ["Full name", "Email"]


HIDDEN_CHOICE = """<title>Apply</title><style>input[type=radio] { display: none }</style><div id="app">
  <label>Name (required) <input id="who"></label>
  <fieldset><legend>Do you need sponsorship? *</legend><label><i>( )</i>
    <input type="radio" name="visa" id="yes" LOCKED>Yes</label></fieldset>
  <button id="go">Next</button></div><script>
  go.onclick = () => { if (yes.checked) app.innerHTML =
    '<label>Why us? <textarea></textarea></label><label>Notes <input></label><button>Submit</button>';
    else who.parentElement.hidden = true; };
  </script>"""


def test_a_choice_the_site_hides_behind_its_own_drawing_is_made(root, employer):
    employer.state.pages["/drawn"] = HIDDEN_CHOICE.replace("LOCKED", "").encode()
    _identifier, result = run_scout(root, employer.url + "/drawn")
    assert [len(step["fields"]) for step in result.form_map["steps"]] == [2, 2]


def test_a_step_that_shows_only_what_is_still_missing_is_not_a_new_step(root, employer):
    never = 'onclick="return false"'  # Nothing the scout does answers it.
    employer.state.pages["/missing"] = HIDDEN_CHOICE.replace("LOCKED", never).encode()
    _identifier, result = run_scout(root, employer.url + "/missing")
    assert labels(result) == ["Name", "Do you need sponsorship?"]
    assert result.form_map["stopped"]["reason"] == "could_not_advance"
