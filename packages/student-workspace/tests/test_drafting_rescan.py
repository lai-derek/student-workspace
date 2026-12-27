from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import pytest

from student_workspace import (
    applications,
    diagnostics,
    drafting,
    personal_details,
    reusable_facts,
    submissions,
    workspace,
)
from student_workspace.state import WorkspaceStateError, atomic_json


def _field(
    fid: str,
    identity: str,
    label: str,
    *,
    kind: str = "textarea",
    name: str = "",
    description: str = "",
    required: bool = False,
    disabled: bool = False,
    hidden: bool = False,
    offscreen: bool = False,
    multiple: bool = False,
    max_length: int | None = 500,
    max_words: int | None = None,
    max_bytes: int | None = None,
    accept: str = "",
    options: list[dict[str, Any]] | None = None,
    action: str = "https://company.example/apply",
) -> dict[str, Any]:
    return {
        "id": fid,
        "identity": identity,
        "descriptor": f"desc_{identity}",
        "protected_value": "",
        "label": label,
        "description": description,
        "name": name or identity,
        "hint": "",
        "kind": kind,
        "role": "",
        "required": required,
        "disabled": disabled,
        "hidden": hidden,
        "offscreen": offscreen,
        "multiple": multiple,
        "max_length": max_length,
        "max_words": max_words,
        "max_bytes": max_bytes,
        "accept": accept,
        "options": options or [],
        "action": action,
        "method": "post",
        "enctype": "application/x-www-form-urlencoded",
        "form": 0,
    }


def _setup_app(tmp_path: Path, url: str = "https://company.example/apply") -> tuple[Path, str, Path]:
    root = tmp_path / "ws"
    workspace.initialize_workspace(root)
    app = applications.start_application(root, title="Acme Role", link=url)
    app_id = app["application_id"]
    folder = applications.application_folder(root, app["path"])
    return root, app_id, folder


def test_identical_rescan_preserves_state_invalidates_confirm_and_keeps_receipts(tmp_path: Path) -> None:
    url = "https://company.example/apply"
    root, app_id, folder = _setup_app(tmp_path, url)
    resume_pdf = folder / "resume.pdf"
    resume_pdf.write_bytes(b"%PDF-1.4\nresume\n")
    notes_pdf = folder / "notes.pdf"
    notes_pdf.write_bytes(b"%PDF-1.4\nnotes\n")
    resume_rel = resume_pdf.relative_to(root).as_posix()
    notes_rel = notes_pdf.relative_to(root).as_posix()

    def scan_v1() -> tuple[list[dict[str, Any]], bool]:
        return [
            _field("field-1", "id-why", "Why this role?"),
            _field("field-2", "id-resume", "Resume", kind="file", accept=".pdf"),
            _field("field-3", "id-extra", "Portfolio", kind="file", accept=".pdf"),
        ], False

    drafting.snapshot(root, app_id, url, scanned=scan_v1)
    view = drafting.read(root, app_id)
    assert view["recovery"] == []

    drafting.edit(
        root,
        app_id,
        view["hash"],
        {"field-1": "I build reliable embedded systems."},
        [resume_rel, notes_rel],
        uploads={"field-2": [resume_rel], "field-3": [notes_rel]},
        resume=notes_rel,
    )
    edited = drafting.read(root, app_id)
    drafting.confirm(root, app_id, edited["hash"])
    confirmed_view = drafting.read(root, app_id)
    assert confirmed_view["confirmed"] is True

    # Record a submitted receipt before rescanning.
    receipt = drafting.record_manual(root, app_id, confirmed_view["hash"])
    app = applications.find_application(root, app_id)
    before_subs = submissions.list_submissions(root, app)
    assert len(before_subs) == 1

    # Rescan with a new field inserted at the top so positional IDs shift.
    def scan_v2() -> tuple[list[dict[str, Any]], bool]:
        return [
            _field("field-1", "id-intro", "Short intro"),
            _field("field-2", "id-why", "Why this role?"),
            _field("field-3", "id-resume", "Resume", kind="file", accept=".pdf"),
            _field("field-4", "id-extra", "Portfolio", kind="file", accept=".pdf"),
        ], False

    after = drafting.snapshot(root, app_id, url, scanned=scan_v2)
    pkg = after["package"]
    assert after["confirmed"] is False
    assert after["recovery"] == []
    assert pkg["answers"] == {"field-2": "I build reliable embedded systems."}
    assert [item["path"] for item in pkg["files"]] == [resume_rel, notes_rel]
    assert pkg["uploads"] == {"field-3": [resume_rel], "field-4": [notes_rel]}
    assert pkg["resume"]["path"] == notes_rel
    assert pkg["resume"]["marked"] is True

    # Previous submitted receipt is untouched.
    after_subs = submissions.list_submissions(root, app)
    assert after_subs == before_subs
    assert after_subs[0]["submission_id"] == receipt["submission_id"]


def test_rescan_incompatible_question_options_limits_and_recovery(tmp_path: Path) -> None:
    url = "https://company.example/apply"
    root, app_id, _folder = _setup_app(tmp_path, url)

    opts_v1 = [
        {"value": "fw", "label": "Firmware", "disabled": False},
        {"value": "hw", "label": "Hardware", "disabled": False},
    ]
    opts_flip = [
        {"value": "fw", "label": "Sales", "disabled": False},
        {"value": "hw", "label": "Hardware", "disabled": False},
    ]

    def scan_v1() -> tuple[list[dict[str, Any]], bool]:
        return [
            _field("f1", "id-q-change", "Why Acme?", max_length=500),
            _field("f2", "id-limit", "Project summary", max_length=500),
            _field("f3", "id-keep", "Availability", max_length=500),
            _field("f4", "id-opt-flip", "Preferred track", kind="select-one", options=opts_v1),
            _field("f5", "id-opt-keep", "Secondary track", kind="select-one", options=opts_v1),
            _field("f6", "id-removed", "Additional notes", max_length=500),
        ], False

    drafting.snapshot(root, app_id, url, scanned=scan_v1)
    v1 = drafting.read(root, app_id)
    drafting.edit(
        root,
        app_id,
        v1["hash"],
        {
            "f1": "I like Acme's robotics team.",
            "f2": "Built a deterministic FPGA capture pipeline for sensor arrays.",
            "f3": "Available May",
            "f4": "fw",
            "f5": "hw",
            "f6": "Happy to share hardware schematics.",
        },
        [],
    )

    def scan_v2() -> tuple[list[dict[str, Any]], bool]:
        return [
            _field("f1", "id-q-change", "Why this specific division?", max_length=500),
            _field("f2", "id-limit", "Project summary", max_length=25),
            _field("f3", "id-keep", "Availability", max_length=30),
            _field("f4", "id-opt-flip", "Preferred track", kind="select-one", options=opts_flip),
            _field(
                "f5",
                "id-opt-keep",
                "Secondary track",
                kind="select-one",
                options=[*opts_v1, {"value": "sw", "label": "Software", "disabled": False}],
            ),
        ], False

    v2 = drafting.snapshot(root, app_id, url, scanned=scan_v2)
    assert v2["package"]["answers"] == {"f3": "Available May", "f5": "hw"}

    recovery_by_id = {item["field_id"]: item for item in v2["recovery"]}
    assert set(recovery_by_id) == {"f1", "f2", "f4", "f6"}
    assert recovery_by_id["f1"]["reason"] == "question_changed"
    assert recovery_by_id["f1"]["target_field_id"] == "f1"
    assert recovery_by_id["f1"]["value"] == "I like Acme's robotics team."
    assert recovery_by_id["f2"]["reason"] == "limit_exceeded"
    assert recovery_by_id["f4"]["reason"] == "option_unavailable"
    assert recovery_by_id["f6"]["reason"] == "removed"
    assert recovery_by_id["f6"]["target_field_id"] is None

    # Resolving f1 via edit removes only f1 from recovery.
    v3 = drafting.edit(root, app_id, v2["hash"], {"f1": "Updated division answer."}, [])
    assert {item["field_id"] for item in v3["recovery"]} == {"f2", "f4", "f6"}


def test_rescan_upload_eligibility_and_missing_file_handling(tmp_path: Path) -> None:
    url = "https://company.example/apply"
    root, app_id, folder = _setup_app(tmp_path, url)
    resume_pdf = folder / "resume.pdf"
    resume_pdf.write_bytes(b"%PDF-1.4\n" + b"a" * 200)
    big_txt = folder / "big.txt"
    big_txt.write_text("hello world " * 50, encoding="utf-8")
    temp_pdf = folder / "temp.pdf"
    temp_pdf.write_bytes(b"%PDF-1.4\ntemp\n")

    resume_rel = resume_pdf.relative_to(root).as_posix()
    big_rel = big_txt.relative_to(root).as_posix()
    temp_rel = temp_pdf.relative_to(root).as_posix()

    def scan_v1() -> tuple[list[dict[str, Any]], bool]:
        return [
            _field("f1", "id-res", "Resume", kind="file", accept=".pdf"),
            _field("f2", "id-sup", "Supplement", kind="file", max_bytes=10_000),
            _field("f3", "id-tmp", "Temp upload", kind="file", accept=".pdf"),
        ], False

    drafting.snapshot(root, app_id, url, scanned=scan_v1)
    v1 = drafting.read(root, app_id)
    drafting.edit(
        root,
        app_id,
        v1["hash"],
        {},
        [resume_rel, big_rel, temp_rel],
        uploads={"f1": [resume_rel], "f2": [big_rel], "f3": [temp_rel]},
        resume=resume_rel,
    )

    # Delete temp.pdf on disk and tighten f2 to accept only .pdf and max_bytes=100.
    temp_pdf.unlink()

    def scan_v2() -> tuple[list[dict[str, Any]], bool]:
        return [
            _field("f1", "id-res", "Resume", kind="file", accept=".pdf", max_bytes=5000),
            _field("f2", "id-sup", "Supplement", kind="file", accept=".pdf", max_bytes=100),
            _field("f3", "id-tmp", "Temp upload", kind="file", accept=".pdf"),
        ], False

    v2 = drafting.snapshot(root, app_id, url, scanned=scan_v2)
    pkg = v2["package"]
    assert [item["path"] for item in pkg["files"]] == [resume_rel, big_rel]
    assert pkg["uploads"] == {"f1": [resume_rel]}
    assert pkg["resume"]["path"] == resume_rel


def test_changed_sensitive_and_attestation_require_review_and_stay_out_of_recovery_and_diagnostics(
    tmp_path: Path,
) -> None:
    url = "https://company.example/apply"
    root, app_id, _folder = _setup_app(tmp_path, url)
    diagnostics.set_enabled(root, True)
    personal_details.save(root, "email", {"revision": None, "value": "alex@example.edu", "may_include": True})

    def scan_v1() -> tuple[list[dict[str, Any]], bool]:
        return [
            _field("f-email", "id-email", "Email", kind="email"),
            _field("f-attest", "id-attest", "I certify my answers are true", kind="text"),
            _field("f-reg", "id-reg", "Why this role?"),
        ], False

    drafting.snapshot(root, app_id, url, scanned=scan_v1)
    v1 = drafting.read(root, app_id)
    drafting.edit(
        root,
        app_id,
        v1["hash"],
        {
            "f-email": "{{email}}",
            "f-attest": "Alex Rivera",
            "f-reg": "Unique regular answer text",
        },
        [],
    )

    # Inject a restricted-pattern string into stored answers to verify defense-in-depth exclusion.
    _, pkg_path = drafting._target(root, app_id)
    doc = json.loads(pkg_path.read_text(encoding="utf-8"))
    doc["package"]["fields"].append(_field("f-leak", "id-leak", "Extra question"))
    doc["package"]["answers"]["f-leak"] = "123-45-6789"
    atomic_json(pkg_path, doc)

    def scan_v2() -> tuple[list[dict[str, Any]], bool]:
        return [
            _field("f-email", "id-email", "Secondary Email", kind="email"),
            _field("f-attest", "id-attest", "I certify and consent to verification", kind="text"),
            _field("f-reg", "id-reg", "Why this specific team?"),
        ], False

    v2 = drafting.snapshot(root, app_id, url, scanned=scan_v2)
    assert v2["package"]["answers"] == {}
    assert [item["field_id"] for item in v2["recovery"]] == ["f-reg"]
    assert v2["recovery"][0]["value"] == "Unique regular answer text"

    serialized_recovery = json.dumps(v2["recovery"])
    assert "{{email}}" not in serialized_recovery
    assert "Alex Rivera" not in serialized_recovery
    assert "123-45-6789" not in serialized_recovery

    report = diagnostics.build_markdown_report(root, app_id)["markdown"]
    assert "Unique regular answer text" not in report
    assert "123-45-6789" not in report
    assert "alex@example.edu" not in report


def test_delayed_scan_after_intervening_edit_and_confirm_preserves_edits_and_invalidates_confirm(
    tmp_path: Path,
) -> None:
    url = "https://company.example/apply"
    root, app_id, folder = _setup_app(tmp_path, url)
    diagnostics.set_enabled(root, True)
    resume_pdf = folder / "resume.pdf"
    resume_pdf.write_bytes(b"%PDF-1.4\nresume\n")
    resume_rel = resume_pdf.relative_to(root).as_posix()

    fields = [
        _field("f1", "id-why", "Why this role?"),
        _field("f2", "id-res", "Resume", kind="file", accept=".pdf"),
    ]
    drafting.snapshot(root, app_id, url, scanned=lambda: (fields, False))
    initial = drafting.read(root, app_id)

    scan_started = threading.Event()
    allow_finish = threading.Event()
    scan_result: dict[str, Any] = {}
    scan_error: list[BaseException] = []

    def slow_scan() -> tuple[list[dict[str, Any]], bool]:
        scan_started.set()
        assert allow_finish.wait(timeout=5.0)
        return fields, False

    def run_slow_scan() -> None:
        try:
            scan_result["view"] = drafting.snapshot(root, app_id, url, scanned=slow_scan)
        except BaseException as exc:  # pragma: no cover - surfaced by assertion below
            scan_error.append(exc)

    thread = threading.Thread(target=run_slow_scan)
    thread.start()
    assert scan_started.wait(timeout=5.0)

    # While slow_scan is running (outside the lock), edit and confirm must succeed without blocking.
    drafting.edit(
        root,
        app_id,
        initial["hash"],
        {"f1": "Edited while slow scan was in flight."},
        [resume_rel],
        uploads={"f2": [resume_rel]},
        resume=resume_rel,
    )
    edited = drafting.read(root, app_id)
    drafting.confirm(root, app_id, edited["hash"])
    assert drafting.read(root, app_id)["confirmed"] is True

    allow_finish.set()
    thread.join(timeout=5.0)
    assert not scan_error

    final_view = scan_result["view"]
    assert final_view["confirmed"] is False
    assert final_view["package"]["answers"] == {"f1": "Edited while slow scan was in flight."}
    assert [item["path"] for item in final_view["package"]["files"]] == [resume_rel]
    assert final_view["package"]["uploads"] == {"f2": [resume_rel]}
    assert final_view["package"]["resume"]["path"] == resume_rel

    # Stale binding from before the slow scan must fail cleanly.
    with pytest.raises(WorkspaceStateError):
        drafting.edit(root, app_id, edited["hash"], {"f1": "Stale write"}, [])

    report = diagnostics.build_markdown_report(root, app_id)["markdown"]
    assert "replaced_prior_package=true" in report
    assert "prior_confirmed=true" in report
    assert "Edited while slow scan was in flight." not in report


def test_rescan_on_different_saved_destination_does_not_merge(tmp_path: Path) -> None:
    url1 = "https://company.example/apply/1"
    url2 = "https://other.example/apply/2"
    root, app_id, folder = _setup_app(tmp_path, url1)
    resume_pdf = folder / "resume.pdf"
    resume_pdf.write_bytes(b"%PDF-1.4\nresume\n")
    resume_rel = resume_pdf.relative_to(root).as_posix()

    drafting.snapshot(
        root, app_id, url1, scanned=lambda: ([_field("f1", "id-why", "Why?", action=url1)], False)
    )
    v1 = drafting.read(root, app_id)
    chosen = drafting.edit(
        root, app_id, v1["hash"], {"f1": "Old destination answer"}, [resume_rel], resume=resume_rel
    )
    assert chosen["package"]["student_resume_choice"]

    applications.set_details(root, app_id, link=url2)
    v2 = drafting.snapshot(
        root, app_id, url2, scanned=lambda: ([_field("f1", "id-why", "Why?", action=url2)], False)
    )
    assert v2["package"]["answers"] == {}
    assert v2["package"]["files"] == []
    assert "student_resume_choice" not in v2["package"]
    assert v2["recovery"] == []


def test_a_current_and_legacy_identity_cannot_overwrite_the_same_field(tmp_path: Path) -> None:
    url = "https://company.example/apply"
    root, app_id, _folder = _setup_app(tmp_path, url)
    prior = [
        _field("f1", "current", "Preferred track"),
        _field("f2", "legacy", "Preferred track A"),
        _field("f3", "duplicate", "Schedule"),
        _field("f4", "duplicate", "Schedule"),
    ]
    scanned = drafting.snapshot(root, app_id, url, scanned=lambda: (prior, False))
    drafting.edit(
        root,
        app_id,
        scanned["hash"],
        {"f1": "First draft", "f2": "Second draft", "f3": "Flexible", "f4": "Flexible"},
        [],
    )
    field = _field("f1", "current", "Preferred track")
    field["legacy"] = {"identity": "legacy", "label": "Preferred track A", "descriptor": "old"}
    rescanned = drafting.snapshot(
        root, app_id, url, scanned=lambda: ([field, _field("f2", "duplicate", "Schedule")], False)
    )
    assert rescanned["package"]["answers"] == {}
    assert {
        (item["field_id"], item["value"], item["reason"], item["target_field_id"])
        for item in rescanned["recovery"]
    } == {
        ("f1", "First draft", "ambiguous_identity", None),
        ("f2", "Second draft", "ambiguous_identity", None),
        ("f3", "Flexible", "ambiguous_identity", None),
        ("f4", "Flexible", "ambiguous_identity", None),
    }


def test_resume_choice_is_cleared_when_the_form_action_changes(tmp_path: Path) -> None:
    url = "https://company.example/apply"
    root, app_id, _folder = _setup_app(tmp_path, url)
    first = drafting.snapshot(
        root, app_id, url, scanned=lambda: ([_field("f1", "why", "Why?", action=url)], False)
    )
    chosen = drafting.edit(root, app_id, first["hash"], {}, [], resume="")
    assert chosen["package"]["student_resume_choice"]
    same = drafting.snapshot(
        root, app_id, url, scanned=lambda: ([_field("f1", "why", "Why?", action=url)], False)
    )
    assert same["package"]["student_resume_choice"]
    changed = drafting.snapshot(
        root, app_id, url, scanned=lambda: ([_field("f1", "why", "Why?", action=url + "/different")], False)
    )
    assert "student_resume_choice" not in changed["package"]
    assert changed["package"]["resume"] is None


def test_slow_scan_cannot_replace_a_newer_form(tmp_path: Path) -> None:
    root, app_id, _ = _setup_app(tmp_path)
    url = "https://company.example/apply"

    def older_scan() -> tuple[list[dict[str, Any]], bool]:
        drafting.snapshot(
            root, app_id, url, scanned=lambda: ([_field("field-1", "new", "Current question")], False)
        )
        return [_field("field-1", "old", "Previous question")], False

    with pytest.raises(WorkspaceStateError, match="form was scanned again"):
        drafting.snapshot(root, app_id, url, scanned=older_scan)

    assert drafting.read(root, app_id)["package"]["fields"][0]["label"] == "Current question"


def test_rescan_rebinds_recovery_when_positions_change(tmp_path: Path) -> None:
    root, app_id, _ = _setup_app(tmp_path)
    url = "https://company.example/apply"
    first = drafting.snapshot(
        root, app_id, url, scanned=lambda: ([_field("field-1", "project", "Describe a project")], False)
    )
    drafting.edit(root, app_id, first["hash"], {"field-1": "I built a sensor rig."}, [])
    revised = _field("field-1", "project", "Describe a team project")
    second = drafting.snapshot(root, app_id, url, scanned=lambda: ([revised], False))
    assert second["recovery"][0]["target_field_id"] == "field-1"

    third = drafting.snapshot(
        root,
        app_id,
        url,
        scanned=lambda: ([_field("field-1", "other", "Why apply?"), {**revised, "id": "field-2"}], False),
    )
    assert third["recovery"][0]["target_field_id"] == "field-2"
    saved = drafting.edit(root, app_id, third["hash"], {"field-1": "I enjoy design work."}, [])
    assert saved["recovery"][0]["value"] == "I built a sensor rig."


def test_rescan_validates_carried_answers(tmp_path: Path) -> None:
    root, app_id, folder = _setup_app(tmp_path)
    url = "https://company.example/apply"
    fields = [_field("field-1", "agreement", "I agree to the terms of service", kind="checkbox")]
    drafting.snapshot(root, app_id, url, scanned=lambda: (fields, False))
    stored = folder / ".drafting" / "application-package.json"
    doc = json.loads(stored.read_text(encoding="utf-8"))
    assert doc["package"]["fields"][0]["agreement"]
    doc["package"]["answers"]["field-1"] = "yes"
    atomic_json(stored, doc)

    rescanned = drafting.snapshot(root, app_id, url, scanned=lambda: (fields, False))
    assert rescanned["package"]["answers"] == {}
    assert rescanned["recovery"] == []


def test_a_sensitive_answer_that_cannot_be_kept_is_named_in_a_warning(tmp_path: Path) -> None:
    root, app_id, _folder = _setup_app(tmp_path)
    url = "https://company.example/apply"
    question = "Are you authorized to work in the United States?"
    yes_no = [
        {"value": "Yes", "label": "Yes", "disabled": False},
        {"value": "No", "label": "No", "disabled": False},
    ]

    def scan(label: str) -> tuple[list[dict[str, Any]], bool]:
        return [_field("field-1", "id-auth", label, kind="select-one", options=yes_no)], False

    v1 = drafting.snapshot(root, app_id, url, scanned=lambda: scan(question))
    assert v1["package"]["fields"][0]["private"] == "work_authorization"
    drafting.edit(root, app_id, v1["hash"], {"field-1": "{{work_authorization}}"}, [])
    unchanged = drafting.snapshot(root, app_id, url, scanned=lambda: scan(question))
    assert unchanged["package"]["answers"] == {"field-1": "{{work_authorization}}"}
    assert not [text for text in unchanged["package"]["warnings"] if text.startswith("Answer again")]

    changed = drafting.snapshot(
        root, app_id, url, scanned=lambda: scan("Are you authorized to work in Canada?")
    )
    # It is never a recoverable suggestion, and never dropped without a word.
    assert changed["package"]["answers"] == {} and changed["recovery"] == []
    assert [text for text in changed["package"]["warnings"] if text.startswith("Answer again")] == [
        "Answer again after the form changed (an earlier answer could not be kept): "
        "Are you authorized to work in Canada?"
    ]


def test_saved_details_fill_the_form_as_soon_as_it_is_read(tmp_path: Path) -> None:
    url = "https://company.example/apply"
    root, app_id, _folder = _setup_app(tmp_path, url)
    first = personal_details.save(
        root, "email", {"revision": None, "value": "alex@example.edu", "may_include": True}
    )
    second = personal_details.save(
        root, "phone", {"revision": first.revision, "value": "310 555 0100", "may_include": False}
    )
    personal_details.save(
        root,
        "sponsorship",
        {"revision": second.revision, "value": personal_details.NEVER_SPONSORED, "may_include": True},
    )
    yes_no = [{"value": text, "label": text, "disabled": False} for text in ("Yes", "No")]

    def scan() -> tuple[list[dict[str, Any]], bool]:
        return [
            _field("f-email", "id-email", "Email", kind="email", required=True),
            _field("f-phone", "id-phone", "Phone", kind="tel", required=True),
            _field(
                "f-visa",
                "id-visa",
                "Will you now or in the future require sponsorship?",
                kind="select-one",
                options=yes_no,
            ),
        ], False

    drafting.snapshot(root, app_id, url, scanned=scan)
    view = drafting.read(root, app_id)
    # No draft and no choice by the student: only the detail they kept out of applications waits.
    assert view["package"]["answers"] == {"f-email": "{{email}}", "f-visa": "{{sponsorship}}"}
    # The student's page shows what will be sent, as the form takes it.
    assert view["private_values"] == {"f-email": "alex@example.edu", "f-visa": "No"}


def test_a_detail_saved_later_answers_what_was_left_to_the_student_for_want_of_it(tmp_path: Path) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from student_workspace.web.personal_details_api import personal_details_router

    url = "https://company.example/apply"
    root, app_id, _folder = _setup_app(tmp_path, url)
    rows = [_field("f-email", "id-email", "Email", kind="email", required=True)]
    drafting.snapshot(root, app_id, url, scanned=lambda: (rows, False))
    drafting.edit(root, app_id, drafting.read(root, app_id)["hash"], {"f-email": drafting.STUDENT}, [])
    app = FastAPI()
    app.include_router(personal_details_router(root))
    client = TestClient(app)

    def save(value: str) -> str:
        body = {"revision": personal_details.load(root).revision, "value": value, "may_include": True}
        answer = client.post("/api/personal-details/email", json=body)
        assert answer.status_code == 200, answer.text
        return drafting.read(root, app_id)["package"]["answers"]["f-email"]

    assert save("alex@example.edu") == "{{email}}"
    # With a value saved, leaving it to themselves is the student's own choice and stays.
    drafting.edit(root, app_id, drafting.read(root, app_id)["hash"], {"f-email": drafting.STUDENT}, [])
    assert save("sam@example.edu") == drafting.STUDENT


def test_someone_elses_email_or_phone_in_an_answer_stays_as_written(tmp_path: Path) -> None:
    url = "https://company.example/apply"
    root, app_id, _folder = _setup_app(tmp_path, url)
    saved = {
        "revision": personal_details.load(root).revision,
        "value": "alex@example.edu",
        "may_include": True,
    }
    personal_details.save(root, "email", saved)
    rows = [_field("f-ref", "id-ref", "Referee", kind="textarea"), _field("f-email", "id-email", "Email")]
    drafting.snapshot(root, app_id, url, scanned=lambda: (rows, False))
    answer = "Dr. Rowe, rowe@lab.example, 555-010-4477. Copy alex@example.edu."
    view = drafting.edit(root, app_id, drafting.read(root, app_id)["hash"], {"f-ref": answer}, [])
    kept = view["package"]["answers"]["f-ref"]
    assert kept == "Dr. Rowe, rowe@lab.example, 555-010-4477. Copy {{email}}."
    # A question for the student's own email takes the saved one, or is left to them.
    with pytest.raises(WorkspaceStateError, match="fill it in yourself"):
        drafting.edit(root, app_id, view["hash"], {"f-email": "other@example.edu"}, [])


def test_a_name_described_by_an_id_is_filled_and_a_blank_only_field_is_not(tmp_path: Path) -> None:
    root, app_id, _folder = _setup_app(tmp_path)
    reusable_facts.correct(root, "family_name", "Example")
    reusable_facts.correct(root, "major", "Physics")
    described = "As shown on your government-issued ID (e.g. passport or driver's license)."
    fields = [
        _field("field-1", "id-last", "Legal Last Name *", kind="text", description=described),
        _field("field-2", "id-id", "Passport number", kind="text"),
        _field("field-3", "id-major", "Major", kind="text", description="Your passport stays with you."),
        _field("field-4", "id-why", "Why this role?"),
    ]
    drafting.snapshot(root, app_id, "https://company.example/apply", scanned=lambda: (fields, False))
    # An answer cleared from the saved package is offered again only where it can be saved.
    path = drafting._target(root, app_id)[1]
    stored = json.loads(path.read_text(encoding="utf-8"))
    stored["package"]["answers"] = {}
    atomic_json(path, stored)
    view = drafting.read(root, app_id)
    flagged = {row["id"]: row["never_held"] for row in view["package"]["fields"]}
    assert flagged == {"field-1": False, "field-2": True, "field-3": True, "field-4": False}
    assert view["known_answers"] == {"field-1": "Example"}


def test_a_choice_left_to_the_student_offers_only_a_detail_that_is_saved(tmp_path: Path) -> None:
    url = "https://company.example/apply"
    root, app_id, _folder = _setup_app(tmp_path, url)
    yes_no = [{"value": text, "label": text, "disabled": False} for text in ("Yes", "No")]
    question = "Will you now or in the future require sponsorship?"

    def scan() -> tuple[list[dict[str, Any]], bool]:
        return [_field("f-visa", "id-visa", question, kind="select-one", options=yes_no)], False

    first = drafting.snapshot(root, app_id, url, scanned=scan)
    drafting.edit(root, app_id, first["hash"], {"f-visa": drafting.STUDENT}, [])
    view = drafting.read(root, app_id)
    assert view["private_values"] == {} and view["unsaved_details"] == ["f-visa"]
    personal_details.save(
        root,
        "sponsorship",
        {"revision": None, "value": personal_details.NEVER_SPONSORED, "may_include": True},
    )
    view = drafting.read(root, app_id)
    assert view["private_values"] == {"f-visa": "No"} and view["unsaved_details"] == []


def test_an_answer_profile_filled_is_not_asked_for_again(tmp_path: Path) -> None:
    url = "https://company.example/apply"
    root, app_id, _folder = _setup_app(tmp_path, url)
    label = "Legal First Name"
    described = "As shown on your passport."

    def scan() -> tuple[list[dict[str, Any]], bool]:
        return [_field("field-1", "id-first", label, kind="text", description=described)], False

    drafting.snapshot(root, app_id, url, scanned=scan)
    path = drafting._target(root, app_id)[1]
    stored = json.loads(path.read_text(encoding="utf-8"))
    stored["package"]["fields"][0]["never_held"] = True  # As an earlier version read it.
    stored["package"]["answers"] = {"field-1": "Casey Example"}
    atomic_json(path, stored)
    reusable_facts.correct(root, "given_name", "Casey")
    view = drafting.snapshot(root, app_id, url, scanned=scan)
    assert view["package"]["answers"] == {"field-1": "Casey"}
    assert not [text for text in view["package"]["warnings"] if text.startswith("Answer again")]


def test_a_change_in_profile_reaches_open_applications_but_not_the_students_own_answers(
    tmp_path: Path,
) -> None:
    url = "https://company.example/apply"
    root, app_id, _folder = _setup_app(tmp_path, url)
    reusable_facts.correct(root, "given_name", "Ada")
    rows = [
        _field("f1", "id-first", "First name", kind="text"),
        _field("f2", "id-last", "Last name", kind="text"),
        _field("f3", "id-city", "City", kind="text"),
    ]
    drafting.snapshot(root, app_id, url, scanned=lambda: (rows, False))
    view = drafting.read(root, app_id)
    assert view["package"]["answers"] == {"f1": "Ada"}
    drafting.edit(root, app_id, view["hash"], {"f3": "Oxford"}, [])

    def answers() -> dict[str, str]:
        return drafting.read(root, app_id)["package"]["answers"]

    for key, value in (("given_name", "Grace"), ("family_name", "Example"), ("current_city", "London")):
        before = reusable_facts.lookup(root)
        reusable_facts.correct(root, key, value)
        drafting.apply_profile(root, before)
    assert answers() == {"f1": "Grace", "f2": "Example", "f3": "Oxford"}

    # The same at launch does nothing more, and a confirmed package is never touched.
    drafting.apply_profile(root)
    drafting.confirm(root, app_id, drafting.read(root, app_id)["hash"])
    before = reusable_facts.lookup(root)
    reusable_facts.correct(root, "given_name", "Edith")
    drafting.apply_profile(root, before)
    assert answers()["f1"] == "Grace" and drafting.read(root, app_id)["confirmed"]
