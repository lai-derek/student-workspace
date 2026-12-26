"""One Find flow for every entry point: Opportunities, Outreach and the Assistant.

The AI leads; the app gathers, protects privacy and shows facts. The student types a request
and presses Find (or Send in the Assistant). From there nothing needs their approval:

1. `find_understand.read_request`: the AI reads the whole request with the background the
   student may share and writes the searches. Fields the student set by hand win. Without AI,
   the app's patterns read it and the standard searches are used, and a line says so.
2. `gather`: what's collected, and (when a web search key is set up) the AI's searches on the
   web, plus exploration; every query passes `check_outbound`, and one that fails is left out.
3. Facts for every candidate (`find_facts`), which never remove a candidate.
4. The AI review (`find_review.review`) against the student's own request, when AI is connected,
   on and under today's cap: a skim of short entries, then a full read of the chosen postings;
   otherwise the result without AI.

One Find counts once toward the daily AI cap, however many calls it makes. The run file keeps
the fields and their sources, the queries sent and pages read, every candidate with its facts,
and the result with the model, how it was chosen, the time, the input fingerprint and the
calls and tokens of every AI step. Cancel stops waiting at once and keeps what was found.

1.1 replaces only `gather` with an agent-driven search loop; facts, review and storage stay.
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from student_workspace.state import WorkspaceStateError, atomic_json, read_json, utc_now

from . import choices, find_understand, finder, posting_check, web_search
from .find_facts import facts as compute_facts
from .find_review import NOTHING_LINE, Reviewer, annotate, left_out, review, without_ai
from .finder import Corpus, Filters, SearchRequest

EXPLORE_LOCAL = 20
MAX_SEARCHES = 8
QUESTIONS_KEPT = timedelta(days=1)
NOTICE_LINE = (
    "Find will use AI to read your request once you've seen what it sends (shown above Find). "
    "This time the app read it with simple patterns."
)


class Cancelled(Exception):
    """The student pressed Cancel while an AI step was running."""


def _wait[T](run_id: str, call: Callable[[], T], poll: float = 0.2) -> T:
    """Run `call` beside the run and return its result, or stop waiting as soon as Cancel is pressed.

    The call itself may finish later; its answer is then not used.
    """
    box: dict[str, Any] = {}

    def invoke() -> None:
        try:
            box["value"] = call()
        except BaseException as exc:  # noqa: BLE001 - handed back to the waiting thread
            box["error"] = exc

    worker = threading.Thread(target=invoke, name="find-ai-" + run_id, daemon=True)
    worker.start()
    while worker.is_alive():
        if finder.cancelled(run_id):
            raise Cancelled
        worker.join(poll)
    if "error" in box:
        raise box["error"]
    return box["value"]  # type: ignore[no-any-return]


def earlier_questions(root: Path) -> list[str]:
    """Questions Find asked in the last day, so none is asked twice."""
    asked = read_json(finder._file(root, "questions.json"), {"asked": []}).get("asked") or []
    since = (datetime.now(UTC) - QUESTIONS_KEPT).isoformat()
    return [row["question"] for row in asked if isinstance(row, dict) and str(row.get("at")) >= since]


def remember_question(root: Path, question: str) -> None:
    path = finder._file(root, "questions.json", create=True)
    asked = read_json(path, {"asked": []}).get("asked") or []
    since = (datetime.now(UTC) - QUESTIONS_KEPT).isoformat()
    kept = [row for row in asked if isinstance(row, dict) and str(row.get("at")) >= since][-9:]
    atomic_json(path, {"asked": [*kept, {"question": question, "at": utc_now()}]})


def _say(run: dict[str, Any], text: str, save: Callable[[dict[str, Any]], None] | None) -> None:
    run.setdefault("progress", []).append({"at": utc_now(), "text": text[:240]})
    if save:
        save(run)


def _explore_local(
    root: Path,
    filters: Filters,
    corpus: Corpus,
    known: set[str],
    profile: dict[str, Any] | None,
    projects: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """The same exploration on what's collected: the same kind and area in any field, and the
    same field anywhere. Each keeps its best few, which can only be "also worth a look"."""
    from .fit import explain

    if "role" not in filters.kinds:
        return []
    dismissed = finder.decisions(root)["dismissed"]
    found: list[dict[str, Any]] = []
    for via, change in (
        ("explore-field", {"interests": [], "category": None, "kinds": ["role"]}),
        ("explore-area", {"location": None, "kinds": ["role"]}),
    ):
        if via == "explore-area" and not filters.location:
            continue
        if via == "explore-field" and not (filters.interests or filters.category):
            continue
        wider = filters.model_copy(update=change)
        results = finder.local_search(wider, corpus, dismissed=dismissed)["results"]
        fresh = [result for result in results if result["id"] not in known]
        for result in fresh:
            result["via"] = via
            result["fit"] = explain(result, filters, profile, projects)
        for result in finder.rank(fresh)[:EXPLORE_LOCAL]:
            known.add(result["id"])
            found.append(result)
    return found


def gather(
    root: Path,
    request: SearchRequest,
    run: dict[str, Any],
    *,
    corpus: Corpus,
    profile: dict[str, Any] | None,
    projects: list[dict[str, Any]],
    transport: web_search.Transport | None = None,
    reader: web_search.Reader | None = None,
    save: Callable[[dict[str, Any]], None] | None = None,
    queries: list[tuple[str, str]] | None = None,
) -> list[dict[str, Any]]:
    """The candidate-gathering step: the only step 1.1's search loop replaces.

    `queries` are the AI's searches, each with why it's sent ("description" or "explore"); without
    them the app's standard searches are used. Each is checked for private details first.
    """
    from .fit import explain

    for result in run["results"]:
        result.setdefault("via", "description")
    known = {result["id"] for result in run["results"]}
    explored = _explore_local(root, request.filters, corpus, known, profile, projects)
    results = [*run["results"], *explored]
    if request.mode != "combined":
        return results
    web = run["sources"].setdefault("web", {})
    current = web_search.settings(root)
    key = web_search.search_key(root)
    if finder.cancelled(run["id"]):
        web.update({"status": "cancelled", "detail": "Stopped before web search started."})
        return results
    if not current["external_search"]:
        web.update({"status": "off", "detail": "Web search is turned off in Settings → Web search."})
        return results
    if not key:
        web.update(
            {
                "status": "not_configured",
                "detail": "Web search needs an Exa key. Add one in Settings → Web search.",
            }
        )
        return results
    filters = request.filters
    written = queries or [
        *((query, "description") for query in web_search.build_queries(filters, request.limits)),
        *web_search.exploration_queries(filters),
    ]
    markers = web_search.private_markers(root, request.text)
    planned, dropped = find_understand.checked_queries(root, written, markers)
    planned = planned[:MAX_SEARCHES]
    if dropped:
        _say(
            run,
            find_understand.DROPPED_LINE.format(count=dropped, plural="" if dropped == 1 else "es"),
            save,
        )
    limits = request.limits.model_copy(
        update={"searches": min(max(request.limits.searches, len(planned)), MAX_SEARCHES)}
    )
    try:
        found = web_search.search_web(
            root,
            run,
            filters,
            limits,
            transport=transport or web_search.http_transport,
            key=key,
            reader=reader,
            save=save,
            queries=planned,
            markers=markers,
        )
    except web_search.PrivacyError as exc:
        web.update({"status": "blocked", "detail": str(exc)})
        found = []
    dismissed = finder.decisions(root)["dismissed"]
    found = [result for result in found if result["id"] not in dismissed]
    for result in found:
        result["fit"] = explain(result, filters, profile, projects)
    merged, duplicates = web_search.merge(results, found)
    new = finder.remember_surfaced(root, found)
    for result in merged:
        result["new"] = bool(new.get(result["id"]))
    run["duplicates"] = run.get("duplicates", 0) + duplicates
    return merged


def _fingerprints(
    candidates: list[dict[str, Any]], corpus: Corpus, profile: dict[str, Any] | None
) -> dict[str, str]:
    """Home's fingerprint for each collected or added role, so an assessment is shared by both."""
    from .auto_evaluation import fingerprint

    raw = {row.get("opportunity_id"): row for row in corpus.roles}
    return {
        result["id"]: fingerprint(raw[result["id"]], profile or {})
        for result in candidates
        if result.get("kind") == "role" and result["id"] in raw
    }


def _earlier(root: Path, keys: dict[str, str]) -> dict[str, dict[str, Any]]:
    from .auto_evaluation import evaluations, with_find

    try:
        ledger = with_find(evaluations(root), root)
    except WorkspaceStateError:
        return {}
    found = {}
    for identifier, key in keys.items():
        ticket = ledger.get("attempts", {}).get(identifier, {}).get(key) or {}
        result = ticket.get("result") if ticket.get("status") == "completed" else None
        result = result or ledger.get("find", {}).get(identifier, {}).get(key)
        if isinstance(result, dict) and result.get("assessment"):
            found[identifier] = {"assessment": result["assessment"], "reason": result.get("reason")}
    return found


def _input_fingerprint(
    candidates: list[dict[str, Any]], filters: Filters, preferences: dict[str, Any]
) -> str:
    body = json.dumps(
        {
            "filters": filters.model_dump(),
            "preferences": preferences,
            "candidates": [[result["id"], result.get("facts")] for result in candidates],
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(body.encode()).hexdigest()[:24]


def decide(
    root: Path,
    candidates: list[dict[str, Any]],
    filters: Filters,
    *,
    corpus: Corpus,
    profile: dict[str, Any] | None,
    reviewer: Reviewer,
    status: str,
    request: str = "",
    run_id: str | None = None,
    follow_ups: list[str] | None = None,
    recent_choices: str | None = None,
    first: list[str] | None = None,
) -> dict[str, Any]:
    """The AI review when it may run now, otherwise the result without AI, said plainly.

    The caller counts the Find toward the daily cap once (`record_find_review`), with the
    assessments this returns under `stored`.
    """
    from .auto_evaluation import _profile_facts

    roles = [result for result in candidates if result.get("kind") == "role"]
    if not roles:
        return without_ai(candidates, filters, "no-roles")
    if status != "ok":
        return without_ai(candidates, filters, status)
    preferences = _profile_facts(profile or {})
    keys = _fingerprints(candidates, corpus, profile)

    def call() -> dict[str, Any]:
        return review(
            candidates,
            filters,
            reviewer,
            preferences,
            _earlier(root, keys),
            request,
            follow_ups=follow_ups,
            recent_choices=recent_choices,
            first=first,
            check=lambda pool: posting_check.check(root, pool),
        )

    try:
        result = _wait(run_id, call) if run_id else call()
    except Cancelled:
        raise
    except Exception:  # noqa: BLE001 - a failed review falls back to the result without AI
        failed = without_ai(candidates, filters, "failed")
        failed["calls"] = 1
        return failed
    result["fingerprint"] = _input_fingerprint(roles[:40], filters, preferences)
    result["stored"] = {
        identifier: {keys[identifier]: assessment}
        for identifier, assessment in result.pop("assessments", {}).items()
        if identifier in keys
    }
    if not result["matches"] and not result["also_consider"]:
        # The AI recommended nothing: say so, and show what agrees with the request beneath it.
        plain = without_ai(candidates, filters, "nothing")
        result["fallback"] = {"line": NOTHING_LINE, "matches": plain["matches"]}
    return result


def run(
    root: Path,
    request: SearchRequest,
    *,
    corpus: Corpus | None = None,
    profile: dict[str, Any] | None = None,
    projects: list[dict[str, Any]] | None = None,
    interpretation: dict[str, Any] | None = None,
    transport: web_search.Transport | None = None,
    reader: web_search.Reader | None = None,
    reviewer: Reviewer | None = None,
    run: dict[str, Any] | None = None,
    edited: set[str] | frozenset[str] | None = None,
    notice_seen: bool = True,
    ask: bool = True,
    read_skills: bool = True,
    watch: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Read, search, compute facts and review, in one run every entry point reads the same way.

    `edited` names the fields the student set by hand; they win over the AI's reading. Left out,
    every field the caller filled in counts as set by hand.
    `notice_seen` says the student has been shown what Find sends to AI; until then the request
    is read with the app's patterns.
    `ask` is False when nobody is there to answer, as in a weekly run: it searches with what the
    request does say instead of stopping at a question.
    `read_skills` has the AI name each new role's skills after the review, which only labels them.
    `watch` sees the run each time its progress is saved.
    """
    from student_workspace.agent.opportunity_evaluation import OpportunityEvaluator

    from .auto_evaluation import find_review_status, record_find_review

    projects = projects or []
    corpus = corpus if corpus is not None else finder.workspace_corpus(root)
    ai_reviewer: Any = reviewer or OpportunityEvaluator(root)

    def save(state: dict[str, Any]) -> None:
        finder.write_run(root, state)
        if watch:
            watch(state)

    state = run or finder.new_run(root, request, interpretation)
    state["flow"] = "find"
    state["status"] = "running"
    status = find_review_status(root, ai_reviewer)
    ai: dict[str, Any] = {"calls": 0, "tokens": {"input": 0, "output": 0}, "steps": []}
    state["ai"] = ai
    understand = getattr(ai_reviewer, "understand", None)
    reading_status = status if notice_seen or status != "ok" else "notice"
    _say(state, "Reading your request…", save)
    try:
        read = _wait(
            state["id"],
            lambda: find_understand.read_request(
                root,
                request.text,
                request.filters,
                edited=find_understand.given_fields(request.filters) if edited is None else set(edited),
                earlier_questions=earlier_questions(root),
                reader=ai_reviewer if callable(understand) else None,
                status=reading_status,
                profile=profile,
                projects=projects,
            ),
        )
    except Cancelled:
        if reading_status == "ok" and request.text.strip():
            ai["calls"] += 1  # the request was being read: count the Find once
        return _finish_cancelled(root, state, request.filters, ai, record_find_review)
    if read.get("meta") or read.get("failed"):
        meta = read.get("meta") or {}
        ai["calls"] += 1
        ai["tokens"]["input"] += meta.get("input_tokens") or 0
        ai["tokens"]["output"] += meta.get("output_tokens") or 0
        ai["steps"].append({"step": "read the request", "model": meta.get("model"), "ok": bool(meta)})
    filters = read["filters"]
    state["filters"] = filters.model_dump()
    state["origins"] = read["origins"]
    state["notes"] = read["notes"]
    state["reading"] = {
        "mode": read["mode"],
        "line": NOTICE_LINE if reading_status == "notice" and request.text.strip() else read["line"],
        "queries": [query for query, _via in read["queries"] or []],
    }
    if read["question"] and ask:
        remember_question(root, read["question"])
        state["question"] = read["question"]
        state["status"] = "question"
        _record_once(root, ai, {}, record_find_review)
        _say(state, "One question before searching.", None)
        finder.write_run(root, state)
        return state
    request = request.model_copy(update={"filters": filters})
    finder.search_local(
        root,
        request,
        state,
        corpus=corpus,
        profile=profile,
        projects=projects,
        require_keyword=status != "ok",
    )
    _say(state, "Searched what's collected in your workspace.", save)
    candidates = gather(
        root,
        request,
        state,
        corpus=corpus,
        profile=profile,
        projects=projects,
        transport=transport,
        reader=reader,
        save=save,
        queries=read["queries"],
    )
    for result in candidates:
        result["facts"] = compute_facts(result, request.filters)
    annotate(candidates, request.filters)
    state["results"] = finder.rank(candidates)
    if finder.cancelled(state["id"]):
        return _finish_cancelled(root, state, request.filters, ai, record_find_review)
    _say(state, "Reviewing what was found…", save)
    guide = choices.for_ai(root) if status == "ok" else None
    try:
        state["review"] = decide(
            root,
            state["results"],
            request.filters,
            corpus=corpus,
            profile=profile,
            reviewer=ai_reviewer,
            status=status,
            request=request.text,
            run_id=state["id"],
            recent_choices=guide,
        )
    except Cancelled:
        ai["calls"] += 1
        return _finish_cancelled(root, state, request.filters, ai, record_find_review)
    stored = state["review"].pop("stored", {})
    state["review"]["used_choices"] = bool(guide) and state["review"]["mode"] == "ai"
    if state["review"].get("calls"):
        ai["calls"] += state["review"]["calls"]
        tokens = state["review"].get("tokens") or {}
        ai["tokens"]["input"] += tokens.get("input") or 0
        ai["tokens"]["output"] += tokens.get("output") or 0
        ai["steps"].append(
            {"step": "review", "model": state["review"].get("model"), "ok": state["review"]["mode"] == "ai"}
        )
    if read_skills and status == "ok" and state["review"]["mode"] == "ai":
        try:
            _read_skills(root, state, ai_reviewer, ai)
        except Cancelled:
            return _finish_cancelled(root, state, request.filters, ai, record_find_review)
    _record_once(root, ai, stored, record_find_review)
    shown = {row["result_id"] for row in state["review"]["matches"]} | {
        row["result_id"] for row in state["review"]["also_consider"]
    }
    shown |= {row["result_id"] for row in (state["review"].get("fallback") or {}).get("matches", [])}
    shown |= {row["result_id"] for row in state["review"].get("companies") or []}
    state["left_out"] = left_out(state["results"], shown)
    state["explanation"] = None if state["results"] else state.get("explanation")
    web = state["sources"].get("web", {})
    web_status = web.get("status")
    state["status"] = (
        "cancelled"
        if web_status == "cancelled" or finder.cancelled(state["id"])
        else "partial"
        if web_status
        in {"partial", "rate_limited", "timeout", "unavailable", "failed", "exhausted", "blocked"}
        else "done"
    )
    _say(state, "Done.", None)
    finder.write_run(root, state)
    return state


def _read_skills(root: Path, state: dict[str, Any], reviewer: Any, ai: dict[str, Any]) -> None:
    """Have the AI read the skills of new postings, in the same Find. A failure changes nothing
    but the skill names: the fixed list is used for those roles."""
    from . import skill_names

    call = getattr(reviewer, "skills", None)
    if not callable(call) or not skill_names.unread(root, state["results"]):
        return
    try:
        read = _wait(state["id"], lambda: skill_names.extract(root, state["results"], call))
    except Cancelled:
        ai["calls"] += 1
        raise
    except Exception:  # noqa: BLE001 - skill names fall back to the fixed list
        ai["calls"] += 1
        ai["steps"].append({"step": "read skills", "model": None, "ok": False})
        return
    ai["calls"] += read["calls"]
    ai["tokens"]["input"] += read.get("input_tokens") or 0
    ai["tokens"]["output"] += read.get("output_tokens") or 0
    ai["steps"].append(
        {
            "step": "read skills",
            "model": read.get("model"),
            "ok": True,
            "kept": read["kept"],
            "refused": read["refused"],
        }
    )


def _record_once(
    root: Path,
    ai: dict[str, Any],
    stored: dict[str, Any],
    record: Callable[[Path, dict[str, Any]], None],
) -> None:
    """One Find counts once toward the daily AI cap, however many calls it made."""
    if ai["calls"] and not ai.get("counted"):
        record(root, stored)
        ai["counted"] = True


def _finish_cancelled(
    root: Path,
    state: dict[str, Any],
    filters: Filters,
    ai: dict[str, Any] | None = None,
    record: Callable[[Path, dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    if ai is not None and record is not None:
        _record_once(root, ai, {}, record)
    state["review"] = without_ai(state.get("results") or [], filters, "cancelled")
    state["review"]["line"] = "Stopped. These are the results found before you cancelled."
    shown = {row["result_id"] for row in state["review"]["matches"]}
    state["left_out"] = left_out(state.get("results") or [], shown)
    state["status"] = "cancelled"
    _say(state, "Stopped.", None)
    finder.write_run(root, state)
    return state
