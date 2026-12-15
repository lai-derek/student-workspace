"""AI entry point for Application Studio and the workspace."""

from __future__ import annotations

from typing import Any

from ..applications import find_application, list_applications
from ..state import WorkspaceStateError
from ..studio.store import Studio
from ..submissions import list_submissions, submission_file
from . import Module, Tool, ToolContext
from .runner import schema

STRING = {"type": "string"}


def _text(args: dict[str, Any], key: str, limit: int) -> str:
    value = args.get(key)
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise WorkspaceStateError(f"Enter {key} in 1 to {limit} characters.")
    return value.strip()


def _applications(ctx: ToolContext, args: dict[str, Any]) -> list[dict[str, Any]]:
    identifier = args.get("application_id")
    if not isinstance(identifier, str):
        raise WorkspaceStateError("An application ID or an empty string is required.")
    ctx.mark_untrusted()
    rows = (
        [find_application(ctx.root, identifier)]
        if identifier
        else list_applications(ctx.root)["applications"][:20]
    )
    return [
        {key: row[key] for key in ("application_id", "title", "status", "deadline", "next_action")}
        for row in rows
    ]


def _note(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    assert ctx.save_draft is not None
    return ctx.save_draft("AI note", _text(args, "text", 60_000))


def _draft(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    assert ctx.save_draft is not None
    return ctx.save_draft("AI draft", _text(args, "text", 60_000))


def _link(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    assert ctx.propose_link is not None
    return ctx.propose_link(_text(args, "url", 4096))


def _next_action(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    assert ctx.propose_application is not None
    return ctx.propose_application(
        _text(args, "application_id", 64),
        {
            "next_action": {"text": _text(args, "text", 1000), "date": None},
        },
    )


def _deadline(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    assert ctx.propose_application is not None
    return ctx.propose_application(
        _text(args, "application_id", 64),
        {
            "deadline": {"date": _text(args, "date", 10), "time_zone": _text(args, "timezone", 60)},
        },
    )


def _submit(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from ..application_browser import browser_for

    binding = _text(args, "package_id", 64)
    result = browser_for(ctx.root).submit_by_id(binding)
    return {"state": result["state"], "message": result.get("message", "")}


def declare() -> Module:
    from .workspace_tools import declare as workspace_tools
    from .workspace_tools import profile_tools

    workspace = workspace_tools()
    return Module(
        workspace.tools
        + profile_tools()
        + (
            Tool(
                "read_applications",
                "Read application status and deadlines. Use an empty ID for the list.",
                schema({"application_id": STRING}),
                "read",
                _applications,
            ),
            Tool(
                "save_note",
                "Propose a new, labeled AI note for this run.",
                schema({"text": STRING}),
                "low",
                _note,
            ),
            Tool(
                "new_draft",
                "Propose a new, labeled AI draft for this run.",
                schema({"text": STRING}),
                "low",
                _draft,
            ),
            Tool(
                "propose_posting_link",
                "Propose the full public posting URL for the student to review.",
                schema({"url": STRING}),
                "review",
                _link,
            ),
            Tool(
                "set_next_action",
                "Propose the next action on an application.",
                schema({"application_id": STRING, "text": STRING}),
                "low",
                _next_action,
            ),
            Tool(
                "propose_deadline",
                "Propose a date (YYYY-MM-DD) and IANA time zone on an application.",
                schema({"application_id": STRING, "date": STRING, "timezone": STRING}),
                "review",
                _deadline,
            ),
            Tool(
                "submit_confirmed_application",
                "Submit the currently open, student-confirmed package on a checked system by its package ID.",
                schema({"package_id": STRING}),
                "review",
                _submit,
            ),
        ),
        workspace.instructions,
    )


def _resume_evidence(ctx: ToolContext, args: dict[str, Any]) -> list[dict[str, Any]]:
    query = _text(args, "query", 160).casefold()
    ctx.mark_untrusted()
    with Studio(ctx.root) as studio:
        excluded = ctx.scratch.get("tailoring_hidden_notes", set())
        found = [
            {"id": item["id"], "title": item["title"], "body": item["body"][:2000]}
            for item in studio.evidence()
            if item["id"] not in excluded and query in (item["title"] + "\n" + item["body"]).casefold()
        ][:20]
    if "tailoring_note_ids" in ctx.scratch:
        ctx.scratch["tailoring_note_ids"].update(row["id"] for row in found)
    return found


def _resume_library(ctx: ToolContext, args: dict[str, Any]) -> list[dict[str, Any]]:
    query = _text(args, "query", 160).casefold()
    ctx.mark_untrusted()
    found = []
    for row in ctx.scratch["tailoring_library"]:
        bullets = row["bullets"]
        matching = [bullet for bullet in bullets if query in bullet["text"].casefold()]
        if not matching and not any(
            query in str(value).casefold() for key, value in row.items() if key != "bullets"
        ):
            continue
        shortlist = matching or bullets
        found.append(
            row | {"bullets": [{**bullet, "text": bullet["text"][:1200]} for bullet in shortlist[:6]]}
        )
        if len(found) == 6:
            break
    ctx.scratch["tailoring_entry_ids"].update(row["id"] for row in found)
    ctx.scratch["tailoring_bullet_ids"].update(bullet["id"] for row in found for bullet in row["bullets"])
    return found


def tailoring_reads() -> tuple[Tool, ...]:
    return (
        Tool(
            "search_resume_library",
            "Find eligible entries and bullets outside the pinned version. Search by title, kind, or detail.",
            schema({"query": STRING}),
            "read",
            _resume_library,
        ),
    )


def _submitted_answers(ctx: ToolContext, args: dict[str, Any]) -> list[dict[str, str]]:
    identifier = _text(args, "application_id", 64)
    app = find_application(ctx.root, identifier)
    ctx.mark_untrusted()
    answers = []
    for record in list_submissions(ctx.root, app)[:6]:
        if record.get("method") != "manual" or record["problems"]:
            continue
        for item in record["files"]:
            if item["name"] != "answers.md" or item["from"] != "pasted" or item["bytes"] > 240_000:
                continue
            path = submission_file(ctx.root, identifier, record["folder"], item["name"])
            answers.append({"submitted_on": record["submitted_on"], "text": path.read_text("utf-8")[:5000]})
    return answers


def drafting_reads() -> tuple[Tool, ...]:
    return (
        Tool(
            "search_resume_evidence",
            "Search the student's résumé drive for evidence notes by text. Results include evidence IDs.",
            schema({"query": STRING}),
            "read",
            _resume_evidence,
        ),
        Tool(
            "read_submitted_answers",
            "Read recorded manual answers for an application, with private values kept as placeholders.",
            schema({"application_id": STRING}),
            "read",
            _submitted_answers,
        ),
    )
