"""Private, student-selected notes tied to verified résumé archives."""

from __future__ import annotations

import re
import secrets
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Annotated, Literal, TypedDict

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, field_validator

from .agent.privacy import clean_text
from .applications import APPLICATION_ID, ApplicationError, find_application
from .interview_prep import PracticeArchive, _objects, fingerprint, verified_archive
from .practice_privacy import private_declaration
from .state import WorkspaceStateError, atomic_json, read_json, state_file, workspace_lock
from .studio.markup import plain
from .submissions import SUBMISSION_ID, submission_pointer

MAX_REQUEST_BYTES = 4096
_MAX_NOTE = 500
_FOLDER = "interview-prep"
_FILE = "notes.json"
_READ_ERROR = "Private practice notes could not be read."
_WRITE_ERROR = "Private practice notes could not be saved. Try again."
_STALE = "This note changed or was deleted. Reopen private notes to refresh."
_ENTRY_ID = re.compile(r"ent_[0-9a-f]{12}")
_BULLET_ID = re.compile(r"bul_[0-9a-f]{12}")
_ADDITIONAL_PRIVATE = re.compile(
    r"\b(?:medical|health condition|medication|diagnos(?:is|ed)|patient record|tax (?:id|transcript)|"
    r"w-[249]|form (?:w[- ]?[249]|10(?:40|99)|i[- ]?(?:94|551))|"
    r"alien registration|a-number|green card|national identification|"
    r"bank (?:details|statement)|routing (?:no|number))\b",
    re.I,
)

type NoteKind = Literal["original", "later", "gap"]
type Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
type NoteId = Annotated[str, Field(pattern=r"^[a-f0-9]{24}$")]
type Revision = Annotated[int, Field(ge=1)]


def _contains_private(text: str) -> bool:
    text = unicodedata.normalize("NFKC", text)
    return (
        clean_text(text) != text
        or _ADDITIONAL_PRIVATE.search(text) is not None
        or any(private_declaration(line.strip()) is not None for line in text.splitlines())
    )


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class NoteContent(_Strict):
    kind: NoteKind
    text: str = Field(max_length=_MAX_NOTE)
    resolved: bool = False

    @field_validator("text")
    @classmethod
    def _validate_text(cls, value: str) -> str:
        value = value.strip()
        if not value or any(
            unicodedata.category(char) in {"Cc", "Cf", "Cs"} and char not in "\r\n\t" for char in value
        ):
            raise ValueError("Enter a short practice note.")
        if _contains_private(value):
            raise ValueError("Leave private details out of practice notes.")
        return value


class CreateNote(NoteContent):
    action: Literal["create"]
    target: Digest
    consent: Literal[True]

    @field_validator("consent", mode="before")
    @classmethod
    def _confirmed(cls, value: object) -> bool:
        if value is not True:
            raise ValueError("Choose to save this note.")
        return True


class EditNote(NoteContent):
    action: Literal["edit"]
    id: NoteId
    revision: Revision


class DeleteNote(_Strict):
    action: Literal["delete"]
    id: NoteId
    revision: Revision


type NoteChange = Annotated[CreateNote | EditNote | DeleteNote, Field(discriminator="action")]
NOTE_CHANGE = TypeAdapter(NoteChange)


class _SavedNote(NoteContent):
    application_id: str = Field(pattern=f"^{APPLICATION_ID.pattern}$")
    submission_id: str = Field(pattern=f"^{SUBMISSION_ID.pattern}$")
    target: Digest
    shared: Digest | None
    revision: Revision


_SAVED_NOTES = TypeAdapter(dict[NoteId, _SavedNote])


class NoteSource(TypedDict):
    id: str
    label: str


class PracticeNote(TypedDict):
    id: str
    kind: NoteKind
    text: str
    resolved: bool
    revision: int
    target: str | None


class PracticeNotes(TypedDict):
    targets: list[NoteSource]
    notes: list[PracticeNote]


def _label(value: object, default: str, *, studio: bool = False) -> str:
    if isinstance(value, str):
        text = plain(value) if studio else value
        if not _contains_private(text):
            return " ".join(text.split())[:180] or default
    return default


def _targets(
    archive: PracticeArchive,
) -> dict[str, tuple[str, str | None]]:
    """Map local source anchors to labels and, where safe, matching Studio content."""
    targets: dict[str, tuple[str, str | None]] = {archive.target_id(()): ("Whole résumé", None)}
    structure = archive.structure
    if structure["kind"] == "text":
        lines = structure.get("lines")
        if not isinstance(lines, list) or not all(isinstance(line, str) for line in lines):
            raise ApplicationError("The saved résumé lines are incomplete or unreadable.")
        for index, text in enumerate(lines):
            if text.strip():
                label = f"PDF line {index + 1}"
                excerpt = _label(text, "")
                targets[archive.target_id((index,))] = (f"{label} · {excerpt}" if excerpt else label, None)
        return targets

    entries = [
        (section_index, entry_index, section, entry, _objects(entry.get("bullets")))
        for section_index, section in enumerate(_objects(structure.get("sections")))
        for entry_index, entry in enumerate(_objects(section.get("entries")))
    ]
    entry_ids = Counter(entry["id"] for _, _, _, entry, _ in entries if isinstance(entry.get("id"), str))
    bullet_ids = Counter(
        bullet["id"]
        for _, _, _, _, bullets in entries
        for bullet in bullets
        if isinstance(bullet.get("id"), str)
    )
    for section_index, entry_index, section, entry, bullets in entries:
        position = (section_index, entry_index)
        title = _label(entry.get("title"), "Archived entry", studio=True)
        section_title = _label(section.get("title"), "Archived section", studio=True)
        entry_id = entry.get("id")
        context = (
            section.get("title"),
            section.get("kind"),
            {
                key: entry.get(key)
                for key in ("id", "title", "subtitle", "location", "dates", "tech", "details")
            },
        )
        share_entry = (
            isinstance(entry_id, str)
            and _ENTRY_ID.fullmatch(entry_id) is not None
            and entry_ids[entry_id] == 1
        )
        visible_bullets = [
            {key: bullet.get(key) for key in ("id", "text", "raw_typst")} for bullet in bullets
        ]
        shared = fingerprint(("entry", context, visible_bullets)) if share_entry else None
        targets[archive.target_id(position)] = (f"{section_title} · {title}", shared)
        for index, bullet in enumerate(visible_bullets):
            if bullet["raw_typst"] or not isinstance(bullet["text"], str) or not bullet["text"].strip():
                continue
            bullet_id = bullet["id"]
            shared = (
                fingerprint(("bullet", context, bullet))
                if share_entry
                and isinstance(bullet_id, str)
                and _BULLET_ID.fullmatch(bullet_id)
                and bullet_ids[bullet_id] == 1
                else None
            )
            text = _label(bullet["text"], f"Archived bullet {index + 1}", studio=True)
            targets[archive.target_id((*position, index))] = (f"{title} · {text}", shared)
    return targets


def _sources(root: Path, application_id: str, submission_id: str) -> dict[str, tuple[str, str | None]]:
    if not SUBMISSION_ID.fullmatch(submission_id):
        raise ApplicationError("Choose a recorded submission.")
    application = find_application(root, application_id)
    submission_pointer(application, submission_id)
    try:
        return _targets(verified_archive(root, application_id, submission_id))
    except WorkspaceStateError, OSError, RecursionError:
        # Keep a way to review or remove existing notes from a damaged archive.
        return {}


def _load(root: Path) -> dict[str, _SavedNote]:
    try:
        raw = read_json(state_file(root, _FOLDER, _FILE), {"version": 1, "notes": {}})
        if raw.get("version") == 1:
            return _SAVED_NOTES.validate_python(raw.get("notes"))
    except WorkspaceStateError, ValidationError, ValueError, OSError, RecursionError:
        pass
    raise ApplicationError(_READ_ERROR)


def _visible(
    notes: dict[str, _SavedNote],
    sources: dict[str, tuple[str, str | None]],
    application_id: str,
    submission_id: str,
) -> dict[str, PracticeNote]:
    shared_targets = {shared: target for target, (_, shared) in sources.items() if shared is not None}
    visible: dict[str, PracticeNote] = {}
    for note_id, note in notes.items():
        origin = (note.application_id, note.submission_id) == (application_id, submission_id)
        if origin:
            target = note.target if note.target in sources else None
        else:
            target = shared_targets.get(note.shared) if note.shared is not None else None
            if target is None:
                continue
        visible[note_id] = {
            "id": note_id,
            "kind": note.kind,
            "text": note.text,
            "resolved": note.resolved,
            "revision": note.revision,
            "target": target,
        }
    return visible


def list_notes(root: Path, application_id: str, submission_id: str) -> PracticeNotes:
    sources = _sources(root, application_id, submission_id)
    notes = _visible(_load(root), sources, application_id, submission_id)
    return {
        "targets": [{"id": target, "label": label} for target, (label, _) in sources.items()],
        "notes": list(notes.values()),
    }


def change_note(root: Path, application_id: str, submission_id: str, change: NoteChange) -> None:
    try:
        with workspace_lock(root, _FOLDER):
            sources = _sources(root, application_id, submission_id)
            notes = _load(root)
            if isinstance(change, CreateNote):
                if change.target not in sources:
                    raise ApplicationError(
                        "The selected résumé source is unavailable. Reopen practice to refresh."
                    )
                shared = sources[change.target][1]
                if any(
                    (note.target == change.target or (shared is not None and note.shared == shared))
                    and note.kind == change.kind
                    and note.text == change.text
                    and not note.resolved
                    for note in notes.values()
                ):
                    return
                notes[secrets.token_hex(12)] = _SavedNote(
                    application_id=application_id,
                    submission_id=submission_id,
                    target=change.target,
                    shared=shared,
                    kind=change.kind,
                    text=change.text,
                    revision=1,
                )
            else:
                current = _visible(notes, sources, application_id, submission_id).get(change.id)
                if current is None or current["revision"] != change.revision:
                    raise ApplicationError(_STALE)
                if isinstance(change, DeleteNote):
                    del notes[change.id]
                else:
                    notes[change.id] = notes[change.id].model_copy(
                        update={
                            "kind": change.kind,
                            "text": change.text,
                            "resolved": change.kind == "gap" and change.resolved,
                            "revision": change.revision + 1,
                        }
                    )
            atomic_json(
                state_file(root, _FOLDER, _FILE),
                {"version": 1, "notes": {note_id: note.model_dump() for note_id, note in notes.items()}},
            )
    except ApplicationError:
        raise
    except WorkspaceStateError, OSError, ValueError, RecursionError:
        raise ApplicationError(_WRITE_ERROR) from None
