"""Opportunity Discovery's section of the app (the `student_workspace.web` interface).

The app serves these routes below `/api/tools/opportunity-discovery/`, behind its
own request checks. They call the same functions as the command line. Applications
are changed only through the app's application routes, which use the shared record.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Response
from pydantic import BaseModel
from student_workspace.agent_requests import ARTIFACT_TYPES
from student_workspace.state import WorkspaceStateError

from . import adding, outreach_web
from . import collection as collection_job
from .actions import (
    change_workspace_opportunity,
    list_workspace_history,
    mark_workspace_opportunity,
    purge_preview,
)
from .availability import load_availability
from .board import APPLICATION_STATUSES, BOARD_VIEWS, list_workspace_board
from .discovery import (
    ENGAGEMENT_TYPES,
    NO_COLLECTION,
    default_manifest_path,
    list_curated_home,
    list_explore,
)
from .handoff import opportunity_item, request_for_opportunity, requests_for_opportunity
from .home import dashboard, mark_visit
from .home_settings import HomeSettings, Window, save_settings, settings
from .screening import LANES, STATES, load_profile, screen_candidate, screening_profile_exists
from .tool_setup import daily_collection_status, set_daily_collection

INTERFACE_VERSION = 1
PAGE_SIZE = 25
REASON_CODES = ("already-applied", "not-relevant", "timing", "location", "other")
VIEWS = ("home", "active", "waiting", "dismissed", "history", "explore")


class ActionBody(BaseModel):
    reason_code: str | None = None
    reason_text: str | None = None
    wait_reason: str | None = None
    wait_until: str | None = None


class RequestBody(BaseModel):
    artifact_type: str
    request_text: str
    references: list[str] = []


class VisitBody(BaseModel):
    as_of: str


class DailyBody(BaseModel):
    enabled: bool


class ConfirmBody(BaseModel):
    confirm: str = ""


class LinkBody(BaseModel):
    link: str
    name: str | None = None


class CollectedBody(BaseModel):
    opportunity_id: str


class OriginalBody(BaseModel):
    text: str | None = None
    image_base64: str | None = None
    link: str | None = None


class FieldsBody(BaseModel):
    name: str
    organization: str | None = None
    location: str | None = None
    deadline: str | None = None
    deadline_time_zone: str | None = None
    engagement_type: str | None = None
    link: str | None = None


_EMPTY: dict[str, Any] = {"total": 0, "offset": 0, "limit": PAGE_SIZE, "next_offset": None, "items": []}
_SUMMARY = (
    *("queue_count", "reviewed_count", "unreviewed_count", "collection_count", "coverage"),
    *("opportunity_focus", "cap_exempt_programs", "hidden_by_cap", "personalized"),
)


def _choice(value: str | None, allowed: tuple[str, ...]) -> str | None:
    return value if value in allowed else None


def router(root: Path) -> APIRouter:
    api = APIRouter()
    api.include_router(outreach_web.router(root))

    def explore(**filters: Any) -> tuple[dict[str, Any] | None, str | None]:
        """Explore's page, or why there is none. Before the first collection it is empty, not broken."""
        try:
            return list_explore(root, default_manifest_path(root), **filters), None
        except WorkspaceStateError as exc:
            return None, str(exc)

    def summary(page: dict[str, Any] | None, error: str | None) -> dict[str, Any]:
        if page is None:
            return {"error": error, "not_collected": error == NO_COLLECTION, "queue_count": None}
        return {"error": None, "not_collected": False, **{key: page.get(key) for key in _SUMMARY}}

    def detail(identifier: str) -> dict[str, Any]:
        item = opportunity_item(root, identifier)
        item["requests"] = requests_for_opportunity(root, identifier)
        item["screening"] = None
        snapshot = adding.board_snapshots(root).get(identifier)
        if item["added"] and snapshot and screening_profile_exists(root):
            item["screening"] = screen_candidate(snapshot, load_profile(root))
        item["snapshot"] = snapshot
        item.update(load_availability(root).apply(snapshot or {}))
        item["added_text"] = adding.added_text(root, item)
        return item

    @api.get("/options")
    def options() -> dict[str, Any]:
        return {
            "views": VIEWS,
            "engagement_types": ENGAGEMENT_TYPES,
            "artifact_types": ARTIFACT_TYPES,
            "reason_codes": REASON_CODES,
            "statuses": APPLICATION_STATUSES,
            "screening_states": STATES,
            "lanes": LANES,
            "routes": ("included", "research_needed", "excluded"),
            "availability": ("open", "closed", "future-cycle", "unknown"),
            "board_states": ("active", "research_needed", "dismissed", "duplicate"),
        }

    @api.get("/counts")
    def counts() -> dict[str, Any]:
        result: dict[str, Any] = {
            view: list_workspace_board(root, view=view, limit=1)["total"]
            for view in BOARD_VIEWS
            if view != "all"
        }
        result["home"] = list_curated_home(root, limit=1)["total"]
        page, _error = explore(limit=1)
        result["explore"] = page["queue_count"] if page else None
        return result

    @api.get("/home")
    def home(window: Window | None = None) -> dict[str, Any]:
        return dashboard(root, window)

    @api.post("/home/visit")
    def home_visit(body: VisitBody) -> dict[str, bool]:
        mark_visit(root, body.as_of)
        return {"saved": True}

    @api.get("/home/settings")
    def get_home_settings() -> HomeSettings:
        return settings(root)

    @api.post("/home/settings")
    def set_home_settings(body: HomeSettings) -> HomeSettings:
        return save_settings(root, body)

    @api.post("/collection")
    def start_collection() -> dict[str, Any]:
        collection_job.start(root, force=True, auto_evaluate=True)
        return collection_job.status(root)

    @api.get("/collection")
    def collection_progress() -> dict[str, Any]:
        return collection_job.status(root)

    @api.get("/daily-collection")
    def daily() -> dict[str, Any]:
        return daily_collection_status(root)

    @api.post("/daily-collection")
    def set_daily(body: DailyBody) -> dict[str, Any]:
        set_daily_collection(root, body.enabled)
        return daily_collection_status(root)

    @api.get("/summary")
    def collection() -> dict[str, Any]:
        return summary(*explore(limit=1))

    @api.get("/items")
    def items(
        view: str = "home",
        offset: int = 0,
        search: str = "",
        availability: str | None = None,
        application_status: str | None = None,
        board_state: str | None = None,
        route: str | None = None,
        engagement_type: str | None = None,
        review_status: str | None = None,
        screening_state: str | None = None,
        lane: str | None = None,
        uncapped: bool = False,
        personalized: bool = True,
    ) -> dict[str, Any]:
        offset = max(0, offset)
        if view == "explore":
            page, error = explore(
                search=search.strip(),
                route=_choice(route, ("included", "research_needed", "excluded")),
                engagement_type=_choice(engagement_type, ENGAGEMENT_TYPES),
                review_status=_choice(review_status, ("reviewed", "unreviewed")),
                screening_state=_choice(screening_state, ("all", *STATES)),
                lane=_choice(lane, LANES),
                uncapped=uncapped,
                personalized=personalized,
                offset=offset,
                limit=PAGE_SIZE,
            )
            return {**(page or _EMPTY), "view": view, "summary": summary(page, error)}
        if view == "home":
            page = list_curated_home(root, offset=offset, limit=PAGE_SIZE)
        elif view in BOARD_VIEWS:
            page = list_workspace_board(
                root,
                view=view,
                search=search.strip() or None,
                availability=availability or None,
                application_status=application_status or None,
                board_state=board_state or None,
                offset=offset,
                limit=PAGE_SIZE,
            )
            # Every view marks what overlaps a plan, as Home and Explore do.
            plans = load_availability(root)
            records = adding.board_snapshots(root)
            for item in page["items"]:
                item.update(plans.apply(records.get(item["opportunity_id"], {})))
            page["availability_notes"] = plans.notes
        else:
            raise WorkspaceStateError(f"view must be one of {', '.join(VIEWS)}")
        return {**page, "view": view}

    @api.get("/history")
    def history() -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = list_workspace_history(root, limit=8)["events"]
        return events

    @api.get("/items/{identifier}")
    def item(identifier: str) -> dict[str, Any]:
        return detail(identifier)

    @api.post("/items/{identifier}/actions/{action}")
    def act(identifier: str, action: str, body: ActionBody) -> dict[str, Any]:
        code, text = (body.reason_code or "").strip() or None, (body.reason_text or "").strip() or None
        if code and code not in REASON_CODES:
            raise WorkspaceStateError("Invalid reason code")
        if action in {"done", "delete"}:
            mark_workspace_opportunity(root, identifier, action, reason_code=code, reason_text=text)
        elif action == "wait":
            change_workspace_opportunity(
                root, identifier, "wait", wait_reason=body.wait_reason, wait_until=body.wait_until or None
            )
        elif action in {"restore", "resume"}:
            change_workspace_opportunity(root, identifier, action)
        else:
            raise WorkspaceStateError("Unknown board action")
        return detail(identifier)

    @api.post("/items/{identifier}/requests")
    def request(identifier: str, body: RequestBody) -> dict[str, Any]:
        created = request_for_opportunity(
            root, identifier, body.artifact_type, body.request_text, references=tuple(body.references)
        )
        return {"request_path": created["request_path"], "item": detail(identifier)}

    @api.get("/items/{identifier}/forget")
    def forget_preview(identifier: str) -> dict[str, Any]:
        return purge_preview(root, identifier)

    @api.post("/items/{identifier}/forget")
    def forget(identifier: str, body: ConfirmBody) -> dict[str, Any]:
        if body.confirm != "FORGET":
            raise WorkspaceStateError("Type FORGET to confirm complete removal")
        return change_workspace_opportunity(root, identifier, "purge")

    # ---------- postings the student adds ----------

    @api.post("/add/link")
    def add_link(body: LinkBody) -> dict[str, Any]:
        return adding.add_link(root, body.link, name=body.name)

    @api.post("/add/collected")
    def add_collected(body: CollectedBody) -> dict[str, Any]:
        return adding.add_collected(root, body.opportunity_id)

    @api.get("/add/drafts")
    def drafts() -> list[dict[str, Any]]:
        return adding.list_drafts(root)

    @api.post("/add/drafts")
    def save_original(body: OriginalBody) -> dict[str, Any]:
        image = adding.decode_image(body.image_base64) if body.image_base64 else None
        return adding.save_original(root, text=body.text, image=image, link=body.link)

    @api.get("/add/drafts/{draft_id}/original")
    def original(draft_id: str) -> Response:
        path, media = adding.draft_file(root, draft_id)
        return Response(path.read_bytes(), media_type=media)

    @api.post("/add/drafts/{draft_id}/finish")
    def finish(draft_id: str, body: FieldsBody) -> dict[str, Any]:
        return adding.finish_draft(root, draft_id, body.model_dump(exclude_none=True))

    @api.post("/add/drafts/{draft_id}/discard")
    def discard(draft_id: str) -> dict[str, str]:
        adding.discard_draft(root, draft_id)
        return {"status": "ok"}

    @api.get("/items/{identifier}/original")
    def added_original(identifier: str) -> Response:
        path, media = adding.original_file(root, opportunity_item(root, identifier))
        return Response(path.read_bytes(), media_type=media)

    return api
