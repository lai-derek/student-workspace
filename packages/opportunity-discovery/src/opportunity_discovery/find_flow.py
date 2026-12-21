"""One Find flow for every entry point: Opportunities, Outreach and the Assistant.

The student types a request and presses Find (or Send in the Assistant). From there nothing
needs their approval:

1. `gather`: the description's searches, local and (when a web search key is set up) on the
   web, plus about two exploration searches; every query passes `check_outbound`.
2. Facts for every candidate (`find_facts`), which never remove a candidate.
3. One AI review (`find_review.review`) when AI is connected, on and under today's cap;
   otherwise the result without AI.

The run file keeps the fields and their sources, the queries sent and pages read, every
candidate with its facts, and the result with the model, how it was chosen, the time, the
input fingerprint and call and token counts. Cancel keeps what was found.

1.1 replaces only `gather` with an agent-driven search loop; facts, review and storage stay.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from student_workspace.state import WorkspaceStateError, utc_now

from . import finder, web_search
from .find_facts import facts as compute_facts
from .find_review import Reviewer, annotate, left_out, review, without_ai
from .finder import Corpus, Filters, SearchRequest

EXPLORE_LOCAL = 20
MAX_SEARCHES = 8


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
) -> list[dict[str, Any]]:
    """The candidate-gathering step: the only step 1.1's search loop replaces."""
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
    planned: list[tuple[str, str]] = []
    for query, via in [
        *((query, "description") for query in web_search.build_queries(filters, request.limits)),
        *web_search.exploration_queries(filters),
    ]:
        if query not in {sent for sent, _via in planned}:
            planned.append((query, via))
    planned = planned[:MAX_SEARCHES]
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
    reviewer: Reviewer | None,
) -> dict[str, Any]:
    """The AI review when it may run now, otherwise the result without AI, said plainly."""
    from student_workspace.agent.opportunity_evaluation import OpportunityEvaluator

    from .auto_evaluation import _profile_facts, find_review_status, record_find_review

    reviewer = reviewer or OpportunityEvaluator(root)  # type: ignore[assignment]
    assert reviewer is not None
    roles = [result for result in candidates if result.get("kind") == "role"]
    if not roles:
        return without_ai(candidates, filters, "no-roles")
    status = find_review_status(root, reviewer)  # type: ignore[arg-type]
    if status != "ok":
        return without_ai(candidates, filters, status)
    preferences = _profile_facts(profile or {})
    keys = _fingerprints(candidates, corpus, profile)
    try:
        result = review(candidates, filters, reviewer, preferences, _earlier(root, keys))
    except Exception:  # noqa: BLE001 - a failed review falls back to the result without AI
        record_find_review(root, {})
        return without_ai(candidates, filters, "failed")
    result["fingerprint"] = _input_fingerprint(roles[:40], filters, preferences)
    stored = {
        identifier: {keys[identifier]: assessment}
        for identifier, assessment in result.pop("assessments", {}).items()
        if identifier in keys
    }
    record_find_review(root, stored)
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
) -> dict[str, Any]:
    """Search, compute facts and review, in one run that every entry point reads the same way."""
    projects = projects or []
    corpus = corpus if corpus is not None else finder.workspace_corpus(root)

    def save(state: dict[str, Any]) -> None:
        finder.write_run(root, state)

    state = run or finder.run_local(
        root, request, corpus=corpus, profile=profile, projects=projects, interpretation=interpretation
    )
    state["flow"] = "find"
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
    )
    for result in candidates:
        result["facts"] = compute_facts(result, request.filters)
    annotate(candidates, request.filters)
    state["results"] = finder.rank(candidates)
    if finder.cancelled(state["id"]):
        state["review"] = without_ai(state["results"], request.filters, "cancelled")
        state["review"]["line"] = "Stopped. These are the results found before you cancelled."
    else:
        _say(state, "Reviewing what was found…", save)
        state["review"] = decide(
            root, state["results"], request.filters, corpus=corpus, profile=profile, reviewer=reviewer
        )
    shown = {row["result_id"] for row in state["review"]["matches"]} | {
        row["result_id"] for row in state["review"]["also_consider"]
    }
    state["left_out"] = left_out(state["results"], shown)
    state["explanation"] = None if state["results"] else state.get("explanation")
    web = state["sources"].get("web", {})
    status = web.get("status")
    state["status"] = (
        "cancelled"
        if status == "cancelled" or finder.cancelled(state["id"])
        else "partial"
        if status in {"partial", "rate_limited", "timeout", "unavailable", "failed", "exhausted", "blocked"}
        else "done"
    )
    _say(state, "Done.", None)
    finder.write_run(root, state)
    return state
