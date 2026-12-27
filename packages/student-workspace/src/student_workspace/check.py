"""Workspace-wide check: exit 0 current, 2 stale (data version behind or a tool says so), 1 error."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from . import __version__
from .recovery import audit_workspace
from .state import WorkspaceStateError, require_workspace
from .tools import data_version, hidden_window, installed_version, registered_tools, resolve_command

OK, ERROR, STALE = 0, 1, 2
_RANK = {OK: 0, STALE: 1, ERROR: 2}


def _worst(codes: list[int]) -> int:
    return max(codes, key=lambda code: _RANK[code], default=OK)


def check_workspace(root: Path) -> dict[str, Any]:
    """Run the workspace audit and every registered tool's own check."""
    root, _metadata = require_workspace(root)
    results: list[dict[str, Any]] = []

    audit = audit_workspace(root)
    results.append(
        {
            "name": "workspace",
            "status": ERROR if audit.errors else OK,
            "detail": [f"[{f.severity}] {f.rule}: {f.path} {f.detail}" for f in audit.findings],
            # The same for the app, without what a student can't act on: a moved folder works as it is.
            "messages": [
                f"{f.detail[:1].upper()}{f.detail[1:]}" + ("" if f.path == "." else f" ({f.path})")
                for f in audit.findings
                if f.rule != "moved-workspace"
            ],
        }
    )

    for record, folder, manifest, error in registered_tools(root):
        name = str(record.get("name"))
        if manifest is None:
            results.append({"name": name, "status": ERROR, "detail": [str(error)]})
            continue
        detail: list[str] = []
        status = OK
        if not folder.is_dir():
            results.append({"name": name, "status": ERROR, "detail": [f"tool folder is missing: {folder}"]})
            continue
        try:
            version = installed_version(manifest["package"])
        except WorkspaceStateError as exc:
            results.append({"name": name, "status": ERROR, "detail": [str(exc)]})
            continue
        recorded, current = record.get("data_version"), data_version(name)
        if not isinstance(recorded, int) or isinstance(recorded, bool):
            status = ERROR
            detail.append("workspace.json has no valid data version for this tool")
        elif recorded > current:
            status = ERROR
            detail.append(f"data version {recorded} is newer than this app's {current}")
        elif recorded < current:
            status = STALE
            detail.append(
                f"data version {recorded} is behind this app's {current}; run student-workspace migrate"
            )
        if manifest["check_command"]:
            try:
                command = resolve_command(manifest["check_command"], root)
                completed = subprocess.run(
                    command, capture_output=True, text=True, check=False, **hidden_window()
                )
            except (OSError, WorkspaceStateError) as exc:
                status = ERROR
                detail.append(str(exc))
            else:
                output = (completed.stdout + completed.stderr).strip()
                if output:
                    detail.extend(output.splitlines()[-20:])
                if completed.returncode == STALE:
                    status = _worst([status, STALE])
                elif completed.returncode != OK:
                    status = ERROR
                    detail.append(f"check exited with {completed.returncode}")
        results.append({"name": name, "version": version, "status": status, "detail": detail})

    code = _worst([item["status"] for item in results])
    return {
        "schema_version": "1.0",
        "workspace": str(root),
        "version": __version__,
        "status": {OK: "current", STALE: "stale", ERROR: "error"}[code],
        "exit_code": code,
        "results": results,
    }
