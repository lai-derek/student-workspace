"""The web search (Exa) key: saved on this device outside the workspace, or EXA_API_KEY.

The key is stored the way the AI provider's credentials are: encrypted with Windows DPAPI in
`%LOCALAPPDATA%\\Student Workspace\\AI`, never in the workspace, a log or a run. The
EXA_API_KEY environment variable, when set, overrides the saved key. Both are read at the
moment of use, so a key saved in Settings is used without a restart.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Literal

from student_workspace.state import WorkspaceStateError

ENV_KEY = "EXA_API_KEY"
RECORD = "web-search.json"
Source = Literal["environment", "settings"]

_lock = threading.Lock()


def _store(root: Path):  # type: ignore[no-untyped-def]
    from student_workspace.agent.credentials import ConnectionStore

    # The store checks that its folder is outside this workspace.
    return ConnectionStore(root)


def valid(key: str) -> bool:
    return bool(key) and len(key) <= 256 and all(ch.isascii() and not ch.isspace() for ch in key)


def saved_key(root: Path) -> str:
    try:
        value = _store(root).read(RECORD).get("key")
    except WorkspaceStateError:
        return ""
    return value if isinstance(value, str) and valid(value) else ""


def search_key(root: Path) -> str:
    """The key to use now: EXA_API_KEY when set, otherwise the one saved in Settings."""
    return os.environ.get(ENV_KEY, "").strip() or saved_key(root)


def key_source(root: Path) -> Source | None:
    if os.environ.get(ENV_KEY, "").strip():
        return "environment"
    return "settings" if saved_key(root) else None


def save_key(root: Path, key: str) -> None:
    key = key.strip()
    if not valid(key):
        raise WorkspaceStateError("Enter a valid Exa API key.")
    store = _store(root)
    with _lock, store.lock():
        store.write(RECORD, {"key": key})


def remove_key(root: Path) -> None:
    store = _store(root)
    with _lock, store.lock():
        store.delete(RECORD)
