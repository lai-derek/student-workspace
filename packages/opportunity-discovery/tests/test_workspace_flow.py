"""An exclusion goes through the installed commands, each step its own process.

Like separate chats that share only the workspace.
"""

import json
import os
import subprocess
import sys

import pytest
from student_workspace.workspace import initialize_workspace

from opportunity_discovery.screening import set_screening_profile
from tests.test_screening import PROFILE, generation, lead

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
        if code is not None:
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
        return {item["title"] for item in page["items"]}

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
        # A workspace the student already uses, with their own files.
        (root / ".student-workspace").mkdir(parents=True)
        metadata = {"schema_version": "2.0", "private_state_root": str(root), "tools": []}
        (root / ".student-workspace/workspace.json").write_text(json.dumps(metadata), encoding="utf-8")
        (root / "knowledge").mkdir()
        (root / "knowledge/PROFILE.md").write_text("# Mine\n", encoding="utf-8")
        (root / "WORKSPACE.md").write_text("My own instructions.\n", encoding="utf-8")
        initialize_workspace(root)
    chat = Chat(root, manifest)
    for name in ("student-workspace", "opportunity-discovery"):
        chat.run("student_workspace", "register", root, name, "--no-setup")
    set_screening_profile(root, PROFILE)
    if request.param == "existing":
        assert (root / "knowledge/PROFILE.md").read_text(encoding="utf-8") == "# Mine\n"
        assert (root / "WORKSPACE.md").read_text(encoding="utf-8") == "My own instructions.\n"
    return chat


def test_an_exclusion_needs_its_own_yes_and_can_be_undone(chat):
    chat.workspace("autosave", "on")
    both = {FALL["title"], SUMMER["title"]}

    # An explicit exclusion is asked about first, can be cancelled, then applies and can be undone.
    cancelled = chat.exclude()
    assert cancelled["status"] == "proposed"
    chat.workspace("change cancel", cancelled["change_id"])
    assert chat.feed() == both
    rule = chat.exclude()
    assert chat.feed() == both
    chat.workspace("change confirm", rule["change_id"], "--reply", "Yes")
    assert chat.feed() == {SUMMER["title"]}
    assert chat.feed("--state", "all") == both
    chat.workspace("change undo", rule["change_id"])
    assert chat.feed() == both


def test_the_workspace_check_still_passes(chat):
    chat.workspace("change confirm", chat.exclude()["change_id"], "--reply", "yes")
    checked = chat.run("student_workspace", "--json", "check", chat.root, code=None)
    assert checked.returncode in (0, 2), checked.stdout + checked.stderr
