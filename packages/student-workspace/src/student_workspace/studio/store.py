"""Every read and change of studio data. The CLI and the app's API both call these methods.

Vocabulary:
- The **library** holds entries (a job, project, school...) and their bullets,
  shared by every resume. Bullets can have **variants** (alternative wordings)
  and **evidence** notes.
- A **resume** is an item with its own name, whether or not anything uses it, and
  has **versions** (`resume-YYYY-MM-DD`). A version has sections; each section lists library
  entries; each entry shows some of its bullets. The version decides order and
  visibility, and per bullet can override the text, pick a variant, or use raw
  Typst. Editing a bullet in a version doesn't change other resumes until it is
  saved to the library.
"""

from __future__ import annotations

import json
import re
import secrets
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import closing, contextmanager
from datetime import date
from itertools import count
from pathlib import Path
from typing import Any, Literal

from ..state import (
    WorkspaceStateError,
    require_workspace,
    secure_workspace_path,
    state_file,
    utc_now,
)
from .db import connect

TEMPLATES = ("jake", "classic", "modern")
ENTRY_KINDS = ("education", "experience", "project", "leadership", "other")
ENTRY_FIELDS = ("title", "url", "tech", "details", "subtitle", "location", "dates", "note")
SETTINGS = {
    # name: (minimum, maximum, default)
    "font_size": (9.0, 12.0, 10.5),
    "spacing": (0.5, 1.6, 1.0),
    "margin": (0.4, 1.0, 0.5),
}
MAX_TEXT = 2000
_URL = re.compile(r"(https?://|mailto:)\S+")

Kind = Literal["section", "entry", "bullet"]


class StudioError(WorkspaceStateError):
    """A studio request that can't be carried out; the message says why."""


def _id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(6)}"


def _text(
    value: Any, field: str, *, allow_empty: bool = False, limit: int = MAX_TEXT, multiline: bool = False
) -> str:
    if not isinstance(value, str):
        raise StudioError(f"{field} must be text")
    value = value.strip()
    if not value and not allow_empty:
        raise StudioError(f"{field} can't be empty")
    if len(value) > limit:
        raise StudioError(f"{field} is longer than {limit} characters")
    allowed = "\t\n\r" if multiline else "\t"
    if any(ord(ch) < 32 and ch not in allowed for ch in value):
        raise StudioError(f"{field} contains control characters")
    return value


def _url(value: Any, field: str) -> str | None:
    if value in (None, ""):
        return None
    value = _text(value, field, limit=500)
    # As people type them: "github.com/sam" and "sam@example.com".
    if re.fullmatch(r"[^\s@/:]+@[^\s@/:]+\.[^\s@/:]+", value):
        value = f"mailto:{value}"
    elif re.fullmatch(r"(?:[\w-]+\.)+[a-zA-Z]{2,}(?:/\S*)?", value):
        value = f"https://{value}"
    if not _URL.fullmatch(value):
        raise StudioError(f"{field} must start with http://, https:// or mailto:")
    return value


def settings_with_defaults(raw: dict[str, Any] | None = None) -> dict[str, float]:
    raw = raw or {}
    result = {}
    for name, (low, high, default) in SETTINGS.items():
        value = raw.get(name, default)
        if not isinstance(value, int | float) or isinstance(value, bool) or not low <= value <= high:
            raise StudioError(f"setting {name} must be a number from {low} to {high}")
        result[name] = float(value)
    unknown = set(raw) - set(SETTINGS)
    if unknown:
        raise StudioError(f"unknown settings: {', '.join(sorted(unknown))}")
    return result


def _header(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise StudioError("header must be an object with name and contact")
    contact = value.get("contact", [])
    if not isinstance(contact, list) or len(contact) > 8:
        raise StudioError("header contact must be a list of at most 8 items")
    return {
        "name": _text(value.get("name"), "name", limit=120),
        "contact": [
            {
                "text": _text(item.get("text"), "contact text", limit=200),
                "url": _url(item.get("url"), "contact url"),
            }
            for item in contact
            if isinstance(item, dict)
        ],
    }


def _skills(value: Any) -> list[dict[str, str]]:
    if not isinstance(value, list) or len(value) > 12:
        raise StudioError("skills must be a list of at most 12 lines")
    return [
        {
            "label": _text(item.get("label"), "skill label", limit=80),
            "value": _text(item.get("value"), "skills"),
        }
        for item in value
        if isinstance(item, dict)
    ]


DATED_NAME = re.compile(r"resume-(\d{4}-\d{2}-\d{2})")


def version_name(day: date | None = None, taken: Iterable[str] = (), purpose: str = "") -> str:
    """What the version is for, such as an employer and role, or else today's date."""
    base = " ".join(purpose.split())[:100].strip() or f"resume-{(day or date.today()).isoformat()}"
    taken = set(taken)
    if base not in taken:
        return base
    repeat = "{} ({})" if purpose.strip() else "{}-{}"
    n = 2
    while repeat.format(base, n) in taken:
        n += 1
    return repeat.format(base, n)


def recent_resumes(root: Path) -> list[dict[str, str]]:
    """Read the five latest active résumés without creating or upgrading the library."""
    path = state_file(root, "student-workspace", "studio.sqlite3")
    if not path.is_file():
        return []
    wal = state_file(root, "student-workspace", "studio.sqlite3-wal")
    shm = state_file(root, "student-workspace", "studio.sqlite3-shm")
    # With an active writer use its existing sidecars. Otherwise read the checkpoint
    # without allowing the read to create them, including on a read-only workspace.
    mode = "mode=ro" if wal.is_file() and shm.is_file() else "mode=ro&immutable=1"
    try:
        with closing(sqlite3.connect(f"{path.as_uri()}?{mode}", uri=True, timeout=0.25)) as conn:
            result = conn.execute(
                "SELECT r.id, r.name, v.id FROM resumes AS r JOIN versions AS v ON v.id = ("
                "SELECT recent.id FROM versions AS recent WHERE recent.resume_id = r.id "
                "ORDER BY recent.created_at DESC, recent.name DESC LIMIT 1"
                ") WHERE NOT r.archived ORDER BY r.updated_at DESC, r.id LIMIT 5"
            )
            return [
                {"id": identifier, "name": name, "version_id": version}
                for identifier, name, version in result
            ]
    except sqlite3.Error:
        raise StudioError("Recent résumés could not be read.") from None


class Studio:
    """An open studio database for one workspace. Use as a context manager."""

    def __init__(self, root: Path) -> None:
        self.root, _metadata = require_workspace(root)
        self.conn = connect(self.root)

    def __enter__(self) -> Studio:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        self.conn.close()

    @contextmanager
    def transaction(self, *, write: bool = True) -> Iterator[sqlite3.Connection]:
        """Use an atomic write or a read snapshot. Nested uses join the outer transaction."""
        if self.conn.in_transaction:
            yield self.conn
            return
        with self.conn:
            # Writers reserve the lock up front. Readers use a WAL snapshot without blocking edits.
            self.conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield self.conn

    def _one(self, sql: str, params: Iterable[Any], what: str) -> sqlite3.Row:
        row = self.conn.execute(sql, tuple(params)).fetchone()
        if row is None:
            raise StudioError(f"{what} not found")
        return row

    def _touch(self, version_id: str) -> None:
        self.conn.execute("UPDATE versions SET updated_at = ? WHERE id = ?", (utc_now(), version_id))

    # ---------- library ----------

    def create_entry(self, kind: str, title: str, *, studio_only: bool = False, **fields: Any) -> str:
        if kind not in ENTRY_KINDS:
            raise StudioError(f"entry kind must be one of {', '.join(ENTRY_KINDS)}")
        values = self._entry_values({"title": title, **fields})
        entry_id = _id("ent")
        now = utc_now()
        with self.transaction() as c:
            c.execute(
                "INSERT INTO entries (id, kind, title, url, tech, details, subtitle, location, dates, note,"
                " created_at, updated_at, studio_only) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    entry_id,
                    kind,
                    *(values.get(f, None if f == "url" else "") for f in ENTRY_FIELDS),
                    now,
                    now,
                    studio_only,
                ),
            )
        return entry_id

    def _entry_values(self, fields: dict[str, Any]) -> dict[str, Any]:
        unknown = set(fields) - set(ENTRY_FIELDS)
        if unknown:
            raise StudioError(f"unknown entry fields: {', '.join(sorted(unknown))}")
        values: dict[str, Any] = {}
        for name, value in fields.items():
            if name == "url":
                values[name] = _url(value, "url")
            else:
                values[name] = _text(value, name, allow_empty=name != "title", limit=300)
        return values

    def update_entry(self, entry_id: str, **fields: Any) -> None:
        values = self._entry_values(fields)
        self._one("SELECT id FROM entries WHERE id = ?", [entry_id], "entry")
        if not values:
            return
        # Column names come from ENTRY_FIELDS (checked above), never from the caller.
        assignments = ", ".join(f"{name} = ?" for name in values)
        now = utc_now()
        with self.transaction() as c:
            c.execute(
                f"UPDATE entries SET {assignments}, updated_at = ? WHERE id = ?",
                (*values.values(), now, entry_id),
            )
            c.execute(
                "UPDATE versions SET updated_at = ? WHERE id IN ("
                "SELECT s.version_id FROM version_sections s"
                " JOIN version_entries ve ON ve.section_id = s.id"
                " WHERE ve.entry_id = ?)",
                (now, entry_id),
            )

    def create_bullet(self, entry_id: str, text: str, *, studio_only: bool = False) -> str:
        text = _text(text, "bullet")
        self._one("SELECT id FROM entries WHERE id = ?", [entry_id], "entry")
        bullet_id = _id("bul")
        now = utc_now()
        with self.transaction() as c:
            c.execute(
                "INSERT INTO bullets VALUES (?,?,?,?,?,?)", (bullet_id, entry_id, text, now, now, studio_only)
            )
        return bullet_id

    def add_variant(
        self, bullet_id: str, text: str, *, source: str = "manual", request_id: str | None = None
    ) -> str:
        text = _text(text, "variant")
        if source not in ("manual", "ai"):
            raise StudioError("variant source must be manual or ai")
        self._one("SELECT id FROM bullets WHERE id = ?", [bullet_id], "bullet")
        existing = self.conn.execute(
            "SELECT id FROM bullet_variants WHERE bullet_id = ? AND text = ?", (bullet_id, text)
        ).fetchone()
        if existing:
            return str(existing["id"])
        variant_id = _id("var")
        with self.transaction() as c:
            c.execute(
                "INSERT INTO bullet_variants VALUES (?,?,?,?,?,?)",
                (variant_id, bullet_id, text, source, request_id, utc_now()),
            )
        return variant_id

    def delete_variant(self, variant_id: str) -> None:
        with self.transaction() as c:
            c.execute("DELETE FROM bullet_variants WHERE id = ?", (variant_id,))

    def library(self) -> list[dict[str, Any]]:
        """Every library entry with its bullets, for adding to a version."""
        entries = [
            dict(row)
            for row in self.conn.execute("SELECT * FROM entries WHERE NOT studio_only ORDER BY kind, title")
        ]
        for entry in entries:
            entry.pop("studio_only")
            entry["bullets"] = [
                dict(row)
                for row in self.conn.execute(
                    "SELECT id, text FROM bullets WHERE entry_id = ? AND NOT studio_only"
                    " ORDER BY created_at, id",
                    (entry["id"],),
                )
            ]
        return entries

    # ---------- evidence ----------

    def add_evidence(self, title: str, body: str = "", source_path: str | None = None) -> str:
        title = _text(title, "evidence title", limit=500)
        body = _text(body, "evidence", allow_empty=True, limit=5000, multiline=True)
        existing = self.conn.execute(
            "SELECT id FROM evidence_notes WHERE source_path IS ? AND title = ?", (source_path, title)
        ).fetchone()
        with self.transaction() as c:
            if existing:
                c.execute("UPDATE evidence_notes SET body = ? WHERE id = ?", (body, existing["id"]))
                return str(existing["id"])
            note_id = _id("ev")
            c.execute(
                "INSERT INTO evidence_notes VALUES (?,?,?,?,?)",
                (note_id, title, body, source_path, utc_now()),
            )
        return note_id

    def link_evidence(self, note_id: str, target_kind: str, target_id: str, *, linked: bool = True) -> None:
        if target_kind not in ("entry", "bullet"):
            raise StudioError("evidence links to an entry or a bullet")
        self._one("SELECT id FROM evidence_notes WHERE id = ?", [note_id], "evidence note")
        table = "entries" if target_kind == "entry" else "bullets"
        self._one(f"SELECT id FROM {table} WHERE id = ?", [target_id], target_kind)
        with self.transaction() as c:
            if linked:
                c.execute(
                    "INSERT OR IGNORE INTO evidence_links VALUES (?,?,?)", (note_id, target_kind, target_id)
                )
            else:
                c.execute(
                    "DELETE FROM evidence_links WHERE note_id = ? AND target_kind = ? AND target_id = ?",
                    (note_id, target_kind, target_id),
                )

    def evidence(self) -> list[dict[str, Any]]:
        return [
            dict(row) for row in self.conn.execute("SELECT * FROM evidence_notes ORDER BY source_path, title")
        ]

    def _linked_evidence(self, target_kind: str, target_id: str) -> list[dict[str, Any]]:
        return [
            dict(row)
            for row in self.conn.execute(
                "SELECT n.id, n.title, n.body, n.source_path FROM evidence_notes n"
                " JOIN evidence_links l ON l.note_id = n.id WHERE l.target_kind = ? AND l.target_id = ?"
                " ORDER BY n.title",
                (target_kind, target_id),
            )
        ]

    # ---------- a project's sources and the student's own part ----------

    def set_contribution(self, entry_id: str, text: str) -> None:
        """What the student did themselves, kept apart from what the team achieved."""
        text = _text(text, "contribution", allow_empty=True, limit=1000, multiline=True)
        with self.transaction() as c:
            if c.execute("UPDATE entries SET contribution = ? WHERE id = ?", (text, entry_id)).rowcount == 0:
                raise StudioError("entry not found")

    def project_sources(self, entry_id: str) -> list[dict[str, Any]]:
        """Saved files and links attached to one entry (a project or experience)."""
        self._one("SELECT id FROM entries WHERE id = ?", [entry_id], "entry")
        return [note for note in self._linked_evidence("entry", entry_id) if note["source_path"] is not None]

    def link_project_source(self, entry_id: str, reference: str, label: str) -> str:
        """Attach a saved file or link to an entry. The file itself is never copied or changed."""
        from ..source_passages import check_reference

        reference = check_reference(self.root, reference)
        label = _text(label, "source label", limit=120)
        self._one("SELECT id FROM entries WHERE id = ?", [entry_id], "entry")
        with self.transaction():
            row = self.conn.execute(
                "SELECT id FROM evidence_notes WHERE source_path = ? AND title = ?", (reference, label)
            ).fetchone()
            note_id = str(row["id"]) if row else self.add_evidence(label, "", reference)
            self.link_evidence(note_id, "entry", entry_id)
        return note_id

    def unlink_project_source(self, entry_id: str, note_id: str) -> None:
        """Detach a source from the entry. The file and any passages cited from it stay."""
        self.link_evidence(note_id, "entry", entry_id, linked=False)

    # ---------- resumes and versions ----------

    def create_resume(
        self,
        name: str,
        *,
        header: dict[str, Any],
        skills: list[dict[str, str]] | None = None,
        template: str = "jake",
        day: date | None = None,
        copy_from: str | None = None,
    ) -> tuple[str, str]:
        """Create a resume with a blank or copied first version. A name that's taken gets a number."""
        resume_name = _text(name, "resume name", limit=120)
        if template not in TEMPLATES:
            raise StudioError(f"template must be one of {', '.join(TEMPLATES)}")
        header = _header(header)
        skill_rows = _skills(skills or [])
        resume_id, version_id = _id("res"), _id("ver")
        now = utc_now()
        first = version_name(day)
        with self.transaction() as c:
            taken = {row["name"] for row in c.execute("SELECT name FROM resumes")}
            free = resume_name
            for number in count(2):
                if free not in taken:
                    break
                free = f"{resume_name[:110]} {number}"
            c.execute(
                "INSERT INTO resumes (id, name, posting_text, created_at, updated_at) VALUES (?,?,'',?,?)",
                (resume_id, free, now, now),
            )
            if copy_from:
                self._copy_version(copy_from, version_id, resume_id, first, now)
            else:
                c.execute(
                    "INSERT INTO versions (id, resume_id, name, template, settings, header, skills,"
                    " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                    (
                        version_id,
                        resume_id,
                        first,
                        template,
                        json.dumps(settings_with_defaults()),
                        json.dumps(header),
                        json.dumps(skill_rows),
                        now,
                        now,
                    ),
                )
        return resume_id, version_id

    def resumes(self) -> list[dict[str, Any]]:
        result = []
        for row in self.conn.execute("SELECT * FROM resumes ORDER BY updated_at DESC"):
            resume = {**dict(row), "archived": bool(row["archived"])}
            resume["versions"] = [
                {**dict(v), "pinned": bool(v["pinned"])}
                for v in self.conn.execute(
                    "SELECT id, name, template, created_at, updated_at, pinned FROM versions"
                    " WHERE resume_id = ? ORDER BY created_at DESC, name DESC",
                    (resume["id"],),
                )
            ]
            result.append(resume)
        return result

    def rename(self, resume_id: str, name: str) -> None:
        name = _text(name, "resume name", limit=120)
        self._one("SELECT id FROM resumes WHERE id = ?", [resume_id], "resume")
        with self.transaction() as c:
            taken = c.execute(
                "SELECT 1 FROM resumes WHERE name = ? AND id <> ?", (name, resume_id)
            ).fetchone()
            if taken:
                raise StudioError(f"You already have a résumé named {name}.")
            c.execute(
                "UPDATE resumes SET name = ?, updated_at = ? WHERE id = ?", (name, utc_now(), resume_id)
            )

    def set_archived(self, resume_id: str, archived: bool) -> None:
        """Hide a resume from the list, or show it again. Applications that use it are unaffected."""
        with self.transaction() as c:
            if c.execute("UPDATE resumes SET archived = ? WHERE id = ?", (archived, resume_id)).rowcount == 0:
                raise StudioError("resume not found")

    def set_resume_source(self, resume_id: str, stored_path: str, file_name: str) -> None:
        """Link a resume to the preserved file it was imported from."""
        with self.transaction() as c:
            if (
                c.execute(
                    "UPDATE resumes SET source_path = ?, source_name = ? WHERE id = ?",
                    (stored_path, file_name, resume_id),
                ).rowcount
                == 0
            ):
                raise StudioError("resume not found")

    def resume_source(self, resume_id: str) -> tuple[Path, str]:
        """The preserved original of an imported resume, and the name it was imported under."""
        row = self._one("SELECT source_path, source_name FROM resumes WHERE id = ?", [resume_id], "resume")
        if not row["source_path"]:
            raise StudioError("This resume wasn't imported from a file.")
        path = secure_workspace_path(
            self.root, self.root, self.root / row["source_path"], "original resume file"
        )
        if not path.is_file():
            raise StudioError(f"The original file is missing from {row['source_path']}.")
        return path, str(row["source_name"])

    def set_pinned(self, version_id: str, pinned: bool) -> None:
        """Mark this version as a starting point without changing its content timestamp."""
        with self.transaction() as c:
            if c.execute("UPDATE versions SET pinned = ? WHERE id = ?", (pinned, version_id)).rowcount == 0:
                raise StudioError("version not found")

    def rename_version(self, version_id: str, name: str) -> None:
        """Rename a version without changing its content timestamp."""
        name = _text(name, "version name", limit=120)
        resume_id = self._one("SELECT resume_id FROM versions WHERE id = ?", [version_id], "version")[0]
        with self.transaction() as c:
            taken = c.execute(
                "SELECT 1 FROM versions WHERE resume_id = ? AND name = ? AND id <> ?",
                (resume_id, name, version_id),
            ).fetchone()
            if taken:
                raise StudioError(f"this resume already has a version named {name}")
            c.execute("UPDATE versions SET name = ? WHERE id = ?", (name, version_id))

    def new_version(self, version_id: str, *, day: date | None = None, purpose: str = "") -> str:
        """Copy a version (order, visibility, overrides, settings), named for its purpose or today."""
        new_id = _id("ver")
        with self.transaction() as c:
            resume_id = self._one("SELECT resume_id FROM versions WHERE id = ?", [version_id], "version")[0]
            taken = [
                row[0] for row in c.execute("SELECT name FROM versions WHERE resume_id = ?", (resume_id,))
            ]
            self._copy_version(version_id, new_id, resume_id, version_name(day, taken, purpose), utc_now())
        return new_id

    def _copy_version(self, source_id: str, target_id: str, resume_id: str, name: str, now: str) -> None:
        """Copy version content inside the caller's write transaction."""
        copied = self.conn.execute(
            "INSERT INTO versions (id, resume_id, name, template, settings, header, skills, created_at,"
            " updated_at) SELECT ?, ?, ?, template, settings, header, skills, ?, ? FROM versions"
            " WHERE id = ?",
            (target_id, resume_id, name, now, now, source_id),
        )
        if copied.rowcount == 0:
            raise StudioError("version not found")
        sections = self.conn.execute(
            "SELECT * FROM version_sections WHERE version_id = ? ORDER BY position", (source_id,)
        ).fetchall()
        for section in sections:
            section_id = _id("sec")
            self.conn.execute(
                "INSERT INTO version_sections VALUES (?,?,?,?,?,?)",
                (
                    section_id,
                    target_id,
                    section["title"],
                    section["kind"],
                    section["position"],
                    section["hidden"],
                ),
            )
            self.conn.execute(
                "INSERT INTO version_entries SELECT ?, entry_id, position, hidden, overrides"
                " FROM version_entries"
                " WHERE section_id = ?",
                (section_id, section["id"]),
            )
        self.conn.execute(
            "INSERT INTO version_bullets SELECT ?, bullet_id, position, hidden, variant_id,"
            " override_text, raw_typst, citations, wording_lock FROM version_bullets WHERE version_id = ?",
            (target_id, source_id),
        )

    def delete_version(self, version_id: str) -> None:
        row = self._one("SELECT resume_id FROM versions WHERE id = ?", [version_id], "version")
        count = self.conn.execute("SELECT COUNT(*) FROM versions WHERE resume_id = ?", (row[0],)).fetchone()[
            0
        ]
        if count <= 1:
            raise StudioError("This is the résumé's only version. Delete the résumé instead.")
        with self.transaction() as c:
            c.execute("DELETE FROM versions WHERE id = ?", (version_id,))

    def delete_resume(self, resume_id: str) -> None:
        """Delete a résumé with its versions. Its projects and bullets stay in the library."""
        self._one("SELECT id FROM resumes WHERE id = ?", [resume_id], "resume")
        with self.transaction() as c:
            c.execute("DELETE FROM resumes WHERE id = ?", (resume_id,))

    def add_section(self, version_id: str, title: str, kind: str) -> str:
        self._one("SELECT id FROM versions WHERE id = ?", [version_id], "version")
        if kind not in ENTRY_KINDS:
            raise StudioError(f"section kind must be one of {', '.join(ENTRY_KINDS)}")
        title = _text(title, "section title", limit=80)
        position = self.conn.execute(
            "SELECT COUNT(*) FROM version_sections WHERE version_id = ?", (version_id,)
        ).fetchone()[0]
        section_id = _id("sec")
        with self.transaction() as c:
            c.execute(
                "INSERT INTO version_sections VALUES (?,?,?,?,?,?)",
                (section_id, version_id, title, kind, position, 0),
            )
            self._touch(version_id)
        return section_id

    def add_entry_to_section(self, section_id: str, entry_id: str, *, with_bullets: bool = True) -> None:
        section = self._one("SELECT * FROM version_sections WHERE id = ?", [section_id], "section")
        self._one("SELECT id FROM entries WHERE id = ?", [entry_id], "entry")
        version_id = section["version_id"]
        if self.conn.execute(
            "SELECT 1 FROM version_entries e JOIN version_sections s ON s.id = e.section_id"
            " WHERE s.version_id = ? AND e.entry_id = ?",
            (version_id, entry_id),
        ).fetchone():
            raise StudioError("that entry is already in this version")
        position = self.conn.execute(
            "SELECT COUNT(*) FROM version_entries WHERE section_id = ?", (section_id,)
        ).fetchone()[0]
        with self.transaction() as c:
            c.execute(
                "INSERT INTO version_entries (section_id, entry_id, position) VALUES (?,?,?)",
                (section_id, entry_id, position),
            )
            if with_bullets:
                for i, bullet in enumerate(
                    c.execute(
                        "SELECT id FROM bullets WHERE entry_id = ? AND NOT studio_only"
                        " ORDER BY created_at, id",
                        (entry_id,),
                    ).fetchall()
                ):
                    c.execute(
                        "INSERT OR IGNORE INTO version_bullets (version_id, bullet_id, position)"
                        " VALUES (?,?,?)",
                        (version_id, bullet["id"], i),
                    )
            self._touch(version_id)

    def add_bullet(self, version_id: str, entry_id: str, text: str, *, studio_only: bool = False) -> str:
        """A new library bullet under the entry, shown at the end of the entry in this version."""
        self._require_entry_in_version(version_id, entry_id)
        bullet_id = self.create_bullet(entry_id, text, studio_only=studio_only)
        position = len(self._bullet_ids(version_id, entry_id))
        with self.transaction() as c:
            c.execute(
                "INSERT INTO version_bullets (version_id, bullet_id, position) VALUES (?,?,?)",
                (version_id, bullet_id, position),
            )
            self._touch(version_id)
        return bullet_id

    def include_bullet(self, version_id: str, bullet_id: str) -> None:
        """Show an existing library bullet (of an entry already in the version) at the end of its entry."""
        bullet = self._one("SELECT entry_id FROM bullets WHERE id = ?", [bullet_id], "bullet")
        self._require_entry_in_version(version_id, bullet["entry_id"])
        position = len(self._bullet_ids(version_id, bullet["entry_id"]))
        with self.transaction() as c:
            c.execute(
                "INSERT OR IGNORE INTO version_bullets (version_id, bullet_id, position) VALUES (?,?,?)",
                (version_id, bullet_id, position),
            )
            self._touch(version_id)

    def remove_bullet(self, version_id: str, bullet_id: str) -> None:
        """Take a bullet out of this version; it stays in the library."""
        entry_id = self._version_bullet(version_id, bullet_id)["entry_id"]
        with self.transaction() as c:
            c.execute(
                "DELETE FROM version_bullets WHERE version_id = ? AND bullet_id = ?", (version_id, bullet_id)
            )
            self._renumber_bullets(version_id, entry_id)
            self._touch(version_id)

    def take_entry_out(self, version_id: str, entry_id: str) -> None:
        """Take an entry and its bullets out of this version; both stay in the library."""
        row = self._one(
            "SELECT ve.section_id FROM version_entries ve JOIN version_sections s ON s.id = ve.section_id"
            " WHERE s.version_id = ? AND ve.entry_id = ?",
            [version_id, entry_id],
            "entry in this version",
        )
        with self.transaction() as c:
            c.execute(
                "DELETE FROM version_bullets WHERE version_id = ? AND bullet_id IN"
                " (SELECT id FROM bullets WHERE entry_id = ?)",
                (version_id, entry_id),
            )
            c.execute(
                "DELETE FROM version_entries WHERE section_id = ? AND entry_id = ?",
                (row["section_id"], entry_id),
            )
            for position, (other,) in enumerate(
                c.execute(
                    "SELECT entry_id FROM version_entries WHERE section_id = ? ORDER BY position",
                    (row["section_id"],),
                ).fetchall()
            ):
                c.execute(
                    "UPDATE version_entries SET position = ? WHERE section_id = ? AND entry_id = ?",
                    (position, row["section_id"], other),
                )
            self._touch(version_id)

    def remove_empty_section(self, version_id: str, section_id: str) -> bool:
        """Delete a section of this version if it holds no entries; True when it was removed."""
        with self.transaction() as c:
            if c.execute("SELECT 1 FROM version_entries WHERE section_id = ?", (section_id,)).fetchone():
                return False
            if not c.execute(
                "DELETE FROM version_sections WHERE id = ? AND version_id = ?", (section_id, version_id)
            ).rowcount:
                return False
            for position, (other,) in enumerate(
                c.execute(
                    "SELECT id FROM version_sections WHERE version_id = ? ORDER BY position", (version_id,)
                ).fetchall()
            ):
                c.execute("UPDATE version_sections SET position = ? WHERE id = ?", (position, other))
            self._touch(version_id)
        return True

    def edit_bullet(self, version_id: str, bullet_id: str, text: str) -> None:
        """Change the bullet's wording in this version only."""
        text = _text(text, "bullet")
        row = self._version_bullet(version_id, bullet_id)
        override = None if text == row["library_text"] else text
        with self.transaction() as c:
            c.execute(
                "UPDATE version_bullets SET override_text = ?, variant_id = NULL,"
                " raw_typst = NULL, wording_lock = 0"
                " WHERE version_id = ? AND bullet_id = ?",
                (override, version_id, bullet_id),
            )
            self._touch(version_id)

    def save_bullet_to_library(self, version_id: str, bullet_id: str) -> None:
        """Make this version's wording the library wording, for every resume that uses it."""
        row = self._version_bullet(version_id, bullet_id)
        text = self._effective_text(row)
        now = utc_now()
        with self.transaction() as c:
            c.execute("UPDATE bullets SET text = ?, updated_at = ? WHERE id = ?", (text, now, bullet_id))
            c.execute(
                "UPDATE version_bullets SET override_text = NULL, variant_id = NULL"
                " WHERE version_id = ? AND bullet_id = ?",
                (version_id, bullet_id),
            )
            c.execute(
                "UPDATE versions SET updated_at = ? WHERE id = ? OR id IN ("
                "SELECT version_id FROM version_bullets"
                " WHERE bullet_id = ? AND override_text IS NULL AND variant_id IS NULL)",
                (now, version_id, bullet_id),
            )

    def choose_variant(self, version_id: str, bullet_id: str, variant_id: str | None) -> None:
        self._version_bullet(version_id, bullet_id)
        if variant_id is not None:
            self._one(
                "SELECT id FROM bullet_variants WHERE id = ? AND bullet_id = ?",
                [variant_id, bullet_id],
                "variant",
            )
        with self.transaction() as c:
            c.execute(
                "UPDATE version_bullets SET variant_id = ?, override_text = NULL, raw_typst = NULL,"
                " wording_lock = 0"
                " WHERE version_id = ? AND bullet_id = ?",
                (variant_id, version_id, bullet_id),
            )
            self._touch(version_id)

    def set_raw(self, version_id: str, bullet_id: str, raw: str | None) -> None:
        """Advanced: replace this bullet with Typst markup, inserted as written."""
        self._version_bullet(version_id, bullet_id)
        value = None if raw in (None, "") else _text(raw, "raw Typst")
        with self.transaction() as c:
            c.execute(
                "UPDATE version_bullets SET raw_typst = ? WHERE version_id = ? AND bullet_id = ?",
                (value, version_id, bullet_id),
            )
            self._touch(version_id)

    def set_hidden(self, version_id: str, kind: Kind, target_id: str, hidden: bool) -> None:
        flag = 1 if hidden else 0
        with self.transaction() as c:
            if kind == "section":
                cur = c.execute(
                    "UPDATE version_sections SET hidden = ? WHERE id = ? AND version_id = ?",
                    (flag, target_id, version_id),
                )
            elif kind == "entry":
                cur = c.execute(
                    "UPDATE version_entries SET hidden = ? WHERE entry_id = ? AND section_id IN"
                    " (SELECT id FROM version_sections WHERE version_id = ?)",
                    (flag, target_id, version_id),
                )
            elif kind == "bullet":
                cur = c.execute(
                    "UPDATE version_bullets SET hidden = ? WHERE version_id = ? AND bullet_id = ?",
                    (flag, version_id, target_id),
                )
            else:
                raise StudioError("kind must be section, entry or bullet")
            if cur.rowcount == 0:
                raise StudioError(f"{kind} not found in this version")
            self._touch(version_id)

    def move(self, version_id: str, kind: Kind, target_id: str, position: int) -> None:
        """Move an item to `position` (0 = first) among its siblings."""
        if kind == "section":
            siblings = [
                r[0]
                for r in self.conn.execute(
                    "SELECT id FROM version_sections WHERE version_id = ? ORDER BY position", (version_id,)
                )
            ]
        elif kind == "entry":
            section = self.conn.execute(
                "SELECT e.section_id FROM version_entries e JOIN version_sections s ON s.id = e.section_id"
                " WHERE s.version_id = ? AND e.entry_id = ?",
                (version_id, target_id),
            ).fetchone()
            if section is None:
                raise StudioError("entry not found in this version")
            siblings = [
                r[0]
                for r in self.conn.execute(
                    "SELECT entry_id FROM version_entries WHERE section_id = ? ORDER BY position",
                    (section[0],),
                )
            ]
        elif kind == "bullet":
            entry_id = self._version_bullet(version_id, target_id)["entry_id"]
            siblings = self._bullet_ids(version_id, entry_id)
        else:
            raise StudioError("kind must be section, entry or bullet")
        if target_id not in siblings:
            raise StudioError(f"{kind} not found in this version")
        siblings.remove(target_id)
        siblings.insert(max(0, min(position, len(siblings))), target_id)
        with self.transaction() as c:
            for i, item in enumerate(siblings):
                if kind == "section":
                    c.execute("UPDATE version_sections SET position = ? WHERE id = ?", (i, item))
                elif kind == "entry":
                    c.execute(
                        "UPDATE version_entries SET position = ? WHERE entry_id = ? AND section_id = ?",
                        (i, item, section[0]),
                    )
                else:
                    c.execute(
                        "UPDATE version_bullets SET position = ? WHERE version_id = ? AND bullet_id = ?",
                        (i, version_id, item),
                    )
            self._touch(version_id)

    def set_template(self, version_id: str, template: str) -> None:
        if template not in TEMPLATES:
            raise StudioError(f"template must be one of {', '.join(TEMPLATES)}")
        self._update_version(version_id, template=template)

    def set_settings(self, version_id: str, settings: dict[str, Any]) -> None:
        current = json.loads(
            self._one("SELECT settings FROM versions WHERE id = ?", [version_id], "version")[0]
        )
        self._update_version(version_id, settings=json.dumps(settings_with_defaults({**current, **settings})))

    def set_header(self, version_id: str, header: dict[str, Any]) -> None:
        self._update_version(version_id, header=json.dumps(_header(header)))

    def set_skills(self, version_id: str, skills: list[dict[str, str]]) -> None:
        self._update_version(version_id, skills=json.dumps(_skills(skills)))

    def set_posting(self, resume_id: str, text: str) -> None:
        text = _text(text, "posting", allow_empty=True, limit=50_000, multiline=True)
        self._one("SELECT id FROM resumes WHERE id = ?", [resume_id], "resume")
        with self.transaction() as c:
            c.execute(
                "UPDATE resumes SET posting_text = ?, updated_at = ? WHERE id = ?",
                (text, utc_now(), resume_id),
            )

    def _update_version(self, version_id: str, **columns: str) -> None:
        self._one("SELECT id FROM versions WHERE id = ?", [version_id], "version")
        assignments = ", ".join(f"{name} = ?" for name in columns)  # names are fixed by the callers above
        with self.transaction() as c:
            c.execute(
                f"UPDATE versions SET {assignments}, updated_at = ? WHERE id = ?",
                (*columns.values(), utc_now(), version_id),
            )

    # ---------- reading a version ----------

    def _version_bullet(self, version_id: str, bullet_id: str) -> sqlite3.Row:
        return self._one(
            "SELECT vb.*, b.entry_id, b.text AS library_text, v.text AS variant_text"
            " FROM version_bullets vb JOIN bullets b ON b.id = vb.bullet_id"
            " LEFT JOIN bullet_variants v ON v.id = vb.variant_id"
            " WHERE vb.version_id = ? AND vb.bullet_id = ?",
            [version_id, bullet_id],
            "bullet in this version",
        )

    @staticmethod
    def _effective_text(row: sqlite3.Row) -> str:
        return str(row["override_text"] or row["variant_text"] or row["library_text"])

    def _bullet_ids(self, version_id: str, entry_id: str) -> list[str]:
        return [
            r[0]
            for r in self.conn.execute(
                "SELECT vb.bullet_id FROM version_bullets vb JOIN bullets b ON b.id = vb.bullet_id"
                " WHERE vb.version_id = ? AND b.entry_id = ? ORDER BY vb.position, vb.bullet_id",
                (version_id, entry_id),
            )
        ]

    def _renumber_bullets(self, version_id: str, entry_id: str) -> None:
        for i, bullet_id in enumerate(self._bullet_ids(version_id, entry_id)):
            self.conn.execute(
                "UPDATE version_bullets SET position = ? WHERE version_id = ? AND bullet_id = ?",
                (i, version_id, bullet_id),
            )

    def _require_entry_in_version(self, version_id: str, entry_id: str) -> None:
        self._one(
            "SELECT 1 FROM version_entries e JOIN version_sections s ON s.id = e.section_id"
            " WHERE s.version_id = ? AND e.entry_id = ?",
            [version_id, entry_id],
            "entry in this version",
        )

    def rename_section(self, version_id: str, section_id: str, title: str) -> None:
        title = _text(title, "section title", limit=80)
        with self.transaction() as c:
            c.execute(
                "UPDATE version_sections SET title = ? WHERE id = ? AND version_id = ?",
                (title, section_id, version_id),
            )
            self._touch(version_id)

    def section_entries(self, version_id: str, section_id: str) -> list[dict[str, str]]:
        return [
            {"id": row[0]}
            for row in self.conn.execute(
                "SELECT ve.entry_id FROM version_entries ve JOIN version_sections s ON s.id = ve.section_id"
                " WHERE s.id = ? AND s.version_id = ? ORDER BY ve.position",
                (section_id, version_id),
            )
        ]

    def order_tailored_bullets(self, version_id: str, entry_id: str, selected: list[str]) -> None:
        for bullet_id in self._bullet_ids(version_id, entry_id):
            self.set_hidden(version_id, "bullet", bullet_id, bullet_id not in selected)
        for position, bullet_id in enumerate(selected):
            self.move(version_id, "bullet", bullet_id, position)

    def set_wording_lock(self, version_id: str, bullet_id: str, locked: bool) -> None:
        with self.transaction() as c:
            c.execute(
                "UPDATE version_bullets SET wording_lock = ? WHERE version_id = ? AND bullet_id = ?",
                (locked, version_id, bullet_id),
            )
            self._touch(version_id)

    def update_version_entry(self, version_id: str, entry_id: str, **fields: Any) -> None:
        with self.transaction() as c:
            row = self._one(
                "SELECT ve.section_id, ve.overrides FROM version_entries ve JOIN version_sections s"
                " ON s.id = ve.section_id WHERE s.version_id = ? AND ve.entry_id = ?",
                [version_id, entry_id],
                "entry",
            )
            if row["overrides"] is None:
                self.update_entry(entry_id, **fields)
                return
            overrides = {**json.loads(row["overrides"]), **self._entry_values(fields)}
            c.execute(
                "UPDATE version_entries SET overrides = ? WHERE section_id = ? AND entry_id = ?",
                (json.dumps(overrides), row["section_id"], entry_id),
            )
            self._touch(version_id)

    def set_entry_overrides(self, version_id: str, entry_id: str, fields: dict[str, Any]) -> None:
        """Change an entry's fields in this version only; the library and other versions keep theirs."""
        values = self._entry_values(fields)
        with self.transaction() as c:
            row = self._one(
                "SELECT ve.section_id, ve.overrides, e.* FROM version_entries ve JOIN version_sections s"
                " ON s.id = ve.section_id JOIN entries e ON e.id = ve.entry_id"
                " WHERE s.version_id = ? AND ve.entry_id = ?",
                [version_id, entry_id],
                "entry in this version",
            )
            merged = {**json.loads(row["overrides"] or "{}"), **values}
            kept = {key: value for key, value in merged.items() if (value or "") != (row[key] or "")}
            # A tailored entry keeps its own (possibly empty) overrides, so later edits stay in it.
            stored = json.dumps(kept) if kept or row["overrides"] is not None else None
            c.execute(
                "UPDATE version_entries SET overrides = ? WHERE section_id = ? AND entry_id = ?",
                (stored, row["section_id"], entry_id),
            )
            self._touch(version_id)

    def delete_unused(self, kind: Literal["entry", "bullet"], target_id: str) -> bool:
        """Delete a library entry or bullet that no version uses; True when it was deleted."""
        if kind == "entry":
            used = (
                "SELECT 1 FROM version_entries WHERE entry_id = ? UNION ALL SELECT 1 FROM version_bullets vb"
                " JOIN bullets b ON b.id = vb.bullet_id WHERE b.entry_id = ?"
            )
            params, table = [target_id, target_id], "entries"
        else:
            used, params, table = "SELECT 1 FROM version_bullets WHERE bullet_id = ?", [target_id], "bullets"
        with self.transaction() as c:
            if c.execute(used, params).fetchone():
                return False
            return bool(c.execute(f"DELETE FROM {table} WHERE id = ?", (target_id,)).rowcount)

    def place_tailored_entry(
        self, version_id: str, section_id: str, entry_id: str, fields: dict[str, Any]
    ) -> None:
        self._one(
            "SELECT id FROM version_sections WHERE id = ? AND version_id = ?",
            [section_id, version_id],
            "section",
        )
        values = self._entry_values(fields)
        with self.transaction() as c:
            row = c.execute(
                "SELECT ve.section_id, ve.overrides FROM version_entries ve JOIN version_sections s"
                " ON s.id = ve.section_id WHERE s.version_id = ? AND ve.entry_id = ?",
                (version_id, entry_id),
            ).fetchone()
            if row is None:
                self.add_entry_to_section(section_id, entry_id, with_bullets=False)
                old_section, old_fields = section_id, {}
            else:
                old_section, old_fields = row["section_id"], json.loads(row["overrides"] or "{}")
            c.execute(
                "UPDATE version_entries SET section_id = ?, hidden = 0, overrides = ?"
                " WHERE section_id = ? AND entry_id = ?",
                (section_id, json.dumps({**old_fields, **values}), old_section, entry_id),
            )
            self._touch(version_id)

    def set_tailored_citations(self, version_id: str, bullet_id: str, citations: list[str]) -> None:
        with self.transaction() as c:
            c.execute(
                "UPDATE version_bullets SET citations = ? WHERE version_id = ? AND bullet_id = ?",
                (json.dumps(citations), version_id, bullet_id),
            )
            self._touch(version_id)

    def _bullet_evidence(self, bullet: sqlite3.Row) -> list[dict[str, Any]]:
        notes = {note["id"]: note for note in self._linked_evidence("bullet", bullet["bullet_id"])}
        for identifier in json.loads(bullet["citations"]):
            row = self.conn.execute("SELECT * FROM evidence_notes WHERE id = ?", (identifier,)).fetchone()
            if row is not None:
                notes.setdefault(identifier, dict(row))
        return list(notes.values())

    def version(self, version_id: str) -> dict[str, Any]:
        """Everything the editor shows for one version, including hidden items."""
        row = self._one(
            "SELECT v.*, r.name AS resume_name, r.archived, r.posting_text, r.source_name FROM versions v"
            " JOIN resumes r ON r.id = v.resume_id WHERE v.id = ?",
            [version_id],
            "version",
        )
        result: dict[str, Any] = {
            "id": row["id"],
            "resume_id": row["resume_id"],
            "resume_name": row["resume_name"],
            "archived": bool(row["archived"]),
            "posting_text": row["posting_text"],
            "source_name": row["source_name"],
            "name": row["name"],
            "pinned": bool(row["pinned"]),
            "template": row["template"],
            "settings": json.loads(row["settings"]),
            "header": json.loads(row["header"]),
            "skills": json.loads(row["skills"]),
            "date": dated[1] if (dated := DATED_NAME.match(row["name"])) else row["created_at"][:10],
            "updated_at": row["updated_at"],
            "sections": [],
        }
        for section in self.conn.execute(
            "SELECT * FROM version_sections WHERE version_id = ? ORDER BY position", (version_id,)
        ).fetchall():
            entries = []
            for entry in self.conn.execute(
                "SELECT e.*, ve.hidden, ve.overrides FROM version_entries ve"
                " JOIN entries e ON e.id = ve.entry_id"
                " WHERE ve.section_id = ? ORDER BY ve.position",
                (section["id"],),
            ).fetchall():
                bullets = []
                for bullet in self.conn.execute(
                    "SELECT vb.*, b.entry_id, b.text AS library_text, v.text AS variant_text"
                    " FROM version_bullets vb JOIN bullets b ON b.id = vb.bullet_id"
                    " LEFT JOIN bullet_variants v ON v.id = vb.variant_id"
                    " WHERE vb.version_id = ? AND b.entry_id = ? ORDER BY vb.position, vb.bullet_id",
                    (version_id, entry["id"]),
                ).fetchall():
                    bullets.append(
                        {
                            "id": bullet["bullet_id"],
                            "text": self._effective_text(bullet),
                            "library_text": bullet["library_text"],
                            "override_text": bullet["override_text"],
                            "variant_id": bullet["variant_id"],
                            "raw_typst": bullet["raw_typst"],
                            **({"keep_wording": True} if bullet["wording_lock"] else {}),
                            "hidden": bool(bullet["hidden"]),
                            "variants": [
                                dict(v)
                                for v in self.conn.execute(
                                    "SELECT id, text, source, request_id FROM bullet_variants"
                                    " WHERE bullet_id = ? ORDER BY created_at, id",
                                    (bullet["bullet_id"],),
                                )
                            ],
                            "evidence": self._bullet_evidence(bullet),
                        }
                    )
                entries.append(
                    {
                        "id": entry["id"],
                        "kind": entry["kind"],
                        **{field: entry[field] for field in ENTRY_FIELDS},
                        **json.loads(entry["overrides"] or "{}"),
                        "contribution": entry["contribution"],
                        "hidden": bool(entry["hidden"]),
                        "evidence": self._linked_evidence("entry", entry["id"]),
                        "bullets": bullets,
                    }
                )
            result["sections"].append(
                {
                    "id": section["id"],
                    "title": section["title"],
                    "kind": section["kind"],
                    "hidden": bool(section["hidden"]),
                    "entries": entries,
                }
            )
        return result

    def render_data(self, version_id: str) -> dict[str, Any]:
        """What the template typesets: visible items only, in order."""
        version = self.version(version_id)
        sections = []
        for section in version["sections"]:
            if section["hidden"]:
                continue
            entries = []
            for entry in section["entries"]:
                if entry["hidden"]:
                    continue
                entries.append(
                    {
                        "id": entry["id"],
                        "kind": entry["kind"],
                        **{field: entry[field] or "" for field in ENTRY_FIELDS if field != "url"},
                        "url": entry["url"],
                        "bullets": [
                            {"id": b["id"], "text": b["text"], "raw": b["raw_typst"]}
                            for b in entry["bullets"]
                            if not b["hidden"]
                        ],
                    }
                )
            if entries:
                sections.append(
                    {
                        "id": section["id"],
                        "title": section["title"],
                        "kind": section["kind"],
                        "entries": entries,
                    }
                )
        return {
            "name": version["header"].get("name", ""),
            "contact": version["header"].get("contact", []),
            "date": version["date"],
            "settings": version["settings"],
            "sections": sections,
            "skills": version["skills"],
        }
