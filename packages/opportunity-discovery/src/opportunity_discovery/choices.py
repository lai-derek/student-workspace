"""What Find learns from the student's choices: a short summary of recent saves, dismissals (with
their reasons) and applications, which guides the AI and never filters anything.

The app writes the summary itself from the workspace, with no AI: the roles saved from Find,
the roles dismissed with the reason chosen, and the applications updated in the last
`WINDOW_DAYS` days, by title and employer. Private notes, application notes and answers are
never part of it. The student can read it, replace it with their own words, and clear it;
clearing ignores every choice made before that moment. Until there are `MIN_CHOICES` choices,
nothing is sent. The review is told to let it guide its judgment, never to exclude a role.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from student_workspace.state import WorkspaceStateError, atomic_json, read_json, utc_now, workspace_lock

from . import finder

FILE = "choices.json"
WINDOW_DAYS = 90
MIN_CHOICES = 3
MAX_TEXT = 1500
PER_GROUP = 6
REASON_LABELS = {
    "too-senior": "too senior",
    "wrong-field": "wrong field",
    "too-far": "too far",
    "not-interested-in-company": "not interested in the company",
    "too-old": "too old",
    "other": "another reason",
}


def _path(root: Path, *, create: bool = False) -> Path:
    return finder._file(root, FILE, create=create)


def _state(root: Path) -> dict[str, Any]:
    return read_json(_path(root), {"edited": None, "edited_at": None, "cleared_at": None})


def _since(state: dict[str, Any]) -> str:
    window = (datetime.now(UTC) - timedelta(days=WINDOW_DAYS)).isoformat(timespec="seconds")
    return max(window, str(state.get("cleared_at") or ""))


def _known_roles(root: Path) -> dict[str, dict[str, Any]]:
    """Titles, employers and places of roles from recent searches, to name a dismissed role."""
    from .skill_names import recent_runs

    known: dict[str, dict[str, Any]] = {}
    for run in recent_runs(root, WINDOW_DAYS):
        for result in run.get("results") or []:
            known.setdefault(result.get("id") or "", result)
    return known


def _name(row: dict[str, Any]) -> str:
    title = str(row.get("title") or "a role")[:80]
    employer = row.get("employer")
    place = (row.get("facts") or {}).get("location")
    text = f"{title} at {str(employer)[:60]}" if employer else title
    if place and place != "unknown":
        text += f" ({str(place)[:40]})"
    return text


def _group(label: str, names: list[str]) -> str:
    shown = "; ".join(names[:PER_GROUP])
    more = f"; and {len(names) - PER_GROUP} more" if len(names) > PER_GROUP else ""
    return f"{label} ({len(names)}): {shown}{more}."


def built(root: Path) -> tuple[str | None, int]:
    """The summary the app writes from recent choices, and how many choices it covers."""
    from student_workspace.applications import list_applications

    from . import ideas

    state = _state(root)
    since = _since(state)
    lines: list[str] = []
    count = 0
    saved = [
        item["target"]
        for item in ideas.items(root)
        if str(item.get("saved_at") or "") >= since and (item.get("target") or {}).get("kind") == "role"
    ]
    if saved:
        lines.append(_group("Saved", [_name(target) for target in saved]))
        count += len(saved)
    decided = finder.decisions(root)
    reasons = decided.get("dismiss_reasons") or {}
    known = _known_roles(root)
    by_reason: dict[str, list[str]] = {}
    plain = 0
    for identifier, at in (decided.get("dismissed") or {}).items():
        if str(at) < since:
            continue
        reason = (reasons.get(identifier) or {}).get("reason")
        if reason in REASON_LABELS:
            by_reason.setdefault(reason, []).append(_name(known.get(identifier) or {}))
        else:
            plain += 1
    for reason, names in by_reason.items():
        lines.append(_group(f"Dismissed as {REASON_LABELS[reason]}", names))
        count += len(names)
    if plain:
        lines.append(f"Dismissed without a reason: {plain}.")
        count += plain
    try:
        applications = list_applications(root)["applications"]
    except WorkspaceStateError:
        applications = []
    recent = [item for item in applications if str(item.get("updated_at") or "") >= since]
    if recent:
        lines.append(
            _group(
                "Applied or applying",
                [
                    f"{str(item.get('title') or 'an application')[:80]} ({item.get('status')})"
                    for item in recent
                ],
            )
        )
        count += len(recent)
    text = "\n".join(lines)[:MAX_TEXT]
    return (text or None), count


def summary(root: Path) -> dict[str, Any]:
    """What the student sees: the summary in use, whether it's theirs, and whether it's enough."""
    state = _state(root)
    text, count = built(root)
    edited = state.get("edited")
    return {
        "text": edited if edited else text,
        "edited": bool(edited),
        "edited_at": state.get("edited_at"),
        "choices": count,
        "enough": bool(edited) or count >= MIN_CHOICES,
        "cleared_at": state.get("cleared_at"),
        "window_days": WINDOW_DAYS,
        "min_choices": MIN_CHOICES,
    }


def for_ai(root: Path) -> str | None:
    """The summary the AI gets, or None when there's too little to say."""
    current = summary(root)
    return current["text"] if current["enough"] and current["text"] else None


def correct(root: Path, text: str) -> dict[str, Any]:
    """Replace the summary with the student's own words; an empty text goes back to the app's."""
    text = text.strip()[:MAX_TEXT]
    with workspace_lock(root, "finder-choices"):
        state = _state(root)
        state.update({"edited": text or None, "edited_at": utc_now() if text else None})
        atomic_json(_path(root, create=True), state)
    return summary(root)


def clear(root: Path) -> dict[str, Any]:
    """Forget every choice made so far: only later choices count, and any edited text goes."""
    with workspace_lock(root, "finder-choices"):
        atomic_json(_path(root, create=True), {"edited": None, "edited_at": None, "cleared_at": utc_now()})
    return summary(root)
