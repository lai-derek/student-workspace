"""The AI review of a Find run's candidates, and the result without AI.

After the search, one review reads the candidate pool (up to `POOL` candidates, in `rank`
order) as an advisor would and returns:

- `matches`: roles the student fits for their description, best first, each with why and
  which of their experience applies;
- `also_consider`: up to three picks for another reason, labeled in the AI's own words.

The recommendation is the AI's judgment. A validator holds only the facts and the few hard
rules: picks exist and aren't repeated, nothing closed is recommended, a match never has
another role type than the one asked for, an exploration result is never a match, `uses`
comes from that role's experience, and pay, place and opening state are never stated
differently from the facts. A broken answer gets one retry; then only the offending picks
are dropped.

The model sees the search fields, selected screening preferences and each candidate's
public facts. It never receives the student's name, contact details, full résumé, own
words or private ownership notes.

Without AI (not connected, turned off, or the day's cap used), matches are the candidates
whose facts agree with every part of the description, in `rank` order, and there's no
"also worth a look".
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any, Protocol

from .find_facts import ADJACENT, TYPE_LABELS, WANTED_TYPES, disagreements, metros_in, nearby
from .finder import Filters

POOL = 40
SHOWN = 10
NO_AI_LINE = "Connect AI for recommendations, including options outside your description."
UNAVAILABLE_LINE = (
    "AI isn't available right now, so AI features won't work: there's no AI review and no "
    "“Also worth a look”. These matches agree with every part of your description."
)
STATUS_LINES = {
    "disconnected": NO_AI_LINE,
    "off": "AI review is off in Workspace → Settings, so these are the results that agree with every "
    "part of your description.",
    "limit": "AI isn't available right now because today's AI limit is used up, so AI features won't work: "
    "there's no AI review and no “Also worth a look”. These matches agree with every part of your "
    "description. The limit is in Workspace → Settings.",
    "failed": UNAVAILABLE_LINE,
}
_TYPE_WORDS = {
    "new-grad": r"new[- ]?grad|graduate",
    "entry-level": r"entry[- ]level|full[- ]time|junior|associate",
    "experienced": r"senior|experienced|full[- ]time|staff|mid[- ]level",
    "unknown": (
        r"type (?:isn't|is not|not) (?:stated|clear)|unclear type|may not be an internship|full[- ]time"
    ),
}
_STATUS_CLAIMS = {
    "closed": re.compile(r"\b(?:closed|filled|no longer (?:open|accepting))\b", re.I),
    "verified": re.compile(r"\b(?:verified|confirmed) (?:open|opening)\b|\bconfirmed hiring\b", re.I),
}
_MONEY = re.compile(r"\$\s?(\d[\d,]*(?:\.\d+)?)\s*(k)?", re.I)


class Reviewer(Protocol):
    def available(self) -> bool: ...
    def review(
        self, evidence: dict[str, Any], feedback: list[str] | None = None
    ) -> tuple[dict[str, Any], dict[str, Any]]: ...


def _request(filters: Filters) -> dict[str, Any]:
    return {
        "location": filters.location,
        "term": filters.term,
        "interests": list(filters.interests),
        "category": filters.category,
        "kind_of_opportunity": list(filters.engagement),
        "level": filters.level,
        "kinds": list(filters.kinds),
    }


def evidence(
    pool: list[dict[str, Any]],
    filters: Filters,
    preferences: dict[str, Any],
    earlier: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """What the model receives: the fields, selected preferences and each candidate's public facts."""
    earlier = earlier or {}
    candidates = []
    for result in pool:
        fact = result["facts"]
        row = {
            "result_id": result["id"],
            "kind": result["kind"],
            "title": result.get("title"),
            "employer": result.get("employer"),
            "role_type": fact["role_type"],
            "fields": fact["fields"],
            "location": fact["location"],
            "metro": fact["metro"],
            "pay": fact["pay"],
            "opening": fact["opening"],
            "term": fact["term"],
            "found_by": "your description"
            if result.get("via", "description") == "description"
            else "exploration",
            "matchable": _matchable(result, filters),
            "agrees_with_description": not result.get("disagrees"),
            "differs_on": result.get("disagrees") or [],
            "experience": fact["experience"],
            "supported_requirements": ((result.get("fit") or {}).get("supported") or [])[:8],
            "missing_evidence": ((result.get("fit") or {}).get("missing") or [])[:8],
            "requirements_excerpt": str(result.get("requirements_text") or "")[:800],
            "work_excerpt": str(result["evidence"]["work"]["value"] or "")[:300],
        }
        if result["id"] in earlier:
            row["earlier_assessment"] = earlier[result["id"]]
        candidates.append(row)
    return {
        "search_fields": _request(filters),
        "screening_preferences": preferences,
        "candidates": candidates,
    }


def _matchable(result: dict[str, Any], filters: Filters) -> bool:
    """Whether the hard rules allow this candidate among the matches at all."""
    if result.get("opening") == "closed" or result.get("via", "description") != "description":
        return False
    return not _type_conflict(result, filters)


def _type_conflict(result: dict[str, Any], filters: Filters) -> bool:
    wanted = (
        set().union(*(WANTED_TYPES.get(kind, set()) for kind in filters.engagement))
        if filters.engagement
        else set()
    )
    kind = result["facts"]["role_type"]
    if result.get("kind") != "role":
        return bool(wanted)
    return bool(wanted) and kind in {"new-grad", "entry-level", "experienced"}


def _amounts(text: str) -> set[float]:
    found = set()
    for number, thousands in _MONEY.findall(text):
        try:
            value = float(number.replace(",", ""))
        except ValueError:
            continue
        found.add(value * 1000 if thousands else value)
    return found


def _fact_problems(
    text: str, result: dict[str, Any], filters: Filters, experience_titles: set[str]
) -> list[str]:
    """Where a sentence states pay, place, status or experience differently from the facts."""
    fact = result["facts"]
    problems = []
    said = _amounts(text)
    if said:
        stated = _amounts(fact["pay"] or "")
        if not stated or not said <= stated:
            problems.append("states pay the posting doesn't")
    named = set(metros_in(text))
    if named:
        wanted = set(metros_in(filters.location or ""))
        allowed = {fact["metro"], *wanted} - {None}
        if fact["metro"]:
            allowed |= ADJACENT.get(fact["metro"], frozenset()) & wanted
        if not named <= allowed:
            problems.append("names a place the posting doesn't")
    if _STATUS_CLAIMS["closed"].search(text) and fact["opening"] != "closed":
        problems.append("calls it closed")
    if _STATUS_CLAIMS["verified"].search(text) and fact["opening"] != "verified-opening":
        problems.append("calls the opening verified")
    for title in experience_titles - set(fact["experience"]):
        if len(title) >= 4 and re.search(rf"(?<!\w){re.escape(title)}(?!\w)", text, re.I):
            problems.append(f"credits experience ({title}) that doesn't support this role")
    return problems


def validate(
    answer: dict[str, Any], pool: list[dict[str, Any]], filters: Filters
) -> tuple[dict[str, Any], list[str]]:
    """The answer with only valid picks kept, and every rule a pick broke, in plain words."""
    by_id = {result["id"]: result for result in pool}
    titles = {title for result in pool for title in result["facts"]["experience"]}
    seen: set[str] = set()
    problems: list[str] = []
    matches: list[dict[str, Any]] = []
    also: list[dict[str, Any]] = []

    def pick(row: Any, where: str) -> dict[str, Any] | None:
        if not isinstance(row, dict) or not isinstance(row.get("result_id"), str):
            problems.append(f"{where}: an entry has no result_id")
            return None
        identifier = row["result_id"]
        result = by_id.get(identifier)
        if result is None:
            problems.append(f"{where}: {identifier} isn't one of the candidates")
            return None
        if identifier in seen:
            problems.append(f"{where}: {identifier} is picked twice")
            return None
        if result.get("opening") == "closed":
            problems.append(f"{where}: {identifier} is a closed listing")
            return None
        return result

    for row in answer.get("matches") or []:
        result = pick(row, "matches")
        if result is None:
            continue
        identifier = result["id"]
        if result.get("via", "description") != "description":
            problems.append(
                f"matches: {identifier} came from an exploration search, so it can only be also worth a look"
            )
            continue
        if _type_conflict(result, filters):
            kind = TYPE_LABELS.get(result["facts"]["role_type"], "another kind of role")
            problems.append(f"matches: {identifier} is a {kind}, not the kind of role asked for")
            continue
        why = str(row.get("why") or "").strip()
        uses = [str(item) for item in row.get("uses") or []]
        bad_uses = [item for item in uses if item not in result["facts"]["experience"]]
        found = _fact_problems(why, result, filters, titles)
        if bad_uses:
            found.append("uses experience that isn't in its evidence: " + ", ".join(bad_uses))
        if not why or len(why) > 200:
            found.append("why must be one sentence of at most 200 characters")
        if found:
            problems += [f"matches: {identifier} {problem}" for problem in found]
            continue
        seen.add(identifier)
        matches.append({"result_id": identifier, "why": why, "uses": uses})
    for row in (answer.get("also_consider") or [])[:6]:
        result = pick(row, "also_consider")
        if result is None:
            continue
        identifier = result["id"]
        label = str(row.get("label") or "").strip()
        why = str(row.get("why") or "").strip()
        trade_off = str(row.get("trade_off") or "").strip()
        found = []
        for text in (label, why, trade_off):
            found += _fact_problems(text, result, filters, titles)
        if not label or not why:
            found.append("needs a label and a why")
        if _type_conflict(result, filters) or (
            filters.engagement and result["facts"]["role_type"] == "unknown" and result.get("kind") == "role"
        ):
            words = _TYPE_WORDS.get(result["facts"]["role_type"], "")
            if words and not re.search(words, f"{label} {trade_off}", re.I):
                found.append("is a different role type, and its label or trade-off must say so plainly")
        if found:
            problems += [f"also_consider: {identifier} {problem}" for problem in dict.fromkeys(found)]
            continue
        if len(also) >= 3:
            problems.append("also_consider: at most three picks")
            continue
        seen.add(identifier)
        also.append(
            {"result_id": identifier, "label": label[:60], "why": why[:200], "trade_off": trade_off[:160]}
        )
    assessments = {}
    for row in answer.get("assessments") or []:
        if (
            isinstance(row, dict)
            and row.get("result_id") in by_id
            and row.get("assessment") in {"promising", "uncertain", "weak"}
            and isinstance(row.get("reason"), str)
            and row["reason"].strip()
        ):
            assessments[row["result_id"]] = {
                "assessment": row["assessment"],
                "reason": row["reason"].strip()[:220],
            }
    return {"matches": matches, "also_consider": also, "assessments": assessments}, problems


def without_ai(candidates: list[dict[str, Any]], filters: Filters, status: str) -> dict[str, Any]:
    """Matches whose facts agree with every part of the description, in rank order."""
    matches = [
        {"result_id": result["id"], "why": None, "uses": result["facts"]["experience"]}
        for result in candidates
        if result.get("via", "description") == "description"
        and not result.get("disagrees")
        # A search for roles matches roles; a company without a posting stays under All results.
        and (result.get("kind") == "role" or "role" not in filters.kinds)
    ]
    return {
        "mode": "no-ai",
        "status": status,
        "line": STATUS_LINES.get(status, NO_AI_LINE),
        "warning": status in {"limit", "failed"},
        "matches": matches,
        "also_consider": [],
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
    }


def review(
    candidates: list[dict[str, Any]],
    filters: Filters,
    reviewer: Reviewer,
    preferences: dict[str, Any],
    earlier: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """One AI review over the pool, validated; a second call only when the first broke a rule."""
    pool = [result for result in candidates if result.get("kind") == "role"][:POOL]
    payload = evidence(pool, filters, preferences, earlier)
    calls = 0
    tokens = {"input": 0, "output": 0}
    meta: dict[str, Any] = {}
    feedback: list[str] | None = None
    kept: dict[str, Any] = {"matches": [], "also_consider": [], "assessments": {}}
    problems: list[str] = []
    for _attempt in range(2):
        answer, meta = reviewer.review(payload, feedback)
        calls += 1
        tokens["input"] += meta.get("input_tokens") or 0
        tokens["output"] += meta.get("output_tokens") or 0
        kept, problems = validate(answer, pool, filters)
        if not problems:
            break
        feedback = problems
    return {
        "mode": "ai",
        "status": "ok",
        "line": None,
        "warning": False,
        "matches": kept["matches"],
        "also_consider": kept["also_consider"],
        "assessments": kept["assessments"],
        "dropped": problems,
        "model": meta.get("model"),
        "source": meta.get("source"),
        "chosen": meta.get("chosen"),
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "calls": calls,
        "tokens": tokens if any(tokens.values()) else None,
        "reviewed": [result["id"] for result in pool],
    }


def annotate(candidates: list[dict[str, Any]], filters: Filters) -> None:
    """Attach the disagreements and the nearby flag the review and the no-AI result read."""
    for result in candidates:
        result["disagrees"] = disagreements(result, filters)
        result["facts"]["nearby"] = nearby(result["facts"], filters)


def left_out(candidates: list[dict[str, Any]], shown: set[str]) -> dict[str, int]:
    """For All results: why each candidate that isn't shown above was left out, by reason."""
    counts: dict[str, int] = {}
    for result in candidates:
        if result["id"] in shown:
            continue
        if result.get("disagrees"):
            reasons = result["disagrees"]
        elif result.get("kind") == "company":
            reasons = ["a company without a matching posting"]
        elif result.get("via", "description") != "description":
            reasons = ["found by an exploration search"]
        else:
            reasons = ["not picked by the review"]
        counts[reasons[0]] = counts.get(reasons[0], 0) + 1
    return counts
