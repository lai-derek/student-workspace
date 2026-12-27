"""Saving a file the student asked for in their Downloads folder.

The app does this itself because the desktop window's own browser download can stop and ask, or do
nothing without saying so.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

from .state import WorkspaceStateError


def folder() -> Path:
    """The Downloads folder, where Windows says it is: it may have been moved."""
    if sys.platform == "win32":
        import winreg

        key = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as handle:
                value = winreg.QueryValueEx(handle, "{374DE290-123F-4565-9164-39C4925E467B}")[0]
            return Path(os.path.expandvars(value))
        except OSError:
            pass
    return Path.home() / "Downloads"


def _clean(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|\x00-\x1f]', "-", name).strip(" .")


def save(name: str, content: bytes) -> str:
    """Write the file and return the name it got. A file already there is never replaced."""
    path = Path(_clean(name) or "download")
    stem = path.stem[:150]
    try:
        folder().mkdir(parents=True, exist_ok=True)
        for number in range(1000):
            target = folder() / f"{stem}{f' ({number})' if number else ''}{path.suffix}"
            try:
                with target.open("xb") as file:
                    file.write(content)
            except FileExistsError:
                continue
            return target.name
    except OSError as error:
        raise WorkspaceStateError(f"The file couldn't be saved in Downloads ({error.strerror}).") from error
    raise WorkspaceStateError("Downloads already has many files with this name.")


def show(name: str) -> None:
    """Open Downloads with this file selected."""
    path = folder() / _clean(name)
    if not path.is_file():
        raise WorkspaceStateError("That file is no longer in Downloads.")
    if sys.platform == "win32":
        subprocess.Popen(f'explorer /select,"{path}"')
    else:
        opener = "open" if sys.platform == "darwin" else "xdg-open"
        subprocess.Popen([opener, str(path.parent)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
