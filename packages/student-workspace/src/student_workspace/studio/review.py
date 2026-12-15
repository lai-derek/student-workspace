"""Reviewing an agent's wording before any of it is saved.

Each suggestion is shown with the wording it was based on, the current wording
(flagged if the bullet changed since), the changed words, the evidence the agent
cited (checked against the IDs it was given; missing citations are flagged), and
whether choosing it pushes the resume past one page. Use saves the wording and
selects it in this version; Keep saves it for later; Reject adds nothing. Choices
are kept in the request's `review.json`, beside the response, and a choice can be
changed: what Use did is undone if nothing changed the bullet since.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..agent_requests import request_folder
from ..application_checks import check_application_request
from ..state import WorkspaceStateError, atomic_json, workspace_lock
from .handoff import MAX_VARIANTS, TARGET_KIND, VARIANTS_FILE
from .markup import plain
from .render import Renderer
from .store import Studio, StudioError

CHOICES = ("use", "keep", "reject")
REVIEW_FILE = "review.json"
_renderer = Renderer()


def word_diff(before: str, after: str) -> list[dict[str, str]]:
    """The second text as segments marked same, added or removed, by word."""
    old, new = re.findall(r"\S+|\s+", before), re.findall(r"\S+|\s+", after)
    segments: list[dict[str, str]] = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if tag in ("replace", "delete"):
            segments.append({"change": "removed", "text": "".join(old[i1:i2])})
        if tag in ("replace", "insert"):
            segments.append({"change": "added", "text": "".join(new[j1:j2])})
        if tag == "equal":
            segments.append({"change": "same", "text": "".join(old[i1:i2])})
    return segments


def read_decisions(root: Path, request_path: str) -> dict[str, Any]:
    path = request_folder(root, request_path) / REVIEW_FILE
    if not path.is_file():
        return {}
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise WorkspaceStateError(f"{request_path}/{REVIEW_FILE} can't be read: {exc}") from exc
    decisions = document.get("decisions") if isinstance(document, dict) else None
    if not isinstance(decisions, dict):
        raise WorkspaceStateError(f"{request_path}/{REVIEW_FILE} has no decisions")
    return decisions


def save_decision(root: Path, request_path: str, key: str, decision: dict[str, Any] | None) -> None:
    with workspace_lock(root, "reviews"):
        decisions = read_decisions(root, request_path)
        if decision is None:
            decisions.pop(key, None)
        else:
            decisions[key] = {**decision, "decided_at": datetime.now(UTC).isoformat()}
        atomic_json(
            request_folder(root, request_path) / REVIEW_FILE,
            {"schema_version": "1.0", "decisions": decisions},
        )


def suggestion_key(bullet_id: str, text: str) -> str:
    return f"{bullet_id}:{hashlib.sha256(text.encode('utf-8')).hexdigest()[:16]}"


def _suggestions(studio: Studio, request_path: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    check = check_application_request(studio.root, request_path)
    if check["response_status"] != "drafted":
        raise StudioError(f"the request isn't answered yet ({check['response_status']})")
    if not check["valid"]:
        raise StudioError(
            "the request's response doesn't pass apply check: " + "; ".join(check["errors"][:3])
        )
    folder = request_folder(studio.root, request_path)
    target = json.loads((folder / "target.json").read_text(encoding="utf-8"))
    if target.get("kind") != TARGET_KIND:
        raise StudioError("this request wasn't made by the studio")
    try:
        document = json.loads((folder / VARIANTS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise StudioError(f"{VARIANTS_FILE} is missing or isn't valid JSON") from exc
    variants = document.get("variants") if isinstance(document, dict) else None
    if not isinstance(variants, list) or document.get("schema_version") != "1.0":
        raise StudioError(f'{VARIANTS_FILE} needs "schema_version": "1.0" and a variants list')
    return target, variants[:MAX_VARIANTS]


def wording_review(studio: Studio, request_path: str, version_id: str | None = None) -> dict[str, Any]:
    """Every suggestion in the answer, ready to review against one version (by default the request's)."""
    target, variants = _suggestions(studio, request_path)
    version_id = version_id or target["version_id"]
    version = studio.version(version_id)
    current = {
        bullet["id"]: bullet
        for section in version["sections"]
        for entry in section["entries"]
        for bullet in entry["bullets"]
    }
    given: dict[str, dict[str, Any]] = {}
    based_on: dict[str, dict[str, Any]] = {}
    for entry in target.get("entries", []):
        notes = {
            note["id"]: note for note in entry.get("evidence", []) if isinstance(note, dict) and "id" in note
        }
        for bullet in entry.get("bullets", []):
            own = {n["id"]: n for n in bullet.get("evidence", []) if isinstance(n, dict) and "id" in n}
            given[bullet["bullet_id"]] = {**notes, **own}
            based_on[bullet["bullet_id"]] = {"text": bullet["text"], "entry": entry.get("title")}
    decisions = read_decisions(studio.root, request_path)
    pages_now = _renderer.render(studio.render_data(version_id), version["template"]).pages
    rows = []
    for index, item in enumerate(variants):
        bullet_id = item.get("bullet_id") if isinstance(item, dict) else None
        text = item.get("text") if isinstance(item, dict) else None
        if (
            not isinstance(bullet_id, str)
            or bullet_id not in based_on
            or not isinstance(text, str)
            or not text.strip()
        ):
            rows.append(
                {
                    "index": index,
                    "problem": "the suggestion names a bullet that wasn't in the request, or has no text",
                }
            )
            continue
        cited = item.get("evidence", [])
        cited = [str(value) for value in cited] if isinstance(cited, list) else []
        allowed = given[bullet_id]
        now = current.get(bullet_id)
        original = based_on[bullet_id]["text"]
        rows.append(
            {
                "index": index,
                "key": suggestion_key(bullet_id, text.strip()),
                "bullet_id": bullet_id,
                "entry": based_on[bullet_id]["entry"],
                "based_on": original,
                "current": now["text"] if now else None,
                "in_version": now is not None,
                "conflict": now is not None and now["text"] != original,
                "proposed": text.strip(),
                "diff": word_diff(plain(now["text"] if now else original), plain(text.strip())),
                "evidence": [
                    {"id": note_id, "title": allowed[note_id]["title"], "body": allowed[note_id]["body"]}
                    for note_id in cited
                    if note_id in allowed
                ],
                "unknown_evidence": [note_id for note_id in cited if note_id not in allowed],
                "no_evidence": not cited,
                "pages_if_used": _pages_with(studio, version_id, version, bullet_id, text.strip())
                if now
                else None,
                "decision": decisions.get(suggestion_key(bullet_id, text.strip())),
            }
        )
    return {
        "request_path": request_path,
        "version_id": version_id,
        "version": version["name"],
        "resume_name": version["resume_name"],
        "section": target.get("section"),
        "pages_now": pages_now,
        "rows": rows,
    }


def _pages_with(studio: Studio, version_id: str, version: dict[str, Any], bullet_id: str, text: str) -> int:
    data = studio.render_data(version_id)
    for section in data["sections"]:
        for entry in section["entries"]:
            for bullet in entry["bullets"]:
                if bullet["id"] == bullet_id:
                    bullet.update(text=text, raw=None)
    return _renderer.render(data, version["template"]).pages


def choose(
    studio: Studio, request_path: str, key: str, choice: str, version_id: str | None = None
) -> dict[str, Any]:
    """Use, Keep or Reject one suggestion. Choosing again replaces the earlier choice."""
    if choice not in CHOICES:
        raise StudioError(f"choose one of {', '.join(CHOICES)}")
    # Serialize version changes and decisions from multiple sections of a tailored proposal.
    with workspace_lock(studio.root, "application-drafting"):
        review = wording_review(studio, request_path, version_id)
        row = next((row for row in review["rows"] if row.get("key") == key), None)
        if row is None:
            raise StudioError("that suggestion isn't in this request")
        target, _ = _suggestions(studio, request_path)
        if target.get("tailored"):
            _choose_tailored(studio, request_path, key, row, choice, review, target)
        else:
            apply_choice(studio, request_path, key, row, choice, review["version_id"])
        return wording_review(studio, request_path, review["version_id"])


def _choose_tailored(
    studio: Studio,
    request_path: str,
    key: str,
    row: dict[str, Any],
    choice: str,
    review: dict[str, Any],
    target: dict[str, Any],
) -> None:
    from .handoff import requests_for
    from .tailoring import _layout_checks

    version_id, bullet_id = review["version_id"], row["bullet_id"]
    if version_id != target["version_id"] or not row["in_version"]:
        raise StudioError("Review this suggestion on the version made for this proposal.")
    decision = {
        "choice": choice,
        "bullet_id": bullet_id,
        "version_id": version_id,
        "proposed": row["proposed"],
    }
    previous = row["decision"]
    expected = row["proposed"] if previous and previous["choice"] == "use" else row["based_on"]
    with studio.transaction():
        current = studio._version_bullet(version_id, bullet_id)
        if studio._effective_text(current) != expected or current["hidden"]:
            raise StudioError("This bullet changed after the proposal. Review its current wording in Studio.")
        if choice == "use":
            studio.edit_bullet(version_id, bullet_id, row["proposed"])
            studio.set_wording_lock(version_id, bullet_id, True)
        elif previous and previous["choice"] == "use":
            studio.edit_bullet(version_id, bullet_id, row["based_on"])
        pending = any(
            other.get("key") != key and not other["decision"] for other in review["rows"] if other.get("key")
        )
        if not pending:
            pending = any(
                _tailored_pending(studio, request["request_path"])
                for request in requests_for(studio, version_id)
                if request["request_path"] != request_path
            )
        if not pending:
            checks, _ = _layout_checks(studio.render_data(version_id), studio.version(version_id)["template"])
            if checks["errors"]:
                raise StudioError(checks["errors"][0])
    save_decision(studio.root, request_path, key, decision)


def _tailored_pending(studio: Studio, request_path: str) -> bool:
    folder = request_folder(studio.root, request_path)
    target = json.loads((folder / "target.json").read_text(encoding="utf-8"))
    if not target.get("tailored"):
        return False
    _, variants = _suggestions(studio, request_path)
    decisions = read_decisions(studio.root, request_path)
    return any(suggestion_key(row["bullet_id"], row["text"]) not in decisions for row in variants)


def apply_choice(
    studio: Studio, request_path: str, key: str, row: dict[str, Any], choice: str, version_id: str
) -> None:
    """Save one suggestion for a bullet (row: bullet_id, proposed, in_version, decision) as chosen.

    Also used by the document review for an agent comment on a Studio resume.
    """
    if choice not in CHOICES:
        raise StudioError(f"choose one of {', '.join(CHOICES)}")
    request_id = request_folder(studio.root, request_path).name
    previous = row["decision"]
    with studio.transaction():
        if previous:
            _undo(studio, version_id, row, previous)
        decision: dict[str, Any] = {
            "choice": choice,
            "bullet_id": row["bullet_id"],
            "version_id": version_id,
            "proposed": row["proposed"],
        }
        if choice in ("use", "keep"):
            existed = studio.conn.execute(
                "SELECT id FROM bullet_variants WHERE bullet_id = ? AND text = ?",
                (row["bullet_id"], row["proposed"]),
            ).fetchone()
            variant_id = studio.add_variant(
                row["bullet_id"], row["proposed"], source="ai", request_id=request_id
            )
            decision.update(variant_id=variant_id, created_variant=existed is None)
        if choice == "use":
            if not row["in_version"]:
                raise StudioError("that bullet isn't in this version")
            before = studio._version_bullet(version_id, row["bullet_id"])
            decision["before"] = {
                "variant_id": before["variant_id"],
                "override_text": before["override_text"],
                "raw_typst": before["raw_typst"],
            }
            studio.choose_variant(version_id, row["bullet_id"], decision["variant_id"])
    save_decision(studio.root, request_path, key, decision)


def _undo(studio: Studio, version_id: str, row: dict[str, Any], previous: dict[str, Any]) -> None:
    """Put back what an earlier choice did, if nothing changed the bullet since."""
    variant_id = previous.get("variant_id")
    if previous.get("choice") == "use" and previous.get("version_id") == version_id:
        current = studio._version_bullet(version_id, row["bullet_id"])
        before = previous.get("before") or {}
        if current["variant_id"] == variant_id and current["override_text"] is None:
            studio.conn.execute(
                "UPDATE version_bullets SET variant_id = ?, override_text = ?, raw_typst = ?"
                " WHERE version_id = ? AND bullet_id = ?",
                (
                    before.get("variant_id"),
                    before.get("override_text"),
                    before.get("raw_typst"),
                    version_id,
                    row["bullet_id"],
                ),
            )
    if variant_id and previous.get("created_variant"):
        in_use = studio.conn.execute(
            "SELECT 1 FROM version_bullets WHERE variant_id = ?", (variant_id,)
        ).fetchone()
        if in_use is None:
            studio.delete_variant(variant_id)


def undo_run_choice(root: Path, request_path: str, key: str, decision: dict[str, Any]) -> None:
    """Reverse a run's saved variant while leaving newer edits and selections in place."""
    version_id = decision["version_id"]
    bullet_id = decision["bullet_id"]
    variant = decision.get("variant_id")
    with Studio(root) as studio, studio.transaction():
        if decision["choice"] == "use":
            current = studio._version_bullet(version_id, bullet_id)
            if (
                current["variant_id"] != variant
                or current["override_text"] is not None
                or current["raw_typst"] is not None
                or current["variant_text"] != decision["proposed"]
            ):
                raise StudioError("The selected wording changed since this proposal was used.")
        if decision.get("created_variant"):
            used_elsewhere = studio.conn.execute(
                "SELECT 1 FROM version_bullets WHERE variant_id = ? AND (? != 'use' OR version_id != ?)",
                (variant, decision["choice"], version_id),
            ).fetchone()
            if used_elsewhere:
                raise StudioError("The saved wording was selected since this proposal was reviewed.")
        _undo(studio, version_id, {"bullet_id": bullet_id}, decision)
    save_decision(root, request_path, key, None)
