"""AI entry point for Application Studio and the workspace."""

from __future__ import annotations

from typing import Any

from ..applications import find_application, list_applications
from ..state import WorkspaceStateError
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


def declare() -> Module:
    from .workspace_tools import declare as workspace_tools

    workspace = workspace_tools()
    return Module(
        workspace.tools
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
        ),
        workspace.instructions,
    )
