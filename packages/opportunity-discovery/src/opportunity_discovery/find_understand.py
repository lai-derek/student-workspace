"""Find's first step: the AI reads the student's request and writes the web searches.

One AI call reads the whole request, as typed, with the background the student may share
(profile interests, major and year, project titles and résumé bullets, résumé skills), the
fields the student set by hand and the questions already asked. It returns what it understood
(the editable chips, including `other_wants` such as "small teams"), up to eight searches, and a
question only when no useful search is possible without the answer.

- A field the student set by hand wins over the AI's reading.
- A question already asked is never asked again; a broad answer is searched broadly.
- Every search passes `check_outbound` before it goes anywhere; one that fails is dropped and
  the progress line says so without repeating it. The web search service only ever gets the
  searches, never the request or the background.
- Without AI, or when the call fails, the request is read with the app's patterns and the
  standard searches are used, and one line says so.

What may be sent, and what may not, is in docs/decisions.md (2026-12-22) and the notice in
`student_workspace.agent.opportunity_evaluation`.
"""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path
from typing import Any, Protocol

from pydantic import ValidationError

from . import finder, web_search
from .finder import Filters

MAX_QUERIES = 8
FIELDS = ("location", "term", "interests", "engagement", "level", "other_wants")
# What the app's own patterns also read; the AI's reading doesn't replace these.
PATTERN_FIELDS = (*FIELDS, "category", "smaller_companies", "hands_on")
PATTERNS_LINE = (
    "AI isn't connected, so the app read your request with simple patterns and wrote standard "
    "searches. Phrases such as “small teams” aren't used."
)
FAILED_LINE = (
    "The AI couldn't read your request just now, so the app read it with simple patterns and wrote "
    "standard searches."
)
DROPPED_LINE = "Left out {count} search{plural} that would have included private details."


class Reader(Protocol):
    def understand(self, request: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]: ...


def resume_skills(root: Path, limit: int = 30) -> list[str]:
    """The skills on the student's most recently edited résumé version, as single names."""
    from student_workspace.studio.store import Studio

    try:
        with Studio(root) as studio:
            latest = "SELECT skills FROM versions ORDER BY updated_at DESC LIMIT 1"
            row = studio.conn.execute(latest).fetchone()
    except Exception:  # noqa: BLE001 - no résumé, or an unreadable one, means no listed skills
        return []
    found: list[str] = []
    for line in json.loads(row["skills"]) if row else []:
        for name in re.split(r"[,;·•|]", str(line.get("value") or "")):
            name = name.strip()
            if name and name not in found and len(name) <= 60:
                found.append(name)
    return found[:limit]


def background(root: Path, profile: dict[str, Any] | None, projects: list[dict[str, Any]]) -> dict[str, Any]:
    """What the request-reading call may know about the student, and nothing else.

    Profile interests, major and year, selected screening preferences already sent today,
    project titles with their résumé bullets, and résumé skills. Never a name, contact details,
    links, the full résumé, entry notes or ownership notes.
    """
    from .auto_evaluation import _profile_facts

    profile = profile or {}
    return {
        "interests": list(profile.get("interest_keywords") or [])[:12],
        "majors": list(profile.get("majors") or [])[:4],
        "year_in_program": profile.get("year_in_program"),
        "graduation_month": profile.get("graduation_month"),
        "screening_preferences": _profile_facts(profile),
        "projects": [
            {"title": str(project.get("title") or "")[:120], "bullets": str(project.get("text") or "")[:800]}
            for project in projects[:8]
        ],
        "skills": resume_skills(root),
    }


def _same(question: str, earlier: list[str]) -> bool:
    words = set(re.findall(r"\w+", question.lower()))
    for asked in earlier:
        other = set(re.findall(r"\w+", asked.lower()))
        if words and other and len(words & other) / len(words | other) >= 0.6:
            return True
    return False


def _new_question(question: str | None, earlier: list[str]) -> str | None:
    """A question to ask now: never one asked already."""
    if not question or not question.strip() or _same(question, earlier):
        return None
    return question.strip()


def given_fields(filters: Filters) -> set[str]:
    """The fields a caller filled in, which count as set by hand when it names none."""
    values = filters.model_dump()
    return {field for field in FIELDS if field != "other_wants" and values.get(field)}


def _from_ai(understood: dict[str, Any], base: Filters) -> dict[str, Any]:
    kind = understood.get("kind_of_opportunity")
    engagement = [kind] if kind in {"internship", "co-op", "research", "fellowship"} else []
    return {
        "location": understood.get("location"),
        "term": understood.get("term"),
        "interests": [value[:60] for value in understood.get("interests") or []][:12],
        "engagement": engagement or ([] if kind == "job" else list(base.engagement)),
        "level": "beginner" if understood.get("level") == "beginner" else None,
        "other_wants": [value[:60] for value in understood.get("other_wants") or []][:8],
    }


def merge(read: dict[str, Any], current: Filters, edited: set[str]) -> Filters:
    """The fields read from the request, with every field the student set by hand kept as set."""
    values = current.model_dump()
    for field in PATTERN_FIELDS:
        if field not in edited and field in read:
            values[field] = read[field]
    try:
        return Filters(**values)
    except ValidationError:
        return current


def checked_queries(
    root: Path, queries: list[tuple[str, str]], markers: list[str]
) -> tuple[list[tuple[str, str]], int]:
    """The searches that pass the privacy check, and how many were dropped."""
    kept: list[tuple[str, str]] = []
    dropped = 0
    for query, via in queries:
        try:
            web_search.check_outbound(root, {"query": query}, markers)
        except web_search.PrivacyError:
            dropped += 1
            continue
        if query not in {sent for sent, _via in kept}:
            kept.append((query, via))
    return kept[:MAX_QUERIES], dropped


def read_request(
    root: Path,
    text: str,
    current: Filters,
    *,
    edited: set[str],
    earlier_questions: list[str],
    reader: Reader | None,
    status: str,
    profile: dict[str, Any] | None,
    projects: list[dict[str, Any]],
    today: date | None = None,
) -> dict[str, Any]:
    """The fields, searches and any question for one Find, read by the AI when it may run now."""
    today = today or date.today()
    patterns = finder.interpret(text, profile, today)
    base = merge(
        {field: patterns["filters"][field] for field in PATTERN_FIELDS if field in patterns["filters"]},
        current,
        edited,
    )
    origins = {key: value for key, value in patterns["origins"].items() if key not in edited} | dict.fromkeys(
        edited & set(FIELDS), "you"
    )
    fallback = {
        "mode": "patterns",
        "filters": base,
        "origins": origins,
        "notes": patterns["notes"],
        "queries": None,
        # The app's own one question when the fields leave the search unclear, never asked twice.
        "question": _new_question(finder.question_for(base) if text.strip() else None, earlier_questions),
        "line": None,
        "meta": None,
    }
    if not text.strip() or reader is None or status != "ok":
        # Fields the student set by hand are searched as they are; nothing to read.
        if text.strip() and status in {"disconnected", "off", "limit"}:
            fallback["line"] = PATTERNS_LINE
        return fallback
    payload = {
        "request": text,
        "today": today.isoformat(),
        "background": background(root, profile, projects),
        "student_set": {field: current.model_dump()[field] for field in sorted(edited & set(FIELDS))},
        "earlier_questions": earlier_questions[-5:],
    }
    try:
        answer, meta = reader.understand(payload)
    except Exception:  # noqa: BLE001 - a failed read falls back to the app's own reading
        return fallback | {"line": FAILED_LINE, "failed": True}
    read = answer.get("understood")
    filters = merge(_from_ai(read if isinstance(read, dict) else {}, base), base, edited)
    raw = answer.get("question")
    question = _new_question(raw if isinstance(raw, str) else None, earlier_questions)
    queries = [
        (row["query"], "explore" if row.get("explores") else "description")
        for row in answer.get("queries") or []
        if isinstance(row, dict) and isinstance(row.get("query"), str) and row["query"].strip()
    ][: MAX_QUERIES * 2]
    origins = {field: "ai" for field in FIELDS if field not in edited} | dict.fromkeys(
        edited & set(FIELDS), "you"
    )
    return {
        "mode": "ai",
        "filters": filters,
        "origins": origins,
        "notes": [],
        "queries": queries,
        "question": question,
        "line": None,
        "meta": meta,
    }
