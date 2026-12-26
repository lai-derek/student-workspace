"""Follow-up messages on a Find's results: "more like the second one", "smaller companies",
"why not this one?".

The AI reads the request, earlier follow-ups, the results shown (numbered, with why) and short
entries for everything found, and either answers from those results, chooses the picks again,
or writes more searches. More searches run within the same limits as a Find (8 searches,
10 companies, 100 calls), each checked for private details first. A follow-up counts once
toward the daily AI limit, like a Find. The new result replaces the one shown; every earlier
result stays in the run (`rounds`) and can be opened again. Without AI, a follow-up says so and
changes nothing.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from student_workspace.state import WorkspaceStateError, utc_now

from . import choices, find_flow, find_review, find_understand, finder, web_search
from .find_facts import facts as compute_facts
from .finder import Corpus, Filters, SearchRequest

MAX_FOLLOW_UPS = 10
NO_AI_REPLY = (
    "Follow-ups need AI, and it isn't available right now ({reason}). The results above haven't "
    "changed; you can edit the request or the fields and press Find."
)
REASONS = {
    "disconnected": "AI isn't connected",
    "off": "AI review is off in Settings",
    "limit": "today's AI limit is used up",
}


def _shown(run: dict[str, Any]) -> list[dict[str, Any]]:
    """The results on screen, numbered as the student sees them."""
    review = run.get("review") or {}
    titles = {result["id"]: result for result in run.get("results") or []}
    rows: list[dict[str, Any]] = []
    for section, key in (
        ("match", "matches"),
        ("also worth a look", "also_consider"),
        ("company", "companies"),
    ):
        for row in review.get(key) or []:
            result = titles.get(row["result_id"]) or {}
            rows.append(
                {
                    "number": len(rows) + 1,
                    "section": section,
                    "result_id": row["result_id"],
                    "title": result.get("title"),
                    "employer": result.get("employer"),
                    "why": row.get("why"),
                }
            )
    return rows


def conversation(run: dict[str, Any], text: str) -> dict[str, Any]:
    roles = [result for result in run.get("results") or [] if result.get("kind") == "role"]
    filters = Filters(**(run.get("filters") or {}))
    listed = find_review.select_pool(roles, find_review.SKIM, filters)
    return {
        "request": run.get("request_text") or "",
        "follow_ups": [*(item["text"] for item in run.get("follow_ups") or []), text],
        "understood": run.get("filters") or {},
        "shown": _shown(run),
        "columns": list(find_review.SKIM_COLUMNS),
        "entries": find_review.skim_entries(listed),
    }


def follow_up(
    root: Path,
    run_id: str,
    text: str,
    *,
    reviewer: Any = None,
    corpus: Corpus | None = None,
    profile: dict[str, Any] | None = None,
    projects: list[dict[str, Any]] | None = None,
    transport: web_search.Transport | None = None,
    reader: web_search.Reader | None = None,
    save: Callable[[dict[str, Any]], None] | None = None,
    pending: bool = False,
) -> dict[str, Any]:
    """Answer one follow-up on a finished run, and update its result in place.

    `pending` says `start` already accepted it and marked the run as running."""
    from student_workspace.agent.opportunity_evaluation import OpportunityEvaluator

    from .auto_evaluation import find_review_status, record_find_review

    text = " ".join(text.split())[:500]
    if not text:
        raise WorkspaceStateError("Write a follow-up first.")
    run = finder.read_run(root, run_id)
    if not pending:
        check(run)
    waiting = run.pop("follow_up_pending", None) or {}
    finished = waiting.get("status") or run.get("status")
    if finished not in {"done", "partial"}:
        finished = "done"
    waiting = {"text": text, "at": utc_now(), **waiting, "status": finished}
    ai_reviewer: Any = reviewer or OpportunityEvaluator(root)
    status = find_review_status(root, ai_reviewer)
    entry: dict[str, Any] = {"text": text, "at": utc_now(), "calls": 0}
    follow_ups = run.setdefault("follow_ups", [])
    if status != "ok" or not callable(getattr(ai_reviewer, "follow_up", None)):
        entry.update(
            {
                "reply": NO_AI_REPLY.format(reason=REASONS.get(status, "it can't answer follow-ups")),
                "action": "none",
            }
        )
        follow_ups.append(entry)
        return _finish(root, run, finished)

    def keep(state: dict[str, Any]) -> None:
        # Until it's answered the saved run says so, or closing the app now would leave it running.
        state = {**state, "follow_up_pending": waiting}
        (save or (lambda current: finder.write_run(root, current)))(state)

    ai: dict[str, Any] = run.setdefault("ai", {"calls": 0, "tokens": {"input": 0, "output": 0}, "steps": []})
    try:
        answer, meta = ai_reviewer.follow_up(conversation(run, text))
    except Exception:  # noqa: BLE001 - the results stay as they are
        entry.update(
            {
                "reply": "The AI couldn't answer just now. The results above haven't changed.",
                "action": "failed",
                "calls": 1,
            }
        )
        follow_ups.append(entry)
        ai["calls"] = ai.get("calls", 0) + 1
        record_find_review(root, {})
        return _finish(root, run, finished)
    entry["calls"] = 1
    tokens = ai.setdefault("tokens", {"input": 0, "output": 0})
    tokens["input"] += meta.get("input_tokens") or 0
    tokens["output"] += meta.get("output_tokens") or 0
    entry.update({"reply": answer["reply"], "action": answer["action"]})
    filters = Filters(**(run.get("filters") or {}))
    if answer["action"] in {"review", "search"}:
        run.setdefault("rounds", []).append(
            {
                "label": (follow_ups[-1]["text"] if follow_ups else run.get("request_text"))
                or "Your request",
                "at": (run.get("review") or {}).get("at"),
                "review": run["review"],
                # What this result was over, before a follow-up adds to it: its count, and the
                # results' ids in order, so the earlier list and its total can be shown again.
                "count": len(run.get("results") or []),
                "result_ids": [result["id"] for result in run.get("results") or []],
                "left_out": dict(run.get("left_out") or {}),
                "duplicates": run.get("duplicates") or 0,
            }
        )
        run["status"] = "running"
        keep(run)
        if answer["action"] == "search":
            entry["searches"] = _search_more(
                root,
                run,
                filters,
                answer["queries"],
                corpus=corpus,
                profile=profile,
                projects=projects or [],
                transport=transport,
                reader=reader,
                save=keep,
            )
        decided = find_flow.decide(
            root,
            run["results"],
            filters,
            corpus=corpus if corpus is not None else finder.workspace_corpus(root),
            profile=profile,
            reviewer=ai_reviewer,
            status="ok",
            request=run.get("request_text") or "",
            follow_ups=[*(item["text"] for item in follow_ups), text],
            recent_choices=choices.for_ai(root),
            first=answer.get("include"),
        )
        stored = decided.pop("stored", {})
        entry["calls"] += decided.get("calls") or 0
        decided_tokens = decided.get("tokens") or {}
        tokens["input"] += decided_tokens.get("input") or 0
        tokens["output"] += decided_tokens.get("output") or 0
        run["review"] = decided
        if decided["mode"] == "ai" and decided.get("verdict"):
            # The answer above was written before the new picks; the student reads the one about them.
            entry["reply"] = decided["verdict"]
        elif decided["mode"] != "ai":
            # The review failed: the picks on screen stay rather than change to ones the AI didn't make.
            run["review"] = run["rounds"].pop()["review"]
            decided = run["review"]
            entry.update(
                {
                    "reply": "The AI couldn't choose again just now, so the picks haven't changed.",
                    "action": "failed",
                }
            )
        shown = {
            row["result_id"]
            for key in ("matches", "also_consider", "companies")
            for row in decided.get(key) or []
        }
        shown |= {row["result_id"] for row in (decided.get("fallback") or {}).get("matches", [])}
        run["left_out"] = find_review.left_out(run["results"], shown)
        record_find_review(root, stored)
    else:
        record_find_review(root, {})
    entry["round"] = len(run.get("rounds") or [])
    ai["calls"] = ai.get("calls", 0) + entry["calls"]
    ai.setdefault("steps", []).append({"step": "follow-up", "model": meta.get("model"), "ok": True})
    follow_ups.append(entry)
    return _finish(root, run, finished)


def check(run: dict[str, Any]) -> None:
    """Refuse a follow-up the run can't take now."""
    if run.get("follow_up_pending"):
        raise WorkspaceStateError("The last follow-up is still being answered.")
    if run.get("status") not in {"done", "partial"} or not run.get("review"):
        raise WorkspaceStateError("Wait for this search to finish, then ask again.")
    if len(run.get("follow_ups") or []) >= MAX_FOLLOW_UPS:
        raise WorkspaceStateError("This search has had its follow-ups. Start a new Find to go on.")


INTERRUPTED_REPLY = "The app closed before this was answered. The results above haven't changed."
FAILED_REPLY = "Something went wrong answering this. The results above haven't changed."
_START_LOCK = threading.Lock()


def key(run_id: str) -> str:
    """What the app's list of work in progress calls this run's follow-up."""
    return "follow-up:" + run_id


def give_up(root: Path, run: dict[str, Any], reply: str) -> dict[str, Any]:
    """Close a follow-up that will never be answered, leaving the results as they were."""
    pending = run.pop("follow_up_pending", None) or {}
    rounds = run.get("rounds") or []
    if rounds and rounds[-1].get("review") == run.get("review"):
        rounds.pop()  # kept for a new result that never came
    run.setdefault("follow_ups", []).append(
        {
            "text": pending.get("text") or "",
            "at": pending.get("at"),
            "reply": reply,
            "action": "failed",
            "calls": 0,
        }
    )
    return _finish(root, run, pending.get("status") or "done")


def recovered(root: Path, run_id: str) -> dict[str, Any]:
    """The run, with a follow-up that a closed app left unanswered marked as such."""
    from student_workspace.agent import runs

    run = finder.read_run(root, run_id)
    if not run.get("follow_up_pending") or key(run_id) in runs.ACTIVE:
        return run
    with _START_LOCK:
        run = finder.read_run(root, run_id)  # it may have been answered or started meanwhile
        if not run.get("follow_up_pending") or key(run_id) in runs.ACTIVE:
            return run
        return give_up(root, run, INTERRUPTED_REPLY)


def start(root: Path, run_id: str, text: str) -> dict[str, Any]:
    """Accept a follow-up and mark the run as running; the caller answers it beside the request,
    then takes `key(run_id)` off the list of work in progress."""
    from student_workspace.agent import runs

    text = " ".join(text.split())[:500]
    if not text:
        raise WorkspaceStateError("Write a follow-up first.")
    recovered(root, run_id)
    with _START_LOCK:
        run = finder.read_run(root, run_id)
        check(run)
        run["follow_up_pending"] = {"text": text, "at": utc_now(), "status": run["status"]}
        run["status"] = "running"
        runs.ACTIVE.add(key(run_id))
        try:
            finder.write_run(root, run)
        except BaseException:
            runs.ACTIVE.discard(key(run_id))
            raise
    return run


def _finish(root: Path, run: dict[str, Any], status: str) -> dict[str, Any]:
    run.pop("follow_up_pending", None)
    run["status"] = status
    finder.write_run(root, run)
    return run


def _search_more(
    root: Path,
    run: dict[str, Any],
    filters: Filters,
    queries: list[str],
    *,
    corpus: Corpus | None,
    profile: dict[str, Any] | None,
    projects: list[dict[str, Any]],
    transport: web_search.Transport | None,
    reader: web_search.Reader | None,
    save: Callable[[dict[str, Any]], None],
) -> dict[str, Any]:
    """More web searches for a follow-up, within a Find's limits; what they find joins the run."""
    settings = web_search.settings(root)
    if not (settings["configured"] and settings["external_search"]) or not queries:
        return {
            "sent": 0,
            "found": 0,
            "note": "Web search isn't set up, so the AI chose again from what was found.",
        }
    markers = web_search.private_markers(root, run.get("request_text") or "")
    planned, dropped = find_understand.checked_queries(
        root, [(query, "description") for query in queries], markers
    )
    before = {result["id"] for result in run["results"]}
    request = SearchRequest(text=run.get("request_text") or "", filters=filters, mode="combined")
    merged = find_flow.gather(
        root,
        request,
        run,
        corpus=corpus if corpus is not None else finder.workspace_corpus(root),
        profile=profile,
        projects=projects,
        transport=transport,
        reader=reader,
        save=save,
        queries=planned[: find_flow.MAX_SEARCHES],
    )
    for result in merged:
        result["facts"] = compute_facts(result, filters)
    find_review.annotate(merged, filters)
    run["results"] = finder.rank(merged)
    return {
        "sent": len(planned[: find_flow.MAX_SEARCHES]),
        "left_out": dropped,
        "found": sum(result["id"] not in before for result in run["results"]),
    }


def show_round(root: Path, run_id: str, index: int) -> dict[str, Any]:
    """An earlier result of this run, as it was shown."""
    run = finder.read_run(root, run_id)
    rounds = run.get("rounds") or []
    if not 0 <= index < len(rounds):
        raise WorkspaceStateError("That earlier result can't be found.")
    return rounds[index]
