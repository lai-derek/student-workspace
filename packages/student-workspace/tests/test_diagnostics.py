"""Targeted tests for lightweight local application diagnostics."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from student_workspace import (
    application_drafts,
    applications,
    diagnostics,
    drafting,
    personal_details,
    submissions,
)
from student_workspace.agent.runs import Run
from student_workspace.recovery import backup_workspace, remove_files_not_in_backup
from student_workspace.state import WorkspaceStateError
from student_workspace.studio import tailoring
from student_workspace.studio.store import Studio
from student_workspace.web import app as app_module
from student_workspace.web.security import CSRF_HEADER, SESSION_START_PATH
from student_workspace.web.serve import prepare_launch
from student_workspace.workspace import initialize_workspace

PORT = 8779
TOKEN = "diag-test-token"
BASE = f"http://127.0.0.1:{PORT}"
WRITE = {"origin": BASE, CSRF_HEADER: "1"}


@pytest.fixture
def root(tmp_path: Path) -> Path:
    path = tmp_path / "Student Workspace"
    initialize_workspace(path)
    return path


def _client(root: Path) -> TestClient:
    session = TestClient(
        app_module.create_app(root, TOKEN, port=PORT), base_url=BASE, raise_server_exceptions=False
    )
    session.get(f"{SESSION_START_PATH}?token={TOKEN}", follow_redirects=False)
    return session


def _post(session: TestClient, path: str, body: object = None, status: int = 200) -> dict:
    resp = session.post(path, json=body or {}, headers=WRITE)
    assert resp.status_code == status, resp.text
    return resp.json()


def _sample_fields(url: str = "https://company.example/apply") -> list[dict]:
    return [
        {
            "id": "fld-why",
            "identity": "id_why",
            "descriptor": "desc_why",
            "protected_value": "",
            "label": "Why this role?",
            "question": "Why this role?",
            "description": "",
            "name": "why",
            "hint": "",
            "kind": "textarea",
            "role": "",
            "required": True,
            "disabled": False,
            "hidden": False,
            "offscreen": False,
            "multiple": False,
            "max_length": 500,
            "max_words": None,
            "options": [],
            "action": url,
            "method": "post",
            "enctype": "application/x-www-form-urlencoded",
            "form": 0,
        },
        {
            "id": "fld-email",
            "identity": "id_email",
            "descriptor": "desc_email",
            "protected_value": "",
            "label": "Email",
            "question": "Email",
            "description": "",
            "name": "email",
            "hint": "",
            "kind": "email",
            "role": "",
            "required": True,
            "disabled": False,
            "hidden": False,
            "offscreen": False,
            "multiple": False,
            "max_length": 120,
            "max_words": None,
            "options": [],
            "action": url,
            "method": "post",
            "enctype": "application/x-www-form-urlencoded",
            "form": 0,
        },
        {
            "id": "fld-custom",
            "identity": "id_custom",
            "descriptor": "desc_custom",
            "protected_value": "",
            "label": "Work model",
            "question": "Work model",
            "description": "",
            "name": "",
            "hint": "",
            "kind": "custom",
            "role": "combobox",
            "required": False,
            "disabled": False,
            "hidden": False,
            "offscreen": False,
            "multiple": False,
            "max_length": None,
            "max_words": None,
            "options": [{"value": "onsite", "label": "Onsite", "disabled": False}],
            "action": url,
            "method": "post",
            "enctype": "application/x-www-form-urlencoded",
            "form": 0,
        },
    ]


class _FakeProvider:
    def __init__(self, responses: list[dict]) -> None:
        self._responses = list(responses)
        self.calls: list[dict] = []

    def respond(self, source: str, payload: dict) -> dict:
        self.calls.append({"source": source, "payload": payload})
        if not self._responses:
            raise AssertionError("No fake provider responses left")
        nxt = self._responses.pop(0)
        if isinstance(nxt, BaseException):
            raise nxt
        return nxt


def _message_output(obj: dict) -> dict:
    return {
        "output": [
            {
                "type": "message",
                "content": [{"type": "output_text", "text": json.dumps(obj)}],
            }
        ]
    }


def _enable(session: TestClient) -> None:
    res = _post(session, "/api/workspace/diagnostics", {"enabled": True})
    assert res["enabled"] is True


def test_default_off_disable_stops_and_three_app_separation_across_restarts(root: Path) -> None:
    session1 = _client(root)
    assert session1.get("/api/workspace/diagnostics").json()["enabled"] is False

    app_off = _post(session1, "/api/applications", {"title": "Before Opt In"})["application_id"]
    assert not (root / ".student-workspace" / "diagnostics").exists()
    off_report = session1.get(f"/api/applications/{app_off}/diagnostics/report").json()
    assert off_report["enabled"] is False
    assert off_report["event_count"] == 0

    _enable(session1)
    app1 = _post(
        session1, "/api/applications", {"title": "Role Alpha", "link": "https://alpha.example/apply"}
    )["application_id"]
    app2 = _post(session1, "/api/applications", {"title": "Role Beta", "link": "https://beta.example/apply"})[
        "application_id"
    ]
    app3 = _post(
        session1, "/api/applications", {"title": "Role Gamma", "link": "https://gamma.example/apply"}
    )["application_id"]

    # Navigate and update details separately.
    session1.get(f"/api/applications/{app1}")
    session1.get(f"/api/applications/{app1}/drafting")
    _post(session1, f"/api/applications/{app2}/status", {"status": "interview", "interview_on": "2027-03-01"})
    _post(session1, f"/api/applications/{app3}/posting", {"text": "Build reliable test benches."})

    # Unrelated Assistant chat run (no application focus) must not appear in any app's diagnostics.
    diagnostics.record_ai_interaction(
        root,
        app1,
        action="ai.document_draft",
        run_id="airun_1111222233334444",
        task="application_document",
        model="gpt-6.2-sol",
        source="chatgpt",
        student_instruction="Highlight my PCB bringup work for Alpha.",
        output_ref="applications/role-alpha/.drafting/document.json",
    )

    # Unrelated assistant run via API with no application focus.
    with (
        patch(
            "student_workspace.agent.provider.Provider.status",
            return_value={"chatgpt": True, "api_key": False},
        ),
        patch("student_workspace.agent.runner.chat", return_value="General advice"),
    ):
        _post(
            session1,
            "/api/ai/runs",
            {
                "source": "chatgpt",
                "model": "gpt-6.2-sol",
                "kind": "chat",
                "prompt": "Unrelated general question about internships",
                "focus": {"focus": "/home"},
            },
        )

    # Simulate restart -> new session!
    session2 = _client(root)
    _post(session2, f"/api/applications/{app1}/status", {"status": "submitted"})

    # Disable stops recording.
    _post(session2, "/api/workspace/diagnostics", {"enabled": False})
    _post(session2, f"/api/applications/{app1}/archive", {"archived": True})

    r1 = session2.get(f"/api/applications/{app1}/diagnostics/report").json()
    r2 = session2.get(f"/api/applications/{app2}/diagnostics/report").json()
    r3 = session2.get(f"/api/applications/{app3}/diagnostics/report").json()

    md1, md2, md3 = r1["markdown"], r2["markdown"], r3["markdown"]
    assert md1.count("## Session `sess_") == 2
    assert "Role Alpha" in md1 and "Role Beta" not in md1 and "Role Gamma" not in md1
    assert app2 not in md1 and app3 not in md1
    assert "Highlight my PCB bringup work for Alpha" in md1
    assert "Unrelated general question" not in md1
    assert "application.archive" not in md1  # stopped recording when disabled

    assert "Role Beta" in md2 and "application.status" in md2 and "Role Alpha" not in md2
    assert "Role Gamma" in md3 and "application.posting" in md3 and "Role Alpha" not in md3


def test_retries_rescan_superseded_drafts_and_failures(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    session = _client(root)
    _enable(session)
    url = "https://acme.example/jobs/123"
    app_id = _post(session, "/api/applications", {"title": "Acme Controls", "link": url})["application_id"]
    _post(
        session, f"/api/applications/{app_id}/posting", {"text": "Design FPGA firmware and test harnesses."}
    )

    with Studio(root) as studio:
        _rid, ver_id = studio.create_resume("Hardware", header={"name": "Alex Rivera", "contact": []})
        studio.set_pinned(ver_id, True)
        sec = studio.add_section(ver_id, "Projects", "project")
        ent = studio.create_entry("project", "FPGA Sensor Rig")
        studio.add_entry_to_section(sec, ent)
        studio.add_bullet(ver_id, ent, "Built deterministic capture pipeline.")

    # 1) Scan -> edit answers -> Rescan (must record replaced_prior_package=True & prior_answer_count=1).
    drafting.snapshot(root, app_id, url, scanned=lambda: (_sample_fields(url), False))
    view = drafting.read(root, app_id)
    drafting.edit(root, app_id, view["hash"], {"fld-why": "I enjoy embedded work."}, [])
    view2 = drafting.read(root, app_id)
    # This records a rescan over a confirmed package; what confirming requires is tested elsewhere.
    monkeypatch.setattr(drafting, "unresolved", lambda package: [])
    drafting.confirm(root, app_id, view2["hash"])
    drafting.snapshot(root, app_id, url, scanned=lambda: (_sample_fields(url), False))

    # 2) Failed scan (e.g. bad link mismatch / network error)
    with pytest.raises(WorkspaceStateError):
        drafting.snapshot(root, app_id, "https://wrong.example/apply", scanned=lambda: ([], False))

    # 3) Document draft twice -> preserves safe superseded AI draft.
    fake_doc = _FakeProvider(
        [
            _message_output({"title": "Cover Letter", "text": "First AI cover letter draft."}),
            _message_output({"title": "Cover Letter", "text": "Second AI cover letter draft."}),
        ]
    )
    run1 = Run(root, "application-document", "chatgpt", "gpt-6.2-sol")
    application_drafts.generate(fake_doc, run1, app_id, "Focus on FPGA verification.")
    run2 = Run(root, "application-document", "chatgpt", "gpt-6.2-sol")
    application_drafts.generate(fake_doc, run2, app_id, "Keep it under 250 words.")

    # 4) Tailoring twice -> preserves safe superseded tailored proposal.
    plan_v1 = {
        "sections": [
            {
                "id": None,
                "kind": "project",
                "title": "Projects",
                "entries": [
                    {
                        "id": None,
                        "kind": "project",
                        "fields": {
                            "title": "FPGA Sensor Rig",
                            "subtitle": None,
                            "tech": "Verilog",
                            "details": None,
                            "note": None,
                            "dates": None,
                            "location": None,
                        },
                        "bullets": [
                            {
                                "id": None,
                                "text": "Built deterministic FPGA test harness.",
                                "evidence": [],
                                "addresses": [],
                            }
                        ],
                    }
                ],
            }
        ],
        "skills": [{"label": "HDL", "value": "Verilog"}],
        "questions": [],
        "highlights": ["Emphasized FPGA verification"],
    }
    fake_tailor = _FakeProvider(
        [
            _message_output(plan_v1),
            _message_output({"findings": []}),
            _message_output({**plan_v1, "highlights": ["Second pass highlight"]}),
            _message_output({"findings": []}),
        ]
    )
    monkeypatch.setattr(
        tailoring,
        "_layout_checks",
        lambda data, template, visited=None: (
            {"errors": [], "warnings": [], "pages": 1, "coverage": {"covered": 2, "missing": 1}},
            "extracted text",
        ),
    )
    monkeypatch.setattr(tailoring, "_readers", lambda provider, run, text, posting: [])
    t_run1 = Run(root, "resume-tailoring", "chatgpt", "gpt-6.2-sol")
    tailoring.tailor(fake_tailor, t_run1, app_id, ver_id)
    t_run2 = Run(root, "resume-tailoring", "chatgpt", "gpt-6.2-sol")
    tailoring.tailor(fake_tailor, t_run2, app_id, ver_id)

    report = session.get(f"/api/applications/{app_id}/diagnostics/report").json()["markdown"]
    assert "replaced_prior_package=true" in report
    assert "prior_answer_count=`1`" in report
    assert "prior_confirmed=true" in report
    assert "superseded_draft_ref=`.student-workspace/diagnostics/" in report
    assert "validation_error" in report
    assert "student_workspace/drafting.py" in report

    # Confirm superseded draft files actually exist locally and were sanitized.
    drafts_dir = root / ".student-workspace" / "diagnostics" / app_id / "drafts"
    draft_files = list(drafts_dir.glob("*.json"))
    assert len(draft_files) == 2
    assert any("First AI cover letter draft." in p.read_text(encoding="utf-8") for p in draft_files)

    # Answers themselves must NEVER appear in diagnostics!
    assert "I enjoy embedded work." not in report
    for p in (root / ".student-workspace" / "diagnostics" / app_id).rglob("*.json"):
        assert "I enjoy embedded work." not in p.read_text(encoding="utf-8")


def test_sensitive_data_exclusion_and_no_polling_noise(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    session = _client(root)
    _enable(session)
    # Save personal details (requires Windows DPAPI; if unavailable, still test built-in patterns).
    try:
        personal_details.save(
            root,
            {
                "email": {"value": "alex.private@student.example", "may_include": True},
                "phone": {"value": "555-867-5309", "may_include": False},
                "home_address": {"value": "742 Evergreen Terrace", "may_include": False},
                "gpa": {"value": "3.94", "may_include": False},
            },
        )
        dpapi_ok = True
    except Exception:
        dpapi_ok = False

    url = "https://jobs.example/apply?token=super_secret_query_token"
    app_id = _post(session, "/api/applications", {"title": "Robotics Role", "link": url})["application_id"]

    # Polling routes must never create diagnostic events.
    session.get(f"/api/applications/{app_id}/drafting/browser")
    session.get("/api/app/busy")
    events_path = root / ".student-workspace" / "diagnostics" / app_id / "events.json"
    before_events = json.loads(events_path.read_text(encoding="utf-8"))["events"]
    assert all("browser.status" not in e["action"] and "busy" not in e["action"] for e in before_events)

    # Attempt AI instruction & exception with secrets, cookies, SSN, credentials, personal details.
    unsafe_instruction = (
        "Use Cookie: session=secret_cookie_val and Bearer my_secret_bearer_token_12345 "
        "and sk-1234567890abcdef1234 and ghp_1234567890abcdef and AKIA1234567890ABCDEF.\n"
        "My SSN is 123-45-6789.\n"
        "My password is:\nhunter2secret\n"
        "Email me at alex.private@student.example or call 555-867-5309.\n"
        "Emphasize my robotics simulation project."
    )
    diagnostics.record_ai_interaction(
        root,
        app_id,
        action="ai.document_draft",
        run_id="airun_aaaa1111bbbb2222",
        task="application_document",
        model="gpt-6.2-sol",
        source="api_key",
        outcome="error",
        student_instruction=unsafe_instruction,
        failure_category="unexpected_error",
        source_location="student_workspace/application_drafts.py:99",
        failure_hint=(
            "Failed reading C:\\Users\\secretuser\\private.txt Bearer xyz1234567890abcd Cookie: sid=999"
        ),
    )

    # Also verify classify_error never leaks raw OSError exception text.
    try:
        raise OSError("C:\\Users\\secretuser\\Documents\\secret.pdf: raw OS details Bearer topsecret123456")
    except OSError as exc:
        cat, loc, hint = diagnostics.classify_error(root, exc)
        assert cat == "io_error"
        assert hint is None
        assert "secretuser" not in loc

    report = session.get(f"/api/applications/{app_id}/diagnostics/report").json()["markdown"]
    all_diag_text = (
        report
        + "\n"
        + "\n".join(
            p.read_text(encoding="utf-8")
            for p in (root / ".student-workspace" / "diagnostics" / app_id).rglob("*.json")
        )
    )
    for forbidden in (
        "super_secret_query_token",
        "secret_cookie_val",
        "my_secret_bearer_token_12345",
        "sk-1234567890abcdef1234",
        "ghp_1234567890abcdef",
        "AKIA1234567890ABCDEF",
        "123-45-6789",
        "hunter2secret",
        "alex.private@student.example",
        "555-867-5309",
        "secretuser",
        "xyz1234567890abcd",
    ):
        assert forbidden not in all_diag_text, f"Leaked {forbidden}"
    if dpapi_ok:
        assert "742 Evergreen Terrace" not in all_diag_text
        assert "3.94" not in all_diag_text
    assert "Emphasize my robotics simulation project." in all_diag_text


def test_retention_expiry_cap_eviction_clear_forget_backup_and_symlinks(root: Path, tmp_path: Path) -> None:
    session = _client(root)
    _enable(session)
    app1 = _post(session, "/api/applications", {"title": "App One"})["application_id"]
    app2 = _post(session, "/api/applications", {"title": "App Two"})["application_id"]

    # Create owned diagnostics + normal app files + run records.
    _post(session, f"/api/applications/{app1}/posting", {"text": "App one posting."})
    _post(session, f"/api/applications/{app2}/posting", {"text": "App two posting."})
    run = Run(root, "chat", "chatgpt", "gpt-6.2-sol")
    run.finish(output="done")
    old_draft_ref = diagnostics.preserve_superseded_draft(
        root, app1, "document", {"text": "Old draft " * 200}
    )
    new_draft_ref = diagnostics.preserve_superseded_draft(
        root, app2, "document", {"text": "New draft " * 200}
    )
    assert old_draft_ref and new_draft_ref

    # Verify default cap is 100 MB.
    assert diagnostics.MAX_TOTAL_BYTES == 100 * 1024 * 1024

    # Test backup exclusion (both full and state).
    full_zip = tmp_path / "full.zip"
    state_zip = tmp_path / "state.zip"
    backup_workspace(root, full_zip, kind="full")
    backup_workspace(root, state_zip, kind="state")
    for archive_path in (full_zip, state_zip):
        with zipfile.ZipFile(archive_path) as zf:
            assert not any("diagnostics" in name for name in zf.namelist())

    # remove_files_not_in_backup must also never delete diagnostics.
    diagnostics.record(root, app1, "navigation.application")
    remove_files_not_in_backup(root, full_zip)
    assert (root / ".student-workspace" / "diagnostics" / app1 / "events.json").is_file()

    # Backdate app1's draft and events by 8 days, turn diagnostics OFF, then trigger startup prune!
    eight_days_ago = (datetime.now(UTC) - timedelta(days=8)).isoformat()
    old_draft_path = root / old_draft_ref
    old_doc = json.loads(old_draft_path.read_text(encoding="utf-8"))
    old_doc["created_at"] = eight_days_ago
    old_draft_path.write_text(json.dumps(old_doc), encoding="utf-8")

    ev_path = root / ".student-workspace" / "diagnostics" / app1 / "events.json"
    ev_doc = json.loads(ev_path.read_text(encoding="utf-8"))
    for ev in ev_doc["events"]:
        ev["ts"] = eight_days_ago
    ev_path.write_text(json.dumps(ev_doc), encoding="utf-8")

    _post(session, "/api/workspace/diagnostics", {"enabled": False})
    prepare_launch(root)  # Runs startup pruning even when turned off!
    assert not old_draft_path.exists()
    assert not ev_path.exists()
    assert (root / new_draft_ref).is_file()

    # Cap eviction: oldest artifact evicted first.
    _enable(session)
    d_old = diagnostics.preserve_superseded_draft(root, app1, "document", {"text": "A" * 4000})
    d_mid = diagnostics.preserve_superseded_draft(root, app1, "document", {"text": "B" * 4000})
    assert d_old and d_mid
    p_old, p_mid = root / d_old, root / d_mid
    for p, ts in ((p_old, "2026-12-10T00:00:00+00:00"), (p_mid, "2026-12-14T00:00:00+00:00")):
        obj = json.loads(p.read_text(encoding="utf-8"))
        obj["created_at"] = ts
        p.write_text(json.dumps(obj), encoding="utf-8")
    diagnostics.prune(root, now=datetime(2026, 12, 14, 12, 0, tzinfo=UTC), max_bytes=6000)
    assert not p_old.exists()
    assert p_mid.exists() or (root / new_draft_ref).exists()

    # Symlink / unrelated file protection during clear_all.
    outside_target = tmp_path / "do-not-delete.txt"
    outside_target.write_text("keep me", encoding="utf-8")
    unrelated_diag = root / ".student-workspace" / "diagnostics" / "unrelated-note.txt"
    unrelated_diag.write_text("not owned", encoding="utf-8")
    symlink_path = root / ".student-workspace" / "diagnostics" / app1 / "drafts" / "evil-link.json"
    symlink_path.parent.mkdir(parents=True, exist_ok=True)
    symlink_created = False
    try:
        os.symlink(outside_target, symlink_path)
        symlink_created = True
    except OSError:
        pass

    # Forget app2 removes app2 diagnostics but keeps app1 & normal files.
    _post(session, f"/api/applications/{app2}/forget", {"confirm": "FORGET"})
    assert not (root / ".student-workspace" / "diagnostics" / app2).exists()
    assert (root / ".student-workspace" / "diagnostics" / app1).exists()

    # Clear deletes only owned diagnostics; outside target, unrelated file, app1 record, and AI run stay.
    _post(session, "/api/workspace/diagnostics/clear")
    assert outside_target.read_text(encoding="utf-8") == "keep me"
    assert unrelated_diag.read_text(encoding="utf-8") == "not owned"
    if symlink_created:
        assert symlink_path.is_symlink()
    assert applications.find_application(root, app1)["title"] == "App One"
    assert (
        root / ".student-workspace" / "student-workspace" / "ai-runs" / f"{run.data['id']}.json"
    ).is_file()


def test_failure_isolation_and_path_escape_rejection(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    session = _client(root)
    _enable(session)

    # Diagnostics internal failure must never break application workflows.
    def boom(*_args, **_kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(diagnostics, "_append_event", boom)
    monkeypatch.setattr(diagnostics, "on_forget", lambda *_a, **_k: None)

    app_id = _post(
        session, "/api/applications", {"title": "Resilient App", "link": "https://r.example/apply"}
    )["application_id"]
    _post(session, f"/api/applications/{app_id}/status", {"status": "submitted"})
    submissions.record_submission(root, app_id, note="Manual send")
    _post(session, f"/api/applications/{app_id}/forget", {"confirm": "FORGET"})

    # Path escape attempts rejected cleanly.
    with pytest.raises(WorkspaceStateError):
        diagnostics.build_markdown_report(root, "../escape")
    resp = session.get("/api/applications/not_an_app_id/diagnostics/report")
    assert resp.status_code == 400


def test_end_to_end_workflow_with_browser_mismatch_and_submission(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = _client(root)
    _enable(session)
    url = "https://portal.example/apply"
    app_id = _post(session, "/api/applications", {"title": "Portal Role", "link": url})["application_id"]
    drafting.snapshot(root, app_id, url, scanned=lambda: (_sample_fields(url), False))
    view = drafting.read(root, app_id)

    fake_answers = _FakeProvider(
        [
            _message_output(
                {
                    "answers": [{"id": "fld-why", "text": "Strong test coverage."}],
                    "warnings": [],
                }
            )
        ]
    )
    run = Run(root, "application-answers", "chatgpt", "gpt-6.2-sol")
    drafting.draft(fake_answers, run, app_id, view["hash"])
    view2 = drafting.read(root, app_id)
    drafting.edit(root, app_id, view2["hash"], {"fld-why": "Edited answer"}, [])
    view3 = drafting.read(root, app_id)
    drafting.confirm(root, app_id, view3["hash"])

    # Simulate browser fill with missed/unsupported controls and mismatch, then manual record.
    diagnostics.record(
        root,
        app_id,
        "browser.start",
        outcome="ok",
        duration_ms=420,
        meta={
            "browser": "msedge",
            "state": "handoff",
            "binding": view3["hash"],
            "filled_count": 1,
            "missed_count": 2,
            "missed_by_kind": {"custom": 1, "email": 1},
            "unsupported_count": 1,
            "unsupported_by_kind": {"custom": 1},
            "mismatch_count": 1,
            "mismatch_kinds": {"value_mismatch": 1},
            "reload_passes": 1,
        },
    )
    _post(session, f"/api/applications/{app_id}/drafting/record", {"binding": view3["hash"], "sent": True})

    report = session.get(f"/api/applications/{app_id}/diagnostics/report").json()["markdown"]
    assert "application.start" in report
    assert "form.scan" in report
    assert "answers.draft" in report
    assert "answers.edit" in report
    assert "package.confirm" in report
    assert "browser.start" in report
    assert "missed_count=`2`" in report
    assert "unsupported_by_kind={custom:1}" in report
    assert "submission.record" in report
    assert "Edited answer" not in report
    assert "Strong test coverage." not in report


def test_real_browser_fill_mismatch_recheck_and_junction_safety(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from conftest import mock_form
    from student_workspace import form_browser, greenhouse

    html = b"""<!doctype html>
    <body>
    <form action="/receipt" method="post">
      <label>First name <input id="first" name="first" required></label>
      <label>City <input role="combobox" aria-controls="cities" name="city" id="city" required></label>
      <div role="listbox" id="cities" hidden><div role="option">Springfield</div></div>
      <button type="submit">Submit application</button>
    </form>
    </body>"""

    session = _client(root)
    _enable(session)
    monkeypatch.setattr(greenhouse, "posting", lambda _url: ("mock", "123"))
    monkeypatch.setattr(greenhouse, "seed", lambda _url, _rows: None)

    def launch(playwright, path):
        profile = form_browser.profile_for(path)
        context = form_browser.open_profile(
            playwright,
            profile,
            channel="chrome",
            headless=True,
            service_workers="block",
            accept_downloads=False,
            viewport={"width": 1000, "height": 800},
        )
        return context, "chrome"

    monkeypatch.setattr(form_browser, "launch", launch)

    with mock_form(html) as site:
        url = site.url + "/apply"
        app_id = _post(session, "/api/applications", {"title": "Browser App", "link": url})["application_id"]
        base = f"/api/applications/{app_id}/drafting"
        scan = _post(session, base + "/scan", {"url": url})
        fields = {row["name"]: row["id"] for row in scan["package"]["fields"]}
        edited = _post(
            session,
            base + "/edit",
            {
                "binding": scan["hash"],
                "answers": {fields["first"]: "Sample Student", fields["city"]: "Springfield"},
                "files": [],
            },
        )
        confirmed = _post(session, base + "/confirm", {"binding": edited["hash"]})
        # Start browser WITHOUT AI helper selection -> combobox `city` is unsupported/missed -> handoff!
        started = _post(session, base + "/browser/start", {"binding": confirmed["hash"]})
        assert started["state"] == "handoff"
        # Poll status twice -> must NOT create polling noise events.
        assert session.get(base + "/browser").status_code == 200
        assert session.get(base + "/browser").status_code == 200
        _post(session, base + "/browser/close")

    report = session.get(f"/api/applications/{app_id}/diagnostics/report").json()["markdown"]
    assert "browser.start" in report
    assert "unsupported_count=`1`" in report
    assert "mismatch_count=`1`" in report
    assert "browser.close" in report
    assert "browser.status" not in report
    assert "Sample Student" not in report

    # Windows junction protection: a junction inside diagnostics pointing outside must never delete target.
    if sys.platform == "win32":
        target_dir = tmp_path / "external_dir"
        target_dir.mkdir()
        keep_file = target_dir / "precious.txt"
        keep_file.write_text("keep", encoding="utf-8")
        junction = root / ".student-workspace" / "diagnostics" / app_id / "drafts" / "junc"
        junction.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(junction), str(target_dir)],
            check=True,
            capture_output=True,
        )
        _post(session, "/api/workspace/diagnostics/clear")
        assert keep_file.read_text(encoding="utf-8") == "keep"


def test_exclusive_random_temp_writes_and_abandoned_temp_cleanup(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = _client(root)
    _enable(session)
    app_id = _post(session, "/api/applications", {"title": "Temp Hardening App"})["application_id"]
    app_dir = root / ".student-workspace" / "diagnostics" / app_id
    app_dir.mkdir(parents=True, exist_ok=True)

    # Preexisting predictable .tmp hardlink/file must NEVER be truncated or overwritten by diagnostic writes.
    victim = tmp_path / "victim.txt"
    victim.write_text("DO_NOT_TRUNCATE", encoding="utf-8")
    predictable_tmp = app_dir / "events.json.tmp"
    try:
        os.link(victim, predictable_tmp)
    except OSError:
        predictable_tmp.write_text("DO_NOT_TRUNCATE", encoding="utf-8")
    ws_predictable_tmp = root / ".student-workspace" / "workspace.json.tmp"
    ws_predictable_tmp.write_text("KEEP_SETTINGS_TMP", encoding="utf-8")

    _enable(session)
    diagnostics.record(root, app_id, "navigation.application")
    assert victim.read_text(encoding="utf-8") == "DO_NOT_TRUNCATE"
    assert ws_predictable_tmp.read_text(encoding="utf-8") == "KEEP_SETTINGS_TMP"

    # Simulated os.replace failure must clean up its exclusive random temp file.
    def fail_replace(_src: Path, _dst: Path) -> None:
        raise OSError("simulated replace failure")

    monkeypatch.setattr(diagnostics.os, "replace", fail_replace)
    diagnostics.record(root, app_id, "navigation.prepare")
    assert not list(app_dir.glob(".diag-*.tmp"))
    monkeypatch.undo()

    # Abandoned .diag-*.tmp files are counted in status, expired on retention, evicted on cap,
    # and cleaned by forget/clear, while unrelated files (including unrelated .tmp) are kept.
    unrelated_tmp = app_dir / "unrelated.tmp"
    unrelated_tmp.write_text("keep unrelated tmp", encoding="utf-8")
    unrelated = [
        app_dir / ".diag-notes.tmp",
        app_dir / "ai" / "notes.json",
        app_dir / "drafts" / "notes.json",
    ]
    for path in unrelated:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("keep", encoding="utf-8")
        os.utime(path, (1_600_000_000, 1_600_000_000))

    abandoned_old = app_dir / "drafts" / ".diag-deadbeef12345678.tmp"
    abandoned_old.parent.mkdir(parents=True, exist_ok=True)
    abandoned_old.write_bytes(b"X" * 2048)
    old_ts = (datetime.now(UTC) - timedelta(days=9)).timestamp()
    os.utime(abandoned_old, (old_ts, old_ts))

    abandoned_new = app_dir / "ai" / ".diag-cafebabe12345678.tmp"
    abandoned_new.parent.mkdir(parents=True, exist_ok=True)
    abandoned_new.write_bytes(b"Y" * 4096)

    st = diagnostics.status(root)
    assert st["total_bytes"] >= 4096

    diagnostics.prune(root, max_bytes=1024)
    assert not abandoned_old.exists()
    assert not abandoned_new.exists()
    assert unrelated_tmp.read_text(encoding="utf-8") == "keep unrelated tmp"

    # Also verify clear_all and on_forget remove abandoned diagnostic temps without touching unrelated files.
    abandoned_for_clear = app_dir / ".diag-1122334455667788.tmp"
    abandoned_for_clear.write_bytes(b"Z" * 512)
    diagnostics.clear_all(root)
    assert not abandoned_for_clear.exists()
    assert unrelated_tmp.read_text(encoding="utf-8") == "keep unrelated tmp"
    assert all(path.read_text(encoding="utf-8") == "keep" for path in unrelated)


def test_url_origin_only_malformed_ports_and_draft_allowlisting(root: Path) -> None:
    session = _client(root)
    _enable(session)
    invite_url = "https://user:pass@jobs.example:8443/invite/secret_invite_token_999?access=abc#frag"
    app_id = _post(session, "/api/applications", {"title": "Token URL Role", "link": invite_url})[
        "application_id"
    ]

    assert diagnostics.sanitize_url(invite_url) == "https://jobs.example:8443"
    assert diagnostics.sanitize_url("https://jobs.example:99999/invite/tok") is None
    assert diagnostics.sanitize_url("https://jobs.example:badport/invite/tok") is None

    # Embedded URLs in text (including malformed ports and credentials) are reduced to origin-only or <url>.
    diagnostics.record_ai_interaction(
        root,
        app_id,
        action="ai.document_draft",
        run_id="airun_bbbb1111cccc2222",
        task="application_document",
        model="gpt-6.2-sol",
        source="chatgpt",
        student_instruction=(
            "Check https://alice:pw@portal.example/invite/super_secret_path_tok?k=1#sec "
            "and ignore https://broken.example:99999/secret_port_tok. Keep FPGA focus."
        ),
        output_summary={
            "char_count": 120,
            "raw_answers": {"q1": "MUST_BE_DROPPED"},
            "secret_key": "MUST_BE_DROPPED",
        },
        failure_hint="Failed on https://bad.example:notaport/invite/hidden_tok",
    )

    # Superseded document and tailored-resume drafts allowlist expected structure and drop arbitrary keys.
    doc_ref = diagnostics.preserve_superseded_draft(
        root,
        app_id,
        "document",
        {
            "title": "Cover Letter",
            "text": "Draft referencing https://portal.example/invite/secret_doc_tok",
            "origin": "ai",
            "answers": {"fld-why": "RAW_FORM_ANSWER_MUST_DROP"},
            "arbitrary_extra": "DROP_ME",
        },
    )
    assert doc_ref is not None
    doc_saved = json.loads((root / doc_ref).read_text(encoding="utf-8"))
    assert doc_saved["draft"]["title"] == "Cover Letter"
    assert "https://portal.example" in doc_saved["draft"]["text"]
    assert "secret_doc_tok" not in doc_saved["draft"]["text"]
    assert "answers" not in doc_saved["draft"]
    assert "arbitrary_extra" not in doc_saved["draft"]

    tailor_ref = diagnostics.preserve_superseded_draft(
        root,
        app_id,
        "tailored-resume",
        {
            "starting_point": "ver_1",
            "template": "jake",
            "plan": {
                "sections": [
                    {
                        "id": "sec1",
                        "kind": "project",
                        "title": "Projects",
                        "evil_section_key": "DROP_ME",
                        "entries": [
                            {
                                "id": "ent1",
                                "kind": "project",
                                "fields": {"title": "Rig", "evil_field": "DROP_ME"},
                                "bullets": [
                                    {
                                        "id": "b1",
                                        "text": "Built test rig.",
                                        "evidence": ["ev1"],
                                        "addresses": [],
                                        "evil_bullet": "DROP_ME",
                                    }
                                ],
                            }
                        ],
                    }
                ],
                "highlights": ["Strong testing"],
                "evil_plan_key": "DROP_ME",
            },
            "checks": {"pages": 1, "errors": [], "warnings": [], "coverage": {"covered": 2}},
            "evil_top_level": {"raw_answers": "RAW_TAILOR_SECRET"},
        },
    )
    assert tailor_ref is not None
    tailor_text = (root / tailor_ref).read_text(encoding="utf-8")
    assert "Built test rig." in tailor_text
    assert "DROP_ME" not in tailor_text
    assert "RAW_TAILOR_SECRET" not in tailor_text

    report = session.get(f"/api/applications/{app_id}/diagnostics/report").json()["markdown"]
    all_text = (
        report
        + "\n"
        + "\n".join(
            p.read_text(encoding="utf-8")
            for p in (root / ".student-workspace" / "diagnostics" / app_id).rglob("*.json")
        )
    )
    for forbidden in (
        "secret_invite_token_999",
        "super_secret_path_tok",
        "secret_port_tok",
        "hidden_tok",
        "secret_doc_tok",
        "user:pass",
        "alice:pw",
        "RAW_FORM_ANSWER_MUST_DROP",
        "MUST_BE_DROPPED",
    ):
        assert forbidden not in all_text, f"Leaked {forbidden}"
    assert "https://jobs.example:8443" in report
    assert "https://portal.example" in all_text
    assert "Keep FPGA focus." in all_text


def test_cross_application_chat_isolation_and_scoped_actions(root: Path) -> None:
    session = _client(root)
    _enable(session)
    app_a = _post(session, "/api/applications", {"title": "App Alpha"})["application_id"]
    app_b = _post(session, "/api/applications", {"title": "App Beta"})["application_id"]

    # While UI is focused on App A, a general chat asks about App B and calls set_next_action on App B.
    def fake_chat(_provider, run, _prompt, _focus, task_kind=None):
        run.application(app_b, {"next_action": {"text": "Follow up with Beta", "date": None}}, "low")
        run.put_file(
            f"{applications.find_application(root, app_b)['path']}/drafts/beta-note.md",
            None,
            b"# Beta private output\n",
        )
        return "Updated Beta."

    with (
        patch(
            "student_workspace.agent.provider.Provider.status",
            return_value={"chatgpt": True, "api_key": False},
        ),
        patch("student_workspace.agent.runner.chat", side_effect=fake_chat),
    ):
        _post(
            session,
            "/api/ai/runs",
            {
                "source": "chatgpt",
                "model": "gpt-6.2-sol",
                "kind": "chat",
                "prompt": f"Secret instruction exclusively for {app_b} Beta role.",
                "focus": {"focus": f"/applications/{app_a}", "application": app_a},
            },
        )

    # App A must have NO chat event, NO App B ID, NO App B path/output, NO Beta instruction!
    r_a = session.get(f"/api/applications/{app_a}/diagnostics/report").json()
    md_a = r_a["markdown"]
    assert app_b not in md_a
    assert "beta-note.md" not in md_a
    assert "Secret instruction exclusively" not in md_a
    assert "ai.assistant_run" not in md_a
    a_events_path = root / ".student-workspace" / "diagnostics" / app_a / "events.json"
    if a_events_path.exists():
        assert "Secret instruction" not in a_events_path.read_text(encoding="utf-8")

    # App B gets ONLY the validated scoped action (ai.application_proposal), without the unscoped chat prompt.
    r_b = session.get(f"/api/applications/{app_b}/diagnostics/report").json()
    assert "ai.application_proposal" in r_b["markdown"]
    assert "Secret instruction exclusively" not in r_b["markdown"]

    # Scoped Draft document instructions ARE still preserved for App A.
    fake_doc = _FakeProvider([_message_output({"title": "Cover Letter", "text": "Alpha cover letter."})])
    run_doc = Run(root, "application-document", "chatgpt", "gpt-6.2-sol")
    application_drafts.generate(fake_doc, run_doc, app_a, "Highlight Alpha embedded telemetry.")
    md_a_after = session.get(f"/api/applications/{app_a}/diagnostics/report").json()["markdown"]
    assert "Highlight Alpha embedded telemetry." in md_a_after


def test_disable_and_forget_races_with_writers(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    session = _client(root)
    _enable(session)
    app_id = _post(session, "/api/applications", {"title": "Race App"})["application_id"]
    app_dir = root / ".student-workspace" / "diagnostics" / app_id
    events_path = app_dir / "events.json"
    before_events = json.loads(events_path.read_text(encoding="utf-8"))["events"]

    # 1) Disable happens after writer passed fast is_enabled() check, before acquiring writer lock:
    # writer must recheck enabled under lock and write nothing.
    orig_lock = diagnostics.workspace_lock
    disabling_triggered = False

    def disable_before_lock(ws_root: Path, name: str, **kwargs):
        nonlocal disabling_triggered
        if name == diagnostics._LOCK_NAME and not disabling_triggered:
            disabling_triggered = True
            monkeypatch.setattr(diagnostics, "workspace_lock", orig_lock)
            diagnostics.set_enabled(ws_root, False)
        return orig_lock(ws_root, name, **kwargs)

    monkeypatch.setattr(diagnostics, "workspace_lock", disable_before_lock)
    diagnostics.record(root, app_id, "navigation.application")
    after_events = json.loads(events_path.read_text(encoding="utf-8"))["events"]
    assert after_events == before_events

    diagnostics.set_enabled(root, True)
    disabling_triggered = False
    monkeypatch.setattr(diagnostics, "workspace_lock", disable_before_lock)
    assert diagnostics.preserve_superseded_draft(root, app_id, "document", {"text": "late"}) is None
    assert not (app_dir / "drafts").exists()

    # 2) Forget happens after writer passed fast checks, before acquiring writer lock:
    # writer must recheck application existence under lock and NEVER recreate diagnostics/<app_id>/.
    diagnostics.set_enabled(root, True)
    forget_triggered = False

    def forget_before_lock(ws_root: Path, name: str, **kwargs):
        nonlocal forget_triggered
        if name == diagnostics._LOCK_NAME and not forget_triggered:
            forget_triggered = True
            monkeypatch.setattr(diagnostics, "workspace_lock", orig_lock)
            applications.forget_application(ws_root, app_id)
        return orig_lock(ws_root, name, **kwargs)

    monkeypatch.setattr(diagnostics, "workspace_lock", forget_before_lock)
    diagnostics.record(root, app_id, "application.status")
    assert not app_dir.exists()

    forget_triggered = False
    monkeypatch.setattr(diagnostics, "workspace_lock", forget_before_lock)
    assert diagnostics.preserve_superseded_draft(root, app_id, "document", {"text": "late draft"}) is None
    assert not app_dir.exists()

    forget_triggered = False
    monkeypatch.setattr(diagnostics, "workspace_lock", forget_before_lock)
    diagnostics.record_ai_interaction(
        root,
        app_id,
        action="ai.document_draft",
        run_id="airun_1234567890abcdef",
        task="application_document",
        model="gpt-6.2-sol",
        source="chatgpt",
    )
    assert not app_dir.exists()


def test_failure_isolation_malformed_url_and_browser_future_resolution(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from student_workspace import application_browser

    session = _client(root)
    app_id = _post(session, "/api/applications", {"title": "Isolation App"})["application_id"]

    # When disabled, classify_error skips Sanitizer completely and never raises.
    monkeypatch.setattr(
        diagnostics, "Sanitizer", lambda _r: (_ for _ in ()).throw(AssertionError("should skip"))
    )
    cat, loc, hint = diagnostics.classify_error(
        root,
        WorkspaceStateError("https://bad.example:99999/secret"),
        fallback_location="student_workspace/drafting.py:snapshot",
    )
    assert (cat, loc, hint) == ("unexpected_error", "student_workspace/drafting.py:snapshot", None)
    monkeypatch.undo()

    # When enabled, classify_error and normal workflows survive malformed URL ports and broken Sanitizer.
    _enable(session)
    with patch.object(diagnostics, "Sanitizer", side_effect=RuntimeError("sanitizer crash")):
        cat2, loc2, hint2 = diagnostics.classify_error(
            root,
            WorkspaceStateError("Bad link https://portal.example:99999/invite/tok"),
            fallback_location="student_workspace/drafting.py:snapshot",
        )
        assert cat2 == "unexpected_error"
        assert hint2 is None

    # Original WorkspaceStateError is preserved when drafting.snapshot fails with malformed port URL.
    with pytest.raises(WorkspaceStateError, match="Confirm the application's full saved URL"):
        drafting.snapshot(root, app_id, "https://portal.example:99999/apply", scanned=lambda: ([], False))

    # ApplicationBrowser command future MUST resolve (never hang) even if diagnostics raises on error/success.
    class FakePlaywright:
        def __enter__(self):
            return object()

        def __exit__(self, *_a):
            return False

    monkeypatch.setattr(application_browser, "sync_playwright", lambda: FakePlaywright())
    monkeypatch.setattr(
        diagnostics, "classify_error", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("diag boom"))
    )
    browser = application_browser.ApplicationBrowser(root)
    try:
        # 'open' raises WorkspaceStateError without a saved link; future MUST resolve with it.
        with pytest.raises(WorkspaceStateError, match="Save the application's full form URL first"):
            browser.call("open", app_id)
    finally:
        browser.shutdown()


def test_long_report_truncation_keeps_newest_complete_events(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = _client(root)
    _enable(session)
    app_id = _post(session, "/api/applications", {"title": "Long Session App"})["application_id"]

    # Record 30 events across two sessions, then clamp REPORT_CHAR_LIMIT so earlier events must be omitted.
    for idx in range(15):
        diagnostics.record(
            root,
            app_id,
            "answers.edit",
            duration_ms=10 + idx,
            meta={"package_hash": f"{idx:012x}", "edited_answer_count": idx},
        )
    diagnostics.begin_session(root)
    for idx in range(15, 29):
        diagnostics.record(
            root,
            app_id,
            "browser.recheck",
            duration_ms=20 + idx,
            meta={"binding": f"{idx:012x}", "mismatch_count": 1},
        )
    diagnostics.record(
        root,
        app_id,
        "submission.record",
        outcome="error",
        duration_ms=99,
        meta={"submission_id": "sub_latest_999", "failure_category": "validation_error"},
    )

    monkeypatch.setattr(diagnostics, "REPORT_CHAR_LIMIT", 2600)
    report = diagnostics.build_markdown_report(root, app_id)
    md = report["markdown"]
    assert len(md) <= 2600
    assert report["event_count"] == 31
    assert "_Note: omitted " in md
    assert "earlier event(s)" in md
    # Newest failure/submission event MUST remain complete at the end, and kept events stay chronological.
    assert "submission.record" in md
    assert "sub_latest_999" in md
    assert md.rstrip().endswith("submission_id=`sub_latest_999`")
    last_recheck_pos = md.rfind("browser.recheck")
    submission_pos = md.rfind("submission.record")
    assert 0 <= last_recheck_pos < submission_pos

    # Single large session exceeding REPORT_CHAR_LIMIT also keeps newest complete events, not oldest!
    app_single = _post(session, "/api/applications", {"title": "Single Large Session"})["application_id"]
    for idx in range(30):
        diagnostics.record(
            root,
            app_single,
            "answers.edit",
            duration_ms=idx,
            meta={"package_hash": f"{idx:012x}", "edited_answer_count": idx},
        )
    diagnostics.record(
        root,
        app_single,
        "submission.record",
        outcome="error",
        duration_ms=77,
        meta={"submission_id": "sub_single_last", "failure_category": "validation_error"},
    )
    single_report = diagnostics.build_markdown_report(root, app_single)
    single_md = single_report["markdown"]
    assert len(single_md) <= 2600
    assert "_Note: omitted " in single_md
    assert "sub_single_last" in single_md
    assert single_md.rstrip().endswith("submission_id=`sub_single_last`")
    assert "edited_answer_count=`0`" not in single_md
