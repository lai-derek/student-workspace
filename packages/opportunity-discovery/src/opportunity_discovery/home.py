"""Read-only daily shortlist and small Outreach projections for Home."""

from __future__ import annotations

import re
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from student_workspace.applications import list_applications
from student_workspace.state import (
    WorkspaceStateError,
    atomic_json,
    parse_timestamp,
    read_json,
    state_file,
    workspace_lock,
)

from . import outreach, screening
from .availability import load_availability
from .board import board_deadline
from .config import COLLECTOR_STATE
from .constants import (
    CHANGE_APPLICATION_OPENED,
    CHANGE_DATES,
    CHANGE_DEADLINE,
    CHANGE_LOCATION,
    CHANGE_MATERIAL,
    CHANGE_REOPENED,
    CHANGE_REQUIREMENTS,
)
from .discovery import (
    NO_COLLECTION,
    _board_records,
    _has_imported_decision,
    _next_action,
    default_manifest_path,
    load_current_queue,
)
from .extraction import reliable_pay, work_summary
from .home_settings import Window, settings
from .posting_dates import trusted_posted_date

WINDOW_HOURS = {"visit": 72, "24h": 24, "3d": 72, "7d": 168, "30d": 720}
# With no period chosen, a quiet few days are filled with the newest earlier roles.
FEW = 5
WIDER: tuple[Window, ...] = ("7d", "30d")
CLOSED = {"closed", "future-cycle", "notification-only", "anticipated"}
FRESH_CHANGES = {
    CHANGE_APPLICATION_OPENED,
    CHANGE_DATES,
    CHANGE_DEADLINE,
    CHANGE_LOCATION,
    CHANGE_MATERIAL,
    CHANGE_REOPENED,
    CHANGE_REQUIREMENTS,
}


def _default_now() -> datetime:
    return datetime.now(UTC)


def instant(value: Any) -> datetime | None:
    try:
        return parse_timestamp(value, "freshness")
    except WorkspaceStateError:
        return None


def _day(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _name(value: Any) -> str:
    return " ".join(str(value or "").casefold().split())


def _company_index(companies: list[outreach.Company]) -> tuple[dict[str, Any], dict[str, Any]]:
    names: dict[str, list[outreach.Company]] = defaultdict(list)
    linked: dict[str, list[outreach.Company]] = defaultdict(list)
    for company in companies:
        names[_name(company.name)].append(company)
        for link in company.links:
            if link.kind == "opportunity":
                linked[link.id].append(company)
    return (
        {name: matches[0] for name, matches in names.items() if name and len(matches) == 1},
        {key: matches[0] for key, matches in linked.items() if len(matches) == 1},
    )


def freshness_window(root: Path, window: Window, now: datetime) -> tuple[datetime, datetime | None]:
    if window == "visit":
        path = state_file(root, COLLECTOR_STATE, "home-visit.json")
        previous = instant(read_json(path, {}).get("as_of"))
        if previous is not None and previous <= now:
            return previous + timedelta(microseconds=1), previous
    return now - timedelta(hours=WINDOW_HOURS[window]), None


def _assessment_info(
    candidate: dict[str, Any],
    profile: dict[str, Any],
    ledger: dict[str, Any],
    now: datetime,
) -> tuple[dict[str, Any] | None, str | None, int]:
    from .auto_evaluation import fingerprint

    identifier = candidate["opportunity_id"]
    current = ledger.get("attempts", {})
    history = current.get(identifier, {})
    key = fingerprint(candidate, profile)
    ticket = history.get(key, {})
    if not ticket and isinstance(found := (ledger.get("find") or {}).get(identifier, {}).get(key), dict):
        # An assessment Find's review made for the same posting and profile reads the same here.
        ticket = {"status": "completed", "result": found}
    state = ticket.get("status") if ticket else "stale" if history else None
    updated = instant(ledger.get("updated_at"))
    if state == "running" and updated and now - updated > timedelta(minutes=10):
        state = "interrupted"
    result = ticket.get("result") if state == "completed" else None
    tier = 1
    if isinstance(result, dict):
        assessment = result.get("assessment")
        if isinstance(assessment, str):
            tier = {"promising": 0, "uncertain": 1, "weak": 2}.get(assessment, 1)
    return result, state, tier


def shortlist(
    root: Path,
    *,
    now: datetime,
    since: datetime,
    count: int | None,
    companies: list[outreach.Company],
    manifest_path: Path | None = None,
    ledger: dict[str, Any] | None = None,
    urgent_cap: int | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Select the visible shortlist with local signals and any current AI assessments."""
    _, candidates = load_current_queue(
        manifest_path or default_manifest_path(root), filename="candidates.jsonl"
    )
    records = _board_records(root)
    listing = list_applications(root)
    blocked = {
        item["opportunity_id"]
        for item in [*listing["applications"], *listing["problems"]]
        if item.get("opportunity_id")
    }
    blocked_urls: set[str] = set()
    for identifier, record in records.items():
        user = record.get("user_state") or {}
        facts = record.get("verified_facts") or {}
        if (
            record.get("added")
            or user.get("status") in {"done", "delete"}
            or (user.get("waiting") or {}).get("active")
            or record.get("board_state") in {"dismissed", "duplicate"}
            or facts.get("availability") in CLOSED
            or (record.get("eligibility") or {}).get("conclusion") == "hard-failure"
        ):
            blocked.add(identifier)
        if identifier in blocked:
            url = (record.get("collector_snapshot") or {}).get("canonical_url")
            if url:
                blocked_urls.add(url)
    availability = load_availability(root)
    profile = screening.load_profile(root) if screening.screening_profile_exists(root) else {}
    cached = screening._state(root)["records"] if profile else {}
    if ledger is None:
        from .auto_evaluation import evaluations, with_find

        try:
            ledger = with_find(evaluations(root), root)
        except WorkspaceStateError:
            ledger = {}
    names, linked = _company_index(companies)
    today = now.astimezone().date()
    results: list[dict[str, Any]] = []
    for candidate in candidates:
        identifier = candidate["opportunity_id"]
        found = instant(candidate.get("first_seen"))
        changed = instant(candidate.get("last_changed"))
        material = FRESH_CHANGES.intersection(candidate.get("change_events") or [])
        update = changed if changed and found and changed > found and material else None
        freshness = update or found
        if freshness is None or not since <= freshness <= now:
            continue
        fit = availability.apply(candidate)
        if (
            identifier in blocked
            or blocked.intersection(candidate.get("possible_duplicate_ids") or [])
            or candidate.get("canonical_url") in blocked_urls
            or not candidate.get("active")
            or candidate.get("application_state") in CLOSED
            or fit["excluded_by"]
        ):
            continue
        record = records.get(identifier, {})
        deadline = board_deadline(record.get("verified_facts") or {}, candidate)
        if deadline and date.fromisoformat(deadline["date"]) < today:
            continue
        company = linked.get(identifier) or names.get(_name(candidate.get("organization")))
        watched = bool(company and company.watched)
        route = candidate.get("routing_state")
        if route != "included" and not (route == "research_needed" and (watched or profile)):
            continue
        finding: dict[str, Any] = {}
        priority = 1
        public_score = candidate.get("generic_score")
        signals = min(8.0, max(0.0, float(public_score))) if isinstance(public_score, (int, float)) else 0.0
        fit_score = (13 if route == "included" else 0) + signals
        why = "Matches the collection’s student opportunity criteria."
        if profile:
            previous = cached.get(identifier, {})
            finding = screening.saved_finding(previous, candidate, profile) or screening.screen_candidate(
                candidate, profile
            )
            priority = finding["focus"]["priority"]
            if (
                finding["state"] == "low-relevance"
                or screening._review_role_conflict(candidate, profile)
                or (priority == 2 and not watched)
            ):
                continue
            interest = next(
                (r["evidence"] for r in finding["reasons"] if r.get("code") == "interest-match"), ""
            )
            strong = finding["state"] == "worth-investigating"
            if not (strong or interest or priority == 0 or watched or route == "included"):
                continue
            # A college's own scholarship is nearly always for students there, whatever year it names.
            own_students = "scholarship" in str(candidate.get("title") or "").casefold() and bool(
                re.search(r"\b(?:university|college)\b", str(candidate.get("organization") or ""), re.I)
            )
            fit_score += 8 * strong + 20 * (2 - max(priority, own_students))
            if interest:
                # Interests are listed most important first, so a match near the top counts most.
                keywords = profile["interest_keywords"]
                rank = screening._interest_rank(candidate, profile)
                fit_score += 24 * (1 - rank / len(keywords)) if keywords else 0
            # The student's own field and several shared interests say more than one broad match.
            fit_score += 10 * any(r.get("code") == "major-mentioned" for r in finding["reasons"])
            fit_score += 2 * min(5, len(interest.split(", "))) if interest else 0
            why = f"Matches {', '.join(interest.split(', ')[:3])}." if interest else ""
        if watched:
            why = (
                "You watch this company in Outreach."
                if not profile
                else f"You watch this company. {why}".strip()
            )
        urgency = bool(deadline and deadline["date"] <= (today + timedelta(days=1)).isoformat())
        age = (now - freshness).total_seconds() / 3600
        score = fit_score + 25 * watched + max(0.0, 18 - age / 7)
        posted = trusted_posted_date(candidate, today)
        assessment, assessment_state, assessment_tier = _assessment_info(candidate, profile, ledger, now)
        results.append(
            {
                "candidate": candidate,
                "record": record,
                "fit": fit,
                "finding": finding or None,
                "score": score,
                "why": why,
                "deadline": deadline,
                "urgent": urgency,
                "posted_on": posted.isoformat() if posted else None,
                "found_at": found.isoformat() if found else None,
                "changed_at": update.isoformat() if update else None,
                "freshness": freshness,
                "company_id": str(company.id) if company else None,
                "contact_count": len(company.contacts) if company else 0,
                "watched": watched,
                "assessment": assessment,
                "assessment_state": assessment_state,
                "assessment_tier": assessment_tier,
            }
        )
    results.sort(
        key=lambda row: (
            row["assessment_tier"],
            -row["score"],
            -row["freshness"].timestamp(),
            row["candidate"]["opportunity_id"],
        )
    )
    used_ids: set[str] = set()
    used_urls: set[str] = set()
    unique = []
    for row in results:
        candidate = row["candidate"]
        identifier = candidate["opportunity_id"]
        url = candidate.get("canonical_url")
        duplicates = set(candidate.get("possible_duplicate_ids") or [])
        if identifier in used_ids or used_ids.intersection(duplicates) or url in used_urls:
            continue
        used_ids.update(duplicates | {identifier})
        if url:
            used_urls.add(url)
        unique.append(row)
    urgent_limit = urgent_cap if urgent_cap is not None else (min(3, count) if count is not None else 3)
    urgent = [row for row in unique if row["urgent"] and row["assessment_tier"] < 2][:urgent_limit]
    remaining = _spread([row for row in unique if row not in urgent], profile.get("employer_cap", 3))
    ordered = urgent + remaining
    return (ordered[:count] if count is not None else ordered), profile


def _spread(rows: list[dict[str, Any]], cap: int) -> list[dict[str, Any]]:
    """The same order, with an employer's roles past the cap after the others of their tier."""
    seen: Counter[str] = Counter()
    extra = []
    for row in rows:
        employer = _name(row["candidate"].get("organization")) or row["candidate"]["opportunity_id"]
        seen[employer] += 1
        extra.append(seen[employer] > cap)
    order = sorted(range(len(rows)), key=lambda i: (rows[i]["assessment_tier"], extra[i], i))
    return [rows[i] for i in order]


def collection_health(root: Path) -> dict[str, Any]:
    """Read the latest run and last actual source success without initializing storage."""
    summary = read_json(state_file(root, f"{COLLECTOR_STATE}/output", "run_summary.json"), {})
    last_success = (
        summary.get("finished_at")
        if (summary.get("exit_code") == 0 and summary.get("sources_succeeded"))
        else None
    )
    path = state_file(root, f"{COLLECTOR_STATE}/data", "opdisc.sqlite3")
    if not last_success and path.is_file():
        # The export above sees new work. This fallback reads checkpointed history
        # without acquiring a SQLite writer lock or creating WAL sidecars.
        with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro&immutable=1", uri=True)) as conn:
            success = conn.execute(
                "SELECT finished_at FROM collection_runs WHERE finished_at IS NOT NULL "
                "AND sources_succeeded > 0 AND exit_code = 0 ORDER BY started_at DESC LIMIT 1"
            ).fetchone()
        last_success = success[0] if success else None
    return {
        "last_success": last_success,
        "failed": bool(summary.get("exit_code")),
        "sources_failed": summary.get("sources_failed", 0),
    }


def outreach_home(companies: list[outreach.Company]) -> dict[str, Any]:
    follow_ups = []
    drafts = []
    for company in companies:
        entry = {"id": str(company.id), "name": company.name}
        if company.follow_up_on:
            follow_ups.append({**entry, "date": company.follow_up_on.isoformat()})
        if any(contact.draft.subject or contact.draft.body for contact in company.contacts):
            drafts.append(entry)
    return {"follow_ups": follow_ups, "drafts": drafts}


def mark_visit(root: Path, as_of: str, *, now: datetime | None = None) -> None:
    now = now or datetime.now(UTC)
    seen = parse_timestamp(as_of, "Home visit")
    if seen > now:
        raise WorkspaceStateError("Reload Home before marking this visit.")
    path = state_file(root, COLLECTOR_STATE, "home-visit.json")
    with workspace_lock(root, "opportunity-home-visit"):
        previous = instant(read_json(path, {}).get("as_of"))
        if previous is None or seen > previous:
            atomic_json(path, {"as_of": seen.isoformat()})


def _serialize_recommendation(row: dict[str, Any]) -> dict[str, Any]:
    candidate = row["candidate"]
    record = row.get("record") or {}
    facts = record.get("verified_facts") or {}
    imported = _has_imported_decision(record)
    board_state = record.get("board_state")
    availability = facts.get("availability", "unknown")
    next_action = (
        _next_action({"board_state": board_state, "availability": availability}) if imported else None
    )
    fit = row.get("fit") or {}
    return {
        **{
            key: row[key]
            for key in (
                "why",
                "deadline",
                "urgent",
                "posted_on",
                "found_at",
                "changed_at",
                "company_id",
                "contact_count",
                "watched",
                "assessment",
                "assessment_state",
            )
        },
        **{
            key: candidate.get(key)
            for key in (
                "title",
                "organization",
                "location_text",
                "canonical_url",
                "opportunity_id",
                "description_excerpt",
                "requirements_text",
                "stated_deadline",
                "graduation_window_language",
                "major_language",
                "engagement_type",
                "routing_state",
                "generic_score",
                "first_seen",
            )
        },
        "compensation_text": reliable_pay(candidate.get("compensation_text")),
        "raw_compensation_text": candidate.get("compensation_text"),
        "work_summary": work_summary(candidate),
        "provenance": candidate.get("provenance") or [],
        "plan_overlaps": fit.get("plan_overlaps") or [],
        "excluded_by": fit.get("excluded_by"),
        "screening": row.get("finding"),
        "on_board": bool(record),
        "review_status": "reviewed" if imported else "unreviewed",
        "board_state": board_state,
        "availability": availability,
        "official_url": facts.get("official_url"),
        "verified_facts": facts,
        "eligibility": record.get("eligibility") or {},
        "review": record.get("review") or {},
        "next_action": next_action,
    }


def recommendations(
    root: Path,
    window: Window | None = None,
    *,
    now: datetime | None = None,
    offset: int = 0,
    limit: int | None = None,
    manifest_path: Path | None = None,
) -> dict[str, Any]:
    """Shared ranked picks for both Home and Opportunities' Recommended view."""
    from .auto_evaluation import evaluations, with_find

    now = now or _default_now()
    preferences = settings(root)
    window = window or preferences.freshness
    cutoff, baseline = freshness_window(root, window, now)
    errors: dict[str, str] = {}
    not_collected = False
    try:
        companies = outreach.load(root).companies
    except WorkspaceStateError:
        companies = []
        errors["outreach"] = "Outreach follow-ups and drafts could not be read."
    try:
        ledger = with_find(evaluations(root), root)
    except WorkspaceStateError:
        ledger = {}
        errors["assessment"] = "Saved AI evaluations could not be read."
    try:
        rows, _profile = shortlist(
            root,
            now=now,
            since=cutoff,
            count=None,
            companies=companies,
            manifest_path=manifest_path,
            ledger=ledger,
            urgent_cap=min(3, preferences.shortlist_count),
        )
    except WorkspaceStateError as exc:
        rows = []
        if str(exc) == NO_COLLECTION:
            not_collected = True
        else:
            errors["opportunities"] = "The collection or screening data could not be read."
    try:
        health = collection_health(root)
        success = instant(health.get("last_success"))
        health["stale"] = bool(success and now - success > timedelta(hours=36))
    except WorkspaceStateError, sqlite3.Error:
        health = {}
        errors["collection"] = "Collection history is temporarily unavailable."

    availability_notes = load_availability(root).notes
    total = len(rows)
    if offset < 0:
        offset = 0
    sliced = rows[offset : offset + limit] if limit is not None else rows[offset:]
    items = [_serialize_recommendation(row) for row in sliced]
    evaluation_status = ledger.get("status")
    evaluation_updated = instant(ledger.get("updated_at"))
    if (
        evaluation_status == "running"
        and evaluation_updated
        and now - evaluation_updated > timedelta(minutes=10)
    ):
        evaluation_status = "interrupted"
    return {
        "items": items,
        "total": total,
        "offset": offset,
        "limit": limit if limit is not None else total,
        "next_offset": offset + limit if limit is not None and offset + limit < total else None,
        "window": window,
        "baseline": baseline.isoformat() if baseline is not None else None,
        "as_of": now.isoformat(),
        "collection": health,
        "evaluation": evaluation_status,
        "evaluation_failure": ledger.get("failure"),
        "auto_evaluate": preferences.auto_evaluate,
        "not_collected": not_collected,
        "reviewed_count": sum(1 for row in rows if _has_imported_decision(row.get("record") or {})),
        "availability_notes": availability_notes,
        "errors": errors,
        **outreach_home(companies),
    }


def dashboard(
    root: Path,
    window: Window | None,
    *,
    now: datetime | None = None,
    manifest_path: Path | None = None,
) -> dict[str, Any]:
    preferences = settings(root)
    page = recommendations(
        root,
        window,
        now=now,
        offset=0,
        limit=preferences.shortlist_count,
        manifest_path=manifest_path,
    )
    return {
        key: page[key]
        for key in (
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
    }


def posting_lookup(
    root: Path,
    identifier: str,
    *,
    window: Window | None = None,
    now: datetime | None = None,
    manifest_path: Path | None = None,
    detail_item: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Open any collected or board role by ID, reporting where it currently lives."""
    from .auto_evaluation import evaluations, with_find
    from .review import OPPORTUNITY_ID

    if not OPPORTUNITY_ID.fullmatch(identifier):
        raise WorkspaceStateError("opportunity_id must be a stable opportunity ID")
    now = now or _default_now()
    rec_page = recommendations(root, window, now=now, manifest_path=manifest_path)
    recommended_ids = {item["opportunity_id"] for item in rec_page["items"]}

    if detail_item is not None:
        lane = detail_item["lane"]
        if (
            lane == "active"
            and not detail_item.get("added")
            and detail_item.get("application") is None
            and identifier in recommended_ids
        ):
            location, location_label = "recommended", "Recommended"
        else:
            location = lane
            location_label = {
                "active": "Saved",
                "waiting": "Waiting",
                "dismissed": "Dismissed",
                "history": "History",
            }.get(lane, lane.title())
        return {
            "source": "board",
            "location": location,
            "location_label": location_label,
            "item": detail_item,
        }

    manifest = manifest_path or default_manifest_path(root)
    candidates: list[dict[str, Any]] = []
    for filename in ("candidates.jsonl", "review_queue.jsonl"):
        try:
            _, candidates = load_current_queue(manifest, filename=filename)
            break
        except WorkspaceStateError:
            continue
    candidate = next((row for row in candidates if row["opportunity_id"] == identifier), None)
    if candidate is None:
        raise WorkspaceStateError(f"{identifier} was not found on your board or in the current collection.")

    profile = screening.load_profile(root) if screening.screening_profile_exists(root) else {}
    finding = None
    if profile:
        cached = screening._state(root)["records"]
        previous = cached.get(identifier, {})
        finding = screening.saved_finding(previous, candidate, profile) or screening.screen_candidate(
            candidate, profile
        )
    try:
        ledger = with_find(evaluations(root), root)
    except WorkspaceStateError:
        ledger = {}
    assessment, assessment_state, _ = _assessment_info(candidate, profile, ledger, now)
    fit = load_availability(root).apply(candidate)
    location = "recommended" if identifier in recommended_ids else "explore"
    location_label = "For you" if location == "recommended" else "All roles"
    enriched = {
        **candidate,
        "compensation_text": reliable_pay(candidate.get("compensation_text")),
        "raw_compensation_text": candidate.get("compensation_text"),
        "work_summary": work_summary(candidate),
        "deadline": board_deadline({}, candidate),
        "screening": finding,
        "assessment": assessment,
        "assessment_state": assessment_state,
        "review_status": "unreviewed",
        "on_board": False,
        **fit,
    }
    return {
        "source": "collection",
        "location": location,
        "location_label": location_label,
        "item": enriched,
    }
