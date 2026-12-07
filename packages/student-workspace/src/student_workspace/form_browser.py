"""App-only Chromium profile and a one-shot, package-checked network boundary."""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections import Counter
from collections.abc import Callable
from contextlib import AbstractContextManager
from email import policy
from email.parser import BytesParser
from functools import lru_cache
from pathlib import Path
from urllib.parse import parse_qsl, urljoin, urlsplit

from playwright.sync_api import APIResponse, BrowserContext, Error, Page, Playwright, Request, Route

from .form_scan import _address, _public, _same_page
from .state import WorkspaceStateError

MAX_PAYLOAD = 32_000_000
LOOPBACK = {"127.0.0.1", "localhost", "::1"}
Payload = Counter[tuple[str, str, str, str]]
_SHA_EMPTY = hashlib.sha256(b"").hexdigest()


def profile_for(root: Path) -> Path:
    value = os.environ.get("LOCALAPPDATA")
    if not value:
        raise WorkspaceStateError("Windows Local AppData is required for the application browser.")
    base = Path(value).resolve()
    key = hashlib.sha256(str(root.resolve()).casefold().encode()).hexdigest()[:24]
    requested = base / "Student Workspace" / "Application browser" / key
    path = requested.resolve()
    if path != requested or not path.is_relative_to(base) or path.is_relative_to(root):
        raise WorkspaceStateError(
            "The application browser needs its own local profile outside the workspace."
        )
    return path


def launch(playwright: Playwright, root: Path) -> tuple[BrowserContext, str]:
    profile = profile_for(root)
    profile.mkdir(parents=True, exist_ok=True)
    for channel in ("chrome", "msedge"):
        try:
            context = playwright.chromium.launch_persistent_context(
                profile,
                channel=channel,
                headless=False,
                service_workers="block",
                accept_downloads=False,
                viewport={"width": 1160, "height": 900},
            )
            return context, channel
        except Error:
            if channel == "msedge":
                break
    raise WorkspaceStateError("Chrome and Edge could not open the app's application browser.")


def text_entry(name: str, value: str) -> tuple[str, str, str, str]:
    return name, "text", value.replace("\r\n", "\n"), ""


def file_entry(name: str, filename: str, sha: str = _SHA_EMPTY) -> tuple[str, str, str, str]:
    return name, "file", filename, sha


def request_payload(request: Request) -> Payload:
    data = request.post_data_buffer
    if data is None or len(data) > MAX_PAYLOAD:
        raise ValueError("Unsupported application body.")
    content_type = request.headers.get("content-type", "")
    if content_type.split(";", 1)[0].lower() == "application/x-www-form-urlencoded":
        return Counter(
            text_entry(name, value)
            for name, value in parse_qsl(
                data.decode("ascii"),
                keep_blank_values=True,
                strict_parsing=True,
                max_num_fields=750,
                errors="strict",
            )
        )
    if (
        not content_type.lower().startswith("multipart/form-data;")
        or "\r" in content_type
        or "\n" in content_type
    ):
        raise ValueError("Unsupported application encoding.")
    document = BytesParser(policy=policy.default).parsebytes(
        b"Content-Type: " + content_type.encode("ascii") + b"\r\nMIME-Version: 1.0\r\n\r\n" + data
    )
    if not document.is_multipart() or document.defects:
        raise ValueError("Invalid application multipart body.")
    result: Payload = Counter()
    for part in document.iter_parts():
        name = part.get_param("name", header="content-disposition")
        contents = part.get_payload(decode=True)
        if (
            part.get_content_disposition() != "form-data"
            or not isinstance(name, str)
            or not isinstance(contents, bytes)
        ):
            raise ValueError("Invalid application field.")
        filename = part.get_filename()
        item = (
            text_entry(name, contents.decode("utf-8"))
            if filename is None
            else (file_entry(name, filename, hashlib.sha256(contents).hexdigest()))
        )
        result[item] += 1
    return result


def _matches(a: str, b: str) -> bool:
    try:
        return _same_page(a, b)
    except ValueError:
        return False


class Gate:
    def __init__(self, page: Page, initial: str):
        self.page = page
        self.initial = initial
        self.origin = _address(initial)
        self.initial_open = True
        self.actions: set[str] = set()
        self.allowed: Callable[[Request], AbstractContextManager[bool]] | None = None
        self.upload: Callable[[Route], bool] | None = None
        self.read_allowed: Callable[[Request], bool] | None = None
        self.read_observer: Callable[[Request, APIResponse], None] | None = None
        self.confirmation: Callable[[str], bool] | None = None
        self.preflight: set[str] = set()
        self.release_started = False
        self.response_status: int | None = None
        self.receipt = False
        self.redirect: str | None = None
        self.rejected = False
        self.paused = False
        self.locked = False
        self.student_control = False
        self.public = lru_cache(maxsize=150)(_public)
        page.context.route("**/*", self._route)
        page.context.route_web_socket(re.compile(".*"), lambda socket: socket.close())

    def _route(self, route: Route) -> None:
        request = route.request
        try:
            url, method = request.url, request.method
            address = _address(url)
            if request.frame.page != self.page:
                route.abort()
                return
            if self.student_control:
                route.continue_()
                return
            if (
                method == "OPTIONS"
                and any(_matches(url, target) for target in self.preflight)
                and request.headers.get("access-control-request-method") == "POST"
            ):
                self._get(route)
                return
            if method == "POST" and self.upload and self.upload(route):
                return
            if method == "POST" and self.allowed and not self.release_started:
                with self.allowed(request) as approved:
                    if approved:
                        self._send(route)
                        return
            if method not in {"GET", "HEAD"} or self.paused:
                if method == "POST" and any(_matches(url, action) for action in self.actions):
                    self.rejected = True
            elif request.is_navigation_request() and request.frame == self.page.main_frame:
                # The first load and later reloads of the reviewed link itself. Only the document
                # loads while the gate is locked, so a reload cannot send anything else.
                if (self.initial_open or not self.release_started) and _matches(url, self.initial):
                    self.initial_open = False
                    self._get(route)
                    return
                if self.redirect and _matches(url, self.redirect):
                    self.redirect = None
                    self._get(route)
                    return
                if (
                    self.release_started
                    and self.confirmation
                    and self.confirmation(url)
                    and self.response_status is not None
                    and 200 <= self.response_status < 300
                ):
                    self.receipt = self._get(route) == 200
                    return
            elif (
                self.read_allowed
                and self.read_allowed(request)
                or (
                    not self.locked
                    and not any(_matches(url, action) for action in self.actions)
                    and (address == self.origin or self.origin[1] not in LOOPBACK and self.public(address[1]))
                )
            ):
                self._get(route)
                return
        except Error, OSError, ValueError, WorkspaceStateError:
            self.rejected = True
        route.abort()

    def _send(self, route: Route) -> None:
        self.release_started = True
        reply = route.fetch(timeout=13_000, max_redirects=0)
        self.response_status = reply.status
        location = reply.headers.get("location")
        if location and reply.status in {302, 303}:
            target = urljoin(route.request.url, location)
            parts = urlsplit(target)
            if _address(target) == self.origin and not parts.query and not parts.fragment:
                self.redirect = target
        elif 200 <= reply.status < 300:
            length = reply.headers.get("content-length")
            if length is None or int(length) <= 1_000_000:
                self.receipt = receipt_text(reply.text()[:100_000])
        route.fulfill(response=reply)

    def _get(self, route: Route) -> int:
        reply = route.fetch(timeout=9_000, max_redirects=0)
        if 300 <= reply.status < 400:
            route.abort()
        else:
            if self.read_observer:
                self.read_observer(route.request, reply)
            route.fulfill(response=reply)
        return reply.status

    def close(self, *, keep_page: bool = False) -> None:
        self.allowed = None
        if not keep_page and not self.page.is_closed():
            self.page.close()
        self.page.context.unroute("**/*", self._route)


def receipt_text(text: str) -> bool:
    try:
        payload = json.loads(text)
        return isinstance(payload, dict) and (
            payload.get("success") is True or payload.get("status") == "submitted"
        )
    except ValueError:
        return bool(
            re.search(
                r"\b(?:thank you for applying|(?:your )?application (?:has been )?(?:submitted|received))\b",
                text,
                re.I,
            )
        )
