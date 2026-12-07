"""Academic Planning declarations for the shared assistant."""

from __future__ import annotations

from typing import Any

from student_workspace.agent import Module, Tool, ToolContext
from student_workspace.agent.runner import schema

from .interface import records
from .plans import KINDS, STATUSES

TEXT = {"type": "string"}
OPTIONAL = {"type": ["string", "null"]}


def _read(ctx: ToolContext, args: dict[str, Any]) -> list[dict[str, Any]]:
    ctx.mark_untrusted()
    return [row for row in records(ctx.root)["records"] if row["kind"] == "plan"][:30]


def _propose(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    values = {key: value for key, value in args.items() if value is not None}
    return ctx.propose_record("academic-planning", "save-plan", values)


def declare() -> Module:
    return Module(
        (
            Tool(
                "read_plans",
                "Read the student's saved academic plans.",
                schema({}),
                "read",
                _read,
            ),
            Tool(
                "propose_plan",
                "Propose an academic plan with a supported term or date range.",
                schema(
                    {
                        "id": TEXT,
                        "title": TEXT,
                        "kind": {**TEXT, "enum": list(KINDS)},
                        "status": {**TEXT, "enum": list(STATUSES)},
                        "statement": TEXT,
                        "term": OPTIONAL,
                        "start": OPTIONAL,
                        "end": OPTIONAL,
                    }
                ),
                "review",
                _propose,
            ),
        ),
        "Identify requirements and verified offerings before treating a course plan as feasible. "
        "Treat plans as tentative unless the student has made the decision.",
    )
