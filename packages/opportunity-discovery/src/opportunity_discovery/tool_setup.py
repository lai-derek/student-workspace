"""Workspace setup and check hooks run by student-workspace."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from student_workspace.state import STATE_DIR, WorkspaceStateError, require_workspace
from student_workspace.tools import hidden_window, package_dir

from . import db as dbm
from . import home, outreach
from .config import COLLECTOR_STATE, collector_dir, load_workspace_config
from .registry import load_sources, sync_sources_to_db
from .review import _validated_board

TASK_NAME = "Student Workspace - Opportunity Discovery"
STALE_AFTER = timedelta(days=3)
RUN_HINT = "Check for new roles in Opportunities"
_TASK_ARGUMENTS = re.compile(
    r'-File "(?P<script>[^"]+)" -WorkspacePath "(?P<workspace>[^"]+)"(?: -PythonPath "(?P<python>[^"]+)")?'
)


def _scripts() -> Path:
    return package_dir(COLLECTOR_STATE) / "scripts"


def register_task(root: Path, *, script: Path | None = None) -> list[str]:
    """The Task Scheduler registration command for this workspace's daily collection."""
    return [
        "powershell.exe",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(script or _scripts() / "register-task.ps1"),
        "-WorkspacePath",
        str(root),
        "-PythonPath",
        sys.executable,
        "-TaskName",
        TASK_NAME,
    ]


def scheduled_task() -> dict[str, str] | None:
    """The daily collection task's script, workspace and Python, or None when there is no task."""
    if os.name != "nt":
        return None
    query = (
        "[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false); "
        f"$task = Get-ScheduledTask -TaskName '{TASK_NAME}' -ErrorAction SilentlyContinue; "
        "if ($task) { 'TASK ' + $task.Actions[0].Arguments } else { 'NONE' }"
    )
    completed = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", query],
        capture_output=True,
        check=False,
        **hidden_window(),
    )
    output = completed.stdout.decode("utf-8", errors="replace").strip()
    if completed.returncode != 0 or not output.startswith("TASK "):
        return None
    match = _TASK_ARGUMENTS.search(output)
    if match is None:
        return {"script": "", "workspace": "", "python": ""}
    return {key: value or "" for key, value in match.groupdict().items()}


def _same(a: str | Path, b: str | Path) -> bool:
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def daily_collection_status(root: Path) -> dict[str, Any]:
    """Whether the one daily collection task runs for this workspace, or which other workspace it runs for."""
    task = scheduled_task()
    workspace = task["workspace"] if task else ""
    enabled = bool(workspace) and _same(workspace, root)
    return {"enabled": enabled, "other_workspace": workspace if workspace and not enabled else None}


def daily_collection(root: Path) -> bool:
    """Whether the daily collection task runs for this workspace."""
    return bool(daily_collection_status(root)["enabled"])


def set_daily_collection(root: Path, enabled: bool) -> bool:
    """Turn daily collection on or off for this workspace; never removes another workspace's task."""
    root, _metadata = require_workspace(root)
    if os.name != "nt":
        raise WorkspaceStateError("daily collection is available on Windows only; use cron with run")
    if enabled:
        completed = subprocess.run(
            register_task(root), capture_output=True, text=True, check=False, **hidden_window()
        )
        if completed.returncode != 0:
            raise WorkspaceStateError(
                "could not register the scheduled task: " + (completed.stdout + completed.stderr).strip()
            )
    elif daily_collection(root):
        subprocess.run(
            ["schtasks.exe", "/Delete", "/TN", TASK_NAME, "/F"],
            capture_output=True,
            check=False,
            **hidden_window(),
        )
    return daily_collection(root)


def repair_task(root: Path) -> bool:
    """Point this workspace's task at the program where it now runs; True when it was re-registered."""
    task = scheduled_task()
    if task is None or not task["workspace"] or not _same(task["workspace"], root):
        return False
    script = _scripts() / "run.ps1"
    if (
        task["script"]
        and _same(task["script"], script)
        and task["python"]
        and _same(task["python"], sys.executable)
    ):
        return False
    set_daily_collection(root, True)
    return True


def setup_workspace(root: Path, *, schedule: bool = False) -> dict[str, Any]:
    """Create collector storage; optionally schedule collection."""
    root, _metadata = require_workspace(root)
    (root / "opportunities").mkdir(exist_ok=True)
    state = collector_dir(root)
    for name in ("data", "output", "logs"):
        (state / name).mkdir(parents=True, exist_ok=True)
    cfg, errors = load_workspace_config(root)
    if errors:
        raise WorkspaceStateError("configuration errors: " + "; ".join(errors))
    conn = dbm.connect(cfg.paths.data_dir / "opdisc.sqlite3")
    try:
        dbm.migrate(conn)
        sources, _source_errors = load_sources(cfg.sources_file)
        sync_sources_to_db(conn, sources)
    finally:
        conn.close()
    result: dict[str, Any] = {
        "workspace": str(root),
        "collector_state": state.relative_to(root).as_posix(),
        "scheduled_task": None,
    }
    if schedule:
        set_daily_collection(root, True)
        result["scheduled_task"] = TASK_NAME
    return result


def check_workspace(root: Path, *, now: datetime | None = None) -> tuple[int, list[str]]:
    """0 current, 2 stale collection, 1 unreadable state."""
    root, _metadata = require_workspace(root)
    messages: list[str] = []
    try:
        outreach.load(root)
        board = root / STATE_DIR / "board.json"
        if board.exists():
            _validated_board(board)
        for name in ("screening-profile.json", "screening.json"):
            path = root / STATE_DIR / name
            if path.exists():
                json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, WorkspaceStateError) as exc:
        return 1, [f"opportunity state is unreadable: {exc}"]
    manifest_path = collector_dir(root) / "output" / "export_manifest.json"
    if not manifest_path.exists():
        return 0, [f"Roles haven't been checked yet. Use {RUN_HINT}."]
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        generated = datetime.fromisoformat(str(manifest["generated_at"]).replace("Z", "+00:00"))
    except (OSError, ValueError, KeyError) as exc:
        return 1, [f"collector export manifest is unreadable: {exc}"]
    # A paused check exports too. Home shows the last one that finished, so this does as well.
    try:
        finished = home.collection_health(root)["last_success"]
        checked = datetime.fromisoformat(finished) if finished else generated
    except (OSError, ValueError, WorkspaceStateError, sqlite3.Error) as exc:
        return 1, [f"The saved role checks are unreadable: {exc}"]
    age = (now or datetime.now(UTC)) - checked.astimezone(UTC)
    last = f"Roles were last checked {checked.astimezone():%b} {checked.astimezone().day}"
    if age > STALE_AFTER:
        return 2, [*messages, f"{last}, {age.days} days ago. Use {RUN_HINT}."]
    return 0, [*messages, f"{last}."]
