"""Manually maintained company and contact records in the selected workspace."""

from __future__ import annotations

import os
import re
import webbrowser
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import quote, urlencode, urlsplit
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, field_validator
from student_workspace.applications import find_application
from student_workspace.sensitive_patterns import warnings as sensitive_warnings
from student_workspace.state import (
    WorkspaceStateError,
    atomic_json,
    read_json,
    state_file,
    typed_url,
    valid_url,
    workspace_lock,
)

from .config import COLLECTOR_STATE
from .handoff import opportunity_item

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
MessageText = Annotated[
    str, StringConstraints(max_length=32_000, pattern=r"^[^\x00-\x08\x0B\x0C\x0E-\x1F\x7F]*$")
]
Subject = Annotated[str, StringConstraints(max_length=500, pattern=r"^[^\x00-\x1F\x7F]*$")]
EMAIL_ATOM = r"[a-zA-Z0-9!#$%&'*+/=?^_`{|}~-]+"
Email = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        max_length=254,
        pattern=rf"^(?:{EMAIL_ATOM}(?:\.{EMAIL_ATOM})*@[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)*)?$",
    ),
]
FollowUp = Literal["not-contacted", "waiting", "replied", "check-back-later"]
LinkKind = Literal["opportunity", "application"]
GMAIL_URL_LIMIT = 2000

_PROHIBITED_LABEL = (
    r"(?:password|passphrase|client[\s_-]+secret|api[\s_-]+(?:key|secret)|"
    r"(?:access|auth|bearer|refresh)[\s_-]+token|(?:2fa|mfa|recovery|verification)[\s_-]+code|"
    r"security[\s_-]+answer|ssn|(?:social[\s_-]+security|national[\s_-]+id|passport|"
    r"immigration[\s_-]+document|driver['\u2019]s[\s_-]+licen[cs]e|"
    r"(?:payment[\s_-]+)?card|bank[\s_-]+account|routing)[\s_-]+number|"
    r"cvv|medical[\s_-]+diagnosis)"
)
_LABELED_VALUE = re.compile(rf"(?<![^\W_]){_PROHIBITED_LABEL}\s*[:=]\s*\S", re.IGNORECASE)
# In prose, require a quoted value, a token with credential-like punctuation or digits,
# or a standalone word after "is". This keeps ordinary sentences about credentials usable.
_STATED_VALUE = re.compile(
    rf"\b{_PROHIBITED_LABEL}\s+is\s+"
    r"(?!(?:required|optional|missing|invalid|secret|private|encrypted|redacted|expired|"
    r"revoked|rotated|active|disabled|available|unavailable|used|case-sensitive|short-lived)\b)"
    r"(?:"
    r"[\"'\x60<]\S|"
    r"(?=[\w@./+~-]*[_@/+~-])[\w@./+~-]+|(?=\w*[0-9])(?=\w*[a-z])\w+|"
    r"\w{2,}[ \t]*(?:[.!?](?=\s|$)|\r?$))",
    re.IGNORECASE | re.MULTILINE,
)
_CREDENTIAL_VALUE = re.compile(
    r"\b(?:sk-[a-zA-Z0-9_-]{12,}|gh[pousr]_[a-zA-Z0-9]{12,}|github_pat_[a-zA-Z0-9_]{12,})\b|"
    r"\b(?:AIza[a-zA-Z0-9_-]{30,}|AQ\.[a-zA-Z0-9_-]{30,})|"
    r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----|"
    r"\bauthorization[ \t]*:[ \t]*(?:bearer|basic)\s+\S|"
    r"\b[a-z][a-z0-9+.-]{0,19}://[^:/@\s<>\"'\x60]*:[^/@\s<>\"'\x60]+@",
    re.IGNORECASE,
)


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CompanyDetails(Record):
    name: Name
    website: ShortText = ""
    location: ShortText = ""
    watched: bool = False

    @field_validator("website")
    @classmethod
    def website_url(cls, value: str) -> str:
        value = typed_url(value)
        if value and not valid_url(value):
            raise ValueError("Enter a full company website URL starting with http:// or https://.")
        return value


class FollowUpFields(Record):
    status: FollowUp = "not-contacted"
    follow_up_on: date | None = None


class CompanyFields(CompanyDetails, FollowUpFields):
    pass


class ContactFields(Record):
    name: Name
    role: ShortText = ""
    email: Email = ""
    source: ShortText = ""


class Draft(Record):
    model_config = ConfigDict(hide_input_in_errors=True)

    subject: Subject = ""
    body: MessageText = ""


class ComposeInput(Draft):
    recipient: Email
    destination: Literal["gmail", "mail-client", "copy"] = "mail-client"


class StaleRecipient(WorkspaceStateError):
    """The draft view showed a different email address from the saved contact."""


class Contact(ContactFields):
    id: UUID
    draft: Draft = Field(default_factory=Draft)


class MessageContent(Record):
    model_config = ConfigDict(hide_input_in_errors=True)

    subject: Subject = ""
    text: MessageText = ""
    outcome: ShortText = ""


class MessageFields(MessageContent):
    contact_id: UUID
    on: date
    direction: Literal["sent", "received"]


class Message(MessageFields):
    id: UUID


class MessageInput(MessageFields):
    follow_up_on: date | None = None


class LinkKey(Record):
    kind: LinkKind
    id: Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}$")]


class LinkChange(LinkKey):
    linked: bool


class Company(CompanyFields):
    id: UUID
    contacts: list[Contact] = Field(default_factory=list)
    history: list[Message] = Field(default_factory=list)
    links: list[LinkKey] = Field(default_factory=list)

    def contact(self, identifier: UUID) -> Contact:
        return _by_id(self.contacts, identifier, "Contact")


class Outreach(Record):
    companies: list[Company]

    def company(self, identifier: UUID) -> Company:
        return _by_id(self.companies, identifier, "Company")


def _by_id[T: (Company, Contact)](records: list[T], identifier: UUID, label: str) -> T:
    for record in records:
        if record.id == identifier:
            return record
    raise WorkspaceStateError(f"{label} could not be found. Reload Outreach and try again.")


def _path(root: Path) -> Path:
    return state_file(root, COLLECTOR_STATE, "outreach.json")


def load(root: Path) -> Outreach:
    try:
        return Outreach.model_validate(read_json(_path(root), {"companies": []}))
    except ValidationError as exc:
        raise WorkspaceStateError("Outreach records have an invalid format.") from exc


def _change(root: Path, operation: Callable[[Outreach], Company]) -> Company:
    with workspace_lock(root, "outreach"):
        state = load(root)
        company = operation(state)
        path = _path(root)
        # The shared atomic writer uses this sibling name for its temporary file.
        state_file(root, COLLECTOR_STATE, path.name + ".tmp")
        atomic_json(path, state.model_dump(mode="json"))
    return company


def _reject_website_credentials(fields: CompanyDetails) -> None:
    # Check only company details being saved so legacy URLs remain readable.
    if urlsplit(fields.website).username is not None:
        raise WorkspaceStateError("Remove credentials from the company website URL.")


def create_company(root: Path, fields: CompanyDetails) -> Company:
    _reject_website_credentials(fields)

    def change(state: Outreach) -> Company:
        company = Company(**fields.model_dump(), id=uuid4())
        state.companies.append(company)
        return company

    return _change(root, change)


def _change_company(root: Path, identifier: UUID, operation: Callable[[Company], None]) -> Company:
    def change(state: Outreach) -> Company:
        company = state.company(identifier)
        operation(company)
        return company

    return _change(root, change)


def update_company(root: Path, identifier: UUID, fields: CompanyDetails | FollowUpFields) -> Company:
    if isinstance(fields, CompanyDetails):
        _reject_website_credentials(fields)

    def change(company: Company) -> None:
        for name, value in fields.model_dump().items():
            if name != "watched" or name in fields.model_fields_set:
                setattr(company, name, value)

    return _change_company(root, identifier, change)


def update_contact(
    root: Path, company_id: UUID, fields: ContactFields, identifier: UUID | None = None
) -> Company:
    def change(company: Company) -> None:
        if identifier is None:
            company.contacts.append(Contact(**fields.model_dump(), id=uuid4()))
        else:
            contact = company.contact(identifier)
            for name, value in fields.model_dump().items():
                setattr(contact, name, value)

    return _change_company(root, company_id, change)


def _reject_prohibited_text(*values: str) -> None:
    if any(
        _LABELED_VALUE.search(value)
        or _STATED_VALUE.search(value)
        or _CREDENTIAL_VALUE.search(value)
        or sensitive_warnings(value)
        for value in values
    ):
        raise WorkspaceStateError("Remove credentials or other sensitive values from the message.")


def save_draft(root: Path, company_id: UUID, contact_id: UUID, draft: Draft) -> Company:
    _reject_prohibited_text(draft.subject, draft.body)

    def change(company: Company) -> None:
        company.contact(contact_id).draft = draft

    return _change_company(root, company_id, change)


def open_draft(root: Path, company_id: UUID, contact_id: UUID, draft: ComposeInput) -> None:
    """Validate the current recipient before any draft handoff."""
    contact = load(root).company(company_id).contact(contact_id)
    if contact.email != draft.recipient:
        raise StaleRecipient(
            "The saved email address changed. Refresh the recipient and check it before opening the draft."
        )
    if not (draft.subject.strip() or draft.body.strip()):
        raise WorkspaceStateError("Add a subject or message first.")
    _reject_prohibited_text(draft.recipient, draft.subject, draft.body)
    if draft.destination == "copy":
        return
    if not draft.recipient:
        raise WorkspaceStateError("Add a recipient email and a subject or message first.")
    if draft.destination == "gmail":
        query = urlencode(
            {"view": "cm", "fs": "1", "to": draft.recipient, "su": draft.subject, "body": draft.body},
            quote_via=quote,
        )
        url = f"https://mail.google.com/mail/?{query}"
        if len(url) > GMAIL_URL_LIMIT:
            raise WorkspaceStateError("This draft is too long to open in Gmail. Use Copy draft to paste it.")
        _open_compose(url, "Couldn't open Gmail. Use Copy draft to paste it.")
        return
    body = draft.body.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")
    headers = urlencode({"subject": draft.subject, "body": body}, quote_via=quote)
    uri = f"mailto:{quote(draft.recipient, safe='@')}?{headers}"
    _open_compose(uri, "Couldn't open your mail client. Use Copy draft to paste it.")


def _open_compose(uri: str, failure: str) -> None:
    try:
        if os.name == "nt":
            os.startfile(uri)
        elif not webbrowser.open(uri):
            raise WorkspaceStateError(failure)
    except OSError, webbrowser.Error:
        raise WorkspaceStateError(failure) from None


def record_message(root: Path, company_id: UUID, fields: MessageInput) -> Company:
    _reject_prohibited_text(fields.subject, fields.text, fields.outcome)
    if not any(value.strip() for value in (fields.subject, fields.text, fields.outcome)):
        raise WorkspaceStateError("Enter a subject, message, or outcome to record.")

    def change(company: Company) -> None:
        company.contact(fields.contact_id)
        backfill = any(message.on > fields.on for message in company.history)
        follow_up = fields.follow_up_on
        if backfill and follow_up is not None:
            raise WorkspaceStateError(
                "This message predates the latest recorded message. Clear its follow-up date "
                "and change the date under Follow-up instead."
            )
        company.history.append(Message(**fields.model_dump(exclude={"follow_up_on"}), id=uuid4()))
        if backfill:
            return
        if fields.direction == "sent" and follow_up is None:
            follow_up = fields.on + timedelta(days=min(14, (date.max - fields.on).days))
        company.status = "waiting" if fields.direction == "sent" else "replied"
        if follow_up is not None:
            company.follow_up_on = follow_up

    return _change_company(root, company_id, change)


def edit_message(root: Path, company_id: UUID, message_id: UUID, fields: MessageContent) -> Company:
    _reject_prohibited_text(fields.subject, fields.text, fields.outcome)

    def change(company: Company) -> None:
        for index, message in enumerate(company.history):
            if message.id == message_id:
                company.history[index] = message.model_copy(update=fields.model_dump())
                return
        raise WorkspaceStateError("Message could not be found. Reload Outreach and try again.")

    return _change_company(root, company_id, change)


def link_label(root: Path, link: LinkKey) -> str:
    if link.kind == "opportunity":
        target = opportunity_item(root, link.id, include_posting_details=True)
    else:
        target = find_application(root, link.id)
    return target_label(link.kind, target)


def target_label(kind: LinkKind, target: dict[str, Any]) -> str:
    title = target.get("title") or "Untitled"
    if kind == "application":
        status = target["status"].replace("-", " ").capitalize()
        if target["archived"]:
            status += " (archived)"
        return " · ".join((title, status, target.get("path") or target["application_id"]))

    source = next(
        (
            row["source_id"]
            for row in (target.get("provenance") or [])
            if isinstance(row, dict) and row.get("source_id")
        ),
        None,
    )
    requisition = target.get("provider_req_id")
    parts = (
        target.get("organization"),
        title,
        target.get("location_text"),
        f"Req {requisition}" if requisition else None,
        source,
        # Identical metadata can occur across different picker pages.
        target["opportunity_id"],
    )
    return " · ".join(str(part) for part in parts if part)


def set_link(root: Path, company_id: UUID, fields: LinkChange) -> Company:
    link = LinkKey(kind=fields.kind, id=fields.id)
    if fields.linked:
        link_label(root, link)  # Refuse missing or ambiguous targets.

    def change(company: Company) -> None:
        if fields.linked and link not in company.links:
            company.links.append(link)
        elif not fields.linked and link in company.links:
            company.links.remove(link)

    return _change_company(root, company_id, change)
