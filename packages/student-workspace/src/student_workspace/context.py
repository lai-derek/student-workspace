"""Workspace context: an overview, topic lookup, and the interface tools share records through.

A tool publishes its current records by declaring an entry point in the
`student_workspace.context` group, named like the tool, that loads a module with:

- `INTERFACE_VERSION`: 1
- `records(root)`: `{"records": [...], "superseded": [...]}`
- `CHANGE_KINDS` and `prepare_change(root, kind, payload)`: optional, see `changes.py`
- `opportunity_facts(root, ids)`: optional, what the tool knows now about the
  opportunities applications link to

Only tools registered in the workspace are asked. The core adds its own records,
the applications. A tool that fails is reported
as unavailable; its failure never looks like "no records".
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from dataclasses import dataclass
from importlib.metadata import EntryPoint, entry_points
from pathlib import Path
from typing import Any

from .state import (
    WorkspaceStateError,
    require_object,
    require_string,
    require_string_array,
    require_workspace,
)

INTERFACE_VERSION = 1
CORE = "student-workspace"
ENTRY_POINT_GROUP = "student_workspace.context"
PROFILE = "knowledge/PROFILE.md"
CATALOG = "knowledge/CATALOG.md"
PROFILE_CHARS = 1200
_RECORD_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}")
_LINK = re.compile(r"\]\(<?([^)>\s]+)>?\)")


@dataclass(frozen=True)
class Provider:
    tool: str
    module: Any


def _entry_points() -> list[EntryPoint]:
    return list(entry_points(group=ENTRY_POINT_GROUP))


def providers(root: Path) -> tuple[list[Provider], list[dict[str, str]]]:
    """Context modules of the registered tools, and the tools that could not be loaded."""
    _root, metadata = require_workspace(root)
    registered = {item.get("name") for item in metadata.get("tools", [])}
    found: list[Provider] = []
    problems: list[dict[str, str]] = []
    for point in sorted(_entry_points(), key=lambda item: item.name):
        if point.name not in registered:
            continue
        try:
            module = point.load()
            version = getattr(module, "INTERFACE_VERSION", None)
            if version != INTERFACE_VERSION:
                raise WorkspaceStateError(f"unsupported context interface version {version!r}")
        except Exception as exc:  # A broken tool must not hide the other tools' records.
            problems.append({"tool": point.name, "error": str(exc)})
            continue
        found.append(Provider(point.name, module))
    return found, problems


def _record(tool: str, value: Any) -> dict[str, Any]:
    raw = require_object(value, f"{tool} record")
    identifier = require_string(raw.get("id"), f"{tool} record id")
    if not _RECORD_ID.fullmatch(identifier):
        raise WorkspaceStateError(f"{tool} record id is not portable: {identifier}")
    path = require_string(raw.get("path"), f"{tool} record path")
    if "\\" in path or path.startswith("/") or ".." in path.split("/") or ":" in path:
        raise WorkspaceStateError(f"{tool} record path must be workspace-relative: {path}")
    status = raw.get("status")
    if status is not None and not isinstance(status, str):
        raise WorkspaceStateError(f"{tool} record status must be a string or null")
    summary = raw.get("summary")
    if summary is not None and not isinstance(summary, str):
        raise WorkspaceStateError(f"{tool} record summary must be a string or null")
    return {
        "id": f"{tool}/{identifier}",
        "tool": tool,
        "title": require_string(raw.get("title"), f"{tool} record title"),
        "kind": require_string(raw.get("kind"), f"{tool} record kind"),
        "status": status,
        "summary": summary or "",
        "aliases": require_string_array(raw.get("aliases", []), f"{tool} record aliases"),
        "path": path,
        "evidence": require_string_array(raw.get("evidence", []), f"{tool} record evidence"),
        "details": require_object(raw.get("details", {}), f"{tool} record details"),
    }


def tool_records(root: Path) -> dict[str, Any]:
    """Every registered tool's current records, superseded evidence and failures."""
    root, _metadata = require_workspace(root)
    found, problems = providers(root)
    records: list[dict[str, Any]] = []
    superseded: list[dict[str, str]] = []
    for provider in found:
        try:
            result = require_object(provider.module.records(root), f"{provider.tool} context")
            published = result.get("records", [])
            supersessions = result.get("superseded", [])
            if not isinstance(published, list) or not isinstance(supersessions, list):
                raise WorkspaceStateError("context records and superseded evidence must be arrays")
            mine = [_record(provider.tool, item) for item in published]
            if len({record["id"].casefold() for record in mine}) != len(mine):
                raise WorkspaceStateError("context records contain duplicate IDs")
            old = [
                {
                    "path": require_string(item.get("path"), "superseded path"),
                    "scope": require_string(item.get("scope"), "superseded scope"),
                    "by": str(item.get("by") or ""),
                }
                for item in supersessions
            ]
        except Exception as exc:
            problems.append({"tool": provider.tool, "error": str(exc)})
            continue
        records.extend(mine)
        superseded.extend(old)
    return {"records": records, "superseded": superseded, "unavailable": problems}


def _facts(tool: str, identifier: str, value: Any) -> dict[str, Any]:
    from .applications import validate_deadline

    raw = require_object(value, f"{tool} opportunity")
    texts = {}
    for key in ("organization", "link", "posting_text"):
        if raw.get(key) is not None and not isinstance(raw[key], str):
            raise WorkspaceStateError(f"{tool} opportunity {key} must be text or null")
        texts[key] = raw.get(key)
    return {
        "id": identifier,
        "tool": tool,
        "title": require_string(raw.get("title"), f"{tool} opportunity title"),
        **texts,
        "posting_kind": "full" if raw.get("posting_kind") == "full" else "excerpt",
        "deadline": validate_deadline(raw.get("deadline")),
        "notes": require_string_array(raw.get("notes", []), f"{tool} opportunity notes"),
    }


def opportunity_facts(root: Path, ids: list[str]) -> dict[str, Any]:
    """What the registered tools know now about these opportunities, and the tools that failed."""
    root, _metadata = require_workspace(root)
    found, problems = providers(root)
    items: dict[str, dict[str, Any]] = {}
    for provider in found:
        read = getattr(provider.module, "opportunity_facts", None)
        if read is None:
            continue
        try:
            answers = require_object(read(root, list(ids)), f"{provider.tool} opportunities")
            items.update({key: _facts(provider.tool, key, value) for key, value in answers.items()})
        except Exception as exc:  # A broken tool must not hide applications.
            problems.append({"tool": provider.tool, "error": str(exc)})
    return {"items": items, "unavailable": problems}


def _application_records(root: Path) -> tuple[list[dict[str, Any]], list[str]]:
    """The core's own records: every application that can be read, and a warning for each that can't."""
    from .applications import RECORD, list_applications

    listing = list_applications(root)
    warnings = [f"{row['path']}: {row['error']}" for row in listing["problems"]]
    warnings += [
        f"{' and '.join(row['paths'])} share an application ID; ask the student which one to keep"
        for row in listing["duplicates"]
    ]
    records = []
    shared = {row["application_id"] for row in listing["duplicates"]}
    for item in listing["applications"]:
        deadline, action = item["deadline"], item["next_action"]
        facts = [
            item["status"].replace("-", " ") + (", archived" if item["archived"] else ""),
            f"deadline {deadline['date']} ({deadline['source']})" if deadline else "",
            f"next: {action['text']}" if action else "",
        ]
        name = item["path"].removeprefix("applications/")
        records.append(
            {
                "id": f"{CORE}/application/"
                + (
                    f"{item['application_id']}/{name}"
                    if item["application_id"] in shared
                    else item["application_id"]
                ),
                "tool": CORE,
                "title": item["title"],
                "kind": "application",
                "status": item["status"],
                "summary": "; ".join(fact for fact in facts if fact),
                "aliases": [name] if name != item["title"] else [],
                "path": f"{item['path']}/{RECORD}",
                "evidence": [],
                "details": {
                    "application_id": item["application_id"],
                    "folder": item["path"],
                    "archived": item["archived"],
                    "opportunity_id": item["opportunity_id"],
                    "link": item["link"],
                    "deadline": deadline,
                    "next_action": action,
                    "resume": item["resume"],
                },
            }
        )
    return records, warnings


def frontmatter(text: str) -> dict[str, Any]:
    """Flat `key: value` fields, with `[a, b]` or `- item` lists. Not a YAML parser."""
    match = re.match(r"---\r?\n(.*?)\r?\n---\s*(?:\r?\n|$)", text, re.S)
    fields: dict[str, Any] = {}
    key = ""
    for line in match[1].splitlines() if match else ():
        item = re.match(r"\s*-\s+(.+)", line)
        if item and isinstance(fields.get(key), list):
            fields[key].append(item[1].strip().strip("\"'"))
            continue
        pair = re.match(r"([A-Za-z_]+):\s*(.*)$", line)
        if not pair:
            continue
        key, value = pair[1], pair[2].strip()
        if value.startswith("[") and value.endswith("]"):
            fields[key] = [part.strip().strip("\"'") for part in value[1:-1].split(",") if part.strip()]
        else:
            fields[key] = value.strip("\"'") if value else []
    return fields


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def is_superseded(fields: dict[str, Any]) -> bool:
    return bool(fields.get("superseded_by")) or _text(fields.get("status")).casefold() == "superseded"


def _is_link(path: str) -> bool:
    return os.path.islink(path) or os.path.isjunction(path)


def walk_files(base: Path, skip: frozenset[str] = frozenset()) -> Iterator[Path]:
    """Regular files below a folder; hidden names, links and junctions are never followed."""
    for current, folders, names in os.walk(base):
        folders[:] = sorted(
            name
            for name in folders
            if not name.startswith(".")
            and name.casefold() not in skip
            and not _is_link(os.path.join(current, name))
        )
        for name in sorted(names):
            path = os.path.join(current, name)
            if not name.startswith(".") and not _is_link(path):
                yield Path(path)


def topic_notes(root: Path) -> list[dict[str, Any]]:
    """Markdown notes below knowledge/ whose frontmatter gives an id and a title."""
    notes: list[dict[str, Any]] = []
    for path in walk_files(root / "knowledge"):
        if path.suffix.casefold() != ".md":
            continue
        try:
            with open(path, encoding="utf-8-sig", errors="replace") as handle:
                head = handle.read(8192)
        except OSError:
            continue
        fields = frontmatter(head)
        identifier, title = _text(fields.get("id")), _text(fields.get("title"))
        if not title or not _RECORD_ID.fullmatch(identifier):
            continue
        aliases = fields.get("aliases")
        notes.append(
            {
                "id": identifier,
                "tool": None,
                "title": title,
                "kind": _text(fields.get("type")) or "note",
                "status": "superseded" if is_superseded(fields) else _text(fields.get("status")) or None,
                "summary": _text(fields.get("summary")),
                "aliases": aliases if isinstance(aliases, list) else [aliases] if aliases else [],
                "path": path.relative_to(root).as_posix(),
                "evidence": [],
                "details": {},
            }
        )
    return notes


def all_records(root: Path) -> dict[str, Any]:
    """Tool records and applications, then topic notes kept in knowledge/."""
    root, _metadata = require_workspace(root)
    result = tool_records(root)
    applications, warnings = _application_records(root)
    result["records"] += applications
    seen = {record["id"].casefold() for record in result["records"]}
    for note in topic_notes(root):
        if note["id"].casefold() in seen:
            warnings.append(f"{note['path']} repeats the id {note['id']}; give it its own id")
            continue
        seen.add(note["id"].casefold())
        result["records"].append(note)
    return {**result, "warnings": warnings}


def words(value: str) -> list[str]:
    return re.findall(r"\w+", value.casefold())


def _phrase_in(phrase: list[str], text: list[str]) -> bool:
    size = len(phrase)
    return bool(size) and any(text[i : i + size] == phrase for i in range(len(text) - size + 1))


def match_records(records: list[dict[str, Any]], query: str, *, limit: int = 8) -> list[dict[str, Any]]:
    """Records named by a query: an exact id, title or alias first, then mentions, then shared words."""
    wanted = query.strip().casefold()
    asked = words(query)
    ranked = []
    for record in records:
        names = [record["id"], record["title"], *record["aliases"]]
        text = set(words(" ".join([*names, record["summary"]])))
        mentioned = [words(name) for name in names if _phrase_in(words(name), asked)]
        identifier = record["id"].casefold()
        if identifier == wanted:
            rank = 0
        elif identifier.endswith("/" + wanted) or wanted in {name.casefold() for name in names}:
            rank = 1
        elif mentioned:
            rank = 2
        elif asked and all(word in text for word in asked):
            rank = 3
        else:
            continue
        # The longest name mentioned is the most specific: a program before its country.
        specificity = -max((len(name) for name in mentioned), default=0)
        ranked.append((rank, record["status"] in {"superseded", "cancelled"}, specificity, record))
    ranked.sort(key=lambda item: item[:3])
    return [item[3] for item in ranked[:limit]]


def autosave_enabled(metadata: dict[str, Any], *, assistant: bool = False) -> bool:
    setting = metadata.get("custom", {}).get("context", {})
    key = "autosave_assistant" if assistant else "autosave_tentative_plans"
    return isinstance(setting, dict) and setting.get(key) is True


def _profile_excerpt(root: Path) -> str:
    try:
        text = (root / PROFILE).read_text(encoding="utf-8-sig", errors="replace").strip()
    except OSError:
        return ""
    if len(text) <= PROFILE_CHARS:
        return text
    cut = text.rfind("\n", 0, PROFILE_CHARS)
    return text[: cut if cut > 0 else PROFILE_CHARS].rstrip() + "\n[continues in the file]"


def overview(root: Path) -> dict[str, Any]:
    """The short briefing an agent reads first: where things stand and where to look next."""
    from .changes import list_changes

    root, metadata = require_workspace(root)
    found = all_records(root)
    waiting = list_changes(root, status="proposed", warnings=found["warnings"])
    open_applications = {
        record["id"]
        for record in found["records"]
        if record["kind"] == "application"
        and not record["details"]["archived"]
        and record["status"] not in {"rejected", "withdrawn"}
    }
    brief = [
        {key: record[key] for key in ("id", "title", "kind", "status", "summary", "path")}
        for record in found["records"]
    ]
    return {
        "schema_version": "1.0",
        "workspace": str(root),
        "autosave_tentative_plans": autosave_enabled(metadata),
        "profile": {"path": PROFILE, "excerpt": _profile_excerpt(root)},
        "catalog": CATALOG if (root / CATALOG).is_file() else None,
        "plans": [row for row in brief if row["kind"] == "plan" and row["status"] != "cancelled"],
        "rules": [row for row in brief if row["kind"] == "recommendation-rule"],
        "applications": [
            {key: row[key] for key in ("id", "title", "status", "summary", "path")}
            for row in brief
            if row["kind"] == "application" and row["id"] in open_applications
        ],
        "topics": [
            {key: row[key] for key in ("id", "title", "status", "path")}
            for row in brief
            if row["kind"] not in {"plan", "recommendation-rule", "application"}
        ],
        "waiting_for_confirmation": [
            {key: change[key] for key in ("change_id", "summary", "scope")} for change in waiting
        ],
        "unavailable": found["unavailable"],
        "warnings": found["warnings"],
    }


def _linked_files(root: Path, relative: str) -> list[str]:
    """Workspace files a Markdown note links to."""
    path = root / relative
    if path.suffix.casefold() != ".md" or not path.is_file():
        return []
    linked = []
    for target in _LINK.findall(path.read_text(encoding="utf-8-sig", errors="replace")):
        target = target.partition("#")[0]
        if not target or re.match(r"[A-Za-z][A-Za-z0-9+.-]*:", target):
            continue
        candidate = Path(os.path.normpath(path.parent / target))
        if candidate.is_relative_to(root) and candidate.is_file():
            linked.append(candidate.relative_to(root).as_posix())
    return list(dict.fromkeys(linked))


def topic(root: Path, name: str) -> dict[str, Any]:
    """One record by id, title or alias, with the evidence behind it and any older material."""
    root, _metadata = require_workspace(root)
    found = all_records(root)
    matches = match_records(found["records"], name)
    if not matches:
        missing = ", ".join(item["tool"] for item in found["unavailable"])
        raise WorkspaceStateError(
            f"no record is named {name!r}; search with `student-workspace find`"
            + (f" (could not read: {missing})" if missing else "")
        )
    record = matches[0]
    old: dict[str, list[str]] = {}
    for item in found["superseded"]:
        old.setdefault(item["path"], []).append(item["scope"])
    evidence = list(dict.fromkeys([*record["evidence"], *_linked_files(root, record["path"])]))
    return {
        "schema_version": "1.0",
        "record": record,
        "evidence": [
            {
                "path": reference,
                "exists": (root / reference.partition("#")[0]).is_file(),
                "superseded_for": old.get(reference.partition("#")[0], []),
            }
            for reference in evidence
        ],
        "other_matches": [{key: row[key] for key in ("id", "title", "path")} for row in matches[1:]],
        "unavailable": found["unavailable"],
    }
