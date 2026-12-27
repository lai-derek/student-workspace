"""Start the local app for one workspace: in the browser, or for the desktop app (`serve --app`)."""

from __future__ import annotations

import json
import os
import secrets
import socket
import sys
import threading
import traceback
import webbrowser
from collections.abc import Callable, Iterable
from contextlib import suppress
from pathlib import Path
from typing import Any, BinaryIO

import uvicorn

from ..migration import MissingPackageError, NewerDataError, migrate_workspace
from ..state import UnsupportedWorkspaceError, require_workspace
from .app import create_app
from .security import SESSION_START_PATH

# The one line `serve --app` prints on stdout, read only by the desktop app.
READY = "STUDENT-WORKSPACE-READY"
FAILED = "STUDENT-WORKSPACE-ERROR"
# How long requests in progress may finish after the desktop app closes stdin.
GRACEFUL_SECONDS = 30
# Python's default is 5 ms, and Windows rounds it up to a 15 ms tick. Every small file read would then
# wait that long for its turn while a search is busy, so a page that reads many files took 28 seconds.
SWITCH_SECONDS = 0.0005


def _bind(port: int) -> tuple[socket.socket, int]:
    # Bind first so the launch URL names the real port, then hand the socket to uvicorn.
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", port))
    return sock, sock.getsockname()[1]


def serve(
    root: Path,
    *,
    port: int = 0,
    open_browser: bool = True,
    dev_origins: Iterable[str] = (),
    announce: Callable[[str], None] = print,
) -> None:
    """Run until interrupted. Port 0 lets the system pick a free port."""
    sys.setswitchinterval(SWITCH_SECONDS)
    root, _metadata = require_workspace(root)
    sock, actual_port = _bind(port)
    token = secrets.token_urlsafe(32)
    app = create_app(root, token, port=actual_port, dev_origins=dev_origins)

    url = f"http://127.0.0.1:{actual_port}{SESSION_START_PATH}?token={token}"
    announce(f"Student Workspace is running for {root}")
    announce(f"Open: {url}")
    announce("Close this window or press Ctrl+C to stop it.")
    if open_browser:
        webbrowser.open(url)

    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
    server.run(sockets=[sock])


def prepare_launch(root: Path) -> None:
    """What the app does on each launch before showing a workspace.

    It migrates older data (backing up first), registers packages this version added, and repairs
    the references outside the program that name where it runs. It never creates agent files.
    """
    from .. import applications, diagnostics, drafting
    from ..tools import data_module, refresh_workspace, register_app_packages, registered_tools

    with suppress(Exception):
        diagnostics.prune(root)
    migrate_workspace(root)
    register_app_packages(root)
    refresh_workspace(root, create_instructions=False)

    def repair() -> None:
        # Slow (it asks Task Scheduler), so it runs beside the server.
        with suppress(Exception):
            applications.name_from_postings(root)
        with suppress(Exception):
            drafting.apply_profile(root)
        for record, *_rest in registered_tools(root):
            module = data_module(str(record.get("name")))
            hook = getattr(module, "on_launch", None)
            if hook is not None:
                try:
                    hook(root)
                except Exception:
                    traceback.print_exc()

    threading.Thread(target=repair, name="launch-repair", daemon=True).start()


def _report(line: str, payload: dict[str, Any]) -> None:
    sys.stdout.write(f"{line} {json.dumps(payload)}\n")
    sys.stdout.flush()


def _private_stdin() -> BinaryIO | None:
    """Keep the desktop app's stdin pipe to this process and give child processes NUL instead.

    The server keeps a blocking read pending on that pipe, and Git for Windows (like other MSYS
    programs) hangs at start when it inherits a pipe with a read pending.
    """
    try:
        pipe = os.fdopen(os.dup(0), "rb", buffering=0)  # os.dup makes it non-inheritable
    except OSError:
        return None
    null = os.open(os.devnull, os.O_RDONLY)
    os.dup2(null, 0)
    os.close(null)
    if sys.platform == "win32":
        import ctypes
        import msvcrt

        ctypes.windll.kernel32.SetStdHandle(-10, msvcrt.get_osfhandle(0))  # STD_INPUT_HANDLE
    return pipe


def serve_app(root: Path) -> int:
    """Run for the desktop app until it closes stdin.

    Prints one line on stdout: READY with the port and this launch's token, or FAILED with what went
    wrong. The token never appears in a command line or a log.
    """
    sys.setswitchinterval(SWITCH_SECONDS)
    stdin = _private_stdin()
    try:
        root, _metadata = require_workspace(root)
        prepare_launch(root)
    except NewerDataError as exc:
        backup = str(root / exc.backup) if exc.backup else None
        _report(FAILED, {"kind": "newer-data", "message": str(exc), "backup": backup})
        return 1
    except UnsupportedWorkspaceError as exc:
        _report(FAILED, {"kind": "earlier-version", "message": str(exc)})
        return 1
    except MissingPackageError as exc:
        _report(FAILED, {"kind": "missing-package", "message": str(exc)})
        return 1
    except Exception as exc:
        traceback.print_exc()
        _report(FAILED, {"kind": "failed", "message": str(exc) or type(exc).__name__})
        return 1

    class DesktopServer(uvicorn.Server):
        async def startup(self, sockets: list[socket.socket] | None = None) -> None:
            await super().startup(sockets)
            # Uvicorn sets started after the lifespan startup and the event loop's listener.
            if self.started and not self.should_exit:
                _report(READY, {"port": port, "token": token})

    def stop_at_end_of_input(server: uvicorn.Server) -> None:
        # The desktop app closes stdin to stop the server; so does Windows when the app crashes.
        if stdin is not None:
            with suppress(OSError, ValueError):
                stdin.read()
        server.should_exit = True

    server = None
    try:
        sock, port = _bind(0)
        with sock:
            token = secrets.token_urlsafe(32)
            app = create_app(root, token, port=port)
            config = uvicorn.Config(
                app,
                lifespan="on",
                log_level="warning",
                access_log=False,
                timeout_graceful_shutdown=GRACEFUL_SECONDS,
            )
            server = DesktopServer(config)
            threading.Thread(
                target=stop_at_end_of_input, args=(server,), name="stdin-watch", daemon=True
            ).start()
            server.run(sockets=[sock])
        if server.started:
            return 0
    except Exception, SystemExit:
        if server is not None and server.started:
            raise
        traceback.print_exc()
    _report(FAILED, {"kind": "failed", "message": "The app's local server could not start."})
    return 1
