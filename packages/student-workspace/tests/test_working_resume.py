"""Automatic tailoring applies its rewrites to a working version, with View changes and Undo (F3)."""

from __future__ import annotations

import io

import pytest
from pypdf import PdfReader

import test_ai_foundation as foundation
from student_workspace import drafting
from student_workspace.agent.provider import OpenAI
from student_workspace.state import WorkspaceStateError
from student_workspace.studio import export, tailoring
from student_workspace.studio.store import Studio
from test_ai_foundation import API_KEY, MODEL, client, message, post

root = foundation.root
wire = foundation.wire

ORIGINAL = [f"Measured sensor channel {n} at the bench." for n in range(1, 10)]
REWRITTEN = [f"Calibrated sensor channel {n} against a bench reference." for n in range(1, 10)]


@pytest.fixture
def keyed(monkeypatch):
    status = {"chatgpt": False, "chatgpt_signed_in": False, "api_key": True, "pending": False}
    monkeypatch.setattr(OpenAI, "status", lambda self: dict(status))
    monkeypatch.setattr(OpenAI, "credential", lambda self, source, rejected=None: API_KEY)


@pytest.fixture
def applied(root, wire, keyed):
    """A tailoring run whose nine rewrites were applied to a new working version."""
    api = client(root)
    app = post(api, "/api/applications", {"title": "Synthetic bench role"})
    with Studio(root) as studio:
        _resume, base = studio.create_resume("Lab", header={"name": "Sample Applicant", "contact": []})
        section = studio.add_section(base, "Projects", "project")
        entry = studio.create_entry("project", "Synthetic Sensor Rig")
        studio.add_entry_to_section(section, entry)
        bullets = [studio.add_bullet(base, entry, text) for text in ORIGINAL]
        studio.set_pinned(base, True)
        original = studio.version(base)
    plan = {
        "sections": [
            {
                "id": section,
                "entries": [
                    {
                        "id": entry,
                        "bullets": [
                            {"id": bullet, "text": text, "evidence": [], "addresses": []}
                            for bullet, text in zip(bullets, REWRITTEN, strict=True)
                        ],
                    }
                ],
            }
        ],
        "questions": [],
    }
    wire.output.extend([message(plan), message({"findings": []}), message({"findings": []})])
    endpoint = f"/api/applications/{app['application_id']}/drafting/tailoring"
    result = post(api, endpoint, {**MODEL, "starting_point": base})
    assert result["proposal"]["checks"]["errors"] == []
    saved = tailoring.save_for_review(root, app["application_id"], result["binding"], apply_wording=True)
    return api, app["application_id"], base, original, saved, bullets


def texts(root, version_id):
    with Studio(root) as studio:
        return [
            bullet["text"]
            for section in studio.version(version_id)["sections"]
            for entry in section["entries"]
            for bullet in entry["bullets"]
        ]


def test_rewrites_go_straight_into_an_independent_working_version(root, applied):
    api, app_id, base, original, saved, _bullets = applied
    assert saved["wording_reviews"] == []
    assert [row["status"] for row in saved["applied"]] == ["applied"] * 9
    assert texts(root, saved["version"]) == REWRITTEN
    with Studio(root) as studio:
        assert studio.version(base) == original  # the base résumé is untouched
        pdf = export.build(studio, saved["version"], "pdf")
    assert "Calibrated sensor channel 9" in PdfReader(io.BytesIO(pdf)).pages[0].extract_text()
    shown = api.get(f"/api/applications/{app_id}/drafting/tailoring/changes").json()
    assert len(shown["changes"]) == 9 and shown["version"] == saved["version"]
    # Saving again returns the same version; nothing is applied twice.
    again = tailoring.save_for_review(
        root, app_id, tailoring._binding(tailoring.read(root, app_id)["proposal"]), apply_wording=True
    )
    assert again["version"] == saved["version"] and texts(root, saved["version"]) == REWRITTEN


def test_undoing_the_run_keeps_a_later_manual_edit(root, applied):
    api, app_id, _base, _original, saved, bullets = applied
    with Studio(root) as studio:
        studio.edit_bullet(saved["version"], bullets[4], "Wrote this one myself.")
    result = post(api, f"/api/applications/{app_id}/drafting/tailoring/undo", {})
    assert len(result["undone"]) == 8 and len(result["skipped"]) == 1
    expected = [*ORIGINAL[:4], "Wrote this one myself.", *ORIGINAL[5:]]
    assert texts(root, saved["version"]) == expected
    # A repeated Undo finds nothing left and changes nothing.
    assert tailoring.undo_applied(root, app_id)["undone"] == []
    assert texts(root, saved["version"]) == expected


def test_undo_one_change(root, applied):
    _api, app_id, _base, _original, saved, _bullets = applied
    first = saved["applied"][0]["id"]
    result = tailoring.undo_applied(root, app_id, [first])
    assert result["undone"] == [first]
    assert texts(root, saved["version"]) == [ORIGINAL[0], *REWRITTEN[1:]]


def test_a_failed_pdf_rebuild_is_reported_not_hidden(root, applied, monkeypatch):
    _api, app_id, _base, _original, saved, _bullets = applied
    designated = {"path": "applications/x/resume.pdf", "version_id": saved["version"]}
    monkeypatch.setattr(drafting, "read", lambda _root, _id: {"package": {"resume": designated}})

    def broken(*_args, **_kwargs):
        raise WorkspaceStateError("Typst stopped")

    monkeypatch.setattr(drafting, "attach_resume", broken)
    result = tailoring.undo_applied(root, app_id)
    assert result["pdf"]["status"] == "stale" and "Rebuild it before confirming" in result["pdf"]["message"]
    # The text change was still undone and can be retried safely: a second undo finds nothing.
    assert texts(root, saved["version"]) == ORIGINAL
    calls = []
    monkeypatch.setattr(drafting, "attach_resume", lambda *a, **k: calls.append(a))
    assert tailoring._refresh_attachment(root, app_id, saved["version"]) == {"status": "rebuilt"}
    assert len(calls) == 1


def test_a_tailored_version_is_named_for_the_employer_and_role(root, monkeypatch):
    record = {"title": "Data Intern", "opportunity_id": "opp_1"}
    monkeypatch.setattr(tailoring.applications, "find_application", lambda *_args: record)
    monkeypatch.setattr(
        tailoring.context, "opportunity_facts", lambda *_args: {"items": {"opp_1": {"organization": "Acme"}}}
    )
    assert tailoring._purpose(root, "app_1") == "Acme – Data Intern"
    record["title"] = "Acme Data Intern"
    assert tailoring._purpose(root, "app_1") == "Acme Data Intern"
    record["opportunity_id"] = None
    assert tailoring._purpose(root, "app_1") == "Acme Data Intern"
