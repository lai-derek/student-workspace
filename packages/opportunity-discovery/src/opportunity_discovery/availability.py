"""Compare an opportunity's dates with the student's plans and confirmed exclusions.

A plan, tentative or committed, only marks an overlapping opportunity. An
opportunity leaves the recommendations only under a rule the student confirmed,
and only when its title or event dates place it entirely in that rule's window.

This is applied when a feed is read. Screening results do not depend on it, so a
changed plan never discards saved screening or review work.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from student_workspace.changes import RECORD_KEY, PreparedChange, read_record_file
from student_workspace.context import tool_records
from student_workspace.state import (
    WorkspaceStateError,
    require_object,
    require_string,
    require_string_array,
    require_workspace,
    state_file,
)

from . import assistant_records

INTERFACE_VERSION = 1
CHANGE_KINDS = ("exclude-window", "remove-exclusion", *assistant_records.CHANGE_STORAGE)
CHANGE_STORAGE = assistant_records.CHANGE_STORAGE
recheck_change = assistant_records.recheck_change
TOOL = "opportunity-discovery"
RULES_PATH = ".student-workspace/opportunity-discovery/recommendation-rules.json"
ROLE_TYPES = ("internship", "co-op", "contract", "research", "full-time")
ENGAGEMENT_TYPES = (*ROLE_TYPES, "fellowship", "program", "event", "unknown")
# Sharing only a few days with an approximate window says nothing: terms and summers meet there.
MINIMUM_OVERLAP_DAYS = 14
_TERM_MONTHS = {
    "winter": ((1, 1), (3, 31)),
    "spring": ((1, 1), (5, 31)),
    "summer": ((6, 1), (8, 24)),
    "fall": ((8, 25), (12, 31)),
}
_SEASON = r"(?:winter|spring|summer|fall|autumn)"
_JOIN = r"(?:[\s,/&+|–—-]|\b(?:and|or|to|through)\b)*"
# Seasons can share one year: "Spring/Summer/Fall 2032", "2032 Summer & Fall".
_SEASONS = rf"\b{_SEASON}\b(?:{_JOIN}\b{_SEASON}\b)*"
_TERM = re.compile(rf"({_SEASONS})[\s,'’-]*(20\d\d)\b|\b(20\d\d)[\s,-]*({_SEASONS})", re.I)
_ANY_SEASON = re.compile(rf"\b({_SEASON})\b", re.I)
# A term near these words dates a deadline or a cohort, not the work.
_OTHER_DATE = re.compile(
    r"deadline|\bappl(?:y|ication)|\bincoming\b|\badmi(?:t|ssion)|\bgraduat|\bclass of\b|\bstarting school\b",
    re.I,
)


@dataclass(frozen=True)
class Window:
    start: date
    end: date | None
    label: str
    exact: bool

    def overlaps(self, other: Window) -> bool:
        # With only a start date, the start is the only day we can compare.
        end = self.end or self.start
        other_end = other.end or other.start
        days = (min(end, other_end) - max(self.start, other.start)).days + 1
        if days <= 0:
            return False
        if self.exact and other.exact:
            return True
        shorter = min((end - self.start).days + 1, (other_end - other.start).days + 1)
        return days >= min(MINIMUM_OVERLAP_DAYS, shorter)

    def covers(self, other: Window) -> bool:
        if self.end is None or other.end is None:
            return False
        if other.exact:
            return self.start <= other.start and other.end <= self.end
        return not self.exact and self.label == other.label


def _season_name(value: str) -> str:
    return "fall" if value.casefold() == "autumn" else value.casefold()


def term_windows(text: str) -> list[Window]:
    """Every term with a year in the text, such as "Fall 2032" or "2032 summer"."""
    found: dict[str, Window] = {}
    for match in _TERM.finditer(text):
        year = int(match[2] or match[3])
        for named in _ANY_SEASON.finditer(match[1] or match[4]):
            season = _season_name(named[1])
            (month, day), (last_month, last_day) = _TERM_MONTHS[season]
            label = f"{season.title()} {year}"
            found[label] = Window(date(year, month, day), date(year, last_month, last_day), label, False)
    return list(found.values())


def _date(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10]) if value else None
    except ValueError:
        return None


def opportunity_windows(candidate: dict[str, Any]) -> list[Window]:
    """The dates a source states, most specific first; unknown dates give no window."""
    start, end = _date(candidate.get("event_start_date")), _date(candidate.get("event_end_date"))
    if start:
        if end is None or end < start:
            return [Window(start, None, f"starts {start.isoformat()} (end unknown)", True)]
        label = start.isoformat() if start == end else f"{start.isoformat()} to {end.isoformat()}"
        return [Window(start, end, label, True)]
    title = str(candidate.get("title") or "")
    named = term_windows(title)
    if named:
        return named
    inferred = term_windows(str(candidate.get("season") or ""))
    # A collected season may come from the description, so one the title contradicts is not used.
    in_title = {_season_name(match[1]) for match in _ANY_SEASON.finditer(title)}
    if in_title and not in_title & {window.label.split()[0].casefold() for window in inferred}:
        return []
    return inferred


def _firmly_dated(candidate: dict[str, Any], windows: list[Window]) -> bool:
    """Whether the dates are firm enough to leave an opportunity out.

    A collected season is not: it may come from a deadline or cohort in the description.
    """
    if not windows or all(window.exact for window in windows):
        return bool(windows) and all(window.end is not None for window in windows)
    title = str(candidate.get("title") or "")
    in_title = {_season_name(match[1]) for match in _ANY_SEASON.finditer(title)}
    dated = {window.label.split()[0].casefold() for window in term_windows(title)}
    return bool(dated) and in_title == dated and not _OTHER_DATE.search(title)


def _window(term: Any, start: Any, end: Any) -> Window | None:
    if start or end:
        first, last = _date(start), _date(end)
        if not first or not last or first > last:
            return None
        return Window(first, last, f"{first.isoformat()} to {last.isoformat()}", True)
    found = term_windows(term) if isinstance(term, str) else []
    return found[0] if len(found) == 1 else None


def _rule(identifier: str, value: dict[str, Any]) -> dict[str, Any]:
    if set(value) != {"title", "term", "start", "end", "engagement_types", "statement"}:
        raise WorkspaceStateError(f"recommendation rule {identifier} has missing or unknown fields")
    for key in ("title", "statement"):
        if len(require_string(value[key], f"rule {key}")) > 2000:
            raise WorkspaceStateError(f"rule {key} must be at most 2000 characters")
    types = require_string_array(value["engagement_types"], "rule engagement_types", nonempty=True)
    if set(types) - set(ENGAGEMENT_TYPES):
        raise WorkspaceStateError("rule engagement_types must be known opportunity types")
    if value["term"] is not None:
        require_string(value["term"], "rule term")
    dates_valid = all(
        value[key] is None or isinstance(value[key], str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value[key])
        for key in ("start", "end")
    )
    if not dates_valid or _window(value["term"], value["start"], value["end"]) is None:
        raise WorkspaceStateError(
            "a rule needs one term such as 'Fall 2032', or start and end dates as YYYY-MM-DD"
        )
    return value


def load_rules(root: Path) -> dict[str, dict[str, Any]]:
    root, _metadata = require_workspace(root)
    path = state_file(root, "opportunity-discovery", "recommendation-rules.json")
    return {key: _rule(key, value) for key, value in read_record_file(path)["records"].items()}


def prepare_change(root: Path, kind: str, payload: dict[str, Any]) -> PreparedChange:
    """`exclude-window` and `remove-exclusion`; both always need the student's confirmation."""
    if kind.startswith("assistant-"):
        return assistant_records.prepare_change(root, kind, payload)
    data = dict(payload)
    identifier = data.pop("id", None)
    if not isinstance(identifier, str) or not RECORD_KEY.fullmatch(identifier):
        raise WorkspaceStateError("a rule needs an id of lowercase letters, digits and hyphens")
    rules = load_rules(root)
    if kind == "remove-exclusion":
        if data or identifier not in rules:
            raise WorkspaceStateError(f"remove-exclusion needs only the id of a saved rule, not {identifier}")
        return PreparedChange(
            RULES_PATH,
            identifier,
            None,
            f'Remove the rule "{rules[identifier]["title"]}".',
            "The opportunities it left out can be recommended again.",
        )
    defaults = {"term": None, "start": None, "end": None, "engagement_types": list(ROLE_TYPES)}
    rule = _rule(identifier, {**defaults, **data})
    window = _window(rule["term"], rule["start"], rule["end"])
    assert window is not None
    return PreparedChange(
        RULES_PATH,
        identifier,
        rule,
        f"{'Replace the rule' if identifier in rules else 'Add a rule'}: stop recommending "
        f"opportunities in {rule['term'] or window.label} ({window.start} to {window.end}).",
        f"Applies to: {', '.join(rule['engagement_types'])}. Opportunities whose title and event dates "
        "do not say so, or that also offer other dates, stay. "
        "Saved applications and the collection are not changed.",
    )


def records(root: Path) -> dict[str, Any]:
    """This tool's public context interface (version 1)."""
    found = []
    for identifier, rule in load_rules(root).items():
        window = _window(rule["term"], rule["start"], rule["end"])
        assert window is not None
        found.append(
            {
                "id": f"exclusion/{identifier}",
                "title": rule["title"],
                "kind": "recommendation-rule",
                "status": "confirmed",
                "summary": f"Not recommended: {', '.join(rule['engagement_types'])} in {window.label}",
                "path": RULES_PATH,
                "details": rule,
            }
        )
    return {"records": found, "superseded": []}


def opportunity_facts(root: Path, ids: list[str]) -> dict[str, Any]:
    """What the board says now about these opportunities, for the applications that link to them.

    Changes here never change an application; they only add a note to it.
    """
    # Imported here: the board reads applications, which read these facts.
    from .adding import added_text
    from .board import board_deadline
    from .discovery import _board_records

    records = _board_records(root)
    found = {}
    for identifier in ids:
        record = records.get(identifier)
        if record is None:
            continue
        collector = require_object(record.get("collector_snapshot", {}), "collector_snapshot")
        facts = require_object(record.get("verified_facts", {}), "verified_facts")
        status = require_object(record.get("user_state", {}), "user_state").get("status")
        notes = []
        if status == "done":
            notes.append("This opportunity is marked Done on the board.")
        if status == "delete" or record.get("board_state") == "dismissed":
            notes.append("This opportunity is dismissed on the board.")
        if record.get("board_state") == "duplicate":
            notes.append(f"This opportunity is marked as a duplicate of {record.get('duplicate_of')}.")
        if (
            facts.get("availability") == "closed"
            or collector.get("application_state") == "closed"
            or collector.get("active") is False
        ):
            notes.append("This opportunity is reported closed.")
        own = added_text(root, record)
        parts = [collector.get("requirements_text"), collector.get("description_excerpt")]
        found[identifier] = {
            "title": collector.get("title") or "Untitled opportunity",
            "organization": collector.get("organization"),
            "link": facts.get("official_url")
            or collector.get("application_url")
            or collector.get("canonical_url"),
            "deadline": board_deadline(facts, collector),
            "posting_text": own or "\n\n".join(dict.fromkeys(part for part in parts if part)) or None,
            "posting_kind": "full" if own else "excerpt",
            "notes": notes,
        }
    return found


@dataclass(frozen=True)
class Availability:
    plans: list[tuple[dict[str, Any], Window]]
    rules: list[tuple[str, dict[str, Any], Window]]
    notes: list[str]

    def apply(self, candidate: dict[str, Any]) -> dict[str, Any]:
        """`plan_overlaps` (shown) and `excluded_by` (left out of recommendations)."""
        windows = opportunity_windows(candidate) if self.plans or self.rules else []
        firm = _firmly_dated(candidate, windows)
        overlaps = [
            {
                "plan_id": plan["id"],
                "title": plan["title"],
                "status": plan["status"],
                "plan_dates": plan["summary"],
                "opportunity_dates": ", ".join(w.label for w in windows if w.overlaps(period)),
                "certain": period.exact and all(w.exact and w.end is not None for w in windows),
            }
            for plan, period in self.plans
            if any(w.overlaps(period) for w in windows)
        ]
        excluded = next(
            (
                {"rule_id": identifier, "title": rule["title"]}
                for identifier, rule, period in self.rules
                if firm
                and (candidate.get("engagement_type") or "unknown") in rule["engagement_types"]
                and all(period.covers(w) for w in windows)
            ),
            None,
        )
        return {"plan_overlaps": overlaps, "excluded_by": excluded}


def load_availability(root: Path) -> Availability:
    """The student's current plans and rules. A tool that cannot be read is reported, not ignored."""
    found = tool_records(root)
    notes = [
        f"Plans from {item['tool']} could not be read, so overlaps may be missing: {item['error']}"
        for item in found["unavailable"]
        if item["tool"] != TOOL
    ]
    plans = []
    for record in found["records"]:
        if record["kind"] != "plan" or record["status"] not in {"tentative", "committed"}:
            continue
        details = require_object(record["details"], "plan details")
        period = _window(details.get("term"), details.get("start"), details.get("end"))
        if period is None:
            notes.append(f'The dates of the plan "{record["title"]}" could not be compared.')
        else:
            plans.append((record, period))
    rules = []
    for identifier, rule in load_rules(root).items():
        period = _window(rule["term"], rule["start"], rule["end"])
        assert period is not None
        rules.append((identifier, rule, period))
    return Availability(plans, rules, notes)
