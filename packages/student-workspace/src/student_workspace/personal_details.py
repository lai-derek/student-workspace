"""Student-only details sealed to the current Windows user."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import stat
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from pypdf import PdfReader

from . import sensitive_patterns
from .state import (
    WorkspaceStateError,
    atomic_bytes,
    read_bytes,
    require_workspace,
    state_path,
    workspace_lock,
)
from .windows_protection import dpapi

MAX_TRANSCRIPT_BYTES = 8_000_000
MAX_VAULT_BYTES = 12_000_000
REENTER = "Windows cannot open the saved personal details. Re-enter them on this Windows account."
VAULT_NAME = "personal-details.bin"


@dataclass(frozen=True)
class Field:
    label: str
    kind: str = "text"
    # Answers a form can use. Another answer can still be written.
    choices: tuple[str, ...] = ()
    hint: str = ""


ANY_EMPLOYER = "Authorized to work in the U.S. for any employer"
WITH_VISA = "Authorized with a visa or student work permission (CPT, OPT, H-1B)"
NOT_AUTHORIZED = "Not authorized to work in the U.S."
NEVER_SPONSORED = "No sponsorship needed, now or later"
SPONSORED_LATER = "No sponsorship needed now, but needed later"
SPONSORED_NOW = "Sponsorship needed now"


FIELDS = {
    "home_address": Field("Home address", "multiline", hint="Street, city, state and ZIP code."),
    "phone": Field("Phone"),
    "email": Field("Personal email", "email"),
    "date_of_birth": Field("Date of birth", "date"),
    "student_id": Field("Student ID", hint="Your school ID number. Few applications ask for it."),
    "work_authorization": Field(
        "Work authorization", choices=(ANY_EMPLOYER, WITH_VISA, NOT_AUTHORIZED), hint="In the U.S."
    ),
    "sponsorship": Field(
        "Sponsorship status",
        choices=(NEVER_SPONSORED, SPONSORED_LATER, SPONSORED_NOW),
        hint="Whether an employer would have to sponsor a work visa for you.",
    ),
    "citizenship": Field("Citizenship", choices=("U.S. citizen", "U.S. permanent resident")),
    "gpa": Field("GPA"),
    "transcript": Field("Transcript", "pdf"),
}


@dataclass
class Details:
    revision: str | None
    values: dict[str, dict[str, Any]]
    unreadable: bool = False

    def authorized(self) -> dict[str, str]:
        """Local use at review or copy time. The model gets placeholder names only."""
        if self.unreadable:
            raise WorkspaceStateError(REENTER)
        return {key: item["value"] for key, item in self.values.items() if item["may_include"]}


def _path(root: Path) -> Path:
    path = state_path(root, "student-workspace", VAULT_NAME)
    try:
        info = path.lstat()
    except FileNotFoundError:
        return path
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or path.is_junction():
        raise WorkspaceStateError("The personal details path is not a regular local file.")
    if info.st_size > MAX_VAULT_BYTES:
        raise WorkspaceStateError("The personal details file is larger than expected.")
    return path


def load(root: Path) -> Details:
    root, _ = require_workspace(root)
    path = _path(root)
    try:
        encrypted = read_bytes(path)
    except FileNotFoundError:
        return Details(None, {})
    except OSError:
        raise WorkspaceStateError("The personal details file could not be read.") from None
    revision = hashlib.sha256(encrypted).hexdigest()
    try:
        payload = json.loads(dpapi(encrypted, protect=False))
        values = payload["fields"]
        if payload["schema_version"] != 1 or not isinstance(values, dict) or values.keys() - FIELDS.keys():
            raise ValueError
        for item in values.values():
            if (
                not isinstance(item, dict)
                or set(item) != {"value", "may_include"}
                or not isinstance(item["value"], str)
                or type(item["may_include"]) is not bool
            ):
                raise ValueError
    except KeyError, TypeError, ValueError, OSError:
        return Details(revision, {}, unreadable=True)
    return Details(revision, values)


def view(saved: Details) -> dict[str, Any]:
    fields = []
    for key, field in FIELDS.items():
        item = saved.values.get(key, {})
        fields.append(
            {
                "id": key,
                "label": field.label,
                "kind": field.kind,
                "choices": list(field.choices),
                "hint": field.hint,
                "value": item.get("value", "") if field.kind != "pdf" else "",
                "present": bool(item),
                "may_include": item.get("may_include", False),
            }
        )
    return {"revision": saved.revision, "error": REENTER if saved.unreadable else None, "fields": fields}


def _inspect(text: str, *, field: str) -> None:
    matches = sensitive_patterns.warnings(text)
    if field == "student_id":
        # A student ID can itself be nine digits and happen to satisfy the ABA checksum.
        matches = [match for match in matches if match["kind"] != "routing_number"]
    if matches:
        names = ", ".join(str(match["label"]) for match in matches)
        raise WorkspaceStateError(f"Remove the recognized sensitive number before saving ({names}).")


def _transcript(encoded: str) -> str:
    if len(encoded) > (MAX_TRANSCRIPT_BYTES + 2) // 3 * 4:
        raise WorkspaceStateError("Choose a transcript PDF under 8 MB.")
    try:
        raw = base64.b64decode(encoded, validate=True)
        if not raw.startswith(b"%PDF-"):
            raise ValueError
        reader = PdfReader(io.BytesIO(raw))
        if reader.is_encrypted or not 1 <= len(reader.pages) <= 40:
            raise ValueError
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
    except Exception:
        raise WorkspaceStateError("Choose a readable, unlocked transcript PDF of at most 40 pages.") from None
    if not text.strip():
        raise WorkspaceStateError("The transcript has no extractable text to check.")
    _inspect(text, field="transcript")
    return base64.b64encode(raw).decode()


def _value(field: str, incoming: Any) -> str:
    if not isinstance(incoming, str):
        raise WorkspaceStateError("Enter a valid personal detail.")
    if field == "transcript":
        return _transcript(incoming)
    value = incoming.strip()
    if not value or len(value) > 1000 or any(ord(char) < 32 and char not in "\r\n\t" for char in value):
        raise WorkspaceStateError("Enter a value of 1 to 1,000 characters.")
    if FIELDS[field].kind != "multiline" and any(char in value for char in "\r\n\t"):
        raise WorkspaceStateError("Enter the value on one line.")
    _inspect(value, field=field)
    if field == "email" and (value.count("@") != 1 or any(char.isspace() for char in value)):
        raise WorkspaceStateError("Enter a valid email address.")
    if field == "date_of_birth":
        try:
            parsed = date.fromisoformat(value)
            if parsed >= date.today() or parsed.isoformat() != value:
                raise ValueError
        except ValueError:
            raise WorkspaceStateError("Enter a past date of birth.") from None
    if field == "gpa":
        try:
            numeric = Decimal(value)
            if not numeric.is_finite() or numeric < 0:
                raise InvalidOperation
        except InvalidOperation:
            raise WorkspaceStateError("Enter a nonnegative numerical GPA.") from None
    return value


def save_from_resume(root: Path, contact: list[dict[str, Any]]) -> list[str]:
    """Save a résumé's email and phone for application forms, unless Profile already has them."""
    saved = []
    for field, pattern in (("email", r"[^\s@]+@[^\s@]+\.[A-Za-z]{2,}"), ("phone", r"\+?[\d()\s.\-]{7,20}")):
        value = next(
            (text for item in contact if re.fullmatch(pattern, text := str(item.get("text") or "").strip())),
            None,
        )
        current = load(root)
        if value and not current.unreadable and field not in current.values:
            save(root, field, {"revision": current.revision, "value": value, "may_include": True})
            saved.append(field)
    return saved


def save(root: Path, field: str, update: dict[str, Any]) -> Details:
    if field not in FIELDS or set(update) - {"revision", "value", "may_include", "replace_unreadable"}:
        raise WorkspaceStateError("Choose a supported personal detail.")
    if type(update.get("may_include")) is not bool or "revision" not in update:
        raise WorkspaceStateError("The personal details update is incomplete.")
    root, _ = require_workspace(root)
    supplied = update.get("value")
    checked = _value(field, supplied) if supplied is not None else None
    with workspace_lock(root, "personal-details"):
        current = load(root)
        if update["revision"] != current.revision:
            raise WorkspaceStateError("Personal details changed in another window. Reload before saving.")
        if current.unreadable and (update.get("replace_unreadable") is not True or checked is None):
            raise WorkspaceStateError(REENTER)
        values = current.values
        if "value" in update and checked is None:
            values.pop(field, None)
        else:
            if checked is None:
                checked = values.get(field, {}).get("value")
            if checked is None:
                raise WorkspaceStateError("Save a value before choosing to include it in applications.")
            values[field] = {"value": checked, "may_include": update["may_include"]}
        path = _path(root)
        if not values:
            path.unlink(missing_ok=True)
            return Details(None, {})
        payload = json.dumps({"schema_version": 1, "fields": values}, ensure_ascii=False).encode()
        try:
            encrypted = dpapi(payload, protect=True)
            atomic_bytes(path, encrypted)
        except OSError:
            raise WorkspaceStateError("Windows could not save your personal details.") from None
        return Details(hashlib.sha256(encrypted).hexdigest(), values)
