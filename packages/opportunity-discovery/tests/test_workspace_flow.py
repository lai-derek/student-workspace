"""A plan saved in Academic Planning reaches Opportunity Discovery through the installed commands.

Every step is its own process, like separate chats that share only the workspace.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from student_workspace.sources import register_source
from student_workspace.workspace import initialize_workspace

from opportunity_discovery.screening import set_screening_profile
from tests.test_screening import PROFILE, generation, lead

pytest.importorskip("academic_planning", reason="the flow needs both tools installed")

PACKAGES = Path(__file__).parents[2]
FALL = lead(1, title="Physics Internship, Fall 2032")
SUMMER = lead(2, title="Physics Internship, Summer 2032")


class Chat:
    def __init__(self, root, manifest):
        self.root, self.manifest = root, manifest

    def run(self, module, *arguments, payload=None, code=0):
        completed = subprocess.run(
            [sys.executable, "-m", module, *map(str, arguments)],
            input=json.dumps(payload) if payload is not None else None,
            capture_output=True,
            text=True,
            encoding="utf-8",
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            check=False,
        )
        assert completed.returncode == code, completed.stdout + completed.stderr
        return completed

    def workspace(self, command, *arguments, payload=None, code=0):
        completed = self.run(
            "student_workspace", "--json", *command.split(), self.root, *arguments, payload=payload, code=code
        )
        return json.loads(completed.stdout) if code == 0 else completed.stderr

    def feed(self, *arguments):
        command = ("screening", self.root, "--manifest", self.manifest, "--include-deferred", *arguments)
        page = json.loads(self.run("opportunity_discovery", *command).stdout)
        return {item["title"]: item for item in page["items"]}

    def save_plan(self, **overrides):
        payload = {
            "id": "exchange",
            "title": "Semester at Example Host",
            "kind": "study-abroad",
            "status": "tentative",
            "term": "Fall 2032",
            "statement": "I'm planning to study abroad in fall 2032.",
            "aliases": ["exchange semester"],
            **overrides,
        }
        return self.workspace("change propose", "academic-planning", "save-plan", "-", payload=payload)

    def exclude(self):
        payload = {
            "id": "fall-2032",
            "title": "No Fall 2032 roles",
            "term": "Fall 2032",
            "statement": "Stop recommending fall roles, I won't be here.",
        }
        return self.workspace(
            "change propose", "opportunity-discovery", "exclude-window", "-", payload=payload
        )


@pytest.fixture(params=["fresh", "existing"])
def chat(request, tmp_path):
    root = tmp_path / "Student Workspace"
    manifest = generation(tmp_path, [FALL, SUMMER])
    if request.param == "fresh":
        initialize_workspace(root)
    else:
        # A 0.1.x workspace with the student's own files and abroad record.
        (root / ".student-workspace").mkdir(parents=True)
        metadata = {"schema_version": "1.0", "private_state_root": str(root), "tools": []}
        (root / ".student-workspace/workspace.json").write_text(json.dumps(metadata), encoding="utf-8")
        (root / "knowledge").mkdir()
        (root / "knowledge/PROFILE.md").write_text("# Mine\n", encoding="utf-8")
        (root / "WORKSPACE.md").write_text("My own instructions.\n", encoding="utf-8")
        initialize_workspace(root)
    chat = Chat(root, manifest)
    for name in ("student-workspace", "academic-planning", "opportunity-discovery"):
        chat.run("student_workspace", "register", root, PACKAGES / name, "--no-setup")
    chat.run("academic_planning", "--workspace", root, "init", "--with-abroad")
    set_screening_profile(root, PROFILE)
    if request.param == "existing":
        assert (root / "knowledge/PROFILE.md").read_text(encoding="utf-8") == "# Mine\n"
        assert (root / "WORKSPACE.md").read_text(encoding="utf-8") == "My own instructions.\n"
    return chat


def test_a_plan_carries_across_tools_and_an_exclusion_needs_its_own_yes(chat):
    chat.workspace("autosave", "on")
    plan = chat.save_plan()
    assert (plan["status"], plan["origin"]) == ("applied", "autosaved")

    # A fresh chat about internships: the role stays, marked with the plan's term and status.
    overlap = chat.feed()[FALL["title"]]["plan_overlaps"][0]
    assert (overlap["status"], overlap["plan_dates"]) == ("tentative", "Fall 2032")
    assert chat.feed()[SUMMER["title"]]["plan_overlaps"] == []

    # Committing to the plan is confirmed, and still hides nothing.
    commitment = chat.save_plan(status="committed", statement="I accepted the offer.")
    assert commitment["status"] == "proposed"
    assert chat.feed()[FALL["title"]]["plan_overlaps"][0]["status"] == "tentative"
    chat.workspace("change confirm", commitment["change_id"], "--reply", "yes")
    assert chat.feed()[FALL["title"]]["plan_overlaps"][0]["status"] == "committed"

    # An explicit exclusion is asked about first, can be cancelled, then applies and can be undone.
    cancelled = chat.exclude()
    chat.workspace("change cancel", cancelled["change_id"])
    assert set(chat.feed()) == {FALL["title"], SUMMER["title"]}
    rule = chat.exclude()
    assert set(chat.feed()) == {FALL["title"], SUMMER["title"]}
    chat.workspace("change confirm", rule["change_id"], "--reply", "Yes")
    assert set(chat.feed()) == {SUMMER["title"]}
    assert set(chat.feed("--state", "all")) == {FALL["title"], SUMMER["title"]}
    chat.workspace("change undo", rule["change_id"])
    assert set(chat.feed()) == {FALL["title"], SUMMER["title"]}
    assert chat.workspace("context")["plans"][0]["status"] == "committed"


def test_an_outdated_confirmation_saves_nothing(chat):
    first = chat.save_plan()
    second = chat.save_plan(term="Spring 2033")
    chat.workspace("change confirm", second["change_id"], "--reply", "yes")
    error = chat.workspace("change confirm", first["change_id"], "--reply", "yes", code=1)
    assert "changed after this was proposed" in error
    assert chat.workspace("context", "exchange semester")["record"]["details"]["term"] == "Spring 2033"


def test_one_lookup_finds_the_plan_the_note_and_the_source(chat):
    note = chat.root / "inbox" / "advisor-call.md"
    note.parent.mkdir(exist_ok=True)
    note.write_text("Exchange semester: advisor says two courses may transfer.\n", encoding="utf-8")
    source = chat.root / "sources" / "mail" / "approval.md"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text("Approval letter for the exchange semester.\n", encoding="utf-8")
    register_source(chat.root, "sources/mail/approval.md")
    plan = chat.save_plan()
    chat.workspace("change confirm", plan["change_id"], "--reply", "yes")

    result = chat.workspace("find", "exchange semester")
    assert "academic-planning/plan/exchange" in {row["id"] for row in result["records"]}
    labels = {item["path"]: item["status"] for item in result["evidence"]}
    assert labels["inbox/advisor-call.md"] == "note"
    assert labels["sources/mail/approval.md"] == "registered-source"
    assert labels["knowledge/academics/plans.json"] == "current-record"
    assert result["unavailable"] == []


def test_the_workspace_check_still_passes(chat):
    chat.workspace("change confirm", chat.save_plan()["change_id"], "--reply", "yes")
    checked = json.loads(chat.run("academic_planning", "--workspace", chat.root, "check").stdout)
    assert checked["valid"] and checked["plan_notes"] == []
