"""The name an employer sees on a document made in the app."""

from __future__ import annotations

from student_workspace import application_drafts
from student_workspace.studio import export
from student_workspace.studio.store import Studio
from student_workspace.workspace import initialize_workspace


def test_a_pdf_is_named_after_its_document_and_never_replaces_another(tmp_path):
    title = "Example Co Engineering Intern — Cover Letter Draft"
    first = application_drafts._publish_pdf(tmp_path, title, b"one")
    second = application_drafts._publish_pdf(tmp_path, title, b"two")
    assert first.name == "Example Co Engineering Intern Cover Letter.pdf"
    assert second.name == "Example Co Engineering Intern Cover Letter (2).pdf"
    assert first.read_bytes() == b"one"
    assert application_drafts._publish_pdf(tmp_path, "../..", b"x").name == "Document.pdf"


def test_a_sent_resume_is_named_after_the_student(tmp_path):
    initialize_workspace(tmp_path / "ws")
    with Studio(tmp_path / "ws") as studio:
        _resume, version = studio.create_resume("Drafts", header={"name": "Ada / Example", "contact": []})
        assert export.sent_name(studio, version) == "Ada Example Resume.pdf"
