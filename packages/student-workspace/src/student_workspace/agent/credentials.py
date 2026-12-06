"""Windows storage for provider connections, independent of the workspace."""

from __future__ import annotations

import ctypes
import json
import os
import secrets
import time
from collections.abc import Iterator
from contextlib import contextmanager
from ctypes import wintypes
from pathlib import Path
from typing import Any

from ..state import WorkspaceStateError


class Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.c_void_p)]


def dpapi(data: bytes, *, protect: bool) -> bytes:
    if os.name != "nt":
        raise WorkspaceStateError("AI connection storage requires Windows.")
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    buffer = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.addressof(buffer))
    result = Blob()
    operation = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    operation.argtypes = [
        ctypes.POINTER(Blob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(Blob),
    ]
    operation.restype = wintypes.BOOL
    if not operation(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise WorkspaceStateError("Windows could not access this AI connection. Connect it again.")
    try:
        return ctypes.string_at(result.pbData, result.cbData)
    finally:
        kernel.LocalFree(result.pbData)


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
        # Windows releases the byte lock even if the process is interrupted.
        import msvcrt

        folder.mkdir(parents=True, exist_ok=True)
        with (folder / "connection.lock").open("a+b") as handle:
            deadline = time.monotonic() + 35
            handle.seek(0)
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
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)

    def read(self, name: str) -> dict[str, Any]:
        try:
            raw = (self.folder / name).read_bytes()
        except FileNotFoundError:
            return {}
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
            temporary.write_bytes(dpapi(json.dumps(record).encode(), protect=True))
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    def delete(self, name: str) -> None:
        (self.folder / name).unlink(missing_ok=True)
