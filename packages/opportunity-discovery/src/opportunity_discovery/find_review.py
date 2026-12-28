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

Which roles reach the AI, in two passes: the AI first skims short entries (title, employer,
place, age, type) for up to `SKIM` roles and chooses up to `READ` to read in full; the review
then reads those. Ids it didn't see are ignored, and unused places go to the top of the order.
A reviewer without the skim step, or a skim that fails, falls back to one pass over the top of
the order, with about ten places kept for exploration results and roles without a keyword match,
and a mix of sources. The order puts roles that agree with the request first and roles of another
type (a senior role for an internship request) last, and the same role listed twice is read once.
Unused places never go to a role of another type.

Companies worth emailing: companies that list no matching role reach the review apart from the
roles, and it may name up to three that fit the request, each with why. They're never openings.

The model sees the request as typed, what was understood, selected screening preferences and
each candidate's public facts, through the evaluator's privacy filter. It never receives the
student's name, contact details, full résumé or private notes.

Without AI (not connected, turned off, or the day's cap used), matches are the candidates
whose facts agree with every part of the request, in order, and there's no "also worth a
look". When the AI recommends nothing, those matches are shown under a line that says so.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, datetime
from typing import Any, Protocol

from .find_facts import TYPE_LABELS, WANTED_TYPES, disagreements, nearby
from .finder import Filters, spread

POOL = 60
# Two-pass review: short entries the AI skims, and how many full postings it then reads.
SKIM = 300
READ = 60
COMPANIES = 10
EMAIL_PICKS = 3
# The same two limits when the student searches for companies, in Outreach.
COMPANY_SEARCH = (24, 8)
# Places in the pool kept for exploration results and roles without a keyword match.
RESERVED = 10
SHOWN = 10
# For an internship or co-op request, these clearly labeled types are never a match.
NOT_INTERNSHIPS = frozenset({"new-grad", "experienced"})
NOTHING_LINE = "The AI didn't recommend any of these results. These agree with every part of your request:"
NO_AI_LINE = "Connect AI for recommendations, including options outside your description."
UNAVAILABLE_LINE = "The AI couldn't be reached, so it hasn't reviewed these results. Try again later."
STATUS_LINES = {
    "disconnected": NO_AI_LINE,
    "off": "AI review is off in Settings, so the AI hasn't reviewed these results.",
    "limit": "Today's AI limit is used up, so the AI hasn't reviewed these results. Change it in Settings.",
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
    *,
    companies: list[dict[str, Any]] | None = None,
    follow_ups: list[str] | None = None,
    recent_choices: str | None = None,
) -> dict[str, Any]:
    """What the model receives: the request, what was understood, selected preferences and each
    candidate's public facts, including how many days ago it was posted (null when unknown), the
    companies that list no matching role, and, when there are any, the student's follow-ups and
    the summary of their recent choices."""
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
            "opening": "live today" if fact.get("live") else fact["opening"],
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
    body: dict[str, Any] = {
        "request": request,
        "understood": _request(filters),
        "screening_preferences": preferences,
        "candidates": candidates,
        "companies": [_company_row(result) for result in companies or []],
    }
    if follow_ups:
        body["follow_ups"] = list(follow_ups)
    if recent_choices:
        body["recent_choices"] = recent_choices
    return body


def _company_row(result: dict[str, Any]) -> dict[str, Any]:
    fact = result["facts"]
    return {
        "result_id": result["id"],
        "name": result.get("employer") or result.get("title"),
        "location": fact["location"],
        "metro": fact["metro"],
        "fields": fact["fields"],
        "opening": fact["opening"],
        "work_excerpt": str(result["evidence"]["work"]["value"] or "")[:300],
    }


def email_candidates(candidates: list[dict[str, Any]], size: int = COMPANIES) -> list[dict[str, Any]]:
    """Companies that list no matching role, nearby ones first, for "worth emailing"."""
    companies = [
        result
        for result in candidates
        if result.get("kind") == "company"
        and result.get("opening") not in {"verified-opening", "listed", "closed"}
    ]
    companies.sort(key=lambda result: not (result.get("facts") or {}).get("nearby"))
    return companies[:size]


SKIM_COLUMNS = ("result_id", "title", "employer", "place", "age_days", "role_type", "found_by", "agrees")


def skim_entries(roles: list[dict[str, Any]]) -> list[list[Any]]:
    """The short entries the first pass reads, one row each in `SKIM_COLUMNS` order: no posting
    text. Rows instead of objects keep a few hundred entries small."""
    return [
        [
            result["id"],
            result.get("title"),
            result.get("employer"),
            result["facts"]["location"],
            result["facts"].get("age_days"),
            result["facts"]["role_type"],
            "request" if result.get("via", "description") == "description" else "exploration",
            not result.get("disagrees"),
        ]
        for result in roles
    ]


def reading_order(roles: list[dict[str, Any]], filters: Filters | None) -> list[dict[str, Any]]:
    """The roles in the order they should reach the AI, each listed once.

    Fit and recency alone let hundreds of senior roles that share a keyword crowd out internships,
    so roles that agree with more of the request go first and roles of another type go last.
    """
    if filters is not None:
        roles = sorted(
            roles,
            key=lambda result: (_type_conflict(result, filters), len(result.get("disagrees") or [])),
        )
    kept: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for result in roles:
        title = " ".join(re.findall(r"[a-z0-9]+", str(result.get("title") or "").lower()))
        # "Apex Technology, Inc." and "Apex Technology Inc" are one employer.
        employer = re.sub(
            r"\b(?:inc|llc|ltd|corp|co)\b|[^a-z0-9]", "", str(result.get("employer") or "").lower()
        )
        place = str((result.get("facts") or {}).get("metro") or (result.get("facts") or {}).get("location"))
        key = (f"{title}|{place}", employer or result["id"])
        if key not in seen:
            seen.add(key)
            kept.append(result)
    return kept


def chosen_to_read(
    answer: dict[str, Any],
    listed: list[dict[str, Any]],
    size: int = READ,
    *,
    filters: Filters | None = None,
    first: list[str] | None = None,
) -> list[dict[str, Any]]:
    """The roles the skim chose, in its order, only from what it was shown; unused places go to
    the top of the order, never to a role of another type. `first` names roles read whatever the
    skim chose, such as those a follow-up's answer named."""
    by_id = {result["id"]: result for result in listed}
    picked: list[dict[str, Any]] = []
    for identifier in [*(first or []), *(answer.get("read") or [])]:
        result = by_id.pop(str(identifier), None)
        if result is not None and len(picked) < size:
            picked.append(result)
    for result in listed:
        if len(picked) >= size:
            break
        if result["id"] in by_id and not (filters is not None and _type_conflict(result, filters)):
            picked.append(result)
            by_id.pop(result["id"])
    return picked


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


def _sentences(text: str, limit: int) -> str:
    """The text cut at its last whole sentence within the limit, never inside a word."""
    text = text.strip()
    if len(text) <= limit:
        return text
    head = text[:limit]
    end = max(head.rfind(". "), head.rfind("! "), head.rfind("? "))
    return head[: end + 1] if end > 0 else f"{head[: head.rfind(' ')]}…"


def _name_employer(result: dict[str, Any], name: Any) -> None:
    """Show the hiring company as the AI read it: a listing can name a job site or a web address."""
    if isinstance(name, str) and name.strip():
        result["employer"] = " ".join(name.split())[:80]


def validate(
    answer: dict[str, Any],
    pool: list[dict[str, Any]],
    filters: Filters,
    companies: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """The answer with only picks that keep the four rules, and every pick removed, in plain words.

    Displayed text is shortened, never a reason to remove a pick; an item in `uses` that isn't
    the role's experience is taken out of `uses` and the pick stays. A pick shows the
    hiring company the AI read in its posting.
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
        _name_employer(result, row.get("employer"))
        why = _sentences(str(row.get("why") or ""), 240)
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
        _name_employer(result, row.get("employer"))
        also.append(
            {
                "result_id": identifier,
                "label": str(row.get("label") or "").strip()[:60] or "Worth a look",
                "why": _sentences(str(row.get("why") or ""), 240),
                "trade_off": _sentences(str(row.get("trade_off") or ""), 220),
            }
        )
    emails: list[dict[str, Any]] = []
    email_ids = {result["id"] for result in companies or []}
    picks = EMAIL_PICKS if "role" in filters.kinds else COMPANY_SEARCH[1]
    for row in answer.get("companies_to_email") or []:
        if not isinstance(row, dict) or row.get("result_id") not in email_ids:
            problems.append("companies_to_email: only companies from `companies`")
            continue
        identifier = row["result_id"]
        if identifier in seen or len(emails) >= picks:
            continue
        seen.add(identifier)
        emails.append({"result_id": identifier, "why": _sentences(str(row.get("why") or ""), 240)})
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
        "verdict": _sentences(verdict, 480) if isinstance(verdict, str) and verdict.strip() else None,
        "matches": matches,
        "also_consider": also,
        "companies": emails,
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
    agree = "1 agrees" if len(matches) == 1 else f"{len(matches) or 'none'} agree"
    line = f"{found}; {agree} with every part of your request"
    if recent:
        line += f", {recent} posted in the last two weeks"
    return line + "."


CLOSEST_LINE = "Nothing found agrees with every part of your request. These come closest:"
# A role that differs in one of these isn't close, whatever else agrees.
NOT_CLOSE = {"another role type", "needs more experience"}


def closest(candidates: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Up to three roles about the right work that differ in one stated way, when nothing agrees."""
    near = [
        result
        for result in candidates
        if result.get("kind") == "role"
        and result.get("matched", {}).get("keyword", True)
        and len(result.get("disagrees") or []) == 1
        and not NOT_CLOSE.intersection(result["disagrees"])
    ]
    near.sort(key=lambda result: result["disagrees"][0].endswith("not stated"))
    rows = [
        {
            "result_id": result["id"],
            "why": f"Differs: {result['disagrees'][0]}.",
            "uses": result["facts"]["experience"],
        }
        for result in near[:3]
    ]
    return {"line": CLOSEST_LINE, "matches": rows} if rows else None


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
        "fallback": None if matches else closest(candidates),
        "mode": "no-ai",
        "status": status,
        "line": STATUS_LINES.get(status, NO_AI_LINE),
        "warning": status in {"limit", "failed"},
        "verdict": count_line(candidates, matches),
        "matches": matches,
        "also_consider": [],
        "companies": [],
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
    }


def select_pool(
    candidates: list[dict[str, Any]], size: int = POOL, filters: Filters | None = None
) -> list[dict[str, Any]]:
    """The roles the AI reads: the top of the order, with places kept for the rest.

    About `RESERVED` places go to exploration results and roles without a keyword match, when
    there are any, so they can reach the AI; the others take turns by source (collected, added,
    web), each in order, so one source can't fill the pool. Unused reserved places go back.
    """
    roles = reading_order([result for result in candidates if result.get("kind") == "role"], filters)
    if len(roles) <= size:
        return roles
    roles = spread(roles)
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
    *,
    follow_ups: list[str] | None = None,
    recent_choices: str | None = None,
    first: list[str] | None = None,
    check: Callable[[list[dict[str, Any]]], object] | None = None,
) -> dict[str, Any]:
    """The AI review: a skim of short entries, then one full read checked against the four rules.

    A second full read is made only when the answer is unreadable or nothing valid is left of a
    non-empty answer. If that call fails, the first answer's valid picks stay. `check` completes
    the facts of the roles about to be read, such as when they were posted.
    """
    calls = 0
    tokens = {"input": 0, "output": 0}
    passes: list[dict[str, Any]] = []
    roles = [result for result in candidates if result.get("kind") == "role"]
    skimmer = getattr(reviewer, "skim", None)
    pool: list[dict[str, Any]] | None = None
    if callable(skimmer) and len(roles) > READ:
        listed = select_pool(candidates, SKIM, filters)
        shown = {result["id"] for result in listed}
        listed += [result for result in roles if result["id"] in set(first or []) - shown]
        calls += 1
        try:
            answer, called = skimmer(
                {
                    "request": request,
                    "understood": _request(filters),
                    "stage": preferences.get("opportunity_focus"),
                    "read": READ,
                    "columns": list(SKIM_COLUMNS),
                    "entries": skim_entries(listed),
                }
            )
        except Exception:  # noqa: BLE001 - a failed skim falls back to one pass
            passes.append({"pass": "skim", "ok": False, "entries": len(listed)})
        else:
            tokens["input"] += called.get("input_tokens") or 0
            tokens["output"] += called.get("output_tokens") or 0
            pool = chosen_to_read(answer, listed, filters=filters, first=first)
            passes.append(
                {
                    "pass": "skim",
                    "ok": True,
                    "entries": len(listed),
                    "chosen": len(pool),
                    "input_tokens": called.get("input_tokens"),
                    "output_tokens": called.get("output_tokens"),
                }
            )
    if pool is None:
        pool = select_pool(candidates, filters=filters)
    if check is not None:
        with suppress(Exception):  # what isn't known stays unknown
            check(pool)
    companies = email_candidates(candidates, COMPANIES if "role" in filters.kinds else COMPANY_SEARCH[0])
    payload = evidence(
        pool,
        filters,
        preferences,
        earlier,
        request,
        companies=companies,
        follow_ups=follow_ups,
        recent_choices=recent_choices,
    )
    meta: dict[str, Any] = {}
    kept: dict[str, Any] = {
        "verdict": None,
        "matches": [],
        "also_consider": [],
        "companies": [],
        "assessments": {},
    }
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
        passes.append(
            {
                "pass": "read",
                "ok": True,
                "roles": len(pool),
                "input_tokens": meta.get("input_tokens"),
                "output_tokens": meta.get("output_tokens"),
            }
        )
        checked, found = validate(answer, pool, filters, companies)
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
        "companies": kept.get("companies") or [],
        "assessments": kept["assessments"],
        "dropped": problems,
        "model": meta.get("model"),
        "source": meta.get("source"),
        "chosen": meta.get("chosen"),
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "calls": calls,
        "tokens": tokens if any(tokens.values()) else None,
        "passes": passes,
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
