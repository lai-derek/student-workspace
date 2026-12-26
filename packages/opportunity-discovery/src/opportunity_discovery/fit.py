"""Explain a search result against the student's private profile, from evidence only.

Each line names a requirement or preference, the posting's words, the profile or
project evidence allowed to support it, and one of four states:

- `supported`: the student's own records show it;
- `missing-evidence`: nothing in the profile or projects shows it yet, which never
  means the student can't do it;
- `mismatch`: the posting and the student's stated constraints conflict;
- `unknown`: the posting doesn't say, or the page couldn't be read.

A mandatory qualification is kept apart from a preferred skill, and a missing
preferred skill never disqualifies. Company-only results get relevance notes, never
an eligibility judgment. This runs only in the private workspace: nothing here is
sent to a search service or written to a public export.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .finder import Filters, interest_hits, location_match, term_match

_STOP = {
    "with",
    "and",
    "the",
    "for",
    "from",
    "that",
    "this",
    "have",
    "experience",
    "experiences",
    "knowledge",
    "ability",
    "skills",
    "skill",
    "strong",
    "familiarity",
    "familiar",
    "understanding",
    "working",
    "work",
    "using",
    "years",
    "year",
    "required",
    "requirements",
    "preferred",
    "plus",
    "bonus",
    "must",
    "should",
    "nice",
    "including",
    "related",
    "field",
    "basic",
    "good",
    "excellent",
    "candidates",
    "candidate",
    "students",
    "student",
    "will",
    "able",
    "such",
    "like",
    "other",
    "about",
    "into",
    "least",
    "pursuing",
    "currently",
    "degree",
    "major",
    "majors",
    "coursework",
}
_PREFERRED = re.compile(r"\b(prefer(?:red|ably)?|nice to have|bonus|a plus|desired|ideally)\b", re.I)
_MANDATORY = re.compile(r"\b(required|must|minimum|need to|requirements?:)\b", re.I)


def approved_projects(root: Path) -> list[dict[str, Any]]:
    """The student's project entries in their résumé library, as evidence they approved."""
    from student_workspace.studio.store import Studio

    try:
        with Studio(root) as studio:
            entries = studio.library()
    except Exception:  # noqa: BLE001 - a missing or locked library means no project evidence
        return []
    return [
        {
            "id": entry["id"],
            "title": entry.get("title") or "Untitled project",
            "text": " ".join(bullet["text"] for bullet in entry.get("bullets") or []),
        }
        for entry in entries
        if entry.get("kind") == "project"
    ]


_ASKED = r"(?:qualifications|requirements|skills|experience|success criteria)"
_AND_MORE = rf"(?:\s*(?:&|and|/)\s*{_ASKED})?"
_PREFERRED_HEADING = re.compile(
    rf"(?:preferred|desired|bonus)(?:\s+{_ASKED}{_AND_MORE})?|nice[- ]to[- ]haves?|bonus points|"
    r"(?:these )?qualifications (?:we prefer|(?:that )?would be nice to have)",
    re.I,
)
_REQUIRED_HEADING = re.compile(
    rf"(?:(?:minimum|basic|required|key)\s+)?{_ASKED}{_AND_MORE}|required|qualifications you must have|"
    r"you(?:'ll| will) bring these qualifications|what you(?:'ll| will)? (?:need|bring)|"
    r"what we(?:'re| are) looking for|who you are|you (?:have|bring)",
    re.I,
)
_UNRELATED_HEADING = re.compile(
    r"(?:about\b.*|what we offer|what to expect|(?:our |company )?(?:benefits|perks|culture|values)\b.*|"
    r"(?:pay|salary|compensation)\b.*|equal opportunity\b.*|location|additional information|career centers?|"
    r"learn more\b.*|privacy\b.*|how to apply|responsibilities|roles and responsibilities)",
    re.I,
)


def _heading(line: str) -> str:
    """A line's words without its heading marks: "**Basic Qualifications:**" is "Basic Qualifications"."""
    return line.strip().strip("#*_ \t").rstrip(":").strip("*_ ").replace("’", "'")


def requirement_heading(line: str) -> bool:
    text = _heading(line)
    return bool(_REQUIRED_HEADING.fullmatch(text) or _PREFERRED_HEADING.fullmatch(text))


def unrelated_heading(line: str) -> bool:
    """A marked heading that starts something other than qualifications ("**What We Offer:**")."""
    raw = line.strip()
    marked = raw.startswith(("#", "**")) or raw.endswith(":") or raw.isupper()
    return marked and len(raw) <= 80 and bool(_UNRELATED_HEADING.fullmatch(_heading(raw)))


def requirements(text: str) -> list[dict[str, Any]]:
    """Requirement lines, each marked mandatory or preferred as the posting words it."""
    lines = [
        line.strip(" -•*\t")
        for line in re.split(r"[\n;]|(?<=[.!?])(?<!\bU\.)(?<!\bU\.S\.)\s+(?=[A-Z])", text or "")
        if len(line.strip(" -•*\t")) > 3
    ]
    section_preferred = False
    found = []
    for line in lines[:30]:
        if _PREFERRED_HEADING.fullmatch(_heading(line)):
            section_preferred = True
            continue
        if _REQUIRED_HEADING.fullmatch(_heading(line)):
            section_preferred = False
            continue
        if line.endswith(":") and len(line) <= 80:
            # Any other short line ending in a colon introduces what follows; it asks for nothing itself.
            section_preferred = bool(_PREFERRED.search(line))
            continue
        preferred = bool(_PREFERRED.search(line)) or (section_preferred and not _MANDATORY.search(line))
        found.append({"text": line[:300], "mandatory": not preferred})
    return found


def _keywords(text: str) -> list[str]:
    words = re.findall(r"[a-z][a-z0-9+#-]{2,}", text.lower())
    return list(dict.fromkeys(word for word in words if word not in _STOP and len(word) >= 4))


def _support(
    requirement: str, profile: dict[str, Any], projects: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """The first project or profile field whose own words cover the requirement's key terms."""
    keys = _keywords(requirement)
    if not keys:
        return None
    needed = 1 if len(keys) <= 2 else 2
    for project in projects:
        body = f"{project['title']} {project['text']}".lower()
        hits = [key for key in keys if re.search(rf"(?<![a-z0-9]){re.escape(key)}", body)]
        if len(hits) >= needed:
            return {"kind": "project", "id": project["id"], "title": project["title"], "terms": hits}
    for field in ("majors", "interest_keywords"):
        body = " ".join(profile.get(field) or []).lower()
        hits = [key for key in keys if re.search(rf"(?<![a-z0-9]){re.escape(key)}", body)]
        if len(hits) >= needed:
            return {"kind": "profile", "id": field, "title": field.replace("_", " "), "terms": hits}
    return None


def _screening_conflicts(result: dict[str, Any], profile: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Hard conflicts the deterministic screening already recognizes, such as a required graduate degree."""
    if not profile or result["kind"] != "role":
        return []
    from .screening import screen_candidate, validate_profile

    try:
        checked = validate_profile(profile)
        candidate = {
            "opportunity_id": result["id"],
            "title": result.get("title"),
            "requirements_text": result.get("requirements_text"),
            "location_text": result["evidence"]["location"]["value"],
            "engagement_type": result.get("engagement"),
            "application_state": "closed" if result.get("opening") == "closed" else None,
        }
        screened = screen_candidate(candidate, checked)
    except Exception:  # noqa: BLE001 - an incomplete profile only means fewer known conflicts
        return []
    codes = {"source-closed", "experienced-role", "graduate-degree-required"}
    return [
        {
            "requirement": reason["message"],
            "kind": "constraint",
            "mandatory": True,
            "posting_evidence": reason["evidence"][:300],
            "profile_evidence": None,
            "status": "mismatch",
        }
        for reason in screened["reasons"]
        if reason["code"] in codes
    ]


def explain(
    result: dict[str, Any],
    filters: Filters,
    profile: dict[str, Any] | None,
    projects: list[dict[str, Any]],
) -> dict[str, Any]:
    profile = profile or {}
    items: list[dict[str, Any]] = []
    location = result["evidence"]["location"]["value"]
    place = location_match(filters.location, location)
    if filters.location:
        items.append(
            {
                "requirement": f"Near {filters.location}",
                "kind": "constraint",
                "mandatory": True,
                "posting_evidence": location,
                "profile_evidence": {"kind": "filter", "id": "location", "title": "your search", "terms": []},
                "status": {"match": "supported", "mismatch": "mismatch"}.get(place, "unknown"),
            }
        )
    if result["kind"] == "role" and filters.term:
        when = term_match(filters.term, result.get("term"))
        items.append(
            {
                "requirement": filters.term.capitalize(),
                "kind": "constraint",
                "mandatory": True,
                "posting_evidence": result.get("term") or "unknown",
                "profile_evidence": {"kind": "filter", "id": "term", "title": "your search", "terms": []},
                "status": {"match": "supported", "mismatch": "mismatch"}.get(when, "unknown"),
            }
        )
    items += _screening_conflicts(result, profile)
    work = result["evidence"]["work"]["value"]
    interests = list(dict.fromkeys([*filters.interests, *(profile.get("interest_keywords") or [])]))
    for interest in interest_hits(interests, work, result.get("title"), result.get("requirements_text")):
        support = _support(interest, profile, projects)
        items.append(
            {
                "requirement": interest,
                "kind": "relevance" if result["kind"] == "company" else "interest",
                "mandatory": False,
                "posting_evidence": _quote(f"{result.get('title') or ''} {work}", interest),
                "profile_evidence": support
                or {"kind": "profile", "id": "interests", "title": "your interests", "terms": [interest]},
                "status": "supported",
            }
        )
    if result["kind"] == "role":
        for requirement in requirements(result.get("requirements_text") or ""):
            support = _support(requirement["text"], profile, projects)
            items.append(
                {
                    "requirement": requirement["text"],
                    "kind": "requirement" if requirement["mandatory"] else "preferred",
                    "mandatory": requirement["mandatory"],
                    "posting_evidence": requirement["text"],
                    "profile_evidence": support,
                    "status": "supported" if support else "missing-evidence",
                }
            )
        if not result.get("requirements_text"):
            items.append(
                {
                    "requirement": "Requirements",
                    "kind": "requirement",
                    "mandatory": True,
                    "posting_evidence": "The source didn't state requirements.",
                    "profile_evidence": None,
                    "status": "unknown",
                }
            )
    else:
        items.append(
            {
                "requirement": "Open roles",
                "kind": "relevance",
                "mandatory": False,
                "posting_evidence": _opening_evidence(result),
                "profile_evidence": None,
                "status": "unknown" if result.get("opening") != "verified-opening" else "supported",
            }
        )
    supported = [item["requirement"] for item in items if item["status"] == "supported"]
    hard = [item["requirement"] for item in items if item["status"] == "mismatch" and item["mandatory"]]
    missing = [item["requirement"] for item in items if item["status"] == "missing-evidence"]
    unknown = [item["requirement"] for item in items if item["status"] == "unknown"]
    gap = next(
        (item for item in items if item["status"] == "missing-evidence" and not item["mandatory"]),
        next((item for item in items if item["status"] == "missing-evidence"), None),
    )
    return {
        "items": items,
        "supported": supported,
        "missing": missing,
        "hard_conflicts": hard,
        "unknown": unknown,
        "gap": gap["requirement"] if gap else None,
        "summary": _summary(result, supported, missing, hard, unknown),
        "answers": answers(result, items),
    }


def answers(result: dict[str, Any], items: list[dict[str, Any]]) -> dict[str, Any]:
    """The five questions a student asks about a result, answered only from what was read.

    `why` says what in the search and the posting brought it up; `matches` the requirements
    the student's own records support; `disqualifiers` what could rule them out, confirmed or
    not; `verified` when and where the opening was last read successfully, and whether a later
    read failed; `unknown` what no source said. A saved reference is never called verified.
    """
    why = [
        {"reason": f"Matches your search: {item['requirement']}", "evidence": item["posting_evidence"]}
        for item in items
        if item["kind"] == "constraint" and item["status"] == "supported"
    ]
    why += [
        {"reason": f"Mentions your interest “{item['requirement']}”", "evidence": item["posting_evidence"]}
        for item in items
        if item["kind"] in {"interest", "relevance"} and item["status"] == "supported"
    ]
    source = result.get("source") or result.get("origin") or "unknown"
    why.append({"reason": f"Found through {source}", "evidence": result.get("source_url")})
    matches = [
        {"requirement": item["requirement"], "mandatory": item["mandatory"], "from": item["profile_evidence"]}
        for item in items
        if item["kind"] in {"requirement", "preferred"} and item["status"] == "supported"
    ]
    confirmed = [
        {"requirement": item["requirement"], "evidence": item["posting_evidence"]}
        for item in items
        if item["status"] == "mismatch" and item["mandatory"]
    ]
    uncertain = [
        {
            "requirement": item["requirement"],
            "why": "no evidence in your profile or projects yet"
            if item["status"] == "missing-evidence"
            else "the source doesn't say",
        }
        for item in items
        if item["mandatory"] and item["status"] in {"missing-evidence", "unknown"}
    ]
    reference = result.get("origin") == "added" or bool(result.get("reference_only"))
    stale = result.get("stale_since")
    last_success = result.get("last_success") or (None if stale else result.get("observed_at"))
    verified = {
        "opening": result.get("opening", "unknown"),
        "reference_only": reference,
        "last_success": last_success,
        "source": source,
        "source_url": result.get("source_url"),
        "failed_since": stale,
        "statement": _verified_statement(
            result.get("opening", "unknown"), reference, last_success, source, stale
        ),
    }
    unknown = [item["requirement"] for item in items if item["status"] == "unknown"]
    if result.get("kind") == "role":
        for label, value in (
            ("Term", result.get("term")),
            ("Pay", result.get("pay")),
            ("Deadline", result.get("deadline")),
            ("Location", (result.get("evidence") or {}).get("location", {}).get("value")),
        ):
            if value in (None, "", "unknown") and label not in unknown:
                unknown.append(label)
    return {
        "why": why,
        "matches": matches,
        "disqualifiers": {"confirmed": confirmed, "uncertain": uncertain},
        "verified": verified,
        "unknown": unknown,
    }


def _verified_statement(
    opening: str, reference: bool, last_success: str | None, source: str, failed_since: str | None
) -> str:
    if reference:
        return "A link you saved. Saving it doesn't confirm that the opening exists."
    when = f" on {str(last_success)[:10]}" if last_success else ""
    text = {
        "verified-opening": f"Seen on the employer's own site{when}.",
        "listed": f"Listed by {source}{when}; not yet seen on the employer's own site.",
        "no-opening-found": f"No opening found in the sources checked{when}.",
        "closed": f"Marked closed by {source}{when}.",
    }.get(opening, "Not verified yet.")
    if failed_since:
        text += (
            f" A later check failed on {str(failed_since)[:10]}, so this is from the last successful read."
        )
    return text


def _opening_evidence(result: dict[str, Any]) -> str:
    """One sentence on why the company's opening status is what it is."""
    from .web_search import OPENING_REASONS

    reason = result.get("opening_reason")
    if reason in OPENING_REASONS:
        text = OPENING_REASONS[reason]
        if reason == "stale" and result.get("last_success"):
            text += f" Last successful read: {str(result['last_success'])[:10]}."
        return text
    return {
        "no-opening-found": "No opening found in checked sources.",
        "verified-opening": "An opening is listed on the company's own pages.",
    }.get(
        result.get("opening", "unknown"),
        OPENING_REASONS["needs-check"] if result.get("possible_roles") else "Not checked yet.",
    )


def _quote(text: str, term: str) -> str:
    match = re.search(re.escape(term.split()[0]), text, re.I)
    if not match:
        return text[:160]
    start = max(0, match.start() - 60)
    return text[start : match.end() + 100].strip()


def _summary(
    result: dict[str, Any], supported: list[str], missing: list[str], hard: list[str], unknown: list[str]
) -> str:
    """A short evidence summary for the Assistant. It never states a percentage or a verdict."""
    parts = []
    if supported:
        parts.append("Supported: " + "; ".join(supported[:3]) + ".")
    if hard:
        parts.append("Conflicts: " + "; ".join(hard[:2]) + ".")
    if missing:
        parts.append("No evidence yet for: " + "; ".join(missing[:2]) + ".")
    if unknown:
        parts.append("Unknown: " + "; ".join(unknown[:2]) + ".")
    if result["kind"] == "company":
        parts.append("This describes the company's relevance, not whether you qualify for a job.")
    return " ".join(parts) or "Nothing in the sources bears on your profile yet."
