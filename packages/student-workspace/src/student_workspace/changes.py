"""One path for changing a tool's records: propose, confirm or cancel, undo.

A tool prepares a change to one record in a file it owns. The core decides
whether the change needs the student's confirmation, binds that confirmation to
the exact proposed record and the revision it was based on, writes it under a
lock, and keeps the previous record so the change can be undone without touching
any other record in the file.

A record file is JSON: `{"schema_version": "1.0", "records": {ID: RECORD}, "custom": {}}`.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from .context import autosave_enabled, providers
from .state import (
    STATE_DIR,
    WorkspaceStateError,
    atomic_json,
    read_json,
    require_object,
    require_string,
    require_workspace,
    secure_workspace_path,
    state_file,
    state_path,
    utc_now,
)
from .tools import registered_tools

SCHEMA_VERSION = "1.0"
STATUSES = ("proposed", "applying", "applied", "cancelled", "undone")
LOCK_WAIT_SECONDS = 5.0
_CHANGE_ID = re.compile(r"chg_[0-9a-f]{12}")
RECORD_KEY = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")


@dataclass(frozen=True)
class PreparedChange:
    """What a tool's `prepare_change` returns."""

    path: str
    record_id: str
    record: dict[str, Any] | None  # the new record, or None to remove it
    summary: str
    scope: str
    consequential: bool = True  # False only for what may be saved without asking after opt-in


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def read_record_file(path: Path) -> dict[str, Any]:
    document = read_json(path, {"schema_version": SCHEMA_VERSION, "records": {}, "custom": {}})
    if document.get("schema_version") != SCHEMA_VERSION:
        raise WorkspaceStateError(f"unsupported record file version: {path.name}")
    records = require_object(document.get("records"), f"{path.name} records")
    for key, value in records.items():
        if not RECORD_KEY.fullmatch(key):
            raise WorkspaceStateError(f"{path.name} has an invalid record id: {key}")
        require_object(value, f"{path.name} record {key}")
    return document


@contextmanager
def _lock(root: Path) -> Iterator[None]:
    path = state_file(root, "student-workspace", "changes.lock", create=True)
    deadline = time.monotonic() + LOCK_WAIT_SECONDS
    while True:
        try:
            handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
            break
        except (FileExistsError, PermissionError) as exc:  # Windows denies a lock that is being deleted.
            if time.monotonic() >= deadline:
                raise WorkspaceStateError(
                    "another change is being saved; remove "
                    f"{STATE_DIR}/student-workspace/changes.lock only if no operation is running"
                ) from exc
            time.sleep(0.05)
    try:
        os.write(handle, str(os.getpid()).encode())
        os.close(handle)
        yield
    finally:
        path.unlink(missing_ok=True)


def _change_path(root: Path, change_id: str) -> Path:
    if not _CHANGE_ID.fullmatch(change_id):
        raise WorkspaceStateError(f"not a change id: {change_id}")
    return state_file(root, "student-workspace/changes", f"{change_id}.json")


def _binding(change: dict[str, Any]) -> str:
    """Identifies exactly what the student is asked to approve."""
    return _digest(
        [change[key] for key in ("tool", "kind", "path", "record_id", "before", "after", "summary", "scope")]
    )


def read_change(root: Path, change_id: str) -> dict[str, Any]:
    root, _metadata = require_workspace(root)
    path = _change_path(root, change_id)
    try:
        change = require_object(json.loads(path.read_text(encoding="utf-8")), f"change record {change_id}")
    except FileNotFoundError as exc:
        raise WorkspaceStateError(f"no such change: {change_id}") from exc
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise WorkspaceStateError(f"could not read change record {change_id}: {exc}") from exc
    if not change:
        raise WorkspaceStateError(f"change record is incomplete: {change_id}")
    if change.get("schema_version") != SCHEMA_VERSION or change.get("status") not in STATUSES:
        raise WorkspaceStateError(f"unsupported change record: {change_id}")
    try:
        intact = change["change_id"] == change_id and change["binding"] == _binding(change)
    except KeyError as exc:
        raise WorkspaceStateError(f"change record is incomplete: {change_id}") from exc
    if not intact:
        raise WorkspaceStateError(f"change record was edited after it was proposed: {change_id}")
    require_string(change.get("proposed_at"), f"change record {change_id} proposed_at")
    return change


def list_changes(
    root: Path, *, status: str | None = None, limit: int | None = None, warnings: list[str] | None = None
) -> list[dict[str, Any]]:
    """Saved changes, newest first."""
    root, _metadata = require_workspace(root)
    folder = state_path(root, "student-workspace", "changes")
    changes = []
    for path in sorted(folder.glob("chg_*.json")):
        try:
            changes.append(read_change(root, path.stem))
        except WorkspaceStateError as exc:
            if warnings is None:
                raise
            warnings.append(f"Skipped {path.name}: {exc}")
    changes.sort(key=lambda item: (item["proposed_at"], item["change_id"]), reverse=True)
    return [item for item in changes if status is None or item["status"] == status][:limit]


def _record_path(root: Path, tool: str, relative: str) -> Path:
    """The change may only touch a file inside the folders its tool declares it owns."""
    for record, _folder, manifest, error in registered_tools(root):
        if record.get("name") != tool:
            continue
        if manifest is None:
            raise WorkspaceStateError(f"{tool} manifest is unreadable: {error}")
        parts = PurePosixPath(relative)
        for owned in manifest["owned_paths"]:
            if parts.is_relative_to(PurePosixPath(owned.rstrip("/"))) and parts.suffix == ".json":
                base = root.joinpath(*PurePosixPath(owned.rstrip("/")).parts)
                return secure_workspace_path(root, base, root.joinpath(*parts.parts), "record file")
        raise WorkspaceStateError(f"{tool} does not own {relative}")
    raise WorkspaceStateError(f"tool is not registered: {tool}")


def _current(path: Path, record_id: str) -> dict[str, Any] | None:
    record: dict[str, Any] | None = read_record_file(path)["records"].get(record_id)
    return record


def _write(path: Path, record_id: str, record: dict[str, Any] | None) -> None:
    document = read_record_file(path)
    if record is None:
        document["records"].pop(record_id, None)
    else:
        document["records"][record_id] = record
    atomic_json(path, document)


def _apply(root: Path, change: dict[str, Any], *, origin: str) -> dict[str, Any]:
    """Write the approved record; the caller holds the lock."""
    path = _record_path(root, change["tool"], change["path"])
    current = _current(path, change["record_id"])
    # An interrupted apply may already have written the record.
    resumed = change["status"] == "applying" and current == change["after"]
    if not resumed and current != change["before"]:
        raise WorkspaceStateError(
            "the record changed after this was proposed; nothing was saved. "
            "Show the student the current record and propose the change again"
        )
    log = _change_path(root, change["change_id"])
    if not resumed:
        atomic_json(log, {**change, "status": "applying"})
        _write(path, change["record_id"], change["after"])
    change = {**change, "status": "applied", "applied_at": utc_now(), "origin": origin}
    atomic_json(log, change)
    return change


def propose(root: Path, tool: str, kind: str, payload: Any) -> dict[str, Any]:
    """Prepare a change. It is saved now only if it is not consequential and the student opted in."""
    root, metadata = require_workspace(root)
    found, problems = providers(root)
    provider = next((item for item in found if item.tool == tool), None)
    if provider is None:
        detail = next((item["error"] for item in problems if item["tool"] == tool), "it is not available")
        raise WorkspaceStateError(f"cannot change {tool} records: {detail}")
    kinds = getattr(provider.module, "CHANGE_KINDS", ())
    if kind not in kinds:
        raise WorkspaceStateError(f"{tool} has no change {kind!r}; it has {', '.join(kinds) or 'none'}")
    with _lock(root):
        try:
            prepared = provider.module.prepare_change(root, kind, require_object(payload, "change payload"))
        except WorkspaceStateError:
            raise
        except ValueError as exc:
            raise WorkspaceStateError(str(exc)) from exc
        if (
            not isinstance(prepared, PreparedChange)
            or not isinstance(prepared.consequential, bool)
            or not isinstance(prepared.record_id, str)
            or not RECORD_KEY.fullmatch(prepared.record_id)
        ):
            raise WorkspaceStateError(f"{tool} returned an invalid change")
        if prepared.record is not None:
            require_object(prepared.record, "proposed record")
        path = _record_path(root, tool, require_string(prepared.path, "proposed record path"))
        before = _current(path, prepared.record_id)
        if before == prepared.record:
            return {
                "status": "unchanged",
                "summary": "The saved record already says this.",
                "change_id": None,
            }
        change: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "change_id": "chg_" + secrets.token_hex(6),
            "tool": tool,
            "kind": kind,
            "path": prepared.path,
            "record_id": prepared.record_id,
            "before": before,
            "after": prepared.record,
            "summary": require_string(prepared.summary, "change summary"),
            "scope": require_string(prepared.scope, "change scope"),
            "consequential": prepared.consequential,
            "status": "proposed",
            "proposed_at": utc_now(),
        }
        change["binding"] = _binding(change)
        atomic_json(_change_path(root, change["change_id"]), change)
        if not prepared.consequential and autosave_enabled(metadata):
            return _apply(root, change, origin="autosaved")
    return change


def confirm(root: Path, change_id: str, *, reply: str) -> dict[str, Any]:
    """Apply a proposed change after the student's explicit reply, which is kept with it."""
    root, _metadata = require_workspace(root)
    reply = require_string(reply, "the student's reply")
    if reply.strip().casefold().rstrip(".!") not in {"yes", "confirm", "i confirm"}:
        raise WorkspaceStateError("the student's reply must explicitly say Yes or Confirm")
    with _lock(root):
        change = read_change(root, change_id)
        if change["status"] not in {"proposed", "applying"}:
            raise WorkspaceStateError(f"{change_id} is already {change['status']}")
        return _apply(root, {**change, "reply": reply[:1000]}, origin="confirmed")


def cancel(root: Path, change_id: str) -> dict[str, Any]:
    root, _metadata = require_workspace(root)
    with _lock(root):
        change = read_change(root, change_id)
        if change["status"] != "proposed":
            raise WorkspaceStateError(f"{change_id} is already {change['status']}")
        change = {**change, "status": "cancelled", "cancelled_at": utc_now()}
        atomic_json(_change_path(root, change_id), change)
        return change


def undo(root: Path, change_id: str) -> dict[str, Any]:
    """Put the previous record back; other records in the file are left as they are."""
    root, _metadata = require_workspace(root)
    with _lock(root):
        change = read_change(root, change_id)
        if change["status"] not in {"applied", "applying"}:
            raise WorkspaceStateError(f"{change_id} is {change['status']}; there is nothing to undo")
        path = _record_path(root, change["tool"], change["path"])
        current = _current(path, change["record_id"])
        if current == change["after"]:
            _write(path, change["record_id"], change["before"])
        elif current != change["before"]:
            raise WorkspaceStateError(
                f"{change['record_id']} changed again after {change_id}; undo the newer change first"
            )
        change = {**change, "status": "undone", "undone_at": utc_now()}
        atomic_json(_change_path(root, change_id), change)
        return change


def set_autosave(root: Path, enabled: bool) -> None:
    """Record the student's one-time choice in workspace.json, keeping its other settings."""
    root, _metadata = require_workspace(root)
    with _lock(root):
        path = root / STATE_DIR / "workspace.json"
        metadata = read_json(path, {})
        settings = metadata.setdefault("custom", {}).setdefault("context", {})
        require_object(settings, "workspace custom.context")["autosave_tentative_plans"] = enabled
        atomic_json(path, metadata)
