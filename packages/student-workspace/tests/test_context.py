"""Workspace overview, topic lookup, and changes to tools' records."""

import json
import os
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from student_workspace import changes, context
from student_workspace.changes import PreparedChange, cancel, confirm, list_changes, propose, undo
from student_workspace.cli import main
from student_workspace.recovery import backup_workspace, restore_workspace_backup
from student_workspace.state import STATE_DIR, UnsupportedWorkspaceError, WorkspaceStateError
from student_workspace.tools import register_tool
from student_workspace.workspace import initialize_workspace

PLANS = "knowledge/demo/plans.json"


def prepare_change(root, kind, payload):
    if payload.get("invalid"):
        raise ValueError("the plan is invalid")
    record = payload["record"]
    before = changes.read_record_file(root / PLANS)["records"].get(payload["id"])
    tentative = bool(record) and record["status"] == "tentative"
    if before and before["status"] != "tentative":
        tentative = False
    return PreparedChange(
        payload.get("path", PLANS),
        payload["id"],
        record,
        f"Save {payload['id']}.",
        "This plan.",
        not tentative,
    )


def records(root):
    saved = changes.read_record_file(root / PLANS)["records"]
    return {
        "records": [
            {
                "id": f"plan/{key}",
                "title": value["title"],
                "kind": "plan",
                "status": value["status"],
                "summary": value["term"],
                "aliases": ["exchange"],
                "path": PLANS,
                "evidence": ["sources/old.md"],
                "details": {"term": value["term"]},
            }
            for key, value in saved.items()
        ],
        "superseded": [{"path": "sources/old.md", "scope": "The first choice of host", "by": "update-1"}],
    }


def provider(**overrides):
    fields = {
        "INTERFACE_VERSION": 1,
        "CHANGE_KINDS": ("save-plan",),
        "records": records,
        "prepare_change": prepare_change,
    }
    return SimpleNamespace(**{**fields, **overrides})


def install(monkeypatch, **modules):
    points = [
        SimpleNamespace(name=name.replace("_", "-"), load=lambda module=module: module)
        for name, module in modules.items()
    ]
    monkeypatch.setattr(context, "_entry_points", lambda: points)


def add_tool(root, tmp_path, name, owned):
    folder = tmp_path / name
    folder.mkdir()
    manifest = {
        "schema_version": "1.0",
        "name": name,
        "display_name": name,
        "package": "student-workspace",
        "owned_paths": owned,
    }
    (folder / "student-workspace-tool.json").write_text(json.dumps(manifest), encoding="utf-8")
    register_tool(root, name)


@pytest.fixture
def root(tmp_path, monkeypatch):
    root = tmp_path / "Student Workspace"
    initialize_workspace(root)
    add_tool(root, tmp_path, "demo", ["knowledge/demo/"])
    install(monkeypatch, demo=provider())
    return root


def plan(status="tentative", term="Fall 2032", title="Semester at Example Host"):
    return {"title": title, "status": status, "term": term}


def ask(root, record, identifier="exchange", **extra):
    return propose(root, "demo", "save-plan", {"id": identifier, "record": record, **extra})


def saved(root, identifier="exchange"):
    return changes.read_record_file(root / PLANS)["records"].get(identifier)


def test_nothing_is_saved_without_the_opt_in(root):
    change = ask(root, plan())
    assert change["status"] == "proposed" and not change["consequential"]
    assert saved(root) is None
    assert confirm(root, change["change_id"], reply="Yes!")["reply"] == "Yes!"
    assert saved(root) == plan()


def test_opt_in_saves_only_tentative_plans(root):
    assert main(["autosave", str(root), "on"]) == 0
    change = ask(root, plan())
    assert (change["status"], change["origin"]) == ("applied", "autosaved")
    assert saved(root) == plan()

    commitment = ask(root, plan("committed"))
    assert commitment["status"] == "proposed" and saved(root) == plan()
    confirm(root, commitment["change_id"], reply="I confirm")
    # Going back from a commitment needs an answer too.
    assert ask(root, plan())["status"] == "proposed"
    assert saved(root) == plan("committed")

    assert main(["autosave", str(root), "off"]) == 0
    assert ask(root, plan(), "another")["status"] == "proposed"


def test_opt_in_keeps_other_settings_and_survives_initialization(root):
    path = root / STATE_DIR / "workspace.json"
    metadata = json.loads(path.read_text(encoding="utf-8"))
    metadata["custom"] = {"mine": 1, "context": {"other": True}}
    path.write_text(json.dumps(metadata), encoding="utf-8")
    changes.set_autosave(root, True)
    initialize_workspace(root)
    assert json.loads(path.read_text(encoding="utf-8"))["custom"] == {
        "mine": 1,
        "context": {"other": True, "autosave_tentative_plans": True},
    }


def test_cancelling_leaves_the_record_and_cannot_be_confirmed_later(root):
    change = ask(root, plan())
    assert cancel(root, change["change_id"])["status"] == "cancelled"
    with pytest.raises(WorkspaceStateError, match="already cancelled"):
        confirm(root, change["change_id"], reply="yes")
    assert saved(root) is None


def test_confirming_against_an_outdated_revision_saves_nothing(root):
    first = ask(root, plan())
    second = ask(root, plan(term="Spring 2033"))
    confirm(root, second["change_id"], reply="yes")
    before = (root / PLANS).read_bytes()
    with pytest.raises(WorkspaceStateError, match="changed after this was proposed"):
        confirm(root, first["change_id"], reply="yes")
    assert (root / PLANS).read_bytes() == before


def test_a_hand_edit_also_outdates_a_proposal(root):
    confirm(root, ask(root, plan())["change_id"], reply="yes")
    change = ask(root, plan("committed"))
    document = json.loads((root / PLANS).read_text(encoding="utf-8"))
    document["records"]["exchange"]["term"] = "Winter 2033"
    (root / PLANS).write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(WorkspaceStateError, match="changed after"):
        confirm(root, change["change_id"], reply="yes")
    assert saved(root)["term"] == "Winter 2033"


def test_confirmation_needs_a_reply_and_the_unedited_proposal(root):
    change = ask(root, plan())
    with pytest.raises(WorkspaceStateError, match="reply"):
        confirm(root, change["change_id"], reply="  ")
    path = root / STATE_DIR / "student-workspace" / "changes" / f"{change['change_id']}.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    document["after"]["term"] = "Fall 2040"
    path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(WorkspaceStateError, match="edited after it was proposed"):
        confirm(root, change["change_id"], reply="yes")
    assert saved(root) is None


def test_undo_restores_one_record_and_leaves_the_others(root):
    confirm(root, ask(root, plan())["change_id"], reply="yes")
    change = ask(root, plan("committed"))
    confirm(root, change["change_id"], reply="yes")
    other = ask(root, plan(title="Summer research"), "research")
    confirm(root, other["change_id"], reply="yes")
    document = json.loads((root / PLANS).read_text(encoding="utf-8"))
    document["custom"] = {"kept": True}
    (root / PLANS).write_text(json.dumps(document), encoding="utf-8")

    assert undo(root, change["change_id"])["status"] == "undone"
    assert saved(root) == plan() and saved(root, "research") == plan(title="Summer research")
    assert json.loads((root / PLANS).read_text(encoding="utf-8"))["custom"] == {"kept": True}
    with pytest.raises(WorkspaceStateError, match="nothing to undo"):
        undo(root, change["change_id"])
    undo(root, other["change_id"])
    assert saved(root, "research") is None and saved(root) == plan()


def test_undo_refuses_to_discard_a_newer_change(root):
    first = ask(root, plan())
    confirm(root, first["change_id"], reply="yes")
    second = ask(root, plan(term="Spring 2033"))
    confirm(root, second["change_id"], reply="yes")
    with pytest.raises(WorkspaceStateError, match="undo the newer change first"):
        undo(root, first["change_id"])
    undo(root, second["change_id"])
    undo(root, first["change_id"])
    assert saved(root) is None


def test_proposing_what_is_already_saved_changes_nothing(root):
    confirm(root, ask(root, plan())["change_id"], reply="yes")
    assert ask(root, plan())["status"] == "unchanged"
    assert len(list_changes(root)) == 1


@pytest.mark.parametrize("stop_after", [1, 2])
def test_an_interrupted_save_can_be_finished(root, monkeypatch, stop_after):
    """Stop after marking the change (1), or after also writing the record (2)."""
    change = ask(root, plan())
    real, calls = changes.atomic_json, []

    def stopping(path, document):
        if len(calls) == stop_after:
            raise OSError("power loss")
        calls.append(path)
        real(path, document)

    monkeypatch.setattr(changes, "atomic_json", stopping)
    with pytest.raises(OSError, match="power loss"):
        confirm(root, change["change_id"], reply="yes")
    monkeypatch.setattr(changes, "atomic_json", real)
    assert (saved(root) is None) == (stop_after == 1)
    assert confirm(root, change["change_id"], reply="yes")["status"] == "applied"
    assert saved(root) == plan()


def test_an_interrupted_undo_can_be_finished(root, monkeypatch):
    change = ask(root, plan())
    confirm(root, change["change_id"], reply="yes")
    real, calls = changes.atomic_json, []

    def stopping(path, document):
        if calls:
            raise OSError("power loss")
        calls.append(path)
        real(path, document)

    monkeypatch.setattr(changes, "atomic_json", stopping)
    with pytest.raises(OSError):
        undo(root, change["change_id"])
    monkeypatch.setattr(changes, "atomic_json", real)
    assert undo(root, change["change_id"])["status"] == "undone"
    assert saved(root) is None


@pytest.mark.parametrize("attempt", range(5))
def test_two_confirmations_at_once_save_one_and_refuse_the_other(root, attempt):
    proposals = [ask(root, plan(term=term)) for term in ("Fall 2032", "Spring 2033")]
    results = []
    start = threading.Barrier(2)

    def attempt(change):
        start.wait()
        try:
            results.append(confirm(root, change["change_id"], reply="yes")["after"])
        except WorkspaceStateError as exc:
            results.append(str(exc))

    threads = [threading.Thread(target=attempt, args=(change,)) for change in proposals]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    kept = [item for item in results if isinstance(item, dict)]
    assert len(results) == 2 and kept == [saved(root)]


def test_a_held_lock_is_reported(root, monkeypatch):
    monkeypatch.setattr(changes, "LOCK_WAIT_SECONDS", 0.1)
    with changes._lock(root), pytest.raises(WorkspaceStateError, match="another change is being saved"):
        ask(root, plan())
    assert ask(root, plan())


def test_a_change_can_be_saved_after_the_app_dies_while_saving_one(root):
    code = (
        "import sys, time; from pathlib import Path; from student_workspace import changes\n"
        "with changes._lock(Path(sys.argv[1])):\n    print('held', flush=True); time.sleep(60)"
    )
    holder = subprocess.Popen([sys.executable, "-c", code, str(root)], stdout=subprocess.PIPE, text=True)
    assert holder.stdout is not None and holder.stdout.readline().strip() == "held"
    holder.kill()
    holder.communicate()
    # The file an earlier version left behind doesn't block anything either.
    left = root / STATE_DIR / "student-workspace" / "changes.lock"
    left.parent.mkdir(parents=True, exist_ok=True)
    left.write_text("1", encoding="utf-8")
    assert ask(root, plan())


@pytest.mark.parametrize(
    "path",
    [
        "knowledge/PROFILE.json",
        "knowledge/demo/../PROFILE.json",
        "knowledge/demo/plans.md",
        "knowledge/demonstration/plans.json",
        "/knowledge/demo/plans.json",
        "C:/plans.json",
    ],
)
def test_a_tool_can_only_write_json_in_its_own_folders(root, path):
    with pytest.raises(WorkspaceStateError):
        ask(root, plan(), path=path)
    assert list_changes(root) == []


def test_invalid_changes_are_refused(root):
    for tool, kind, payload, message in (
        ("demo", "save-plan", {"invalid": True}, "the plan is invalid"),
        ("demo", "save-plan", ["not", "an", "object"], "must be an object"),
        ("demo", "erase", {}, "no change 'erase'"),
        ("missing", "save-plan", {}, "not available"),
        ("demo", "save-plan", {"id": "Not Portable", "record": plan()}, "invalid change"),
    ):
        with pytest.raises(WorkspaceStateError, match=message):
            propose(root, tool, kind, payload)
    for identifier in ("../../workspace", "chg_1", "chg_000000000000"):
        with pytest.raises(WorkspaceStateError):
            confirm(root, identifier, reply="yes")


def test_a_damaged_record_file_is_never_overwritten(root):
    (root / PLANS).parent.mkdir(parents=True)
    (root / PLANS).write_text("{not json", encoding="utf-8")
    with pytest.raises(WorkspaceStateError):
        ask(root, plan())
    assert (root / PLANS).read_text(encoding="utf-8") == "{not json"


def test_records_and_changes_are_in_backups(root, tmp_path):
    change = ask(root, plan())
    confirm(root, change["change_id"], reply="yes")
    archive = tmp_path / "backup.zip"
    backup_workspace(root, archive, kind="full")
    undo(root, change["change_id"])
    restore_workspace_backup(root, archive)
    assert saved(root) == plan()
    assert changes.read_change(root, change["change_id"])["status"] == "applied"


def note(root, name, text):
    path = root / "knowledge" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_overview_is_short_and_points_to_the_records(root):
    (root / "knowledge/PROFILE.md").write_text("# Profile\n" + "An interest. \n" * 500, encoding="utf-8")
    confirm(root, ask(root, plan())["change_id"], reply="yes")
    waiting = ask(root, plan("committed"))
    note(root, "goals/research.md", "---\nid: research-goal\ntitle: Find a research group\n---\nText\n")
    result = context.overview(root)
    assert [(row["id"], row["status"], row["summary"]) for row in result["plans"]] == [
        ("demo/plan/exchange", "tentative", "Fall 2032")
    ]
    assert [row["id"] for row in result["topics"]] == ["research-goal"]
    assert [row["change_id"] for row in result["waiting_for_confirmation"]] == [waiting["change_id"]]
    assert len(result["profile"]["excerpt"]) < 1300
    assert result["autosave_tentative_plans"] is False


@pytest.mark.parametrize("contents", [b"", b"{}", b"\xff", b'{"status": "proposed"}'])
def test_a_damaged_change_is_reported_without_hiding_other_records(root, contents):
    waiting = ask(root, plan("committed"))
    damaged_id = "chg_000000000001"
    damaged_path = changes._change_path(root, damaged_id)
    damaged_path.write_bytes(contents)

    result = context.overview(root)

    assert [row["change_id"] for row in result["waiting_for_confirmation"]] == [waiting["change_id"]]
    assert any(f"Skipped {damaged_id}.json" in warning for warning in result["warnings"])
    with pytest.raises(WorkspaceStateError, match="change record") as exc:
        confirm(root, damaged_id, reply="yes")
    assert "no such change" not in str(exc.value)
    assert damaged_path.read_bytes() == contents


def test_a_cancelled_plan_leaves_the_overview_but_stays_findable(root):
    confirm(root, ask(root, plan("cancelled"))["change_id"], reply="yes")
    assert context.overview(root)["plans"] == []
    assert context.topic(root, "exchange")["record"]["status"] == "cancelled"


@pytest.mark.parametrize("name", ["demo/plan/exchange", "exchange", "Exchange", "Semester at Example Host"])
def test_topics_resolve_by_id_title_or_alias(root, name):
    confirm(root, ask(root, plan())["change_id"], reply="yes")
    result = context.topic(root, name)
    assert result["record"]["details"] == {"term": "Fall 2032"}
    assert result["evidence"] == [
        {"path": "sources/old.md", "exists": False, "superseded_for": ["The first choice of host"]}
    ]


def test_a_student_can_add_a_topic_without_a_schema_change(root):
    note(root, "evidence.md", "# Evidence\n")
    note(
        root,
        "transfer/articulation.md",
        "---\r\nid: articulation-math\r\ntitle: Math articulation\r\naliases:\r\n  - MATH 33A\r\n"
        "  - 'linear algebra'\r\n---\r\n[why](../evidence.md#top) [site](https://a.edu) [gone](x.md)\r\n",
    )
    result = context.topic(root, "linear algebra")
    assert result["record"]["id"] == "articulation-math"
    assert [row["path"] for row in result["evidence"]] == ["knowledge/evidence.md"]
    with pytest.raises(WorkspaceStateError, match="no record is named"):
        context.topic(root, "underwater basket weaving")


def test_the_most_specific_topic_mentioned_comes_first(root):
    note(root, "a.md", "---\nid: abroad\ntitle: Study abroad\n---\n")
    note(root, "b.md", "---\nid: host\ntitle: Study abroad at Example Host\naliases: [EXH]\n---\n")
    assert context.topic(root, "Does study abroad at Example Host fit?")["record"]["id"] == "host"
    assert context.topic(root, "is EXH still open?")["record"]["id"] == "host"
    assert context.topic(root, "study abroad")["record"]["id"] == "abroad"


def test_current_topics_come_before_superseded_ones(root):
    note(root, "a.md", "---\nid: a\ntitle: Housing choice\nsuperseded_by: b\n---\n")
    note(root, "b.md", "---\nid: b\ntitle: Housing choice\n---\n")
    note(root, "c.md", "---\nid: B\ntitle: Copied note\n---\n")
    result = context.topic(root, "Housing choice")
    assert result["record"]["id"] == "b"
    assert "knowledge/c.md repeats the id" in context.overview(root)["warnings"][0]


def test_a_failing_tool_is_reported_and_does_not_hide_the_others(root, tmp_path, monkeypatch, capsys):
    confirm(root, ask(root, plan())["change_id"], reply="yes")

    def broken(_root):
        raise RuntimeError("corrupt file")

    for name in ("broken", "newer", "wrong"):
        add_tool(root, tmp_path, name, [])
    install(
        monkeypatch,
        broken=provider(records=broken),
        demo=provider(),
        newer=provider(INTERFACE_VERSION=2),
        wrong=provider(records=lambda _root: {"records": [{"id": "x", "path": "../escape"}]}),
        unregistered=provider(records=broken),
    )
    result = context.overview(root)
    assert [row["id"] for row in result["plans"]] == ["demo/plan/exchange"]
    assert {row["tool"] for row in result["unavailable"]} == {"broken", "newer", "wrong"}
    assert main(["context", str(root)]) == 0
    assert "could not read broken: corrupt file" in capsys.readouterr().err


@pytest.mark.parametrize("path", ["../x.md", "/x.md", "C:/x.md", "knowledge\\x.md", ""])
def test_a_tool_cannot_publish_a_path_outside_the_workspace(root, monkeypatch, path):
    row = {"id": "x", "title": "X", "kind": "note", "path": path}
    install(monkeypatch, demo=provider(records=lambda _root: {"records": [row]}))
    result = context.all_records(root)
    assert result["records"] == [] and result["unavailable"][0]["tool"] == "demo"


def test_malformed_tool_records_are_reported_before_they_reach_consumers(root, tmp_path, monkeypatch):
    confirm(root, ask(root, plan())["change_id"], reply="Yes")
    add_tool(root, tmp_path, "wrong", [])
    row = {"id": "x", "title": "X", "kind": "plan", "status": [], "path": PLANS}
    install(monkeypatch, demo=provider(), wrong=provider(records=lambda _root: {"records": [row]}))
    result = context.overview(root)
    assert [item["id"] for item in result["plans"]] == ["demo/plan/exchange"]
    assert "status must be a string or null" in result["unavailable"][0]["error"]


def test_explicit_id_matches_even_when_a_current_alias_is_the_same(root):
    note(root, "a-current.md", "---\nid: other-plan\ntitle: Other plan\naliases: [old-plan]\n---\n")
    note(root, "z-old.md", "---\nid: old-plan\ntitle: Original plan\nstatus: superseded\n---\n")
    assert context.topic(root, "old-plan")["record"]["id"] == "old-plan"


@pytest.mark.parametrize("reply", ["No, keep showing these.", "Maybe", "Yes, but use next term instead"])
def test_non_approval_does_not_apply_a_proposed_change(root, reply):
    change = ask(root, plan("committed"))
    with pytest.raises(WorkspaceStateError, match="explicitly say Yes or Confirm"):
        confirm(root, change["change_id"], reply=reply)
    assert changes.read_change(root, change["change_id"])["status"] == "proposed"
    assert saved(root) is None


def test_a_non_boolean_confirmation_flag_cannot_trigger_autosave(root, monkeypatch):
    changes.set_autosave(root, True)
    prepared = PreparedChange(PLANS, "exchange", plan(), "Save plan", "One plan", consequential=None)
    install(monkeypatch, demo=provider(prepare_change=lambda *_: prepared))
    with pytest.raises(WorkspaceStateError, match="invalid change"):
        ask(root, plan())
    assert saved(root) is None and list_changes(root) == []


def test_commands_round_trip(root, tmp_path, capsys):
    payload = tmp_path / "plan.json"
    payload.write_bytes(b"\xef\xbb\xbf" + json.dumps({"id": "exchange", "record": plan()}).encode())
    assert main(["--json", "change", "propose", str(root), "demo", "save-plan", str(payload)]) == 0
    identifier = json.loads(capsys.readouterr().out)["change_id"]
    assert main(["context", str(root)]) == 0
    assert "Waiting for the student's confirmation" in capsys.readouterr().out
    assert main(["change", "confirm", str(root), identifier, "--reply", "yes"]) == 0
    assert main(["context", str(root), "exchange"]) == 0
    assert "[tentative]" in capsys.readouterr().out
    assert main(["change", "list", str(root)]) == 0
    assert identifier in capsys.readouterr().out
    assert main(["change", "undo", str(root), identifier]) == 0
    assert main(["change", "confirm", str(root), identifier, "--reply", "yes"]) == 1
    payload.write_text("{", encoding="utf-8")
    assert main(["change", "propose", str(root), "demo", "save-plan", str(payload)]) == 1


def test_a_workspace_from_before_0_6_is_refused_unchanged(tmp_path, monkeypatch):
    """Workspaces made before the desktop app are not supported, and nothing in them changes."""
    root = tmp_path / "old"
    (root / STATE_DIR).mkdir(parents=True)
    (root / "knowledge").mkdir()
    (root / "knowledge/PROFILE.md").write_text("# Profile\n", encoding="utf-8")
    metadata = {"schema_version": "1.0", "private_state_root": str(root), "tools": []}
    (root / STATE_DIR / "workspace.json").write_text(json.dumps(metadata), encoding="utf-8")
    install(monkeypatch)
    before = {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}
    with pytest.raises(UnsupportedWorkspaceError, match="before 0.6.0"):
        context.overview(root)
    with pytest.raises(UnsupportedWorkspaceError):
        initialize_workspace(root)
    assert {path: path.read_bytes() for path in root.rglob("*") if path.is_file()} == before


@pytest.mark.skipif(os.name != "nt", reason="Junctions are a Windows feature")
def test_record_writes_do_not_follow_a_junction(root, tmp_path):
    import _winapi

    outside = tmp_path / "outside"
    outside.mkdir()
    (root / "knowledge").mkdir(exist_ok=True)
    _winapi.CreateJunction(str(outside), str(root / "knowledge" / "demo"))
    with pytest.raises(WorkspaceStateError):
        ask(root, plan())
    assert list(Path(outside).iterdir()) == []


def test_undo_removes_a_whole_document_the_change_created(root, monkeypatch):
    profile = "knowledge/demo/profile.json"

    def prepare_profile(root, kind, payload):
        return PreparedChange(profile, "profile", payload, "Save the profile.", "The profile.", False)

    install(
        monkeypatch,
        demo=provider(
            CHANGE_KINDS=("save-profile",),
            CHANGE_STORAGE={"save-profile": changes.RecordStorage(collection=None)},
            prepare_change=prepare_profile,
        ),
    )
    change = propose(root, "demo", "save-profile", {"roles": ["research"]})
    confirm(root, change["change_id"], reply="yes")
    assert json.loads((root / profile).read_text(encoding="utf-8")) == {"roles": ["research"]}

    assert undo(root, change["change_id"])["status"] == "undone"
    assert not (root / profile).exists()
