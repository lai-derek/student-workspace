"""Read-only curated and full-queue views for an external private workspace."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from student_workspace.state import (
    STATE_DIR,
    WorkspaceStateError,
    read_bytes,
    require_object,
    require_workspace,
    secure_workspace_path,
)

from .availability import load_availability
from .board import _item, applications_of
from .config import collector_dir
from .review import (
    OPPORTUNITY_ID,
    _validated_board,
)
from .text_search import TextSearch

_IMPORTED_DISPOSITIONS = {"promote", "defer", "dismiss", "duplicate"}
ENGAGEMENT_TYPES = (
    "internship",
    "co-op",
    "contract",
    "research",
    "fellowship",
    "program",
    "event",
    "full-time",
    "unknown",
)


def _has_imported_decision(record: dict[str, Any]) -> bool:
    review = record.get("review")
    return (
        isinstance(review, dict)
        and bool(review.get("reviewed_at"))
        and review.get("disposition") in _IMPORTED_DISPOSITIONS
    )


def _board_records(root: Path) -> dict[str, Any]:
    root, _ = require_workspace(root)
    path = secure_workspace_path(root, root / STATE_DIR, root / STATE_DIR / "board.json", "private board")
    return require_object(_validated_board(path)["opportunities"], "board.opportunities")


def _page(items: list[dict[str, Any]], offset: int, limit: int) -> dict[str, Any]:
    if offset < 0 or not 1 <= limit <= 200:
        raise WorkspaceStateError("offset must be non-negative and limit must be between 1 and 200")
    return {
        "total": len(items),
        "offset": offset,
        "limit": limit,
        "next_offset": offset + limit if offset + limit < len(items) else None,
        "items": items[offset : offset + limit],
    }


def _next_action(item: dict[str, Any]) -> str:
    if item["board_state"] == "active":
        if item["availability"] == "future-cycle":
            return "Recheck the official page and prepare for the next cycle."
        return "Recheck the official page, then decide whether to prepare an application."
    return "Investigate the official page and unresolved availability or eligibility facts."


def list_curated_home(root: Path, *, offset: int = 0, limit: int = 25) -> dict[str, Any]:
    """Show only imported review decisions that still call for user attention."""
    records = _board_records(root)
    availability = load_availability(root)
    applications = applications_of(root)
    reviewed_count = excluded = 0
    items: list[dict[str, Any]] = []
    for identifier, record in records.items():
        record_obj = require_object(record, f"board.{identifier}")
        item = _item(identifier, record_obj, applications)
        if not _has_imported_decision(record_obj):
            continue
        reviewed_count += 1
        if item["lane"] != "active" or item["board_state"] not in {"active", "research_needed"}:
            continue
        fit = availability.apply(record_obj.get("collector_snapshot") or {})
        # An application the student already started is theirs to finish or drop.
        if fit["excluded_by"] and item["application"] is None:
            excluded += 1
            continue
        items.append({**item, "next_action": _next_action(item), **fit})
    # The imported disposition drives the order. A recorded exact deadline only
    # orders promoted items within that group; public generic scores do not.
    items.sort(
        key=lambda item: (
            item["board_state"] != "active",
            item["exact_deadline"] or "9999-12-31",
            item["opportunity_id"],
        )
    )
    return {
        **_page(items, offset, limit),
        "reviewed_count": reviewed_count,
        "excluded_by_rules": excluded,
        "availability_notes": availability.notes,
    }


NO_COLLECTION = "No leads collected yet. Press Check for new roles; the first check takes about 10 minutes."


def default_manifest_path(root: Path) -> Path:
    """The workspace's collector export; callers may select another manifest."""
    root, _metadata = require_workspace(root)
    return collector_dir(root) / "output" / "export_manifest.json"


def load_current_queue(
    manifest_path: Path, *, filename: str = "review_queue.jsonl"
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Read the complete queue only when its exact artifact matches the manifest."""
    if filename not in {"review_queue.jsonl", "candidates.jsonl"}:
        raise WorkspaceStateError("unsupported public candidate artifact")
    try:
        manifest = json.loads(read_bytes(manifest_path).decode("utf-8"))
    except FileNotFoundError as exc:
        raise WorkspaceStateError(NO_COLLECTION) from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise WorkspaceStateError(f"current public export unavailable: {exc}") from exc
    manifest = require_object(manifest, "export manifest")
    generation = manifest.get("generation_id")
    if (
        not isinstance(generation, str)
        or len(generation) != 64
        or any(char not in "0123456789abcdef" for char in generation)
    ):
        raise WorkspaceStateError("export manifest has an invalid generation ID")
    files = manifest.get("files")
    if not isinstance(files, list):
        raise WorkspaceStateError("export manifest files must be an array")
    entries = [entry for entry in files if isinstance(entry, dict) and entry.get("filename") == filename]
    if len(entries) != 1:
        raise WorkspaceStateError(f"export manifest must identify exactly one {filename}")
    expected = entries[0].get("sha256")
    if not isinstance(expected, str) or len(expected) != 64:
        raise WorkspaceStateError("review queue manifest hash is invalid")
    try:
        payload = read_bytes(manifest_path.parent / filename)
    except OSError as exc:
        raise WorkspaceStateError(f"current review queue unavailable: {exc}") from exc
    if hashlib.sha256(payload).hexdigest() != expected:
        raise WorkspaceStateError("review queue hash does not match export manifest")
    candidates: list[dict[str, Any]] = []
    seen: set[str] = set()
    for number, line in enumerate(payload.splitlines(), 1):
        try:
            candidate = require_object(json.loads(line), f"review queue line {number}")
        except (ValueError, json.JSONDecodeError) as exc:
            raise WorkspaceStateError(f"review queue line {number} is invalid: {exc}") from exc
        identifier = candidate.get("opportunity_id")
        if not isinstance(identifier, str) or not OPPORTUNITY_ID.fullmatch(identifier) or identifier in seen:
            raise WorkspaceStateError(f"review queue line {number} has an invalid or repeated opportunity ID")
        seen.add(identifier)
        candidates.append(candidate)
    return manifest, candidates


def still_listed(candidate: dict[str, Any]) -> bool:
    """Whether the role is open as far as its sources say. All roles leaves out the rest."""
    return candidate.get("active") is not False and candidate.get("application_state") != "closed"


def explore_count(root: Path, manifest_path: Path) -> int | None:
    """Return the current Explore queue count without running personal screening."""
    from .adding import with_added
    from .screening import collection, screening_profile_exists

    try:
        personal = screening_profile_exists(root)
        _manifest, queue = collection(manifest_path) if personal else load_current_queue(manifest_path)
        return sum(map(still_listed, with_added(root, queue)))
    except WorkspaceStateError:
        return None


def list_explore(
    root: Path,
    manifest_path: Path,
    *,
    search: str | None = None,
    route: str | None = None,
    engagement_type: str | None = None,
    review_status: str | None = None,
    screening_state: str | None = None,
    lane: str | None = None,
    uncapped: bool = False,
    personalized: bool = True,
    offset: int = 0,
    limit: int = 25,
) -> dict[str, Any]:
    """Search every current queue lead, including ones absent from private review."""
    if route not in (None, "included", "research_needed", "excluded"):
        raise WorkspaceStateError("invalid collector route")
    if engagement_type is not None and engagement_type not in ENGAGEMENT_TYPES:
        raise WorkspaceStateError("invalid opportunity type")
    if review_status not in (None, "reviewed", "unreviewed"):
        raise WorkspaceStateError("review status must be reviewed or unreviewed")
    # Import locally: the screening module reuses manifest and board readers.
    from .screening import list_personal_feed, screening_profile_exists

    if personalized and screening_profile_exists(root):
        return list_personal_feed(
            root,
            manifest_path,
            state_filter=screening_state,
            lane=lane,
            search=search,
            uncapped=uncapped,
            route=route,
            engagement_type=engagement_type,
            review_status=review_status,
            offset=offset,
            limit=limit,
        )
    if screening_state or lane:
        raise WorkspaceStateError("Configure a screening profile before filtering personal screening.")
    manifest, queue = load_current_queue(manifest_path)
    from .adding import with_added

    queue = with_added(root, queue)
    records = _board_records(root)
    availability = load_availability(root)
    excluded = overlapping = 0
    reviewed_ids = {
        identifier
        for identifier, record in records.items()
        if isinstance(record, dict) and _has_imported_decision(record)
    }
    wanted = TextSearch(search)
    items: list[dict[str, Any]] = []
    reviewed_count = 0
    for candidate in queue:
        identifier = candidate["opportunity_id"]
        status = "reviewed" if identifier in reviewed_ids else "unreviewed"
        reviewed_count += status == "reviewed"
        fit = availability.apply(candidate)
        overlapping += bool(fit["plan_overlaps"])
        if fit["excluded_by"]:
            excluded += 1
            continue
        if not still_listed(candidate):
            continue
        if route and candidate.get("routing_state") != route:
            continue
        if engagement_type and candidate.get("engagement_type") != engagement_type:
            continue
        if review_status and status != review_status:
            continue
        if not wanted.matches(
            candidate.get(field)
            for field in ("opportunity_id", "title", "organization", "location_text", "description_excerpt")
        ):
            continue
        items.append({**candidate, "review_status": status, "on_board": identifier in records, **fit})
    items.sort(key=lambda item: item["opportunity_id"])
    items.sort(key=lambda item: str(item.get("first_seen") or ""), reverse=True)
    items.sort(key=lambda item: wanted.missing(item.get("title")))
    return {
        **_page(items, offset, limit),
        "queue_count": len(queue),
        "reviewed_count": reviewed_count,
        "unreviewed_count": len(queue) - reviewed_count,
        "generation_id": manifest["generation_id"],
        "generated_at": manifest.get("generated_at"),
        "overlapping_plans": overlapping,
        "excluded_by_rules": excluded,
        "availability_notes": availability.notes,
    }
