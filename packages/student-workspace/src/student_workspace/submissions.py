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
import time
from datetime import date, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from . import diagnostics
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
from .state import WorkspaceStateError, require_workspace, secure_workspace_path, utc_now, workspace_lock
from .windows_protection import dpapi

SUBMISSIONS = "submissions"
SUBMISSION_ID = re.compile(r"sub_[0-9a-f]{12}")
_FOLDER = re.compile(r"(\d{4}-\d{2}-\d{2})-(sub_[0-9a-f]{12})")
_ARCHIVED_NAME = re.compile(r"[A-Za-z0-9_ -][A-Za-z0-9._ -]*")
_DIGEST = re.compile(r"[0-9a-f]{64}")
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
    t0 = time.monotonic()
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

        with Studio(root) as studio, studio.transaction(write=False):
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
    rel_path = final.relative_to(root).as_posix()
    diagnostics.record(
        root,
        application_id,
        "submission.record",
        duration_ms=(time.monotonic() - t0) * 1000,
        meta={
            "submission_id": submission_id,
            "method": method,
            "package_hash": confirmed_package["hash"] if confirmed_package is not None else None,
            "file_count": len(chosen),
            "has_resume": resume_info is not None,
            "corrects": corrects,
            "folder": rel_path,
        },
    )
    return {**record, "path": rel_path}


def _submission_pointers(application: dict[str, Any]) -> dict[str, dict[str, str]]:
    pointers = {}
    for row in application.get("submissions", []):
        name, digest = row["folder"], row["sha256"]
        match = _FOLDER.fullmatch(name) if isinstance(name, str) else None
        if (
            match
            and match[2] == row["submission_id"]
            and isinstance(digest, str)
            and _DIGEST.fullmatch(digest)
        ):
            pointers[name] = row
    return pointers


def submission_pointer(application: dict[str, Any], submission_id: str) -> dict[str, str]:
    """Find a valid pointer in the application, even if the archive was lost."""
    pointers = [
        row for row in _submission_pointers(application).values() if row["submission_id"] == submission_id
    ]
    if len(pointers) != 1:
        raise ApplicationError("This application has no completed record for that submission.")
    return pointers[0]


def list_submissions(root: Path, application: dict[str, Any]) -> list[dict[str, Any]]:
    """Every submission found in the folder, newest first, each checked against its hashes."""
    folder = application_folder(root, application["path"])
    base = folder / SUBMISSIONS
    listed = _submission_pointers(application)
    rows: list[dict[str, Any]] = []
    missing = "the folder is missing"
    try:
        secure_workspace_path(root, folder, base, "submissions")
        names = sorted((path.name for path in base.iterdir()), reverse=True)
    except FileNotFoundError:
        names = []
    except OSError, WorkspaceStateError:
        names = []
        missing = "the submissions folder is unreadable"

    for name in names:
        match = _FOLDER.fullmatch(name)
        if not match:
            continue
        path = base / name
        expected = listed.pop(name, None)
        submission_id = expected["submission_id"] if expected else match[2]
        row = {"folder": name, "path": path.relative_to(root).as_posix()}
        problems: list[str] = []
        if expected:
            row["submission_id"] = submission_id
        else:
            problems.append(
                "recorded, but the application's status wasn't updated (the record was interrupted)"
            )
        try:
            record, files = _read_submission_record(
                root, path, application["application_id"], submission_id, expected
            )
        except ApplicationError as exc:
            rows.append({**row, "problems": [*problems, str(exc)]})
            continue
        for filename, digest in files.items():
            try:
                archived = _recorded_file(root, path, filename, "archived file")
                with archived.open("rb") as stream:
                    actual = hashlib.file_digest(stream, "sha256").hexdigest()
            except FileNotFoundError:
                problems.append(f"{filename} is missing")
            except OSError, ApplicationError:
                problems.append(f"{filename} is unreadable")
            else:
                if actual != digest:
                    problems.append(f"{filename} changed after it was recorded")
        if expected is None:
            record["interrupted"] = True
        rows.append({**record, **row, "problems": problems})
    for name, pointer in listed.items():
        rows.append(
            {
                "folder": name,
                "submission_id": pointer["submission_id"],
                "path": (base / name).relative_to(root).as_posix(),
                "problems": [missing],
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


def _recorded_file(root: Path, folder: Path, name: object, label: str) -> Path:
    # Archive names are portable single components, never paths or NTFS stream names.
    if not isinstance(name, str) or not _ARCHIVED_NAME.fullmatch(name):
        raise ApplicationError(f"The {label} has an invalid archived filename.")
    try:
        return secure_workspace_path(root, folder, folder / name, label)
    except (WorkspaceStateError, OSError) as exc:
        raise ApplicationError(f"The {label} is unavailable at its recorded location.") from exc


def _recorded_json(path: Path, expected: str | None, label: str) -> dict[str, Any]:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ApplicationError(f"The {label} is missing or unreadable.") from exc
    if expected is not None and _sha256(raw) != expected:
        raise ApplicationError(f"The {label} has changed since it was recorded.")
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise ApplicationError(f"The {label} cannot be read.") from exc
    if not isinstance(data, dict):
        raise ApplicationError(f"The {label} cannot be read.")
    return data


def _read_submission_record(
    root: Path,
    folder: Path,
    application_id: str,
    submission_id: str,
    pointer: dict[str, str] | None,
) -> tuple[dict[str, Any], dict[str, str]]:
    path = _recorded_file(root, folder, "submission.json", "submission record")
    record = _recorded_json(path, pointer["sha256"] if pointer else None, "submission record")
    owner = record.get("application_id")
    # Older interrupted folders may have no application ID. Only linked records can be used for practice.
    if record.get("submission_id") != submission_id or (
        owner != application_id and (pointer is not None or owner is not None)
    ):
        raise ApplicationError("The submission record does not match this application and submission.")

    files = record.get("files")
    if not isinstance(files, list):
        raise ApplicationError("The submission record has no valid list of archived files.")
    hashes: dict[str, str] = {}
    names: set[str] = set()
    for item in files:
        if not isinstance(item, dict):
            raise ApplicationError("The submission record has invalid archived file metadata.")
        name, digest, size, origin = (item.get(key) for key in ("name", "sha256", "bytes", "from"))
        if (
            not isinstance(name, str)
            or not _ARCHIVED_NAME.fullmatch(name)
            or name.casefold() in names
            or not isinstance(digest, str)
            or not _DIGEST.fullmatch(digest)
            or type(size) is not int
            or size < 0
            or not isinstance(origin, str)
        ):
            raise ApplicationError("The submission record has invalid archived file metadata.")
        names.add(name.casefold())
        hashes[name] = digest

    resume = record.get("resume")
    if resume is not None and (
        not isinstance(resume, dict)
        or resume.get("kind") not in ("studio", "file")
        or not isinstance(resume.get("file"), str)
        or resume["file"] not in hashes
        or any(
            resume.get(key) is not None and not isinstance(resume[key], str)
            for key in ("label", "version_id")
        )
        or (
            resume.get("structure") is not None
            and (not isinstance(resume["structure"], str) or resume["structure"] not in hashes)
        )
    ):
        raise ApplicationError("The submission record has invalid résumé metadata.")
    if any(
        record.get(key) is not None and not isinstance(record[key], str)
        for key in ("note", "corrects", "submitted_on")
    ):
        raise ApplicationError("The submission record has invalid details.")
    return record, hashes


def recorded_resume_structure(
    root: Path, application_id: str, submission_id: str
) -> tuple[dict[str, Any], dict[str, Any], str]:
    """Load the verified résumé metadata and structure with the submission record hash."""
    application = find_application(root, application_id)
    pointer = submission_pointer(application, submission_id)
    base = application_folder(root, application["path"]) / SUBMISSIONS
    folder = base / pointer["folder"]
    record, hashes = _read_submission_record(root, folder, application_id, submission_id, pointer)
    resume = record.get("resume")
    if resume is None:
        raise ApplicationError("This submission has no résumé identified in its saved copy.")
    if not resume.get("structure"):
        raise ApplicationError(
            "This submission has no saved résumé outline or text for practice. "
            "Open the résumé PDF in the submission’s file list."
        )

    pdf_name = resume["file"]
    pdf = _recorded_file(root, folder, pdf_name, "archived résumé")
    try:
        with pdf.open("rb") as stream:
            actual_pdf = hashlib.file_digest(stream, "sha256").hexdigest()
    except OSError as exc:
        raise ApplicationError("The archived résumé is missing or unreadable.") from exc
    if actual_pdf != hashes[pdf_name]:
        raise ApplicationError("The archived résumé has changed since it was recorded.")

    structure_name = resume["structure"]
    structure = _recorded_file(root, folder, structure_name, "saved résumé structure")
    return (
        resume,
        _recorded_json(structure, hashes[structure_name], "saved résumé structure"),
        pointer["sha256"],
    )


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
