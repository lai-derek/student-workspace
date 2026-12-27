"""One readiness calculation drives counts, editors and the final check (F4)."""

from __future__ import annotations

import pytest

from student_workspace import applications, drafting, readiness
from student_workspace.readiness import package_issues
from student_workspace.state import WorkspaceStateError, atomic_json, utc_now
from student_workspace.workspace import initialize_workspace

URL = "https://jobs.example/apply"
QUESTIONS = [
    ("start", "Earliest start date", "date", {}),
    ("terms", "Which terms are you available?", "text", {"multiple": True, "options": ["Summer", "Fall"]}),
    ("essay", "Why this team?", "textarea", {"max_words": 250}),
    *[(f"q{n}", f"Short question {n}", "text", {}) for n in range(1, 8)],
]


def field(field_id, label, kind="text", *, required=True, **extra):
    options = [{"value": item, "label": item, "disabled": False} for item in extra.pop("options", [])]
    return {
        "id": field_id,
        "identity": "id_" + field_id,
        "label": label,
        "kind": kind,
        "required": required,
        "multiple": extra.pop("multiple", False),
        "options": options,
        "private": None,
        "attestation": False,
        "hidden": False,
        "offscreen": False,
        "disabled": False,
        "voluntary": False,
        "never_held": False,
        "max_length": None,
        "max_words": None,
        "action": URL,
        **extra,
    }


@pytest.fixture
def app(tmp_path):
    root = tmp_path / "workspace"
    initialize_workspace(root)
    record = applications.start_application(root, title="Synthetic analog role", link=URL)
    fields = [field(i, label, kind, **dict(extra)) for i, label, kind, extra in QUESTIONS]
    fields.append(field("transcript", "Transcript", "file"))
    fields.append(field("optional", "Anything else?", "textarea", required=False))
    fields.append(
        field("truth", "I certify my answers are true", "checkbox", required=False, attestation=True)
    )
    package = {
        "url": URL,
        "scanned_at": utc_now(),
        "fields": fields,
        "warnings": [],
        "answers": {},
        "files": [],
        "uploads": {},
        "details_revision": None,
    }
    _app, path = drafting._target(root, record["application_id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_json(path, {"package": package})
    return root, record["application_id"]


def keys(result, severity="blocking"):
    return [row["key"] for row in result["issues"] if row["severity"] == severity]


def test_ten_questions_and_a_transcript_give_ten_editors_and_one_upload(app):
    root, app_id = app
    result = readiness.compute(root, app_id, job={})
    assert result["state"] == "needs_input" and result["counts"]["blocking"] == 11
    assert keys(result) == [f"field:id_{q[0]}" for q in QUESTIONS] + ["file:transcript"]
    assert keys(result, "caution") == ["attestation:id_truth"]  # shown at its field, never blocking
    editors = result["editors"]
    assert editors["start"] == "date" and editors["terms"] == "multi_select"
    assert editors["essay"] == "essay" and editors["q1"] == "short" and editors["transcript"] == "upload"
    assert "optional" not in {row["field"] for row in result["issues"] if row["severity"] == "blocking"}
    assert result["next_action"]["key"] == "field:id_start"
    # The final check uses the same calculation.
    assert drafting.unresolved(drafting.read(root, app_id)["package"]) == [
        row["message"] for row in result["issues"] if row["severity"] == "blocking"
    ]


def test_resolve_recover_from_a_stale_save_and_confirm_then_a_changed_attachment_fails(app):
    root, app_id = app
    first = drafting.read(root, app_id)["hash"]
    saved = drafting.edit(root, app_id, first, {"start": "2027-06-15"}, [])
    assert "field:id_start" not in keys(readiness.compute(root, app_id, job={}))
    with pytest.raises(WorkspaceStateError):
        # A save based on the earlier version is refused and changes nothing.
        drafting.edit(root, app_id, first, {"q1": "Stale answer"}, [])
    assert "q1" not in drafting.read(root, app_id)["package"]["answers"]
    answers = {q[0]: "Answer" for q in QUESTIONS if q[0] != "start"}
    answers["terms"] = "Summer\nFall"
    saved = drafting.edit(root, app_id, saved["hash"], answers, [])
    result = readiness.compute(root, app_id, job={})
    assert keys(result) == ["file:transcript"]
    folder = applications.application_folder(root, applications.find_application(root, app_id)["path"])
    (folder / "transcript.pdf").write_bytes(b"%PDF-1.4 synthetic\n")
    relative = (folder / "transcript.pdf").relative_to(root).as_posix()
    saved = drafting.edit(root, app_id, saved["hash"], {}, [relative], {"transcript": [relative]})
    result = readiness.compute(root, app_id, job={})
    assert result["state"] == "ready" and result["next_action"]["key"] == "confirm"
    confirmed = drafting.confirm(root, app_id, saved["hash"])
    assert confirmed["confirmed"] and readiness.compute(root, app_id, job={})["state"] == "confirmed"
    (folder / "other.pdf").write_bytes(b"%PDF-1.4 another\n")
    other = (folder / "other.pdf").relative_to(root).as_posix()
    changed = drafting.edit(root, app_id, saved["hash"], {}, [other], {"transcript": [other]})
    assert not changed["confirmed"] and changed["hash"] != saved["hash"]
    with pytest.raises(WorkspaceStateError):
        drafting.confirmed(root, app_id, saved["hash"])


def test_an_unscanned_form_is_not_a_complete_one(tmp_path):
    root = tmp_path / "workspace"
    initialize_workspace(root)
    record = applications.start_application(root, title="Unscanned role", link=URL)
    result = readiness.compute(root, record["application_id"], job={})
    assert result["state"] == "unscanned" and keys(result) == ["scan"]


def test_a_paused_preparation_is_the_first_thing_to_do(app):
    root, app_id = app
    job = {"status": "paused", "paused": {"message": "Choose an AI model in Assistant, then retry."}}
    result = readiness.compute(root, app_id, job=job)
    assert result["next_action"]["key"] == "preparation_paused"
    assert "Choose an AI model" in result["next_action"]["message"]


def test_an_answer_with_a_question_left_for_the_student_blocks_confirming():
    field = {"id": "why", "label": "Why us?", "kind": "textarea", "required": False}
    package = {"fields": [field], "answers": {"why": "I like radios. [Which product drew you in?]"}}
    [issue] = package_issues(package)
    assert issue["severity"] == "blocking" and "[Which product drew you in?]" in issue["message"]
    # A link with a question mark in its text is not a note.
    package["answers"]["why"] = "See [what is a radio?](https://example.org/radio) and [1]."
    assert package_issues(package) == []
