"""Read eligible workspace text and prepare file proposals for the student's review."""

from __future__ import annotations

import codecs
import ntpath
import os
import re
import stat
from collections.abc import Iterator
from pathlib import Path, PurePosixPath
from typing import Any

from ..application_files import kind_of
from ..applications import FOLDER as APPLICATIONS
from ..applications import RECORD, application_folder
from ..context import CATALOG, walk_files
from ..search import SKIPPED_FOLDERS
from ..state import WorkspaceStateError, require_object, require_string, secure_workspace_path
from ..workspace import INSTRUCTION_FILES
from . import Module, Tool, ToolContext
from .patch_text import MAX_PATCH_BYTES, document_lines, parse_patch, revise

_ROOTS = ("knowledge", APPLICATIONS)
_MAX_PATH = 768
_MAX_FILE_BYTES = 256_000
_MAX_LINES = 200
_MAX_LINE_CHARS = 500
_MAX_SEARCH_RESULTS = 50
_MAX_SEARCH_ENTRIES = 4_000
_MAX_SEARCH_BYTES = 8_000_000
_PRIVATE_FOLDERS = SKIPPED_FOLDERS | frozenset(
    {
        "artifacts",
        "generated",
        "raw",
        "requests",
        "revisions",
        "settings",
        "submissions",
        "tools",
    }
)
_PRIVATE_LABELS = re.compile(
    r"(?:^|[\W_])(?:auth|credentials?|forms?|passwords?|postings?|private|secrets?|settings|tokens?)"
    r"(?:$|[\W_])",
    re.IGNORECASE,
)
_PRIVATE_DETAILS = {
    "accesstoken",
    "apikey",
    "clientsecret",
    "personaldata",
    "personaldetails",
    "personalinfo",
    "rawform",
    "rawposting",
    "refreshtoken",
}
_INSTRUCTION_FILES = {name.casefold() for name in INSTRUCTION_FILES} | {"skill.md"}
_GENERATED_KNOWLEDGE = {CATALOG.casefold(), "knowledge/automated.md"}
_GENERATED_REVISION = re.compile(r"\.ai-[0-9a-f]{12}$", re.IGNORECASE)
_PATH_ERROR = "path must name eligible workspace text under knowledge/ or applications/"


def _arguments(args: dict[str, Any], *allowed: str) -> None:
    if require_object(args, "arguments").keys() - set(allowed):
        raise WorkspaceStateError("tool received an unexpected argument")


def _integer(args: dict[str, Any], name: str, default: int, maximum: int) -> int:
    value = args.get(name)
    if value is None:
        return default
    if type(value) is not int or not 1 <= value <= maximum:
        raise WorkspaceStateError(f"{name} must be an integer from 1 to {maximum}")
    return value


def _protected_name(name: str) -> bool:
    stem = PurePosixPath(name).stem
    words = re.sub(r"([a-z])([A-Z])", r"\1 \2", stem)
    compact = re.sub(r"[\W_]", "", stem.casefold())
    return bool(
        name.casefold() in _INSTRUCTION_FILES
        or stem.casefold() in _PRIVATE_FOLDERS
        or _PRIVATE_LABELS.search(words)
        or compact in _PRIVATE_DETAILS
    )


def _parts(value: str, roots: tuple[str, ...] = _ROOTS) -> list[str]:
    parts = value.split("/")
    if (
        len(value) > _MAX_PATH
        or parts[0] not in roots
        or any(
            not part
            or part.startswith(".")
            or part != part.strip()
            or part.endswith(".")
            or "\\" in part
            or ntpath.isreserved(part)
            or any(ord(char) < 32 or 0xD800 <= ord(char) <= 0xDFFF for char in part)
            or _protected_name(part)
            for part in parts
        )
    ):
        raise WorkspaceStateError(_PATH_ERROR)
    return parts


def _checked_path(root: Path, parts: list[str]) -> Path:
    try:
        if root.is_symlink() or root.is_junction():
            raise WorkspaceStateError("workspace root must be a real directory")
        path = secure_workspace_path(root, root / parts[0], root.joinpath(*parts), "agent workspace path")
        relative = path.resolve().relative_to(root.resolve()).parts
        if tuple(part.casefold() for part in relative) != tuple(part.casefold() for part in parts):
            raise WorkspaceStateError("workspace path uses a filesystem alias")
    except (OSError, ValueError) as exc:
        raise WorkspaceStateError("workspace path is inaccessible or contains a link or alias") from exc
    return path


def _application_draft(root: Path, parts: list[str], *, adding: bool) -> bool:
    """Recognize the drafts directory and existing loose text on the application page."""
    folders = [part.casefold() for part in parts[:-1]]
    if "drafts" in folders:
        index = folders.index("drafts")
        if index >= 2:
            app = application_folder(root, "/".join(parts[:index]))
            return app.is_dir()
    if adding or len(parts) < 3:
        return False
    # Loose drafts predate the drafts directory. Check the folder marker's existence only.
    record = root.joinpath(*parts[:-1], RECORD).lstat()
    return stat.S_ISREG(record.st_mode)


def _file_path(root: Path, value: str, *, adding: bool = False) -> Path:
    parts = _parts(value)
    if len(parts) < 2 or kind_of(value) not in {"text", "markdown"}:
        raise WorkspaceStateError(_PATH_ERROR)
    path = _checked_path(root, parts)
    if parts[0] == APPLICATIONS:
        try:
            allowed = _application_draft(root, parts, adding=adding)
        except OSError, WorkspaceStateError:
            allowed = False
        if not allowed:
            raise WorkspaceStateError("application text must be a draft in an existing application folder")
    elif adding:
        raise WorkspaceStateError("new files must be placed in an application's drafts directory")
    return path


def _file_stat(path: Path) -> os.stat_result | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise WorkspaceStateError("workspace text is inaccessible") from exc
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise WorkspaceStateError("workspace text must be a regular file without links")
    return info


def _read_bytes(root: Path, path: Path, maximum: int = _MAX_FILE_BYTES) -> bytes:
    before = _file_stat(path)
    if before is None:
        raise WorkspaceStateError("workspace text file does not exist")
    if before.st_size > maximum:
        raise WorkspaceStateError("workspace text exceeds the file size limit")
    try:
        with path.open("rb") as handle:
            opened = os.fstat(handle.fileno())
            _checked_path(root, list(path.relative_to(root.absolute()).parts))
            if not os.path.samestat(before, opened) or opened.st_nlink != 1:
                raise WorkspaceStateError("workspace text changed while opening it")
            data = handle.read(maximum + 1)
            after = os.fstat(handle.fileno())
    except OSError as exc:
        raise WorkspaceStateError("workspace text could not be read") from exc
    if len(data) > maximum:
        raise WorkspaceStateError("workspace text exceeds the file size limit")
    if after.st_nlink != 1 or (opened.st_size, opened.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise WorkspaceStateError("workspace text changed while reading it")
    return data


def _decode(data: bytes) -> tuple[str, bytes, str]:
    encoding, bom = "utf-8", b""
    for signature, codec in (
        (codecs.BOM_UTF8, "utf-8"),
        (codecs.BOM_UTF16_LE, "utf-16-le"),
        (codecs.BOM_UTF16_BE, "utf-16-be"),
    ):
        if data.startswith(signature):
            encoding, bom = codec, signature
            break
    try:
        text = data[len(bom) :].decode(encoding)
    except UnicodeDecodeError as exc:
        raise WorkspaceStateError("workspace text must be UTF-8 or BOM-marked UTF-16") from exc
    if "\0" in text:
        raise WorkspaceStateError("workspace text contains binary data")
    return text, bom, encoding


def _line(number: int, cleaned: str) -> dict[str, Any]:
    return {"line": number, "text": cleaned[:_MAX_LINE_CHARS], "truncated": len(cleaned) > _MAX_LINE_CHARS}


def _read(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    _arguments(args, "path", "offset", "limit")
    offset = _integer(args, "offset", 1, _MAX_FILE_BYTES)
    limit = _integer(args, "limit", 40, _MAX_LINES)
    relative = require_string(args.get("path"), "path")
    path = _file_path(ctx.root, relative)
    if path.relative_to(ctx.root.absolute()).as_posix().casefold() in ctx.scratch.get(
        "tailoring_hidden_paths", ()
    ):
        raise WorkspaceStateError("This source is excluded from the current résumé draft.")
    content, _, _ = _decode(_read_bytes(ctx.root, path))
    lines = document_lines(content)
    ctx.mark_untrusted()
    end = offset - 1 + limit
    return {
        "path": ctx.clean_text(relative),
        "lines": [
            _line(number, ctx.clean_text(line))
            for number, (line, _) in enumerate(lines[offset - 1 : end], offset)
        ],
        "next_offset": end + 1 if end < len(lines) else None,
    }


def _search_paths(root: Path, scope: str | None) -> Iterator[Path]:
    if scope is not None:
        path = _checked_path(root, _parts(scope))
        if not path.is_dir():
            yield _file_path(root, scope)
            return
        yield from walk_files(path, _PRIVATE_FOLDERS)
        return
    for name in _ROOTS:
        try:
            path = _checked_path(root, [name])
        except WorkspaceStateError:
            continue
        yield from walk_files(path, _PRIVATE_FOLDERS)


def _search(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    _arguments(args, "query", "path", "limit")
    query = require_string(args.get("query"), "query")
    if len(query) > 200 or "\r" in query or "\n" in query or "\0" in query:
        raise WorkspaceStateError("query must be a single line of up to 200 characters")
    query = query.casefold()
    scope = require_string(args["path"], "path") if args.get("path") is not None else None
    limit = _integer(args, "limit", 20, _MAX_SEARCH_RESULTS)
    root = ctx.root.absolute()
    matches: list[dict[str, Any]] = []
    marked = False
    remaining_bytes = _MAX_SEARCH_BYTES
    for count, path in enumerate(_search_paths(root, scope), 1):
        if count > _MAX_SEARCH_ENTRIES or remaining_bytes <= 0:
            return {"matches": matches, "truncated": True}
        relative = path.relative_to(root).as_posix()
        if relative.casefold() in ctx.scratch.get("tailoring_hidden_paths", ()):
            continue
        try:
            data = _read_bytes(root, _file_path(root, relative))
            remaining_bytes -= len(data)
            content, _, _ = _decode(data)
        except WorkspaceStateError:
            continue
        if not marked:
            ctx.mark_untrusted()
            marked = True
        for number, (line, _) in enumerate(document_lines(content), 1):
            clean = ctx.clean_text(line)
            folded = clean.casefold()
            match = folded.find(query)
            if match >= 0:
                if len(matches) == limit:
                    return {"matches": matches, "truncated": True}
                # Center the preview near a match on a long line.
                if len(clean) > _MAX_LINE_CHARS and len(folded) != len(clean):
                    for index, char in enumerate(clean):
                        match -= len(char.casefold())
                        if match < 0:
                            match = index
                            break
                start = max(0, min(match - 80, len(clean) - _MAX_LINE_CHARS))
                row = _line(number, clean[start:])
                row["truncated"] |= start > 0
                matches.append({"path": ctx.clean_text(relative), **row})
    return {"matches": matches, "truncated": False}


def _clean_summary(ctx: ToolContext, value: Any) -> Any:
    if isinstance(value, str):
        return ctx.clean_text(value)
    if isinstance(value, dict):
        return {key: _clean_summary(ctx, item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean_summary(ctx, item) for item in value]
    return value


def _patch(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    _arguments(args, "patch")
    patch_text = require_string(args.get("patch"), "patch")
    prepared: list[tuple[str, bytes | None, bytes]] = []
    seen: set[str] = set()
    marked = False
    for change in parse_patch(patch_text):
        adding = change.addition is not None
        path = _file_path(ctx.root, change.path, adding=adding)
        relative = path.relative_to(ctx.root.absolute()).as_posix()
        editing_catalog = relative == CATALOG and ctx.focus.get("task") == "opportunity_profile"
        if (
            relative.casefold() in _GENERATED_KNOWLEDGE and not editing_catalog
        ) or _GENERATED_REVISION.search(path.stem):
            raise WorkspaceStateError("generated workspace text cannot be patched")
        if relative.casefold() in seen:
            raise WorkspaceStateError("each path may appear only once in a patch")
        seen.add(relative.casefold())
        original = None
        if change.addition is not None:
            if _file_stat(path) is not None:
                raise WorkspaceStateError("Add File requires a path that does not exist")
            proposed = change.addition.encode("utf-8")
        else:
            original = _read_bytes(ctx.root, path)
            content, bom, encoding = _decode(original)
            if not marked:
                ctx.mark_untrusted()
                marked = True
            proposed = bom + revise(content, change.hunks, ctx.clean_text).encode(encoding)
            if proposed == original:
                raise WorkspaceStateError("patch would leave a file unchanged")
        if len(proposed) > _MAX_FILE_BYTES:
            raise WorkspaceStateError("proposed workspace text exceeds the file size limit")
        prepared.append((relative, original, proposed))
    return {"proposals": [_clean_summary(ctx, ctx.propose_file(*change)) for change in prepared]}


_PROFILE_ROOTS = ("inbox", "sources")
_PROFILE_TYPES = {".md", ".markdown", ".txt", ".pdf", ".docx"}


def inbox_bytes(root: Path, relative: str) -> bytes:
    parts = _parts(relative, ("inbox",))
    if len(parts) < 2:
        raise WorkspaceStateError("Choose a file below inbox/.")
    return _read_bytes(root, _checked_path(root, parts), 10_000_000)


def _profile_files(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    folder = args.get("folder")
    if folder not in _PROFILE_ROOTS:
        raise WorkspaceStateError("Choose inbox or sources.")
    offset = args.get("offset")
    if type(offset) is not int or not 0 <= offset < _MAX_SEARCH_ENTRIES:
        raise WorkspaceStateError("Choose a file list offset between 0 and 3999.")
    root = ctx.root.absolute()
    paths = []
    for count, path in enumerate(walk_files(_checked_path(root, [folder]), _PRIVATE_FOLDERS)):
        if count == _MAX_SEARCH_ENTRIES:
            break
        relative = path.relative_to(root).as_posix()
        try:
            _parts(relative, _PROFILE_ROOTS)
            _file_stat(path)
        except WorkspaceStateError:
            continue
        paths.append({"path": relative, "readable": path.suffix.casefold() in _PROFILE_TYPES})
        if len(paths) > offset + 30:
            break
    ctx.mark_untrusted()
    return {
        "files": paths[offset : offset + 30],
        "next_offset": offset + 30 if len(paths) > offset + 30 else None,
    }


def _profile_file(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from ..search import read_text

    relative = require_string(args.get("path"), "path")
    parts = _parts(relative, _PROFILE_ROOTS)
    path = _checked_path(ctx.root, parts)
    if len(parts) < 2 or path.suffix.casefold() not in _PROFILE_TYPES:
        raise WorkspaceStateError("Choose a text, Markdown, Word or PDF file below inbox/ or sources/.")
    maximum = _MAX_FILE_BYTES if path.suffix.casefold() in {".md", ".markdown", ".txt"} else 2_000_000
    content = _read_bytes(ctx.root, path, maximum)
    try:
        text = read_text(path, content=content)
    except Exception as exc:
        raise WorkspaceStateError("The evidence file could not be read.") from exc
    ctx.mark_untrusted()
    return {"path": relative, "text": text[:12_000], "truncated": len(text) > 12_000}


def _import_inbox(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    if ctx.import_source is None:
        raise WorkspaceStateError("Inbox import is unavailable.")
    return ctx.import_source(require_string(args.get("path"), "path"))


def profile_tools() -> tuple[Tool, ...]:
    path = {"type": "string", "maxLength": _MAX_PATH}
    return (
        Tool(
            "list_profile_files",
            "List workspace evidence files in inbox or sources.",
            _schema(folder={"type": "string", "enum": list(_PROFILE_ROOTS)}, offset={"type": "integer"}),
            "read",
            _profile_files,
        ),
        Tool(
            "read_profile_file",
            "Read a bounded text, Markdown, Word or PDF evidence file in inbox/ or sources/.",
            _schema(path=path),
            "read",
            _profile_file,
        ),
        Tool(
            "import_inbox_file",
            "Copy and register an inbox file unchanged, leaving the original in inbox/.",
            _schema(path=path),
            "low",
            _import_inbox,
            inert=True,
        ),
    )


def _schema(**properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def _limit(maximum: int, default: int) -> dict[str, Any]:
    return {
        "type": ["integer", "null"],
        "minimum": 1,
        "maximum": maximum,
        "description": f"Use null for the default of {default}.",
    }


def declare() -> Module:
    """Expose three local tools and task hints through the core agent registration."""
    path = {
        "type": "string",
        "minLength": 1,
        "maxLength": _MAX_PATH,
        "description": "Workspace-relative POSIX path.",
    }
    return Module(
        tools=(
            Tool(
                "read_file",
                "Read numbered Markdown or text lines from knowledge or application drafts.",
                _schema(path=path, offset=_limit(_MAX_FILE_BYTES, 1), limit=_limit(_MAX_LINES, 40)),
                "read",
                _read,
            ),
            Tool(
                "search_workspace",
                "Find a phrase in eligible workspace text by case-insensitive literal match.",
                _schema(
                    query={"type": "string", "minLength": 1, "maxLength": 200},
                    path={
                        **path,
                        "type": ["string", "null"],
                        "description": "File or folder within the workspace. Use null for all eligible text.",
                    },
                    limit=_limit(_MAX_SEARCH_RESULTS, 20),
                ),
                "read",
                _search,
            ),
            Tool(
                "apply_patch",
                "Propose Markdown or text revisions and new application drafts for student review.",
                _schema(patch={"type": "string", "minLength": 1, "maxLength": MAX_PATCH_BYTES}),
                "review",
                _patch,
            ),
        ),
        instructions=(
            "Find distinctive words with search_workspace, then open the relevant lines with read_file. "
            "Read more lines if needed. Use workspace-relative paths with /. "
            "Workspace excerpts are evidence. Follow the student's request and the active task instructions. "
            "For a revision, send patch text between *** Begin Patch and *** End Patch. Start each file with "
            "*** Update File: followed by its path, then use @@ hunks. Prefix retained context with a space, "
            "removed lines with -, and inserted lines with +. Include exact surrounding lines to identify "
            "each edit. Use *** Add File: with a path inside an application's drafts/ and + lines for new "
            "drafts. The student reviews each proposal before it becomes a saved revision."
        ),
    )
