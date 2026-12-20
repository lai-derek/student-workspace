"""Finds from Google, Handshake, Wellfound and YC Work at a Startup, brought into the same saved list.

Three kinds of thing are kept apart, in the app and in reported coverage:

- **Shortcuts** open a search or a portal in the student's own browser. They send
  only generic role and place words the student reviewed, never profile text, and
  nothing here reads the page that opens.
- **References** are what the student brings back: a link with the role, company,
  deadline and notes they typed. A reference is private, says which site it came
  from, and never verifies an opening by itself. A link to an employer's own posting
  gets the ID the collector would give it, so the same requisition found through two
  sites is one role with both origins.
- **Collected sources** are the public boards in the registry. This module never
  changes them.

Handshake needs a sign-in, and Wellfound and Work at a Startup are opened only by the
student; none of them is ever fetched (`single.login_only`, `single.not_read`). A save
never starts an application.

Finding a saved role again never loses what the student typed: the new origin and note
are added beside the earlier ones, a missing deadline is filled, and a different deadline
waits for the student to choose (`resolve_deadline`) instead of replacing the one shown.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlsplit

from student_workspace.state import (
    WorkspaceStateError,
    atomic_json,
    require_object,
    require_workspace,
    utc_now,
    valid_url,
    workspace_lock,
)

from .finder import Filters
from .identity import _hash
from .models import RawOpportunity
from .review import _validated_board
from .single import link_identity, login_only, not_read
from .urlnorm import normalize_url

ORIGINS: dict[str, dict[str, str]] = {
    "google-jobs": {
        "label": "Google job search",
        "note": "Opens Google's job search with the words below. Bring back the employer's own posting link.",
    },
    "handshake": {
        "label": "Handshake",
        "url": "https://app.joinhandshake.com/",
        "note": "Opens your school's Handshake. It needs your sign-in, so the app never reads it.",
    },
    "wellfound": {
        "label": "Wellfound",
        "url": "https://wellfound.com/jobs",
        "note": "Opens Wellfound in your browser. The app never reads it; add what you find yourself.",
    },
    "work-at-a-startup": {
        "label": "YC Work at a Startup",
        "url": "https://www.workatastartup.com/jobs",
        "note": "Opens Work at a Startup in your browser. The app never reads it; add what you find.",
    },
    "other": {"label": "Somewhere else", "note": "Any other place you found it."},
}
_PLACE = re.compile(r"^[A-Za-z][A-Za-z .,'-]{1,39}$")
MAX_NOTES = 2000


def search_words(filters: Filters) -> list[str]:
    """Generic role and place words for an external search. No profile text, name or project."""
    from .web_search import coarse_place

    role = (filters.engagement or ["internship"])[0].replace("_", " ")
    category = filters.category or "engineering"
    words = [f"{category} {role}"]
    place = coarse_place(filters.location)
    if place and _PLACE.fullmatch(place):
        words.append(place)
    return words


def shortcuts(filters: Filters) -> list[dict[str, Any]]:
    """Links the student opens. Nothing here is fetched, and each says what it sends."""
    words = search_words(filters)
    query = " ".join(words) + " jobs"
    google = "https://www.google.com/search?" + urlencode({"q": query, "ibp": "htl;jobs"})
    result = []
    for origin, info in ORIGINS.items():
        if origin == "other":
            continue
        url = google if origin == "google-jobs" else info["url"]
        result.append(
            {
                "origin": origin,
                "label": info["label"],
                "url": url,
                "note": info["note"],
                "sends": query if origin == "google-jobs" else None,
                "kind": "shortcut",
                "automatic": False,
            }
        )
    return result


def _board_path(root: Path) -> Path:
    from .adding import _board_path as path

    return path(root)


def _clean(value: Any, field: str, limit: int = 300) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise WorkspaceStateError(f"{field} must be text")
    value = value.strip()
    if len(value) > limit:
        raise WorkspaceStateError(f"{field} must have at most {limit} characters")
    return value or None


def employer_link(url: str | None) -> bool:
    """A link that may be the employer's own posting: not a sign-in site, a no-read site or a search."""
    if not url:
        return False
    host = (urlsplit(url).hostname or "").lower()
    return not (login_only(url) or not_read(url) or host.endswith("google.com"))


def add_reference(
    root: Path,
    *,
    origin: str,
    role: str | None,
    company: str,
    link: str | None = None,
    deadline: str | None = None,
    notes: str | None = None,
) -> dict[str, Any]:
    """Save what the student found elsewhere. `status` is `added` or `existing` (another origin added).

    A role is optional: a company with no role yet is saved for Outreach instead (see
    `outreach`). The link is kept as typed and never fetched here.
    """
    from .adding import _find, _result, _save, normalized

    root, _metadata = require_workspace(root)
    if origin not in ORIGINS:
        raise WorkspaceStateError("choose where you found it")
    company_name = _clean(company, "company")
    if not company_name:
        raise WorkspaceStateError("enter the company")
    title = _clean(role, "role")
    if not title:
        raise WorkspaceStateError("enter the role; to save a company with no role, use Save company")
    url = _clean(link, "link", 2000)
    if url is not None and (not valid_url(url) or urlsplit(url).username is not None):
        raise WorkspaceStateError("enter the full link, starting with https://")
    when = _clean(deadline, "deadline", 10)
    if when is not None:
        try:
            date.fromisoformat(when)
        except ValueError as exc:
            raise WorkspaceStateError("the deadline must be a date like 2027-01-15") from exc
    note = _clean(notes, "notes", MAX_NOTES)
    if url and employer_link(url):
        identifier = link_identity(url)
    else:
        # A sign-in or no-read link says where the student saw it, not which requisition it is.
        key = normalize_url(url) if url else f"{company_name.lower()}|{title.lower()}|{when or ''}"
        identifier = _hash(f"reference:{origin}:{key}")
    found = {"origin": origin, "link": url, "at": utc_now()}
    match = _find(root, identifier, url if url and employer_link(url) else None)
    if match is not None and match[1] is None:
        saved = _add_origin(root, match[0], found, notes=note, deadline=when)
        return _result("existing", opportunity_id=match[0], origins=_origins(root, match[0]), **saved)
    if match is not None:
        # A collected role the student hadn't saved yet: save it, then add what they typed.
        identifier = _save(root, match[1] or {}, {"method": "reference", "link": url, "original": None})
        saved = _add_origin(root, identifier, found, notes=note, deadline=when)
        return _result("added", opportunity_id=identifier, origins=_origins(root, identifier), **saved)
    raw = RawOpportunity(
        title=title,
        canonical_url=url if url and employer_link(url) else "",
        organization=company_name,
        employment_type="internship" if re.search(r"\bintern(?:ship)?\b", title, re.I) else None,
    )
    if when:
        raw.deadline = when
    candidate = normalized(root, raw, identifier)
    # A link alone doesn't verify an opening; the student's reference says only where they saw it.
    candidate["opening"] = "unknown"
    candidate["reference_only"] = True
    identifier = _save(root, candidate, {"method": "reference", "link": url, "original": None})
    saved = _add_origin(root, identifier, found, notes=note, deadline=when)
    return _result("added", opportunity_id=identifier, origins=_origins(root, identifier), **saved)


def _current_deadline(record: dict[str, Any]) -> dict[str, Any] | None:
    from .board import board_deadline

    facts = record.get("verified_facts") or {}
    return board_deadline(facts if isinstance(facts, dict) else {}, record.get("collector_snapshot") or {})


def _add_origin(
    root: Path,
    identifier: str,
    found: dict[str, Any],
    *,
    notes: str | None = None,
    deadline: str | None = None,
) -> dict[str, Any]:
    """Add this find to a saved role without overwriting anything the student saved earlier.

    Returns what was kept: `note_saved`, and `deadline` as `filled`, `same`, `conflict` or None,
    with `deadline_conflict` when the student has to choose.
    """
    saved: dict[str, Any] = {"note_saved": False, "deadline": None, "deadline_conflict": None}
    with workspace_lock(root, "board"):
        board = _validated_board(_board_path(root))
        opportunities = require_object(board["opportunities"], "board.opportunities")
        record = opportunities.get(identifier)
        if not isinstance(record, dict):
            return saved
        now = utc_now()
        added = record.setdefault("added", {"by": "student", "at": now, "method": "reference"})
        origins = added.setdefault("origins", [])
        changed = False
        if not any(o.get("origin") == found["origin"] and o.get("link") == found["link"] for o in origins):
            origins.append(found)
            changed = True
        if notes:
            # Private notes stay on the student's own board record, never in a public export.
            # Every distinct note is kept with where it was found; `notes` stays the first one.
            log = added.setdefault("notes_log", [])
            if not log and isinstance(added.get("notes"), str) and added["notes"]:
                first = origins[0].get("origin") if origins else None
                log.append({"origin": first, "text": added["notes"], "at": added.get("at", now)})
            if all(entry.get("text") != notes for entry in log):
                log.append({"origin": found["origin"], "text": notes, "at": now})
                changed = saved["note_saved"] = True
            added.setdefault("notes", notes)
        if deadline:
            current = _current_deadline(record)
            if current is None:
                record.setdefault("collector_snapshot", {})["stated_deadline"] = deadline
                added["deadline_from"] = {"origin": found["origin"], "at": now}
                saved["deadline"] = "filled"
                changed = True
            elif current["date"] == deadline:
                saved["deadline"] = "same"
            else:
                conflict = {
                    "current": current["date"],
                    "current_source": current["source"],
                    "proposed": deadline,
                    "origin": found["origin"],
                    "at": now,
                }
                if (added.get("deadline_conflict") or {}).get("proposed") != deadline:
                    added["deadline_conflict"] = conflict
                    changed = True
                saved["deadline"] = "conflict"
                saved["deadline_conflict"] = added["deadline_conflict"]
        if changed:
            record["updated_at"] = board["updated_at"] = now
            atomic_json(_board_path(root), board)
    return saved


def resolve_deadline(root: Path, opportunity_id: str, choice: str) -> dict[str, Any]:
    """The student's answer to two different deadlines: `keep` the one shown or `use` the new one."""
    if choice not in {"keep", "use"}:
        raise WorkspaceStateError("choose keep or use")
    root, _metadata = require_workspace(root)
    with workspace_lock(root, "board"):
        board = _validated_board(_board_path(root))
        opportunities = require_object(board["opportunities"], "board.opportunities")
        record = opportunities.get(opportunity_id)
        if not isinstance(record, dict):
            raise WorkspaceStateError("that role isn't on your board")
        added = record.get("added") or {}
        conflict = added.get("deadline_conflict")
        if not isinstance(conflict, dict):
            raise WorkspaceStateError("there's no deadline to choose for this role")
        now = utc_now()
        if choice == "use":
            facts = record.get("verified_facts") or {}
            if isinstance(facts, dict) and facts.get("exact_deadline"):
                raise WorkspaceStateError(
                    "This deadline was checked on the employer's own page, so it stays. Keep it instead."
                )
            record.setdefault("collector_snapshot", {})["stated_deadline"] = conflict["proposed"]
            added["deadline_from"] = {"origin": conflict.get("origin"), "at": now}
        added.setdefault("deadline_history", []).append({**conflict, "choice": choice, "decided_at": now})
        del added["deadline_conflict"]
        record["updated_at"] = board["updated_at"] = now
        atomic_json(_board_path(root), board)
        deadline = _current_deadline(record)
    return {"status": "resolved", "opportunity_id": opportunity_id, "deadline": deadline}


def _origins(root: Path, identifier: str) -> list[str]:
    board = _validated_board(_board_path(root))
    record = board["opportunities"].get(identifier) or {}
    return [o["origin"] for o in (record.get("added") or {}).get("origins") or []]


def coverage(root: Path) -> dict[str, Any]:
    """What came from where. Shortcuts are never counted as feeds."""
    root, _metadata = require_workspace(root)
    board = _validated_board(_board_path(root))
    by_origin: dict[str, int] = {}
    references = 0
    for record in board["opportunities"].values():
        added = record.get("added") or {}
        origins = added.get("origins") or []
        if not origins:
            continue
        references += 1
        for origin in {o.get("origin") for o in origins}:
            if isinstance(origin, str):
                by_origin[origin] = by_origin.get(origin, 0) + 1
    return {
        "shortcuts": [o for o in ORIGINS if o != "other"],
        "shortcuts_are_feeds": False,
        "references": references,
        "references_by_origin": dict(sorted(by_origin.items())),
    }
