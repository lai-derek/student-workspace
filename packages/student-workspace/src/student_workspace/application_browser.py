"""The application browser runs on its own thread and accepts explicit local app commands."""

from __future__ import annotations

import time
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from queue import Empty, Queue
from threading import Lock, Thread
from typing import Any

from playwright.sync_api import BrowserContext, Error, Page, sync_playwright

from . import applications, diagnostics, drafting, form_browser, form_scan, scout
from .agent.provider import Provider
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
        self.showing = False  # Whether a browser window is open now.

    def call(
        self,
        operation: str,
        identifier: str,
        binding: str = "",
        selection: tuple[Source, str] | None = None,
    ) -> dict[str, Any]:
        with self.lock:
            if self.worker is None or not self.worker.is_alive():
                if operation not in {"start", "open"}:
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

    def scan(self, identifier: str) -> tuple[list[dict[str, Any]], bool]:
        """Read the form on the page the student opened, and perhaps signed in to, in the app's browser."""
        result = self.call("scan", identifier)
        return result["fields"], result["fee"]

    def is_open(self) -> bool:
        """Whether the application browser has a window open, as during form filling."""
        return self.worker is not None and self.worker.is_alive() and self.showing

    def shutdown(self) -> None:
        with suppress(WorkspaceStateError):
            self.call("shutdown", "")

    def _run(self) -> None:
        with sync_playwright() as playwright:
            context: BrowserContext | None = None
            channel = ""
            session: ApplicationForm | None = None
            # A page the student opened to sign in. The app only reads it when the student asks for a scan.
            opened: tuple[str, Page] | None = None
            try:
                while True:
                    if session:
                        with suppress(Error, OSError, WorkspaceStateError):
                            if not session.page.is_closed():
                                session.page.wait_for_timeout(25)
                            session.tick()
                    # The student may have closed the window themselves.
                    self.showing = context is not None and bool(context.pages)
                    try:
                        cmd = self.commands.get(timeout=0.16)
                    except Empty:
                        continue
                    response: dict[str, Any]
                    self.showing = self.showing or cmd.operation in {"start", "open"}
                    t0 = time.monotonic()
                    try:
                        if cmd.operation in {"start", "open"} and context is not None:
                            # The student may have closed the browser window since it was opened.
                            try:
                                if not context.pages:
                                    context.new_page()
                            except Error:
                                context = None
                        if cmd.operation == "open":
                            link = applications.find_application(self.root, cmd.identifier)["link"]
                            if not link or drafting._origin(link) is None:
                                raise WorkspaceStateError("Save the application's full form URL first.")
                            if session:
                                session.close(keep_page=True)
                                session = None
                                self.identifier = None
                            if context is None:
                                scout.release(self.root)
                                context, channel = form_browser.launch(playwright, self.root)
                            page = context.pages[0] if context.pages else context.new_page()
                            page.goto(link, wait_until="domcontentloaded", timeout=15_000)
                            opened = (cmd.identifier, page)
                            response = {
                                "state": "sign_in",
                                "browser": channel,
                                "message": "Sign in yourself in the application browser if the site asks. "
                                "Then scan the form there.",
                            }
                            with suppress(Exception):
                                diagnostics.record(
                                    self.root,
                                    cmd.identifier,
                                    "browser.open_sign_in",
                                    duration_ms=(time.monotonic() - t0) * 1000,
                                    meta={"browser": channel, "state": "sign_in"},
                                )
                        elif cmd.operation == "scan":
                            if opened is None or opened[0] != cmd.identifier or opened[1].is_closed():
                                raise WorkspaceStateError("Open the form in the application browser first.")
                            link = applications.find_application(self.root, cmd.identifier)["link"]
                            fields, fee = form_scan._extract(opened[1], link)
                            response = {"fields": fields, "fee": fee}
                        elif cmd.operation == "start":
                            drafting.confirmed(self.root, cmd.identifier, cmd.binding)
                            if session:
                                session.close(keep_page=True)
                                session = None
                            opened = None
                            # Keep the open browser, so a sign-in made there still applies.
                            if context is None:
                                scout.release(self.root)
                                context, channel = form_browser.launch(playwright, self.root)
                            selection = cmd.selection
                            if selection and not Provider(self.root).status()[selection[0]]:
                                selection = None
                            session = ApplicationForm(
                                self.root, context, channel, cmd.identifier, cmd.binding, selection
                            )
                            self.identifier = cmd.identifier
                            session._in_command = True
                            try:
                                response = session.open()
                            finally:
                                session._in_command = False
                            with suppress(Exception):
                                diagnostics.record(
                                    self.root,
                                    cmd.identifier,
                                    "browser.start",
                                    duration_ms=(time.monotonic() - t0) * 1000,
                                    meta=session.diag_summary(),
                                )
                        elif cmd.operation in {"close", "shutdown"}:
                            owner = session.identifier if session else opened[0] if opened else None
                            if owner and (cmd.operation == "shutdown" or owner == cmd.identifier):
                                if session:
                                    session.close()
                                session = None
                                opened = None
                                self.identifier = None
                                if context:
                                    with suppress(Error):
                                        context.close()
                                    context = None
                                if cmd.operation == "close" and cmd.identifier:
                                    with suppress(Exception):
                                        diagnostics.record(
                                            self.root,
                                            cmd.identifier,
                                            "browser.close",
                                            duration_ms=(time.monotonic() - t0) * 1000,
                                            meta={"state": "closed"},
                                        )
                            response = {"state": "closed"}
                        elif opened and opened[0] == cmd.identifier and cmd.operation == "status":
                            response = {"state": "sign_in", "browser": channel}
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
                            session._in_command = True
                            try:
                                if cmd.operation == "submit":
                                    response = session.submit()
                                elif cmd.operation == "record":
                                    response = session.record_student()
                                else:
                                    response = session.recheck()
                            finally:
                                session._in_command = False
                            action_name = {
                                "submit": "browser.submit",
                                "record": "browser.record_student",
                            }.get(cmd.operation, "browser.recheck")
                            outcome = "error" if response.get("state") in {"blocked", "unverified"} else "ok"
                            with suppress(Exception):
                                diagnostics.record(
                                    self.root,
                                    cmd.identifier,
                                    action_name,
                                    outcome=outcome,
                                    duration_ms=(time.monotonic() - t0) * 1000,
                                    meta=session.diag_summary(),
                                )
                    except (WorkspaceStateError, Error, OSError, ValueError) as exc:
                        if cmd.identifier and cmd.operation not in {"status", "shutdown", "scan"}:
                            with suppress(Exception):
                                cat, loc, hint = diagnostics.classify_error(
                                    self.root,
                                    exc,
                                    fallback_location="student_workspace/application_browser.py:_run",
                                )
                                diagnostics.record(
                                    self.root,
                                    cmd.identifier,
                                    f"browser.{cmd.operation}",
                                    outcome="error",
                                    duration_ms=(time.monotonic() - t0) * 1000,
                                    meta={
                                        "binding": cmd.binding or None,
                                        "failure_category": cat,
                                        "source_location": loc,
                                        "failure_hint": hint,
                                    },
                                )
                        issue = (
                            exc
                            if isinstance(exc, WorkspaceStateError)
                            else WorkspaceStateError(
                                "The browser could not complete this step. Inspect the form and recheck."
                            )
                        )
                        cmd.result.set_exception(issue)
                    except Exception as exc:
                        if cmd.identifier and cmd.operation not in {"status", "shutdown", "scan"}:
                            with suppress(Exception):
                                cat, loc, _hint = diagnostics.classify_error(
                                    self.root,
                                    exc,
                                    fallback_location="student_workspace/application_browser.py:_run",
                                )
                                diagnostics.record(
                                    self.root,
                                    cmd.identifier,
                                    f"browser.{cmd.operation}",
                                    outcome="error",
                                    duration_ms=(time.monotonic() - t0) * 1000,
                                    meta={
                                        "binding": cmd.binding or None,
                                        "failure_category": cat,
                                        "source_location": loc,
                                    },
                                )
                        cmd.result.set_exception(
                            WorkspaceStateError("The application browser could not complete this step.")
                        )
                    else:
                        cmd.result.set_result(response)
                    if cmd.operation == "shutdown":
                        return
            finally:
                self.identifier = None
                self.showing = False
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
