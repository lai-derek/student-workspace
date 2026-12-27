"""Generic, validated helpers for a private student workspace.

Tools use these helpers to read and write their own state below an initialized
workspace root. Nothing here knows about any particular tool.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

STATE_DIR = ".student-workspace"
# 2.0 is the desktop app's workspace (0.6.0 and later). Earlier workspaces are not supported.
WORKSPACE_SCHEMA_VERSION = "2.0"
STATE_SCHEMA_VERSION = "1.0"
SAFE_ID = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}$")


class WorkspaceStateError(ValueError):
    """Private workspace state or input failed validation."""


class UnsupportedWorkspaceError(WorkspaceStateError):
    """A workspace made before 0.6.0, which this app does not open."""


EARLIER_WORKSPACE = (
    "This workspace was made by a version of Student Workspace before 0.6.0, "
    "which this app doesn't support. Nothing in it was changed."
)


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


def require_object(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise WorkspaceStateError(f"{path} must be an object")
    return value


def require_string(value: Any, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise WorkspaceStateError(f"{path} must be a non-empty string")
    return value


def require_string_array(value: Any, path: str, *, nonempty: bool = False) -> list[str]:
    if not isinstance(value, list) or (nonempty and not value):
        qualifier = "non-empty " if nonempty else ""
        raise WorkspaceStateError(f"{path} must be a {qualifier}string array")
    if not all(isinstance(item, str) and item.strip() for item in value):
        raise WorkspaceStateError(f"{path} must be a string array")
    return value


def require_timestamp(value: Any, path: str) -> str:
    timestamp = require_string(value, path)
    try:
        parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    except ValueError as exc:
        raise WorkspaceStateError(f"{path} must be an ISO-8601 timestamp") from exc
    if parsed.tzinfo is None:
        raise WorkspaceStateError(f"{path} must include a UTC offset or Z")
    return timestamp


def parse_timestamp(value: Any, path: str) -> datetime:
    timestamp = require_timestamp(value, path)
    return datetime.fromisoformat(timestamp.replace("Z", "+00:00")).astimezone(UTC)


def merge_custom(existing: Any, incoming: Any, path: str) -> dict[str, Any]:
    """Recursively merge extension objects without discarding unknown nested data."""
    before = require_object(existing, f"{path}.existing")
    after = require_object(incoming, f"{path}.incoming")
    merged: dict[str, Any] = dict(before)
    for key, value in after.items():
        if isinstance(merged.get(key), dict) and isinstance(value, dict):
            merged[key] = merge_custom(merged[key], value, f"{path}.{key}")
        else:
            merged[key] = value
    return merged


def secure_workspace_path(root: Path, allowed_root: Path, path: Path, label: str) -> Path:
    """Reject lexical escapes, resolved escapes, and every symlink or junction component."""
    root = root.absolute()
    allowed_root = allowed_root.absolute()
    candidate = path.absolute()
    try:
        allowed_root.relative_to(root)
        candidate.relative_to(allowed_root)
        workspace_relative = candidate.relative_to(root)
    except ValueError as exc:
        raise WorkspaceStateError(f"{label} is outside its allowed workspace directory") from exc

    current = root
    for part in workspace_relative.parts:
        current = current / part
        if current.is_symlink() or current.is_junction():
            raise WorkspaceStateError(f"{label} contains a symlink component: {current}")

    resolved_allowed = allowed_root.resolve(strict=False)
    # The last part is known not to be a link, so only its folder is resolved. A file being replaced
    # briefly resolves to a `\\?\` or deleted-file path on Windows, which looked like an escape.
    if not candidate.name.strip(" ."):
        raise WorkspaceStateError(f"{label} is outside its allowed workspace directory")
    resolved_candidate = candidate.parent.resolve(strict=False) / candidate.name
    try:
        resolved_allowed.relative_to(root.resolve(strict=False))
        resolved_candidate.relative_to(resolved_allowed)
    except ValueError as exc:
        raise WorkspaceStateError(f"{label} resolves outside its allowed workspace directory") from exc
    return candidate


def state_path(root: Path, *parts: str) -> Path:
    """A path below the workspace's private state folder, checked for escapes."""
    base = root / STATE_DIR
    return secure_workspace_path(root, base, base.joinpath(*parts), "workspace state")


def state_file(root: Path, folder: str, name: str, *, create: bool = False) -> Path:
    """A file that other processes may create, replace or delete at any moment.

    Windows can resolve such a file to a `\\\\?\\` or deleted-file path, which looks like an
    escape, so the folder is checked and the file itself is only checked for being a link.
    """
    if create:
        (root / STATE_DIR / folder).mkdir(parents=True, exist_ok=True)
    path = state_path(root, *folder.split("/")) / name
    if path.name != name or path.is_symlink():
        raise WorkspaceStateError(f"workspace state contains an unsafe file: {folder}/{name}")
    return path


LINK_NEEDED = "That isn't a web address. Paste the link, such as https://example.com/jobs/123."


def typed_url(value: str) -> str:
    """A web address as people type it, with https:// in front of "example.com/jobs/123"."""
    value = value.strip()
    return f"https://{value}" if re.match(r"[\w-]+(?:\.[\w-]+)+(?:[/?#]|$)", value) else value


def valid_url(value: str) -> bool:
    """An absolute HTTP(S) URL with a host and no spaces."""
    try:
        parsed = urlsplit(value)
        _port = parsed.port
    except ValueError:
        return False
    return parsed.scheme in {"http", "https"} and bool(parsed.hostname) and not re.search(r"\s", value)


LOCK_WAIT_SECONDS = 10.0


@contextmanager
def workspace_lock(root: Path, name: str, *, wait: float = LOCK_WAIT_SECONDS) -> Iterator[None]:
    """One writer at a time across threads and processes.

    The system drops the lock if the process dies, so an interrupted write never blocks the next.
    """
    path = state_file(root, "cache", f"{name}.lock", create=True)
    handle = os.open(path, os.O_RDWR | os.O_CREAT)
    try:
        deadline = time.monotonic() + wait
        while True:
            try:
                if sys.platform == "win32":
                    import msvcrt

                    msvcrt.locking(handle, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if time.monotonic() >= deadline:
                    raise WorkspaceStateError("another change is being saved; try again in a moment") from exc
                time.sleep(0.02)
        yield  # closing the handle releases the lock
    finally:
        os.close(handle)


def replace_file(temporary: Path, path: Path) -> None:
    """Put `temporary` in place of `path`. Windows refuses while the file is being read, so wait briefly."""
    for attempt in range(20):
        try:
            os.replace(temporary, path)
            return
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.05)


def atomic_json(path: Path, document: dict[str, Any]) -> None:
    atomic_bytes(path, (json.dumps(document, indent=2, sort_keys=True) + "\n").encode("utf-8"))


def _staging(path: Path) -> Path:
    """A new staging file beside `path`, with a short fixed-length name of its own.

    It is created exclusively, so no writer shares it, and its name never depends on the
    target's, so a target with a long name still has room for it.
    """
    return path.with_name(f".sw-{secrets.token_hex(8)}.tmp")


def _publish(temporary: Path, path: Path, write: Callable[[], None]) -> None:
    """Replace `path` with the staging file once `write` has filled it.

    On failure the staging file is removed when it can be, and the original error is the
    one raised: a staging file another program still holds is left behind instead.
    """
    try:
        write()
        replace_file(temporary, path)
    except BaseException:
        with suppress(OSError):
            temporary.unlink()
        raise


def atomic_bytes(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = _staging(path)
    handle = open(temporary, "xb")  # noqa: SIM115 - closed in `write`, before the file is replaced

    def write() -> None:
        with handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())

    _publish(temporary, path, write)


def atomic_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = _staging(path)
    handle = open(temporary, "x", encoding="utf-8", newline="\n")  # noqa: SIM115 - closed in `write`

    def write() -> None:
        with handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())

    _publish(temporary, path, write)


def read_json(path: Path, default: dict[str, Any]) -> dict[str, Any]:
    if not path.exists():
        return default
    try:
        return require_object(json.loads(read_bytes(path).decode("utf-8")), str(path))
    except (OSError, json.JSONDecodeError) as exc:
        raise WorkspaceStateError(f"could not read {path}: {exc}") from exc


def read_bytes(path: Path) -> bytes:
    """Read a file that may be replaced at any moment. Windows refuses readers while that happens, so
    wait briefly, as writers do in `replace_file`."""
    for attempt in range(20):
        try:
            return path.read_bytes()
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.05)
    raise AssertionError("unreachable")


def require_workspace(root: Path) -> tuple[Path, dict[str, Any]]:
    """Resolve an initialized workspace and validate its machine metadata."""
    root = Path(root).expanduser().resolve()
    metadata = read_json(root / STATE_DIR / "workspace.json", {})
    if metadata.get("schema_version") == "1.0":
        raise UnsupportedWorkspaceError(EARLIER_WORKSPACE)
    if metadata.get("schema_version") != WORKSPACE_SCHEMA_VERSION:
        raise WorkspaceStateError(f"{root} is not an initialized schema-{WORKSPACE_SCHEMA_VERSION} workspace")
    require_object(metadata.get("custom", {}), f"{STATE_DIR}/workspace.json.custom")
    if not isinstance(metadata.get("private_state_root"), str):
        raise WorkspaceStateError("workspace metadata private_state_root must be a string")
    tools = metadata.get("tools", [])
    if not isinstance(tools, list) or not all(isinstance(item, dict) for item in tools):
        raise WorkspaceStateError("workspace metadata tools must be an object array")
    return root, metadata


def write_checkpoint(
    root: Path,
    *,
    operation: str,
    operation_id: str,
    status: str,
    completed_steps: list[str],
    exact_next_action: str,
    input_sha256: str | None,
    error: str | None = None,
) -> Path:
    """Record the latest operation so an interrupted step can be resumed by hand."""
    path = root / STATE_DIR / "checkpoint.json"
    existing = read_json(path, {})
    custom = existing.get("custom", {})
    require_object(custom, f"{STATE_DIR}/checkpoint.json.custom")
    document: dict[str, Any] = {
        "schema_version": STATE_SCHEMA_VERSION,
        "operation": operation,
        "operation_id": operation_id,
        "status": status,
        "updated_at": utc_now(),
        "completed_steps": completed_steps,
        "exact_next_action": exact_next_action,
        "input_sha256": input_sha256,
        "custom": custom,
    }
    if error:
        document["error"] = error[:1000]
    atomic_json(path, document)
    return path


def counted(number: int, noun: str) -> str:
    """A count with its noun: 1 step, 3 steps."""
    return f"{number} {noun}{'' if number == 1 else 's'}"
