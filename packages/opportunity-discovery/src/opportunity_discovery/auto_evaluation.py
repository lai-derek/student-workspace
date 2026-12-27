"""Private single-writer budget and cache for automatic evaluation."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from student_workspace.agent.failures import Failure, failure, provider_failure
from student_workspace.agent.opportunity_evaluation import Evaluation, OpportunityEvaluator
from student_workspace.agent.provider import ProviderError
from student_workspace.state import WorkspaceStateError, atomic_json, read_json, state_file, workspace_lock

from . import outreach, screening_worker
from .config import COLLECTOR_STATE
from .home import freshness_window, shortlist
from .home_settings import settings
from .screening import FOCUS_MODES, SCREENING_VERSION, _hash, candidate_fingerprint

log = logging.getLogger(__name__)

_POSTING_FIELDS = (
    "title",
    "organization",
    "location_text",
    "engagement_type",
    "compensation_text",
    "career_stage",
    "required_degree",
    "requirements_text",
    "description_excerpt",
    "stated_deadline",
)
_PROFILE_FIELDS = (
    "opportunity_focus",
    "degree",
    "remote_work",
    "term_time_work",
    "location_policy",
    "year_in_program",
)

# What each location choice means, in words: the AI can't know what a code stands for.
_PLACES = {
    "prefer-local": "Prefers places_chosen and is open to others.",
    "local-only": "Only places_chosen.",
    "local-jobs-funded-programs": (
        "Jobs and internships only in places_chosen. Short programs elsewhere if travel is paid."
    ),
}


class Evaluator(Protocol):
    def available(self) -> bool: ...
    def evaluate(self, evidence: dict[str, Any]) -> Evaluation: ...


def _profile_facts(profile: dict[str, Any]) -> dict[str, Any]:
    facts = {field: profile[field] for field in _PROFILE_FIELDS if profile.get(field) is not None}
    if stage := facts.get("opportunity_focus"):
        facts["opportunity_focus"] = FOCUS_MODES[stage]
    for field in ("majors", "interest_keywords"):
        values = profile.get(field) or []
        if values:
            facts[field] = [value[:100] for value in values[:12]]
    return facts


def fingerprint(candidate: dict[str, Any], profile: dict[str, Any]) -> str:
    relevant = {
        field: value
        for field, value in profile.items()
        if field not in {"custom", "source_refs", "schema_version", "stale_after_days", "employer_cap"}
    }
    # The number goes up when the AI is told something new, so reasons given without it are replaced.
    return _hash(["3", SCREENING_VERSION, candidate_fingerprint(candidate), relevant])


def _evidence(candidate: dict[str, Any], profile: dict[str, Any]) -> dict[str, Any]:
    fields = {
        field: value[:3200]
        for field in _POSTING_FIELDS
        if isinstance(value := candidate.get(field), str) and value.strip()
    }
    preferences = _profile_facts(profile)
    # Without the places, the AI could only call a role abroad "unclear".
    if places := [region["label"] for region in profile.get("location_regions") or []]:
        preferences["places_chosen"] = places
        preferences["location_policy"] = _PLACES[profile["location_policy"]]
    return {"public_posting": fields, "screening_preferences": preferences}


def _path(root: Path) -> Path:
    return state_file(root, COLLECTOR_STATE, "home-evaluations.json")


def _find_path(root: Path) -> Path:
    return state_file(root, COLLECTOR_STATE, "find-reviews.json")


def find_reviews(root: Path) -> dict[str, Any]:
    """Find's AI reviews: how many ran each day, and the per-role assessments they made.

    Kept apart from Home's ledger so a Find never races Home's evaluation worker; Home reads both.
    """
    ledger = read_json(_find_path(root), {"days": {}, "assessments": {}})
    if not isinstance(ledger.get("days"), dict) or not isinstance(ledger.get("assessments"), dict):
        raise WorkspaceStateError("Invalid Find review history.")
    return ledger


def with_find(ledger: dict[str, Any], root: Path) -> dict[str, Any]:
    """Home's ledger plus the assessments Find made, so Home and Find read the same assessment."""
    try:
        found = find_reviews(root)["assessments"]
    except WorkspaceStateError:
        found = {}
    return {**ledger, "find": found}


def used_today(root: Path, day: str, ledger: dict[str, Any] | None = None) -> int:
    """AI calls counted against the daily cap: Home's evaluated roles plus Find reviews, today."""
    if ledger is None:
        try:
            ledger = evaluations(root)
        except WorkspaceStateError:
            ledger = {"attempts": {}}
    home = sum(
        1
        for history in ledger.get("attempts", {}).values()
        if any(ticket.get("day") == day for ticket in history.values())
    )
    try:
        finds = int(find_reviews(root)["days"].get(day, 0))
    except WorkspaceStateError, ValueError, TypeError:
        finds = 0
    return home + finds


def find_review_status(root: Path, evaluator: Evaluator, now: datetime | None = None) -> str:
    """Whether Find may run its AI review now: `ok`, `off`, `disconnected` or `limit`.

    Find uses the same setting and daily cap as Home's evaluation, so the cap means the same
    thing everywhere: one review counts as one call.
    """
    preferences = settings(root)
    if not preferences.auto_evaluate:
        return "off"
    try:
        if not evaluator.available():
            return "disconnected"
    except Exception:  # noqa: BLE001 - an unreadable connection is a disconnected one
        return "disconnected"
    day = (now or datetime.now(UTC)).astimezone().date().isoformat()
    return "limit" if used_today(root, day) >= preferences.daily_cap else "ok"


def record_find_review(
    root: Path, assessments: dict[str, dict[str, Any]], now: datetime | None = None
) -> None:
    """Count one Find review toward today's cap and keep its assessments by role and fingerprint."""
    day = (now or datetime.now(UTC)).astimezone().date().isoformat()
    with workspace_lock(root, "opportunity-find-reviews"):
        ledger = find_reviews(root)
        ledger["days"] = {key: value for key, value in ledger["days"].items() if key >= day[:4]}
        ledger["days"][day] = int(ledger["days"].get(day, 0)) + 1
        for identifier, by_key in assessments.items():
            ledger["assessments"].setdefault(identifier, {}).update(by_key)
        atomic_json(_find_path(root), ledger)


def evaluations(root: Path) -> dict[str, Any]:
    ledger = read_json(_path(root), {"attempts": {}})
    if not isinstance(ledger.get("attempts"), dict):
        raise WorkspaceStateError("Invalid automatic evaluation history.")
    return ledger


def after_collection(
    root: Path,
    *,
    evaluator: Evaluator | None = None,
    now: datetime | None = None,
    screen_in_worker: bool = False,
) -> None:
    """Run only after persisted collection success, independently of its exit and artifacts."""
    try:
        # An overlapping collection can finish while the first worker is still using the provider.
        # The ledger is private and the OS releases this lock even after interruption.
        with workspace_lock(root, "opportunity-home-evaluation", wait=0):
            _evaluate(root, evaluator, now, screen_in_worker)
    except Exception:
        # Do not include provider errors, credentials, or private screening data in collection logs.
        log.debug("Automatic opportunity evaluation did not complete.")


def _evaluate(
    root: Path, evaluator: Evaluator | None, clock: datetime | None, screen_in_worker: bool
) -> None:
    now = clock or datetime.now(UTC)
    preferences = settings(root)
    if not preferences.auto_evaluate:
        return
    evaluator = evaluator or OpportunityEvaluator(root)
    ledger = evaluations(root)
    path = _path(root)

    def report(status: str, problem: Failure | None = None) -> None:
        ledger.update(status=status, failure=problem)
        ledger["updated_at"] = (clock or datetime.now(UTC)).isoformat()
        atomic_json(path, ledger)

    def disconnected() -> None:
        describe = getattr(evaluator, "connection_failure", None)
        problem = describe() if describe is not None else failure("disconnected")
        report("disconnected", problem)

    attempts = ledger["attempts"]
    for history in attempts.values():
        for ticket in history.values():
            if ticket.get("status") == "running":
                ticket["status"] = "interrupted"
    if not evaluator.available():
        disconnected()
        return
    day = ""
    used: set[str] = set()
    finds = 0
    found = with_find({}, root)["find"]
    cutoff, baseline = freshness_window(root, preferences.freshness, now)
    if screen_in_worker:
        try:
            candidates, profile = screening_worker.run(
                "evaluation_candidates",
                root,
                now=now.isoformat(),
                since=cutoff.isoformat(),
                count=preferences.shortlist_count,
            )
        except WorkspaceStateError:
            report("partial", failure("workspace_error"))
            return
    else:
        rows, profile = shortlist(
            root,
            now=now,
            since=cutoff,
            count=preferences.shortlist_count,
            companies=outreach.load(root).companies,
        )
        candidates = [row["candidate"] for row in rows]
    missed, judged = 0, False
    problem: Failure | None = None
    for candidate in candidates:
        identifier = candidate["opportunity_id"]
        key = fingerprint(candidate, profile)
        reservation_time = clock or datetime.now(UTC)
        local_day = reservation_time.astimezone().date().isoformat()
        if local_day != day:
            day = local_day
            used = {
                lead_id
                for lead_id, history in attempts.items()
                if any(ticket.get("day") == day for ticket in history.values())
            }
            finds = used_today(root, day, {"attempts": {}})
        tried = attempts.get(identifier, {}).get(key)
        # A role whose check failed gets another on a later day; `used` already covers today's.
        if tried and tried.get("status") == "failed":
            tried = None
        if identifier in used or tried or key in found.get(identifier, {}):
            continue
        # Get the current preference under the same lock as Settings writes before reserving usage.
        with workspace_lock(root, "opportunity-home-settings"):
            current = settings(root)
            if not current.auto_evaluate:
                report("disabled")
                return
            if (current.freshness, current.shortlist_count) != (
                preferences.freshness,
                preferences.shortlist_count,
            ) or freshness_window(root, current.freshness, reservation_time)[1] != baseline:
                break
            if len(used) + finds >= current.daily_cap:
                report("limit", failure("usage_limit"))
                return
            if not evaluator.available():
                disconnected()
                return
            used.add(identifier)
            ticket = {"day": day, "status": "running"}
            attempts.setdefault(identifier, {})[key] = ticket
            # Persist before sending. A failed or interrupted send may already have used the provider.
            report("running")
        try:
            result = evaluator.evaluate(_evidence(candidate, profile))
        except Exception as exc:
            problem = provider_failure(exc) if isinstance(exc, ProviderError) else failure("provider_error")
            ticket.update(status="failed", failure=problem)
            missed += 1
            # One bad reply costs only its own role. A second in a row, or a limit or sign-in
            # problem, would stop the others too, so the batch ends there.
            if missed < 2 and problem["reason"] == "provider_error" and not problem["retry_after"]:
                continue
            report("partial", problem)
            return
        missed, judged = 0, True
        ticket.update(status="completed", result=result.model_dump())
        report("running")
    # No new candidates is a normal outcome, not a failure to show the student. Neither is one bad
    # reply among good ones.
    report("partial" if problem and not judged else "complete", None if judged else problem)
