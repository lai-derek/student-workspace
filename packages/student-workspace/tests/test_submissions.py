"""Submissions and the application page: what was sent is copied, hashed and never changed."""

from __future__ import annotations

import io
import json
import os
import sqlite3
import subprocess
from pathlib import Path

import jsonschema
import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter

from student_workspace import application_files, submissions
from student_workspace import applications as records
from student_workspace.agent_requests import create_request
from student_workspace.applications import ApplicationError
from student_workspace.cli import main as cli_main
from student_workspace.recovery import backup_workspace, restore_workspace_backup
from student_workspace.state import WorkspaceStateError
from student_workspace.studio.store import Studio
from student_workspace.web import app as app_module
from student_workspace.web.security import CSRF_HEADER, SESSION_START_PATH
from student_workspace.workspace import initialize_workspace

PORT = 8767
TOKEN = "test-token-not-secret"
BASE = f"http://127.0.0.1:{PORT}"
WRITE = {"origin": BASE, CSRF_HEADER: "1"}
SCHEMAS = Path(__file__).parent.parent / "schemas"
HEADER = {"name": "Alex Example", "contact": [{"text": "alex@example.com", "url": "mailto:alex@example.com"}]}


@pytest.fixture
def root(tmp_path: Path) -> Path:
    path = tmp_path / "Student Workspace"
    initialize_workspace(path)
    return path


def resume(root: Path) -> tuple[str, str]:
    """A one-entry resume; returns (version id, bullet id)."""
    with Studio(root) as studio:
        _resume_id, version_id = studio.create_resume("Lab", header=HEADER)
        section = studio.add_section(version_id, "Projects", "project")
        entry = studio.create_entry("project", "Synthetic Sensor Rig")
        studio.add_entry_to_section(section, entry)
        bullet = studio.add_bullet(version_id, entry, "Built a sensor rig that logs 40 readings a second.")
        note = studio.add_evidence("Rig notes", "Logged 40 Hz in the lab notebook")
        studio.link_evidence(note, "bullet", bullet)
    return version_id, bullet


def files_of(root: Path, sent: dict) -> dict[str, bytes]:
    folder = root / sent["path"]
    return {path.name: path.read_bytes() for path in folder.iterdir()}


def blank_pdf() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(612, 792)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def test_a_studio_resume_is_frozen_with_its_structure(root: Path) -> None:
    application = records.start_application(root, title="Example Lab")
    version_id, bullet = resume(root)
    sent = submissions.record_submission(
        root, application["application_id"], version_id=version_id, note="Portal"
    )
    assert sent["resume"]["kind"] == "studio" and sent["note"] == "Portal"
    saved = files_of(root, sent)
    assert saved["resume.pdf"].startswith(b"%PDF")
    structure = json.loads(saved["resume-structure.json"])
    item = structure["sections"][0]["entries"][0]["bullets"][0]
    assert (
        item["id"] == bullet
        and item["text"].startswith("Built a sensor rig")
        and len(item["evidence_ids"]) == 1
    )
    record = records.find_application(root, application["application_id"])
    assert record["status"] == "submitted" and record["submissions"][0]["folder"] == Path(sent["path"]).name
    for name, document in (
        ("submission", json.loads(saved["submission.json"])),
        (
            "application",
            json.loads((root / application["path"] / "application.json").read_text(encoding="utf-8")),
        ),
    ):
        schema = json.loads((SCHEMAS / f"{name}.schema.json").read_text(encoding="utf-8"))
        jsonschema.Draft202012Validator(schema).validate(document)

    # Editing the resume afterward changes neither the copy nor its structure.
    with Studio(root) as studio:
        studio.edit_bullet(version_id, bullet, "Rebuilt the rig.")
    assert files_of(root, sent) == saved
    listed = submissions.list_submissions(root, record)
    assert listed[0]["problems"] == [] and listed[0]["resume"]["version_id"] == version_id


def test_status_without_files_and_later_records(root: Path) -> None:
    application = records.start_application(root, title="Example Lab")
    identifier = application["application_id"]
    first = submissions.record_submission(root, identifier, on="2026-11-02")
    assert first["files"] == [] and first["submitted_on"] == "2026-11-02"
    shown = records.find_application(root, identifier)
    assert (
        application_files.suggested_next_action(shown, [], submissions.list_submissions(root, shown))
        == "Wait for a reply"
    )
    assert application_files.suggested_next_action(shown, [], []) == "Add a copy of what you sent"
    records.set_status(root, identifier, "interview", interview_on="2026-12-10")
    (root / application["path"] / "answers.md").write_text("My answer.", encoding="utf-8")
    second = submissions.record_submission(
        root, identifier, files=[f"{application['path']}/answers.md"], corrects=first["submission_id"]
    )
    record = records.find_application(root, identifier)
    assert record["status"] == "interview"  # a later record never moves the status back
    assert second["corrects"] == first["submission_id"]
    # Changing the status never removes a submission.
    records.set_status(root, identifier, "rejected")
    assert len(submissions.list_submissions(root, records.find_application(root, identifier))) == 2


def test_files_from_requests_and_pasted_answers(root: Path) -> None:
    application = records.start_application(root, title="Example Lab")
    identifier = application["application_id"]
    made = create_request(
        root,
        records.application_target(application),
        "essay",
        "Draft",
        links=records.application_links(application),
    )
    draft = root / made["request_path"] / "drafts" / "essay.md"
    draft.write_text("Essay text.", encoding="utf-8")
    (root / application["path"] / "essay.md").write_text("Folder essay.", encoding="utf-8")
    choices = {row["path"] for row in submissions.choices(root, identifier)}
    assert f"{made['request_path']}/drafts/essay.md" in choices
    sent = submissions.record_submission(
        root,
        identifier,
        files=[f"{application['path']}/essay.md", f"{made['request_path']}/drafts/essay.md"],
        answers=[{"prompt": "Why us?", "text": "Because."}, {"prompt": "Blank", "text": "  "}],
    )
    saved = files_of(root, sent)
    assert saved["essay.md"] == b"Folder essay." and saved["essay-2.md"] == b"Essay text."
    assert saved["answers.md"].decode("utf-8") == "## Why us?\n\nBecause.\n"
    assert [row["from"] for row in sent["files"]][:2] == [
        f"{application['path']}/essay.md",
        f"{made['request_path']}/drafts/essay.md",
    ]
    with pytest.raises(ApplicationError, match="not one of this application's files"):
        submissions.record_submission(root, identifier, files=["knowledge/PROFILE.md"])
    with pytest.raises(ApplicationError, match="not one of this application's files"):
        submissions.record_submission(root, identifier, files=[f"{sent['path']}/essay.md"])


def test_a_resume_made_elsewhere_keeps_its_corrected_lines(root: Path) -> None:
    application = records.start_application(root, title="Example Lab")
    identifier = application["application_id"]
    scanned = root / application["path"] / "scan.pdf"
    scanned.write_bytes(blank_pdf())
    with pytest.raises(ApplicationError, match="may be scanned"):
        submissions.extracted_lines(root, identifier, f"{application['path']}/scan.pdf")
    (root / application["path"] / "broken.pdf").write_bytes(b"%PDF-1.7 not really")
    with pytest.raises(ApplicationError, match="can't be read as a PDF"):
        submissions.extracted_lines(root, identifier, f"{application['path']}/broken.pdf")
    path = f"{application['path']}/scan.pdf"
    sent = submissions.record_submission(
        root, identifier, files=[path], resume_file=path, resume_lines=["Alex Example", "Built a rig", ""]
    )
    structure = json.loads(files_of(root, sent)["resume-structure.json"])
    assert structure == {
        "schema_version": "1.0",
        "kind": "text",
        "file": "scan.pdf",
        "lines": ["Alex Example", "Built a rig"],
        "corrected": True,
    }
    with pytest.raises(ApplicationError, match="one of the files sent"):
        submissions.record_submission(root, identifier, resume_file=path)


def test_changed_missing_and_interrupted_records_are_reported(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    application = records.start_application(root, title="Example Lab")
    identifier = application["application_id"]
    (root / application["path"] / "letter.txt").write_text("Dear lab", encoding="utf-8")
    sent = submissions.record_submission(root, identifier, files=[f"{application['path']}/letter.txt"])
    (root / sent["path"] / "letter.txt").write_text("Changed", encoding="utf-8")
    problems = submissions.list_submissions(root, records.find_application(root, identifier))[0]["problems"]
    assert problems == ["letter.txt changed after it was recorded"]

    # An interrupted copy leaves nothing and doesn't touch the record.
    before = (root / application["path"] / "application.json").read_bytes()

    def fail(*_args: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(submissions.os, "replace", fail)
    with pytest.raises(OSError, match="disk full"):
        submissions.record_submission(root, identifier, files=[f"{application['path']}/letter.txt"])
    monkeypatch.undo()
    assert (root / application["path"] / "application.json").read_bytes() == before
    assert sorted(path.name for path in (root / application["path"] / "submissions").iterdir()) == [
        Path(sent["path"]).name
    ]

    # A folder renamed into place before the record was updated is shown as interrupted.
    leftover = root / application["path"] / "submissions" / "2026-11-03-sub_0123456789ab"
    leftover.mkdir()
    (leftover / "submission.json").write_text(
        json.dumps({"submission_id": "sub_0123456789ab", "files": []}), encoding="utf-8"
    )
    rows = submissions.list_submissions(root, records.find_application(root, identifier))
    assert "interrupted" in next(row for row in rows if row["folder"] == leftover.name)["problems"][0]
    (root / sent["path"] / "letter.txt").unlink()
    import shutil

    shutil.rmtree(root / sent["path"])
    rows = submissions.list_submissions(root, records.find_application(root, identifier))
    assert rows[-1]["problems"] == ["the folder is missing"]


def test_backups_keep_submitted_files_byte_for_byte(root: Path, tmp_path: Path) -> None:
    application = records.start_application(root, title="Example Lab")
    identifier = application["application_id"]
    database = root / application["path"] / "results.sqlite"
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE t (x)")
        connection.execute("INSERT INTO t VALUES (1)")
    connection.close()
    version_id, _bullet = resume(root)
    sent = submissions.record_submission(
        root, identifier, version_id=version_id, files=[f"{application['path']}/results.sqlite"]
    )
    saved = files_of(root, sent)
    archive = tmp_path / "backup.zip"
    backup_workspace(root, archive, kind="full")
    for path in (root / sent["path"]).iterdir():
        path.write_bytes(b"damaged")
    restore_workspace_backup(root, archive, pre_restore_path=tmp_path / "before.zip")
    assert files_of(root, sent) == saved
    assert submissions.list_submissions(root, records.find_application(root, identifier))[0]["problems"] == []


@pytest.mark.skipif(os.name != "nt", reason="native Windows junction test")
def test_a_junctioned_submissions_folder_is_refused(root: Path, tmp_path: Path) -> None:
    application = records.start_application(root, title="Example Lab")
    outside = tmp_path / "outside"
    outside.mkdir()
    link = root / application["path"] / "submissions"
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)], check=True, capture_output=True)
    with pytest.raises(WorkspaceStateError):
        submissions.record_submission(root, application["application_id"])
    assert list(outside.iterdir()) == []
    link.rmdir()


def test_application_files_and_preview(root: Path) -> None:
    application = records.start_application(root, title="Example Lab")
    identifier = application["application_id"]
    folder = root / application["path"]
    (folder / "notes.md").write_text("# Notes", encoding="utf-8")
    (folder / "form.docx").write_bytes(b"PK")
    (folder / ".hidden.md").write_text("x", encoding="utf-8")
    (folder / "letter.pdf").write_bytes(blank_pdf())
    submissions.record_submission(root, identifier, files=[f"{application['path']}/notes.md"])
    rows = {row["path"]: row["kind"] for row in application_files.list_files(root, application)}
    assert rows == {
        f"{application['path']}/notes.md": "markdown",
        f"{application['path']}/form.docx": "word",
        f"{application['path']}/letter.pdf": "pdf",
    }
    assert application_files.preview(root, identifier, f"{application['path']}/notes.md")["text"] == "# Notes"
    assert application_files.preview(root, identifier, f"{application['path']}/letter.pdf")[
        "bytes"
    ].startswith(b"%PDF")
    with pytest.raises(ApplicationError, match="Open folder"):
        application_files.preview(root, identifier, f"{application['path']}/form.docx")
    with pytest.raises(ApplicationError):
        application_files.preview(root, identifier, f"{application['path']}/application.json")


def test_suggested_next_action_follows_the_facts(root: Path) -> None:
    application = records.start_application(root, title="Example Lab")
    suggest = application_files.suggested_next_action
    assert suggest(application, [], []) == "Paste the posting"
    application = records.set_posting(root, application["application_id"], "A synthetic posting. " * 20)
    assert suggest(application, [], []) == "Choose a resume"
    application = {**application, "resume": {"version_id": "ver_x", "label": "Lab"}}
    assert suggest(application, [], []) == "Record submission"
    waiting = {"path": "requests/req_x", "response_status": "awaiting-response", "target": {}}
    assert suggest(application, [waiting], []).startswith("Give HANDOFF.md")
    drafted = {"path": "requests/req_y", "response_status": "drafted", "target": {"kind": "studio-section"}}
    assert suggest(application, [drafted], []) == "Review agent wording"
    assert suggest(application, [drafted], [], reviewed={"requests/req_y"}) == "Record submission"
    assert suggest({**application, "archived": True}, [], []).startswith("Nothing")


# ---------- through the app and the command line ----------


def client(root: Path) -> TestClient:
    session = TestClient(
        app_module.create_app(root, TOKEN, port=PORT), base_url=BASE, raise_server_exceptions=False
    )
    session.get(f"{SESSION_START_PATH}?token={TOKEN}", follow_redirects=False)
    return session


def test_the_application_page_through_the_app(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    session = client(root)
    made = session.post("/api/applications", json={"title": "Example Lab"}, headers=WRITE).json()
    identifier, path = made["application_id"], made["path"]
    assert (
        made["files"] == [] and made["submissions"] == [] and made["suggested_action"] == "Paste the posting"
    )
    (root / path / "essay.md").write_text("An essay.", encoding="utf-8")
    shown = session.get(f"/api/applications/{identifier}/preview", params={"path": f"{path}/essay.md"})
    assert shown.json() == {"kind": "markdown", "path": f"{path}/essay.md", "text": "An essay."}
    assert (
        session.get(f"/api/applications/{identifier}/preview", params={"path": "WORKSPACE.md"}).status_code
        == 400
    )
    version_id, _bullet = resume(root)
    body = {
        "version_id": version_id,
        "files": [f"{path}/essay.md"],
        "answers": [{"prompt": "Q", "text": "A"}],
    }
    assert session.post(f"/api/applications/{identifier}/submissions", json=body).status_code == 403
    page = session.post(f"/api/applications/{identifier}/submissions", json=body, headers=WRITE).json()
    assert page["status"] == "submitted" and page["suggested_action"] == "Wait for a reply"
    record = page["submissions"][0]
    assert [row["name"] for row in record["files"]] == [
        "resume.pdf",
        "resume-structure.json",
        "essay.md",
        "answers.md",
    ]
    download = session.get(f"/api/applications/{identifier}/submissions/{record['folder']}/essay.md")
    assert download.content == b"An essay." and download.headers["content-disposition"] == "attachment"
    assert download.headers["content-type"] == "application/octet-stream"
    for name in ("..%2Fapplication.json", ".hidden", "missing.md"):
        assert session.get(
            f"/api/applications/{identifier}/submissions/{record['folder']}/{name}"
        ).status_code in (400, 404)
    opened: list[object] = []
    monkeypatch.setattr(application_files.os, "startfile", opened.append, raising=False)
    monkeypatch.setattr(application_files.sys, "platform", "win32")
    assert session.post(f"/api/applications/{identifier}/open-folder", headers=WRITE).json() == {
        "opened": path
    }
    assert opened == [root / path]


def test_submissions_from_the_command_line(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    application = records.start_application(root, title="Example Lab")
    identifier = application["application_id"]
    (root / application["path"] / "letter.txt").write_text("Dear lab", encoding="utf-8")
    workspace = str(root)
    assert cli_main(["application", "submit", workspace, identifier, "--student-said", " "]) == 1
    capsys.readouterr()
    assert (
        cli_main(
            [
                "application",
                "submit",
                workspace,
                identifier,
                "--student-said",
                "I sent the letter",
                "--file",
                f"{application['path']}/letter.txt",
            ]
        )
        == 0
    )
    assert "recorded" in capsys.readouterr().out
    assert cli_main(["--json", "application", "submissions", workspace, identifier]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert rows[0]["note"] == "Reported by an agent. The student said: I sent the letter"
    (root / rows[0]["path"] / "letter.txt").write_text("changed", encoding="utf-8")
    assert cli_main(["application", "submissions", workspace, identifier]) == 1
