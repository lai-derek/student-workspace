"""Which applications use a resume version, and whether an application's resume still exists.

An application links to a version; neither contains the other. These functions
only read both sides.
"""

from __future__ import annotations

from collections.abc import Iterable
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


def version_labels(root: Path, version_ids: Iterable[str]) -> dict[str, str]:
    """Current `resume · version` labels for any of `version_ids` that still exist in Studio."""
    unique = list(dict.fromkeys(vid for vid in version_ids if vid))
    if not unique or not (root / DB_RELATIVE).is_file():
        return {}
    labels: dict[str, str] = {}
    with Studio(root) as studio:
        for start in range(0, len(unique), 500):
            chunk = unique[start : start + 500]
            placeholders = ", ".join("?" for _ in chunk)
            rows = studio.conn.execute(
                "SELECT v.id, r.name AS resume_name, v.name"
                " FROM versions v JOIN resumes r ON r.id = v.resume_id"
                f" WHERE v.id IN ({placeholders})",
                chunk,
            ).fetchall()
            for row in rows:
                labels[row["id"]] = resume_label(dict(row))
    return labels


def linked_resume(
    root: Path,
    application: dict[str, Any],
    *,
    labels: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    """The application's resume link, and whether that version was deleted since."""
    link = application["resume"]
    if link is None:
        return None
    if labels is None:
        labels = version_labels(root, [link["version_id"]])
    live = labels.get(link["version_id"])
    if live is not None:
        return {**link, "label": live, "deleted": False}
    return {**link, "label": link["label"], "deleted": True}


def delete_version(studio: Studio, version_id: str, *, confirmed: bool = False) -> None:
    """Delete a version. One that an application uses needs the student's confirmation first."""
    users = used_by(studio.root).get(version_id, [])
    if users and not confirmed:
        names = ", ".join(item["title"] for item in users)
        raise StudioError(f"this version is used by {names}; confirm to delete it anyway")
    studio.delete_version(version_id)


def delete_resume(studio: Studio, resume_id: str, *, confirmed: bool = False) -> None:
    """Delete a résumé. One that an application uses needs the student's confirmation first."""
    users = used_by(studio.root)
    versions = [v["id"] for r in studio.resumes() if r["id"] == resume_id for v in r["versions"]]
    names = ", ".join(dict.fromkeys(item["title"] for v in versions for item in users.get(v, [])))
    if names and not confirmed:
        raise StudioError(f"This résumé is used by {names}. Confirm to delete it anyway.")
    studio.delete_resume(resume_id)


def posting_text(studio: Studio, version: dict[str, Any], application_id: str | None) -> str:
    """The posting to check a resume against: the application's one copy, or the resume's own text."""
    if application_id is None:
        return str(version["posting_text"])
    posting = find_application(studio.root, application_id)["posting"]
    return str(posting["text"]) if posting else ""
