"""Fill and compare a confirmed package in the application browser."""

from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import re
import secrets
import time
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager, suppress
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, cast
from urllib.parse import parse_qsl, unquote, unquote_plus, urlencode, urlsplit

from playwright.sync_api import (
    BrowserContext,
    CDPSession,
    ElementHandle,
    Error,
    FilePayload,
    Page,
    Request,
    Response,
    Route,
)

from . import applications, ashby, diagnostics, drafting, form_map, form_scan, greenhouse, scout, submissions
from .agent.privacy import Redactor
from .agent.provider import Provider
from .agent.runner import Source
from .application_files import application_file, sent_names
from .form_browser import (
    MAX_PAYLOAD,
    Gate,
    Payload,
    _bare,
    file_entry,
    receipt_text,
    request_payload,
    text_entry,
)
from .form_widget import Widget, fill_widget
from .greenhouse_transport import ATTACHMENT, LOCATION, Hosted, same_phone, same_place, words
from .state import WorkspaceStateError, atomic_json, read_json, secure_workspace_path, utc_now, workspace_lock

_PROTECTED = ("hidden", "offscreen", "disabled")
# The short texts shown in the block of a text box, such as the places it suggests.
_SUGGESTIONS = """el => Array.from((el.closest('li, fieldset') || (el.closest('label') || el).parentElement)
  .querySelectorAll('*'))
  .filter(node => !node.childElementCount && node.checkVisibility() && node.innerText?.includes(',')
    && node.innerText.length < 200).slice(0, 20)"""
_PLACE = re.compile(r"\b(?:location|city|town)\b", re.I)
_EMPTY = form_scan._signature("")
_CHECKED = {"check", "true", "yes", "on", "1"}
_UNCHECKED = {"", "leave unchecked", "false", "no", "off", "0"}
_BUTTON_LABEL = "(el => (el.getAttribute('aria-label') || el.value || el.innerText || '').trim())"
_STEP_INFO = (
    "el => { const info = (STEPS)(el); return info && {current: info.current + 1, count: info.count}; }"
).replace("STEPS", form_scan.STEPS)
# Only a button labelled exactly Next/Continue or Back/Previous moves between pages. The app never
# presses Review, Save or Submit.
_STEP_BUTTON = (
    "(el, back) => { const info = (STEPS)(el); if (!info) return null; const label = LABEL;"
    " const pattern = back ? BACK : NEXT;"
    " const buttons = 'button, input[type=submit], input[type=button], [role=button]';"
    " return Array.from(info.root.querySelectorAll(buttons))"
    "   .find(button => button.checkVisibility() && pattern.test(label(button))) || null; }"
)
_STEP_BUTTON = (
    _STEP_BUTTON.replace("STEPS", form_scan.STEPS)
    .replace("LABEL", _BUTTON_LABEL)
    .replace("BACK", form_scan.BACK_LABEL)
    .replace("NEXT", form_scan.NEXT_LABEL)
)

# Whether a control that moves on would submit: its label, its own attributes or, for a native
# submit button, the address its form sends to name a final step. The app never clicks one outside
# the checked system, and the student's click on one is a submission.
_FINAL = r"\b(?:submit\w*|send|finish|finali[sz]e|complete|confirm|place)\b"
_FINAL_LOOK = r"""
(el) => {
  const words = /FINAL/i;
  const plain = text => words.test((text || '').replace(/([a-z])([A-Z])/g, '$1 $2')
    .replace(/[_\/.-]+/g, ' '));
  const form = el.form || el.closest('form');
  const label = [el.getAttribute('aria-label'), el.value, el.innerText].filter(Boolean).join(' ');
  // A plain link only opens its address, whatever style its class names.
  const link = el.matches('a[href]') && /^https?:$/.test(el.protocol) && !el.hasAttribute('onclick');
  const own = [el.id, el.getAttribute('name'), link ? el.pathname :
    typeof el.className === 'string' ? el.className : '',
    el.getAttribute('formaction'), el.getAttribute('data-action'), el.getAttribute('data-testid'),
    el.getAttribute('data-qa'), el.getAttribute('onclick')].filter(Boolean).join(' ');
  const native = !!form && el.matches('input[type=submit], button[type=submit], button:not([type])');
  const sends = native ? (el.getAttribute('formaction') || form.getAttribute('action') || '') : '';
  return words.test(label) || plain(own) || plain(sends);
}
""".replace("FINAL", _FINAL)
_NOT_A_VALUE = {"", "false", "null"}


def _names_final(text: str) -> bool:
    """Whether an address or a name in a request says it submits (`_FINAL_LOOK`'s rule, in Python)."""
    plain = re.sub(r"[_/.-]+", " ", re.sub(r"([a-z])([A-Z])", r"\1 \2", unquote(text)))
    return re.search(_FINAL, plain, re.I) is not None


class _HiddenInputs(HTMLParser):
    """The hidden inputs of a document's source: each name and value, as the site wrote them."""

    def __init__(self, source: str):
        super().__init__()
        self.found: set[tuple[str, str]] = set()
        self.feed(source)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        row = dict(attrs)
        if tag == "input" and (row.get("type") or "").lower() == "hidden" and row.get("name"):
            self.found.add((row["name"] or "", row.get("value") or ""))


# A hidden input that proves a request came from the site's own page. It is new on every visit, so
# it differs from the scanned one; any other hidden value that differs stops the app.
_TOKEN = re.compile(
    r"csrf|xsrf|authenticity|nonce|requestverification|__viewstate|__eventvalidation|(?:^|[_-])token$", re.I
)


def _wire(request: Request) -> tuple[list[str], list[tuple[str, str]], list[tuple[str, str]]]:
    """The names, named text values and files a request sends, whether JSON, a form or multipart."""
    kind = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    names: list[str] = []
    values: list[tuple[str, str]] = []
    files: list[tuple[str, str]] = []
    if kind == "application/json" or kind.endswith("+json"):

        def walk(value: Any, key: str = "") -> None:
            if isinstance(value, dict):
                for name, item in value.items():
                    names.append(str(name))
                    walk(item, str(name))
            elif isinstance(value, list):
                for item in value:
                    walk(item, key)
            elif value is None:
                values.append((key, "null"))
            elif isinstance(value, bool):
                values.append((key, str(value).lower()))
            else:
                values.append((key, str(value)))

        walk(json.loads(request.post_data_buffer or b""))
        return names, values, files
    for (name, entry, value, sha), _count in request_payload(request).items():
        names.append(name)
        if entry == "file":
            files.append((value, sha))
        else:
            values.append((name, value))
    return names, values, files


def _challenge(page: Page) -> bool:
    selector = (
        'iframe[src*="recaptcha"][src*="bframe"], iframe[src*="hcaptcha.com"], '
        'iframe[src*="challenges.cloudflare.com"], iframe[src*="captcha-delivery.com"], '
        '[data-captcha-challenge], iframe[title*="challenge" i]'
    )
    for node in page.locator(selector).all():
        # reCAPTCHA keeps its challenge ready in a hidden frame long before it asks anything.
        box = node.bounding_box(timeout=400) if node.is_visible() else None
        if box and box["width"] > 100 and box["height"] > 45:
            return True
    return any(
        node.is_visible()
        for node in page.get_by_text(
            re.compile(
                r"^(Verify (that )?you are human|Complete the security check|Checking your browser)$", re.I
            )
        ).all()
    )


def _cookies(page: Page) -> bool:
    dialogs = page.get_by_role("dialog", name=re.compile("cookie|tracking consent", re.I))
    banners = page.locator("#onetrust-banner-sdk, [data-ui=cookie-consent]")
    for banner in dialogs.or_(banners).all():
        if not banner.is_visible():
            continue
        decline = banner.get_by_role(
            "button",
            name=re.compile(
                r"^(Reject( all| optional cookies)?|Decline( all)?|"
                r"Only (use )?necessary( cookies)?|Necessary only)$",
                re.I,
            ),
        )
        if decline.count() == 1 and decline.evaluate("el => !el.form || el.type !== 'submit'"):
            with suppress(Error):
                decline.click(timeout=1500)
                banner.wait_for(state="hidden", timeout=1500)
        if banner.is_visible():
            return False
    return True


def _choice(row: dict[str, Any], answer: str) -> str | None:
    if not answer or answer == drafting.STUDENT or not row["options"]:
        return answer
    return drafting.choice_value(row, answer)


def _answer(row: dict[str, Any], field: dict[str, Any], answer: str) -> Any:
    kind = row["kind"]
    if kind == "checkbox" or row["role"] in {"checkbox", "switch"}:
        lowered = answer.casefold()
        if lowered in _CHECKED or answer == row.get("option") and answer:
            return True
        if lowered in _UNCHECKED:
            return False
        return None
    if kind == "select-multiple":
        choices = [_choice(row, item) for item in answer.splitlines() if item]
        return sorted(choice for choice in choices if choice is not None) if None not in choices else None
    if kind in {"select-one", "radio"}:
        return _choice(row, answer)
    if row["role"] == "combobox" and row["multiple"]:
        each = [_answer({**row, "multiple": False}, field, item) for item in answer.splitlines() if item]
        return each if None not in each else None
    if row["role"] == "combobox" or kind == "custom":
        value = _choice(field, answer)
        if value is None or not answer or answer == drafting.STUDENT or not field["options"]:
            return value
        label = next(
            option["label"]
            for option in field["options"]
            if option["value"] == value and not option["disabled"]
        )
        return (
            label
            if sum(option["label"] == label and not option["disabled"] for option in field["options"]) == 1
            else None
        )
    return answer


def option_changes(
    fields: dict[str, dict[str, Any]], rows: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    """The checkbox groups whose live choices (labels, order or count) differ from the reviewed ones.

    Each group is compared once, through any of its checkboxes still on the page; a group with
    none left is reported by the structure check as disappeared controls.
    """
    changed: list[dict[str, Any]] = []
    seen: set[str] = set()
    for key, field in fields.items():
        group = field.get("group")
        row = rows.get(key)
        if not isinstance(group, dict) or row is None or group.get("key") in seen:
            continue
        found = row.get("group")
        live: dict[str, Any] = found if isinstance(found, dict) else {}
        if live.get("signature") != group.get("signature"):
            seen.add(str(group.get("key")))
            changed.append(
                {
                    "question": group.get("question") or field["label"],
                    "before": list(group.get("options") or []),
                    "after": list(live.get("options") or []),
                }
            )
    return changed


def unchosen_groups(fields: dict[str, dict[str, Any]], answers: dict[str, str]) -> list[str]:
    """Required "select all that apply" questions whose confirmed answers check no box."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for field in fields.values():
        if isinstance(field.get("group"), dict) and not any(field[name] for name in _PROTECTED):
            groups.setdefault(field["group"]["key"], []).append(field)
    missing = []
    for members in groups.values():
        chosen = [answers.get(member["id"], "") for member in members]
        if not any(member["required"] for member in members) or any(
            answer == drafting.STUDENT or answer.casefold() in _CHECKED for answer in chosen
        ):
            continue
        missing.append(str(members[0]["group"].get("question") or members[0]["label"]))
    return missing


def _equivalent(a: Any, b: Any) -> bool:
    if isinstance(a, list) and isinstance(b, list):
        return sorted(a) == sorted(b)
    return bool(a == b)


class ApplicationForm:
    def __init__(
        self,
        root: Path,
        context: BrowserContext,
        browser: str,
        identifier: str,
        binding: str,
        selection: tuple[Source, str] | None,
    ):
        self.root, self.identifier, self.binding, self.browser = root, identifier, binding, browser
        self.package, self.authorized = drafting.confirmed(root, identifier, binding)
        self.url = self.package["url"]
        self.selection = selection
        self.redact = Redactor(root)
        self.fields = {item["identity"]: item for item in self.package["fields"] if "identity" in item}
        if len(self.fields) != len(self.package["fields"]):
            raise WorkspaceStateError("Scan this form again to capture the controls for browser filling.")
        if any(field["never_held"] for field in self.fields.values()):
            raise WorkspaceStateError("This form asks for sensitive details. Use the copy sheet.")
        if any("fee or payment" in warning for warning in self.package["warnings"]):
            raise WorkspaceStateError("This form mentions a fee. Review it in your own browser.")
        self.files = self._attachments()
        self.answers = {
            field["id"]: drafting.expand(self.package["answers"].get(field["id"], ""), self.authorized, field)
            for field in self.fields.values()
        }
        self.page = context.pages[0] if context.pages else context.new_page()
        context.on("page", self._other_page)
        # The document each tab shows, as the site served it.
        self._documents: dict[Page | None, Response] = {}
        context.on("response", self._responded)
        self.loads = 0
        self.filled_loads = -1
        self.notes: list[str] = []
        self.set_by_app: set[str] = set()
        # Whether the form itself already reads like a receipt, before the student submits it.
        self.receipt_before = False
        self._student_clicked = False
        # What a dropdown shows for the option the app chose, when it isn't the option's own words.
        self.shown: dict[str, str] = {}
        # Hidden values the page set itself when the app chose one of its places.
        self.followed: set[str | None] = set()
        self._radio_clicks: dict[str, tuple[int, str | None]] = {}
        self.page.on("load", self._loaded)
        self.gate = Gate(self.page, self.url)
        self.gate.actions = {field["action"] for field in self.fields.values()} | {self.url}
        self.hosted = Hosted.for_page(self.url)
        # A form reached by more than the saved link: the route the scout found, replayed page by page.
        self.route: dict[str, Any] | None = None if self.hosted else self.package.get("route")
        self.pages: list[dict[str, Any]] = self.route["pages"] if self.route else []
        # What the form calls its submit button, as the scout read it: rarely just "Submit".
        self.submit_label = ""
        with suppress(WorkspaceStateError):
            read = None if self.hosted else form_map.read(root, identifier)
            self.submit_label = ((read or {}).get("final_submit") or {}).get("label") or ""
        self.page_no = 1
        self.active = self.fields
        self._fresh = False
        self._seen: dict[str, Any] = {}
        self._last: tuple[dict[str, dict[str, Any]], dict[str, Any]] = ({}, {})
        self._checked: set[int] = set()  # The steps compared in this session.
        # What the app had compared when it left the rest of the form to the student: their next
        # click on one of the form's buttons takes control.
        self._handed: dict[str, Any] | None = None
        self._served: set[tuple[str, str]] = set()
        self.step_sent = False
        self.step_issue = ""
        self._saved_to: tuple[str, str, int] | None = None
        self.saved_notes: list[str] = []
        if self.route:
            held = {file["name"] for file in self.files.values()}
            for field in self.fields.values():
                held |= self._held(field) - {"on", "true"}
            self.values = {value.strip().casefold() for value in held if value.strip()}
            self.names = {
                field["name"].casefold()
                for field in self.fields.values()
                if field["name"] and not any(field[flag] for flag in _PROTECTED)
            }
            self.gate.routes = {_bare(self.url), *self.route["urls"]}
            self.gate.carries = self._carries
            self._set_page(1)
        # What a page's own search of a list may ask for: an answer the student confirmed for it.
        lookups = {
            self.answers[field["id"]].casefold()
            for field in self.fields.values()
            if (field["role"] == "combobox" or _PLACE.search(field["label"]))
            and not field["private"]
            and not field["attestation"]
        }
        self.gate.by_hand = lambda: not self._in_command
        if self.route and self.route.get("saves_as_filled"):
            if ashby.NOTICE not in self.package["warnings"]:
                raise WorkspaceStateError(
                    "This site saves each answer as it is filled in, and the confirmed form does not say so. "
                    "Read the form again, then confirm it."
                )
            files = {
                (name, sha) for field in self.fields.values() for name, sha in self._expected_files(field)
            }
            self.gate.saves = ashby.Saves(
                self._approved,
                files,
                lambda request: _wire(request)[2],
                self.gate.by_hand,
            )
        self.gate.lookups = lookups - {"", drafting.STUDENT.casefold()}
        if self.hosted:
            if self.package.get("submit_url") != self.hosted.destination:
                raise WorkspaceStateError("Scan and confirm the hosted Greenhouse submission destination.")
            self.gate.actions.add(self.hosted.destination)
            self.hosted.lookups = lookups
            self.hosted.by_hand = self.gate.by_hand
            self.gate.read_allowed = self.hosted.permitted_read
            self.gate.read_observer = self.hosted.read_response
            self.gate.confirmation = self.hosted.confirmation
        self.state: dict[str, Any] = {"state": "opening", "browser": browser, "binding": binding}
        self.filled = False
        self.plan: tuple[str, Payload | dict[str, Any], dict[str, Any], ElementHandle] | None = None
        self.manual_observed: dict[str, Any] | None = None
        self.wire_issue = ""
        self.click_time = 0.0
        self.armed_at = 0.0
        self._in_command = False
        self._last_fill_stats: dict[str, Any] = {}
        self._last_mismatch_stats: dict[str, Any] = {}
        self._last_reported_state: tuple[str, int] | None = None
        _, package_path = drafting._target(root, identifier)
        self.journal = secure_workspace_path(
            root, package_path.parent, package_path.with_name("browser-submission.json"), "browser receipt"
        )
        self.cdp = self.page.context.new_cdp_session(self.page)

    def _attachments(self) -> dict[str, dict[str, Any]]:
        paths = self.package.get("uploads", {})
        expected = {file["path"]: file for file in drafting.browser_files(self.package)}
        assignments = [name for names in paths.values() for name in names]
        if assignments and (len(set(assignments)) != len(assignments) or set(assignments) != expected.keys()):
            raise WorkspaceStateError("Assign each attachment to its confirmed upload field.")
        if expected and not assignments:
            raise WorkspaceStateError("Assign each attachment to its confirmed upload field.")
        if sum(int(item["bytes"]) for item in expected.values()) > MAX_PAYLOAD - 1_000_000:
            raise WorkspaceStateError("Attachments are too large for browser submission. Use the copy sheet.")
        result = {}
        sent = sent_names(name for name in expected if name != drafting.TRANSCRIPT)
        for name, item in expected.items():
            if name == drafting.TRANSCRIPT:
                data = base64.b64decode(self.authorized["transcript"])
                filename = "transcript.pdf"
            else:
                path = application_file(self.root, self.identifier, name)
                with path.open("rb") as stream:
                    data = stream.read(MAX_PAYLOAD)
                filename = sent[name]
            if hashlib.sha256(data).hexdigest() != item["sha256"]:
                raise WorkspaceStateError("An attachment changed. Review the package again.")
            result[name] = {
                "name": filename,
                "mimeType": mimetypes.guess_type(filename)[0] or "application/octet-stream",
                "buffer": data,
                "sha256": item["sha256"],
            }
        return result

    def _held(self, field: dict[str, Any]) -> set[str]:
        """The texts a field's confirmed answer can be sent as: whole, by line, or as its choice."""
        answer = self.answers[field["id"]]
        if not answer or answer == drafting.STUDENT:
            return set()
        if field["kind"] == "checkbox" or field["role"] in {"checkbox", "switch"}:
            option = field.get("option") or "on"
            return {option, "on", "true"} if answer.casefold() in _CHECKED or answer == option else set()
        lines = {answer.replace("\r\n", "\n"), *answer.splitlines()}
        if field["options"]:
            lines |= {chosen for line in tuple(lines) if (chosen := drafting.choice_value(field, line))}
        return lines

    def _approved(self, text: str) -> bool:
        """Whether a text the page saves is a confirmed answer, in the site's own way of writing it."""
        held = text.strip().casefold()
        phone = len(re.sub(r"\D", "", held)) >= 10
        return not held or any(
            held == value or phone and same_phone(held, value) or same_place(value, held)
            for value in self.values
        )

    def _responded(self, response: Response) -> None:
        if response.request.is_navigation_request() and not 300 <= response.status < 400:
            try:
                page = response.frame.page if response.frame.parent_frame is None else None
            except Error:
                page = None  # A new tab's first document comes before its frame (see `_served_hidden`).
            else:
                if page is None:
                    return
            self._documents[page] = response

    def _served_hidden(self) -> set[tuple[str, str]]:
        """The hidden inputs in the page as the site served it, before any script or the app."""
        document = self._documents.get(self.page) or self._documents.get(None)
        try:
            if document is None or form_scan._address(document.url) != form_scan._address(self.page.url):
                return set()
            return _HiddenInputs(document.text()).found
        except Error, ValueError:
            return set()

    def _other_page(self, page: Page) -> None:
        if page != self.page and not self.gate.adopting:
            page.close()

    def _loaded(self, _page: Page) -> None:
        self.loads += 1

    def close(self, *, keep_page: bool = False) -> None:
        self.page.context.remove_listener("page", self._other_page)
        self.page.context.remove_listener("response", self._responded)
        with suppress(Error):
            self.page.remove_listener("load", self._loaded)
        self.gate.close(keep_page=keep_page)
        with suppress(Error):
            self.cdp.detach()

    def _watch_frames(self) -> None:
        """Hear the student's click in a form embedded from another site, which has its own process."""
        for frame in self.page.frames[1:]:
            with suppress(Error):  # A frame in the page's own process is heard through the page.
                self._install_click_listener(self.page.context.new_cdp_session(frame))

    def _install_click_listener(self, cdp: CDPSession) -> None:
        # The listener lives in an isolated world the page cannot reach, and it is installed again
        # in every new document, so it survives the page reloading itself.
        world = "Student Workspace " + secrets.token_hex(12)
        name = "sw_click_" + secrets.token_hex(12)
        cdp.send("Runtime.enable")
        cdp.send("Page.enable")
        cdp.send("Runtime.addBinding", {"name": name, "executionContextName": world})

        def click(event: dict[str, Any]) -> None:
            if event.get("name") != name or self.gate.student_control or not self._page_matches():
                return
            submits = event.get("payload") == "student"
            if self.state["state"] == "manual_submit" and submits or self._handed is not None:
                self.manual_observed = self.manual_observed or self._handed
                self.gate.student_control = True
                self._student_clicked = True
                self._status(
                    "student_control",
                    "Waiting for the site to say it received your application. "
                    "If it already did, say so here.",
                )

        cdp.on("Runtime.bindingCalled", click)
        source = f"""
            (() => {{
              const grant = globalThis.{name};
              const finalish = FINAL_LOOK;
              const submit = SUBMIT_LABEL;
              const plain = text => (text || '').replace(/\\s+/g, ' ').trim();
              // Moving between pages or reviewing answers is not submitting the application.
              const moving = new RegExp('^(?:[\\\\u2039\\\\u00ab\\\\u2190<]\\\\s*)?'
                + '(?:next|continue|back|previous|review|preview|save|edit)\\\\b', 'i');
              document.addEventListener('click', event => {{
                const target = event.target.closest?.('button,input[type=submit],[role=button]');
                if (!event.isTrusted || !target) return;
                const names = [target.getAttribute('aria-label'), target.value, target.innerText];
                if (submit && names.some(name => plain(name) === submit)) {{
                  grant('student');
                  return;
                }}
                const label = (target.getAttribute('aria-label') ||
                               target.value || target.innerText || '').trim();
                if (moving.test(label)) {{
                  // Next and Continue move on, unless the form itself says this one submits.
                  grant(finalish(target) ? 'student' : 'moving');
                  return;
                }}
                if (target.form && target.type === 'submit' ||
                    /^(submit|send|complete)( my| your)? application$|^submit$|^apply now$/i.test(label))
                  grant('student');
                else grant('moving');
              }}, true);
            }})();
        """
        source = source.replace("FINAL_LOOK", _FINAL_LOOK)
        source = source.replace("SUBMIT_LABEL", json.dumps(" ".join(self.submit_label.split())))
        cdp.send("Page.addScriptToEvaluateOnNewDocument", {"source": source, "worldName": world})
        trees = [cdp.send("Page.getFrameTree")["frameTree"]]
        while trees:
            tree = trees.pop()
            trees.extend(tree.get("childFrames", []))
            current = cdp.send(
                "Page.createIsolatedWorld", {"frameId": tree["frame"]["id"], "worldName": world}
            )
            cdp.send("Runtime.evaluate", {"contextId": current["executionContextId"], "expression": source})

    def _status(
        self, name: str, message: str, differences: list[dict[str, str]] | None = None
    ) -> dict[str, Any]:
        previous_state = str(self.state.get("state") or "")
        if self.route is not None:
            step = {"current": self.page_no, "count": self._count()}
            if name in {"blocked", "handoff", "review", "captcha", "cookies"} and not message.startswith(
                "Step "
            ):
                message = f"Step {step['current']} of {step['count']}: {message}"
            self.state["step"] = step
        self.state.update(state=name, message=message, differences=differences or [])
        marker = (name, len(differences or []))
        if not self._in_command and marker != self._last_reported_state and name != previous_state:
            self._last_reported_state = marker
            with suppress(Exception):
                diagnostics.record(
                    self.root,
                    self.identifier,
                    "browser.state_change",
                    meta={
                        "from_state": previous_state or None,
                        "to_state": name,
                        "binding": self.binding,
                        "mismatch_count": len(differences or []),
                        **self._last_mismatch_stats,
                    },
                )
        return dict(self.state)

    def diag_summary(self) -> dict[str, Any]:
        return {
            "browser": self.browser,
            "hosted": bool(self.hosted),
            "binding": self.binding,
            "state": self.state.get("state"),
            "step": self.state.get("step"),
            "notes_count": len(self.notes),
            "submission_id": (self.state.get("submission") or {}).get("submission_id"),
            **self._last_fill_stats,
            **self._last_mismatch_stats,
        }

    def _existing(self) -> dict[str, Any] | None:
        rows = submissions.list_submissions(
            self.root, applications.find_application(self.root, self.identifier)
        )
        return next((item for item in rows if item.get("package_hash") == self.binding), None)

    def open(self) -> dict[str, Any]:
        if self._existing():
            return self._status("submitted", "This package already has a recorded submission.")
        if read_json(self.journal, {}).get("pending"):
            return self._status(
                "unverified", "A previous browser submission needs a receipt check before trying again."
            )
        try:
            response = self.page.goto(self.url, wait_until="domcontentloaded", timeout=15_000)
        except Error:
            return self._status(
                "blocked",
                "The reviewed link did not load. Nothing was filled. If the site requires an account, "
                "use Open to sign in, then open the form again.",
            )
        if response is None or response.status >= 400:
            return self._status("blocked", "The browser could not load the reviewed link.")
        with suppress(Error):
            self.page.wait_for_load_state("load", timeout=2400)
        # Many forms draw themselves again once their scripts and wording arrive.
        with suppress(Error):
            self.page.wait_for_load_state("networkidle", timeout=6000)
        if greenhouse.posting(self.url) is None:
            self._install_click_listener(self.cdp)
        if self.gate.opening_redirect and not self._page_matches():
            if stopped := self._wall():
                return stopped
            return self._status(
                "blocked",
                "The link opened a different page. Nothing was filled. "
                "Return to the reviewed form and recheck, or scan the new link before confirming.",
            )
        self._fresh = True
        return self.recheck()

    def _rows(self) -> tuple[dict[str, dict[str, Any]], bool]:
        if self.route is None:
            rows, fee = form_scan._extract(self.page, self.url, live=True)
            return {
                item["identity"]: item
                for item in rows
                if item["identity"] in self.active or not self._inert(item)
            }, fee
        raw, fee = self._raw_rows()
        return self._normalised(raw, self._steps_of(self.page_no)[0]), fee

    @staticmethod
    def _inert(row: dict[str, Any]) -> bool:
        """A hidden, empty control with no name: the form can't send it, such as a list's own search."""
        return bool(
            row["hidden"] and row["kind"] != "hidden" and not row["_submit_name"] and not row["_current"]
        )

    def _page_matches(self) -> bool:
        if self.route is not None:
            return _bare(self.page.url) in (self.gate.routes or ())
        try:
            return (
                form_scan._same_page(self.page.url, self.url)
                and urlsplit(self.page.url).fragment == urlsplit(self.url).fragment
            )
        except ValueError:
            return False

    def _controls(self, row: dict[str, Any]) -> list[ElementHandle]:
        frame = self.page.frames[row["frame"] - 1]
        hosted = greenhouse.posting(self.url) is not None
        return [form_scan.element_at(frame, slot, hosted=hosted) for slot in row["_slots"]]

    def _diff(self, field: str, detail: str) -> dict[str, str]:
        return {"field": self.redact.text(field), "detail": detail}

    def _structure_with_kinds(
        self, rows: dict[str, dict[str, Any]]
    ) -> tuple[list[dict[str, str]], dict[str, int]]:
        differences = []
        kinds: Counter[str] = Counter()
        for key, field in self.active.items():
            row = rows.get(key)
            label = field["label"]
            if row is None:
                if not self.filled and field.get("conditional"):
                    continue
                if field["hidden"] and field["kind"] != "hidden" and field.get("protected_value") == _EMPTY:
                    continue  # An empty box no one could see, such as a list's own search.
                differences.append(self._diff(label, "This reviewed control disappeared."))
                kinds["disappeared"] += 1
            elif (
                not self.filled
                and field.get("conditional_before")
                and all(row.get(name) == value for name, value in field["conditional_before"].items())
            ):
                continue
            elif any(field.get(atom) != row.get(atom) for atom in ("action", "method", "enctype")):
                differences.append(self._diff(label, "The form action or submission method changed."))
                kinds["action_changed"] += 1
            elif self._revealed(field, row):
                continue
            elif field.get("descriptor") != row.get("descriptor") and not (
                # The hosted form swaps the file control for the attached file's name.
                self.hosted and row["kind"] == "file" and row["name"] in self.hosted.uploaded
            ):
                differences.append(self._diff(label, "The wording or properties of this field changed."))
                kinds["descriptor_changed"] += 1
            elif (
                field.get("protected_value") != row.get("protected_value")
                and row.get("protected_value") not in self.followed
                and not self._token(row)
                and not self._radio_mirror(field, row, rows)
            ):
                differences.append(self._diff(label, "A hidden, disabled, or off-screen value changed."))
                kinds["protected_changed"] += 1
        # A "select all that apply" question whose choices changed: the package no longer says
        # which boxes to check, so readiness asks for a new scan.
        options = option_changes(self.active, rows)
        for item in options:
            differences.append(self._diff(item["question"], "The choices of this question changed."))
            kinds["options_changed"] += 1
        if options:
            with suppress(WorkspaceStateError, OSError):
                drafting.record_live_options(self.root, self.identifier, self.binding, options)
        # A step the scout never saw has no reviewed control yet: all of it goes to review together.
        for key in rows.keys() - self.active.keys() if self.active else ():
            if any(rows[key][name] for name in _PROTECTED):
                differences.append(
                    self._diff(rows[key]["label"], "An unreviewed hidden or off-screen field appeared.")
                )
                kinds["hidden_appeared"] += 1
        return differences, dict(kinds)

    def _radio_mirror(
        self, hidden: dict[str, Any], row: dict[str, Any], rows: dict[str, dict[str, Any]]
    ) -> bool:
        """A reviewed hidden input can follow only its own confirmed, visibly selected option."""
        owner = row.get("_radio_owner")
        if not owner or row["kind"] != "hidden" or not row["_current"]:
            return False
        for key, group in rows.items():
            if group.get("_raw", key) != owner:
                continue
            click = self._radio_clicks.get(key)
            if click is None or click[0] != self.loads:
                return False
            # An unrelated hidden token inside the group must stay unchanged.
            if hidden.get("protected_value") not in {_EMPTY, form_scan._signature(click[1] or "")}:
                return False
            field = self.active.get(key)
            if not field or field["descriptor"] != group["descriptor"]:
                return False
            value = drafting.choice_value(field, self.answers[field["id"]])
            return bool(
                value
                and value == row["_current"] == group.get("_checked_value")
                and group["_current"] == self._geared(field, group)
            )
        return False

    def _token(self, row: dict[str, Any]) -> bool:
        """A hidden token of a mapped form that still holds what the site served with this page."""
        name = row["_submit_name"]
        return (
            self.route is not None
            and row["kind"] == "hidden"
            and _TOKEN.search(name) is not None
            and (name, row["_current"]) in self._served_hidden()
        )

    def _structure(self, rows: dict[str, dict[str, Any]]) -> list[dict[str, str]]:
        differences, _kinds = self._structure_with_kinds(rows)
        return differences

    @staticmethod
    def _revealed(field: dict[str, Any], row: dict[str, Any]) -> bool:
        return (
            (field["hidden"] or field["offscreen"])
            and not any(row[name] for name in _PROTECTED)
            and not field["disabled"]
        )

    def _expected_files(self, field: dict[str, Any]) -> list[list[str]]:
        return [
            [self.files[path]["name"], self.files[path]["sha256"]]
            for path in self.package.get("uploads", {}).get(field["id"], [])
        ]

    def _value(self, row: dict[str, Any]) -> Any:
        if row["kind"] == "file":
            (control,) = self._controls(row)
            selected = control.evaluate(form_scan.FILE_INFO)
            if not selected and self.hosted and (upload := self.hosted.uploaded.get(row["name"])):
                filename, sha, _url = upload
                shown = control.evaluate("""el => {
                    const label = el.querySelector('.file-upload__filename');
                    if (!label?.checkVisibility()) return null;
                    const copy = label.cloneNode(true);
                    copy.querySelectorAll('button').forEach(button => button.remove());
                    return copy.textContent.trim();
                }""")
                if shown == filename:
                    return [[filename, sha]]
            return selected
        return row["_current"]

    def _holds(self, identity: str, row: dict[str, Any], desired: Any, actual: Any) -> bool:
        """Whether the control holds the reviewed answer, in the site's own way of showing it."""
        if _equivalent(desired, actual):
            return True
        if row["role"] == "combobox" and isinstance(actual, list):
            wanted = desired if isinstance(desired, list) else [desired]
            held = {words(item) for item in actual}
            # One answer of several is asked about while the others are still being chosen.
            return {words(item) for item in wanted} == held if desired is wanted else words(desired) in held
        if not (isinstance(desired, str) and isinstance(actual, str) and desired and actual):
            return False
        if row["kind"] == "tel":
            return same_phone(desired, actual)
        if self.shown.get(identity) == actual:
            return True
        return bool(row["role"] == "combobox" and words(desired) == words(actual))

    def _geared(self, field: dict[str, Any], row: dict[str, Any]) -> Any:
        if row["kind"] == "file":
            return self._expected_files(field)
        return _answer(row, field, self.answers[field["id"]])

    def _pick_place(self, target: ElementHandle, desired: str) -> None:
        """Choose the suggestion for a typed city, where the site lists some under a plain text box."""
        city = desired.split(",")[0].strip()
        for text in dict.fromkeys((desired, city)):
            if text != desired:
                target.fill(text, timeout=1700)
            target.press("End", timeout=1700)  # Some lists search only when a key is pressed.
            for _ in range(8):
                self.page.wait_for_timeout(250)
                listed = target.evaluate_handle(_SUGGESTIONS).get_properties().values()
                for node in filter(None, (item.as_element() for item in listed)):
                    if same_place(desired, node.inner_text()):
                        node.click(timeout=1500)
                        self.page.wait_for_timeout(200)
                        return
        target.fill(desired, timeout=1700)

    def _fill_native(self, field: dict[str, Any], row: dict[str, Any], desired: Any) -> None:
        controls = self._controls(row)
        target = controls[0]
        kind = row["kind"]
        if row["role"] == "radiogroup" and row["options"]:
            if isinstance(desired, str) and desired:
                if target.get_attribute("role") == "radiogroup":
                    loads = self.loads
                    if form_scan.choose_radio(target, row["options"], desired):
                        self._radio_clicks[row["identity"]] = (loads, row.get("_checked_value"))
                    return
                group = target.evaluate_handle("el => el.closest('[role=group]')").as_element()
                button = group and group.query_selector(f"button:text-is({json.dumps(desired)})")
                if button is not None:
                    button.click(timeout=1700)
            return
        if kind == "file":
            names = self.package.get("uploads", {}).get(field["id"], [])
            if names and (not self.hosted or self.gate.upload):
                payload: list[FilePayload] = [
                    {
                        "name": self.files[name]["name"],
                        "mimeType": self.files[name]["mimeType"],
                        "buffer": self.files[name]["buffer"],
                    }
                    for name in names
                ]
                self.gate.paused = self.gate.upload is None
                try:
                    control = (
                        target
                        if (target.get_attribute("type") or "").lower() == "file"
                        else target.query_selector("input[type=file]")
                    )
                    if control is None:
                        raise WorkspaceStateError("The website did not offer the reviewed file control.")
                    control.evaluate(form_scan.OPEN_UPLOAD)
                    control.set_input_files(payload, timeout=2000)
                    self.page.wait_for_timeout(150)
                finally:
                    self.gate.paused = False
        elif kind == "radio":
            for control, option in zip(controls, row["options"], strict=True):
                if desired and option["value"] == desired:
                    form_scan.tick(control, True, 1700)
                    return
        elif kind == "checkbox":
            if isinstance(desired, bool):
                form_scan.tick(target, desired, 1700)
        elif kind in {"select-one", "select-multiple"}:
            # A styled list keeps the real one out of sight.
            target.select_option(value=desired, timeout=1700, force=True)
        elif kind in {"color", "range"}:
            target.evaluate(
                """(el, value) => {
               el.value = value;
               el.dispatchEvent(new Event('input', {bubbles:true}));
               el.dispatchEvent(new Event('change', {bubbles:true}));
            }""",
                desired,
            )
        elif kind not in {"custom", "password", "hidden"} and not row["role"]:
            target.fill(desired, timeout=1700)
            if _PLACE.search(row["label"]) and row["kind"] == "text":
                self._pick_place(target, desired)
                self.shown[row["identity"]] = place = target.input_value(timeout=800)
                # The page keeps the chosen place's own entry in a hidden field.
                self.followed |= {
                    other["protected_value"]
                    for other in self._rows()[0].values()
                    if other["kind"] == "hidden" and place and place in str(other["_current"])
                }

    def _settle(self, loads: int) -> None:
        if self.loads != loads:
            with suppress(Error):
                self.page.wait_for_load_state("load", timeout=4000)
                self.page.wait_for_load_state("networkidle", timeout=4000)

    def _show_step(self, identity: str) -> bool:
        """Move to the form page holding this control with the form's own Next and Back buttons."""
        for _ in range(8):
            rows, _fee = self._rows()
            row = rows.get(identity)
            if row is None or not self._page_matches():
                return False
            if not row.get("step"):
                return True
            control = self._controls(row)[0]
            info = control.evaluate(_STEP_INFO)
            if info is None or info["current"] == row["step"]:
                return True
            button = control.evaluate_handle(_STEP_BUTTON, info["current"] > row["step"]).as_element()
            if button is None:
                return False
            loads = self.loads
            with suppress(Error):
                button.click(timeout=2000)
            moved = False
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline and not moved:
                self.page.wait_for_timeout(100)
                self._settle(loads)
                with suppress(Error, WorkspaceStateError):
                    latest = self._rows()[0].get(identity)
                    moved = self.loads != loads or (
                        latest is not None
                        and self._controls(latest)[0].evaluate(_STEP_INFO)["current"] != info["current"]
                    )
            if not moved:
                # The site kept the page, for example because a required field on it is empty.
                return False
        return False

    def _fill_pass(self) -> tuple[list[str], dict[str, Any]]:
        """Fill what differs and return the IDs of the fields this pass set plus diagnostic counts."""
        filled = []
        unreachable: set[int] = set()
        missed_by_kind: Counter[str] = Counter()
        unsupported_by_kind: Counter[str] = Counter()
        unreachable_count = 0
        helper_attempts = 0
        helper_successes = 0
        # Fill page by page. On each page, complete the helper work before local private values or files.
        ordered = sorted(
            self.active.items(),
            key=lambda item: (
                item[1].get("step") or 0,
                bool(item[1]["private"]) or item[1]["kind"] == "file",
            ),
        )
        for identity, field in ordered:
            if _challenge(self.page):
                break
            if any(field[name] for name in (*_PROTECTED, "voluntary", "never_held")):
                continue
            if (field.get("step") or 0) in unreachable:
                unreachable_count += 1
                missed_by_kind[field["kind"]] += 1
                continue
            current, _fee = self._rows()
            row = current.get(identity)
            if row is None or any(
                field.get(atom) != row.get(atom) for atom in ("descriptor", "action", "method")
            ):
                missed_by_kind[field["kind"]] += 1
                continue
            desired = self._geared(field, row)
            if desired is None or desired == drafting.STUDENT:
                continue
            if self._holds(identity, row, desired, self._value(row)):
                continue
            loads = self.loads
            native_failed = False
            try:
                if not self._show_step(identity):
                    unreachable.add(field.get("step") or 0)
                    unreachable_count += 1
                    missed_by_kind[row["kind"]] += 1
                    continue
                row = self._rows()[0][identity]
                self._fill_native(field, row, desired)
                if not (row["kind"] in {"custom", "password", "hidden"} or row["role"]):
                    filled.append(field["id"])
            except Error, WorkspaceStateError:
                native_failed = True
            self._settle(loads)
            parts = desired if isinstance(desired, list) else [desired]
            texts = bool(parts) and all(part and isinstance(part, str) for part in parts)
            needs_helper = (
                not field["private"]
                and texts
                and bool(row["role"] or row["kind"] == "custom")
                and row["kind"] != "file"
            )
            if needs_helper:
                helper_attempts += 1
                if all(self._helper(identity, row, field, part) for part in parts):
                    helper_successes += 1
                    filled.append(field["id"])
                else:
                    if not self.selection:
                        unsupported_by_kind[row["kind"]] += 1
                    missed_by_kind[row["kind"]] += 1
            elif native_failed:
                missed_by_kind[row["kind"]] += 1
            elif row["role"] == "combobox" and field["private"] and texts:
                picks = [(part, *self._widget(identity, row, part)) for part in parts]
                if all(widget.choose(part.__eq__, confirmed) for part, widget, confirmed in picks):
                    filled.append(field["id"])
                else:
                    missed_by_kind[row["kind"]] += 1
            elif row["kind"] in {"custom", "password", "hidden"} or (row["role"] and field["private"]):
                unsupported_by_kind[row["kind"]] += 1
                missed_by_kind[row["kind"]] += 1
        return filled, {
            "missed_by_kind": dict(missed_by_kind),
            "unsupported_by_kind": dict(unsupported_by_kind),
            "unreachable_count": unreachable_count,
            "helper_attempts": helper_attempts,
            "helper_successes": helper_successes,
        }

    def _fill(self) -> None:
        self.gate.filled = True
        # A reload can restore the site's saved draft: lost files, old values. Fill again and say so.
        self.notes = []
        passes = 0
        total_filled: set[str] = set()
        last_pass_stats: dict[str, Any] = {}
        for _ in range(3):
            passes += 1
            loads = self.loads
            filled, last_pass_stats = self._fill_pass()
            total_filled.update(filled)
            again = [key for key in dict.fromkeys(filled) if key in self.set_by_app]
            if again:
                labels = {field["id"]: field["label"] for field in self.fields.values()}
                self.notes.append(
                    "The page reloaded and restored an earlier draft. The app filled these again: "
                    + ", ".join(self.redact.text(labels[key]) for key in again)
                    + "."
                )
            self.set_by_app.update(filled)
            self.filled = True
            if self.loads == loads:
                break
        self.filled_loads = self.loads
        self.state["notes"] = [*self.saved_notes, *self.notes]
        missed_map = last_pass_stats.get("missed_by_kind", {})
        unsupported_map = last_pass_stats.get("unsupported_by_kind", {})
        self._last_fill_stats = {
            "filled_count": len(total_filled),
            "missed_count": sum(missed_map.values()),
            "missed_by_kind": missed_map,
            "unsupported_count": sum(unsupported_map.values()),
            "unsupported_by_kind": unsupported_map,
            "unreachable_count": last_pass_stats.get("unreachable_count", 0),
            "helper_attempts": last_pass_stats.get("helper_attempts", 0),
            "helper_successes": last_pass_stats.get("helper_successes", 0),
            "reload_passes": passes,
        }

    def _widget(self, identity: str, row: dict[str, Any], desired: str) -> tuple[Widget, Callable[[], bool]]:
        """One dropdown, and the check that it holds the reviewed answer."""
        widget = Widget(self._controls(row)[0], self.page.frames[row["frame"] - 1], self.page)

        def confirmed() -> bool:
            new, _fee = self._rows()
            # Text typed to search an open list is not an answer until an option is chosen.
            if identity not in new or widget.open():
                return False
            actual = self._value(new[identity])
            # A country list may show only the dial code of "United States +1".
            if actual and widget.picked == f"{desired} {actual}":
                self.shown[identity] = actual
            # A city list shows "Los Angeles, California, United States" for "Los Angeles, CA".
            if isinstance(actual, str) and self._is_place(row, desired, actual):
                self.shown[identity] = actual
            return self._holds(identity, new[identity], desired, actual)

        return widget, confirmed

    def _is_place(self, row: dict[str, Any], answer: str, shown: str) -> bool:
        if self.hosted and row["name"] == LOCATION:
            return bool(shown) and shown == self.hosted.place(answer)
        return bool(_PLACE.search(row["label"])) and same_place(answer, shown)

    def _pick(self, widget: Widget, row: dict[str, Any], desired: str, confirmed: Callable[[], bool]) -> bool:
        """Choose the option that plainly is the answer; the AI is for lists where none is."""
        if _PLACE.search(row["label"]) and not row["options"]:
            city = desired.split(",")[0].strip()
            return widget.choose(
                lambda text: self._is_place(row, desired, text), confirmed, search=(city,), first=True
            )

        def same(text: str) -> bool:
            # A country list may add the dial code: "United States +1".
            return words(text) == words(desired) or bool(re.fullmatch(re.escape(desired) + r" \+\d+", text))

        # A list may write "University of California - Los Angeles" and find it only by one part.
        parts = re.split(r",\s+|\s+[-\u2013]\s+", desired)
        return widget.choose(same, confirmed, search=tuple(dict.fromkeys((desired, *parts))))

    def _helper(self, identity: str, row: dict[str, Any], field: dict[str, Any], desired: str) -> bool:
        current, _fee = self._rows()
        latest = current.get(identity)
        if latest is None:
            return False
        if self._holds(identity, latest, desired, self._value(latest)):
            return True
        if _challenge(self.page):
            return False
        widget, confirmed = self._widget(identity, latest, desired)
        if row["role"] == "combobox" and self._pick(widget, row, desired, confirmed):
            return True
        if self.selection is None:
            return False
        source, model = self.selection
        allow_images = not any(
            self.fields[key]["private"] and bool(item["_current"])
            for key, item in current.items()
            if key in self.fields
        )

        t0 = time.monotonic()
        diag: dict[str, Any] = {}
        ok = fill_widget(
            Provider(self.root),
            source,
            model,
            widget,
            field["label"],
            desired,
            confirmed,
            self.redact,
            allow_images=allow_images,
            diag=diag,
        )
        with suppress(Exception):
            attempts = int(diag.get("ax_attempts", 0)) + int(diag.get("image_attempts", 0))
            if attempts > 0 or diag.get("outcome") == "error":
                err = diag.get("error")
                cat, loc, hint = (
                    diagnostics.classify_error(
                        self.root, err, fallback_location="student_workspace/form_widget.py:fill_widget"
                    )
                    if isinstance(err, BaseException)
                    else (None, None, None)
                )
                diagnostics.record_ai_interaction(
                    self.root,
                    self.identifier,
                    action="ai.widget_fill",
                    run_id="widget_" + secrets.token_hex(6),
                    task="form_widget_fill",
                    model=model,
                    source=source,
                    outcome="ok" if ok else ("error" if err else "partial"),
                    duration_ms=(time.monotonic() - t0) * 1000,
                    retries=max(0, attempts - 1),
                    failure_category=cat,
                    source_location=loc,
                    failure_hint=hint,
                    extra_meta={"field_kinds": {row["kind"]: 1}},
                )
        return ok

    def _compare_values_with_kinds(
        self, rows: dict[str, dict[str, Any]]
    ) -> tuple[list[dict[str, str]], dict[str, Any], dict[str, int]]:
        differences = []
        observed = {}
        kinds: Counter[str] = Counter()
        for key, field in self.active.items():
            row = rows[key]
            if any(field[name] for name in _PROTECTED):
                observed[field["id"]] = {"protected_value": row.get("protected_value")}
                continue
            if (
                field["voluntary"]
                or field.get("agreement")
                or self.package["answers"].get(field["id"]) == drafting.STUDENT
            ):
                # The student answers these in the browser. The record notes that, not the value.
                if field["required"] and self._value(row) in ("", None, [], False):
                    differences.append(
                        self._diff(field["label"], "Complete this yourself in the application browser.")
                    )
                    kinds["missing_required_student"] += 1
                else:
                    observed[field["id"]] = {"entered_by": "student"}
                continue
            desired, actual = self._geared(field, row), self._value(row)
            if (
                self.hosted
                and row["kind"] == "file"
                and desired
                and not actual
                and row["name"] not in self.hosted.uploaded
            ):
                # Hosted uploads start on the approved submit action, after other fields match.
                observed[field["id"]] = {"files": desired}
                continue
            unresolved_choice = desired is None and field["options"] and self.answers[field["id"]]
            # A box of a "select all that apply" group may stay unchecked; the group needs one choice.
            grouped = isinstance(field.get("group"), dict)
            if (
                not self._holds(key, row, desired, actual)
                or field["required"]
                and not grouped
                and desired in ("", None, [], False)
                or unresolved_choice
            ):
                message = (
                    "The selected file and its SHA-256 do not match."
                    if row["kind"] == "file"
                    else ("Enter this field as reviewed in the application browser.")
                )
                if unresolved_choice:
                    message = 'Pick the answer again or choose "Fill this in myself" in the draft view.'
                if (
                    isinstance(desired, str)
                    and isinstance(actual, str)
                    and not field["private"]
                    and desired != drafting.STUDENT
                ):
                    left, right = self.redact.text(desired)[:200], self.redact.text(actual)[:200]
                    message = f"Expected {left!r}, found {right!r}."
                differences.append(self._diff(field["label"], message))
                kinds["file_hash_mismatch" if row["kind"] == "file" else "value_mismatch"] += 1
            elif row["kind"] == "file":
                observed[field["id"]] = {"files": actual}
            else:
                observed[field["id"]] = {"answer": self.package["answers"].get(field["id"], "")}
        for question in unchosen_groups(self.active, self.answers):
            differences.append(self._diff(question, "Choose at least one answer, as reviewed."))
            kinds["value_mismatch"] += 1
        return differences, observed, dict(kinds)

    def _compare_values(self, rows: dict[str, dict[str, Any]]) -> tuple[list[dict[str, str]], dict[str, Any]]:
        differences, observed, _kinds = self._compare_values_with_kinds(rows)
        return differences, observed

    def _submit_plan(self, rows: dict[str, dict[str, Any]], observed: dict[str, Any]) -> None:
        # Only a single native form with one unambiguous POST button has a known wire format.
        candidates = {
            (row["frame"], row["form"], row["action"], row["method"])
            for row in rows.values()
            if row["form"] >= 0
        }
        if len(candidates) != 1:
            raise WorkspaceStateError("This page does not have one reviewable form. Use the copy sheet.")
        frame, index, action, method = candidates.pop()
        if method != "post" and not self.hosted:
            raise WorkspaceStateError(
                "This Greenhouse page uses a separate upload and submission flow. Use the copy sheet."
            )
        if frame != 1 or drafting._origin(action) != drafting._origin(self.url):
            raise WorkspaceStateError(
                "The form uses a different destination or an unsupported submission method."
            )
        form = self.page.locator("form").nth(index)
        buttons = [
            node
            for node in self.page.query_selector_all("button,input[type=submit]")
            if node.is_visible()
            and node.evaluate("(el, i) => el.type === 'submit' && el.form === document.forms[i]", index)
        ]
        if len(buttons) != 1:
            raise WorkspaceStateError("The form's Submit button could not be identified safely.")
        button = buttons[0]
        if button.evaluate("""el => ['formaction','formmethod','formenctype','formtarget','name']
                                .some(key => el.hasAttribute(key))
                                || el.form.target && el.form.target !== '_self'"""):
            raise WorkspaceStateError("The Submit button overrides the reviewed form settings.")
        if not form.count():
            raise WorkspaceStateError("The reviewed form disappeared.")
        if self.hosted:
            if (
                method != "get"
                or not self.hosted.configured
                or form.get_attribute("id") != "application-form"
            ):
                raise WorkspaceStateError(
                    "The hosted Greenhouse job could not be verified. Use the copy sheet."
                )
            values = self._hosted_values(rows)
            timezone = self.page.evaluate("() => Intl.DateTimeFormat().resolvedOptions().timeZone")
            self.plan = self.hosted.destination, self.hosted.expected(values, timezone), observed, button
            return
        wire: Payload = Counter()
        for row in rows.values():
            if row["form"] != index or row["frame"] != 1 or row["disabled"] or not row["_submit_name"]:
                continue
            name, kind, value = row["_submit_name"], row["kind"], self._value(row)
            if kind == "file":
                if value:
                    for filename, digest in value:
                        wire[file_entry(name, filename, digest)] += 1
                else:
                    wire[file_entry(name, "")] += 1
            elif kind == "checkbox":
                if value is True:
                    wire[text_entry(name, row.get("option") or "on")] += 1
            elif kind == "radio" and not value:
                continue
            elif isinstance(value, list):
                for choice in value:
                    wire[text_entry(name, choice)] += 1
            elif isinstance(value, str):
                wire[text_entry(name, value)] += 1
        self.plan = action, wire, observed, button

    def _hosted_values(self, rows: dict[str, dict[str, Any]]) -> dict[str, Any]:
        assert self.hosted is not None
        values: dict[str, Any] = {}
        for key, field in self.fields.items():
            row = rows[key]
            name = row["name"]
            if any(field[flag] for flag in (*_PROTECTED, "never_held", "voluntary")):
                continue
            if row["kind"] == "file":
                assignment = self._expected_files(field)
                if assignment and (
                    len(assignment) != 1
                    or not ATTACHMENT.fullmatch(name)
                    or name not in self.hosted.questions
                ):
                    raise WorkspaceStateError("The selected file has no known Greenhouse upload field.")
                continue
            answer = self.answers[field["id"]]
            if row["kind"] == "checkbox" and name.endswith("[]"):
                if _answer(row, field, answer):
                    option = row["_dom_id"].removeprefix(name + "_")
                    if not option.isdecimal():
                        raise WorkspaceStateError("A Greenhouse checkbox option could not be verified.")
                    values.setdefault(name, []).append(option)
            elif name:
                if row["role"] != "combobox":
                    values[name] = self._geared(field, row)
                elif row["multiple"]:
                    values[name] = [_choice(field, item) for item in answer.splitlines() if item]
                else:
                    values[name] = _choice(field, answer)
        return values

    def _upload_hosted(self, field: dict[str, Any], row: dict[str, Any], filename: str, sha: str) -> None:
        hosted = self.hosted
        assert hosted is not None
        name = row["name"]
        if name not in hosted.presign:
            raise WorkspaceStateError(
                "Greenhouse did not provide an upload destination for the reviewed file."
            )

        def send(route: Route) -> bool:
            if name in hosted.uploaded or self.wire_issue:
                return False
            try:
                if route.request.frame != self.page.main_frame or not self._page_matches():
                    raise WorkspaceStateError("The page left the confirmed job during the Greenhouse upload.")
                remote = hosted.check_upload(route.request, name, filename, sha)
                # The browser sends the checked file itself: the page shows it as attached only once it
                # has seen the upload progress and the storage accept it.
                with self._binding_locks():
                    hosted.uploaded[name] = filename, sha, remote
                    route.continue_()
                return True
            except (Error, OSError, TypeError, ValueError, KeyError, WorkspaceStateError) as exc:
                self.wire_issue = (
                    str(exc)
                    if isinstance(exc, WorkspaceStateError)
                    else "The Greenhouse upload could not be verified."
                )
                return False

        self.gate.upload = send
        self.gate.preflight = {hosted.upload_url}
        self.wire_issue = ""
        try:
            self._fill_native(field, row, [[filename, sha]])
            deadline = time.monotonic() + 12
            while name not in hosted.uploaded and not self.wire_issue and time.monotonic() < deadline:
                self.page.wait_for_timeout(100)
        finally:
            self.gate.upload = None
            self.gate.preflight.clear()
        if name in hosted.uploaded:
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                if _equivalent(self._value(row), [[filename, sha]]):
                    return
                self.page.wait_for_timeout(100)
            del hosted.uploaded[name]
        raise WorkspaceStateError(self.wire_issue or "The Greenhouse attachment could not be verified.")

    def _upload_attachments(self) -> None:
        assert self.hosted is not None
        rows, _fee = self._rows()
        for key, field in self.fields.items():
            if field["kind"] != "file":
                continue
            assignment = self._expected_files(field)
            if assignment and rows[key]["name"] not in self.hosted.uploaded:
                ((filename, sha),) = assignment
                self._upload_hosted(field, rows[key], filename, sha)

    def recheck(self) -> dict[str, Any]:
        if self.manual_observed is not None:
            return dict(self.state)
        self.gate.allowed = None
        if self.gate.signing_in and self.gate.opening_redirect and not self._page_matches():
            return self._status("handoff", "Finish signing in and return to the reviewed form, then recheck.")
        self.gate.signing_in = False
        self._handed = None
        if self.gate.release_started or self.state["state"] == "submitted":
            return self.tick()
        drafting.confirmed(self.root, self.identifier, self.binding)
        if self.route is not None:
            return self._recheck_route()
        return self._verify() or self._finish()

    def _pause(self) -> dict[str, Any] | None:
        """A security check or a cookie choice only the student can settle."""
        if _challenge(self.page):
            return self._status(
                "captcha", "Complete the security check yourself in the application browser, then recheck."
            )
        if not _cookies(self.page):
            return self._status(
                "cookies", "Choose your cookie settings in the application browser, then recheck."
            )
        return None

    def _verify(self) -> dict[str, Any] | None:
        """Compare the page with the reviewed fields and fill what differs. A status when the app
        must stop; None when everything on the page matches."""
        if not self._page_matches():
            return self._status(
                "blocked", "The page URL changed.", [self._diff("Destination", "Open the saved form again.")]
            )
        if paused := self._pause():
            return paused
        rows, fee = self._rows()
        differences, struct_kinds = self._structure_with_kinds(rows)
        if differences:
            self._last_mismatch_stats = {
                "mismatch_count": len(differences),
                "structure_mismatch_count": len(differences),
                "value_mismatch_count": 0,
                "mismatch_kinds": struct_kinds,
            }
            return self._status("blocked", "The live form differs from the reviewed package.", differences)
        if not self.filled or self.loads != self.filled_loads:
            self._fill()
            if self.gate.saves is not None:
                # The page saves an answer a moment after it is typed or left, and a file once uploaded.
                self.page.evaluate("() => document.activeElement?.blur()")
                self.page.wait_for_timeout(1200)
                with suppress(Error):
                    self.page.wait_for_load_state("networkidle", timeout=15_000)
                # It may draw itself again from what it saved first, and drop what was typed meanwhile.
                self._fill_pass()
                self.page.wait_for_timeout(800)
        if _challenge(self.page):
            return self._status(
                "captcha", "Complete the security check yourself in the application browser, then recheck."
            )
        if not self._page_matches():
            return self._status(
                "blocked", "The page URL changed.", [self._diff("Destination", "Open the saved form again.")]
            )
        rows, fee = self._rows()
        differences, struct_kinds = self._structure_with_kinds(rows)
        if differences:
            self._last_mismatch_stats = {
                "mismatch_count": len(differences),
                "structure_mismatch_count": len(differences),
                "value_mismatch_count": 0,
                "mismatch_kinds": struct_kinds,
            }
            return self._status("blocked", "The live form differs from the reviewed package.", differences)
        revealed = {key for key in self.active if key in rows and self._revealed(self.active[key], rows[key])}
        if rows.keys() - self.active.keys() or revealed:
            portable = [
                {key: value for key, value in row.items() if not key.startswith("_")} for row in rows.values()
            ]
            self.state["draft"] = drafting.refresh_after_filling(
                self.root,
                self.identifier,
                self.binding,
                portable,
                fee=fee,
                revealed=revealed,
                step=self._steps_of(self.page_no)[0] if self.route is not None else None,
            )
            return self._status(
                "review", "The form revealed a new question. Draft it and review the updated package."
            )
        if fee:
            return self._status("blocked", "The form now mentions a fee or payment. Use the copy sheet.")
        differences, observed, val_kinds = self._compare_values_with_kinds(rows)
        if differences:
            self._last_mismatch_stats = {
                "mismatch_count": len(differences),
                "structure_mismatch_count": 0,
                "value_mismatch_count": len(differences),
                "mismatch_kinds": val_kinds,
            }
            return self._status(
                "handoff", "Complete the listed fields in the application browser, then recheck.", differences
            )
        self._last_mismatch_stats = {
            "mismatch_count": 0,
            "structure_mismatch_count": 0,
            "value_mismatch_count": 0,
        }
        self._last = (rows, observed)
        return None

    def _finish(self, ends_with: str = "") -> dict[str, Any]:
        """Everything matches: the student clicks Submit, or a hosted Greenhouse form gets ready to send."""
        rows, observed = self._last
        if self.route is not None:
            observed = dict(self._seen)
        if self.gate.saves is not None and self.gate.saves.missing():
            return self._status(
                "handoff",
                "The site did not save everything the app filled in. Check each answer and file in the "
                "application browser and enter again what is missing, then recheck.",
            )
        if greenhouse.posting(self.url) is None:
            self.manual_observed = observed
            self.selection = None
            self.receipt_before = self._receipt_shown()
            self._watch_frames()
            button = (
                f"The {ends_with!r} button submits: click it"
                if ends_with
                else (f"Click “{self.submit_label or 'Submit'}”")
            )
            return self._status(
                "manual_submit",
                f"The form is filled in and matches what you confirmed. {self._unseen()}{button} yourself "
                "in the application browser.",
            )
        try:
            self._submit_plan(rows, observed)
        except WorkspaceStateError as exc:
            return self._status("blocked", str(exc))
        self.gate.rejected = False
        return self._status("ready", "The live form matches this confirmed package.")

    # ----- a mapped route: the pages the scout saw, replayed one by one -----

    @property
    def _mapped_steps(self) -> int:
        return max((step for page in self.pages for step in page["steps"]), default=0)

    def _steps_of(self, number: int) -> list[int]:
        """The form's steps the page holds. A page after the mapped ones holds one."""
        if number <= len(self.pages):
            return list(self.pages[number - 1]["steps"])
        return [self._mapped_steps + number - len(self.pages)]

    def _count(self) -> int:
        """The form's pages: the mapped ones, and those a saving site showed after them."""
        latest = max((field.get("step") or 1 for field in self.fields.values()), default=1)
        return max(self.page_no, len(self.pages) + max(0, latest - self._mapped_steps))

    def _set_page(self, number: int) -> None:
        if number != self.page_no or not self.active:
            self.filled = False
        self.page_no = number
        steps = self._steps_of(number)
        self.active = {key: field for key, field in self.fields.items() if (field.get("step") or 1) in steps}

    def _raw_rows(self) -> tuple[list[dict[str, Any]], bool]:
        try:
            rows, fee = form_scan._extract(self.page, self.url, live=True, anywhere=True, scoped=True)
        except WorkspaceStateError as exc:
            if "no application fields" in str(exc):
                return [], False
            raise
        assert self.route is not None
        skip = self.route["skip"] or ()
        return [row for row in scout._scoped(rows) if row["identity"] not in skip], fee

    @staticmethod
    def _normalised(rows: list[dict[str, Any]], first: int) -> dict[str, dict[str, Any]]:
        """The page's controls under the identities the package holds them by."""
        result: dict[str, dict[str, Any]] = {}
        for source in rows:
            row = {**source, "_raw": source["identity"]}
            row.pop("scope", None)
            row["identity"] = form_map.step_identity(row["_raw"], row.get("step") or first)
            result[row["identity"]] = row
        return result

    def _locate(self) -> int | None:
        """Which page of the form the browser shows, from its controls; the current page first."""
        raw, _fee = self._raw_rows()
        close: list[int] = []
        for number in [self.page_no, *(n for n in range(1, self._count() + 1) if n != self.page_no)]:
            steps = self._steps_of(number)
            have = self._normalised(raw, steps[0])
            want = {
                key
                for key, field in self.fields.items()
                if (field.get("step") or 1) in steps
                and not field.get("conditional")
                and not any(field[name] for name in _PROTECTED)
            }
            if want and want <= have.keys():
                # Two steps can name their controls alike: the one whose wording matches is meant.
                if all(self.fields[key].get("descriptor") == have[key].get("descriptor") for key in want):
                    return number
                close.append(number)
        return close[0] if close else None

    def _carries(self, address: str) -> bool:
        """Whether the path or query of an address holds an answer: one in full, a short one as a
        whole part of it, or any value under the name of one of the form's questions."""
        parts = urlsplit(address)
        plain = unquote_plus(f"{parts.path}?{parts.query}").casefold()
        pairs = [
            (name.casefold(), value.strip().casefold())
            for name, value in parse_qsl(parts.query, keep_blank_values=True)
        ]
        pieces = {value for _name, value in pairs} | set(unquote(parts.path).casefold().split("/"))
        return any(
            value in plain if len(value) >= 4 else value in pieces and not value.isdigit()
            for value in self.values
        ) or any(value and name in self.names for name, value in pairs)

    def _wall(self) -> dict[str, Any] | None:
        stopped = self._pause()
        if stopped is None:
            found = scout.wall_of(self.page)
            if not found or not found[1]:
                return None
            stopped = self._status(
                "handoff",
                f"{scout.TITLES[found[0]]}. "
                + (
                    "Your answers are already in this window, so the app lets nothing be sent from it. "
                    "Select Open to sign in, sign in there, then select Open and fill form again. "
                    if self.gate.filled
                    else "Do it yourself in the application browser, then recheck. "
                )
                + "The app never types a password.",
            )
        # Until the app fills something, the page holds nothing of the student's to protect.
        self.gate.signing_in = not self.gate.filled
        return stopped

    def _recheck_route(self) -> dict[str, Any]:
        replayed = False
        trusted = False  # The app's own Next just moved the form on: this page is the expected one.
        for _ in range(self._count() + 3):
            if stopped := self._wall():
                return stopped
            if not trusted:
                located = self._locate() if self._page_matches() else None
                if located is None:
                    if replayed:
                        return self._lost()
                    replayed = True
                    stopped = self._replay(fresh=self._fresh)
                    self._fresh = False
                    if stopped:
                        return stopped
                    continue
                self._set_page(located)
            trusted = False
            if stopped := self._verify():
                return stopped
            self._seen.update(self._last[1])
            self._checked.add(self.page_no)
            stopped = self._leave()
            if stopped:
                return stopped
            trusted = True
        return self._status("blocked", "The form has more steps than the app follows.")

    def _unseen(self) -> str:
        """A site can open on a later step, with what it saved before on the earlier ones."""
        steps = [str(number) for number in range(1, self.page_no) if number not in self._checked]
        if not steps:
            return ""
        return (
            f"The form did not show step {', '.join(steps)}, so the app could not compare what the site "
            "holds there: check it yourself before you submit. "
        )

    def _hand_over(self, message: str) -> dict[str, Any]:
        """Leave the rest of the form to the student: their next click on one of its buttons opens
        the way out, and the app itself presses and sends nothing more."""
        self._handed = dict(self._seen)
        self.receipt_before = self._receipt_shown()
        self._watch_frames()
        return self._status("handoff", f"{message} {self._unseen()}".strip())

    def _lost(self) -> dict[str, Any]:
        where = f"Step {self.page_no} of {self._count()}"
        if self._page_matches():
            differences = self._structure(self._rows()[0])
        else:
            differences = [self._diff("Destination", "Open the saved form again.")]
        return self._status(
            "blocked", f"{where}: the live form differs from the reviewed package.", differences
        )

    def _settle_page(self) -> None:
        with suppress(Error):
            self.page.wait_for_load_state("load", timeout=3000)
        with suppress(Error):
            self.page.wait_for_timeout(250)

    def _replay(self, *, fresh: bool) -> dict[str, Any] | None:
        """Open the listing and press the Apply controls the scout pressed. A status when it can't."""
        assert self.route is not None
        if not fresh:
            try:
                response = self.page.goto(self.url, wait_until="domcontentloaded", timeout=15_000)
            except Error:
                response = None
            if response is None or response.status >= 400:
                return self._status("blocked", "The browser could not load the reviewed link.")
            self._settle_page()
        for entry in self.route["apply"]:
            if stopped := self._wall():
                return stopped
            control, problem = self._match(scout.controls_of(self.page), entry["label"], entry.get("href"))
            if control is None:
                return self._status(
                    "blocked", f"The way into the form changed: {problem}", [self._diff("Apply", problem)]
                )
            if self._final_looking(control) or not self._click(control, adopt=True):
                problem = f"The {entry['label']!r} control did not open the form."
                return self._status("blocked", problem, [self._diff("Apply", problem)])
        return None

    @staticmethod
    def _match(
        controls: list[scout._Control], label: str, href: str | None = None
    ) -> tuple[scout._Control | None, str]:
        """The one control with this label: never a guess when it is missing or there are several.
        Links to the same address are one control (the Apply at a listing's top and bottom)."""
        wanted = " ".join(label.split()).casefold()
        found = [item for item in controls if " ".join(item.name.split()).casefold() == wanted]
        if not found:
            return None, f"There is no {label!r} control on the page."
        enabled = [item for item in found if not item.disabled]
        if not enabled:
            return None, f"The {label!r} control is not enabled."
        if len(enabled) > 1 and href:
            enabled = [item for item in enabled if item.href == href] or enabled
        first = enabled[0]
        # An address in the page or a script says nothing about where a click goes, and the scan
        # cuts a long one (at 200 characters), so neither proves that two links are the same.
        proves = first.href and len(first.href) < 200 and not re.match(r"#|javascript:", first.href, re.I)
        if len(enabled) > 1 and not (
            proves and all((item.href, item.frame) == (first.href, first.frame) for item in enabled)
        ):
            return None, f"More than one control is called {label!r}."
        return first, ""

    def _final_looking(self, control: scout._Control) -> bool:
        frame = self.page.frames[control.frame - 1]
        try:
            return bool(frame.locator(f'[data-scout-ref="{control.ref}"]').evaluate(_FINAL_LOOK))
        except Error:
            return True

    def _click(self, control: scout._Control, *, adopt: bool = False) -> bool:
        """Press a mapped control and say whether the page, a panel or a new tab changed."""
        known = set(self.page.context.pages)
        frame, loads = self.page.frames[control.frame - 1], self.loads

        def shown() -> tuple[str, str]:  # A form embedded in a frame moves on only there.
            return scout.signature_of(self.page), scout.signature_of(frame)

        before = shown()
        self.gate.adopting = adopt
        try:
            try:
                scout.click_control(self.page, control)
            except Error, WorkspaceStateError:
                return False
            started = time.monotonic()
            fresh: list[Page] = []
            changed = False
            # A new tab, or a request the app let through, gets the time the gate gives its reply.
            while not changed and time.monotonic() - started < (14 if fresh or self.step_sent else 5):
                with suppress(Error):
                    self.page.wait_for_timeout(150)
                opened = self.page.context.pages
                fresh = [page for page in opened if page not in known and not page.is_closed()]
                if adopt:
                    form = next((page for page in fresh if _bare(page.url) in (self.gate.routes or ())), None)
                    if form is not None:
                        self._adopt(form)
                        return True
                changed = self.page.is_closed() or self.loads != loads or shown() != before
        finally:
            self.gate.adopting = False
            self.gate.page = self.page
            for page in self.page.context.pages:
                if page not in known and page != self.page:
                    with suppress(Error):
                        page.close()
        if changed:
            self._settle_page()
        return changed

    def _adopt(self, page: Page) -> None:
        """The form opened in a new tab: it is the application page from here on."""
        old = self.page
        with suppress(Error):
            old.remove_listener("load", self._loaded)
        self.page = self.gate.page = page
        page.on("load", self._loaded)
        with suppress(Error):
            self.cdp.detach()
        self.cdp = page.context.new_cdp_session(page)
        self._install_click_listener(self.cdp)
        with suppress(Error):
            old.close()
        self._settle_page()

    def _leave(self) -> dict[str, Any] | None:
        """Once a page matches, move on to the next one. A status at the form's end, or where the
        app stops and the student goes on."""
        assert self.route is not None
        number = self.page_no
        page = self.pages[number - 1] if number <= len(self.pages) else None
        if page is not None and number == len(self.pages) and self.route["complete"]:
            return self._finish()
        where = f"Step {number} of {self._count()}"
        if page is None or not page["next"]:
            return self._hand_over(
                f"{where}: the app could read the form only this far. Continue yourself in the application "
                "browser; the app sends nothing more."
            )
        label = page["next"]
        control, problem = self._match(scout.form_controls(scout.controls_of(self.page)), label)
        if control is None:
            return self._status("blocked", f"{where}: {problem}", [self._diff(where, problem)])
        if self._final_looking(control):
            return self._finish(label)  # A Next that submits is the form's end: the student clicks it.
        if self.route["saves_each_step"] and form_map.SAVES_NOTICE not in self.package["warnings"]:
            return self._hand_over(
                f"{where}: this site saves each step, and the confirmed package does not say so, so the app "
                "stops here and sends nothing. Scan the form again and confirm the new package, or "
                "continue yourself."
            )
        return self._advance(control, label, where)

    def _advance(self, control: scout._Control, label: str, where: str) -> dict[str, Any] | None:
        """Press Next. On a saving site only the one verified request may leave."""
        assert self.route is not None
        self.step_sent, self.step_issue = False, ""
        refused = self.gate.refused
        # The pressed button's own label travels with a form that names its button.
        self._served = self._served_hidden() | {("", label)}
        self.click_time = time.monotonic()
        self.gate.step = self._release_step if self.route["saves_each_step"] else None
        try:
            clicked = self._click(control)
        finally:
            self.gate.step = None
        if self.step_sent:
            self.saved_notes.append(
                f"Step {self.page_no}: the app sent your confirmed answers for this step to the "
                "employer when it pressed Next, as the package said it would."
            )
            self.state["notes"] = [*self.saved_notes, *self.notes]
        if clicked:
            if self.step_sent and self.gate.routes is not None:
                # The saved step answered with a page of the form's own site: it is part of the form now.
                with suppress(ValueError):
                    if form_scan._address(self.page.url) == self._saved_to:
                        self.gate.routes.add(_bare(self.page.url))
            found = self._locate() if self._page_matches() else None
            if found is None and self.step_sent and self._receipt():
                # Next was the form's end after all. Only the student can say so for the record.
                self.manual_observed = dict(self._seen)
                self.gate.student_control = True
                return self._status(
                    "student_control",
                    f"{where}: after Next the site says it received your application. Check the page, then "
                    "confirm receipt here.",
                )
            if found in (None, self.page_no + 1):
                self._set_page(self.page_no + 1)
                return None
            if found != self.page_no:
                problem = f"Next led to step {found}, not step {self.page_no + 1}."
                return self._status("blocked", f"{where}: {problem}", [self._diff(where, problem)])
        why = self.step_issue or (
            "The site tried to send something the app stopped." if self.gate.refused > refused else ""
        )
        sent = "Only this step's confirmed answers were sent." if self.step_sent else "Nothing was sent."
        return self._hand_over(
            f"{where}: the form did not move on after Next. {why} {sent} Continue yourself "
            "in the application browser, or use the copy sheet.".replace("  ", " ")
        )

    def _receipt(self) -> bool:
        with suppress(Error):
            return receipt_text(self.page.locator("body").inner_text(timeout=800)[:100_000])
        return False

    def _receipt_shown(self) -> bool:
        """Whether the page, or a form embedded in it, says it received the application."""
        for frame in self.page.frames:
            with suppress(Error):
                if receipt_text(frame.locator("body").inner_text(timeout=800)[:100_000]):
                    return True
        return False

    def _sendable(self, upto: int) -> tuple[set[str], set[tuple[str, str]]]:
        """The text values and files of the confirmed package for the steps up to this one."""
        values = set(_NOT_A_VALUE)
        files = {file_entry("", "")[2:]}
        for field in self.fields.values():
            if (field.get("step") or 1) > upto:
                continue
            if field["kind"] == "file":
                files.update((name, sha) for name, sha in self._expected_files(field))
            else:
                values |= self._held(field)
        return values, files

    def _release_step(self, request: Request) -> bool:
        """Approve the one request a Next click may send on a site that saves each step: a POST from
        the form's own page to its own origin, holding only values and files from the confirmed
        package for the steps up to and including this one."""
        try:
            if (
                self.step_sent
                or time.monotonic() - self.click_time > 8
                or request.method != "POST"
                or request.frame != self.page.main_frame
                or not self._page_matches()
                or form_scan._address(request.url) != form_scan._address(self.page.url)
            ):
                return False
            names, pairs, files = _wire(request)
            parts = urlsplit(request.url)
            # The reviewed form's own address may hold a query; any other query is read like the body.
            actions = {field["action"] for field in self.active.values()}
            reviewed = any(form_scan._same_page(request.url, action) for action in actions)
            if not reviewed:
                query = parse_qsl(parts.query, keep_blank_values=True)
                names += [name for name, _value in query]
                pairs += query
        except Error, ValueError, UnicodeError, RecursionError:
            self.step_issue = "The app could not read what the site was about to send."
            return False
        if any(_names_final(text) for text in [parts.path, *names]):
            self.step_issue = "What the site was about to send looks like submitting the application."
            return False
        allowed, sendable = self._sendable(max(self._steps_of(self.page_no)))
        secret = [value for value in allowed if len(value) >= 4]
        if (
            any(value not in allowed and not self._from_site(name, value) for name, value in pairs)
            or any(entry not in sendable for entry in files)
            or any(part in name for name in names for part in secret)
            or not reviewed
            and self._carries(parts.path)
        ):
            self.step_issue = "The site was about to send something that is not in your confirmed package."
            return False
        self.step_sent = True
        self._saved_to = form_scan._address(request.url)
        return True

    def _from_site(self, name: str, value: str) -> bool:
        """Whether a value only goes back where it came from: a hidden input exactly as the site
        served it, or the label of the button the app pressed. One that holds an answer is neither."""
        return ((name, value) in self._served and not self._carries("?" + urlencode({"": value}))) or (
            "",
            value,
        ) in self._served

    def _arm(self, method: str) -> None:
        self.click_time = 0.0
        self.armed_at = time.monotonic()
        self.gate.rejected = False
        self.wire_issue = ""
        self.method = method
        self.gate.allowed = self._authorize
        if self.hosted:
            self.gate.preflight = {self.hosted.destination}

    @contextmanager
    def _binding_locks(self) -> Iterator[None]:
        with ExitStack() as locks:
            for name in ("application-drafting", "applications", "personal-details"):
                locks.enter_context(workspace_lock(self.root, name))
            drafting.confirmed(self.root, self.identifier, self.binding)
            if read_json(self.journal, {}).get("pending") or self._existing():
                raise WorkspaceStateError("This package already has a pending or recorded submission.")
            yield

    @contextmanager
    def _authorize(self, request: Request) -> Iterator[bool]:
        if self.hosted and not self.hosted.is_submission(request):
            yield False
            return
        valid = False
        try:
            if self.plan is not None:
                action, expected, _observed, _button = self.plan
                clicked = self.click_time >= self.armed_at and time.monotonic() - self.click_time <= 15
                if clicked and request.frame == self.page.main_frame and self._page_matches():
                    if self.hosted:
                        self.hosted.check_submission(request, cast("dict[str, Any]", expected))
                        valid = True
                    else:
                        valid = (
                            form_scan._same_page(request.url, action) and request_payload(request) == expected
                        )
        except WorkspaceStateError as exc:
            self.wire_issue = str(exc)
        except Error, OSError, ValueError:
            if self.hosted:
                self.wire_issue = "The Greenhouse JSON request could not be verified."
        if not valid:
            self.gate.allowed = None
            self.gate.preflight.clear()
            self.gate.rejected = True
            yield False
            return
        with ExitStack() as locks:
            try:
                locks.enter_context(self._binding_locks())
                atomic_json(self.journal, {"pending": True, "binding": self.binding, "started_at": utc_now()})
            except OSError, ValueError, WorkspaceStateError:
                self.gate.allowed = None
                self.gate.preflight.clear()
                self.gate.rejected = True
                yield False
            else:
                yield True

    def submit(self) -> dict[str, Any]:
        if greenhouse.posting(self.url) is None:
            raise WorkspaceStateError("Only a checked Greenhouse posting can use the app's Submit action.")
        if self.recheck()["state"] != "ready":
            return dict(self.state)
        if self.hosted:
            try:
                self._upload_attachments()
            except WorkspaceStateError as exc:
                return self._status("blocked", str(exc))
            if self.recheck()["state"] != "ready":
                return dict(self.state)
        assert self.plan is not None
        self._arm("automated")
        self.click_time = time.monotonic()
        with suppress(Error):
            self.plan[3].click(timeout=5500)
        return self.tick(wait=True)

    def tick(self, *, wait: bool = False) -> dict[str, Any]:
        if self.state["state"] == "submitted":
            return dict(self.state)
        if self.page.is_closed():
            if self.gate.student_control and self.manual_observed is not None:
                return dict(self.state)  # Submitted, then closed: whether it arrived is still open.
            return self._status("closed", "The application browser was closed.")
        if self.manual_observed is not None:
            # The student clicked Submit and the site answered: nothing is left for them to confirm.
            if self._student_clicked and not self.receipt_before and self._receipt_shown():
                return self.record_student("The site says it received your application. It is recorded here.")
            return dict(self.state)
        if wait:
            # A site may run its own check on the applicant before it sends anything.
            for _ in range(20 if self.hosted else 1):
                with suppress(Error):
                    self.page.wait_for_timeout(700)
                if self.gate.receipt or self.gate.rejected or self.wire_issue or _challenge(self.page):
                    break
        if self.gate.release_started:
            self.gate.allowed = None
            self.gate.preflight.clear()
            if (
                self.gate.receipt
                or self.gate.response_status in {302, 303}
                and receipt_text(self.page.locator("body").inner_text(timeout=800)[:100_000])
            ):
                if self.plan is None:
                    return self._status(
                        "unverified", "The receipt arrived without a readable package record."
                    )
                _action, _expected, observed, _button = self.plan
                with workspace_lock(self.root, "application-drafting"):
                    record = drafting.record_confirmed(
                        self.root,
                        self.identifier,
                        self.package,
                        self.authorized,
                        self.method,
                        observed=observed,
                        file_contents={
                            name: entry["buffer"]
                            for name, entry in self.files.items()
                            if name != drafting.TRANSCRIPT
                        },
                    )
                    atomic_json(
                        self.journal, {"pending": False, "binding": self.binding, "recorded_at": utc_now()}
                    )
                self.state["submission"] = {
                    "method": record["method"],
                    "submission_id": record["submission_id"],
                }
                return self._status(
                    "submitted", "The site confirmed receipt and the application was recorded."
                )
            return self._status(
                "unverified", "A request was sent. Verify receipt in the browser before trying again."
            )
        if (self.gate.rejected or self.wire_issue) and self.state["state"] == "ready":
            return self._status(
                "blocked",
                self.wire_issue or "The outgoing request did not match the confirmed package or destination.",
            )
        return dict(self.state)

    def record_student(
        self, message: str = "You said the site received your application. It is recorded here."
    ) -> dict[str, Any]:
        if self.state["state"] == "submitted":
            return dict(self.state)
        if not self.gate.student_control or self.manual_observed is None:
            raise WorkspaceStateError("Submit the application yourself before confirming receipt.")
        with workspace_lock(self.root, "application-drafting"):
            record = drafting.record_confirmed(
                self.root,
                self.identifier,
                self.package,
                self.authorized,
                "student",
                observed=self.manual_observed,
                file_contents={
                    name: item["buffer"] for name, item in self.files.items() if name != drafting.TRANSCRIPT
                },
            )
        self.state["submission"] = {"method": "student", "submission_id": record["submission_id"]}
        return self._status("submitted", message)
