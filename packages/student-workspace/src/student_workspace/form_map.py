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
      "route": [{"action": "open" | "apply" | "choose_manual" | "next", "label": "…"}, …],
      "saves_each_step": false,                  # advancing needs a request the scout blocks
      "final_submit": {"label": "Submit application", "step": 3} | null,
      "autofill": null | {"offered": true, "uploaded": true, "fields": ["Name", …]},
      "listing": {"title", "location", "pay", "deadline"},
      "model_calls": 0,
      "steps": [{"index": 1, "title": "…" | null, "url": "https://…",
                 "reached_by": {"action": "open", "label": "…"}, "fields": [<scan rows>]}]
    }
"""

from __future__ import annotations

import re
import secrets
from pathlib import Path
from typing import Any

from . import applications
from .state import WorkspaceStateError, atomic_json, read_json, secure_workspace_path, utc_now, workspace_lock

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
        raise WorkspaceStateError("The saved form map can't be read. Run the scout again.")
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
        "listing": {},
        "model_calls": 0,
        "steps": [],
    }


def save(root: Path, form_map: dict[str, Any]) -> dict[str, Any]:
    form_map["updated_at"] = utc_now()
    with workspace_lock(root, "application-form-map"):
        atomic_json(_path(root, form_map["application_id"]), form_map)
    return form_map


def rows(form_map: dict[str, Any]) -> list[dict[str, Any]]:
    """The map's fields as one list of scan rows, in step order, each with its own ID.

    Rows of the first step are the scan's own rows. A later step's identities are made distinct
    from the first step's, so a control that repeats on another step is not taken for the same
    question, and its `step` says which page of the form asks it.
    """
    import hashlib
    import json

    result: list[dict[str, Any]] = []
    many = len(form_map["steps"]) > 1
    for step in form_map["steps"]:
        for source in step["fields"]:
            row = dict(source)
            if many and not row.get("step"):
                row["step"] = step["index"]
            if step["index"] > 1:
                row["identity"] = hashlib.sha256(
                    json.dumps([row.get("identity", ""), step["index"]]).encode()
                ).hexdigest()
            row["id"] = f"field-{len(result) + 1}"
            result.append(row)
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
        fields = []
        for row in step["fields"]:
            if row.get("hidden") or row.get("disabled"):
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
