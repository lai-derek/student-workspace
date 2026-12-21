"""Local keyword search over everything readable in the workspace (SQLite FTS5).

The index is a rebuildable cache below `.student-workspace/cache/`, which backups
skip. Every search first updates it: new and edited files are read again and
missing files are dropped. Files do not need to be registered to be found.
"""

from __future__ import annotations

import hashlib
import logging
import re
import sqlite3
import time
import zipfile
from collections.abc import Iterator
from contextlib import closing, suppress
from html import unescape
from io import BytesIO
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from .context import all_records, frontmatter, is_superseded, match_records, walk_files, words
from .sources import read_source_manifest
from .state import WorkspaceStateError, require_workspace, state_file

INDEX_VERSION = 3
TEXT_SUFFIXES = frozenset(
    (".md", ".markdown", ".txt", ".rst", ".org", ".yaml", ".yml", ".json", ".csv", ".tsv")
    + (".tex", ".typ", ".html", ".htm", ".ics", ".eml")
)
DOCUMENT_SUFFIXES = frozenset({".pdf", ".docx"})
MAX_TEXT_BYTES = 2_000_000
MAX_DOCUMENT_BYTES = 25_000_000
MAX_TEXT_CHARS = 2_000_000
CHUNK_CHARS = 1500
# Caches and backups at any depth.
SKIPPED_FOLDERS = frozenset(
    {"node_modules", "__pycache__", "backup", "backups", "cache", "caches", "tmp", "temp", "site-packages"}
)
HISTORICAL_FOLDERS = frozenset({"archive", "archived", "history", "old", "superseded"})
GENERATED_FILES = frozenset({"WORKSPACE.md", "AGENTS.md", "CLAUDE.md"})
STATUS_ORDER = ("current-record", "registered-source", "note", "historical-note")
_STOPWORDS = frozenset(  # too common to help a query
    words(
        "a about an and any are as at be but by can could did do does for from had has have how i if in is "
        "it its me my of on or our should so that the their them then there this to was we were what when "
        "where which who why will with would you your"
    )
)
_WORD_NAMESPACE = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_SCHEMA = (
    "DROP TABLE IF EXISTS passages",
    "DROP TABLE IF EXISTS files",
    "CREATE TABLE files (id INTEGER PRIMARY KEY, path TEXT NOT NULL UNIQUE, size INTEGER NOT NULL,"
    " mtime INTEGER NOT NULL, sha256 TEXT NOT NULL, title TEXT NOT NULL, superseded INTEGER NOT NULL,"
    " skipped TEXT)",
    "CREATE VIRTUAL TABLE passages USING fts5(title, heading, body, file_id UNINDEXED, line UNINDEXED,"
    " tokenize='porter unicode61')",
    "INSERT INTO passages(passages, rank) VALUES ('secure-delete', 1)",
)


def index_path(root: Path) -> Path:
    return state_file(root, "cache", "search.sqlite3", create=True)


def _word_part(archive: zipfile.ZipFile, name: str) -> ElementTree.Element:
    info = archive.getinfo(name)
    if info.file_size > MAX_DOCUMENT_BYTES:
        raise ValueError("the document is too large")
    content = archive.read(info)
    if b"<!DOCTYPE" in content or b"<!ENTITY" in content:
        raise ValueError("the document declares XML entities")
    return ElementTree.fromstring(content)


def _docx_text(path: Path | BytesIO) -> str:
    with zipfile.ZipFile(path) as archive:
        paragraphs = _word_part(archive, "word/document.xml").iter(f"{_WORD_NAMESPACE}p")
        return "\n".join(
            "".join(node.text or "" for node in p.iter(f"{_WORD_NAMESPACE}t")) for p in paragraphs
        )


def _word_line(paragraph: ElementTree.Element) -> str:
    """One paragraph with its tabs and line breaks, and "• " when Word numbers or bullets it."""
    parts: list[str] = []

    def walk(element: ElementTree.Element, in_run: bool) -> None:
        for child in element:
            tag = child.tag.rpartition("}")[2]
            # A nested paragraph (a text box) is its own line; Fallback repeats the Choice before it.
            if tag in {"p", "pPr", "rPr", "Fallback"}:
                continue
            if tag == "t":
                parts.append(child.text or "")
            elif tag == "tab" and in_run:
                parts.append("\t")
            elif tag in {"br", "cr"} and in_run:
                parts.append("\n")
            elif tag == "noBreakHyphen":
                parts.append("-")
            walk(child, tag == "r")

    walk(paragraph, False)
    text = "".join(parts)
    properties = paragraph.find(f"{_WORD_NAMESPACE}pPr")
    if properties is None or not text.strip():
        return text
    style = properties.find(f"{_WORD_NAMESPACE}pStyle")
    name = "" if style is None else style.get(f"{_WORD_NAMESPACE}val", "")
    listed = properties.find(f"{_WORD_NAMESPACE}numPr") is not None or name.startswith("List")
    return "• " + text if listed and not name.startswith(("Heading", "Title")) else text


def docx_layout_text(path: Path | BytesIO) -> str:
    """A Word document's lines as laid out: page headers first, then the body.

    For importing a résumé, where bullets, tab-aligned dates and a name in the page header matter.
    """
    lines: list[str] = []
    with zipfile.ZipFile(path) as archive:
        headers = sorted(n for n in archive.namelist() if re.fullmatch(r"word/header\d*\.xml", n))
        seen: set[str] = set()
        for name in (*headers, "word/document.xml"):
            root = _word_part(archive, name)
            for parent in root.iter():
                for child in [c for c in parent if c.tag.rpartition("}")[2] == "Fallback"]:
                    parent.remove(child)
            part = [line for p in root.iter(f"{_WORD_NAMESPACE}p") if (line := _word_line(p)).strip()]
            # First-page and default headers often hold the same text.
            if name == "word/document.xml" or "\n".join(part) not in seen:
                seen.add("\n".join(part))
                lines += part
    return "\n".join(lines)


def _pdf_text(path: Path | BytesIO) -> str:
    from pypdf import PdfReader

    # Its warnings about fonts and structure mean nothing to someone searching.
    logging.getLogger("pypdf").setLevel(logging.CRITICAL)
    with PdfReader(path) as reader:
        return "\n".join(page.extract_text() or "" for page in reader.pages)


def _html_text(text: str) -> str:
    # Keep line breaks so line numbers stay right.
    def blank(match: re.Match[str]) -> str:
        return " " + "\n" * match[0].count("\n")

    text = re.sub(r"<(script|style)\b.*?</\1\s*>", blank, text, flags=re.S | re.I)
    return unescape(re.sub(r"<[^>]*>", blank, text))


def read_text(path: Path, *, content: bytes | None = None) -> str:
    suffix = path.suffix.casefold()
    document = BytesIO(content) if content is not None else path
    if suffix == ".pdf":
        text = _pdf_text(document)
    elif suffix == ".docx":
        text = _docx_text(document)
    else:
        raw = content if content is not None else path.read_bytes()
        encoding = "utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
        text = raw.decode(encoding, errors="replace")
        if suffix in {".html", ".htm"}:
            text = _html_text(text)
    return text.replace("\x00", "")[:MAX_TEXT_CHARS]


def _chunks(text: str) -> Iterator[tuple[int, str, str]]:
    """Passages as (first line, nearest heading, text), split at headings and by length."""
    heading, start, size = "", 1, 0
    lines: list[str] = []
    for number, line in enumerate(text.splitlines(), 1):
        title = re.match(r"#{1,6}\s+(.+)", line)
        if lines and (title or size + len(line) > CHUNK_CHARS):
            yield start, heading, "\n".join(lines)
            lines, size = [], 0
        if title:
            heading = title[1].strip()
        if not lines:
            start = number
        # A single very long line (JSON, extracted text) still becomes bounded passages.
        while len(line) > CHUNK_CHARS:
            yield number, heading, line[:CHUNK_CHARS]
            line = line[CHUNK_CHARS:]
        lines.append(line)
        size += len(line) + 1
    if any(line.strip() for line in lines):
        yield start, heading, "\n".join(lines)


def _searchable(root: Path) -> Iterator[tuple[str, Path]]:
    for path in walk_files(root, SKIPPED_FOLDERS):
        relative = path.relative_to(root)
        if relative.as_posix() in GENERATED_FILES:
            continue
        # Earlier builds of generated files are backups of what `artifacts/` already shows.
        folders = [part.casefold() for part in relative.parts[:-1]]
        if folders[:1] == ["artifacts"] and "history" in folders:
            continue
        if path.suffix.casefold() in TEXT_SUFFIXES | DOCUMENT_SUFFIXES:
            yield relative.as_posix(), path


def _prepare(db: sqlite3.Connection) -> None:
    """Create missing or outdated tables; the caller holds the write lock, so this happens once."""
    if db.execute("PRAGMA user_version").fetchone()[0] != INDEX_VERSION:
        for statement in _SCHEMA:
            db.execute(statement)
        db.execute(f"PRAGMA user_version = {INDEX_VERSION}")
    db.execute("SELECT rowid FROM passages LIMIT 1").fetchone()


def _inspect_file(path: Path, size: int) -> tuple[str, str | None]:
    limit = MAX_DOCUMENT_BYTES if path.suffix.casefold() in DOCUMENT_SUFFIXES else MAX_TEXT_BYTES
    if size > limit:
        return "", f"larger than {limit // 1_000_000} MB"
    try:
        with path.open("rb") as handle:
            return hashlib.file_digest(handle, "sha256").hexdigest(), None
    except OSError as exc:
        return "", f"could not be read: {type(exc).__name__}"


def _add_file(
    db: sqlite3.Connection, relative: str, path: Path, size: int, mtime: int, digest: str, skipped: str | None
) -> None:
    text = ""
    if skipped is None:
        try:
            text = read_text(path)
            if path.suffix.casefold() == ".pdf" and not text.strip():
                skipped = "no searchable text in the PDF"
        except Exception as exc:  # PDF and Word parsers raise many types; one bad file must not stop search.
            skipped = f"could not be read: {type(exc).__name__}"
    fields = frontmatter(text[:8192])
    heading = re.search(r"^#\s+(.+)", text, re.M)
    declared = fields.get("title")
    title = declared if isinstance(declared, str) else heading[1].strip() if heading else path.stem
    cursor = db.execute(
        "INSERT INTO files (path, size, mtime, sha256, title, superseded, skipped)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (relative, size, mtime, digest, title, int(is_superseded(fields)), skipped),
    )
    # File names carry meaning ("visiting-enrollment-notes.md"), so they are searched with the title.
    name = " ".join([title, *words(relative.replace("_", " "))])
    db.executemany(
        "INSERT INTO passages (title, heading, body, file_id, line) VALUES (?, ?, ?, ?, ?)",
        [(name, head, body, cursor.lastrowid, line) for line, head, body in _chunks(text)],
    )


def _remove_file(db: sqlite3.Connection, file_id: int) -> None:
    db.execute("DELETE FROM passages WHERE file_id = ?", (file_id,))
    db.execute("DELETE FROM files WHERE id = ?", (file_id,))


def _update(db: sqlite3.Connection, root: Path) -> dict[str, int]:
    db.execute("BEGIN IMMEDIATE")
    _prepare(db)
    known = {
        row[1]: (row[0], row[2], row[3], row[4])
        for row in db.execute("SELECT id, path, size, mtime, sha256 FROM files")
    }
    read = 0
    for relative, path in _searchable(root):
        try:
            info = path.stat()
        except OSError:
            continue  # It disappeared while walking; what the index knew about it is dropped below.
        previous = known.pop(relative, None)
        digest, skipped = _inspect_file(path, info.st_size)
        if previous and previous[1:] == (info.st_size, info.st_mtime_ns, digest):
            continue
        if previous:
            _remove_file(db, previous[0])
        _add_file(db, relative, path, info.st_size, info.st_mtime_ns, digest, skipped)
        read += 1
    for previous in known.values():
        _remove_file(db, previous[0])
    db.commit()
    total, skipped = db.execute("SELECT count(*), count(skipped) FROM files").fetchone()
    return {"files": total, "read": read, "removed": len(known), "unreadable": skipped}


def open_index(
    root: Path, path: Path | None = None, *, refresh: bool = True
) -> tuple[sqlite3.Connection, dict[str, int]]:
    """An up-to-date index; a damaged one is rebuilt, since it holds nothing of its own.

    With `refresh=False` an existing index is read as it is (the search palette refreshes it at
    most every few seconds, never on every keystroke).
    """
    path = path or index_path(root)
    for last_try in (False, True):
        db = None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            db = sqlite3.connect(path, timeout=120)
            db.execute("PRAGMA secure_delete = ON")
            if 0 < db.execute("PRAGMA user_version").fetchone()[0] < INDEX_VERSION:
                # Clear free pages from earlier deletions before securely replacing the old tables.
                db.execute("VACUUM")
            if not refresh and db.execute("PRAGMA user_version").fetchone()[0] == INDEX_VERSION:
                total, skipped = db.execute("SELECT count(*), count(skipped) FROM files").fetchone()
                return db, {"files": total, "read": 0, "removed": 0, "unreadable": skipped}
            return db, _update(db, root)
        except sqlite3.DatabaseError as exc:
            if db is not None:
                db.close()
            # A busy database is not a damaged one.
            if last_try or "locked" in str(exc):
                raise WorkspaceStateError(f"the search index could not be updated: {exc}") from exc
            for suffix in ("", "-journal", "-wal", "-shm"):
                with suppress(FileNotFoundError):
                    path.with_name(path.name + suffix).unlink()
        except BaseException:
            if db is not None:
                db.close()
            raise
    raise AssertionError("unreachable")


def _terms(query: str) -> list[str]:
    asked = list(dict.fromkeys(words(query)))[:40]
    return [word for word in asked if word not in _STOPWORDS] or asked


def keyword_passages(db: sqlite3.Connection, query: str, limit: int = 200) -> list[sqlite3.Row]:
    """Passages with every word first, then passages with any of them or a related word, by BM25.

    Related words come from a small local thesaurus (`search_terms`), so "how much will it
    cost?" also finds a note about fees. Passages with all of the student's own words still
    come first.
    """
    from .search_terms import related

    terms = [f'"{word}"' for word in _terms(query)]
    if not terms:
        return []
    wider = [*terms, *(f'"{phrase}"' for phrase in related(" ".join(_terms(query))))]
    db.row_factory = sqlite3.Row
    rows: list[sqlite3.Row] = []
    seen: set[int] = set()
    for joined in dict.fromkeys((" AND ".join(terms), " OR ".join(wider))):
        for row in db.execute(
            "SELECT passages.rowid AS id, files.path, files.sha256, files.title, files.superseded,"
            " passages.line, passages.heading,"
            " snippet(passages, 2, '', '', ' … ', 40) AS excerpt"
            " FROM passages JOIN files ON files.id = passages.file_id WHERE passages MATCH ?"
            " ORDER BY bm25(passages, 4.0, 2.0, 1.0), files.path, passages.rowid LIMIT ?",
            (joined, limit),
        ):
            if row["id"] not in seen:
                seen.add(row["id"])
                rows.append(row)
    return rows


class StatusRules:
    """Says what a file can be relied on for: current record, registered source, or note."""

    def __init__(self, root: Path, found: dict[str, Any]) -> None:
        self.current = {"knowledge/PROFILE.md"} | {
            record["path"]
            for record in found["records"]
            if record["status"] not in {"superseded", "cancelled"}
        }
        self.superseded: dict[str, list[str]] = {}
        for item in found["superseded"]:
            self.superseded.setdefault(item["path"], []).append(item["scope"])
        self.warnings: list[str] = []
        try:
            imports = read_source_manifest(root)["imports"]
        except WorkspaceStateError as exc:
            imports = []
            self.warnings.append(f"sources are shown as notes: {exc}")
        self.sources = {entry["stored_path"]: entry["sha256"] for entry in imports}

    def describe(self, path: str, sha256: str, superseded: bool) -> dict[str, Any]:
        notes = []
        folders = {part.casefold() for part in path.split("/")[:-1]}
        if path in self.sources:
            status = "registered-source"
            if self.sources[path] != sha256:
                notes.append("changed since it was registered")
        elif superseded or folders & HISTORICAL_FOLDERS:
            status = "historical-note"
        elif path in self.current:
            status = "current-record"
        else:
            status = "note"
        if superseded:
            notes.append("marked superseded")
        notes += [f"superseded for: {scope}" for scope in self.superseded.get(path, [])]
        return {"status": status, "notes": notes}


def group_by_file(rows: list[sqlite3.Row], rules: StatusRules, limit: int) -> list[dict[str, Any]]:
    """One result per distinct content, showing the most reliable of any identical copies."""
    results: list[dict[str, Any]] = []
    seen_paths: set[str] = set()
    by_content: dict[str, dict[str, Any]] = {}
    for row in rows:
        if row["path"] in seen_paths:
            continue
        seen_paths.add(row["path"])
        item: dict[str, Any] = {
            "path": row["path"],
            "line": row["line"],
            "title": row["title"],
            "heading": row["heading"],
            "excerpt": " ".join(row["excerpt"].split()),
            **rules.describe(row["path"], row["sha256"], bool(row["superseded"])),
            "copies": [],
        }
        same = by_content.get(row["sha256"])
        if same is None:
            by_content[row["sha256"]] = item
            results.append(item)
        elif STATUS_ORDER.index(item["status"]) < STATUS_ORDER.index(same["status"]):
            copies = [*same["copies"], same["path"]]
            same.update({**item, "copies": copies})
        else:
            same["copies"].append(item["path"])
    return results[:limit]


def find(
    root: Path, query: str, *, limit: int = 10, database: Path | None = None, refresh: bool = True
) -> dict[str, Any]:
    """Current records the query names, then the passages that mention it."""
    root, _metadata = require_workspace(root)
    if not words(query):
        raise WorkspaceStateError("enter at least one word to search for")
    if not 1 <= limit <= 50:
        raise WorkspaceStateError("limit must be between 1 and 50")
    started = time.perf_counter()
    found = all_records(root)
    rules = StatusRules(root, found)
    db, report = open_index(root, database, refresh=refresh)
    with closing(db):
        evidence = group_by_file(keyword_passages(db, query), rules, limit)
        skipped = [
            {"path": path, "reason": reason}
            for path, reason in db.execute(
                "SELECT path, skipped AS reason FROM files WHERE skipped IS NOT NULL ORDER BY path LIMIT 5"
            )
        ]
    return {
        "schema_version": "1.0",
        "query": query,
        "records": [
            {key: record[key] for key in ("id", "title", "kind", "status", "summary", "path")}
            for record in match_records(found["records"], query)
        ],
        "evidence": evidence,
        "index": {**report, "milliseconds": round((time.perf_counter() - started) * 1000)},
        "skipped_files": skipped,
        "unavailable": found["unavailable"],
        "warnings": [*found["warnings"], *rules.warnings],
    }
