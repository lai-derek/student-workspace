"""Stable read model for an explicitly selected private workspace board.

Application status lives in the shared application record (`student_workspace.applications`),
which the board only reads. The board keeps facts about the opportunity, plus Done,
Waiting and Delete. Pipeline values an older version saved on the board are ignored.
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Any

from student_workspace.applications import STATUSES, for_opportunity, list_applications
from student_workspace.state import (
    STATE_DIR,
    STATE_SCHEMA_VERSION,
    WorkspaceStateError,
    require_object,
    require_workspace,
    secure_workspace_path,
)

from .review import (
    OPPORTUNITY_ID,
    _validated_board,
)

BOARD_VIEWS = ("active", "waiting", "dismissed", "history", "all")
WAITING_STATUSES = frozenset({"submitted", "interview"})
APPLICATION_STATUSES = STATUSES


def _lane(record: dict[str, Any], user_state: dict[str, Any], application: dict[str, Any] | None) -> str:
    status = user_state.get("status", "unreviewed")
    waiting = require_object(user_state.get("waiting", {}), "user_state.waiting")
    if status == "delete" or record.get("board_state") in {"dismissed", "duplicate"}:
        return "dismissed"
    if status == "done":
        return "history"
    if application is not None and not application["open"]:
        return "history"
    if waiting.get("active") is True or (application and application["status"] in WAITING_STATUSES):
        return "waiting"
    # An offer still needs something from the student, so it stays in view.
    return "active"


def board_deadline(facts: dict[str, Any], collector: dict[str, Any]) -> dict[str, Any] | None:
    """The verified deadline first, otherwise the one the source states, labeled as such."""
    for value, zone, source in (
        (facts.get("exact_deadline"), None, "verified"),
        (collector.get("stated_deadline"), collector.get("deadline_timezone"), "stated"),
    ):
        if not isinstance(value, str) or not value:
            continue
        zone = zone if isinstance(zone, str) and zone != "unknown" else None
        try:
            if len(value) == 10:
                return {
                    "date": date.fromisoformat(value).isoformat(),
                    "time": None,
                    "time_zone": zone,
                    "source": source,
                }
            moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            continue
        offset = moment.strftime("%z")
        return {
            "date": moment.date().isoformat(),
            "time": moment.strftime("%H:%M"),
            "time_zone": zone or (f"UTC{offset[:3]}:{offset[3:5]}" if offset else None),
            "source": source,
        }
    return None


def applications_of(root: Path) -> dict[str, Any]:
    """The shared application records, read once for a page of board items."""
    return list_applications(root)


def _item(opportunity_id: str, record: dict[str, Any], applications: dict[str, Any]) -> dict[str, Any]:
    if not OPPORTUNITY_ID.fullmatch(opportunity_id) or record.get("opportunity_id") != opportunity_id:
        raise WorkspaceStateError(f"board record identity mismatch for {opportunity_id}")
    collector = require_object(record.get("collector_snapshot", {}), "collector_snapshot")
    facts = require_object(record.get("verified_facts", {}), "verified_facts")
    review = require_object(record.get("review", {}), "review")
    user_state = require_object(record.get("user_state", {}), "user_state")
    found = for_opportunity(applications, opportunity_id)
    application = found["application"]
    return {
        "opportunity_id": opportunity_id,
        "lane": _lane(record, user_state, application),
        "title": collector.get("title"),
        "organization": collector.get("organization"),
        "canonical_url": collector.get("canonical_url"),
        "official_url": facts.get("official_url"),
        "board_state": record.get("board_state"),
        "updated_at": record.get("updated_at"),
        "routing_state": collector.get("routing_state"),
        "availability": facts.get("availability", "unknown"),
        "exact_deadline": facts.get("exact_deadline"),
        "deadline": board_deadline(facts, collector),
        "application_status": application["status"] if application else "not-started",
        "application": application
        and {
            key: application[key] for key in ("application_id", "title", "status", "path", "open", "archived")
        },
        "earlier_applications": [
            {key: item[key] for key in ("application_id", "title", "status", "path")}
            for item in found["earlier"]
        ],
        "application_error": found["error"],
        "added": record.get("added"),
        "user_status": user_state.get("status", "unreviewed"),
        "waiting": user_state.get("waiting", {"active": False}),
        "duplicate_of": record.get("duplicate_of"),
        "verified_facts": facts,
        "eligibility": require_object(record.get("eligibility", {}), "eligibility"),
        "review": review,
        "user_state": user_state,
        "provenance": collector.get("provenance", []),
        "collector_custom": require_object(collector.get("custom", {}), "collector_snapshot.custom"),
        "custom": require_object(record.get("custom", {}), "record.custom"),
    }


def list_workspace_board(
    root: Path,
    *,
    view: str = "active",
    board_state: str | None = None,
    user_status: str | None = None,
    application_status: str | None = None,
    availability: str | None = None,
    search: str | None = None,
    offset: int = 0,
    limit: int = 50,
    include_posting_details: bool = False,
) -> dict[str, Any]:
    """Read a deterministic page, optionally with posting metadata for record selection."""
    if view not in BOARD_VIEWS:
        raise WorkspaceStateError(f"view must be one of {BOARD_VIEWS}")
    if (
        not isinstance(offset, int)
        or isinstance(offset, bool)
        or offset < 0
        or not isinstance(limit, int)
        or isinstance(limit, bool)
        or not 1 <= limit <= 200
    ):
        raise WorkspaceStateError("offset must be non-negative and limit must be between 1 and 200")
    root, _metadata = require_workspace(root)
    board_path = secure_workspace_path(
        root, root / STATE_DIR, root / STATE_DIR / "board.json", "private board"
    )
    board = _validated_board(board_path)
    opportunities = require_object(board["opportunities"], "board.opportunities")
    needle = search.casefold().strip() if search else None
    search_fields: tuple[str, ...] = ("opportunity_id", "title", "organization")
    posting_fields = ("location_text", "provider_req_id")
    if include_posting_details:
        search_fields += posting_fields
    applications = applications_of(root)
    items: list[dict[str, Any]] = []
    for opportunity_id in sorted(opportunities):
        item = _item(
            opportunity_id, require_object(opportunities[opportunity_id], "board opportunity"), applications
        )
        if view != "all" and item["lane"] != view:
            continue
        if board_state is not None and item["board_state"] != board_state:
            continue
        if user_status is not None and item["user_status"] != user_status:
            continue
        if application_status is not None and item["application_status"] != application_status:
            continue
        if availability is not None and item["availability"] != availability:
            continue
        if include_posting_details:
            collector = opportunities[opportunity_id].get("collector_snapshot", {})
            item.update({key: collector.get(key) for key in posting_fields})
        if needle and not any(needle in str(item[key] or "").casefold() for key in search_fields):
            continue
        items.append(item)
    # Saved (the Active list) shows what a review promoted before what still needs research.
    items.sort(key=lambda item: item["board_state"] != "active")
    total = len(items)
    return {
        "schema_version": STATE_SCHEMA_VERSION,
        "workspace": str(root),
        "view": view,
        "filters": {
            "board_state": board_state,
            "user_status": user_status,
            "application_status": application_status,
            "availability": availability,
            "search": search,
        },
        "total": total,
        "offset": offset,
        "limit": limit,
        "next_offset": offset + limit if offset + limit < total else None,
        "items": items[offset : offset + limit],
    }
