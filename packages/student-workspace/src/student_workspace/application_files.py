"""The application page beyond the record: files, requests' drafts, a suggested next action.

Files are read, never changed, here. The app previews PDF, text and Markdown;
anything else opens with the student's own programs through Open folder.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from collections import Counter
from collections.abc import Iterable
from pathlib import Path, PurePosixPath
from typing import Any

from .agent_requests import list_requests, request_folder
from .applications import RECORD, ApplicationError, application_folder, find_application
from .state import secure_workspace_path

PREVIEW_LIMIT = 25_000_000
KINDS = {".pdf": "pdf", ".md": "markdown", ".markdown": "markdown", ".txt": "text", ".docx": "word"}
_SKIPPED = frozenset({"submissions", "requests"})


def sent_names(paths: Iterable[str]) -> dict[str, str]:
    """The name each file is sent under. The "(2)" that keeps copies apart here is not for the employer."""
    names = {path: PurePosixPath(path).name for path in paths}
    clean = {path: re.sub(r" \(\d{1,2}\)(?=\.[^.]+$)", "", name) for path, name in names.items()}
    count = Counter(name.casefold() for name in clean.values())
    return {path: name if count[name.casefold()] == 1 else names[path] for path, name in clean.items()}


def kind_of(path: str) -> str:
    return KINDS.get(PurePosixPath(path).suffix.lower(), "other")


def related_requests(root: Path, application: dict[str, Any]) -> list[dict[str, Any]]:
    """Requests for this application, or for its opportunity (made before the application existed)."""
    wanted = [{"kind": "application", "id": application["application_id"]}]
    if application["opportunity_id"]:
        wanted.append({"kind": "opportunity", "id": application["opportunity_id"]})
    rows: list[dict[str, Any]] = [
        row for row in list_requests(root)["requests"] if any(link in wanted for link in row["links"])
    ]
    return rows


def _walk(base: Path, relative_to: Path, skip: frozenset[str]) -> list[Path]:
    found = []
    for current, folders, names in os.walk(base):
        folders[:] = sorted(
            name
            for name in folders
            if not name.startswith(".")
            and not (Path(current) == base and name in skip)
            and not os.path.islink(os.path.join(current, name))
            and not os.path.isjunction(os.path.join(current, name))
        )
        for name in sorted(names):
            path = Path(current) / name
            if not name.startswith(".") and not path.is_symlink() and name != RECORD:
                found.append(path)
    return [path for path in found if path.is_relative_to(relative_to)]


def list_files(
    root: Path,
    application: dict[str, Any],
    *,
    requests: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Files in the application's folder and in its requests' drafts and revisions."""
    folder = application_folder(root, application["path"])
    rows: list[dict[str, Any]] = [
        {"path": path.relative_to(root).as_posix(), "source": "folder", "request": None}
        for path in _walk(folder, root, _SKIPPED)
    ]
    related = related_requests(root, application) if requests is None else requests
    for request in related:
        base = request_folder(root, request["path"])
        for sub in ("drafts", "revisions"):
            if (base / sub).is_dir():
                rows += [
                    {"path": path.relative_to(root).as_posix(), "source": sub, "request": request["path"]}
                    for path in _walk(base / sub, root, frozenset())
                    if path.name != "variants.json"  # Suggested bullets for the app, not a document.
                ]
    for row in rows:
        path = root / row["path"]
        row["kind"] = kind_of(row["path"])
        row["bytes"] = path.stat().st_size
    return rows


def application_file(root: Path, application_id: str, relative: str) -> Path:
    """One of the application's own files; anything else is refused."""
    application = find_application(root, application_id)
    if relative not in {row["path"] for row in list_files(root, application)}:
        raise ApplicationError(f"{relative} is not one of this application's files")
    return secure_workspace_path(root, root, root.joinpath(*relative.split("/")), "application file")


def preview(root: Path, application_id: str, relative: str) -> dict[str, Any]:
    """PDF bytes, or text for text and Markdown. Other kinds are opened outside the app."""
    path = application_file(root, application_id, relative)
    kind = kind_of(relative)
    if kind not in {"pdf", "text", "markdown"}:
        raise ApplicationError("only PDF, text and Markdown files are shown in the app; use Open folder")
    if path.stat().st_size > PREVIEW_LIMIT:
        raise ApplicationError("this file is too large to show in the app; use Open folder")
    if kind == "pdf":
        return {"kind": kind, "path": relative, "bytes": path.read_bytes()}
    raw = path.read_bytes()
    encoding = "utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
    return {"kind": kind, "path": relative, "text": raw.decode(encoding, errors="replace")}


def open_folder(root: Path, application_id: str) -> str:
    """Show the application's folder in the system's file manager."""
    folder = application_folder(root, find_application(root, application_id)["path"])
    if sys.platform == "win32":
        os.startfile(folder)  # type: ignore[attr-defined]
    else:
        opener = "open" if sys.platform == "darwin" else "xdg-open"
        subprocess.Popen([opener, str(folder)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return folder.relative_to(root).as_posix()


def suggested_next_action(
    application: dict[str, Any],
    requests: list[dict[str, Any]],
    submissions: list[dict[str, Any]],
    *,
    reviewed: set[str] = frozenset(),  # type: ignore[assignment]
) -> str:
    """What to do next, from facts only. The student's own next action replaces it until cleared."""
    status = application["status"]
    resume = application.get("resume") or {}
    if application["archived"]:
        return "Nothing: this application is archived."
    if resume.get("deleted"):
        return "Choose a resume: the one this application used was deleted."
    for request in requests:
        state = request["response_status"]
        if state == "needs-input":
            return "Answer your agent's questions in " + request["path"]
        if state == "invalid-response":
            return "Ask your agent to fix its response in " + request["path"]
        if state == "drafted" and request["path"] not in reviewed:
            target = request.get("target", {}).get("kind")
            return "Review the suggested wording" if target == "studio-section" else "Review the draft"
    if status in {"not-started", "in-progress"}:
        if not application["posting"]:
            return "Paste the posting"
        if application["posting"]["kind"] == "excerpt":
            return "Paste the full posting"
        if not resume:
            return "Choose a resume"
        waiting = [request for request in requests if request["response_status"] == "awaiting-response"]
        if waiting:
            return "Give HANDOFF.md to your agent: " + waiting[0]["path"]
        return "Review and send"
    if status == "submitted":
        return "Add a copy of what you sent" if not submissions else "Wait for a reply"
    if status == "interview":
        return "Prepare for the interview"
    if status == "offered":
        return "Accept, decline or negotiate the offer"
    return "Nothing: this application is closed."
