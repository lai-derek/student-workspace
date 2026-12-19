"""Workspace display preferences for the app shell (0.13.0).

Theme, sidebar state, the application tracker's view, pins and manual order, and the floating
Assistant's geometry. They are view preferences only: they never change an application's
status, a record or anything sent. Stored per workspace, so they survive restarts and the
per-launch local address, in ``.student-workspace/student-workspace/ui-preferences.json``.
Older workspaces have none and read as the defaults.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .state import WorkspaceStateError, atomic_json, read_json, require_workspace, state_path, workspace_lock

FILE = "ui-preferences.json"
LOCK = "ui-preferences"
DEFAULTS: dict[str, Any] = {
    "theme": "system",
    "sidebar": "expanded",
    "tracker_view": "board",
    "tracker_pins": [],
    "tracker_order": {},
    "tracker_opened": {},
    "assistant_geometry": None,
}
_IDS = 500


def _path(root: Path) -> Path:
    return state_path(root, "student-workspace", FILE)


def _ids(value: Any, label: str) -> list[str]:
    if (
        not isinstance(value, list)
        or len(value) > _IDS
        or not all(isinstance(v, str) and len(v) <= 80 for v in value)
    ):
        raise WorkspaceStateError(f"{label} must be a short list of IDs.")
    return list(dict.fromkeys(value))


def _validate(key: str, value: Any) -> Any:
    if key == "theme":
        if value not in {"system", "light", "dark"}:
            raise WorkspaceStateError("Choose System, Light or Dark.")
    elif key == "sidebar":
        if value not in {"expanded", "collapsed"}:
            raise WorkspaceStateError("The sidebar is expanded or collapsed.")
    elif key == "tracker_view":
        if value not in {"board", "table"}:
            raise WorkspaceStateError("Choose the board or the table.")
    elif key == "tracker_pins":
        value = _ids(value, "Pins")
    elif key == "tracker_order":
        if not isinstance(value, dict) or len(value) > 40:
            raise WorkspaceStateError("The manual order is a list per column.")
        value = {str(column)[:40]: _ids(ids, "A column's order") for column, ids in value.items()}
    elif key == "tracker_opened":
        if not isinstance(value, dict) or len(value) > _IDS:
            raise WorkspaceStateError("Open times are a map of IDs to times.")
        value = {str(k)[:80]: str(v)[:40] for k, v in value.items() if isinstance(v, str)}
    elif key == "assistant_geometry":
        if value is not None:
            if not isinstance(value, dict) or set(value) - {"x", "y", "width", "height", "minimized"}:
                raise WorkspaceStateError("The Assistant's position is x, y, width and height.")
            value = {
                k: (bool(v) if k == "minimized" else max(0, min(10_000, int(v))))
                for k, v in value.items()
                if isinstance(v, (int, float, bool))
            }
    else:
        raise WorkspaceStateError(f"Unknown display preference {key}.")
    return value


def read(root: Path) -> dict[str, Any]:
    root, _ = require_workspace(root)
    stored = read_json(_path(root), {})
    result = dict(DEFAULTS)
    for key in DEFAULTS:
        if key in stored:
            try:
                result[key] = _validate(key, stored[key])
            except WorkspaceStateError:
                continue  # a damaged value falls back to its default
    result["revision"] = stored.get("revision", 0) if isinstance(stored.get("revision"), int) else 0
    return result


def update(root: Path, changes: dict[str, Any]) -> dict[str, Any]:
    """Change the named preferences only; others stay as they are."""
    root, _ = require_workspace(root)
    checked = {key: _validate(key, value) for key, value in changes.items()}
    with workspace_lock(root, LOCK):
        stored = read_json(_path(root), {})
        stored.update(checked)
        stored["revision"] = (stored.get("revision") or 0) + 1
        atomic_json(_path(root), stored)
    return read(root)
