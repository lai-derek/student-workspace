"""'Select all that apply' questions keep the employer's own checkboxes (5.5).

A synthetic form with two checkbox groups, a single-select dropdown and a select-all-that-apply
group with an "Other" text box. The Linux tests give the scan's Python half the rows the page
script reads from that form (`READ_FIELDS`), so they run without a browser; the browser tests at
the end open the same form in Chrome or Edge like the other form tests.
"""

from __future__ import annotations

from copy import deepcopy

import pytest

import test_ai_foundation as foundation
import test_form_submission
from conftest import mock_form
from student_workspace import applications, drafting, form_fill, form_map, form_scan, readiness
from student_workspace.workspace import initialize_workspace
from test_ai_foundation import client, post

root = foundation.root
browser = test_form_submission.browser

URL = "https://jobs.example/apply"
FORM_HTML = b"""<!doctype html>
<body>
<form action="/receipt" method="post">
  <label>Full name <input name="full_name"></label>
  <fieldset><legend>Which teams interest you?</legend>
    <label><input type="checkbox" name="teams" value="analog" aria-required="true"> Analog design</label>
    <label><input type="checkbox" name="teams" value="dsp" aria-required="true"> Audio DSP</label>
    <label><input type="checkbox" name="teams" value="tools" aria-required="true"> Test tools</label>
  </fieldset>
  <label>Preferred start term <select name="term"><option value="">Choose</option>
    <option value="summer">Summer 2027</option><option value="fall">Fall 2027</option></select></label>
  <fieldset><legend>Which tools have you used? Select all that apply.</legend>
    <label><input type="checkbox" name="tools" value="spice"> SPICE</label>
    <label><input type="checkbox" name="tools" value="kicad"> KiCad</label>
    <label><input type="checkbox" name="tools" value="matlab"> MATLAB</label>
    <label><input type="checkbox" name="tools" value="other"> Other</label>
    <label>Other tools <input type="text" name="tools_other"></label>
  </fieldset>
  <label><input type="checkbox" name="updates"> Send me job updates</label>
  <button type="submit">Submit application</button>
</form>
</body>"""
TEAMS = "Which teams interest you?"
TOOLS = "Which tools have you used? Select all that apply."


def js_row(slot, kind, label, name, **extra):
    """One control as the page script reads it from FORM_HTML."""
    row = {
        "slot": slot,
        "dom_id": "",
        "submit_name": name,
        "stable": "",
        "label": label,
        "question": label,
        "legacy_label": label,
        "description": "",
        "name": name,
        "hint": "",
        "kind": kind,
        "role": "",
        "required": False,
        "disabled": False,
        "hidden": False,
        "offscreen": False,
        "multiple": False,
        "max_length": None,
        "max_words": None,
        "max_bytes": None,
        "accept": "",
        "step": None,
        "options": [],
        "group_label": "",
        "legacy_group_label": "",
        "scope": "page",
        "action": URL.rsplit("/", 1)[0] + "/receipt",
        "method": "post",
        "enctype": "application/x-www-form-urlencoded",
        "form": 0,
        "current": "",
    }
    if kind == "checkbox":
        row.update(current=False, option=extra.pop("value", "on"))
    row.update(extra)
    return row


def form_rows(*, tools=("SPICE", "KiCad", "MATLAB", "Other")):
    def box(slot, label, name, legend, value, **extra):
        return js_row(
            slot, "checkbox", label, name, group_label=legend, legacy_group_label=legend, value=value, **extra
        )

    values = {"SPICE": "spice", "KiCad": "kicad", "MATLAB": "matlab", "Other": "other", "Verilog": "verilog"}
    rows = [js_row(0, "text", "Full name", "full_name")]
    for slot, (label, value) in enumerate(
        [("Analog design", "analog"), ("Audio DSP", "dsp"), ("Test tools", "tools")], start=1
    ):
        rows.append(box(slot, label, "teams", TEAMS, value, required=True))
    rows.append(
        js_row(
            4,
            "select-one",
            "Preferred start term",
            "term",
            options=[
                {"value": "", "label": "Choose", "disabled": False},
                {"value": "summer", "label": "Summer 2027", "disabled": False},
                {"value": "fall", "label": "Fall 2027", "disabled": False},
            ],
        )
    )
    slot = 5
    for label in tools:
        rows.append(box(slot, label, "tools", TOOLS, values[label]))
        slot += 1
    rows.append(
        js_row(slot, "text", "Other tools", "tools_other", group_label=TOOLS, legacy_group_label=TOOLS)
    )
    rows.append(js_row(slot + 1, "checkbox", "Send me job updates", "updates", value="on"))
    return rows


class FakeFrame:
    """The page script's answers for one frame, without a browser."""

    def __init__(self, rows):
        self.rows = rows

    def evaluate(self, script, *args):
        if script == form_scan.READ_FIELDS:
            return deepcopy(self.rows)
        return False  # the fee check: this form mentions no fee


class FakePage:
    def __init__(self, rows):
        self.url = URL
        self.main_frame = FakeFrame(rows)
        self.frames = [self.main_frame]


def scan(rows=None, *, live=False):
    fields, fee = form_scan._extract(FakePage(rows or form_rows()), URL, live=live)
    assert not fee
    return fields


def by_name(fields):
    found = {}
    for row in fields:
        found.setdefault(row["name"], []).append(row)
    return found


def test_the_scan_records_each_groups_exact_labels_order_and_many_choices():
    fields = by_name(scan())
    teams, tools = fields["teams"], fields["tools"]
    assert [row["group"]["options"] for row in teams] == [["Analog design", "Audio DSP", "Test tools"]] * 3
    assert [row["group"]["position"] for row in teams] == [0, 1, 2]
    assert {row["group"]["question"] for row in teams} == {TEAMS}
    assert all(row["group"]["multiple"] for row in teams + tools)
    assert tools[0]["group"]["options"] == ["SPICE", "KiCad", "MATLAB", "Other"]
    assert len({row["group"]["key"] for row in teams}) == 1
    assert teams[0]["group"]["key"] != tools[0]["group"]["key"]
    # Each box is still its own control with its own option, filled and checked on the page.
    assert [row["option"] for row in tools] == ["spice", "kicad", "matlab", "other"]
    assert teams[1]["label"] == f"{TEAMS}: Audio DSP" and teams[1]["choice"] == "Audio DSP"
    # The Other text box belongs to its group; the dropdown and the lone checkbox are no group.
    assert fields["tools_other"][0]["group_other"] == tools[0]["group"]["key"]
    (term,) = fields["term"]
    assert "group" not in term and [o["label"] for o in term["options"]][1:] == ["Summer 2027", "Fall 2027"]
    assert "group" not in fields["updates"][0] and "group_other" not in fields["full_name"][0]


def test_the_form_map_shows_one_question_with_the_forms_own_choices():
    form = form_map.new_map("app_synthetic", URL)
    form["steps"] = [{"index": 1, "title": None, "url": URL, "reached_by": None, "fields": scan()}]
    shown = form_map.view(form)["map"]["steps"][0]["fields"]
    groups = [row for row in shown if row["type"] == "checkbox_group"]
    assert [(row["label"], row["options"], row["multiple"]) for row in groups] == [
        (TEAMS, ["Analog design", "Audio DSP", "Test tools"], True),
        (TOOLS, ["SPICE", "KiCad", "MATLAB", "Other"], True),
    ]
    assert groups[0]["required"] and not groups[1]["required"]
    assert [row["label"] for row in shown if row["type"] != "checkbox_group"] == [
        "Full name",
        "Preferred start term",
        "Other tools",
        "Send me job updates",
    ]
    # Two steps never share a group, even with the same question.
    form["steps"].append({**form["steps"][0], "index": 2})
    keys = {row["group"]["key"] for row in form_map.rows(form) if row.get("group")}
    assert len(keys) == 4


@pytest.fixture
def scanned(tmp_path):
    workspace = tmp_path / "workspace"
    initialize_workspace(workspace)
    record = applications.start_application(workspace, title="Synthetic analog role", link=URL)
    identifier = record["application_id"]
    view = drafting.snapshot(workspace, identifier, URL, lambda: (scan(), False))
    return workspace, identifier, view


def ids(view, name):
    return [row["id"] for row in view["package"]["fields"] if row["name"] == name]


def test_the_package_keeps_the_group_and_needs_one_choice_for_a_required_group(scanned):
    root, identifier, view = scanned
    fields = view["package"]["fields"]
    teams = [row for row in fields if row["name"] == "teams"]
    # The group's key and signature are hashes: text cleaning never rewrites them.
    assert {row["group"]["key"] for row in teams} == {by_name(scan())["teams"][0]["group"]["key"]}
    result = readiness.compute(root, identifier, job={})
    assert result["editors"][teams[0]["id"]] == "checkbox_group"
    group_issues = [row for row in result["issues"] if "teams interest you" in row["message"]]
    assert len(group_issues) == 1 and group_issues[0]["severity"] == "blocking"  # one question, not three

    # Checking nothing is no answer to a required group; checking one box settles it.
    answers = {field_id: "Leave unchecked" for field_id in ids(view, "teams")}
    view = drafting.edit(root, identifier, view["hash"], answers, [])
    assert any(
        "teams interest you" in row["message"]
        for row in readiness.compute(root, identifier, job={})["issues"]
    )
    view = drafting.edit(root, identifier, view["hash"], {ids(view, "teams")[1]: "Check"}, [])
    assert not any(
        "teams interest you" in row["message"]
        for row in readiness.compute(root, identifier, job={})["issues"]
    )
    assert drafting.unresolved(view["package"]) == []


def test_filling_checks_exactly_the_chosen_boxes():
    fields = by_name(scan())
    chosen = {"SPICE": "Check", "KiCad": "Leave unchecked", "MATLAB": "Leave unchecked", "Other": "Check"}
    desired = {row["choice"]: form_fill._answer(row, row, chosen[row["choice"]]) for row in fields["tools"]}
    assert desired == {"SPICE": True, "KiCad": False, "MATLAB": False, "Other": True}
    # What the page then shows is compared box by box: an extra or a missing check is a difference.
    assert form_fill._equivalent(desired["KiCad"], False) and not form_fill._equivalent(
        desired["SPICE"], False
    )
    active = {row["identity"]: {**row, "id": row["identity"]} for row in fields["teams"]}
    unchecked = {row["identity"]: "Leave unchecked" for row in fields["teams"]}
    assert form_fill.unchosen_groups(active, unchecked) == [TEAMS]
    assert form_fill.unchosen_groups(active, {**unchecked, fields["teams"][0]["identity"]: "Check"}) == []
    assert form_fill.unchosen_groups(active, {key: drafting.STUDENT for key in unchecked}) == []


def test_changed_live_choices_flag_link_changed_until_the_form_is_scanned_again(scanned):
    root, identifier, view = scanned
    package = {row["identity"]: row for row in view["package"]["fields"]}
    same = {row["identity"]: row for row in scan(live=True)}
    assert form_fill.option_changes(package, same) == []
    for tools in (("SPICE", "KiCad", "MATLAB", "Verilog", "Other"), ("KiCad", "SPICE", "MATLAB", "Other")):
        live = {row["identity"]: row for row in scan(form_rows(tools=tools), live=True)}
        (changed,) = form_fill.option_changes(package, live)
        assert changed["question"] == TOOLS and changed["after"] == list(tools)
    drafting.record_live_options(root, identifier, view["hash"], [changed])
    result = readiness.compute(root, identifier, job={})
    (issue,) = [row for row in result["issues"] if row["key"] == "link_changed"]
    assert issue["severity"] == "blocking" and TOOLS in issue["message"] and issue["action"] == "rescan"
    # A new scan makes a new package: the note no longer applies.
    drafting.snapshot(root, identifier, URL, lambda: (scan(form_rows(tools=tools)), False))
    assert "link_changed" not in [row["key"] for row in readiness.compute(root, identifier, job={})["issues"]]


# ----- the same form in a real browser (Chrome or Edge, as the other form tests) -----


def confirmed_package(api, site):
    url = site.url + "/apply"
    app = post(api, "/api/applications", {"title": "Synthetic role", "link": url})
    base = f"/api/applications/{app['application_id']}/drafting"
    scanned = post(api, base + "/scan", {"url": url})
    fields = scanned["package"]["fields"]
    tools = [row for row in fields if row["name"] == "tools"]
    assert [row["group"]["options"] for row in tools][0] == ["SPICE", "KiCad", "MATLAB", "Other"]
    answers = {}
    for row in fields:
        if row["name"] == "teams":
            answers[row["id"]] = "Check" if row["choice"] == "Audio DSP" else "Leave unchecked"
        elif row["name"] == "tools":
            answers[row["id"]] = "Check" if row["choice"] in {"SPICE", "Other"} else "Leave unchecked"
        elif row["name"] == "tools_other":
            assert row["group_other"] == tools[0]["group"]["key"]
            answers[row["id"]] = "LTspice"
        elif row["name"] == "term":
            answers[row["id"]] = "fall"
    edited = post(api, base + "/edit", {"binding": scanned["hash"], "answers": answers})
    return base, post(api, base + "/confirm", {"binding": edited["hash"]})["hash"]


@pytest.mark.parametrize("browser", ["chrome"], indirect=True)
def test_the_browser_checks_exactly_the_chosen_boxes_and_verifies_them(root, browser):
    switch, _, _ = browser
    api = client(root)
    with mock_form(FORM_HTML) as site:
        base, binding = confirmed_package(api, site)
        assert post(api, base + "/browser/start", {"binding": binding})["state"] == "manual_submit"
        switch.change = """() => {
            const boxes = document.querySelectorAll('input[type=checkbox]:checked');
            const checked = Array.from(boxes, el => el.value);
            if (checked.join() !== 'dsp,spice,other') throw new Error('Checked ' + checked.join());
            if (document.querySelector('[name=tools_other]').value !== 'LTspice') throw new Error('Other');
        }"""
        assert post(api, base + "/browser/recheck", {"binding": binding})["state"] == "manual_submit"
        assert switch.change is None and site.posts == []


@pytest.mark.parametrize("browser", ["chrome"], indirect=True)
def test_the_browser_stops_when_the_live_choices_change_and_readiness_asks_to_scan(root, browser):
    switch, _, _ = browser
    api = client(root)
    with mock_form(FORM_HTML) as site:
        base, binding = confirmed_package(api, site)
        # The employer adds a choice before the app compares the live form with the package. (Once
        # the app has handed the form to the student, a recheck doesn't read the page again.)
        switch.change = """() => {
            const label = document.createElement('label');
            label.innerHTML = '<input type="checkbox" name="tools" value="verilog"> Verilog';
            document.querySelector('[name=tools_other]').closest('label').before(label);
        }"""
        outcome = post(api, base + "/browser/start", {"binding": binding})
        assert outcome["state"] == "blocked", outcome
        assert switch.change is None
        assert any(row["detail"] == "The choices of this question changed." for row in outcome["differences"])
        readiness_view = api.get(base + "/readiness").json()
        assert "link_changed" in [row["key"] for row in readiness_view["issues"]]
        assert site.posts == []
