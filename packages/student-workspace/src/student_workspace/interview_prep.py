"""Offline practice material derived from one verified, recorded résumé."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, TypedDict

from .applications import ApplicationError
from .studio.markup import plain
from .submissions import recorded_resume_structure


class RecallSection(TypedDict):
    title: str
    entries: list[str]


class OutlineRecall(TypedDict):
    kind: Literal["outline"]
    sections: list[RecallSection]


class LineRecall(TypedDict):
    kind: Literal["lines"]
    lines: list[str]
    corrected: bool


def _objects(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise ApplicationError("The saved résumé outline is incomplete or unreadable.")
    return value


def _label(value: object) -> str:
    if not isinstance(value, str) or not (label := plain(value).strip()):
        raise ApplicationError("The saved résumé outline has a missing title.")
    return label


def fingerprint(value: object) -> str:
    encoded = json.dumps(value, ensure_ascii=True, sort_keys=True).encode("ascii")
    return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True)
class PracticeArchive:
    structure: dict[str, Any]
    record_hash: str

    def target_id(self, position: tuple[int, ...]) -> str:
        return fingerprint((self.record_hash, position))


def verified_archive(root: Path, application_id: str, submission_id: str) -> PracticeArchive:
    resume, structure, record_hash = recorded_resume_structure(root, application_id, submission_id)
    if structure.get("schema_version") != "1.0":
        raise ApplicationError("This submission uses a résumé structure this version of the app can't read.")

    if resume.get("kind") == "studio" and structure.get("kind") == "studio":
        if not resume.get("version_id") or resume["version_id"] != structure.get("version_id"):
            raise ApplicationError("The saved outline does not match the recorded résumé version.")
        return PracticeArchive(structure, record_hash)
    if (
        resume.get("kind") == "file"
        and structure.get("kind") == "text"
        and structure.get("file") == resume["file"]
    ):
        return PracticeArchive(structure, record_hash)
    raise ApplicationError("The saved structure does not match the recorded résumé.")


def recall_material(root: Path, application_id: str, submission_id: str) -> OutlineRecall | LineRecall:
    structure = verified_archive(root, application_id, submission_id).structure
    if structure["kind"] == "studio":
        sections: list[RecallSection] = [
            {
                "title": _label(section.get("title")),
                "entries": [_label(entry.get("title")) for entry in _objects(section.get("entries"))],
            }
            for section in _objects(structure.get("sections"))
        ]
        skills = _objects(structure.get("skills"))
        if skills:
            heading = "Technical Skills" if structure.get("template") == "jake" else "Skills"
            sections.append({"title": heading, "entries": [_label(row.get("label")) for row in skills]})
        if not sections:
            raise ApplicationError("The archived résumé has no sections or entries to recall.")
        return {"kind": "outline", "sections": sections}

    lines, corrected = structure.get("lines"), structure.get("corrected")
    if not isinstance(lines, list) or not all(isinstance(line, str) for line in lines):
        raise ApplicationError("The saved résumé lines are incomplete or unreadable.")
    if not lines or not any(line.strip() for line in lines):
        raise ApplicationError(
            "This PDF has no saved text for practice. It may be a scan. "
            "Open the PDF in the submission’s file list."
        )
    return {
        "kind": "lines",
        "lines": [line.strip() for line in lines if line.strip()],
        "corrected": corrected is True,
    }
