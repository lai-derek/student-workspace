"""Saving found roles and companies with a project idea (D4), synthetic data only."""

import json
from datetime import date

import pytest
from student_workspace.applications import list_applications
from student_workspace.state import atomic_json as real_atomic_json

from opportunity_discovery import finder, ideas, outreach
from opportunity_discovery.finder import Filters, SearchRequest
from tests.section import Section
from tests.test_finder import corpus
from tests.test_review import make_workspace

IDEA = {
    "project_id": "ent_osc",
    "project_title": "Synthetic oscillator board",
    "skill": "Power supply design",
    "experiment": "Add a regulated supply to the oscillator and compare frequency drift under three loads.",
    "deliverable": "A drift table and a short write-up",
    "validation": "Measure drift with a frequency counter at each load.",
    "notes": "",
    "origin": "manual",
}
FILTERS = Filters(location="Los Angeles", interests=["analog", "oscillator"], kinds=["role", "company"])


@pytest.fixture
def app(tmp_path):
    root = make_workspace(tmp_path)
    run = finder.run_local(root, SearchRequest(filters=FILTERS), corpus=corpus())
    return root, Section(root), run


def result_id(run, employer):
    return next(result["id"] for result in run["results"] if result["employer"] == employer)


def board_items(root):
    path = root / ".student-workspace/board.json"
    return json.loads(path.read_text("utf-8"))["opportunities"] if path.exists() else {}


def test_role_save_joins_opportunities_once_and_survives_restart(app):
    root, section, run = app
    role = result_id(run, "Example Circuits")
    body = {"run_id": run["id"], "result_id": role, "idea": IDEA}
    first = section.post("/finder/saved", body)
    again = section.post("/finder/saved", body)  # a double click
    assert first["status"] == "saved" and again["status"] == "unchanged"
    board = board_items(root)
    assert list(board) == [first["item"]["links"]["board_id"]]
    added = board[first["item"]["links"]["board_id"]]["added"]
    assert added["method"] == "search" and added["link"] == "https://board.example.invalid/jobs/101"
    assert first["item"]["label"] == "Plan, not experience"
    reopened = Section(root).get(f"/finder/saved/{role}")
    assert reopened["idea"]["experiment"].startswith("Add a regulated supply")
    assert reopened["target"]["source_url"] == "https://board.example.invalid/jobs/101"
    assert list_applications(root)["applications"] == []


def test_company_save_dedupes_keeps_existing_records_and_links_new_vacancies(app):
    root, section, run = app
    existing = outreach.create_company(
        root,
        outreach.CompanyDetails(name="Example Circuits", website="https://careers.example-circuits.invalid/"),
    )
    outreach.update_contact(
        root, existing.id, outreach.ContactFields(name="Sam Example", source="Synthetic fair")
    )
    outreach.record_message(
        root,
        existing.id,
        outreach.MessageInput(
            contact_id=outreach.load(root).company(existing.id).contacts[0].id,
            on=date(2026, 12, 1),
            direction="sent",
            text="Synthetic note",
        ),
    )
    before = outreach.load(root).company(existing.id).model_dump(mode="json")
    saved = section.post(
        "/finder/saved", {"run_id": run["id"], "result_id": result_id(run, "Example Circuits")}
    )
    company = outreach.load(root).company(existing.id)
    # The vacancy is linked to the prospect; contacts, notes and history stay as they were.
    assert saved["item"]["links"]["outreach_id"] == str(existing.id)
    assert [link.id for link in company.links] == [saved["item"]["links"]["board_id"]]
    after = company.model_dump(mode="json")
    assert after["contacts"] == before["contacts"] and after["history"] == before["history"]
    prospect = result_id(run, "Quiet Oscillator Works")
    first = section.post("/finder/saved", {"run_id": run["id"], "result_id": prospect, "idea": IDEA})
    section.post("/finder/saved", {"run_id": run["id"], "result_id": prospect, "idea": IDEA})
    names = [company.name for company in outreach.load(root).companies]
    assert names == ["Example Circuits", "Quiet Oscillator Works"]
    assert first["item"]["created"] == {"outreach": True}


def test_edit_is_revision_checked_and_undo_removes_only_untouched_records(app):
    root, section, run = app
    prospect = result_id(run, "Quiet Oscillator Works")
    saved = section.post("/finder/saved", {"run_id": run["id"], "result_id": prospect})["item"]
    assert saved["idea"]["origin"] == "none"
    edited = section.post(f"/finder/saved/{prospect}/idea", {"idea": IDEA, "expect_revision": 1})
    assert edited["revision"] == 2
    # An edit from the older view can't replace the newer one.
    section.post(
        f"/finder/saved/{prospect}/idea", {"idea": {**IDEA, "notes": "old"}, "expect_revision": 1}, 409
    )
    assert ideas.item(root, prospect)["idea"]["notes"] == ""
    section.post(f"/finder/saved/{prospect}/undo", {"revision": 1}, 409)
    undone = section.post(f"/finder/saved/{prospect}/undo", {"revision": 2})
    assert undone["status"] == "undone" and outreach.load(root).companies == []
    # Once the student works on the prospect, undo keeps it.
    saved = section.post("/finder/saved", {"run_id": run["id"], "result_id": prospect})["item"]
    company_id = saved["links"]["outreach_id"]
    outreach.update_company(root, outreach.UUID(company_id), outreach.FollowUpFields(status="waiting"))
    kept = section.post(f"/finder/saved/{prospect}/undo", {"revision": 1})
    assert kept["kept"] and len(outreach.load(root).companies) == 1


def test_retry_after_a_partial_failure_makes_no_duplicate(app, monkeypatch):
    root, section, run = app
    prospect = result_id(run, "Quiet Oscillator Works")
    calls = {"n": 0}

    def flaky(path, value):
        if path.name == "saved.json" and calls["n"] == 0:
            calls["n"] += 1
            raise OSError("synthetic disk failure")
        return real_atomic_json(path, value)

    monkeypatch.setattr(ideas, "atomic_json", flaky)
    with pytest.raises(OSError):
        ideas.save(root, next(r for r in finder.read_run(root, run["id"])["results"] if r["id"] == prospect))
    assert len(outreach.load(root).companies) == 1  # the link was made before the failure
    retried = section.post("/finder/saved", {"run_id": run["id"], "result_id": prospect})
    assert retried["status"] == "saved" and len(outreach.load(root).companies) == 1


class FakeProvider:
    def __init__(self, answer):
        self.answer = answer
        self.sent = []

    def respond(self, source, payload):
        self.sent.append(payload)
        if isinstance(self.answer, Exception):
            raise self.answer
        text = json.dumps(self.answer)
        return {"output": [{"type": "message", "content": [{"type": "output_text", "text": text}]}]}


def test_proposed_experiment_is_a_plan_and_failures_leave_manual_notes(app):
    root, _section, run = app
    result = next(r for r in run["results"] if r["employer"] == "Example Circuits")
    project = {
        "id": "ent_osc",
        "title": "Synthetic oscillator board",
        "text": "Analog oscillator on a breadboard.",
    }
    answer = {
        "skill": "Power supply design",
        "experiment": "Add a regulated supply to the oscillator and compare frequency drift under loads.",
        "deliverable": "Drift table",
        "validation": "Measure with a frequency counter.",
        "standalone": False,
        "note": "",
    }
    provider = FakeProvider(answer)
    kwargs = {"source": "api_key", "model": "synthetic-model", "model_origin": "run", "result": result}
    proposed = ideas.propose(root, provider, requirement="power supply design", project=project, **kwargs)
    assert proposed["status"] == "proposed" and proposed["idea"]["project_id"] == "ent_osc"
    assert proposed["idea"]["origin"] == "ai"
    claims = FakeProvider({**answer, "experiment": "You have built regulated supplies before; extend that."})
    assert ideas.propose(root, claims, requirement="x", project=project, **kwargs)["status"] == "manual"
    broken = FakeProvider(RuntimeError("synthetic outage"))
    failed = ideas.propose(root, broken, requirement="x", project=None, **kwargs)
    assert failed["status"] == "manual" and "write the experiment yourself" in failed["message"]
