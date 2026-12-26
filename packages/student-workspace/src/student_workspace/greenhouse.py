"""Read the public schema for a student-selected Greenhouse posting."""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urlsplit
from urllib.request import build_opener

from .agent.provider import NoRedirect

HOSTS = {"job-boards.greenhouse.io", "boards.greenhouse.io", "job-boards.eu.greenhouse.io"}


def posting(url: str) -> tuple[str, str] | None:
    try:
        parts = urlsplit(url)
        if (
            parts.scheme != "https"
            or parts.hostname not in HOSTS
            or parts.port not in {None, 443}
            or parts.username is not None
        ):
            return None
    except ValueError:
        return None
    matched = re.fullmatch(r"/([A-Za-z0-9_-]+)/jobs/([0-9]+)/?", parts.path)
    return (matched[1], matched[2]) if matched else None


def _education(url: str, board: str, kind: str) -> list[dict[str, Any]]:
    """The board's own list of degrees or disciplines, so an answer is one the form offers."""
    if urlsplit(url).hostname == "job-boards.eu.greenhouse.io":
        return []
    try:
        with build_opener(NoRedirect()).open(
            f"https://boards.greenhouse.io/v1/boards/{board}/education/{kind}s?page=1", timeout=8
        ) as response:
            found = json.loads(response.read(1_000_000))
        items = found["items"]
        if found.get("meta", {}).get("total_count", 0) > len(items):
            return []  # The form searches the rest.
        return [{"label": item["text"], "value": item["id"]} for item in items]
    except OSError, ValueError, TypeError, KeyError:
        return []


def seed(url: str, rows: list[dict[str, Any]]) -> None:
    match = posting(url)
    if match is None:
        return
    board, job = match
    host = (
        "boards-api.eu.greenhouse.io"
        if urlsplit(url).hostname == "job-boards.eu.greenhouse.io"
        else ("boards-api.greenhouse.io")
    )
    try:
        with build_opener(NoRedirect()).open(
            f"https://{host}/v1/boards/{board}/jobs/{job}?questions=true", timeout=8
        ) as response:
            data = json.loads(response.read(1_000_000))
        questions = (*data.get("questions", ()), *data.get("location_questions", ()))
        entries = {
            field["name"]: field
            for question in questions
            for field in question.get("fields", ())
            if isinstance(field, dict) and isinstance(field.get("name"), str)
        }
    except OSError, ValueError, TypeError, AttributeError:
        return
    for kind in {row["name"].partition("--")[0] for row in rows} & {"degree", "discipline"}:
        entries[kind + "--"] = {"type": "education", "values": _education(url, board, kind)}
    for row in rows:
        kind, mark, _index = row["name"].partition("--")
        field = entries.get(kind + mark)
        if not field:
            continue
        row["greenhouse_type"] = field.get("type")
        values = field.get("values") or []
        # Each box of a checkbox question is its own control, answered as checked or not.
        if row.get("kind") != "checkbox" and not row["options"] and isinstance(values, list):
            row["options"] = [
                {"label": item["label"][:1000], "value": str(item["value"])[:1000], "disabled": False}
                for item in values[:5000]
                if isinstance(item, dict)
                and isinstance(item.get("label"), str)
                and isinstance(item.get("value"), (str, int))
            ]
