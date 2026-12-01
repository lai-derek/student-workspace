"""Academic Planning's public context interface (version 1) for the rest of the workspace."""

from __future__ import annotations

import re

from .core import PlanningError, Workspace, object_file, within
from .plans import PLANS_PATH, load_plans, prepare_plan, when

INTERFACE_VERSION = 1
CHANGE_KINDS = ("save-plan",)
ACADEMIC = "knowledge/academics/academic.yaml"
ABROAD = "knowledge/academics/abroad.yaml"
GOALS = "knowledge/goals/academic-career.md"


def prepare_change(root, kind, payload):
    if kind != "save-plan":
        raise PlanningError(f"Unknown change: {kind}")
    return prepare_plan(root, payload)


def _slug(value):
    return re.sub(r"[^a-z0-9]+", "-", str(value).casefold()).strip("-")[:60]


def _references(value):
    values = value if isinstance(value, list) else [value]
    return [v for v in values if isinstance(v, str) and v]


def _abroad(abroad):
    preferences = [str(v) for v in abroad.get("destination_preference") or []]
    evidence = _references(abroad.get("preference_source"))
    evidence += _references(abroad.get("research_sources"))
    for row in abroad.get("research_updates") or []:
        evidence += _references(row.get("source_refs"))
    evidence = list(dict.fromkeys(evidence))
    facts = [abroad.get("term"), abroad.get("route"), " > ".join(preferences)]
    yield {
        "id": "abroad",
        "title": "Study abroad record",
        "kind": "record",
        "status": None,
        "summary": "; ".join(str(v) for v in facts if v),
        "aliases": ["study abroad", "abroad", "exchange"],
        "path": ABROAD,
        "evidence": evidence,
        "details": {
            "term": abroad.get("term"),
            "route": abroad.get("route"),
            "destination_preference": preferences,
            "questions": abroad.get("questions") or [],
        },
    }
    for row in abroad.get("destinations") or []:
        label = str(row.get("label") or row.get("code") or "").strip()
        slug = _slug(row.get("code") or label)
        if not slug:
            continue
        code = str(row.get("code") or "").strip()
        yield {
            "id": f"abroad/{slug}",
            "title": label,
            "kind": "destination",
            "status": None,
            "summary": str(row.get("eligibility") or ""),
            "aliases": [code] if code and code != label else [],
            "path": ABROAD,
            "evidence": evidence,
            "details": {k: v for k, v in row.items() if k not in {"code", "label"}},
        }


def _superseded(*owners):
    for owner in owners:
        for row in owner.get("research_updates") or []:
            for old in row.get("supersedes") or []:
                for reference in _references(old.get("source_refs")):
                    yield {
                        "path": reference.partition("#")[0],
                        "scope": old["scope"],
                        "by": row["id"],
                    }


def records(root):
    """Current records. Reads them directly so one unrelated error does not hide a plan."""
    workspace = Workspace(root)
    root = workspace.root
    result = []
    abroad_path, academic_path = within(root, ABROAD), within(root, ACADEMIC)
    abroad = object_file(abroad_path, True) if abroad_path.is_file() else {}
    academic = object_file(academic_path, True) if academic_path.is_file() else {}
    for identifier, plan in load_plans(root, workspace.term_key).items():
        evidence = list(plan["source_refs"])
        if plan["kind"] == "study-abroad" and abroad:
            evidence.append(ABROAD)
        result.append(
            {
                "id": f"plan/{identifier}",
                "title": plan["title"],
                "kind": "plan",
                "status": plan["status"],
                "summary": when(plan),
                "aliases": plan["aliases"],
                "path": PLANS_PATH,
                "evidence": evidence,
                "details": {
                    "plan_kind": plan["kind"],
                    **{k: plan[k] for k in ("term", "start", "end", "statement", "notes")},
                },
            }
        )
    if abroad:
        result += _abroad(abroad)
    if academic:
        result.append(
            {
                "id": "record",
                "title": "Academic record and course plan",
                "kind": "record",
                "summary": "Requirements, awarded credit and planned courses",
                "aliases": ["degree requirements", "courses", "credits"],
                "path": ACADEMIC,
            }
        )
    if within(root, GOALS).is_file():
        result.append(
            {
                "id": "goals",
                "title": "Academic and career goals",
                "kind": "goals",
                "aliases": ["goals"],
                "path": GOALS,
            }
        )
    return {"records": result, "superseded": list(_superseded(academic, abroad))}
