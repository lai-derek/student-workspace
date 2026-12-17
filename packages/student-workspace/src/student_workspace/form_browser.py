"""App-only Chromium profile and a one-shot, package-checked network boundary."""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from dataclasses import dataclass
from email import policy
from email.parser import BytesParser
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, quote, quote_plus, unquote, urljoin, urlsplit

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


@dataclass
class Blocked:
    """A request the scout's boundary stopped: what it was, and whether it carried a typed placeholder."""

    method: str
    url: str
    carried: bool


# Words that mark a request as a write, in its path, query or an operation's name.
_WRITE = re.compile(
    r"submit|apply|application|save|create|update|delete|upload|mutat|send|register|sign-?up|"
    r"insert|remove|confirm|checkout|consent",
    re.I,
)
_MUTATION = re.compile(r"(?:^|[\s{}(),])(?:mutation|subscription)\b", re.I)
_OPERATION_NAME = re.compile(r"\b(?:query|mutation|subscription)\s+([A-Za-z_]\w*)", re.I)
_OPERATION_KEY = re.compile(r"operation|^op$|opname|action|command|mutation", re.I)


def _strings(value: Any, key: str = "") -> Iterator[tuple[str, str]]:
    """Every (key, text) pair of a JSON value, keys and strings alike."""
    if isinstance(value, dict):
        for name, item in value.items():
            yield str(name), ""
            yield from _strings(item, str(name))
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item, key)
    elif isinstance(value, str):
        yield key, value


def _names_a_write(text: str, content_type: str) -> bool:
    """Whether a request body is, or may be, a write: a GraphQL mutation, or an operation named like one."""
    try:
        pairs = list(_strings(json.loads(text)))
    except RecursionError:
        return True
    except ValueError:
        pairs = [("", text)]
        if "urlencoded" in content_type:
            pairs = [*parse_qsl(text, keep_blank_values=True), ("", text)]
    for key, value in pairs:
        if _MUTATION.search(value) or "mutation" in key.lower():
            return True
        if any(_WRITE.search(name) for name in _OPERATION_NAME.findall(value)):
            return True
        if key and _OPERATION_KEY.search(key) and _WRITE.search(value[:200]):
            return True
    return False


class ScoutGate:
    """The network boundary of the form scout, on a whole browser context.

    The scout reads: pages, scripts and images load from public hosts (a loopback host only when
    the scouted page itself is local). Anything that would write to a site is stopped before it
    leaves the browser, so the placeholder values the scout types only to reach the next step are
    never sent. The one exception is the student's starting résumé, which the student allows the
    scout to upload (and which autofill-from-résumé flows need): a multipart request whose files
    are all that exact PDF and whose other parts hold no placeholder. A redirect passes only if its
    target is allowed too. A page that reads its own data with a POST (a GraphQL query, a search)
    may do so when the request carries nothing the scout typed, no file, and nothing that names a
    write. Nothing here ever clicks anything: it only decides what may leave.
    """

    def __init__(self, context: BrowserContext, start: str, resume_sha: str | None = None):
        self.local = _address(start)[1] in LOOPBACK
        self.resume_sha = resume_sha
        self.typed: set[str] = set()
        self.blocked: list[Blocked] = []
        self.uploads = 0
        self.public = lru_cache(maxsize=150)(_public)
        context.route("**/*", self._route)
        context.route_web_socket(re.compile(".*"), lambda socket: socket.close())

    def remember(self, value: str) -> None:
        """A placeholder the scout typed: a request carrying it is form data, and is stopped."""
        if value:
            self.typed.add(value)

    def _allowed_host(self, host: str) -> bool:
        return host in LOOPBACK if self.local else self.public(host)

    def _carries(self, text: str) -> bool:
        return any(value in text or quote_plus(value) in text or quote(value) in text for value in self.typed)

    def _resume_upload(self, request: Request) -> bool:
        # Never a page's own form submission: a native form post is how an application is sent.
        if not self.resume_sha or request.method not in {"POST", "PUT"} or request.is_navigation_request():
            return False
        body = request.post_data_buffer
        if body and hashlib.sha256(body).hexdigest() == self.resume_sha:
            return True  # The PDF itself, sent as the whole body.
        try:
            entries = request_payload(request)
        except ValueError, UnicodeError:
            return False
        files = [entry for entry in entries if entry[1] == "file"]
        if not files or any(entry[3] != self.resume_sha for entry in files):
            return False
        return not any(self._carries(entry[2]) for entry in entries if entry[1] == "text")

    def _read_only(self, request: Request, host: str) -> bool:
        """A POST that only reads: allowed host, small text body, no typed value, no file, no write."""
        # A form submitted by the page itself (a navigation) is never a read, whatever it holds: it may
        # carry choices the scout made, which aren't typed values.
        if request.method != "POST" or request.is_navigation_request() or not self._allowed_host(host):
            return False
        data = request.post_data_buffer or b""
        content_type = request.headers.get("content-type", "").split(";", 1)[0].lower()
        if len(data) > 64_000 or content_type.startswith("multipart/"):
            return False
        text = data.decode("utf-8", "replace")
        parts = urlsplit(request.url)
        if (
            self._carries(text)
            or self._carries(request.url)
            or _WRITE.search(unquote(parts.path + " " + parts.query))
        ):
            return False
        return not _names_a_write(text, content_type)

    def _route(self, route: Route) -> None:
        request = route.request
        try:
            url, method = request.url, request.method
            host = _address(url)[1]
            if method in {"GET", "HEAD"}:
                if self._carries(url):
                    self.blocked.append(Blocked(method, _bare(url), True))
                elif self._allowed_host(host):
                    reply = route.fetch(timeout=12_000, max_redirects=0)
                    if 300 <= reply.status < 400:
                        target = urljoin(url, reply.headers.get("location", ""))
                        if not self._allowed_host(_address(target)[1]):
                            route.abort()
                            return
                    route.fulfill(response=reply)
                    return
            elif self._resume_upload(request):
                self.uploads += 1
                route.fulfill(response=route.fetch(timeout=30_000, max_redirects=0))
                return
            elif self._read_only(request, host):
                route.fulfill(response=route.fetch(timeout=12_000, max_redirects=0))
                return
            else:
                data = request.post_data_buffer or b""
                self.blocked.append(
                    Blocked(method, _bare(url), self._carries(data.decode("utf-8", "replace")))
                )
        except Error, OSError, ValueError:
            pass
        route.abort()


def _bare(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}{parts.path}"
