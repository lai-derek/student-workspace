"""One lazy subprocess for the app's read-only opportunity screening."""

from __future__ import annotations

import json
import logging
import queue
import subprocess
import sys
from collections.abc import Callable
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from threading import Lock, Thread
from typing import Any

from student_workspace.state import WorkspaceStateError
from student_workspace.tools import hidden_window, python_command

log = logging.getLogger(__name__)
UNAVAILABLE = "Opportunity screening could not finish. Try again."
# The first screening of a large collection takes a while; past this the worker is replaced.
TIMEOUT_SECONDS = 180.0
_lock = Lock()
_process: subprocess.Popen[str] | None = None


def run(operation: str, root: Path, **options: Any) -> Any:
    """Send only paths and plain values. The worker exits when the app's pipe closes."""
    global _process
    request = json.dumps({"operation": operation, "root": str(root), "options": options})
    # Only screening requests use this lock. No app or workspace lock is held while it waits.
    with _lock:
        try:
            if _process is None:
                _process = subprocess.Popen(
                    [*python_command(), "-I", "-X", "utf8", "-m", "opportunity_discovery.screening_worker"],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    encoding="utf-8",
                    **hidden_window(),
                )
            assert _process.stdin is not None and _process.stdout is not None
            _process.stdin.write(request + "\n")
            _process.stdin.flush()
            reply = json.loads(_read_line(_process.stdout, TIMEOUT_SECONDS))
        except OSError, ValueError:
            log.warning("The opportunity screening worker did not respond.")
            if _process is not None:
                # Stop the worker before closing its pipes, so a pending read ends at EOF.
                _process.kill()
                _process.wait()
                if _process.stdin is not None:
                    with suppress(OSError):
                        _process.stdin.close()
                if _process.stdout is not None:
                    with suppress(OSError):
                        _process.stdout.close()
                _process = None
            raise WorkspaceStateError(UNAVAILABLE) from None
    if "error" in reply:
        raise WorkspaceStateError(reply["error"])
    return reply["result"]


def _read_line(stream: Any, timeout: float) -> str:
    """Read one reply line, or raise TimeoutError (an OSError) when the worker is stuck."""
    box: queue.Queue[str] = queue.Queue(maxsize=1)
    Thread(target=lambda: box.put(stream.readline()), name="screening-reply", daemon=True).start()
    try:
        return box.get(timeout=timeout)
    except queue.Empty:
        raise TimeoutError from None


def _compute(operation: str, root: str, options: dict[str, Any]) -> Any:
    from . import discovery, home, outreach, screening

    workspace = Path(root)
    if "manifest_path" in options:
        options["manifest_path"] = Path(options["manifest_path"])
    if "now" in options:
        options["now"] = datetime.fromisoformat(options["now"])
    if operation == "evaluation_candidates":
        options["since"] = datetime.fromisoformat(options["since"])
        rows, profile = home.shortlist(workspace, companies=outreach.load(workspace).companies, **options)
        return [row["candidate"] for row in rows], profile
    if operation == "explore" and screening.screening_profile_exists(workspace):
        # Saved, so each posting is read once: later visits only screen what is new or changed.
        screening.screen_collection(workspace, options["manifest_path"])
    readers: dict[str, Callable[..., Any]] = {
        "explore": discovery.list_explore,
        "explore_count": discovery.explore_count,
        "recommendations": home.recommendations,
        "posting": home.posting_lookup,
        "review_queue": screening.list_personal_feed,
    }
    return readers[operation](workspace, **options)


def main() -> None:
    for line in sys.stdin:
        try:
            result = _compute(**json.loads(line))
            reply = json.dumps({"result": result})
        except WorkspaceStateError as exc:
            reply = json.dumps({"error": str(exc)})
        except Exception:
            reply = json.dumps({"error": UNAVAILABLE})
        try:
            print(reply, flush=True)
        except BrokenPipeError:
            return


if __name__ == "__main__":
    main()
