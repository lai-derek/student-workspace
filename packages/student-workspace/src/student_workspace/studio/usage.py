"""Which applications use a resume version, and whether an application's resume still exists.

An application links to a version; neither contains the other. These functions
only read both sides.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..applications import find_application, link_resume, list_applications
from .db import DB_RELATIVE
from .store import Studio, StudioError


def used_by(root: Path) -> dict[str, list[dict[str, Any]]]:
    """Version id -> the applications that link to it, including archived and closed ones."""
    result: dict[str, list[dict[str, Any]]] = {}
    for item in list_applications(root)["applications"]:
        if item["resume"]:
            result.setdefault(item["resume"]["version_id"], []).append(
                {key: item[key] for key in ("application_id", "title", "status", "path", "open")}
            )
    return result


def resume_label(version: dict[str, Any]) -> str:
    return f"{version['resume_name']} · {version['name']}"


def use_version(studio: Studio, application_id: str, version_id: str | None) -> dict[str, Any]:
    """Link this exact version to an application, or none. The resume itself is unchanged."""
    if version_id is None:
        return link_resume(studio.root, application_id, None)
    return link_resume(studio.root, application_id, version_id, resume_label(studio.version(version_id)))


def linked_resume(root: Path, application: dict[str, Any]) -> dict[str, Any] | None:
    """The application's resume link, and whether that version was deleted since."""
    link = application["resume"]
    if link is None:
        return None
    deleted = True
    label = link["label"]
    if (root / DB_RELATIVE).is_file():
        with Studio(root) as studio:
            row = studio.conn.execute(
                "SELECT r.name AS resume_name, v.name FROM versions v JOIN resumes r ON r.id = v.resume_id"
                " WHERE v.id = ?",
                (link["version_id"],),
            ).fetchone()
            if row is not None:
                deleted, label = False, resume_label(dict(row))
    return {**link, "label": label, "deleted": deleted}


def delete_version(studio: Studio, version_id: str, *, confirmed: bool = False) -> None:
    """Delete a version. One that an application uses needs the student's confirmation first."""
    users = used_by(studio.root).get(version_id, [])
    if users and not confirmed:
        names = ", ".join(item["title"] for item in users)
        raise StudioError(f"this version is used by {names}; confirm to delete it anyway")
    studio.delete_version(version_id)


def posting_text(studio: Studio, version: dict[str, Any], application_id: str | None) -> str:
    """The posting to check a resume against: the application's one copy, or the resume's own text."""
    if application_id is None:
        return str(version["posting_text"])
    posting = find_application(studio.root, application_id)["posting"]
    return str(posting["text"]) if posting else ""
