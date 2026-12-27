"""Registration with student-workspace: setup, check, workspace-local collector paths, daily collection."""

import json
import os
import sqlite3
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from student_workspace.check import check_workspace as check_all
from student_workspace.tools import load_manifest, register_tool
from student_workspace.workspace import initialize_workspace

from opportunity_discovery import adding, tool_setup, workspace_data
from opportunity_discovery.cli import main
from opportunity_discovery.config import collector_dir, load_workspace_config
from opportunity_discovery.tool_setup import TASK_NAME, check_workspace
from tests.test_review import make_workspace
from tests.test_screening import lead

REPO_ROOT = Path(__file__).parent.parent


def registered(tmp_path: Path) -> Path:
    root = tmp_path / "workspace"
    initialize_workspace(root)
    register_tool(root, "opportunity-discovery")
    return root


def test_manifest_is_valid_and_matches_the_package():
    manifest = load_manifest(REPO_ROOT)
    assert manifest["name"] == "opportunity-discovery"
    assert manifest["check_command"] == ["-m", "opportunity_discovery.cli", "check", "{workspace}"]
    assert (REPO_ROOT / manifest["instructions"]).is_file()
    assert manifest["sqlite_files"] == [".student-workspace/opportunity-discovery/data/opdisc.sqlite3"]


def test_registration_runs_setup_and_writes_instructions(tmp_path):
    root = registered(tmp_path)
    state = collector_dir(root)
    assert (root / "opportunities").is_dir()
    assert all((state / name).is_dir() for name in ("data", "output", "logs"))
    database = state / "data" / "opdisc.sqlite3"
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT COUNT(*) FROM sources").fetchone()[0] > 0
    workspace_md = (root / "WORKSPACE.md").read_text(encoding="utf-8")
    assert "<!-- student-workspace:begin opportunity-discovery -->" in workspace_md
    assert "opdisc screen WORKSPACE" in workspace_md
    metadata = json.loads((root / ".student-workspace" / "workspace.json").read_text(encoding="utf-8"))
    assert [tool["name"] for tool in metadata["tools"]] == ["opportunity-discovery"]
    assert check_all(root)["exit_code"] == 0


def test_workspace_config_comes_from_the_app_and_paths_from_the_workspace(tmp_path):
    root = registered(tmp_path)
    cfg, errors = load_workspace_config(root)
    assert errors == []
    assert cfg.config_path == REPO_ROOT.resolve() / "config" / "default.toml"
    assert cfg.paths.data_dir == collector_dir(root) / "data"
    assert cfg.paths.output_dir == collector_dir(root) / "output"
    assert cfg.paths.logs_dir == collector_dir(root) / "logs"


def test_cli_workspace_option_reads_collector_state_from_any_folder(tmp_path, monkeypatch, capsys):
    root = registered(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert main(["--json", "--workspace", str(root), "status"]) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["database"] == str(collector_dir(root) / "data" / "opdisc.sqlite3")


def test_check_reports_missing_current_stale_and_broken_state(tmp_path, capsys):
    root = registered(tmp_path)
    code, messages = check_workspace(root)
    assert code == 0 and "Check for new roles" in messages[0]
    manifest = collector_dir(root) / "output" / "export_manifest.json"
    now = datetime(2026, 11, 1, tzinfo=UTC)
    manifest.write_text(json.dumps({"generated_at": (now - timedelta(days=1)).isoformat()}), encoding="utf-8")
    assert check_workspace(root, now=now)[0] == 0
    manifest.write_text(json.dumps({"generated_at": (now - timedelta(days=5)).isoformat()}), encoding="utf-8")
    code, messages = check_workspace(root, now=now)
    assert code == 2
    assert "5 days ago" in messages[-1]
    # A paused check exports too, but only a finished one counts, as on Home.
    manifest.write_text(json.dumps({"generated_at": now.isoformat()}), encoding="utf-8")
    summary = {
        "exit_code": 0,
        "sources_succeeded": 3,
        "finished_at": (now - timedelta(days=9)).isoformat(),
    }
    (manifest.parent / "run_summary.json").write_text(json.dumps(summary), encoding="utf-8")
    code, messages = check_workspace(root, now=now)
    assert code == 2 and "9 days ago" in messages[-1]
    (root / ".student-workspace" / "board.json").write_text("{broken", encoding="utf-8")
    assert check_workspace(root)[0] == 1
    assert main(["check", str(root)]) == 1


@pytest.mark.skipif(os.name != "nt", reason="the stale exit code is checked through the Windows launcher")
def test_student_workspace_check_reports_stale_collection(tmp_path):
    root = registered(tmp_path)
    manifest = collector_dir(root) / "output" / "export_manifest.json"
    old = datetime.now(UTC) - timedelta(days=10)
    manifest.write_text(json.dumps({"generated_at": old.isoformat()}), encoding="utf-8")
    report = check_all(root)
    assert report["exit_code"] == 2
    assert report["status"] == "stale"


def test_the_task_runs_the_apps_python_from_its_package_folder(tmp_path):
    command = tool_setup.register_task(tmp_path)
    assert command[command.index("-File") + 1] == str(REPO_ROOT.resolve() / "scripts" / "register-task.ps1")
    assert command[-6:] == [
        "-WorkspacePath",
        str(tmp_path),
        "-PythonPath",
        sys.executable,
        "-TaskName",
        TASK_NAME,
    ]


def task(script: Path, workspace: Path, python: str) -> dict[str, str]:
    return {"script": str(script), "workspace": str(workspace), "python": python}


def test_launch_re_registers_the_task_only_when_the_program_moved(tmp_path, monkeypatch):
    root = registered(tmp_path)
    here = REPO_ROOT.resolve() / "scripts" / "run.ps1"
    registered_again: list[bool] = []
    monkeypatch.setattr(tool_setup, "set_daily_collection", lambda _root, on: registered_again.append(on))

    monkeypatch.setattr(tool_setup, "scheduled_task", lambda: None)
    assert tool_setup.repair_task(root) is False
    monkeypatch.setattr(tool_setup, "scheduled_task", lambda: task(here, root, sys.executable))
    assert tool_setup.repair_task(root) is False
    monkeypatch.setattr(
        tool_setup, "scheduled_task", lambda: task(here, tmp_path / "other", "C:/Old/python.exe")
    )
    assert tool_setup.repair_task(root) is False  # another workspace's task is left alone
    monkeypatch.setattr(
        tool_setup, "scheduled_task", lambda: task(tmp_path / "Old" / "run.ps1", root, "C:/Old/p.exe")
    )
    assert tool_setup.repair_task(root) is True
    assert registered_again == [True]


def test_launch_corrects_a_saved_roles_squashed_employer_name(tmp_path, monkeypatch):
    monkeypatch.setattr(workspace_data, "repair_task", lambda _root: False)
    root = make_workspace(tmp_path)
    saved = lead(1, provider="greenhouse", organization="Thetradedesk")
    saved["provenance"] = [{"source_id": "greenhouse-thetradedesk"}]
    adding._save(root, saved, {"how": "collected"})
    listed = lead(2, provider="greenhouse", organization="Example Employer")
    adding._save(root, listed, {"how": "collected"})
    board = root / ".student-workspace" / "board.json"

    workspace_data.on_launch(root)
    records = json.loads(board.read_text(encoding="utf-8"))["opportunities"]
    names = {key: row["collector_snapshot"]["organization"] for key, row in records.items()}
    assert names == {
        saved["opportunity_id"]: "The Trade Desk",
        listed["opportunity_id"]: "Example Employer",
    }
    # Nothing left to correct: the board isn't written again.
    before = board.stat().st_mtime_ns
    workspace_data.on_launch(root)
    assert board.stat().st_mtime_ns == before


def test_task_arguments_are_read_back():
    arguments = (
        '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "C:\\App\\packages'
        '\\opportunity-discovery\\scripts\\run.ps1" -WorkspacePath "D:\\Mi Espacio"'
        ' -PythonPath "C:\\App\\python\\python.exe"'
    )
    match = tool_setup._TASK_ARGUMENTS.search(arguments)
    assert match is not None
    assert match["workspace"] == "D:\\Mi Espacio"
    assert match["python"] == "C:\\App\\python\\python.exe"


def test_unread_sites_are_named_with_a_plain_reason():
    from opportunity_discovery import collection
    from opportunity_discovery.models import RunSummary

    summary = RunSummary(run_id="r", started_at="2026-12-26T00:00:00+00:00")
    summary.sources_succeeded, summary.sources_failed = 1, 2
    summary.detail = {
        "due_sources": 3,
        "sources": {
            "greenhouse-acme": {"name": "Acme", "state": "check-failed"},
            "lever-example": {"name": "Example", "state": "rate-limited"},
            "ashby-fine": {"name": "Fine", "state": "healthy"},
        },
        "failures": {"greenhouse-acme": "timeout"},
    }
    assert collection._progress(summary, "completed")["failures"] == {
        "Acme": "didn't answer",
        "Example": "asked the app to try later",
    }
