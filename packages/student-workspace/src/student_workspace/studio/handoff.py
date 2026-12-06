""" "Ask the AI" for one section: an agent request whose answer is reviewed in `review.py`.

The studio doesn't call any AI. It writes a normal agent request (the same
mechanism as `student-workspace apply`) whose target snapshot holds the
section's bullets and their ids. The student's own agent writes
`drafts/variants.json` and `response.json`. Nothing is saved to the library until
the student reviews each suggestion.
"""

from __future__ import annotations

from typing import Any

from ..agent_requests import create_request, requests_linked_to
from ..applications import find_application
from .store import Studio, StudioError, _text
from .usage import posting_text

TARGET_KIND = "studio-section"
VARIANTS_FILE = "drafts/variants.json"
MAX_VARIANTS = 200


def _evidence(note: dict[str, Any]) -> dict[str, Any]:
    return {"id": note["id"], "title": note["title"], "body": note["body"]}


def section_target(
    studio: Studio,
    version_id: str,
    section_id: str,
    *,
    application_id: str | None = None,
) -> dict[str, Any]:
    """The existing handoff and in-app wording review use the same section snapshot."""
    version = studio.version(version_id)
    section = next((s for s in version["sections"] if s["id"] == section_id), None)
    if section is None:
        raise StudioError("section not found in this version")
    return {
        "kind": TARGET_KIND,
        "id": section_id,
        "url": None,
        "version_id": version_id,
        "version": version["name"],
        "section": section["title"],
        "entries": [
            {
                "entry_id": entry["id"],
                "title": entry["title"],
                "subtitle": entry["subtitle"],
                "bullets": [
                    {
                        "bullet_id": b["id"],
                        "text": b["text"],
                        "evidence": [_evidence(n) for n in b["evidence"]],
                    }
                    for b in entry["bullets"]
                    if not b["hidden"]
                ],
                "evidence": [_evidence(n) for n in entry["evidence"]],
            }
            for entry in section["entries"]
            if not entry["hidden"]
        ],
        "posting_excerpt": posting_text(studio, version, application_id)[:3000],
    }


def ask_ai(
    studio: Studio,
    version_id: str,
    section_id: str,
    instruction: str,
    *,
    application_id: str | None = None,
    references: tuple[str, ...] = (),
    target: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Ask about one section, optionally for an application, whose posting the request then uses."""
    instruction = _text(instruction, "request", limit=1500)
    if target is None:
        target = section_target(studio, version_id, section_id, application_id=application_id)
    links = [{"kind": "resume", "id": version_id}]
    if application_id is not None:
        links.append({"kind": "application", "id": application_id})
        opportunity = find_application(studio.root, application_id)["opportunity_id"]
        if opportunity:
            links.append({"kind": "opportunity", "id": opportunity})
    request_text = (
        "Application Studio: suggest alternative wordings for the bullets in the "
        f'"{target["section"]}" section of {target["version"]}.\n\n'
        f"What the student asked: {instruction}\n\n"
        "The section's bullets and their ids are in target.json. Write drafts/variants.json as\n"
        '{"schema_version": "1.0", "variants": '
        '[{"bullet_id": "<id from target.json>", "text": "<wording>", "evidence": ["<evidence id>"]}]}\n'
        "with up to three variants per bullet. Keep each claim within what the evidence supports, and "
        "list in evidence the ids from target.json (the entry's or the bullet's) that support it. "
        "Text may use **bold**, *italic* and [text](url). Then write response.json with status "
        '"drafted" and artifacts [{"path": "drafts/variants.json", "kind": "draft"}], and run the apply '
        "check. The student reviews each suggestion in the app; nothing is saved before that, and you "
        "don't edit any resume files."
    )
    return create_request(studio.root, target, "resume", request_text, links=links, references=references)


def requests_for(studio: Studio, version_id: str) -> list[dict[str, Any]]:
    """This version's studio requests (newest first) and whether each has an answer."""
    rows = []
    for item in requests_linked_to(studio.root, "resume", version_id):
        target = item["target"]
        if target.get("kind") != TARGET_KIND:
            continue
        imported = studio.conn.execute(
            "SELECT COUNT(*) FROM bullet_variants WHERE request_id = ?", (item["request_id"],)
        ).fetchone()[0]
        rows.append(
            {
                "request_path": item["path"],
                "request_id": item["request_id"],
                "section": target.get("section"),
                "status": item["response_status"],
                "created_at": item["created_at"],
                "imported_variants": imported,
            }
        )
    return rows
