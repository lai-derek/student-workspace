"""Read the fields and destinations of a student-selected application form."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import re
import socket
from contextlib import suppress
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from playwright.sync_api import (
    Browser,
    ElementHandle,
    Error,
    Frame,
    Page,
    Route,
    TimeoutError,
    sync_playwright,
)

from . import greenhouse
from .state import WorkspaceStateError

MAX_FIELDS = 250
MAX_FRAMES = 24
FILE_INFO = """async el => Promise.all(Array.from(
  (el.type === 'file' ? el : el.querySelector('input[type=file]'))?.files || [], async file => {
  const hash = await crypto.subtle.digest('SHA-256', await file.arrayBuffer());
  return [file.name, Array.from(new Uint8Array(hash), b => b.toString(16).padStart(2, '0')).join('')];
}))"""

CONTROLS = r"""
hosted => {
  const selectors = 'input, textarea, select, [role=combobox], [role=textbox], [role=checkbox], '
    + '[role=radiogroup], [role=switch], [contenteditable=true]';
  const upload = 'form#application-form .file-upload[aria-labelledby^="upload-label-"]';
  const controls = [], roots = [document];
  const trim = (s, n = 1000) => (s || '').replace(/\s+/g, ' ').trim().slice(0, n);
  for (const root of roots) {
    controls.push(...root.querySelectorAll(hosted ? selectors + ',' + upload : selectors));
    for (const element of root.querySelectorAll('*'))
      if (element.shadowRoot) roots.push(element.shadowRoot);
  }
  return controls.filter(el => !['button', 'submit', 'reset', 'image'].includes(el.type))
    .filter(el => !(hosted && el.type === 'file' && el.closest(upload)))
    // React Select renders an unnamed, empty native validation shim until an option is selected.
    .filter(el => !(hosted && el.form?.id === 'application-form' &&
      el instanceof HTMLInputElement && !el.id && !el.name && !el.value &&
      /(?:^|\s)remix-css-[\w-]+-requiredInput(?:\s|$)/.test(el.className)))
    .filter(el => hosted && el.matches(upload) || !el.matches('[role]') ||
      el.matches('input, textarea, select') || !el.querySelector('input, textarea, select'))
    .slice(0, 251);
}
"""

READ_FIELDS = r"""
(hosted) => {
  const trim = (s, n = 1000) => (s || '').replace(/\s+/g, ' ').trim().slice(0, n);
  return (CONTROLS)(hosted).map((el, slot) => {
      const form = el.form || el.closest('form');
      const root = el.getRootNode();
      const upload = hosted && form?.id === 'application-form' &&
        el.matches('.file-upload[aria-labelledby^="upload-label-"]');
      const uploadName = upload ? el.getAttribute('aria-labelledby').slice('upload-label-'.length) : '';
      const references = (el.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean);
      const label = (
        el.getAttribute('aria-label')
        || references.map(id => root.getElementById(id)?.textContent).join(' ')
        || Array.from(el.labels || [], part => part.textContent).join(' ') || ''
      ).trim();
      const description = (el.getAttribute('aria-describedby') || '').split(/\s+/).filter(Boolean)
        .map(id => root.getElementById(id)?.textContent?.trim()).filter(Boolean).join('\n');
      const rect = el.getBoundingClientRect();
      const style = getComputedStyle(el);
      const hidden = el.type === 'hidden'
        || !el.checkVisibility({opacityProperty: true, visibilityProperty: true})
        || !!el.closest('[hidden],[aria-hidden=true],[inert]');
      const offscreen = rect.right <= 0 || rect.bottom <= 0 ||
        rect.left >= innerWidth ||
        (['absolute', 'fixed'].includes(style.position) && rect.top > innerHeight * 4);
      const role = upload ? '' :
        el.getAttribute('role') || (el.matches('[contenteditable=true]') ? 'textbox' : '');
      let options = [];
      if (el instanceof HTMLSelectElement) {
        options = Array.from(el.options).slice(0, 251).map(option => ({
          value: String(option.value).slice(0, 1000),
          label: trim(option.textContent), disabled: option.disabled
        }));
      } else if (role) {
        const owned = root.getElementById(el.getAttribute('aria-controls') || '') || el;
        options = Array.from(owned.querySelectorAll('[role=option]')).slice(0, 251)
          .map(option => ({value: trim(option.textContent), label: trim(option.textContent),
                          disabled: option.getAttribute('aria-disabled') === 'true'}));
      }
      return {
        slot,
        dom_id: uploadName || el.id,
        submit_name: el.name || '',
        stable: el.getAttribute('data-ui') || '',
        label,
        description,
        name: trim(uploadName || el.name || el.id, 200),
        hint: trim(el.getAttribute('placeholder'), 200),
        kind: upload ? 'file' : role && !el.matches('input,textarea,select') ? 'custom' :
          (el.type || el.tagName.toLowerCase()),
        role,
        required: !!el.required || el.getAttribute('aria-required') === 'true',
        disabled: el.matches(':disabled') || el.getAttribute('aria-disabled') === 'true',
        hidden,
        offscreen: !hidden && offscreen,
        multiple: !!el.multiple,
        max_length: Number.isInteger(el.maxLength) && el.maxLength >= 0 ? el.maxLength : null,
        options,
        ...(el.type === 'radio' || el.type === 'checkbox' ? {option: trim(el.value, 1000)} : {}),
        group_label: trim(el.closest('fieldset')?.querySelector('legend')?.textContent),
        action: form?.action || location.href,
        method: form?.method || '',
        enctype: form?.enctype || '',
        form: form ? Array.from(document.forms).indexOf(form) : -1,
        current: upload ? el.querySelector('input[type=file]')?.files?.length ||
            el.querySelector('.file-upload__filename')?.innerText || 0 :
          el.type === 'file' ? el.files?.length || 0 :
            ['checkbox','radio'].includes(el.type) ? el.checked :
            ['checkbox','switch'].includes(role) ? el.getAttribute('aria-checked') === 'true' :
            el.type === 'select-multiple' ? Array.from(el.selectedOptions, opt => opt.value) :
            el.closest('[class*="value-container"]')?.querySelector('[class*="single-value"]')?.innerText ??
              el.value ?? el.getAttribute('aria-valuetext') ?? el.getAttribute('data-value') ??
              (el.isContentEditable ? el.innerText : ''),
      };
    });
}
""".replace("CONTROLS", CONTROLS)


def _signature(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def element_at(frame: Frame, slot: int, *, hosted: bool) -> ElementHandle:
    handle = frame.evaluate_handle(f"(hosted) => ({CONTROLS})(hosted)[{slot}]", hosted)
    element = handle.as_element()
    if element is None:
        handle.dispose()
        raise WorkspaceStateError("A form control moved while it was being filled.")
    return element


def _address(url: str) -> tuple[str, str, int]:
    parts = urlsplit(url)
    if parts.scheme not in {"https", "http"} or not parts.hostname or parts.username is not None:
        raise ValueError("A form needs a regular HTTP or HTTPS link.")
    return parts.scheme, parts.hostname.lower(), parts.port or (443 if parts.scheme == "https" else 80)


def _same_page(a: str, b: str) -> bool:
    def key(value: str) -> Any:
        parts = urlsplit(value)
        return _address(value), urlunsplit(("", "", parts.path or "/", parts.query, ""))

    return bool(key(a) == key(b))


def _public(host: str) -> bool:
    try:
        return all(
            ipaddress.ip_address(str(row[4][0]).split("%", 1)[0]).is_global
            for row in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
        )
    except OSError, ValueError:
        return False


def _guard(page: Page, initial: str) -> None:
    original = _address(initial)
    local_form = original[1] in {"localhost", "127.0.0.1", "::1"}
    hosts: dict[str, bool] = {}

    def allow(route: Route) -> None:
        request = route.request
        try:
            target = _address(request.url)
            if request.method not in {"GET", "HEAD"}:
                route.abort()
                return
            if (
                request.is_navigation_request()
                and request.frame == page.main_frame
                and not _same_page(initial, request.url)
            ):
                route.abort()
                return
            if target[1] not in hosts:
                hosts[target[1]] = _public(target[1]) if not local_form else False
            if hosts[target[1]] or (local_form and target == original):
                response = route.fetch(timeout=10_000, max_redirects=0)
                if 300 <= response.status < 400:
                    route.abort()
                else:
                    route.fulfill(response=response)
                return
        except Error, ValueError:
            pass
        route.abort()

    page.context.route("**/*", allow)
    page.context.route_web_socket(re.compile(".*"), lambda ws: ws.close())


def _extract(page: Page, saved: str, *, live: bool = False) -> tuple[list[dict[str, Any]], bool]:
    if not _same_page(page.url, saved):
        raise WorkspaceStateError("The page left the application's saved link.")
    if len(page.frames) > MAX_FRAMES:
        raise WorkspaceStateError("This form has more browser frames than can be reviewed together.")
    fields: list[dict[str, Any]] = []
    radio: dict[tuple[int, int, str], dict[str, Any]] = {}
    seen: dict[tuple[Any, ...], int] = {}
    fee = False
    hosted = greenhouse.posting(saved) is not None
    for frame_index, frame in enumerate(page.frames, start=1):
        frame_hidden = frame != page.main_frame and not frame.frame_element().is_visible()
        if not fee and not frame_hidden:
            fee = frame.evaluate(
                r"""() => /\b(?:application|processing|submission|registration)\s+fees?\b|\bpay to apply\b/i
                       .test(document.body?.innerText.slice(0, 100_000) || '')"""
            )
        for row in frame.evaluate(READ_FIELDS, hosted):
            if (
                len(fields) >= MAX_FIELDS
                or len(row["options"]) > MAX_FIELDS
                or len(row["label"]) + len(row["description"]) > 60_000
            ):
                raise WorkspaceStateError(
                    "This form has too many controls or choices, or a field is too long to review."
                )
            row["frame"] = frame_index
            row["hidden"] = row["hidden"] or frame_hidden
            slot = row.pop("slot")
            current = row.pop("current")
            stable = row.pop("stable")
            name = row.pop("submit_name")
            dom_id = row.pop("dom_id")
            if row["kind"] == "radio" and row["name"]:
                key = (frame_index, row["form"], row["name"])
                option = {"value": row["option"], "label": row["label"], "disabled": row["disabled"]}
                if (group := radio.get(key)) is not None:
                    group["options"].append(option)
                    group["required"] |= row["required"]
                    group["disabled"] &= row["disabled"]
                    group["hidden"] &= row["hidden"]
                    group["offscreen"] &= row["offscreen"]
                    if live:
                        group["_slots"].append(slot)
                    if current:
                        group["_current"] = row["option"]
                    continue
                radio[key] = row
                row["options"] = [option]
                row["label"] = row["group_label"] or row["name"]
                current = row["option"] if current else ""
            identity = (
                frame_index,
                row["form"],
                row["kind"],
                row["role"],
                name or stable or dom_id or row["label"],
            )
            ordinal = seen.get(identity, 0)
            seen[identity] = ordinal + 1
            row["identity"] = _signature([identity, ordinal])
            row["descriptor"] = _signature(
                [
                    row["label"],
                    row["description"],
                    row["required"],
                    row["hidden"],
                    row["offscreen"],
                    row["disabled"],
                    row["multiple"],
                    row["max_length"],
                ]
            )
            if row["hidden"] or row["offscreen"] or row["disabled"]:
                if row["kind"] == "file" and isinstance(current, int) and current:
                    current = element_at(frame, slot, hosted=hosted).evaluate(FILE_INFO)
                row["protected_value"] = _signature(current)
            if row["kind"] == "radio":
                row["_current"] = current
            if live:
                row.update(_slots=[slot], _current=current, _submit_name=name, _dom_id=dom_id)
            row["id"] = f"field-{len(fields) + 1}"
            fields.append(row)
    if not fields:
        raise WorkspaceStateError("There were no application fields at the saved link.")
    for row in fields:
        if row["kind"] in {"radio", "checkbox", "select-one", "select-multiple"}:
            row["descriptor"] = _signature([row["descriptor"], row["options"], row.get("option")])
        if row["kind"] == "radio":
            if "protected_value" in row:
                row["protected_value"] = _signature(row["_current"])
            if not live:
                row.pop("_current")
    return fields, fee


def scan(url: str) -> tuple[list[dict[str, Any]], bool]:
    """Open the confirmed URL in a clean browser context and read descriptors only."""
    try:
        _address(url)
    except ValueError:
        raise WorkspaceStateError("Save a public HTTP or HTTPS application link before scanning.") from None
    try:
        with sync_playwright() as playwright:
            browser: Browser
            try:
                browser = playwright.chromium.launch(channel="chrome", headless=True)
            except Error:
                browser = playwright.chromium.launch(channel="msedge", headless=True)
            try:
                context = browser.new_context(service_workers="block", accept_downloads=False)
                page = context.new_page()
                _guard(page, url)
                response = page.goto(url, wait_until="domcontentloaded", timeout=15_000)
                if response is None or response.status >= 400:
                    raise WorkspaceStateError("The saved link did not load a readable application page.")
                # A slow asset need not prevent reading the fields already present.
                with suppress(TimeoutError):
                    page.wait_for_load_state("load", timeout=3000)
                return _extract(page, url)
            finally:
                browser.close()
    except Error:
        raise WorkspaceStateError(
            "Chrome or Edge could not read a form at the application's saved link."
        ) from None
