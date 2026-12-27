"""One readiness calculation for an application's package (F4).

Counts, links, the application page's "Needs your input" list and the final check before
confirming all read this one result. It is computed from the latest form observation, the
saved answers and file assignments, the working résumé's revision and the preparation job.

Each issue has a stable key, so the page can link to it and a later recomputation can tell
which items were resolved:

    scan                          the form hasn't been read yet (distinct from a complete form)
    link_changed                  the saved link or personal details changed since the scan, or the
                                  live form's choices for a checkbox group differ from the package's
    field:<identity>              a required question without an answer
    file:<field id>               a requested upload without a file
    resume_stale                  the attached résumé no longer matches its working version
    attestation:<identity>        a personal statement only the student may make (caution)
    preparation_running           preparation is still working (info)
    preparation_paused            preparation paused and waits for the student
    confirm                       everything is settled; review and confirm the package

Severity is ``blocking`` (confirming is refused), ``caution`` (shown at the field) or ``info``.
Optional questions never block. Backend confirmation always recomputes this.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

Severity = Literal["blocking", "caution", "info"]
SKIPPED = ("hidden", "offscreen", "disabled", "voluntary", "never_held")
CHECKED = {"check", "true", "yes", "on", "1"}  # as the application browser reads a checkbox answer
ESSAY_WORDS = 60


def _identity(field: dict[str, Any]) -> str:
    return str(field.get("identity") or field["id"])


def _issue(
    key: str,
    severity: Severity,
    message: str,
    action: str,
    *,
    field: str | None = None,
    file: str | None = None,
) -> dict[str, Any]:
    return {
        "key": key,
        "severity": severity,
        "message": message,
        "action": action,
        "field": field,
        "file": file,
    }


def is_essay(field: dict[str, Any]) -> bool:
    """A written answer: a long text box, or a word or character limit that allows a paragraph."""
    if field.get("kind") not in {"textarea", "text", "", None} or field.get("options"):
        return False
    if (field.get("max_words") or 0) >= ESSAY_WORDS:
        return True
    if (field.get("max_length") or 0) >= 500:
        return True
    return field.get("kind") == "textarea" and field.get("max_length") is None


def editor(field: dict[str, Any]) -> str:
    """Which control the page uses for the field."""
    kind = field.get("kind")
    if kind == "file":
        return "upload"
    if isinstance(field.get("group"), dict):
        return "checkbox_group"  # one of a "select all that apply" group's own checkboxes
    if field.get("options"):
        return "multi_select" if field.get("multiple") else "choice"
    if kind == "date":
        return "date"
    if kind == "checkbox":
        return "checkbox"
    return "essay" if is_essay(field) else "short"


def package_issues(package: dict[str, Any]) -> list[dict[str, Any]]:
    """Required questions and uploads still unsettled, and cautions to show at their fields.

    A required question is settled once it holds an answer, including "fill this in myself".
    Agreements and student-only questions are settled in the application browser.
    """
    from .application_checks import notes_to_student
    from .drafting import STUDENT, student_entry

    issues: list[dict[str, Any]] = []
    fields = package.get("fields", [])
    answers = package.get("answers", {})
    groups: dict[str, list[dict[str, Any]]] = {}
    for field in fields:
        if isinstance(field.get("group"), dict) and not any(field.get(key) for key in SKIPPED):
            groups.setdefault(field["group"]["key"], []).append(field)
    later = {member["id"] for members in groups.values() for member in members[1:]}
    for field in fields:
        if any(field.get(key) for key in SKIPPED):
            continue
        if field.get("attestation"):
            issues.append(
                _issue(
                    f"attestation:{_identity(field)}",
                    "caution",
                    f"{field['label']} is a statement about you. Check the answer is true before confirming.",
                    "review_field",
                    field=field["id"],
                )
            )
        if notes := notes_to_student(str(answers.get(field["id"]) or "")):
            issues.append(
                _issue(
                    f"field:{_identity(field)}",
                    "blocking",
                    f"Your answer to {field['label']} still has a question for you: {notes[0]}",
                    "answer",
                    field=field["id"],
                )
            )
            continue
        if field["id"] in later:
            continue  # a "select all that apply" group is one question, settled at its first box
        if (members := groups.get((field.get("group") or {}).get("key", ""))) is not None:
            if not any(member.get("required") for member in members):
                continue
            chosen = [str(answers.get(member["id"]) or "") for member in members]
            if any(student_entry(member) for member in members) or any(
                answer == STUDENT or answer.casefold() in CHECKED for answer in chosen
            ):
                continue
            question = field["group"].get("question") or field["label"]
            issues.append(
                _issue(
                    f"field:{_identity(field)}",
                    "blocking",
                    f"Choose at least one answer for {question} or choose to fill it in yourself.",
                    "answer",
                    field=field["id"],
                )
            )
            continue
        if not field.get("required"):
            continue
        if field["kind"] == "file":
            if not package.get("uploads", {}).get(field["id"]):
                issues.append(
                    _issue(
                        f"file:{field['id']}",
                        "blocking",
                        f"Attach a file for {field['label'].rstrip(' *.')}.",
                        "upload",
                        field=field["id"],
                    )
                )
        elif (
            field["kind"] not in {"hidden", "password"}
            and not student_entry(field)
            and not package.get("answers", {}).get(field["id"])
        ):
            issues.append(
                _issue(
                    f"field:{_identity(field)}",
                    "blocking",
                    f"Answer {field['label']} or choose to fill it in yourself.",
                    "answer",
                    field=field["id"],
                )
            )
    return issues


def compute(root: Path, identifier: str, *, job: dict[str, Any] | None = None) -> dict[str, Any]:
    """The application's readiness: one list of issues, counts and the single next action."""
    from . import drafting, preparation

    view = drafting.read(root, identifier)
    package = view.get("package")
    if job is None:
        try:
            job = preparation.manager_for(root).get(identifier).get("job")
        except Exception:  # noqa: BLE001 - readiness never fails because a job can't be read
            job = None
    issues: list[dict[str, Any]] = []
    if job and job.get("active"):
        issues.append(_issue("preparation_running", "info", "Preparation is still working.", "wait"))
    elif job and job.get("status") == "paused":
        paused = job.get("paused") or {}
        issues.append(
            _issue(
                "preparation_paused",
                "blocking",
                paused.get("message") or "Preparation paused and needs you.",
                "resume_preparation",
            )
        )
    if not package:
        issues.append(_issue("scan", "blocking", "Read the application form first.", "scan"))
        return _result("unscanned", issues, {}, view)
    if view.get("valid") is False:
        issues.append(
            _issue(
                "link_changed",
                "blocking",
                "The saved link or personal details changed. Scan the current form again.",
                "rescan",
            )
        )
    elif changed := drafting.live_option_changes(root, identifier, view.get("hash")):
        # The application browser saw a "select all that apply" question offer other choices.
        questions = ", ".join(dict.fromkeys(row["question"] or "a question" for row in changed))
        issues.append(
            _issue(
                "link_changed",
                "blocking",
                f"The live form's choices changed for {questions}. Scan the current form again.",
                "rescan",
            )
        )
    if view.get("resume_stale"):
        issues.append(
            _issue(
                "resume_stale",
                "blocking",
                "The attached résumé no longer matches its working version. Attach the current PDF.",
                "refresh_resume",
            )
        )
    issues.extend(package_issues(package))
    editors = {field["id"]: editor(field) for field in package.get("fields", [])}
    state = "confirmed" if view.get("confirmed") else "needs_input"
    if not any(row["severity"] == "blocking" for row in issues) and not view.get("confirmed"):
        state = "ready"
        issues.append(_issue("confirm", "info", "Review the package and confirm it.", "confirm"))
    return _result(state, issues, editors, view)


def _result(
    state: str, issues: list[dict[str, Any]], editors: dict[str, str], view: dict[str, Any]
) -> dict[str, Any]:
    package = view.get("package") or {}
    answers = package.get("answers", {})
    blocking_fields = {row["field"] for row in issues if row["severity"] == "blocking" and row["field"]}
    completed = [
        field["id"]
        for field in package.get("fields", [])
        if answers.get(field["id"])
        and field["id"] not in blocking_fields
        and editors.get(field["id"]) not in {"essay", "upload"}
    ]
    essays = [field_id for field_id, kind in editors.items() if kind == "essay"]
    blocking = [row for row in issues if row["severity"] == "blocking"]
    next_action = blocking[0] if blocking else next((row for row in issues if row["key"] == "confirm"), None)
    return {
        "state": state,
        "binding": view.get("hash"),
        "issues": issues,
        "counts": {
            "blocking": len(blocking),
            "cautions": sum(1 for row in issues if row["severity"] == "caution"),
        },
        "editors": editors,
        "completed": completed,
        "essays": essays,
        "next_action": next_action,
    }
