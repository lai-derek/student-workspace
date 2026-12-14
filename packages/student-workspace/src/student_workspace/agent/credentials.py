"""Windows storage for provider connections, independent of the workspace."""

from __future__ import annotations

import json
import os
import secrets
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from ..state import WorkspaceStateError
from ..windows_protection import dpapi

# Transaction locks can span a network call. Use a separate byte for file access
# so ordinary Windows opens cannot overlap replacement or deletion.
_FILE_IO_BYTE = 1


class ConnectionStore:
    def __init__(self, root: Path):
        self.root = root.resolve()

    @property
    def folder(self) -> Path:
        local = os.environ.get("LOCALAPPDATA")
        if not local or os.name != "nt":
            raise WorkspaceStateError("AI connection storage requires Windows Local AppData.")
        base = Path(local).resolve()
        folder = (base / "Student Workspace" / "AI").resolve()
        if (
            not folder.is_relative_to(base)
            or folder.is_relative_to(self.root)
            or self.root.is_relative_to(folder)
        ):
            raise WorkspaceStateError("The AI connection must be stored outside the workspace.")
        return folder

    @contextmanager
    def lock(self) -> Iterator[None]:
        folder = self.folder
        folder.mkdir(parents=True, exist_ok=True)
        with self._byte_lock(folder, 0):
            yield

    @staticmethod
    @contextmanager
    def _byte_lock(folder: Path, offset: int) -> Iterator[None]:
        # Windows releases the byte lock even if the process is interrupted.
        import msvcrt

        with (folder / "connection.lock").open("a+b") as handle:
            deadline = time.monotonic() + 35
            handle.seek(offset)
            while True:
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise WorkspaceStateError("Another AI connection operation is in progress.") from None
                    time.sleep(0.05)
            try:
                yield
            finally:
                handle.seek(offset)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)

    def read(self, name: str) -> dict[str, Any]:
        try:
            folder = self.folder
            with self._byte_lock(folder, _FILE_IO_BYTE):
                raw = (folder / name).read_bytes()
        except FileNotFoundError:
            return {}
        except OSError:
            raise WorkspaceStateError(
                "The saved AI connection could not be accessed. Check local app data permissions."
            ) from None
        try:
            result = json.loads(dpapi(raw, protect=False))
            if not isinstance(result, dict):
                raise ValueError
        except ValueError, OSError:
            raise WorkspaceStateError(
                "The saved AI connection could not be read. Connect it again."
            ) from None
        return result

    def write(self, name: str, record: dict[str, Any]) -> None:
        path = self.folder / name
        temporary = path.with_suffix("." + secrets.token_hex(8) + ".tmp")
        try:
            try:
                temporary.write_bytes(dpapi(json.dumps(record).encode(), protect=True))
                with self._byte_lock(path.parent, _FILE_IO_BYTE):
                    os.replace(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)
        except PermissionError:
            raise WorkspaceStateError(
                "The AI connection could not be saved. Check local app data permissions."
            ) from None

    def delete(self, name: str) -> None:
        folder = self.folder
        try:
            with self._byte_lock(folder, _FILE_IO_BYTE):
                (folder / name).unlink(missing_ok=True)
        except FileNotFoundError:
            pass
        except PermissionError:
            raise WorkspaceStateError(
                "The AI connection could not be removed. Check local app data permissions."
            ) from None
