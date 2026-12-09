"""Prepare reviewable profile edits and undoable Assistant findings and picks."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from student_workspace.changes import PreparedChange, RecordStorage, read_record_file
from student_workspace.state import WorkspaceStateError, require_object, state_path, utc_now

from .review import OPPORTUNITY_ID, prepare_board_review

PROFILE = "assistant-profile"
FINDING = "assistant-finding"
RECOMMENDATION = "assistant-recommendation"
CHANGE_STORAGE = {
    PROFILE: RecordStorage(collection=None, lock="screening-profile"),
    FINDING: RecordStorage(record_undo=True, recheck=True),
    RECOMMENDATION: RecordStorage(collection="opportunities", lock="board", record_undo=True, recheck=True),
}
FINDINGS = ".student-workspace/opportunity-discovery/assistant-findings.json"
PROFILE_FIELDS = {
    "student_status",
    "degree",
    "year_in_program",
    "graduation_month",
    "majors",
    "interest_keywords",
    "location_regions",
    "opportunity_focus",
    "location_policy",
    "remote_work",
}


def saved_findings(root: Path) -> dict[str, Any]:
    return require_object(
        read_record_file(state_path(root, "opportunity-discovery", "assistant-findings.json"))["records"],
        "saved findings",
    )


def finding_key(identifier: str) -> str:
    if not OPPORTUNITY_ID.fullmatch(identifier):
        raise WorkspaceStateError("Choose an opportunity ID from the collection.")
    return identifier.replace("_", "-", 1)


def _profile(root: Path, payload: dict[str, Any]) -> PreparedChange:
    from .screening import load_profile, screening_profile_exists, screening_profile_path, validate_profile

    fields = require_object(payload.get("fields"), "profile fields")
    evidence = require_object(payload.get("evidence"), "profile evidence")
    if set(fields) - PROFILE_FIELDS or set(evidence) - PROFILE_FIELDS:
        raise WorkspaceStateError("Choose supported profile fields.")
    prior: dict[str, Any] = (
        load_profile(root) if screening_profile_exists(root) else {"schema_version": "1.0"}
    )
    edits = {field: value for field, value in fields.items() if value is not None}
    missing = {
        field
        for field, value in edits.items()
        if value is not None
        and value != prior.get(field)
        and (not isinstance(evidence.get(field), str) or not evidence[field].strip())
    }
    if missing:
        raise WorkspaceStateError("Provide evidence for: " + ", ".join(sorted(missing)) + ".")
    if any(
        not isinstance(ref, str) or len(ref) > 600 or "://" in ref or "{{" in ref for ref in evidence.values()
    ):
        raise WorkspaceStateError("Use a workspace file or the student's answer as profile evidence.")
    sources = {**prior.get("custom", {}).get("assistant_evidence", {}), **evidence}
    profile = validate_profile(
        {
            **prior,
            **edits,
            "custom": {**prior.get("custom", {}), "assistant_evidence": sources},
        }
    )
    return PreparedChange(
        screening_profile_path(root).relative_to(root).as_posix(),
        "profile",
        profile,
        "Opportunity screening profile",
        "Applies these fields and their evidence to opportunity screening.",
    )


def _official_source(root: Path, identifier: str, check: dict[str, Any]) -> tuple[str, str]:
    from .discovery import default_manifest_path, load_current_queue
    from .official import link_hash, recorded_link
    from .screening import candidate_fingerprint

    manifest, rows = load_current_queue(default_manifest_path(root), filename="candidates.jsonl")
    candidate = next((row for row in rows if row["opportunity_id"] == identifier), None)
    if candidate is None or candidate_fingerprint(candidate) != check.get("candidate_hash"):
        raise WorkspaceStateError("The collected posting changed. Check its official page again.")
    url = recorded_link(candidate)
    if link_hash(url) != check.get("link_hash"):
        raise WorkspaceStateError("The collected posting link changed. Check its official page again.")
    return manifest["generation_id"], url


def pick_label(disposition: str, board_state: str) -> str:
    """Name the change by the Assistant's decision. A pick the board can't yet promote needs research."""
    if disposition != "promote":
        return "AI opportunity deferral"
    return "AI opportunity pick" if board_state == "active" else "AI opportunity pick, needs research"


def recheck_change(root: Path, kind: str, record: dict[str, Any]) -> None:
    from .discovery import default_manifest_path, load_current_queue

    if kind == FINDING:
        _official_source(root, record["opportunity_id"], record)
    elif kind == RECOMMENDATION:
        manifest, _ = load_current_queue(default_manifest_path(root), filename="candidates.jsonl")
        if manifest["generation_id"] != record["review"]["packet_generation_id"]:
            raise WorkspaceStateError("The collection changed. Run Refresh recommendations again.")


def prepare_change(root: Path, kind: str, payload: dict[str, Any]) -> PreparedChange:
    if kind == PROFILE:
        return _profile(root, payload)
    if kind == FINDING:
        identifier = str(payload.get("opportunity_id", ""))
        generation, url = _official_source(root, identifier, payload)
        return PreparedChange(
            FINDINGS,
            finding_key(identifier),
            {**payload, "generation_id": generation, "url": url},
            "Official-page finding by AI",
            "Saves the source, date and extracted findings in this private workspace.",
            consequential=False,
        )
    if kind == RECOMMENDATION:
        from .discovery import default_manifest_path

        identifier = str(payload.get("opportunity_id", ""))
        check = require_object(payload.get("check"), "official check")
        facts = require_object(check.get("result"), "official findings")
        generation, url = _official_source(root, identifier, check)
        if generation != payload.get("generation_id") or facts.get("status") != "checked":
            raise WorkspaceStateError("The collection changed or the official check did not succeed.")
        reason = payload["reason"]
        decision = {
            "opportunity_id": identifier,
            "disposition": payload["disposition"],
            "reason_codes": ["profile-relevant"]
            if payload["disposition"] == "promote"
            else ["further-review"],
            "official_evidence": {
                "url": url,
                "checked_at": check["checked_at"],
                "availability": facts["availability"],
                "exact_deadline": facts.get("exact_deadline"),
                "notes_excerpt": reason,
            },
            "verification": {
                "source_kind": "other-official",
                "supports_current_opportunity": facts["supports_current_opportunity"],
            },
            "eligibility": {"conclusion": payload["eligibility"], "basis_codes": [reason]},
            "custom": {"assistant_run": payload["run_id"], "assistant_reason": reason},
        }
        identifier, record = prepare_board_review(
            root,
            {
                "schema_version": "1.0",
                "packet_generation_id": generation,
                "reviewed_at": utc_now(),
                "decisions": [decision],
            },
            default_manifest_path(root),
        )
        return PreparedChange(
            ".student-workspace/board.json",
            identifier,
            record,
            pick_label(payload["disposition"], record["board_state"]),
            "Saves the review to Opportunities.",
            consequential=False,
        )
    raise WorkspaceStateError("Unknown Assistant opportunity change.")
