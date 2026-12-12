"""`serve --app`, as the desktop app starts it: the ready line, closing, launch repairs and errors."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

from student_workspace.agent import runs
from student_workspace.state import STATE_DIR
from student_workspace.tools import register_app_packages
from student_workspace.web.security import cookie_name
from student_workspace.web.serve import FAILED, READY, prepare_launch
from student_workspace.workspace import initialize_workspace, set_up_agent_files


def workspace(tmp_path: Path) -> Path:
    root = tmp_path / "Student Workspace"
    initialize_workspace(root, agent_instructions=False)
    register_app_packages(root)
    return root


def start(root: Path) -> subprocess.Popen[str]:
    return subprocess.Popen(
        # The same command the desktop app runs.
        [
            sys.executable,
            "-I",
            "-B",
            "-X",
            "utf8",
            "-m",
            "student_workspace.cli",
            "serve",
            str(root),
            "--app",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def first_line(process: subprocess.Popen[str]) -> tuple[str, dict[str, object]]:
    assert process.stdout is not None
    line = process.stdout.readline().strip()
    marker, _space, payload = line.partition(" ")
    return marker, json.loads(payload)


def get(port: object, token: object, path: str) -> dict[str, object]:
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", headers={"Cookie": f"{cookie_name(int(str(port)))}={token}"}
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read())


def test_the_app_server_reports_its_port_privately_and_stops_when_stdin_closes(tmp_path):
    root = workspace(tmp_path)
    process = start(root)
    try:
        marker, ready = first_line(process)
        assert marker == READY and set(ready) == {"port", "token"}
        assert str(ready["token"]) not in " ".join(process.args)  # type: ignore[arg-type]
        assert get(ready["port"], ready["token"], "/api/app/busy") == {
            "busy": False,
            "ai_run": False,
            "form_filling": False,
        }
        assert process.stdin is not None
        process.stdin.close()
        assert process.wait(timeout=40) == 0
    finally:
        process.kill()
    assert process.stderr is not None
    assert str(ready["token"]) not in process.stderr.read()


def test_programs_the_server_starts_get_no_stdin_from_the_desktop_app(tmp_path):
    """Git for Windows hangs when it inherits the stdin pipe the server keeps a read pending on."""
    root = workspace(tmp_path)
    process = start(root)
    try:
        _marker, ready = first_line(process)
        request = urllib.request.Request(
            f"http://127.0.0.1:{ready['port']}/api/workspace",
            headers={"Cookie": f"{cookie_name(int(str(ready['port'])))}={ready['token']}"},
        )
        # The workspace check runs `git rev-parse` and every tool's check while stdin stays open.
        with urllib.request.urlopen(request, timeout=60) as response:
            assert json.loads(response.read())["status"] in {"current", "stale"}
        assert process.stdin is not None
        process.stdin.close()
        assert process.wait(timeout=40) == 0
    finally:
        process.kill()


def test_a_workspace_from_before_0_6_gets_the_not_supported_message(tmp_path):
    root = tmp_path / "old"
    (root / STATE_DIR).mkdir(parents=True)
    (root / STATE_DIR / "workspace.json").write_text('{"schema_version": "1.0", "tools": []}')
    process = start(root)
    try:
        marker, failure = first_line(process)
        assert process.wait(timeout=60) == 1
    finally:
        process.kill()
    assert marker == FAILED and failure["kind"] == "earlier-version"
    assert "before 0.6.0" in str(failure["message"])


def test_newer_data_names_the_backup_to_restore(tmp_path):
    root = workspace(tmp_path)
    path = root / STATE_DIR / "workspace.json"
    metadata = json.loads(path.read_text())
    metadata["tools"][0]["data_version"] += 1
    metadata["migration_backup"] = ".student-workspace/backups/pre-migration-x.zip"
    path.write_text(json.dumps(metadata))
    process = start(root)
    try:
        marker, failure = first_line(process)
        assert process.wait(timeout=60) == 1
    finally:
        process.kill()
    assert marker == FAILED and failure["kind"] == "newer-data"
    assert Path(str(failure["backup"])) == root.resolve() / ".student-workspace/backups/pre-migration-x.zip"


def test_a_package_the_app_lacks_asks_for_a_repair_not_a_newer_app(tmp_path):
    root = workspace(tmp_path)
    path = root / STATE_DIR / "workspace.json"
    metadata = json.loads(path.read_text())
    metadata["tools"].append({**metadata["tools"][-1], "name": "retired-tool", "data_version": 1})
    path.write_text(json.dumps(metadata))
    process = start(root)
    try:
        marker, failure = first_line(process)
        assert process.wait(timeout=60) == 1
    finally:
        process.kill()
    assert marker == FAILED and failure["kind"] == "missing-package"
    assert "retired-tool" in str(failure["message"]) and "Run Setup again" in str(failure["message"])
    assert "backup" not in failure


def test_busy_while_an_ai_run_is_in_progress(tmp_path):
    from fastapi.testclient import TestClient

    from student_workspace.web.app import create_app

    root = workspace(tmp_path)
    client = TestClient(create_app(root, "t", port=8766), base_url="http://127.0.0.1:8766")
    client.cookies.set(cookie_name(8766), "t")
    runs.ACTIVE.add("airun_0000000000000000")
    try:
        assert client.get("/api/app/busy").json()["ai_run"] is True
    finally:
        runs.ACTIVE.discard("airun_0000000000000000")
    assert client.get("/api/app/busy").json()["busy"] is False


def test_launch_never_creates_agent_files_and_keeps_existing_ones_current(tmp_path, monkeypatch):
    root = workspace(tmp_path)
    prepare_launch(root)
    assert not any((root / name).exists() for name in ("WORKSPACE.md", "AGENTS.md", "CLAUDE.md", ".agents"))

    set_up_agent_files(root)
    text = (root / "WORKSPACE.md").read_text(encoding="utf-8")
    begin = "<!-- student-workspace:begin student-workspace -->"
    personal = text.replace(begin, "My own note.\n\n" + begin, 1)
    (root / "WORKSPACE.md").write_text(personal, encoding="utf-8")
    pointer = root / ".claude" / "skills" / "humanizer" / "SKILL.md"
    assert pointer.is_file()

    # The program moved: its Python is somewhere else now.
    moved = tmp_path / "Elsewhere" / "python" / "python.exe"
    monkeypatch.setattr(sys, "executable", str(moved))
    prepare_launch(root)
    updated = (root / "WORKSPACE.md").read_text(encoding="utf-8")
    assert "My own note." in updated and str(moved) in updated


@pytest.mark.skipif(os.name != "nt", reason="the default install folder is a Windows path")
def test_the_default_install_location_is_shown_without_the_user_name(monkeypatch, tmp_path):
    from student_workspace.tools import shown_python

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(
        sys, "executable", str(tmp_path / "Student Workspace" / "App" / "python" / "python.exe")
    )
    assert shown_python() == "$env:LOCALAPPDATA\\Student Workspace\\App\\python\\python.exe"
    monkeypatch.setattr(sys, "executable", str(tmp_path / "Custom" / "python" / "python.exe"))
    assert shown_python() == str(tmp_path / "Custom" / "python" / "python.exe")


def test_closing_waits_for_a_request_in_progress(tmp_path):
    """A save that is still running when stdin closes finishes before the server stops."""
    root = workspace(tmp_path)
    process = start(root)
    try:
        _marker, ready = first_line(process)
        started = time.monotonic()
        result: dict[str, object] = {}

        import threading

        def slow() -> None:
            # The workspace check runs every tool's own check: a request that takes a moment.
            result.update(get(ready["port"], ready["token"], "/api/workspace"))

        worker = threading.Thread(target=slow)
        worker.start()
        time.sleep(0.3)
        assert process.stdin is not None
        process.stdin.close()
        worker.join(timeout=60)
        assert process.wait(timeout=60) == 0
    finally:
        process.kill()
    assert result.get("status") in {"current", "stale"}
    assert time.monotonic() - started < 60
