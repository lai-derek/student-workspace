"""Fill and compare a confirmed package in the application browser."""

from __future__ import annotations

import base64
import hashlib
import mimetypes
import re
import secrets
import time
from collections import Counter
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlsplit

from playwright.sync_api import BrowserContext, ElementHandle, Error, FilePayload, Page, Request, Route

from . import applications, diagnostics, drafting, form_scan, greenhouse, submissions
from .agent.privacy import Redactor
from .agent.provider import OpenAI
from .agent.runner import Source
from .application_files import application_file
from .form_browser import MAX_PAYLOAD, Gate, Payload, file_entry, receipt_text, request_payload, text_entry
from .form_widget import Widget, fill_widget
from .greenhouse_transport import ATTACHMENT, Hosted
from .state import WorkspaceStateError, atomic_json, read_json, secure_workspace_path, utc_now, workspace_lock

_PROTECTED = ("hidden", "offscreen", "disabled")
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


def _challenge(page: Page) -> bool:
    selector = (
        'iframe[src*="recaptcha"][src*="bframe"], iframe[src*="hcaptcha.com"], '
        'iframe[src*="challenges.cloudflare.com"], [data-captcha-challenge], iframe[title*="challenge" i]'
    )
    for node in page.locator(selector).all():
        box = node.bounding_box(timeout=400)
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
            field["id"]: drafting.expand(self.package["answers"].get(field["id"], ""), self.authorized)
            for field in self.fields.values()
        }
        self.page = context.pages[0] if context.pages else context.new_page()
        context.on("page", self._other_page)
        self.loads = 0
        self.filled_loads = -1
        self.notes: list[str] = []
        self.set_by_app: set[str] = set()
        self.page.on("load", self._loaded)
        self.gate = Gate(self.page, self.url)
        self.gate.actions = {field["action"] for field in self.fields.values()} | {self.url}
        self.hosted = Hosted.for_page(self.url)
        if self.hosted:
            if self.package.get("submit_url") != self.hosted.destination:
                raise WorkspaceStateError("Scan and confirm the hosted Greenhouse submission destination.")
            self.gate.actions.add(self.hosted.destination)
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
        expected = {file["path"]: file for file in self.package["files"]}
        assignments = [name for names in paths.values() for name in names]
        if assignments and (len(set(assignments)) != len(assignments) or set(assignments) != expected.keys()):
            raise WorkspaceStateError("Assign each attachment to its confirmed upload field.")
        if expected and not assignments:
            raise WorkspaceStateError("Assign each attachment to its confirmed upload field.")
        if sum(int(item["bytes"]) for item in expected.values()) > MAX_PAYLOAD - 1_000_000:
            raise WorkspaceStateError("Attachments are too large for browser submission. Use the copy sheet.")
        result = {}
        for name, item in expected.items():
            if name == drafting.TRANSCRIPT:
                data = base64.b64decode(self.authorized["transcript"])
                filename = "transcript.pdf"
            else:
                path = application_file(self.root, self.identifier, name)
                with path.open("rb") as stream:
                    data = stream.read(MAX_PAYLOAD)
                filename = path.name
            if hashlib.sha256(data).hexdigest() != item["sha256"]:
                raise WorkspaceStateError("An attachment changed. Review the package again.")
            result[name] = {
                "name": filename,
                "mimeType": mimetypes.guess_type(filename)[0] or "application/octet-stream",
                "buffer": data,
                "sha256": item["sha256"],
            }
        return result

    def _other_page(self, page: Page) -> None:
        if page != self.page:
            page.close()

    def _loaded(self, _page: Page) -> None:
        self.loads += 1

    def close(self, *, keep_page: bool = False) -> None:
        self.page.context.remove_listener("page", self._other_page)
        with suppress(Error):
            self.page.remove_listener("load", self._loaded)
        self.gate.close(keep_page=keep_page)
        with suppress(Error):
            self.cdp.detach()

    def _install_click_listener(self) -> None:
        # The listener lives in an isolated world the page cannot reach, and it is installed again
        # in every new document, so it survives the page reloading itself.
        world = "Student Workspace " + secrets.token_hex(12)
        name = "sw_click_" + secrets.token_hex(12)
        self.cdp.send("Runtime.enable")
        self.cdp.send("Page.enable")
        self.cdp.send("Runtime.addBinding", {"name": name, "executionContextName": world})

        def click(event: dict[str, Any]) -> None:
            if (
                self.state["state"] == "manual_submit"
                and event.get("name") == name
                and event.get("payload") == "student"
                and self._page_matches()
            ):
                self.gate.student_control = True
                self._status(
                    "student_control", "Confirm receipt here after the site accepts your application."
                )

        self.cdp.on("Runtime.bindingCalled", click)
        source = f"""
            (() => {{
              const grant = globalThis.{name};
              // Moving between pages or reviewing answers is not submitting the application.
              const moving = new RegExp('^(?:[\\\\u2039\\\\u00ab\\\\u2190<]\\\\s*)?'
                + '(?:next|continue|back|previous|review|preview|save|edit)\\\\b', 'i');
              document.addEventListener('click', event => {{
                const target = event.target.closest?.('button,input[type=submit],[role=button]');
                if (!event.isTrusted || !target) return;
                const label = (target.getAttribute('aria-label') ||
                               target.value || target.innerText || '').trim();
                if (moving.test(label)) return;
                if (target.form && target.type === 'submit' ||
                    /^(submit|send|complete)( my| your)? application$|^submit$|^apply now$/i.test(label))
                  grant('student');
              }}, true);
            }})();
        """
        self.cdp.send("Page.addScriptToEvaluateOnNewDocument", {"source": source, "worldName": world})
        frame = self.cdp.send("Page.getFrameTree")["frameTree"]["frame"]["id"]
        current = self.cdp.send("Page.createIsolatedWorld", {"frameId": frame, "worldName": world})
        self.cdp.send("Runtime.evaluate", {"contextId": current["executionContextId"], "expression": source})

    def _status(
        self, name: str, message: str, differences: list[dict[str, str]] | None = None
    ) -> dict[str, Any]:
        previous_state = str(self.state.get("state") or "")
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
        response = self.page.goto(self.url, wait_until="domcontentloaded", timeout=15_000)
        if response is None or response.status >= 400:
            return self._status("blocked", "The browser could not load the reviewed link.")
        with suppress(Error):
            self.page.wait_for_load_state("load", timeout=2400)
        if greenhouse.posting(self.url) is None:
            self._install_click_listener()
        self.gate.locked = True
        return self.recheck()

    def _rows(self) -> tuple[dict[str, dict[str, Any]], bool]:
        rows, fee = form_scan._extract(self.page, self.url, live=True)
        return {item["identity"]: item for item in rows}, fee

    def _page_matches(self) -> bool:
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
        for key, field in self.fields.items():
            row = rows.get(key)
            label = field["label"]
            if row is None:
                if not self.filled and field.get("conditional"):
                    continue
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
            elif field.get("descriptor") != row.get("descriptor"):
                differences.append(self._diff(label, "The wording or properties of this field changed."))
                kinds["descriptor_changed"] += 1
            elif field.get("protected_value") != row.get("protected_value"):
                differences.append(self._diff(label, "A hidden, disabled, or off-screen value changed."))
                kinds["protected_changed"] += 1
        for key in rows.keys() - self.fields.keys():
            if any(rows[key][name] for name in _PROTECTED):
                differences.append(
                    self._diff(rows[key]["label"], "An unreviewed hidden or off-screen field appeared.")
                )
                kinds["hidden_appeared"] += 1
        return differences, dict(kinds)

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

    def _geared(self, field: dict[str, Any], row: dict[str, Any]) -> Any:
        if row["kind"] == "file":
            return self._expected_files(field)
        return _answer(row, field, self.answers[field["id"]])

    def _fill_native(self, field: dict[str, Any], row: dict[str, Any], desired: Any) -> None:
        controls = self._controls(row)
        target = controls[0]
        kind = row["kind"]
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
                    control.set_input_files(payload, timeout=2000)
                    self.page.wait_for_timeout(150)
                finally:
                    self.gate.paused = False
        elif kind == "radio":
            for control in controls:
                if desired and control.get_attribute("value") == desired:
                    control.check(timeout=1700)
                    return
        elif kind == "checkbox":
            if isinstance(desired, bool):
                target.set_checked(desired, timeout=1700)
        elif kind in {"select-one", "select-multiple"}:
            target.select_option(value=desired, timeout=1700)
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

    def _settle(self, loads: int) -> None:
        if self.loads != loads:
            with suppress(Error):
                self.page.wait_for_load_state("load", timeout=4000)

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
            self.fields.items(),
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
            if _equivalent(desired, self._value(row)):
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
            needs_helper = (
                not field["private"]
                and isinstance(desired, str)
                and bool(desired)
                and bool(row["role"] or row["kind"] == "custom")
                and row["kind"] != "file"
            )
            if needs_helper:
                if self.selection:
                    helper_attempts += 1
                    if self._helper(identity, row, field, desired):
                        helper_successes += 1
                        filled.append(field["id"])
                    else:
                        missed_by_kind[row["kind"]] += 1
                else:
                    unsupported_by_kind[row["kind"]] += 1
                    missed_by_kind[row["kind"]] += 1
            elif native_failed:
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
        self.state["notes"] = self.notes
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

    def _helper(self, identity: str, row: dict[str, Any], field: dict[str, Any], desired: str) -> bool:
        current, _fee = self._rows()
        latest = current.get(identity)
        if latest is None:
            return False
        if _equivalent(desired, self._value(latest)):
            return True
        if _challenge(self.page):
            return False
        assert self.selection is not None
        source, model = self.selection
        control = self._controls(latest)[0]
        frame = self.page.frames[row["frame"] - 1]
        allow_images = not any(
            self.fields[key]["private"] and bool(item["_current"])
            for key, item in current.items()
            if key in self.fields
        )

        def confirmed() -> bool:
            new, _fee = self._rows()
            return identity in new and _equivalent(desired, self._value(new[identity]))

        t0 = time.monotonic()
        diag: dict[str, Any] = {}
        ok = fill_widget(
            OpenAI(self.root),
            source,
            model,
            Widget(control, frame, self.page),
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
        for key, field in self.fields.items():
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
            if (
                not _equivalent(desired, actual)
                or field["required"]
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
                values[name] = (
                    _choice(field, answer) if row["role"] == "combobox" else self._geared(field, row)
                )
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
                with self._binding_locks():
                    reply = route.fetch(timeout=13_000, max_redirects=0)
                if not 200 <= reply.status < 300:
                    raise WorkspaceStateError("Greenhouse did not accept the reviewed attachment.")
                hosted.uploaded[name] = filename, sha, remote
                route.fulfill(response=reply)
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
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                if _equivalent(self._value(row), [[filename, sha]]):
                    return
                self.page.wait_for_timeout(100)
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
        if self.gate.release_started or self.state["state"] == "submitted":
            return self.tick()
        drafting.confirmed(self.root, self.identifier, self.binding)
        if not self._page_matches():
            return self._status(
                "blocked", "The page URL changed.", [self._diff("Destination", "Open the saved form again.")]
            )
        if _challenge(self.page):
            return self._status(
                "captcha", "Complete the security check yourself in the application browser, then recheck."
            )
        if not _cookies(self.page):
            return self._status(
                "cookies", "Choose your cookie settings in the application browser, then recheck."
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
        if not self.filled or self.loads != self.filled_loads:
            self._fill()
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
        revealed = {key for key in self.fields if key in rows and self._revealed(self.fields[key], rows[key])}
        if rows.keys() - self.fields.keys() or revealed:
            portable = [
                {key: value for key, value in row.items() if not key.startswith("_")} for row in rows.values()
            ]
            self.state["draft"] = drafting.refresh_after_filling(
                self.root, self.identifier, self.binding, portable, fee=fee, revealed=revealed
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
        if greenhouse.posting(self.url) is None:
            self.manual_observed = observed
            self.selection = None
            return self._status(
                "manual_submit", "The live form matches. Click Submit yourself in the application browser."
            )
        try:
            self._submit_plan(rows, observed)
        except WorkspaceStateError as exc:
            return self._status("blocked", str(exc))
        self.gate.rejected = False
        return self._status("ready", "The live form matches this confirmed package.")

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
                clicked = self.click_time >= self.armed_at and time.monotonic() - self.click_time <= 5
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
        if self.page.is_closed():
            return self._status("closed", "The application browser was closed.")
        if self.state["state"] == "submitted":
            return dict(self.state)
        if self.manual_observed is not None:
            return dict(self.state)
        if wait:
            with suppress(Error):
                self.page.wait_for_timeout(700)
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

    def record_student(self) -> dict[str, Any]:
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
        return self._status("submitted", "The student confirmed receipt. The application was recorded.")
