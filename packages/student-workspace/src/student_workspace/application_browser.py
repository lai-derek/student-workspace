"""The application browser runs on its own thread and accepts explicit local app commands."""

from __future__ import annotations

from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from queue import Empty, Queue
from threading import Lock, Thread
from typing import Any

from playwright.sync_api import BrowserContext, Error, sync_playwright

from . import drafting, form_browser
from .agent.provider import OpenAI
from .agent.runner import Source
from .form_fill import ApplicationForm
from .state import WorkspaceStateError


@dataclass
class Command:
    operation: str
    identifier: str
    binding: str
    selection: tuple[Source, str] | None
    result: Future[dict[str, Any]]


class ApplicationBrowser:
    def __init__(self, root: Path):
        self.root = root
        self.commands: Queue[Command] = Queue()
        self.lock = Lock()
        self.worker: Thread | None = None
        self.identifier: str | None = None

    def call(
        self,
        operation: str,
        identifier: str,
        binding: str = "",
        selection: tuple[Source, str] | None = None,
    ) -> dict[str, Any]:
        with self.lock:
            if self.worker is None or not self.worker.is_alive():
                if operation != "start":
                    if operation in {"status", "close", "shutdown"}:
                        return {"state": "closed"}
                    raise WorkspaceStateError("Open this confirmed package in the application browser first.")
                self.worker = Thread(target=self._run, name="application-browser", daemon=True)
                self.worker.start()
            future: Future[dict[str, Any]] = Future()
            self.commands.put(Command(operation, identifier, binding, selection, future))
        try:
            return future.result(timeout=200)
        except FutureTimeout:
            raise WorkspaceStateError("The browser is still working. Check its current status.") from None

    def submit_by_id(self, binding: str) -> dict[str, Any]:
        identifier = self.identifier
        if identifier is None:
            raise WorkspaceStateError("Open a confirmed application package in the browser first.")
        return self.call("submit", identifier, binding)

    def shutdown(self) -> None:
        with suppress(WorkspaceStateError):
            self.call("shutdown", "")

    def _run(self) -> None:
        with sync_playwright() as playwright:
            context: BrowserContext | None = None
            session: ApplicationForm | None = None
            try:
                while True:
                    if session:
                        with suppress(Error, OSError, WorkspaceStateError):
                            if not session.page.is_closed():
                                session.page.wait_for_timeout(25)
                            session.tick()
                    try:
                        cmd = self.commands.get(timeout=0.16)
                    except Empty:
                        continue
                    try:
                        if cmd.operation == "start":
                            drafting.confirmed(self.root, cmd.identifier, cmd.binding)
                            if session:
                                session.gate.close()
                                session = None
                            if context is not None:
                                with suppress(Error):
                                    context.close()
                            context, channel = form_browser.launch(playwright, self.root)
                            selection = cmd.selection
                            if selection and not OpenAI(self.root).status()[selection[0]]:
                                selection = None
                            session = ApplicationForm(
                                self.root, context, channel, cmd.identifier, cmd.binding, selection
                            )
                            self.identifier = cmd.identifier
                            response = session.open()
                        elif cmd.operation in {"close", "shutdown"}:
                            if session and (
                                cmd.operation == "shutdown" or session.identifier == cmd.identifier
                            ):
                                session.gate.close()
                                session = None
                                self.identifier = None
                                if context:
                                    with suppress(Error):
                                        context.close()
                                    context = None
                            response = {"state": "closed"}
                        elif session is None or session.identifier != cmd.identifier:
                            if cmd.operation != "status":
                                raise WorkspaceStateError(
                                    "Open this confirmed package in the application browser first."
                                )
                            response = {"state": "closed"}
                        elif cmd.operation == "status":
                            response = dict(session.state)
                        else:
                            if cmd.binding != session.binding:
                                raise WorkspaceStateError("The confirmed package changed. Open it again.")
                            if cmd.operation == "submit":
                                response = session.submit()
                            elif cmd.operation == "record":
                                response = session.record_student()
                            else:
                                response = session.recheck()
                    except (WorkspaceStateError, Error, OSError, ValueError) as exc:
                        issue = (
                            exc
                            if isinstance(exc, WorkspaceStateError)
                            else WorkspaceStateError(
                                "The browser could not complete this step. Inspect the form and recheck."
                            )
                        )
                        cmd.result.set_exception(issue)
                    except Exception:
                        cmd.result.set_exception(
                            WorkspaceStateError("The application browser could not complete this step.")
                        )
                    else:
                        cmd.result.set_result(response)
                    if cmd.operation == "shutdown":
                        return
            finally:
                self.identifier = None
                if context:
                    with suppress(Error):
                        context.close()


_browsers: dict[Path, ApplicationBrowser] = {}
_registry_lock = Lock()


def browser_for(root: Path) -> ApplicationBrowser:
    key = root.resolve()
    with _registry_lock:
        if key not in _browsers:
            _browsers[key] = ApplicationBrowser(key)
        return _browsers[key]
