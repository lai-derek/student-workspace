"""The AI review of a Find run's candidates, and the result without AI.

After the search, one review reads the candidate pool (up to `POOL` roles) against the
student's own request and returns:

- `verdict`: one or two plain sentences on what was found;
- `matches`: roles that fit the request, best first, each with why and which of the student's
  experience applies;
- `also_consider`: up to three picks the AI chooses for its own reasons, labeled in its words.

The AI leads. Only four rules hold its picks, and a pick that breaks one is removed while the
rest stay: a pick is a role that was gathered, each once, never a closed listing, and for an
internship or co-op request a role clearly labeled new-grad or senior/experienced is never a
match (it may be worth a look, with its type on the card). Displayed text is shortened, not
refused; an item in `uses` that isn't in the role's experience is removed, not the pick. The
card always shows the app's own pay, place, status, type and posting date beside the AI's
sentence. A second call is made only when the answer is unreadable or nothing valid is left of
a non-empty answer; if it fails, the first answer's valid picks stay.

Which roles reach the AI: the top of the order (fit and recency), with about ten places kept
for exploration results and roles without a keyword match, and a mix of sources.

The model sees the request as typed, what was understood, selected screening preferences and
each candidate's public facts, through the evaluator's privacy filter. It never receives the
student's name, contact details, full résumé or private notes.

Without AI (not connected, turned off, or the day's cap used), matches are the candidates
whose facts agree with every part of the request, in order, and there's no "also worth a
look". When the AI recommends nothing, those matches are shown under a line that says so.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Protocol

from .find_facts import TYPE_LABELS, WANTED_TYPES, disagreements, nearby
from .finder import Filters

POOL = 40
# Places in the pool kept for exploration results and roles without a keyword match.
RESERVED = 10
SHOWN = 10
# For an internship or co-op request, these clearly labeled types are never a match.
NOT_INTERNSHIPS = frozenset({"new-grad", "experienced"})
NOTHING_LINE = "The AI didn't recommend any of these results. These agree with every part of your request:"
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
        "other_wants": list(filters.other_wants),
    }


def evidence(
    pool: list[dict[str, Any]],
    filters: Filters,
    preferences: dict[str, Any],
    earlier: dict[str, dict[str, Any]] | None = None,
    request: str = "",
) -> dict[str, Any]:
    """What the model receives: the request, what was understood, selected preferences and each
    candidate's public facts, including how many days ago it was posted (null when unknown)."""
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
            "age_days": fact.get("age_days"),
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
        "request": request,
        "understood": _request(filters),
        "screening_preferences": preferences,
        "candidates": candidates,
    }


def _matchable(result: dict[str, Any], filters: Filters) -> bool:
    """Whether the hard rules allow this candidate among the matches at all."""
    if result.get("opening") == "closed":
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
    return bool(wanted) and kind in NOT_INTERNSHIPS


def validate(
    answer: dict[str, Any], pool: list[dict[str, Any]], filters: Filters
) -> tuple[dict[str, Any], list[str]]:
    """The answer with only picks that keep the four rules, and every pick removed, in plain words.

    Displayed text is shortened, never a reason to remove a pick; an item in `uses` that isn't
    the role's experience is taken out of `uses` and the pick stays.
    """
    by_id = {result["id"]: result for result in pool}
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
        if _type_conflict(result, filters):
            kind = TYPE_LABELS.get(result["facts"]["role_type"], "another kind of role")
            problems.append(f"matches: {identifier} is a {kind}, not the kind of role asked for")
            continue
        experience = result["facts"]["experience"]
        uses = [str(item) for item in row.get("uses") or [] if str(item) in experience]
        seen.add(identifier)
        why = str(row.get("why") or "").strip()[:200]
        matches.append({"result_id": identifier, "why": why, "uses": uses})
    for row in answer.get("also_consider") or []:
        result = pick(row, "also_consider")
        if result is None:
            continue
        if len(also) >= 3:
            problems.append("also_consider: at most three picks")
            break
        identifier = result["id"]
        seen.add(identifier)
        also.append(
            {
                "result_id": identifier,
                "label": str(row.get("label") or "").strip()[:60] or "Worth a look",
                "why": str(row.get("why") or "").strip()[:200],
                "trade_off": str(row.get("trade_off") or "").strip()[:160],
            }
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
    verdict = answer.get("verdict")
    return {
        "verdict": verdict.strip()[:320] if isinstance(verdict, str) and verdict.strip() else None,
        "matches": matches,
        "also_consider": also,
        "assessments": assessments,
    }, problems


def count_line(candidates: list[dict[str, Any]], matches: list[dict[str, Any]]) -> str:
    """A plain verdict built from counts, for a result without AI."""
    if not candidates:
        return "Nothing was found for this request. Try a wider area or fewer details."
    by_id = {result["id"]: result for result in candidates}
    roles = sum(1 for result in candidates if result.get("kind") == "role")
    recent = 0
    for row in matches:
        age = (by_id.get(row["result_id"], {}).get("facts") or {}).get("age_days")
        recent += age is not None and age <= 14
    found = f"{len(candidates)} result{'s' if len(candidates) != 1 else ''} found"
    if roles != len(candidates):
        found += f", {roles} of them roles"
    line = f"{found}; {len(matches)} agree{'s' if len(matches) == 1 else ''} with every part of your request"
    if recent:
        line += f", {recent} posted in the last two weeks"
    return line + "."


def without_ai(candidates: list[dict[str, Any]], filters: Filters, status: str) -> dict[str, Any]:
    """Matches whose facts agree with every part of the description, in rank order."""
    matches = [
        {"result_id": result["id"], "why": None, "uses": result["facts"]["experience"]}
        for result in candidates
        if result.get("via", "description") == "description"
        and not result.get("disagrees")
        and result.get("matched", {}).get("keyword", True)
        # A search for roles matches roles; a company without a posting stays under All results.
        and (result.get("kind") == "role" or "role" not in filters.kinds)
    ]
    return {
        "mode": "no-ai",
        "status": status,
        "line": STATUS_LINES.get(status, NO_AI_LINE),
        "warning": status in {"limit", "failed"},
        "verdict": count_line(candidates, matches),
        "matches": matches,
        "also_consider": [],
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
    }


def select_pool(candidates: list[dict[str, Any]], size: int = POOL) -> list[dict[str, Any]]:
    """The roles the AI reads: the top of the order, with places kept for the rest.

    About `RESERVED` places go to exploration results and roles without a keyword match, when
    there are any, so they can reach the AI; the others take turns by source (collected, added,
    web), each in order, so one source can't fill the pool. Unused reserved places go back.
    """
    roles = [result for result in candidates if result.get("kind") == "role"]
    if len(roles) <= size:
        return roles
    other = [
        result
        for result in roles
        if result.get("via", "description") != "description"
        or not result.get("matched", {}).get("keyword", True)
    ]
    others = {result["id"] for result in other}
    by_source: dict[str, list[dict[str, Any]]] = {}
    for result in roles:
        if result["id"] not in others:
            by_source.setdefault(str(result.get("origin") or "collected"), []).append(result)
    mixed: list[dict[str, Any]] = []
    while any(by_source.values()):
        for queue in by_source.values():
            if queue:
                mixed.append(queue.pop(0))
    chosen = mixed[: size - min(RESERVED, len(other))]
    chosen += other[: size - len(chosen)]
    order = {result["id"]: position for position, result in enumerate(roles)}
    return sorted(chosen, key=lambda result: order[result["id"]])


def _unreadable(exc: BaseException) -> bool:
    return "unreadable" in str(exc)


def review(
    candidates: list[dict[str, Any]],
    filters: Filters,
    reviewer: Reviewer,
    preferences: dict[str, Any],
    earlier: dict[str, dict[str, Any]] | None = None,
    request: str = "",
) -> dict[str, Any]:
    """One AI review over the pool, checked against the four rules.

    A second call is made only when the answer is unreadable or nothing valid is left of a
    non-empty answer. If that call fails, the first answer's valid picks stay.
    """
    pool = select_pool(candidates)
    payload = evidence(pool, filters, preferences, earlier, request)
    calls = 0
    tokens = {"input": 0, "output": 0}
    meta: dict[str, Any] = {}
    kept: dict[str, Any] = {"verdict": None, "matches": [], "also_consider": [], "assessments": {}}
    problems: list[str] = []
    feedback: list[str] | None = None
    answered = False
    for attempt in range(2):
        calls += 1
        try:
            answer, called = reviewer.review(payload, feedback)
        except Exception as exc:
            if attempt == 0 and _unreadable(exc):
                feedback = ["The answer couldn't be read as the required JSON. Answer again."]
                continue
            if attempt == 0:
                raise
            break  # the retry failed: keep what the first answer had
        meta = called
        tokens["input"] += meta.get("input_tokens") or 0
        tokens["output"] += meta.get("output_tokens") or 0
        checked, found = validate(answer, pool, filters)
        if not answered or checked["matches"] or checked["also_consider"]:
            kept, problems = checked, found
        answered = True
        picked = bool(answer.get("matches") or answer.get("also_consider"))
        if kept["matches"] or kept["also_consider"] or not picked:
            break
        feedback = found
    if not meta:
        raise RuntimeError("The review returned an unreadable result twice.")
    return {
        "mode": "ai",
        "status": "ok",
        "line": None,
        "warning": False,
        "verdict": kept["verdict"],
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
