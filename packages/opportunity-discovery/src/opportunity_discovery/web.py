"""Opportunity Discovery's section of the app (the `student_workspace.web` interface).

The app serves these routes below `/api/tools/opportunity-discovery/`, behind its
own request checks. They call the same functions as the command line. Applications
are changed only through the app's application routes, which use the shared record.
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Callable
from concurrent.futures import Future
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from threading import Event, Lock, Thread
from typing import Any

from anyio import CapacityLimiter, to_thread
from fastapi import APIRouter, Response
from pydantic import BaseModel
from student_workspace.agent_requests import ARTIFACT_TYPES
from student_workspace.context import tool_records
from student_workspace.state import STATE_DIR, WorkspaceStateError, state_file

from . import adding, elsewhere, finder, finder_web, outreach_web, screening_worker
from . import collection as collection_job
from . import home as home_module
from .actions import (
    change_workspace_opportunity,
    list_workspace_history,
    mark_workspace_opportunity,
    purge_preview,
)
from .availability import load_availability
from .board import APPLICATION_STATUSES, BOARD_VIEWS, applications_of, list_workspace_board
from .config import COLLECTOR_STATE
from .discovery import ENGAGEMENT_TYPES, NO_COLLECTION, default_manifest_path
from .extraction import reliable_pay, work_summary
from .handoff import opportunity_item, request_for_opportunity, requests_for_opportunity
from .home import dashboard, mark_visit
from .home_settings import HomeSettings, Window, save_settings, settings
from .screening import LANES, STATES, load_profile, screen_candidate, screening_profile_exists, set_stage
from .tool_setup import daily_collection_status, set_daily_collection

INTERFACE_VERSION = 1
PAGE_SIZE = 25
REASON_CODES = ("already-applied", "not-relevant", "timing", "location", "other")
VIEWS = ("recommended", "active", "waiting", "dismissed", "history", "explore")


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


class StageBody(BaseModel):
    stage: str | None


class DailyBody(BaseModel):
    enabled: bool


class ConfirmBody(BaseModel):
    confirm: str = ""


class LinkBody(BaseModel):
    link: str
    name: str | None = None


class ReferenceBody(BaseModel):
    origin: str
    company: str
    role: str | None = None
    link: str | None = None
    deadline: str | None = None
    notes: str | None = None


class DeadlineChoice(BaseModel):
    choice: str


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


def _file_stamp(path: Path) -> tuple[int, int, int, int] | None:
    try:
        st = path.lstat()
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_ino)


def _explore_state_stamp(root: Path, manifest_path: Path) -> tuple[Any, ...]:
    state_dir = root / STATE_DIR
    try:
        rules_path = state_file(root, "opportunity-discovery", "recommendation-rules.json")
        rules_stamp = _file_stamp(rules_path)
    except WorkspaceStateError:
        rules_stamp = None
    try:
        tools = tool_records(root)
        tools_stamp: Any = (
            tuple(
                (r["tool"], r["id"], r["kind"], r["status"], r["title"], str(r["details"]))
                for r in tools["records"]
            ),
            tuple((u["tool"], u["error"]) for u in tools["unavailable"]),
        )
    except WorkspaceStateError:
        tools_stamp = None
    try:
        apps = applications_of(root)
        apps_stamp: Any = (
            tuple(
                (a["application_id"], a["opportunity_id"], a["archived"], a["status"], a["updated_at"])
                for a in apps["applications"]
            ),
            tuple((p["path"], p["error"], p["opportunity_id"]) for p in apps["problems"]),
            len(apps["duplicates"]),
        )
    except WorkspaceStateError:
        apps_stamp = None
    return (
        _file_stamp(manifest_path),
        _file_stamp(manifest_path.parent / "candidates.jsonl"),
        _file_stamp(manifest_path.parent / "review_queue.jsonl"),
        _file_stamp(state_dir / "screening-profile.json"),
        _file_stamp(state_dir / "board.json"),
        rules_stamp,
        tools_stamp,
        apps_stamp,
        datetime.now(UTC).strftime("%Y-%m-%dT%H:%M"),
    )


_ExploreResult = tuple[dict[str, Any] | None, str | None]
_DEFAULT_DASHBOARD = dashboard
_DASHBOARD_KEYS = (
    "items",
    "window",
    "baseline",
    "as_of",
    "collection",
    "evaluation",
    "evaluation_failure",
    "auto_evaluate",
    "errors",
    "follow_ups",
    "drafts",
)


def _collector_file_stamp(root: Path, subdir: str, filename: str) -> tuple[int, int, int, int] | None:
    try:
        return _file_stamp(state_file(root, subdir, filename))
    except WorkspaceStateError:
        return None


def _recommendations_state_stamp(root: Path, manifest_path: Path) -> tuple[Any, ...]:
    return (
        _explore_state_stamp(root, manifest_path),
        _collector_file_stamp(root, COLLECTOR_STATE, "home-settings.json"),
        _collector_file_stamp(root, COLLECTOR_STATE, "home-visit.json"),
        _collector_file_stamp(root, COLLECTOR_STATE, "home-evaluations.json"),
        _collector_file_stamp(root, COLLECTOR_STATE, "outreach.json"),
        _collector_file_stamp(root, f"{COLLECTOR_STATE}/output", "run_summary.json"),
        _collector_file_stamp(root, f"{COLLECTOR_STATE}/data", "opdisc.sqlite3"),
        _collector_file_stamp(root, f"{COLLECTOR_STATE}/data", "opdisc.sqlite3-wal"),
        home_module._default_now().strftime("%Y-%m-%dT%H:%M"),
    )


def _effective_window(root: Path, window: Window | None) -> Window | None:
    if window is not None:
        return window
    try:
        return settings(root).freshness
    except WorkspaceStateError:
        return None


def _slice_recommendations(page: dict[str, Any], offset: int, limit: int) -> dict[str, Any]:
    total = page["total"]
    rows = page["items"]
    return {
        **page,
        "items": rows[offset : offset + limit],
        "offset": offset,
        "limit": limit,
        "next_offset": offset + limit if offset + limit < total else None,
    }


def router(root: Path) -> APIRouter:
    @asynccontextmanager
    async def lifespan(_app: object) -> AsyncIterator[None]:
        collection_job.recover(root)
        try:
            yield
        finally:
            collection_job.pause(root)

    api = APIRouter(lifespan=lifespan)
    api.include_router(outreach_web.router(root))
    api.include_router(finder_web.router(root))
    # Waiting for screening or its cache must not consume the workers serving ordinary saves.
    screening_reads = CapacityLimiter(4)
    explore_cache: dict[tuple[Any, ...], tuple[float, _ExploreResult]] = {}
    rec_cache: dict[tuple[Any, ...], tuple[float, dict[str, Any]]] = {}
    counts_cache: dict[tuple[Any, ...], tuple[float, dict[str, Any]]] = {}
    in_flight: dict[tuple[Any, ...], Future[_ExploreResult]] = {}
    rec_in_flight: dict[tuple[Any, ...], Future[dict[str, Any]]] = {}
    counts_in_flight: dict[tuple[Any, ...], Future[dict[str, Any]]] = {}
    cache_lock = Lock()
    prepared = Event()
    _CACHE_TTL_SECONDS = 60.0
    _CACHE_MAX_ENTRIES = 4

    def _cached_call(
        cache: dict[tuple[Any, ...], tuple[float, Any]],
        pending_map: dict[tuple[Any, ...], Future[Any]],
        key: tuple[Any, ...],
        compute: Callable[[], Any],
        *,
        should_cache: Callable[[Any], bool] = lambda _value: True,
    ) -> Any:
        with cache_lock:
            cached = cache.get(key)
            if cached is not None and time.monotonic() - cached[0] < _CACHE_TTL_SECONDS:
                return cached[1]
            pending = pending_map.get(key)
            if pending is None:
                future: Future[Any] = Future()
                pending_map[key] = future
        if pending is not None:
            return pending.result()
        try:
            result = compute()
            with cache_lock:
                if should_cache(result):
                    if len(cache) >= _CACHE_MAX_ENTRIES:
                        cache.pop(next(iter(cache)))
                    cache[key] = (time.monotonic(), result)
            future.set_result(result)
            return result
        except BaseException as exc:
            future.set_exception(exc)
            raise
        finally:
            with cache_lock:
                pending_map.pop(key)

    def explore(**filters: Any) -> _ExploreResult:
        """Explore's page, or why there is none. Before the first collection it is empty, not broken."""
        manifest_path = default_manifest_path(root)
        stamp = _explore_state_stamp(root, manifest_path)
        key = (tuple(sorted(filters.items())), stamp)

        def compute() -> _ExploreResult:
            try:
                return (
                    screening_worker.run("explore", root, manifest_path=str(manifest_path), **filters),
                    None,
                )
            except WorkspaceStateError as exc:
                return (None, str(exc))

        return _cached_call(
            explore_cache,
            in_flight,
            key,
            compute,
            should_cache=lambda result: result[0] is not None,
        )

    def cached_recommendations(window: Window | None) -> dict[str, Any]:
        page = recommendations_for(_effective_window(root, window))
        if window is None:
            for wider in home_module.WIDER:
                if page["total"] >= home_module.FEW or page["not_collected"] or page["errors"]:
                    break
                page = recommendations_for(wider)
        return page

    def recommendations_for(resolved: Window | None) -> dict[str, Any]:
        manifest_path = default_manifest_path(root)
        stamp = _recommendations_state_stamp(root, manifest_path)
        key = (resolved, stamp)
        return _cached_call(
            rec_cache,
            rec_in_flight,
            key,
            lambda: screening_worker.run(
                "recommendations",
                root,
                window=resolved,
                now=home_module._default_now().isoformat(),
                manifest_path=str(manifest_path),
            ),
        )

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

    @api.get("/stage")
    def stage() -> dict[str, Any]:
        profile = load_profile(root) if screening_profile_exists(root) else {}
        return {"stage": profile.get("opportunity_focus")}

    @api.post("/stage")
    def change_stage(body: StageBody) -> dict[str, Any]:
        return set_stage(root, body.stage)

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

    def read_counts(window: Window | None) -> dict[str, Any]:
        manifest_path = default_manifest_path(root)
        stamp = _explore_state_stamp(root, manifest_path)
        base = _cached_call(
            counts_cache,
            counts_in_flight,
            stamp,
            lambda: {
                **{
                    view: list_workspace_board(root, view=view, limit=1)["total"]
                    for view in BOARD_VIEWS
                    if view != "all"
                },
                "explore": screening_worker.run("explore_count", root, manifest_path=str(manifest_path)),
            },
        )
        rec_count = cached_recommendations(window)["total"]
        return {**base, "recommended": rec_count, "home": rec_count}

    @api.get("/counts")
    async def counts(window: Window | None = None) -> dict[str, Any]:
        return await to_thread.run_sync(read_counts, window, limiter=screening_reads)

    def read_home(window: Window | None) -> dict[str, Any]:
        if dashboard is not _DEFAULT_DASHBOARD:
            return dashboard(root, window)
        limit = settings(root).shortlist_count
        page = _slice_recommendations(cached_recommendations(window), 0, limit)
        if not prepared.is_set():
            # Home is up, so All roles gets ready behind it instead of when it's first opened.
            prepared.set()
            Thread(target=read_summary, name="all-roles", daemon=True).start()
        return {key: page[key] for key in _DASHBOARD_KEYS}

    @api.get("/home")
    async def home(window: Window | None = None) -> dict[str, Any]:
        return await to_thread.run_sync(read_home, window, limiter=screening_reads)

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

    @api.post("/collection/pause")
    def pause_collection() -> dict[str, Any]:
        collection_job.pause(root)
        return collection_job.status(root)

    @api.get("/daily-collection")
    def daily() -> dict[str, Any]:
        return daily_collection_status(root)

    @api.post("/daily-collection")
    def set_daily(body: DailyBody) -> dict[str, Any]:
        set_daily_collection(root, body.enabled)
        return daily_collection_status(root)

    def read_summary() -> dict[str, Any]:
        return summary(
            *explore(
                search="",
                route=None,
                engagement_type=None,
                review_status=None,
                screening_state=None,
                lane=None,
                uncapped=False,
                personalized=True,
                offset=0,
                limit=PAGE_SIZE,
            )
        )

    @api.get("/summary")
    async def collection() -> dict[str, Any]:
        return await to_thread.run_sync(read_summary, limiter=screening_reads)

    @api.get("/items")
    async def items(
        view: str = "recommended",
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
        window: Window | None = None,
    ) -> dict[str, Any]:
        offset = max(0, offset)
        if view == "explore":
            read_explore = partial(
                explore,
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
            page, error = await to_thread.run_sync(read_explore, limiter=screening_reads)
            return {**(page or _EMPTY), "view": view, "summary": summary(page, error)}
        if view in {"recommended", "home"}:
            recommendations = await to_thread.run_sync(
                cached_recommendations, window, limiter=screening_reads
            )
            page = _slice_recommendations(recommendations, offset, PAGE_SIZE)
        elif view in BOARD_VIEWS:

            def read_board() -> dict[str, Any]:
                result = list_workspace_board(
                    root,
                    view=view,
                    search=search.strip() or None,
                    availability=availability or None,
                    application_status=application_status or None,
                    board_state=board_state or None,
                    offset=offset,
                    limit=PAGE_SIZE,
                )
                plans = load_availability(root)
                records = adding.board_snapshots(root)
                for item in result["items"]:
                    snapshot = records.get(item["opportunity_id"], {})
                    item.update(plans.apply(snapshot))
                    item["card_location"] = snapshot.get("location_text")
                    item["card_pay"] = reliable_pay(snapshot.get("compensation_text"))
                    item["card_work"] = work_summary(snapshot)
                result["availability_notes"] = plans.notes
                return result

            page = await to_thread.run_sync(read_board)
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

    def read_posting(identifier: str, window: Window | None) -> dict[str, Any]:
        detail_item: dict[str, Any] | None = None
        try:
            detail_item = detail(identifier)
        except WorkspaceStateError as exc:
            if "is not on the private board" not in str(exc):
                raise
        result: dict[str, Any] = screening_worker.run(
            "posting",
            root,
            identifier=identifier,
            window=window,
            now=home_module._default_now().isoformat(),
            manifest_path=str(default_manifest_path(root)),
            detail_item=detail_item,
        )
        return result

    @api.get("/posting/{identifier}")
    async def posting(identifier: str, window: Window | None = None) -> dict[str, Any]:
        return await to_thread.run_sync(read_posting, identifier, window, limiter=screening_reads)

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
        elif action == "undo":
            change_workspace_opportunity(root, identifier, action)
            return {"opportunity_id": identifier}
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

    @api.post("/add/reference")
    def add_reference(body: ReferenceBody) -> dict[str, Any]:
        return elsewhere.add_reference(root, **body.model_dump())

    @api.post("/items/{identifier}/deadline")
    def resolve_deadline(identifier: str, body: DeadlineChoice) -> dict[str, Any]:
        return elsewhere.resolve_deadline(root, identifier, body.choice)

    @api.post("/elsewhere/shortcuts")
    def shortcuts(body: finder.Filters) -> list[dict[str, Any]]:
        return elsewhere.shortcuts(body)

    @api.get("/elsewhere/coverage")
    def coverage() -> dict[str, Any]:
        return elsewhere.coverage(root)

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
