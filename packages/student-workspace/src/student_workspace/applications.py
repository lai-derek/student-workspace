"""The shared application record: one folder below `applications/`, marked by `application.json`.

The app, the command line and every tool read and change applications through
these functions. The record covers the application, its posting, status,
deadline and next action. A resume is only linked: it is independent of what
uses it. Facts about an opportunity stay with the tool that publishes them
(`context.opportunity_facts`) and are read when the application is shown.

A damaged record is reported and never overwritten. Two folders with the same
ID are both shown until the student chooses which to keep.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import time
import unicodedata
from collections.abc import Callable, Iterable, Iterator
from contextlib import AbstractContextManager, nullcontext
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from . import diagnostics
from .context import opportunity_facts
from .state import (
    WorkspaceStateError,
    atomic_json,
    atomic_text,
    parse_timestamp,
    require_workspace,
    secure_workspace_path,
    utc_now,
    valid_url,
    workspace_lock,
)

RECORD = "application.json"
FOLDER = "applications"
SCHEMA_VERSION = "1.0"
APPLICATION_ID = re.compile(r"app_[0-9a-f]{16}")
APPLICATION_FOLDER = re.compile(r"applications/(?:[A-Za-z0-9][A-Za-z0-9._-]*/)*[A-Za-z0-9][A-Za-z0-9._-]*")
STATUSES = ("not-started", "in-progress", "submitted", "interview", "offered", "rejected", "withdrawn")
CLOSED_STATUSES = frozenset({"rejected", "withdrawn"})
DEADLINE_SOURCES = ("student", "verified", "stated")
POSTING_KINDS = ("excerpt", "full")
MAX_POSTING = 50_000
_SKIPPED_FOLDERS = frozenset({"requests", "submissions"})
_OPPORTUNITY_IN_TEXT = re.compile(r'"opportunity_id"\s*:\s*"([A-Za-z0-9._:-]{1,200})"')
_GENERIC_URL_SEGMENTS = frozenset(
    {
        "apply",
        "application",
        "applications",
        "career",
        "careers",
        "detail",
        "details",
        "en",
        "job",
        "jobs",
        "opening",
        "openings",
        "position",
        "positions",
        "posting",
        "postings",
        "role",
        "roles",
        "us",
        "view",
    }
)


class ApplicationError(WorkspaceStateError):
    """A request about an application that can't be carried out; the message says why."""


class FolderTaken(ApplicationError):
    """The suggested folder exists: use it, or take the numbered alternative."""

    def __init__(self, folder: str, *, usable: bool, alternative: str) -> None:
        super().__init__(
            f"{folder} already exists"
            + ("" if usable else " and is another application")
            + f"; use {'it or ' if usable else ''}{alternative}"
        )
        self.folder = folder
        self.usable = usable
        self.alternative = alternative


# ---------- validation ----------


def _text(value: Any, label: str, *, limit: int = 300, multiline: bool = False) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ApplicationError(f"{label} can't be empty")
    value = value.strip()
    if len(value) > limit:
        raise ApplicationError(f"{label} is longer than {limit} characters")
    allowed = "\t\n\r" if multiline else ""
    if any(ord(ch) < 32 and ch not in allowed for ch in value):
        raise ApplicationError(f"{label} contains control characters")
    return value


_OLD_GREENHOUSE = re.compile(r"^https?://boards\.greenhouse\.io/(?=[\w-]+/jobs/\d+)", re.I)


def _link(value: Any) -> str | None:
    if value in (None, ""):
        return None
    value = _text(value, "link", limit=2000)
    if not valid_url(value):
        raise ApplicationError("link must start with http:// or https://")
    # Greenhouse moved its postings here and redirects the old address, which the form reader and
    # sender (they follow no redirects) can't open.
    return _OLD_GREENHOUSE.sub("https://job-boards.greenhouse.io/", value)


def _day(value: Any, label: str) -> str:
    try:
        return date.fromisoformat(str(value)).isoformat()
    except ValueError as exc:
        raise ApplicationError(f"{label} must be a date like 2027-01-15") from exc


def validate_deadline(value: Any) -> dict[str, Any] | None:
    """`{date, time, time_zone, source}`; the time and time zone can be unknown."""
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) - {"date", "time", "time_zone", "source"}:
        raise ApplicationError("a deadline has a date, and optionally a time, a time zone and a source")
    clock, zone = value.get("time") or None, value.get("time_zone") or None
    if clock is not None and not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", str(clock)):
        raise ApplicationError("the deadline time must look like 23:59")
    source = value.get("source", "student")
    if source not in DEADLINE_SOURCES:
        raise ApplicationError(f"the deadline source must be one of {', '.join(DEADLINE_SOURCES)}")
    return {
        "date": _day(value.get("date"), "the deadline"),
        "time": clock,
        "time_zone": _text(zone, "time zone", limit=60) if zone else None,
        "source": source,
    }


def _posting(text: str, kind: str, *, source_sha256: str | None) -> dict[str, Any]:
    if kind not in POSTING_KINDS:
        raise ApplicationError(f"posting kind must be one of {', '.join(POSTING_KINDS)}")
    return {
        "text": _text(text, "posting", limit=MAX_POSTING, multiline=True),
        "kind": kind,
        "copied_at": utc_now(),
        # The board's text when this copy was made, so a later change there can be noticed.
        "source_sha256": source_sha256,
    }


def posting_digest(text: str | None) -> str | None:
    return hashlib.sha256(text.strip().encode("utf-8")).hexdigest() if text and text.strip() else None


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ApplicationError(message)


def _validate(document: Any) -> dict[str, Any]:
    _require(isinstance(document, dict), f"{RECORD} must be an object")
    _require(document.get("schema_version") == SCHEMA_VERSION, f"{RECORD} has an unsupported schema_version")
    identifier = document.get("application_id")
    _require(
        isinstance(identifier, str) and bool(APPLICATION_ID.fullmatch(identifier)),
        f"{RECORD} has no valid application_id",
    )
    _text(document.get("title"), "title")
    _link(document.get("link"))
    opportunity = document.get("opportunity_id")
    _require(opportunity is None or isinstance(opportunity, str), "opportunity_id must be text or null")
    _require(document.get("status") in STATUSES, f"status must be one of {', '.join(STATUSES)}")
    history = document.get("history")
    _require(
        isinstance(history, list)
        and bool(history)
        and all(isinstance(row, dict) and row.get("status") in STATUSES for row in history),
        "history must list every status with its date",
    )
    assert isinstance(history, list)
    for row in history:
        parse_timestamp(row.get("recorded_at"), "history recorded_at")
        _day(row.get("on"), "history date")
        if row.get("interview_on") is not None:
            _day(row["interview_on"], "interview date")
    _require(history[-1]["status"] == document["status"], "status must match the last entry in history")
    validate_deadline(document.get("deadline"))
    for key, fields in (
        ("posting", {"text", "kind", "copied_at", "source_sha256"}),
        ("next_action", {"text", "date"}),
        ("resume", {"version_id", "label", "linked_at"}),
    ):
        value = document.get(key)
        _require(
            value is None or (isinstance(value, dict) and fields <= set(value)),
            f"{key} has missing fields",
        )
    posting, action, resume = (document.get(key) for key in ("posting", "next_action", "resume"))
    if posting is not None:
        _text(posting["text"], "posting", limit=MAX_POSTING, multiline=True)
        _require(posting["kind"] in POSTING_KINDS, "posting kind is unknown")
    if action is not None:
        _text(action["text"], "next action")
        if action["date"] is not None:
            _day(action["date"], "next action date")
    if resume is not None:
        _text(resume["version_id"], "resume version", limit=80)
        _text(resume["label"], "resume label")
    _require(isinstance(document.get("archived"), bool), "archived must be true or false")
    submitted = document.get("submissions", [])
    _require(
        isinstance(submitted, list)
        and all(
            isinstance(row, dict) and {"submission_id", "folder", "sha256"} <= set(row) for row in submitted
        ),
        "submissions must list each submission's id, folder and hash",
    )
    _require(isinstance(document.get("custom", {}), dict), "custom must be an object")
    for key in ("created_at", "updated_at"):
        parse_timestamp(document.get(key), key)
    result: dict[str, Any] = document
    return result


# ---------- folders ----------


def application_folder(root: Path, folder: str) -> Path:
    """An application folder from its workspace path, refusing links and paths outside applications/."""
    if not isinstance(folder, str) or not APPLICATION_FOLDER.fullmatch(folder):
        raise ApplicationError("an application folder is a path below applications/, like applications/acme")
    return secure_workspace_path(root, root / FOLDER, root.joinpath(*folder.split("/")), "application folder")


def _record_paths(root: Path) -> Iterator[tuple[Path, str | None]]:
    """Every application.json below applications/, and folders that can't be read because they are links."""
    base = root / FOLDER
    for current, folders, names in os.walk(base):
        kept = []
        for name in sorted(folders):
            path = os.path.join(current, name)
            if name.startswith(".") or (current != str(base) and name in _SKIPPED_FOLDERS):
                continue
            if os.path.islink(path) or os.path.isjunction(path):
                yield Path(path), "the folder is a link to another place, so it isn't read"
                continue
            kept.append(name)
        folders[:] = kept
        if RECORD in names and current != str(base):
            yield Path(current), None


def read_record(root: Path, folder: Path) -> dict[str, Any]:
    record = _read_record(root, folder)
    assert record is not None
    return record


def _read_record(root: Path, folder: Path, application_id: str | None = None) -> dict[str, Any] | None:
    path = secure_workspace_path(root, root / FOLDER, folder / RECORD, "application record")
    try:
        document = json.loads(path.read_text(encoding="utf-8-sig"))
        if application_id is not None and (
            not isinstance(document, dict) or document.get("application_id") != application_id
        ):
            return None
        return _validate(document)
    except (OSError, ValueError) as exc:  # WorkspaceStateError is a ValueError.
        raise ApplicationError(
            f"{folder.relative_to(root).as_posix()}/{RECORD} can't be read: {exc}. Nothing was changed."
        ) from exc


def slug(*parts: str | None) -> str:
    """A readable folder name, such as `example-hardware-intern-2027`."""
    text = unicodedata.normalize("NFKD", " ".join(part for part in parts if part))
    words = re.sub(r"[^a-z0-9]+", "-", text.encode("ascii", "ignore").decode().lower()).strip("-")
    short = words[:60].rsplit("-", 1)[0] if len(words) > 60 else words
    return short or "application"


def _title_from_link(link: str) -> str:
    """Derive a readable title from a valid HTTP(S) role link."""
    parsed = urlsplit(link)
    host = (parsed.hostname or "").removeprefix("www.") or "application"
    segments = [unquote(part).strip() for part in parsed.path.split("/") if part.strip()]
    descriptive = [
        part
        for part in segments
        if part.casefold() not in _GENERIC_URL_SEGMENTS
        and not part.isdigit()
        and not re.fullmatch(r"[0-9a-f-]{6,}", part, re.I)
        and re.search(r"[A-Za-z]", part)
    ]
    if descriptive:
        label = re.sub(r"[-_]+", " ", descriptive[-1]).strip()
        if label:
            return f"{label} ({host})"[:300]
    return host[:300]


def _name_from_posting(record: dict[str, Any]) -> None:
    """Replace a title made from the link with the role's own, once its posting is known."""
    link = record["link"]
    if not link or not record["posting"]:
        return
    heading = record["posting"]["text"].strip().splitlines()[0].strip()
    if not 5 <= len(heading) <= 150 or len(heading.split()) < 2:
        return  # Not a role's name: a menu word, or the whole description on one line.
    made = _title_from_link(link)
    place = made.rsplit(" (", 1)[0]
    if record["title"] not in (made, f"{heading} ({place})"):
        return  # The student's own title, or one already named.
    # The link squashes the employer's name; the posting usually writes it out ("Acme Robotics").
    letters = re.findall(r"[a-z0-9]", place.casefold())
    if len(letters) >= 4:
        spelled = re.findall(rf"\b{r'[ .&-]*'.join(letters)}\b", record["posting"]["text"], re.I)
        place = next((name for name in spelled if name != name.lower()), place)
    record["title"] = heading if place.casefold() in heading.casefold() else f"{heading} ({place})"


def name_from_postings(root: Path) -> None:
    """Name the applications whose title still has something made from their link."""
    for row in list_applications(root)["applications"]:
        if not row["posting"] or not row["link"]:
            continue
        record = read_record(root, root / row["path"])
        _name_from_posting(record)
        if record["title"] != row["title"]:
            _update(root, row["application_id"], _name_from_posting)


def _numbered(root: Path, folder: str) -> str:
    number = 2
    while (root / f"{folder}-{number}").exists():
        number += 1
    return f"{folder}-{number}"


# ---------- reading ----------


def _view(root: Path, folder: Path, record: dict[str, Any]) -> dict[str, Any]:
    interviews = [row["interview_on"] for row in record["history"] if row.get("interview_on")]
    return {
        **record,
        "path": folder.relative_to(root).as_posix(),
        "open": is_open(record),
        "interview_on": interviews[-1] if interviews else None,
    }


def is_open(record: dict[str, Any]) -> bool:
    return not record["archived"] and record["status"] not in CLOSED_STATUSES


def list_applications(root: Path) -> dict[str, Any]:
    """Every application, plus the folders that can't be read and the IDs two folders share."""
    root, _metadata = require_workspace(root)
    found: list[dict[str, Any]] = []
    problems: list[dict[str, Any]] = []
    for folder, error in _record_paths(root):
        relative = folder.relative_to(root).as_posix()
        if error is None:
            try:
                found.append(_view(root, folder, read_record(root, folder)))
                continue
            except WorkspaceStateError as exc:
                error = str(exc)
        problems.append({"path": relative, "error": error, "opportunity_id": _mentioned(folder)})
    by_id: dict[str, list[str]] = {}
    for item in found:
        by_id.setdefault(item["application_id"], []).append(item["path"])
    duplicates = [
        {"application_id": identifier, "paths": paths}
        for identifier, paths in by_id.items()
        if len(paths) > 1
    ]
    found.sort(key=lambda item: item["updated_at"], reverse=True)
    return {"applications": found, "problems": problems, "duplicates": duplicates}


def _mentioned(folder: Path) -> str | None:
    """The opportunity a damaged record names, so its board item can point to the problem."""
    try:
        match = _OPPORTUNITY_IN_TEXT.search((folder / RECORD).read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return None
    return match[1] if match else None


def find_application(root: Path, application_id: str) -> dict[str, Any]:
    """One application by ID. Refuses while two folders share the ID, because either could be meant."""
    if not isinstance(application_id, str) or not APPLICATION_ID.fullmatch(application_id):
        raise ApplicationError(f"not an application ID: {application_id}")
    root, _metadata = require_workspace(root)
    matches: list[dict[str, Any]] = []
    for folder, error in _record_paths(root):
        if error is not None:
            continue
        try:
            record = _read_record(root, folder, application_id)
        except WorkspaceStateError:
            continue
        if record is not None:
            matches.append(_view(root, folder, record))
    if not matches:
        raise ApplicationError(f"application {application_id} was not found")
    if len(matches) > 1:
        paths = " and ".join(item["path"] for item in matches)
        raise ApplicationError(f"{paths} share the ID {application_id}; choose which one to keep first")
    return matches[0]


def for_opportunity(listing: dict[str, Any], opportunity_id: str) -> dict[str, Any]:
    """The application to show for an opportunity: the open one, else the latest closed one.

    `error` is set when a damaged record names this opportunity.
    """
    mine = [item for item in listing["applications"] if item["opportunity_id"] == opportunity_id]
    current = next((item for item in mine if item["open"]), mine[0] if mine else None)
    error = next(
        (row["error"] for row in listing["problems"] if row["opportunity_id"] == opportunity_id), None
    )
    return {"application": current, "earlier": [item for item in mine if item is not current], "error": error}


def describe(root: Path, application: dict[str, Any], facts: dict[str, Any] | None = None) -> dict[str, Any]:
    """The application with what its opportunity says now: deadline, notes and posting changes."""
    linked = application["opportunity_id"]
    if facts is None and linked:
        facts = opportunity_facts(root, [linked])
    info = (facts or {"items": {}, "unavailable": []})["items"].get(linked) if linked else None
    notes: list[str] = []
    if linked and info is None:
        reasons = [f"{row['tool']}: {row['error']}" for row in (facts or {}).get("unavailable", [])]
        notes.append(
            "The linked opportunity can't be read now (" + "; ".join(reasons) + ")."
            if reasons
            else "The linked opportunity is no longer on the board. You can link another."
        )
    own, board = application["deadline"], info["deadline"] if info else None
    deadline = own if own and own["source"] == "student" else board or own
    if own and own["source"] == "student" and board and board["date"] != own["date"]:
        label = "verified" if board["source"] == "verified" else "unverified"
        notes.append(f"The board's {label} deadline is {board['date']}; yours is {own['date']}.")
    if info:
        notes += info["notes"]
        posting = application["posting"]
        now = posting_digest(info["posting_text"])
        if posting and posting["source_sha256"] and now and now != posting["source_sha256"]:
            notes.append("The posting on the board changed after this copy was made. Your copy is unchanged.")
    return {
        **application,
        "effective_deadline": deadline,
        "opportunity": None
        if info is None
        else {key: info[key] for key in ("id", "tool", "title", "organization", "link")},
        "notes": notes,
    }


# ---------- changing ----------


def _save(root: Path, folder: Path, record: dict[str, Any]) -> dict[str, Any]:
    record = _validate({**record, "updated_at": utc_now()})
    path = secure_workspace_path(root, root / FOLDER, folder / RECORD, "application record")
    atomic_json(path, record)
    return _view(root, folder, record)


# Entered just before a write made for someone else (preparation): it raises to stop the write.
Guard = Callable[[], AbstractContextManager[None]]


def _update(root: Path, application_id: str, change: Any, *, guard: Guard | None = None) -> dict[str, Any]:
    """Read, change and save one record under the lock, keeping fields this version doesn't know."""
    root, _metadata = require_workspace(root)
    with workspace_lock(root, FOLDER):
        folder = root / find_application(root, application_id)["path"]
        record = read_record(root, folder)
        change(record)
        with guard() if guard is not None else nullcontext():
            return _save(root, folder, record)


def _history(status: str, on: str | None, note: str | None, interview_on: str | None) -> dict[str, Any]:
    if status not in STATUSES:
        raise ApplicationError(f"status must be one of {', '.join(STATUSES)}")
    if interview_on and status != "interview":
        raise ApplicationError("an interview date belongs to the Interview status")
    return {
        "status": status,
        "on": _day(on, "the date") if on else datetime.now().astimezone().date().isoformat(),
        "recorded_at": utc_now(),
        "interview_on": _day(interview_on, "the interview date") if interview_on else None,
        "note": _text(note, "note", limit=1000, multiline=True) if note else None,
    }


def _new_record(
    title: str,
    status: str,
    *,
    opportunity_id: str | None = None,
    link: str | None = None,
    on: str | None = None,
    note: str | None = None,
    info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    now = utc_now()
    text = info["posting_text"] if info else None
    return {
        "schema_version": SCHEMA_VERSION,
        "application_id": f"app_{secrets.token_hex(8)}",
        "title": _text(title, "title"),
        "opportunity_id": opportunity_id,
        "link": _link(link),
        "posting": _posting(text[:MAX_POSTING], info["posting_kind"], source_sha256=posting_digest(text))
        if info and text and text.strip()
        else None,
        "status": status,
        "history": [_history(status, on, note, None)],
        "deadline": info["deadline"] if info else None,
        "next_action": None,
        "resume": None,
        "submissions": [],
        "archived": False,
        "created_at": now,
        "updated_at": now,
        "custom": {},
    }


def start_application(
    root: Path,
    *,
    opportunity_id: str | None = None,
    title: str | None = None,
    link: str | None = None,
    folder: str | None = None,
    status: str = "in-progress",
    on: str | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    """Create the folder, the record and the posting copy. A resume is never created.

    For an opportunity, its title, link, posting and deadline come from the tool
    that owns it. If the suggested folder exists, `FolderTaken` says so and the
    caller passes `folder` to use it or another name.
    """
    t0 = time.monotonic()
    root, _metadata = require_workspace(root)
    info = None
    if opportunity_id is not None:
        facts = opportunity_facts(root, [opportunity_id])
        info = facts["items"].get(opportunity_id)
        if info is None:
            reasons = "; ".join(f"{row['tool']}: {row['error']}" for row in facts["unavailable"])
            raise ApplicationError(
                f"{opportunity_id} is not on the board" + (f" ({reasons})" if reasons else "")
            )
        # An older folder named by the opportunity ID keeps working: it is the one offered.
        older = f"{FOLDER}/{opportunity_id}"
        suggested = (
            older
            if APPLICATION_FOLDER.fullmatch(older) and (root / older).is_dir()
            else f"{FOLDER}/{slug(info['organization'], info['title'])}"
        )
        title, link = title or info["title"], link or info["link"]
    else:
        if not (isinstance(title, str) and title.strip()) and isinstance(link, str) and link.strip():
            valid_link = _link(link)
            assert valid_link is not None
            title = _title_from_link(valid_link)
            link = valid_link
        suggested = f"{FOLDER}/{slug(title)}"
    record = _new_record(
        title or "", status, opportunity_id=opportunity_id, link=link, on=on, note=note, info=info
    )
    with workspace_lock(root, FOLDER):
        if opportunity_id is not None:
            _refuse_second_open(root, opportunity_id)
        path = application_folder(root, folder or suggested)
        relative = path.relative_to(root).as_posix()
        if path.exists() and not path.is_dir():
            raise FolderTaken(relative, usable=False, alternative=_numbered(root, relative))
        if (path / RECORD).exists() or (path.exists() and folder is None):
            usable = not (path / RECORD).exists()
            raise FolderTaken(relative, usable=usable, alternative=_numbered(root, relative))
        path.mkdir(parents=True, exist_ok=True)
        saved = _save(root, path, record)
    diagnostics.record(
        root,
        saved["application_id"],
        "application.start",
        duration_ms=(time.monotonic() - t0) * 1000,
        meta={
            "opportunity_id": saved.get("opportunity_id"),
            "status": saved["status"],
            "has_link": bool(saved.get("link")),
            "has_posting": bool(saved.get("posting")),
            "folder": saved["path"],
        },
    )
    return saved


def _refuse_second_open(root: Path, opportunity_id: str, *, besides: str | None = None) -> None:
    current = for_opportunity(list_applications(root), opportunity_id)
    if current["error"]:
        raise ApplicationError(f"this opportunity's application is damaged: {current['error']}")
    existing = current["application"]
    if existing and existing["open"] and existing["application_id"] != besides:
        raise ApplicationError(
            f"this opportunity already has an open application, {existing['path']}; "
            "archive it, or mark it withdrawn or rejected, before starting another"
        )


def add_existing_folder(
    root: Path,
    folder: str,
    *,
    title: str | None = None,
    opportunity_id: str | None = None,
    link: str | None = None,
    status: str = "in-progress",
) -> dict[str, Any]:
    """Turn a folder the student already has into an application; nothing else in it changes."""
    root, _metadata = require_workspace(root)
    path = application_folder(root, folder)
    if not path.is_dir():
        raise ApplicationError(f"{folder} doesn't exist")
    if (path / RECORD).exists():
        raise ApplicationError(f"{folder} is already an application")
    return start_application(
        root,
        opportunity_id=opportunity_id,
        title=title or (None if opportunity_id else path.name),
        link=link,
        folder=folder,
        status=status,
    )


def folders_without_record(root: Path, *, known_paths: Iterable[str] | None = None) -> list[str]:
    """Top-level application folders the student could add. They are never added automatically."""
    root, _metadata = require_workspace(root)
    known = (
        {item["path"] for item in list_applications(root)["applications"]}
        if known_paths is None
        else set(known_paths)
    )
    rows = []
    for path in sorted((root / FOLDER).iterdir()) if (root / FOLDER).is_dir() else []:
        relative = f"{FOLDER}/{path.name}"
        if (
            path.is_dir()
            and not path.is_symlink()
            and not path.is_junction()
            and not (path / RECORD).exists()
            and APPLICATION_FOLDER.fullmatch(relative)
            and not any(item.startswith(relative + "/") for item in known)
        ):
            rows.append(relative)
    return rows


def set_status(
    root: Path,
    application_id: str,
    status: str,
    *,
    on: str | None = None,
    interview_on: str | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    """Any status can change to any other. Every change is kept with its date."""
    t0 = time.monotonic()
    entry = _history(status, on, note, interview_on)
    prior_status: list[str] = []

    def change(record: dict[str, Any]) -> None:
        reopens = not record["archived"] and record["status"] in CLOSED_STATUSES
        if reopens and status not in CLOSED_STATUSES and record["opportunity_id"]:
            _refuse_second_open(root, record["opportunity_id"], besides=record["application_id"])
        prior_status.append(str(record["status"]))
        record["status"] = status
        record["history"] = [*record["history"], entry]

    saved = _update(root, application_id, change)
    diagnostics.record(
        root,
        application_id,
        "application.status",
        duration_ms=(time.monotonic() - t0) * 1000,
        meta={
            "from_status": prior_status[0] if prior_status else None,
            "to_status": status,
            "has_interview_date": bool(interview_on),
        },
    )
    return saved


def set_details(root: Path, application_id: str, **fields: Any) -> dict[str, Any]:
    """Change the title, link, deadline (the student's own) or next action."""
    t0 = time.monotonic()
    values = _details(fields)
    saved = _update(root, application_id, lambda record: record.update(values))
    diagnostics.record(
        root,
        application_id,
        "application.details",
        duration_ms=(time.monotonic() - t0) * 1000,
        meta={"changed_fields": sorted(values.keys()), "has_link": bool(saved.get("link"))},
    )
    return saved


def _details(fields: dict[str, Any]) -> dict[str, Any]:
    allowed = {"title", "link", "deadline", "next_action"}
    if set(fields) - allowed:
        raise ApplicationError(f"unknown details: {', '.join(sorted(set(fields) - allowed))}")
    values: dict[str, Any] = {}
    if "title" in fields:
        values["title"] = _text(fields["title"], "title")
    if "link" in fields:
        values["link"] = _link(fields["link"])
    if "deadline" in fields:
        deadline = fields["deadline"]
        values["deadline"] = (
            None if deadline is None else validate_deadline({**deadline, "source": "student"})
        )
    if "next_action" in fields:
        action = fields["next_action"]
        values["next_action"] = (
            None
            if action is None
            else {
                "text": _text(action.get("text"), "next action"),
                "date": _day(action["date"], "next action date") if action.get("date") else None,
            }
        )
    return values


def prepare_agent_details(root: Path, application_id: str, fields: dict[str, Any]) -> dict[str, Any]:
    """Prepare the assistant's limited details change against exact application bytes."""
    if set(fields) not in ({"next_action"}, {"deadline"}):
        raise ApplicationError("The assistant can propose a next action or deadline here.")
    values = _details(fields)
    folder = root / find_application(root, application_id)["path"]
    path = secure_workspace_path(root, root / FOLDER, folder / RECORD, "application record")
    before = path.read_bytes().decode("utf-8")
    record = _validate(json.loads(before))
    if record["application_id"] != application_id:
        raise ApplicationError("The application record changed while preparing the proposal.")
    after = _validate({**record, **values, "updated_at": utc_now()})
    return {
        "before": before,
        "after": json.dumps(after, indent=2, sort_keys=True) + "\n",
        "relative": path.relative_to(root).as_posix(),
        "values": values,
    }


def write_agent_details(
    root: Path, relative: str, expected: str, replacement: str, *, resume: bool = False
) -> None:
    """Apply or undo a prepared details change under the application lock."""
    with workspace_lock(root, FOLDER):
        path = secure_workspace_path(root, root / FOLDER, root / relative, "application record")
        if path.name != RECORD or not path.is_file() or path.stat().st_nlink != 1:
            raise ApplicationError("The application record is missing or changed.")
        current = path.read_bytes().decode("utf-8")
        if resume and current == replacement:
            return
        if current != expected:
            raise ApplicationError("The application changed since this proposal.")
        previous_record = _validate(json.loads(expected))
        new_record = _validate(json.loads(replacement))
        if previous_record.keys() != new_record.keys() or any(
            previous_record[key] != new_record[key]
            for key in previous_record.keys() - {"updated_at", "next_action", "deadline"}
        ):
            raise ApplicationError("The proposed application details are invalid.")
        atomic_text(path, replacement)


def set_posting(
    root: Path,
    application_id: str,
    text: str,
    *,
    kind: str = "full",
    keep_existing: bool = False,
    guard: Guard | None = None,
) -> dict[str, Any]:
    """Replace the one posting copy with text the student pasted.

    With `keep_existing`, a posting copy that is already there stays and this changes nothing.
    `guard` is entered under the lock, just before the record is saved.
    """
    t0 = time.monotonic()

    def change(record: dict[str, Any]) -> None:
        if keep_existing and record["posting"] is not None:
            return
        previous = record["posting"] or {}
        record["posting"] = _posting(text, kind, source_sha256=previous.get("source_sha256"))
        _name_from_posting(record)

    saved = _update(root, application_id, change, guard=guard)
    posting_obj = saved.get("posting") or {}
    diagnostics.record(
        root,
        application_id,
        "application.posting",
        duration_ms=(time.monotonic() - t0) * 1000,
        meta={
            "posting_kind": posting_obj.get("kind"),
            "char_count": len(posting_obj.get("text") or ""),
            "has_source_sha256": bool(posting_obj.get("source_sha256")),
        },
    )
    return saved


def set_scouted(
    root: Path,
    application_id: str,
    *,
    posting: str | None = None,
    deadline: dict[str, Any] | None = None,
    guard: Guard | None = None,
) -> dict[str, bool]:
    """Save details the scout read from the role's page, only where the record has none of its own.

    The posting fills a missing copy, or replaces a copy that is only an excerpt when the page's
    text is longer: a full copy is the student's and stays. A deadline is saved, as stated by the
    page, only when there is none. Returns what was saved.
    """
    saved = {"posting": False, "deadline": False}

    def change(record: dict[str, Any]) -> None:
        current = record["posting"]
        if posting and (
            current is None or (current["kind"] == "excerpt" and len(posting) > len(current["text"]))
        ):
            record["posting"] = _posting(
                posting[:MAX_POSTING], "full", source_sha256=(current or {}).get("source_sha256")
            )
            _name_from_posting(record)
            saved["posting"] = True
        if deadline and record.get("deadline") is None:
            record["deadline"] = validate_deadline({**deadline, "source": "stated"})
            saved["deadline"] = True

    _update(root, application_id, change, guard=guard)
    return saved


def link_opportunity(root: Path, application_id: str, opportunity_id: str | None) -> dict[str, Any]:
    """Link another board item, or none. The posting copy and everything else stay."""
    t0 = time.monotonic()
    root, _metadata = require_workspace(root)
    if (
        opportunity_id is not None
        and opportunity_id not in opportunity_facts(root, [opportunity_id])["items"]
    ):
        raise ApplicationError(f"{opportunity_id} is not on the board")

    def change(record: dict[str, Any]) -> None:
        if opportunity_id is not None and is_open(record):
            _refuse_second_open(root, opportunity_id, besides=application_id)
        record["opportunity_id"] = opportunity_id

    saved = _update(root, application_id, change)
    diagnostics.record(
        root,
        application_id,
        "application.opportunity_link",
        duration_ms=(time.monotonic() - t0) * 1000,
        meta={"opportunity_id": opportunity_id or "none"},
    )
    return saved


_ANY = object()


def link_resume(
    root: Path,
    application_id: str,
    version_id: str | None,
    label: str = "",
    *,
    expected: object = _ANY,
    guard: Guard | None = None,
) -> dict[str, Any]:
    """Link one specific resume version, or none. The resume itself never changes.

    With `expected` (a version ID or None), the link changes only while it is still that one.
    `guard` is entered under the lock, just before the record is saved.
    """
    t0 = time.monotonic()
    value = (
        None
        if version_id is None
        else {
            "version_id": _text(version_id, "resume version", limit=80),
            "label": _text(label, "resume label"),
            "linked_at": utc_now(),
        }
    )

    def change(record: dict[str, Any]) -> None:
        if expected is not _ANY and (record["resume"] or {}).get("version_id") != expected:
            raise ApplicationError("The application's résumé changed meanwhile. Nothing was changed.")
        record["resume"] = value

    saved = _update(root, application_id, change, guard=guard)
    diagnostics.record(
        root,
        application_id,
        "application.resume_link",
        duration_ms=(time.monotonic() - t0) * 1000,
        meta={"version_id": version_id or "none"},
    )
    return saved


def set_archived(root: Path, application_id: str, archived: bool) -> dict[str, Any]:
    t0 = time.monotonic()

    def change(record: dict[str, Any]) -> None:
        if not archived and record["opportunity_id"] and record["status"] not in CLOSED_STATUSES:
            _refuse_second_open(root, record["opportunity_id"], besides=record["application_id"])
        record["archived"] = archived

    saved = _update(root, application_id, change)
    diagnostics.record(
        root,
        application_id,
        "application.archive",
        duration_ms=(time.monotonic() - t0) * 1000,
        meta={"archived": archived},
    )
    return saved


def keep_duplicate(root: Path, keep_path: str) -> dict[str, Any]:
    """Settle two folders that share an ID, as the student chose.

    The kept folder is unchanged. Each other one keeps all its files and gets its
    own ID and is archived, so nothing is lost and the choice can be reversed.
    """
    root, _metadata = require_workspace(root)
    with workspace_lock(root, FOLDER):
        keep = read_record(root, application_folder(root, keep_path))
        listing = list_applications(root)["applications"]
        others = [
            item
            for item in listing
            if item["application_id"] == keep["application_id"] and item["path"] != keep_path
        ]
        if not others:
            raise ApplicationError(f"no other folder shares the ID of {keep_path}")
        for item in others:
            folder = root / item["path"]
            record = read_record(root, folder)
            _save(
                root,
                folder,
                {**record, "application_id": f"app_{secrets.token_hex(8)}", "archived": True},
            )
        return _view(root, root / keep_path, keep)


# ---------- agent requests ----------


def application_target(application: dict[str, Any]) -> dict[str, Any]:
    """What an agent request about this application records about it."""
    return {
        "kind": "application",
        "id": application["application_id"],
        "url": application["link"],
        "title": application["title"],
        "folder": application["path"],
        "posting": application["posting"],
        "deadline": application["deadline"],
    }


def application_links(application: dict[str, Any]) -> list[dict[str, str]]:
    links = [{"kind": "application", "id": application["application_id"]}]
    if application["opportunity_id"]:
        links.append({"kind": "opportunity", "id": application["opportunity_id"]})
    return links


# ---------- forgetting ----------


def forget_preview(root: Path, application_id: str) -> dict[str, Any]:
    """Everything `forget_application` would remove, named before anything happens."""
    from .agent_requests import requests_linked_to

    root, _metadata = require_workspace(root)
    application = find_application(root, application_id)
    folder = root / application["path"]
    files = sorted(
        path.relative_to(folder).as_posix()
        for path in folder.rglob("*")
        if path.is_file() or path.is_symlink()
    )
    # Found by its record file, so a damaged application is as safe here as a readable one.
    nested = [
        relative
        for inner, error in _record_paths(root)
        if error is None
        and (relative := inner.relative_to(root).as_posix()).startswith(application["path"] + "/")
    ]
    if nested:
        raise ApplicationError(
            f"{application['path']} contains another application, {nested[0]}; move it first"
        )
    linked = requests_linked_to(root, "application", application_id)
    shared = [row for row in linked if len([x for x in row["links"] if x["kind"] == "application"]) > 1]
    return {
        "application_id": application_id,
        "title": application["title"],
        "folder": application["path"],
        "files": files,
        "submissions": sorted({name.split("/")[1] for name in files if name.startswith("submissions/")}),
        "requests": [row["path"] for row in linked if row not in shared],
        "kept_requests": [row["path"] for row in shared],
        "resume_kept": (application["resume"] or {}).get("label"),
    }


def forget_application(root: Path, application_id: str) -> dict[str, Any]:
    """Remove the folder and the requests only it uses. Resumes and saved wording are never touched.

    The record goes last, so an interrupted removal still lists the application
    and can be repeated.
    """
    from .agent_requests import unlink_request

    root, _metadata = require_workspace(root)
    with workspace_lock(root, FOLDER):
        plan = forget_preview(root, application_id)
        folder = application_folder(root, plan["folder"])
        for relative in plan["requests"]:
            path = secure_workspace_path(root, root / "requests", root / relative, "agent request")
            shutil.rmtree(path)
        for relative in plan["kept_requests"]:
            unlink_request(root, relative, "application", application_id)
        for path in sorted(folder.iterdir()):
            if path.name == RECORD:
                continue
            if path.is_dir() and not path.is_symlink() and not path.is_junction():
                shutil.rmtree(path)
            elif path.is_junction():
                path.rmdir()  # removes the junction, not what it points to
            else:
                path.unlink()
        (folder / RECORD).unlink()
        folder.rmdir()
    diagnostics.on_forget(root, application_id)
    return plan
