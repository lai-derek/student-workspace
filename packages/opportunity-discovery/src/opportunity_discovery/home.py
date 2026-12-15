"""Read-only daily shortlist and small Outreach projections for Home."""

from __future__ import annotations

import sqlite3
from collections import defaultdict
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
from .discovery import NO_COLLECTION, _board_records, default_manifest_path, load_current_queue
from .home_settings import Window, settings

WINDOW_HOURS = {"visit": 72, "24h": 24, "3d": 72, "7d": 168}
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


def shortlist(
    root: Path,
    *,
    now: datetime,
    since: datetime,
    count: int,
    companies: list[outreach.Company],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Select the visible shortlist before any evaluation or cache lookup."""
    _, candidates = load_current_queue(default_manifest_path(root), filename="candidates.jsonl")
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
        if (
            identifier in blocked
            or blocked.intersection(candidate.get("possible_duplicate_ids") or [])
            or candidate.get("canonical_url") in blocked_urls
            or not candidate.get("active")
            or candidate.get("application_state") in CLOSED
            or availability.apply(candidate)["excluded_by"]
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
        fit = (13 if route == "included" else 0) + signals
        why = "Matches the collection’s student opportunity criteria."
        if profile:
            previous = cached.get(identifier, {})
            finding = (
                previous
                if screening._current(previous, candidate, profile)
                else screening.screen_candidate(candidate, profile)
            )
            priority = finding["focus"]["priority"]
            if (
                finding["state"] == "low-relevance"
                or screening._review_role_conflict(candidate, profile)
                or (priority == 2 and not watched)
            ):
                continue
            interest = any(reason.get("code") == "interest-match" for reason in finding["reasons"])
            strong = finding["state"] == "worth-investigating"
            if not (strong or interest or priority == 0 or watched or route == "included"):
                continue
            fit += 18 * strong + 12 * interest + 8 * (2 - priority)
            if strong or priority == 0 or interest:
                why = "Matches your screening preferences."
        if watched:
            why = "You watch this company in Outreach." if not profile else f"You watch this company. {why}"
        urgency = bool(deadline and deadline["date"] <= (today + timedelta(days=1)).isoformat())
        age = (now - freshness).total_seconds() / 3600
        score = fit + 25 * watched + max(0.0, 18 - age / 7)
        posted = _day(candidate.get("posted_date"))
        # Older exports used Greenhouse's updated_at as posted_date.
        if candidate.get("provider") not in {"ashby", "smartrecruiters"} or (posted and posted > today):
            posted = None
        results.append(
            {
                "candidate": candidate,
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
            }
        )
    results.sort(
        key=lambda row: (-row["score"], -row["freshness"].timestamp(), row["candidate"]["opportunity_id"])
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
    urgent = [row for row in unique if row["urgent"]][: min(3, count)]
    remaining = [row for row in unique if row not in urgent]
    return urgent + remaining[: count - len(urgent)], profile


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


def dashboard(root: Path, window: Window | None, *, now: datetime | None = None) -> dict[str, Any]:
    from .auto_evaluation import evaluations, fingerprint

    now = now or datetime.now(UTC)
    preferences = settings(root)
    window = window or preferences.freshness
    cutoff, baseline = freshness_window(root, window, now)
    errors: dict[str, str] = {}
    try:
        companies = outreach.load(root).companies
    except WorkspaceStateError:
        companies = []
        errors["outreach"] = "Outreach follow-ups and drafts could not be read."
    try:
        rows, profile = shortlist(
            root, now=now, since=cutoff, count=preferences.shortlist_count, companies=companies
        )
    except WorkspaceStateError as exc:
        rows, profile = [], {}
        if str(exc) != NO_COLLECTION:
            errors["opportunities"] = "The collection or screening data could not be read."
    try:
        health = collection_health(root)
        success = instant(health.get("last_success"))
        health["stale"] = bool(success and now - success > timedelta(hours=36))
    except WorkspaceStateError, sqlite3.Error:
        health = {}
        errors["collection"] = "Collection history is temporarily unavailable."
    try:
        ledger = evaluations(root)
    except WorkspaceStateError:
        ledger = {}
        errors["assessment"] = "Saved AI evaluations could not be read."
    current = ledger.get("attempts", {})
    items = []
    for row in rows:
        candidate = row["candidate"]
        identifier = candidate["opportunity_id"]
        history = current.get(identifier, {})
        ticket = history.get(fingerprint(candidate, profile), {})
        state = ticket.get("status") if ticket else "stale" if history else None
        updated = instant(ledger.get("updated_at"))
        if state == "running" and updated and now - updated > timedelta(minutes=10):
            state = "interrupted"
        items.append(
            {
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
                    )
                },
                **{
                    key: candidate.get(key)
                    for key in (
                        "title",
                        "organization",
                        "location_text",
                        "compensation_text",
                        "canonical_url",
                        "opportunity_id",
                    )
                },
                "assessment": ticket.get("result"),
                "assessment_state": state,
            }
        )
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
        "window": window,
        "baseline": baseline.isoformat() if baseline is not None else None,
        "as_of": now.isoformat(),
        "collection": health,
        "evaluation": evaluation_status,
        "auto_evaluate": preferences.auto_evaluate,
        "errors": errors,
        **outreach_home(companies),
    }
