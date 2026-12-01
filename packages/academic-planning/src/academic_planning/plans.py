"""Plans that affect when a student is available, such as a semester abroad.

`knowledge/academics/plans.json` owns each plan's status and dates. Details of an
exchange (destinations, courses, approvals) stay in `abroad.yaml`. Plans change
only through `student-workspace change`, which confirms, records and can undo them.
"""

from __future__ import annotations

import re

from student_workspace.changes import PreparedChange, read_record_file
from student_workspace.state import WorkspaceStateError

from .core import PlanningError, Workspace, within
from .planning import dated

PLANS_PATH = "knowledge/academics/plans.json"
KINDS = ("study-abroad", "leave", "internship", "research", "courses", "other")
STATUSES = ("tentative", "committed", "cancelled")
REQUIRED = {"title", "kind", "status", "statement"}
OPTIONAL = {"term", "start", "end", "aliases", "source_refs", "notes"}


def require(condition, message):
    if not condition:
        raise PlanningError(message)


def _texts(value, label):
    require(
        isinstance(value, list)
        and len(value) <= 20
        and all(isinstance(v, str) and 0 < len(v.strip()) <= 200 for v in value),
        f"Plan {label} must be a short list of text",
    )
    return list(dict.fromkeys(v.strip() for v in value))


def validate_plan(root, record, term_key):
    """One normalized plan. `term_key` rejects terms the planning configuration lacks."""
    require(isinstance(record, dict), "A plan must be a mapping")
    require(
        REQUIRED <= set(record) <= REQUIRED | OPTIONAL,
        "A plan needs title, kind, status and statement; it may add "
        + ", ".join(sorted(OPTIONAL)),
    )
    for key, limit in (("title", 200), ("statement", 2000), ("notes", 2000)):
        value = record.get(key)
        require(
            (key == "notes" and value is None)
            or (isinstance(value, str) and 0 < len(value.strip()) <= limit),
            f"Plan {key} must be text of at most {limit} characters",
        )
    require(record["kind"] in KINDS, f"Plan kind must be one of {', '.join(KINDS)}")
    require(
        record["status"] in STATUSES,
        f"Plan status must be one of {', '.join(STATUSES)}",
    )
    term, start, end = (record.get(key) for key in ("term", "start", "end"))
    require(term or start, "A plan needs a term, or start and end dates")
    if term is not None:
        term_key(term)
    require((start is None) == (end is None), "Give both start and end dates, or neither")
    if start is not None:
        require(
            dated(start) and dated(end) and start <= end,
            "Plan dates must be YYYY-MM-DD, with the start first",
        )
    references = _texts(record.get("source_refs", []), "source_refs")
    for reference in references:
        relative = reference.partition("#")[0]
        require(
            within(root, relative, {"sources", "knowledge"}).is_file(),
            f"Plan evidence is missing: {relative}",
        )
    notes = record.get("notes")
    return {
        "title": record["title"].strip(),
        "kind": record["kind"],
        "status": record["status"],
        "term": term,
        "start": start,
        "end": end,
        "statement": record["statement"].strip(),
        "aliases": _texts(record.get("aliases", []), "aliases"),
        "source_refs": references,
        "notes": notes.strip() if notes else None,
    }


def load_plans(root, term_key):
    path = within(root, PLANS_PATH)
    try:
        records = read_record_file(path)["records"]
    except WorkspaceStateError as exc:
        raise PlanningError(str(exc)) from exc
    return {key: validate_plan(root, value, term_key) for key, value in records.items()}


def when(plan):
    if plan["start"]:
        dates = f"{plan['start']} to {plan['end']}"
        return f"{plan['term']} ({dates})" if plan["term"] else dates
    return plan["term"]


def prepare_plan(root, payload):
    """`save-plan`: add or replace one plan, named by `id`.

    Only adding or editing a plan that is and stays tentative can be saved without
    asking. A commitment, a cancellation and any change to either is confirmed.
    """
    workspace = Workspace(root)
    plan = dict(payload)
    identifier = plan.pop("id", None)
    require(
        isinstance(identifier, str)
        and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", identifier),
        "A plan needs an id of lowercase letters, digits and hyphens",
    )
    record = validate_plan(workspace.root, plan, workspace.term_key)
    previous = load_plans(workspace.root, workspace.term_key).get(identifier)
    tentative = record["status"] == "tentative" and (
        previous is None or previous["status"] == "tentative"
    )
    verb = "Update" if previous else "Save"
    summary = f'{verb} the plan "{record["title"]}" as {record["status"]}: {when(record)}.'
    if previous:
        summary += f' It was {previous["status"]}: "{previous["title"]}", {when(previous)}.'
    return PreparedChange(
        path=PLANS_PATH,
        record_id=identifier,
        record=record,
        summary=summary,
        scope=(
            "No plan marks overlapping opportunities for this any more; nothing was hidden."
            if record["status"] == "cancelled"
            else "Other tools can see this plan and mark overlapping opportunities. Nothing is hidden."
        ),
        consequential=not tentative,
    )
