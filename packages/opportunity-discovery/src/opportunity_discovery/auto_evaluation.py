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
from .screening import SCREENING_VERSION, _hash, candidate_fingerprint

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


class Evaluator(Protocol):
    def available(self) -> bool: ...
    def evaluate(self, evidence: dict[str, Any]) -> Evaluation: ...


def _profile_facts(profile: dict[str, Any]) -> dict[str, Any]:
    facts = {field: profile[field] for field in _PROFILE_FIELDS if profile.get(field) is not None}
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
    # Invalidate reasons produced before the provider boundary filtered private declarations.
    return _hash(["2", SCREENING_VERSION, candidate_fingerprint(candidate), relevant])


def _evidence(candidate: dict[str, Any], profile: dict[str, Any]) -> dict[str, Any]:
    fields = {
        field: value[:3200]
        for field in _POSTING_FIELDS
        if isinstance(value := candidate.get(field), str) and value.strip()
    }
    return {"public_posting": fields, "screening_preferences": _profile_facts(profile)}


def _path(root: Path) -> Path:
    return state_file(root, COLLECTOR_STATE, "home-evaluations.json")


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
        if identifier in used or key in attempts.get(identifier, {}):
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
            if len(used) >= current.daily_cap:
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
            # A provider failure is enough reason to pause the current batch.
            # On a later successful collection other candidates can still be considered.
            problem = provider_failure(exc) if isinstance(exc, ProviderError) else failure("provider_error")
            ticket.update(status="failed", failure=problem)
            report("partial", problem)
            return
        ticket.update(status="completed", result=result.model_dump())
        report("running")
    # No new candidates is a normal outcome, not a failure to show the student.
    report("complete", None)
