"""Read a saved project source as citable passages: PDF pages, slides, and note sections.

A passage keeps where it came from ("page 2", "slide 6", "section “Results”"), so wording built on
it can show its source. Material that yields no text is reported as unreadable, never guessed at.
Passage text is untrusted data: callers send it to a model only as data and never as instructions.
"""

from __future__ import annotations

import logging
import os
import re
import threading
import zipfile
from collections import OrderedDict
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urlsplit
from xml.etree import ElementTree

from . import search
from .context import words
from .state import STATE_DIR, WorkspaceStateError, secure_workspace_path

READABLE = frozenset({".pdf", ".pptx", ".md", ".markdown", ".txt", ".docx"})
MAX_PASSAGE_CHARS = 4000
MAX_PARTS = 300  # pages or slides in one file
MAX_UNPACKED_BYTES = 40_000_000  # XML read from one PowerPoint or Word file, all parts together
MAX_FILE_TEXT = 2_000_000  # characters extracted from one file
CACHE_SIZE = 64
TOO_LARGE = "This file is too large to read. Save the part you need as a smaller PDF or text file."
_P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"


class Unreadable(ValueError):
    """A file that can't be read, with the reason shown to the student."""


def is_link(reference: str) -> bool:
    return urlsplit(reference).scheme in {"http", "https"}


def check_reference(root: Path, reference: str) -> str:
    """A saved file's workspace path in forward slashes, or a web link; anything else is refused."""
    if not isinstance(reference, str) or not reference.strip() or len(reference) > 1000:
        raise WorkspaceStateError("Choose a saved file or enter a web link.")
    reference = reference.strip()
    if is_link(reference):
        parts = urlsplit(reference)
        if not parts.hostname or parts.username is not None or any(ch.isspace() for ch in reference):
            raise WorkspaceStateError("Enter a complete web link.")
        return reference
    portable = PurePosixPath(reference.replace("\\", "/"))
    if (
        portable.is_absolute()
        or not portable.parts
        or portable.parts[0] == STATE_DIR
        or any(part in {".", ".."} or part.startswith(".") or ":" in part for part in portable.parts)
    ):
        raise WorkspaceStateError("Choose a file saved in the workspace.")
    path = secure_workspace_path(root, root, root.joinpath(*portable.parts), "project source")
    if _private(root, path):
        raise WorkspaceStateError("Choose a file saved in the workspace.")
    if not path.is_file():
        raise WorkspaceStateError(f"{portable.as_posix()} isn't a saved file in the workspace.")
    return portable.as_posix()


def _private(root: Path, path: Path) -> bool:
    """Whether the file really lies in the state folder or another hidden folder.

    Compared after resolving, so a Windows short name such as STUDEN~1 for .student-workspace can't
    pass the name check above.
    """
    resolved_root = Path(os.path.normcase(root.resolve(strict=False)))
    resolved = Path(os.path.normcase(path.resolve(strict=False)))
    state = Path(os.path.normcase((root / STATE_DIR).resolve(strict=False)))
    if resolved.is_relative_to(state) or not resolved.is_relative_to(resolved_root):
        return True
    return any(part.startswith(".") for part in resolved.relative_to(resolved_root).parts)


class _Budget:
    """Bytes unpacked from one archive, all parts together."""

    def __init__(self) -> None:
        self.left = MAX_UNPACKED_BYTES

    def take(self, size: int) -> None:
        self.left -= size
        if self.left < 0:
            raise Unreadable(TOO_LARGE)


def _xml(archive: zipfile.ZipFile, name: str, budget: _Budget) -> ElementTree.Element:
    info = archive.getinfo(name)
    # zipfile stops reading a part at its declared size, so the declared size bounds what is unpacked.
    budget.take(info.file_size)
    content = archive.read(info)
    if b"<!DOCTYPE" in content or b"<!ENTITY" in content:
        raise ValueError("the presentation declares XML entities")
    return ElementTree.fromstring(content)


def _slide_names(archive: zipfile.ZipFile, budget: _Budget) -> list[str]:
    """Slides in presentation order, falling back to file numbering."""
    names = set(archive.namelist())
    try:
        targets = {
            rel.get("Id"): rel.get("Target", "")
            for rel in _xml(archive, "ppt/_rels/presentation.xml.rels", budget).iter(f"{_REL}Relationship")
        }
        ordered = []
        for slide in _xml(archive, "ppt/presentation.xml", budget).iter(f"{_P}sldId"):
            target = targets.get(slide.get(f"{_R}id"), "")
            name = "ppt/" + target.removeprefix("/ppt/").removeprefix("./")
            if name in names:
                ordered.append(name)
        if ordered:
            return ordered
    except KeyError:
        pass
    numbered = [n for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)]
    return sorted(numbered, key=lambda n: int(re.findall(r"\d+", n)[-1]))


def _pptx(path: Path) -> list[dict[str, str]]:
    budget = _Budget()
    with zipfile.ZipFile(path) as archive:
        names = _slide_names(archive, budget)
        if len(names) > MAX_PARTS:
            raise Unreadable(TOO_LARGE)
        passages = []
        for number, name in enumerate(names, 1):
            paragraphs = [
                "".join(node.text or "" for node in p.iter(f"{_A}t")).strip()
                for p in _xml(archive, name, budget).iter(f"{_A}p")
            ]
            text = "\n".join(line for line in paragraphs if line)
            if text:
                passages.append({"locator": f"slide {number}", "text": text})
        return passages


def _pdf(path: Path) -> list[dict[str, str]]:
    from pypdf import PdfReader

    logging.getLogger("pypdf").setLevel(logging.CRITICAL)
    with PdfReader(path) as reader:
        if reader.is_encrypted:
            raise Unreadable("This PDF is password-protected. Save a copy without a password to cite it.")
        pages = list(reader.pages)
        if len(pages) > MAX_PARTS:
            raise Unreadable(TOO_LARGE)
        # Slides exported to PDF are landscape; cite them by slide, everything else by page.
        unit = "slide" if pages and all(p.mediabox.width > p.mediabox.height for p in pages) else "page"
        return [
            {"locator": f"{unit} {number}", "text": text.strip()}
            for number, page in enumerate(pages, 1)
            if (text := (page.extract_text() or "").replace("\x00", "")).strip()
        ]


def _notes(path: Path) -> list[dict[str, str]]:
    if path.suffix.casefold() == ".docx":
        with zipfile.ZipFile(path) as archive:
            _Budget().take(
                sum(info.file_size for info in archive.infolist() if info.filename.endswith(".xml"))
            )
    text = search.read_text(path)
    passages = []
    for line, heading, body in search._chunks(text):
        locator = f"section “{heading}”" if heading else f"line {line}"
        passages.append({"locator": locator, "text": body.strip()})
    return [p for p in passages if p["text"]]


def read_passages(root: Path, reference: str) -> dict[str, Any]:
    """{"readable", "reason", "passages": [{"locator", "text"}]} for one saved source."""
    if is_link(reference):
        return {
            "readable": False,
            "reason": "Web links aren't read. Save the page as a PDF in the workspace to cite it.",
            "passages": [],
        }
    try:
        reference = check_reference(root, reference)
    except WorkspaceStateError as exc:
        return {"readable": False, "reason": str(exc), "passages": []}
    path = root.joinpath(*PurePosixPath(reference).parts)
    try:
        stat = path.stat()
    except OSError:
        return {"readable": False, "reason": "This file couldn't be read.", "passages": []}
    key = (os.path.normcase(path.resolve(strict=False)), stat.st_mtime_ns, stat.st_size)
    with _CACHE_LOCK:
        cached = _CACHE.get(key)
        if cached is not None:
            _CACHE.move_to_end(key)
    if cached is None:
        cached = _read(path, stat.st_size)
        with _CACHE_LOCK:
            _CACHE[key] = cached
            while len(_CACHE) > CACHE_SIZE:
                _CACHE.popitem(last=False)
    return {**cached, "passages": [dict(p) for p in cached["passages"]]}


# Parsed files by (resolved path, modification time, size), so listing sources doesn't re-read them.
_CACHE: OrderedDict[tuple[str, int, int], dict[str, Any]] = OrderedDict()
_CACHE_LOCK = threading.Lock()


def _read(path: Path, size: int) -> dict[str, Any]:
    suffix = path.suffix.casefold()
    if suffix not in READABLE:
        return {
            "readable": False,
            "reason": "This file type isn't read yet. Use a PDF, PowerPoint, Word, Markdown or text file.",
            "passages": [],
        }
    try:
        if size > search.MAX_DOCUMENT_BYTES:
            raise Unreadable(TOO_LARGE)
        if suffix == ".pdf":
            passages = _pdf(path)
        elif suffix == ".pptx":
            passages = _pptx(path)
        else:
            passages = _notes(path)
        if sum(len(p["text"]) for p in passages) > MAX_FILE_TEXT:
            raise Unreadable(TOO_LARGE)
    except Unreadable as exc:
        return {"readable": False, "reason": str(exc), "passages": []}
    except Exception:
        # A damaged or unusual file is reported, never guessed at.
        return {"readable": False, "reason": "This file couldn't be read.", "passages": []}
    if not passages:
        reason = "No text could be read from this file. A scanned file needs a text version."
        return {"readable": False, "reason": reason, "passages": []}
    return {
        "readable": True,
        "reason": "",
        "passages": [{**p, "text": p["text"][:MAX_PASSAGE_CHARS]} for p in passages],
    }


# Request words that say how to write, not what to find.
_FILLER = frozenset(words("use make more less latest recent specific better improve bullet clearer stronger"))


def _stem(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") else word


def rank(passages: list[dict[str, Any]], query: str, limit: int = 3) -> list[dict[str, Any]]:
    """The passages sharing the most query words, best first; none when nothing matches."""
    terms = {_stem(word) for word in search._terms(query) if word not in _FILLER}
    scored = []
    for index, passage in enumerate(passages):
        present = {_stem(word) for word in words(passage["text"])}
        score = len(terms & present)
        if score:
            scored.append((-score, index, passage))
    return [passage for _score, _index, passage in sorted(scored, key=lambda row: row[:2])[:limit]]
