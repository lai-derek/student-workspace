"""Document review: changes, automatic checks and agent comments, without changing the original."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import jsonschema
import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter

from student_workspace import applications as records
from student_workspace import document_review as dr
from student_workspace.applications import ApplicationError
from student_workspace.studio.store import Studio
from student_workspace.web import app as app_module
from student_workspace.web.security import CSRF_HEADER, SESSION_START_PATH
from student_workspace.workspace import initialize_workspace

PORT = 8767
TOKEN = "test-token-not-secret"
BASE = f"http://127.0.0.1:{PORT}"
WRITE = {"origin": BASE, CSRF_HEADER: "1"}
ESSAY = """# Why this lab

I want to join because the lab studies synthetic sensors and I built a rig.

# What you would bring

"""


@pytest.fixture
def lab(tmp_path: Path) -> tuple[Path, dict]:
    root = tmp_path / "Student Workspace"
    initialize_workspace(root)
    application = records.start_application(root, title="Example Lab")
    (root / application["path"] / "essay.md").write_bytes(ESSAY.encode("utf-8"))
    return root, application


def answer(root: Path, request_path: str, comments: list[dict]) -> None:
    schema = json.loads(
        (Path(__file__).parent.parent / "schemas/document-comments.schema.json").read_text("utf-8")
    )
    valid = [row for row in comments if row.get("quote") and row.get("kind") in dr.COMMENT_KINDS]
    jsonschema.Draft202012Validator(schema).validate({"schema_version": "1.0", "comments": valid})
    folder = root / request_path
    (folder / "drafts" / "comments.json").write_text(
        json.dumps({"schema_version": "1.0", "comments": comments}), encoding="utf-8"
    )
    (folder / "response.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "request_id": folder.name,
                "status": "drafted",
                "artifacts": [{"path": "drafts/comments.json", "kind": "draft"}],
                "source_refs": [],
                "notes": "",
                "custom": {},
            }
        ),
        encoding="utf-8",
    )


def test_an_essay_review_accepts_a_suggestion_without_changing_the_original(lab) -> None:
    root, application = lab
    identifier, essay = application["application_id"], f"{application['path']}/essay.md"
    made = dr.request_review(root, identifier, essay, "Is the motivation specific?")
    target = json.loads((root / made["request_path"] / "target.json").read_text(encoding="utf-8"))
    assert target["text"] == ESSAY and target["document"] == essay
    waiting = dr.review(root, identifier, essay)
    assert (
        waiting["request_path"] == made["request_path"]
        and "isn't answered yet" in waiting["comment_problems"][0]
    )
    answer(
        root,
        made["request_path"],
        [
            {
                "quote": "the lab studies synthetic sensors",
                "kind": "generic",
                "comment": "Say which work.",
                "suggestion": "the lab's 2026 drift study matches my rig",
            },
            {
                "quote": "I built a rig",
                "kind": "weak-evidence",
                "comment": "What did it do?",
                "suggestion": "I built a rig that logs 40 readings a second",
            },
            {
                "quote": "a sentence the essay never had",
                "kind": "unclear-claim",
                "comment": "?",
                "suggestion": None,
            },
            {"quote": "I want to join", "kind": "nonsense-kind", "comment": "Fine as is."},
            {"quote": "", "comment": "no quote"},
        ],
    )
    shown = dr.review(root, identifier, essay)
    rows = shown["comments"]
    assert [row["state"] for row in rows] == ["current", "current", "not-found", "current"]
    assert rows[3]["kind"] == "other" and rows[3]["accept"] is None
    assert shown["comment_problems"] == ["comment 5 needs a quote and a comment"]
    assert [row["accept"] for row in rows[:2]] == ["revision", "revision"]

    after = dr.decide(root, identifier, essay, made["request_path"], rows[0]["key"], "accept")
    first = after["revision"]
    assert first == f"{made['request_path']}/revisions/essay-rev1.md"
    assert (root / essay).read_text(encoding="utf-8") == ESSAY  # the original never changes
    assert "drift study" in (root / first).read_text(encoding="utf-8")
    # The next suggestion applies to the latest revision, as a new file.
    assert after["comments"][0]["state"] == "not-found" or after["comments"][0]["accept"] is None
    after = dr.decide(root, identifier, essay, made["request_path"], rows[1]["key"], "accept")
    second = (root / after["revision"]).read_text(encoding="utf-8")
    assert after["revision"].endswith("essay-rev2.md") and "drift study" in second and "40 readings" in second
    assert (root / first).read_text(encoding="utf-8").count("40 readings") == 0
    with pytest.raises(ApplicationError, match="isn't available"):
        dr.decide(root, identifier, essay, made["request_path"], rows[2]["key"], "accept")
    dr.decide(root, identifier, essay, made["request_path"], rows[2]["key"], "dismiss")
    # Revisions are the application's files, so they can be previewed, reviewed and sent.
    assert after["revision"] in {row["ref"] for row in dr.documents(root, identifier)}


def test_a_comment_on_an_edited_passage_is_outdated(lab) -> None:
    root, application = lab
    identifier, essay = application["application_id"], f"{application['path']}/essay.md"
    made = dr.request_review(root, identifier, essay, "Check it")
    answer(
        root,
        made["request_path"],
        [{"quote": "I built a rig", "kind": "other", "comment": "Expand.", "suggestion": "x"}],
    )
    (root / essay).write_text(ESSAY.replace("I built a rig", "I built a logging rig"), encoding="utf-8")
    row = dr.review(root, identifier, essay)["comments"][0]
    assert row["state"] == "outdated" and row["accept"] is None


def test_checks_and_changes(lab) -> None:
    root, application = lab
    identifier, folder = application["application_id"], root / application["path"]
    text = (
        "# Short answer\n\nTODO: finish. See [notes](notes.md) and [site](https://) and [Your Name].\n\n"
        "# Empty\n"
    )
    (folder / "answers.md").write_text(text, encoding="utf-8")
    shown = dr.review(root, identifier, f"{application['path']}/answers.md", words=5)
    codes = [(row["level"], row["code"]) for row in shown["checks"]]
    assert ("error", "limit") in codes and ("error", "missing-answer") in codes
    messages = " ".join(row["message"] for row in shown["checks"])
    assert '"TODO"' in messages and '"[Your Name]"' in messages
    assert "file that doesn't exist: notes.md" in messages and "Malformed link" in messages
    (folder / "notes.md").write_text("notes", encoding="utf-8")
    messages = " ".join(
        row["message"] for row in dr.review(root, identifier, f"{application['path']}/answers.md")["checks"]
    )
    assert "notes.md" not in messages

    clean = dr.review(root, identifier, f"{application['path']}/notes.md", characters=100)
    assert {row["code"] for row in clean["checks"]} == {"length", "limit", "clean"}
    (folder / "essay-v2.md").write_text(
        ESSAY.replace("built a rig", "built a logging rig") + "New line.\n", encoding="utf-8"
    )
    changed = dr.review(
        root, identifier, f"{application['path']}/essay-v2.md", compare_with=f"{application['path']}/essay.md"
    )
    kinds = [row["change"] for row in changed["changes"]["rows"]]
    assert "changed" in kinds and "added" in kinds
    row = next(row for row in changed["changes"]["rows"] if row["change"] == "changed")
    assert {"change": "added", "text": "logging "} in row["words"]


def test_word_pdf_and_scanned_documents(lab) -> None:
    root, application = lab
    identifier, folder = application["application_id"], root / application["path"]
    body = (
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
        "<w:p><w:r><w:t>Dear committee,</w:t></w:r></w:p><w:p><w:r><w:t>I built a rig.</w:t></w:r></w:p>"
        "</w:body></w:document>"
    )
    with zipfile.ZipFile(folder / "letter.docx", "w") as archive:
        archive.writestr("word/document.xml", body)
    letter = f"{application['path']}/letter.docx"
    assert dr.read_document(root, identifier, letter)["text"] == "Dear committee,\nI built a rig."
    made = dr.request_review(root, identifier, letter, "Check")
    answer(
        root,
        made["request_path"],
        [
            {
                "quote": "I built a rig.",
                "kind": "weak-evidence",
                "comment": "More.",
                "suggestion": "I built a rig that logs data.",
            }
        ],
    )
    row = dr.review(root, identifier, letter)["comments"][0]
    assert row["accept"] == "copy" and row["suggestion"] == "I built a rig that logs data."
    dr.decide(root, identifier, letter, made["request_path"], row["key"], "accept")
    assert list((root / made["request_path"] / "revisions").iterdir()) == []

    writer = PdfWriter()
    writer.add_blank_page(612, 792)
    out = io.BytesIO()
    writer.write(out)
    (folder / "scan.pdf").write_bytes(out.getvalue())
    scan = f"{application['path']}/scan.pdf"
    shown = dr.review(root, identifier, scan)
    assert (
        shown["document"]["readable"] is False and "scanned" in shown["unreadable"] and shown["checks"] == []
    )
    with pytest.raises(ApplicationError, match="scanned"):
        dr.request_review(root, identifier, scan, "Check")
    (folder / "data.bin").write_bytes(b"x")
    with pytest.raises(ApplicationError, match="can be reviewed"):
        dr.read_document(root, identifier, f"{application['path']}/data.bin")


def test_a_studio_resume_review(lab) -> None:
    root, application = lab
    identifier = application["application_id"]
    with Studio(root) as studio:
        _resume, version_id = studio.create_resume("Lab", header={"name": "Alex Example", "contact": []})
        section = studio.add_section(version_id, "Projects", "project")
        entry = studio.create_entry("project", "Synthetic Sensor Rig")
        studio.add_entry_to_section(section, entry)
        bullet = studio.add_bullet(version_id, entry, "Built a **sensor rig** that logs readings.")
        older = studio.new_version(version_id)
        studio.edit_bullet(older, bullet, "Built a rig.")
        from student_workspace.studio.usage import use_version

        use_version(studio, identifier, version_id)
    ref = f"studio:{version_id}"
    assert dr.documents(root, identifier)[0]["ref"] == ref
    shown = dr.review(root, identifier, ref, compare_with=f"studio:{older}")
    assert any(row["code"] == "pages" for row in shown["checks"])
    assert any(row["change"] == "changed" for row in shown["changes"]["rows"])
    made = dr.request_review(root, identifier, ref, "Make it concrete")
    answer(
        root,
        made["request_path"],
        [
            {
                "quote": "logs readings",
                "kind": "weak-evidence",
                "comment": "How many?",
                "suggestion": "logs 40 readings a second",
            }
        ],
    )
    row = dr.review(root, identifier, ref)["comments"][0]
    assert row["accept"] == "choose" and row["bullet_id"] == bullet
    assert row["proposed"] == "Built a **sensor rig** that logs 40 readings a second."
    dr.decide(root, identifier, ref, made["request_path"], row["key"], "use")
    with Studio(root) as studio:
        assert (
            studio.version(version_id)["sections"][0]["entries"][0]["bullets"][0]["text"] == row["proposed"]
        )
    dr.decide(root, identifier, ref, made["request_path"], row["key"], "reject")
    with Studio(root) as studio:
        assert studio.version(version_id)["sections"][0]["entries"][0]["bullets"][0]["text"].startswith(
            "Built a **sensor rig** that logs readings"
        )


def test_document_review_through_the_app(lab) -> None:
    root, application = lab
    identifier, essay = application["application_id"], f"{application['path']}/essay.md"
    session = TestClient(
        app_module.create_app(root, TOKEN, port=PORT), base_url=BASE, raise_server_exceptions=False
    )
    session.get(f"{SESSION_START_PATH}?token={TOKEN}", follow_redirects=False)
    assert [row["ref"] for row in session.get(f"/api/applications/{identifier}/documents").json()] == [essay]
    body = {"document": essay, "request_text": "Check it"}
    assert session.post(f"/api/applications/{identifier}/review/request", json=body).status_code == 403
    made = session.post(f"/api/applications/{identifier}/review/request", json=body, headers=WRITE).json()
    answer(
        root,
        made["request_path"],
        [
            {
                "quote": "I built a rig",
                "kind": "other",
                "comment": "More.",
                "suggestion": "I built a logging rig",
            }
        ],
    )
    shown = session.get(
        f"/api/applications/{identifier}/review", params={"document": essay, "words": 100}
    ).json()
    key = shown["comments"][0]["key"]
    choice = {"document": essay, "request_path": made["request_path"], "key": key, "choice": "accept"}
    after = session.post(f"/api/applications/{identifier}/review/choose", json=choice, headers=WRITE).json()
    assert after["revision"].endswith("essay-rev1.md") and (root / essay).read_text(encoding="utf-8") == ESSAY
    page = session.get(f"/api/applications/{identifier}").json()
    assert page["suggested_action"] == "Paste the posting"  # the review was looked at
    bad = session.get(f"/api/applications/{identifier}/review", params={"document": "knowledge/PROFILE.md"})
    assert bad.status_code == 400
