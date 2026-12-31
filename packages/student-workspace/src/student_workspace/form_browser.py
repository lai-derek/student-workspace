"""App-only Chromium profile and a one-shot, package-checked network boundary."""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from contextlib import AbstractContextManager, suppress
from dataclasses import dataclass
from email import policy
from email.parser import BytesParser
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, quote, quote_plus, unquote, urljoin, urlsplit

from playwright.sync_api import APIResponse, BrowserContext, Error, Page, Playwright, Request, Route

from . import ashby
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


def open_profile(playwright: Playwright, profile: Path, **options: Any) -> BrowserContext:
    """Open the browser on its profile, waiting while one that just closed lets go of it."""
    deadline = time.monotonic() + 8
    while True:
        try:
            return playwright.chromium.launch_persistent_context(profile, **options)
        except Error as exc:
            if "ProcessSingleton" not in str(exc) or time.monotonic() > deadline:
                raise
            time.sleep(0.4)


def launch(playwright: Playwright, root: Path) -> tuple[BrowserContext, str]:
    profile = profile_for(root)
    profile.mkdir(parents=True, exist_ok=True)
    for channel in ("chrome", "msedge"):
        try:
            context = open_profile(
                playwright,
                profile,
                channel=channel,
                headless=False,
                # Playwright turns Chrome's sandbox off by default, and Chrome warns about it above the form.
                chromium_sandbox=True,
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


def _person_check(url: str) -> bool:
    """Google's own check that a person is applying, which a form runs when it is submitted."""
    parts = urlsplit(url)
    return (
        parts.scheme == "https"
        and parts.hostname in {"www.recaptcha.net", "www.google.com", "www.gstatic.com"}
        and parts.path.startswith("/recaptcha/")
    )


def _resends(reply: APIResponse) -> bool:
    """A redirect the browser answers by sending the body again, wherever it points: it follows a
    redirect by itself, without asking the boundary, so such a reply is never passed on."""
    return reply.status in {307, 308}


# The browser sends a beacon, or a fetch marked keepalive, without asking the boundary once the page
# that made it goes away. In every page both become plain requests, which the boundary sees, and
# nothing starts while a page is leaving.
_HOLD_UNLOAD = """
(() => {
  if (Object.hasOwn(navigator, 'sendBeacon')) return;
  const send = window.fetch;
  let leaving = false;
  addEventListener('pagehide', () => { leaving = true; }, true);
  addEventListener('pageshow', () => { leaving = false; }, true);
  window.fetch = function fetch(input, init) {
    if (leaving) return Promise.reject(new TypeError('Failed to fetch'));
    return send.call(this, new Request(input, {...init, keepalive: false}));
  };
  navigator.sendBeacon = (url, data) => {
    window.fetch(url, {method: 'POST', body: data, mode: 'no-cors', credentials: 'include'}).catch(() => {});
    return true;
  };
})();
"""


def _stop(route: Route) -> None:
    """Stop a request. A form that tried to send itself stays on the page: any other failure would
    put the browser's error page in its place."""
    with suppress(Error):  # Its page closed meanwhile: the request ended with it.
        route.abort("aborted" if route.request.is_navigation_request() else "failed")


def _matches(a: str, b: str) -> bool:
    try:
        return _same_page(a, b)
    except ValueError:
        return False


# Code and styles a later step may still load with a query (a cache-busting version) once the page
# holds the student's answers. Anything else with a query is how a tracking pixel, a suggestion box
# or a validation call reports what was typed, sometimes hashed, so it stays stopped.
_CODE = {"script", "stylesheet", "font"}


def _same_search(before: Any, now: Any, answers: set[str] | None) -> bool:
    """The same request, except that a text in it may now be part of an answer a list looks up,
    or any text (`answers` is None) once the student is the one typing."""
    if isinstance(before, dict) and isinstance(now, dict):
        return before.keys() == now.keys() and all(
            _same_search(before[key], now[key], answers) for key in before
        )
    if isinstance(before, str) and isinstance(now, str) and before != now:
        return answers is None or any(now.strip().casefold() in answer for answer in answers)
    return bool(before == now)


class Gate:
    """The application browser's network boundary: one confirmed package, and nothing else leaves.

    With a mapped route (`routes`), the page the student's form needs is reached by following the
    scout's route: the pages the scout visited load, and so do reads from any public site (this
    computer's, for a local listing). Once the app has filled something (`filled`), a read loads
    only if its address can't hold an answer, or if the page asked for that very address before.
    Every write stays stopped except the one request `step` approves.
    """

    def __init__(self, page: Page, initial: str):
        self.page = page
        self.initial = initial
        self.origin = _address(initial)
        self.initial_open = True
        self.opening_redirect: str | None = None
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
        self.student_control = False
        # A mapped route: the bare addresses its pages may load from, and what an address may not hold.
        self.routes: set[str] | None = None
        self.carries: Callable[[str], bool] = lambda text: False
        # Whether the app has put any answer in the page, and the addresses read before it did.
        self.filled = False
        self.seen: set[str] = set()
        # The searches a page's lists made then, and the confirmed answers one may look for later.
        self.searches: dict[str, Any] = {}
        self.lookups: set[str] = set()
        # The student signs in or passes a check; only ever open while the page holds no answer.
        self.signing_in = False
        # The one request a Next click may send: it approves a request or refuses it (never twice).
        self.step: Callable[[Request], bool] | None = None
        self.refused = 0  # The writes it stopped.
        # A site that saves each answer as it is filled in: which of its saves may leave.
        self.saves: ashby.Saves | None = None
        # Whether the student, not the app, is filling the page.
        self.by_hand: Callable[[], bool] = lambda: False
        # An Apply click may open the form in a new tab: its requests are the page's from then on.
        self.adopting = False
        self.public = lru_cache(maxsize=150)(_public)
        page.context.add_init_script(_HOLD_UNLOAD)
        page.context.route("**/*", self._route)
        page.context.route_web_socket(re.compile(".*"), lambda socket: socket.close())

    def _route(self, route: Route) -> None:
        request = route.request
        try:
            url, method = request.url, request.method
            address = _address(url)
            try:
                page = request.frame.page
            except Error:
                # A new tab's first request is issued before its frame exists: when an Apply click
                # may open the form there, it loads like any page of the route.
                if self.adopting and self._route_page(request):
                    self._get(route)
                    return
                raise
            if page != self.page:
                if not self.adopting:
                    route.abort()
                    return
                self.page = page
            if self.student_control or self.signing_in and not self.filled:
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
            if method == "POST" and self.step is not None and self.step(request):
                self._release(route)
                return
            if method == "POST" and self.saves is not None and self.saves.permits(request):
                reply = route.fetch(timeout=30_000, max_redirects=0)
                self.saves.observe(request, reply)
                if 300 <= reply.status < 400:
                    _stop(route)
                else:
                    route.fulfill(response=reply)
                return
            if method == "POST" and self._post_read(request, address[1]):
                reply = route.fetch(timeout=9_000, max_redirects=0)
                if 300 <= reply.status < 400:
                    _stop(route)
                else:
                    route.fulfill(response=reply)
                return
            if self.allowed and _person_check(url):
                route.continue_()
                return
            if method not in {"GET", "HEAD"} or self.paused:
                if method not in {"GET", "HEAD"}:
                    self.refused += 1
                if method == "POST" and any(_matches(url, action) for action in self.actions):
                    self.rejected = True
            elif request.is_navigation_request() and request.frame == self.page.main_frame:
                # The first load and later reloads of the reviewed link itself.
                if (self.initial_open or not self.release_started) and _matches(url, self.initial):
                    opening = self.initial_open
                    self.initial_open = False
                    self._get(route, opening=opening)
                    return
                if (
                    self.opening_redirect
                    and not self.filled
                    and not self.release_started
                    and _matches(url, self.opening_redirect)
                ):
                    self._get(route, opening=True)
                    return
                if self.redirect and _matches(url, self.redirect):
                    self.redirect = None
                    self._get(route)
                    return
                if self._route_page(request):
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
            elif self._readable(request, url, address):
                self._get(route)
                return
        except Error, OSError, ValueError, WorkspaceStateError:
            self.rejected = True
        _stop(route)

    def _post_read(self, request: Request, host: str) -> bool:
        """A read some sites draw their form with (GraphQL): by the scout's own rule, and only before
        the page holds an answer. After that, only an exact repeat, so a reload can draw it again."""
        if self.routes is None or self.paused or not self._host_ok(host) or not _only_reads(request):
            return False
        key = f"POST {request.url} {hashlib.sha256(request.post_data_buffer or b'').hexdigest()}"
        try:
            body = json.loads(request.post_data_buffer or b"")
        except ValueError:
            body = None
        search = f"{request.url} {body.get('operationName')}" if isinstance(body, dict) else request.url
        if not self.filled:
            self.seen.add(key)
            self.searches[search] = body
        return key in self.seen or (
            isinstance(body, dict)
            and search in self.searches
            and _same_search(self.searches[search], body, None if self.by_hand() else self.lookups)
        )

    def _readable(self, request: Request, url: str, address: tuple[str, str, int]) -> bool:
        if self.read_allowed and self.read_allowed(request):
            return True
        if self.routes is not None:
            query = urlsplit(url).query
            if not self._host_ok(address[1]):
                return False
            if not self.filled:
                self.seen.add(url)
                return True
            listing = _address(url) == _address(self.page.url) and request.resource_type in {"fetch", "xhr"}
            if self._searches(url) or listing and self.by_hand() and not self.carries(url):
                return True
            return url in self.seen or (
                (not query or request.resource_type in _CODE)
                and not self.carries(url)
                # The page's own address, which its script can put answers in.
                and not self.carries("?" + urlsplit(request.headers.get("referer", "")).query)
            )
        if any(_matches(url, action) for action in self.actions):
            return False
        if address != self.origin and not (self.origin[1] not in LOOPBACK and self.public(address[1])):
            return False
        # The page finishes loading before it holds an answer. After that, only what it already
        # read may load again, so no address can carry an answer.
        if not self.filled:
            self.seen.add(url)
        return url in self.seen

    def _searches(self, url: str) -> bool:
        """The form's own site looking up a confirmed answer in one of its lists."""
        given = parse_qsl(urlsplit(url).query, keep_blank_values=True)
        return (
            bool(given)
            and _address(url) == _address(self.page.url)
            and all(
                value.strip() and any(value.strip().casefold() in answer for answer in self.lookups)
                for _name, value in given
            )
        )

    def _route_page(self, request: Request) -> bool:
        """A document of the mapped route, loading with nothing from the package in its query."""
        if (
            self.routes is None
            or request.method != "GET"
            or not request.is_navigation_request()
            or _bare(request.url) not in self.routes
        ):
            return False
        if not self.filled:
            self.seen.add(request.url)
        return request.url in self.seen or not self.carries("?" + urlsplit(request.url).query)

    def _host_ok(self, host: str) -> bool:
        return host in LOOPBACK if self.origin[1] in LOOPBACK else self.public(host)

    def _release(self, route: Route) -> None:
        """Send the one request a Next click was allowed, and let the page follow its redirect."""
        reply = route.fetch(timeout=13_000, max_redirects=0)
        if _resends(reply) or (
            300 <= reply.status < 400
            and _address(urljoin(route.request.url, reply.headers.get("location", "")))
            != _address(route.request.url)
        ):
            _stop(route)
        else:
            route.fulfill(response=reply)

    def _send(self, route: Route) -> None:
        self.release_started = True
        reply = route.fetch(timeout=13_000, max_redirects=0)
        self.response_status = reply.status
        if _resends(reply):
            _stop(route)
            return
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

    def _get(self, route: Route, *, opening: bool = False) -> int:
        reply = route.fetch(timeout=9_000, max_redirects=0)
        if 300 <= reply.status < 400:
            # A mapped route follows a redirect the way the scout did, if it stays on allowed ground.
            target = urljoin(route.request.url, reply.headers.get("location", ""))
            # Allow the initial document's same-origin redirect chain before filling.
            # ApplicationForm still verifies the final destination and every control.
            if (
                opening
                and not self.filled
                and not self.release_started
                and route.request.method == "GET"
                and _address(target) == self.origin
            ):
                self.opening_redirect = target
                route.fulfill(response=reply)
            elif self.routes is not None and self._host_ok(_address(target)[1]) and not self.carries(target):
                if route.request.is_navigation_request() and _bare(target) not in self.routes:
                    route.abort()
                else:
                    route.fulfill(response=reply)
            else:
                route.abort()
        else:
            if self.read_observer:
                self.read_observer(route.request, reply)
            route.fulfill(response=reply)
        return reply.status

    def close(self, *, keep_page: bool = False) -> None:
        self.allowed = None
        self.signing_in = False
        if not self.page.is_closed():
            if keep_page:
                # Leave the form while the boundary still stands, so an autosave can't send it later.
                with suppress(Error):
                    self.page.goto("about:blank")
            else:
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
                r"\b(?:thank(?:s| you) for (?:applying|your application)|(?:received|got) your application"
                r"|application (?:has been |was )?(?:successfully )?(?:submitted|received))\b",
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


def _scalars(value: Any) -> Iterator[str]:
    """Every key and every string, number or boolean of a JSON value, as lower-case text."""
    if isinstance(value, dict):
        for name, item in value.items():
            yield str(name).lower()
            yield from _scalars(item)
    elif isinstance(value, list):
        for item in value:
            yield from _scalars(item)
    elif isinstance(value, (bool, str, int, float)):
        yield str(value).lower()
        if isinstance(value, str) and value.lstrip()[:1] in ("{", "["):
            with suppress(ValueError):  # JSON kept as text, as GraphQL variables in a form are.
                yield from _scalars(json.loads(value))


def _tokens(request: Request) -> set[str]:
    """The names and values a request holds, however it is encoded: JSON, a form, multipart or text."""
    query = parse_qsl(urlsplit(request.url).query, keep_blank_values=True)
    found = {word.lower() for pair in query for word in pair}
    data = request.post_data_buffer or b""
    if not data:
        return found
    try:
        found.update(_scalars(json.loads(data)))
        return found
    except ValueError, RecursionError:
        pass
    try:
        for entry in request_payload(request):
            found.update([entry[0].lower(), *_scalars(entry[2])])
        return found
    except ValueError, UnicodeError, RecursionError:
        pass
    text = data.decode("utf-8", "replace").lower()
    return found | set(re.findall(r"[^\s&=\"',:;{}\[\]()]+", text))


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


def _only_reads(request: Request) -> bool:
    """A page script's POST that names no write: small, text only, to an address that names none either."""
    # A form submitted by the page itself (a navigation) is never a read, whatever it holds: it may
    # carry choices the scout made, which aren't typed values.
    if request.method != "POST" or request.is_navigation_request():
        return False
    data = request.post_data_buffer or b""
    content_type = request.headers.get("content-type", "").split(";", 1)[0].lower()
    if len(data) > 64_000 or content_type.startswith("multipart/"):
        return False
    parts = urlsplit(request.url)
    return not _WRITE.search(unquote(parts.path + " " + parts.query)) and not _names_a_write(
        data.decode("utf-8", "replace"), content_type
    )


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
        # Choices the scout made or found chosen: the names of a control, and the values it holds.
        self.choices: list[tuple[frozenset[str], frozenset[str]]] = []
        self.blocked: list[Blocked] = []
        self.uploads = 0
        self.public = lru_cache(maxsize=150)(_public)
        context.add_init_script(_HOLD_UNLOAD)
        context.route("**/*", self._route)
        context.route_web_socket(re.compile(".*"), lambda socket: socket.close())

    def remember(self, value: str) -> None:
        """A placeholder the scout typed: a request carrying it is form data, and is stopped."""
        if value:
            self.typed.add(value)

    def remember_choice(self, names: Iterable[str], values: Iterable[str]) -> None:
        """A choice that stands in the form (picked by the scout, or already there): a request that
        holds the control's name and that value together is form data, whatever else it says."""
        named = frozenset(name.strip().lower() for name in names if name and name.strip())
        valued = frozenset(value.strip().lower() for value in values if value and value.strip())
        if named and valued and (named, valued) not in self.choices:
            self.choices.append((named, valued))

    def _allowed_host(self, host: str) -> bool:
        return host in LOOPBACK if self.local else self.public(host)

    def _carries(self, text: str) -> bool:
        return any(value in text or quote_plus(value) in text or quote(value) in text for value in self.typed)

    def _chose(self, request: Request) -> bool:
        """Whether the request holds a control's name together with the choice it holds."""
        if not self.choices:
            return False
        tokens = _tokens(request)
        return any(names & tokens and values & tokens for names, values in self.choices)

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
        return not self._chose(request) and not any(
            self._carries(entry[2]) for entry in entries if entry[1] == "text"
        )

    def _read_only(self, request: Request, host: str) -> bool:
        """A POST that only reads: allowed host, small text body, no typed value, no file, no write."""
        text = (request.post_data_buffer or b"").decode("utf-8", "replace")
        return (
            self._allowed_host(host)
            and _only_reads(request)
            and not self._carries(text)
            and not self._carries(request.url)
            and not self._chose(request)
        )

    def _route(self, route: Route) -> None:
        request = route.request
        try:
            url, method = request.url, request.method
            host = _address(url)[1]
            if method in {"GET", "HEAD"}:
                # A page may read with a choice in the address (the states of a country); a form
                # that sends itself that way may not.
                if self._carries(url) or request.is_navigation_request() and self._chose(request):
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
                reply = route.fetch(timeout=30_000, max_redirects=0)
                if not _resends(reply):
                    route.fulfill(response=reply)
                    return
            elif self._read_only(request, host):
                reply = route.fetch(timeout=12_000, max_redirects=0)
                if not _resends(reply):
                    route.fulfill(response=reply)
                    return
            else:
                data = request.post_data_buffer or b""
                carried = self._carries(data.decode("utf-8", "replace")) or self._chose(request)
                self.blocked.append(Blocked(method, _bare(url), carried))
        except Error, OSError, ValueError:
            pass
        _stop(route)


def _bare(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}{parts.path}"
