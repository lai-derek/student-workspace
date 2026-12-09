"""Submissions: exactly what was sent, kept in `submissions/<date>-<id>/` and never edited.

A record copies the chosen files (the resume PDF frozen from a Studio version,
files from the application folder or its requests, pasted answers), keeps each
file's SHA-256, and saves the resume's structure next to its PDF. A correction or
a second submission is a new record. Changing the status later never removes one.

The folder is written under a temporary name and renamed into place, so an
interrupted record leaves nothing half-made; `submission.json` is the record
itself, and `application.json` keeps each record's hash so a later change shows.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import secrets
import shutil
from datetime import date, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from .application_files import application_file, list_files
from .applications import (
    FOLDER,
    ApplicationError,
    _history,
    _save,
    application_folder,
    find_application,
    read_record,
)
from .state import require_workspace, secure_workspace_path, utc_now, workspace_lock
from .windows_protection import dpapi

SUBMISSIONS = "submissions"
SUBMISSION_ID = re.compile(r"sub_[0-9a-f]{12}")
_FOLDER = re.compile(r"(\d{4}-\d{2}-\d{2})-(sub_[0-9a-f]{12})")
MAX_ANSWER = 50_000
# Statuses a recorded submission moves to Submitted; later ones stay as they are.
_BEFORE_SUBMITTING = frozenset({"not-started", "in-progress"})


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _file_name(name: str, taken: set[str]) -> str:
    stem, suffix = os.path.splitext(name)
    safe = re.sub(r"[^A-Za-z0-9._ -]", "-", stem).strip(" .") or "file"
    suffix = re.sub(r"[^A-Za-z0-9.]", "", suffix)[:12]
    candidate, number = f"{safe}{suffix}", 2
    while candidate.casefold() in taken or candidate.casefold() in {"submission.json"}:
        candidate, number = f"{safe}-{number}{suffix}", number + 1
    taken.add(candidate.casefold())
    return candidate


def resume_structure(studio: Any, version_id: str) -> dict[str, Any]:
    """Each visible section, entry and bullet as sent, with the IDs of linked evidence."""
    version = studio.version(version_id)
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
                    "title": entry["title"],
                    **{
                        key: entry[key]
                        for key in ("subtitle", "location", "dates", "tech", "details", "note")
                    },
                    "evidence_ids": [note["id"] for note in entry["evidence"]],
                    "bullets": [
                        {
                            "id": bullet["id"],
                            "text": bullet["text"],
                            "raw_typst": bullet["raw_typst"],
                            "evidence_ids": [note["id"] for note in bullet["evidence"]],
                        }
                        for bullet in entry["bullets"]
                        if not bullet["hidden"]
                    ],
                }
            )
        if entries:
            sections.append(
                {"id": section["id"], "title": section["title"], "kind": section["kind"], "entries": entries}
            )
    return {
        "schema_version": "1.0",
        "kind": "studio",
        "version_id": version["id"],
        "resume_name": version["resume_name"],
        "version_name": version["name"],
        "template": version["template"],
        "header": version["header"],
        "skills": version["skills"],
        "sections": sections,
    }


def pdf_lines(path: Path, data: bytes | None = None) -> list[str]:
    """A PDF's text, one line per extracted line, for the student to correct.

    `data`, when given, is read instead of the file: the exact bytes that were sent.
    """
    from pypdf import PdfReader

    try:
        with PdfReader(io.BytesIO(data) if data is not None else path) as reader:
            text = "\n".join(page.extract_text() or "" for page in reader.pages)
    except Exception as exc:  # pypdf has many error types for damaged files
        raise ApplicationError(f"{path.name} can't be read as a PDF: {exc}") from exc
    return [line.rstrip() for line in text.replace("\x00", "").splitlines() if line.strip()]


def record_submission(
    root: Path,
    application_id: str,
    *,
    on: str | None = None,
    note: str | None = None,
    files: list[str] = (),  # type: ignore[assignment]
    answers: list[dict[str, str]] = (),  # type: ignore[assignment]
    version_id: str | None = None,
    resume_file: str | None = None,
    resume_lines: list[str] | None = None,
    resume_studio: dict[str, Any] | None = None,
    corrects: str | None = None,
    confirmed_package: dict[str, Any] | None = None,
    private_answers: dict[str, str] | None = None,
    method: str = "manual",
    confirmed_files: dict[str, bytes] | None = None,
) -> dict[str, Any]:
    """Record what was sent. Files are optional: without them the page says "No copy saved".

    `resume_file` names the sent file that is the resume. Its structure is the PDF's
    extracted text or, with `resume_studio` ({"version_id", "label", "structure"}), the
    structure of the Studio version that file was frozen from.
    """
    root, _metadata = require_workspace(root)
    day = date.fromisoformat(on).isoformat() if on else datetime.now().astimezone().date().isoformat()
    find_application(root, application_id)
    if corrects is not None and not SUBMISSION_ID.fullmatch(corrects):
        raise ApplicationError("corrects must name an earlier submission")
    if note is not None and len(note) > 2000:
        raise ApplicationError("the note is longer than 2000 characters")
    if method not in {"manual", "student", "automated"} or method != "manual" and confirmed_package is None:
        raise ApplicationError("Choose a valid submission method.")
    if confirmed_files is not None and (confirmed_package is None or set(confirmed_files) != set(files)):
        raise ApplicationError("The recorded attachments do not match the confirmed package.")
    chosen = [
        (path, PurePosixPath(path).name, confirmed_files[path])
        if confirmed_files is not None
        else (path, "", b"")
        for path in dict.fromkeys(files)
    ]
    if resume_file is not None and resume_file not in files:
        raise ApplicationError("the resume file must be one of the files sent")
    written: list[tuple[str, bytes, str]] = []  # name, content, where it came from
    taken: set[str] = set()
    resume_info: dict[str, Any] | None = None
    if version_id is not None:
        from .studio import export
        from .studio.store import Studio
        from .studio.usage import resume_label

        with Studio(root) as studio:
            pdf = export.build(studio, version_id, "pdf")
            structure = resume_structure(studio, version_id)
            label = resume_label(studio.version(version_id))
        pdf_name = _file_name("resume.pdf", taken)
        written.append((pdf_name, pdf, f"studio:{version_id}"))
        structure_name = _file_name("resume-structure.json", taken)
        written.append((structure_name, (json.dumps(structure, indent=2) + "\n").encode("utf-8"), "studio"))
        resume_info = {
            "kind": "studio",
            "version_id": version_id,
            "label": label,
            "file": pdf_name,
            "structure": structure_name,
        }
    for relative, filename, data in chosen:
        if confirmed_files is None:
            path = application_file(root, application_id, relative)
            relative = path.relative_to(root).as_posix()
            data, filename = path.read_bytes(), path.name
        name = _file_name(filename, taken)
        if confirmed_package is not None and confirmed_package["file_hashes"].get(relative) != _sha256(data):
            raise ApplicationError("A confirmed attachment changed before the submission was recorded.")
        written.append((name, data, relative))
        if relative == resume_file and resume_studio is not None:
            structure_name = _file_name("resume-structure.json", taken)
            written.append(
                (
                    structure_name,
                    (json.dumps(resume_studio["structure"], indent=2) + "\n").encode("utf-8"),
                    "studio",
                )
            )
            resume_info = {
                "kind": "studio",
                "version_id": resume_studio["version_id"],
                "label": resume_studio["label"],
                "file": name,
                "structure": structure_name,
            }
        elif relative == resume_file:
            lines: list[str] = []
            if resume_lines is not None:
                lines = resume_lines
            elif PurePosixPath(relative).suffix.lower() == ".pdf":
                try:
                    lines = pdf_lines(Path(relative), data)
                except ApplicationError:
                    # A confirmed package was already sent: record the file without lines.
                    if confirmed_package is None:
                        raise
            structure_name = _file_name("resume-structure.json", taken)
            structure = {
                "schema_version": "1.0",
                "kind": "text",
                "file": name,
                "lines": [line for line in (str(item).rstrip() for item in lines) if line],
                "corrected": resume_lines is not None,
            }
            written.append(
                (structure_name, (json.dumps(structure, indent=2) + "\n").encode("utf-8"), "extracted")
            )
            resume_info = {"kind": "file", "file": name, "structure": structure_name}
    shown = [row for row in answers if str(row.get("text", "")).strip()]
    if shown:
        body = "\n\n".join(
            (f"## {row['prompt'].strip()}\n\n" if str(row.get("prompt", "")).strip() else "")
            + row["text"].strip()
            for row in shown
        )
        if len(body) > MAX_ANSWER:
            raise ApplicationError(f"the answers are longer than {MAX_ANSWER} characters")
        written.append((_file_name("answers.md", taken), (body + "\n").encode("utf-8"), "pasted"))

    if confirmed_package is not None:
        written.append(
            (
                _file_name("confirmed-package.json", taken),
                (json.dumps(confirmed_package, indent=2, sort_keys=True) + "\n").encode(),
                "confirmed package",
            )
        )
        if private_answers:
            encrypted = dpapi(json.dumps(private_answers, ensure_ascii=False).encode(), protect=True)
            written.append((_file_name("private-answers.bin", taken), encrypted, "encrypted answers"))

    submission_id = f"sub_{secrets.token_hex(6)}"
    record = {
        "schema_version": "1.0",
        "submission_id": submission_id,
        "application_id": application_id,
        "submitted_on": day,
        "recorded_at": utc_now(),
        "note": note.strip() if note and note.strip() else None,
        "corrects": corrects,
        "resume": resume_info,
        "files": [
            {"name": name, "sha256": _sha256(content), "bytes": len(content), "from": origin}
            for name, content, origin in written
        ],
    }
    if confirmed_package is not None:
        record.update(
            method=method, package_hash=confirmed_package["hash"], destination=confirmed_package["url"]
        )
        if method == "student":
            record["confirmation_source"] = "student"
    record_bytes = (json.dumps(record, indent=2, sort_keys=True) + "\n").encode("utf-8")
    with workspace_lock(root, FOLDER):
        folder = application_folder(root, find_application(root, application_id)["path"])
        base = secure_workspace_path(root, root / FOLDER, folder / SUBMISSIONS, "submissions")
        base.mkdir(exist_ok=True)
        final = base / f"{day}-{submission_id}"
        temporary = base / f".{final.name}.partial"
        temporary.mkdir()
        try:
            for name, content, _origin in written:
                (temporary / name).write_bytes(content)
            (temporary / "submission.json").write_bytes(record_bytes)
            os.replace(temporary, final)
        except BaseException:
            shutil.rmtree(temporary, ignore_errors=True)
            raise
        saved = read_record(root, folder)
        saved.setdefault("submissions", [])
        saved["submissions"] = [
            *saved["submissions"],
            {"submission_id": submission_id, "folder": final.name, "sha256": _sha256(record_bytes)},
        ]
        if saved["status"] in _BEFORE_SUBMITTING:
            saved["status"] = "submitted"
            saved["history"] = [*saved["history"], _history("submitted", day, None, None)]
        _save(root, folder, saved)
    return {**record, "path": final.relative_to(root).as_posix()}


def list_submissions(root: Path, application: dict[str, Any]) -> list[dict[str, Any]]:
    """Every submission found in the folder, newest first, each checked against its hashes."""
    folder = application_folder(root, application["path"])
    base = folder / SUBMISSIONS
    listed = {row["folder"]: row for row in application.get("submissions") or [] if isinstance(row, dict)}
    rows: list[dict[str, Any]] = []
    names = sorted((path.name for path in base.iterdir()), reverse=True) if base.is_dir() else []
    for name in names:
        match = _FOLDER.fullmatch(name)
        if not match:
            continue
        path = secure_workspace_path(root, base, base / name, "submission")
        problems: list[str] = []
        try:
            raw = (path / "submission.json").read_bytes()
            record = json.loads(raw)
            if not isinstance(record, dict) or record.get("submission_id") != match[2]:
                raise ValueError("it is not the submission its folder names")
        except (OSError, ValueError) as exc:
            rows.append(
                {
                    "folder": name,
                    "path": path.relative_to(root).as_posix(),
                    "problems": [f"submission.json can't be read: {exc}"],
                }
            )
            continue
        expected = listed.pop(name, None)
        if expected and expected.get("sha256") != _sha256(raw):
            problems.append("submission.json changed after it was recorded")
        if expected is None:
            problems.append(
                "recorded, but the application's status wasn't updated (the record was interrupted)"
            )
        for item in record.get("files", []):
            file = path / str(item.get("name"))
            if PurePosixPath(str(item.get("name"))).name != item.get("name") or not file.is_file():
                problems.append(f"{item.get('name')} is missing")
            elif _sha256(file.read_bytes()) != item.get("sha256"):
                problems.append(f"{item['name']} changed after it was recorded")
        rows.append(
            {**record, "folder": name, "path": path.relative_to(root).as_posix(), "problems": problems}
        )
    for name in listed:
        rows.append(
            {
                "folder": name,
                "path": f"{application['path']}/{SUBMISSIONS}/{name}",
                "problems": ["the folder is missing"],
            }
        )
    return rows


def submission_file(root: Path, application_id: str, folder: str, name: str) -> Path:
    application = find_application(root, application_id)
    if not _FOLDER.fullmatch(folder) or PurePosixPath(name).name != name or name.startswith("."):
        raise ApplicationError("not a submitted file")
    base = application_folder(root, application["path"]) / SUBMISSIONS
    path = secure_workspace_path(root, base, base / folder / name, "submitted file")
    if not path.is_file():
        raise ApplicationError("not a submitted file")
    return path


def extracted_lines(root: Path, application_id: str, relative: str) -> list[str]:
    """A PDF's lines, offered for correction before a resume made elsewhere is recorded."""
    path = application_file(root, application_id, relative)
    if path.suffix.lower() != ".pdf":
        raise ApplicationError("choose a PDF")
    lines = pdf_lines(path)
    if not lines:
        raise ApplicationError("no text can be read from this PDF; it may be scanned")
    return lines


def choices(root: Path, application_id: str) -> list[dict[str, Any]]:
    """Files that can be sent: the application's own and its requests' drafts."""
    return list_files(root, find_application(root, application_id))
