"""The scout's form map: every step of an application form, saved with the application.

The scout (`scout.py`) browses from the role's link to the real form and records what it
finds here: the steps, each field (label, type, choices, required, limits, uploads, consent),
how each step was reached, whether the site saves every step, and the control that would
submit. The map holds no answers and no personal data: placeholder values the scout typed
only to move on are never read back, and values a site filled in from the résumé are
recorded by field label only. It lives in the application's folder, `.drafting/form-map.json`,
written atomically, and preparation's form step reads it back as the form's fields.

    {
      "schema_version": "1.0", "map_id": "map_…", "application_id": "app_…",
      "created_at": "…", "updated_at": "…",
      "status": "complete" | "partial",          # partial: the scout stopped before the last step
      "stopped": null | {"reason": "…", "message": "…"},
      "listing_url": "https://…", "form_url": "https://…",
      "source_urls": ["https://…", …],           # pages visited, without queries
      "route": [{"action": "open" | "apply" | "choose_manual", "label": "…", "href": "…"}, …],
      "saves_each_step": false,                  # advancing needs a request the scout blocks
      "final_submit": {"label": "Submit application", "step": 3} | null,
      "autofill": null | {"offered": true, "uploaded": true, "fields": ["Name", …]},
      "left_out": ["…", …],                     # fields on the pages that are not the application's
      "listing": {"title", "location", "pay", "deadline"},
      "model_calls": 0,
      "steps": [{"index": 1, "title": "…" | null, "url": "https://…",
                 "reached_by": {"action": "open", "label": "…"},
                 "next": "Next" | null,                # the control that leaves this step
                 "fields": [<scan rows>]}]
    }
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
from pathlib import Path
from typing import Any

from . import applications, ashby
from .state import (
    WorkspaceStateError,
    atomic_json,
    read_json,
    secure_workspace_path,
    utc_now,
    workspace_lock,
)

SCHEMA_VERSION = "1.0"
FILE = "form-map.json"
MAX_STEPS = 12
_KINDS = (
    (re.compile(r"\br[eé]sum[eé]|\bcv\b|curriculum vitae", re.I), "resume"),
    (re.compile(r"cover letter|letter of", re.I), "cover_letter"),
    (re.compile(r"transcript", re.I), "transcript"),
    (re.compile(r"portfolio|work sample|writing sample", re.I), "portfolio"),
)
_CONSENT = re.compile(
    r"\b(?:i agree|agree to|i certify|i consent|consent to|acknowledge|i confirm|privacy (?:policy|notice)|"
    r"terms (?:of|and))\b",
    re.I,
)


def _path(root: Path, application_id: str) -> Path:
    application = applications.find_application(root, application_id)
    folder = applications.application_folder(root, application["path"])
    return secure_workspace_path(root, folder, folder / ".drafting" / FILE, "form map")


def read(root: Path, application_id: str) -> dict[str, Any] | None:
    found = read_json(_path(root, application_id), {})
    if not found:
        return None
    if found.get("schema_version") != SCHEMA_VERSION:
        raise WorkspaceStateError("The saved form map can't be read. Read the form again.")
    return found


def new_map(application_id: str, listing_url: str) -> dict[str, Any]:
    now = utc_now()
    return {
        "schema_version": SCHEMA_VERSION,
        "map_id": "map_" + secrets.token_hex(8),
        "application_id": application_id,
        "created_at": now,
        "updated_at": now,
        "status": "partial",
        "stopped": None,
        "listing_url": listing_url,
        "form_url": listing_url,
        "source_urls": [],
        "route": [],
        "saves_each_step": False,
        "final_submit": None,
        "autofill": None,
        "left_out": [],
        "listing": {},
        "model_calls": 0,
        "steps": [],
    }


def save(root: Path, form_map: dict[str, Any]) -> dict[str, Any]:
    form_map["updated_at"] = utc_now()
    with workspace_lock(root, "application-form-map"):
        atomic_json(_path(root, form_map["application_id"]), form_map)
    return form_map


def step_identity(identity: str, step: int) -> str:
    """A control's identity as the package holds it: the first step's own, a later step's made
    distinct, so a control that repeats on another step is not taken for the same question."""
    if step <= 1:
        return identity
    return hashlib.sha256(json.dumps([identity, step]).encode()).hexdigest()


def rows(form_map: dict[str, Any]) -> list[dict[str, Any]]:
    """The map's fields as one list of scan rows, in step order, each with its own ID.

    Rows of the first step are the scan's own rows. A later step's identities are made distinct
    (`step_identity`), and `step` says which page of the form asks each question.
    """
    result: list[dict[str, Any]] = []
    many = len(form_map["steps"]) > 1
    for step in form_map["steps"]:
        for source in step["fields"]:
            row = dict(source)
            if many and not row.get("step"):
                row["step"] = step["index"]
            row["identity"] = step_identity(row.get("identity", ""), step["index"])
            # A checkbox group's key is made distinct per step the same way, so two steps never merge.
            if isinstance(row.get("group"), dict):
                row["group"] = {**row["group"], "key": step_identity(row["group"]["key"], step["index"])}
            if row.get("group_other"):
                row["group_other"] = step_identity(row["group_other"], step["index"])
            row["id"] = f"field-{len(result) + 1}"
            result.append(row)
    return result


# What the package tells the student about a site that saves each step. The application browser
# goes on from a step of such a site only if the confirmed package holds this sentence.
SAVES_NOTICE = (
    "This site saves each step as you move on: the app will send the answers you confirmed for "
    "that step to the employer when it presses Next, before you click the final Submit yourself. "
    "Confirm only if you accept that."
)


def route_of(form_map: dict[str, Any]) -> dict[str, Any] | None:
    """What the application browser needs to replay this map, kept in the package it confirms.

    `apply` holds the controls the scout pressed to reach the form (by label), `pages` the form's
    pages in order. A form that keeps all its steps in one page (`staged`) is one page here. `next`
    is the label of the control that leaves the page, or null where the map ends. `skip` lists
    the page's fields that are not the application's (the site's own "autofill from résumé" box, a
    newsletter), which the app leaves alone. A form with a single step, no such field and no click
    to reach it needs no route.
    """
    steps = form_map["steps"]
    clicks = [
        {key: item.get(key) for key in ("action", "label", "href")}
        for item in form_map["route"]
        if item["action"] != "open"
    ]
    saves = any(ashby.hosts(step["url"]) for step in steps)
    plain = len(steps) <= 1 and not clicks and not form_map["stopped"] and not form_map["left_out"]
    if plain and not saves:
        return None
    pages: list[dict[str, Any]] = []
    for step in steps:
        staged = any(row.get("step") for row in step["fields"])
        if pages and staged and pages[-1]["staged"] and pages[-1]["url"] == step["url"]:
            pages[-1]["steps"].append(step["index"])
            pages[-1]["next"] = step.get("next")
            continue
        pages.append(
            {"steps": [step["index"]], "url": step["url"], "staged": staged, "next": step.get("next")}
        )
    final = form_map["final_submit"]
    return {
        "listing": form_map["listing_url"],
        "urls": list(dict.fromkeys([*form_map["source_urls"], *(page["url"] for page in pages)])),
        "apply": clicks,
        "pages": pages,
        "complete": form_map["status"] == "complete" and not form_map["stopped"],
        "saves_each_step": bool(form_map["saves_each_step"]),
        "saves_as_filled": saves,
        "skip": form_map["left_out"],
        "final": {"label": final["label"]} if final else None,
    }


def notes(route: dict[str, Any] | None) -> list[str]:
    """Warnings the package carries for a form the scout reached by more than the saved link."""
    if not route:
        return []
    result = []
    pages = len(route["pages"])
    if pages > 1 or route["apply"]:
        took = [*(["a click on Apply"] if route["apply"] else []), *([f"{pages} steps"] if pages > 1 else [])]
        result.append(
            f"The app fills this form in its own browser, the way it read it ({', '.join(took)}). "
            "It checks each step against this package before it goes on, stops at the first difference, "
            "and leaves the final Submit click to you."
        )
    if route["saves_each_step"]:
        result.append(SAVES_NOTICE)
    if route.get("saves_as_filled"):
        result.append(ashby.NOTICE)
    if not route["complete"]:
        result.append(
            f"The app can read only the first {f'{pages} steps' if pages > 1 else 'step'} of this form. It "
            f"fills {'those' if pages > 1 else 'that'} in, then you finish the rest in the browser it opens."
        )
    return result


def _file_kind(row: dict[str, Any]) -> str:
    text = " ".join([row.get("label", ""), row.get("description", ""), row.get("name", "")])
    return next((kind for pattern, kind in _KINDS if pattern.search(text)), "other")


def view(form_map: dict[str, Any] | None) -> dict[str, Any]:
    """The map for the application page: plain words for each field, nothing internal."""
    if form_map is None:
        return {"map": None}
    steps = []
    for step in form_map["steps"]:
        fields: list[dict[str, Any]] = []
        groups: dict[str, dict[str, Any]] = {}
        for row in step["fields"]:
            if row.get("hidden") or row.get("disabled"):
                continue
            group = row.get("group")
            if isinstance(group, dict):
                # A "select all that apply" group is one question with the form's own choices.
                if group["key"] in groups:
                    groups[group["key"]]["required"] |= bool(row.get("required"))
                    continue
                groups[group["key"]] = {
                    "label": group.get("question") or row.get("label") or "Unlabelled choices",
                    "type": "checkbox_group",
                    "required": bool(row.get("required")),
                    "options": list(group.get("options", []))[:25],
                    "multiple": True,
                    "description": row.get("description", ""),
                    "max_length": None,
                    "max_words": None,
                    "upload": None,
                    "consent": False,
                }
                fields.append(groups[group["key"]])
                continue
            text = " ".join([row.get("label", ""), row.get("description", "")])
            fields.append(
                {
                    "label": row.get("label") or row.get("hint") or row.get("name") or "Unlabelled field",
                    "type": row["kind"],
                    "required": bool(row.get("required")),
                    "options": [item["label"] for item in row.get("options", []) if item.get("label")][:25],
                    "description": row.get("description", ""),
                    "max_length": row.get("max_length"),
                    "max_words": row.get("max_words"),
                    "upload": _file_kind(row) if row["kind"] == "file" else None,
                    "consent": row["kind"] == "checkbox" and bool(_CONSENT.search(text)),
                }
            )
        steps.append(
            {
                "index": step["index"],
                "title": step.get("title"),
                "reached_by": step.get("reached_by"),
                "fields": fields,
            }
        )
    keys = (
        "map_id",
        "status",
        "stopped",
        "listing_url",
        "form_url",
        "route",
        "saves_each_step",
        "final_submit",
        "autofill",
        "listing",
        "model_calls",
        "updated_at",
    )
    return {"map": {**{key: form_map[key] for key in keys}, "steps": steps}}
