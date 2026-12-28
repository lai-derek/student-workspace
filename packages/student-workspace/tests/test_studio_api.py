"""Application Studio API: the editing round trips the interface makes."""

from __future__ import annotations

import base64
import io
import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader

from student_workspace.studio.store import Studio
from student_workspace.web.app import create_app
from student_workspace.web.security import CSRF_HEADER, SESSION_START_PATH
from student_workspace.workspace import initialize_workspace

PORT = 8767
TOKEN = "studio-api-test-token"
BASE = f"http://127.0.0.1:{PORT}"
FIXTURES = Path(__file__).parent / "fixtures" / "studio"


class Api:
    """Signed-in client that sends the headers writes need."""

    def __init__(self, root: Path) -> None:
        self.client = TestClient(create_app(root, TOKEN, port=PORT), base_url=BASE)
        assert (
            self.client.get(f"{SESSION_START_PATH}?token={TOKEN}", follow_redirects=False).status_code == 303
        )

    def get(self, path: str) -> object:
        response = self.client.get(f"/api/studio{path}")
        assert response.status_code == 200, response.text
        return response.json()

    def post(self, path: str, body: object = None, *, status: int = 200) -> object:
        response = self.client.post(
            f"/api/studio{path}", json=body or {}, headers={"origin": BASE, CSRF_HEADER: "1"}
        )
        assert response.status_code == status, response.text
        return response.json()


@pytest.fixture
def api(tmp_path: Path) -> tuple[Api, Path]:
    root = tmp_path / "Student Workspace"
    initialize_workspace(root)
    return Api(root), root


def imported(api: Api) -> dict:
    tex = (FIXTURES / "jake-resume.tex").read_text(encoding="utf-8")
    return api.post("/resumes", {"resume_name": "Acme", "name": "", "tex": tex})  # type: ignore[return-value]


def project_bullets(version: dict) -> list[dict]:
    return version["sections"][1]["entries"][0]["bullets"]


def test_create_from_tex_then_list(api) -> None:
    client, _root = api
    version = imported(client)
    assert version["resume_name"] == "Acme" and version["used_by"] == []
    assert [v["name"] for v in version["versions"]] == [version["name"]]
    assert client.get("/resumes")[0]["name"] == "Acme"  # type: ignore[index]


def test_preview_returns_pdf_and_bullet_boxes(api) -> None:
    client, _root = api
    version = imported(client)
    preview = client.get(f"/versions/{version['id']}/preview")
    assert base64.b64decode(preview["pdf_base64"]).startswith(b"%PDF")  # type: ignore[index]
    assert preview["pages"] == 1 and 0 < preview["fill"] < 1  # type: ignore[index]
    assert {b["id"] for b in project_bullets(version)} <= set(preview["boxes"])  # type: ignore[index]


def test_structural_edits_round_trip(api) -> None:
    client, _root = api
    version = imported(client)
    vid = version["id"]
    first, second = project_bullets(version)
    version = client.post(f"/versions/{vid}/move", {"kind": "bullet", "id": second["id"], "position": 0})
    assert [b["id"] for b in project_bullets(version)] == [second["id"], first["id"]]
    version = client.post(f"/versions/{vid}/hide", {"kind": "bullet", "id": first["id"], "hidden": True})
    assert project_bullets(version)[1]["hidden"]
    version = client.post(
        f"/versions/{vid}/bullets/{second['id']}/edit", {"text": "Benchmarked nine models."}
    )
    assert project_bullets(version)[0]["text"] == "Benchmarked nine models."
    version = client.post(f"/versions/{vid}/bullets/{second['id']}/variants", {"text": "Variant wording."})
    variant = project_bullets(version)[0]["variants"][0]
    version = client.post(f"/versions/{vid}/bullets/{second['id']}/variant", {"variant_id": variant["id"]})
    assert project_bullets(version)[0]["text"] == "Variant wording."
    entry = version["sections"][1]["entries"][0]
    version = client.post(f"/versions/{vid}/entries/{entry['id']}/bullets", {"text": "A brand new bullet."})
    assert project_bullets(version)[-1]["text"] == "A brand new bullet."
    version = client.post(f"/versions/{vid}/entries/{entry['id']}", {"dates": "2025 -- 2026"})
    assert version["sections"][1]["entries"][0]["dates"] == "2025 -- 2026"
    version = client.post(f"/versions/{vid}/template", {"template": "modern"})
    version = client.post(f"/versions/{vid}/settings", {"font_size": 10})
    assert version["template"] == "modern" and version["settings"]["font_size"] == 10
    assert client.get(f"/versions/{vid}/preview")["pages"] == 1  # type: ignore[index]


def test_store_errors_are_400_with_the_message(api) -> None:
    client, _root = api
    version = imported(client)
    bullet = project_bullets(version)[0]
    error = client.post(f"/versions/{version['id']}/bullets/{bullet['id']}/edit", {"text": "  "}, status=400)
    assert error == {"detail": "bullet can't be empty"}
    error = client.post(f"/versions/{version['id']}/settings", {"font_size": 30}, status=400)
    assert "font_size" in error["detail"]  # type: ignore[index]


def test_sections_entries_and_new_resume_from_a_version(api) -> None:
    client, _root = api
    version = imported(client)
    vid = version["id"]
    version = client.post(f"/versions/{vid}/sections", {"title": "Experience", "kind": "experience"})
    section = version["sections"][-1]
    version = client.post(
        f"/versions/{vid}/sections/{section['id']}/entries",
        {"kind": "experience", "title": "Research Assistant", "subtitle": "Example Lab", "dates": "2026"},
    )
    assert version["sections"][-1]["entries"][0]["title"] == "Research Assistant"
    first, second = project_bullets(version)
    client.post(f"/versions/{vid}/bullets/{first['id']}/edit", {"text": "Custom wording."})
    client.post(f"/versions/{vid}/bullets/{first['id']}/raw", {"text": "#emph[Custom Typst]"})
    client.post(f"/versions/{vid}/hide", {"kind": "bullet", "id": second["id"], "hidden": True})
    version = client.post(f"/versions/{vid}/move", {"kind": "bullet", "id": second["id"], "position": 0})
    copy = client.post("/resumes", {"resume_name": "Globex", "name": "x", "copy_from": vid})
    assert [s["title"] for s in copy["sections"]] == [s["title"] for s in version["sections"]]  # type: ignore[index]
    assert copy["header"]["name"] == "Alex Rivera"  # type: ignore[index]
    assert project_bullets(copy) == project_bullets(version)  # type: ignore[arg-type]


def test_failed_copy_leaves_destination_available_for_retry(api) -> None:
    client, root = api
    source = imported(client)
    destination = {"resume_name": "Globex", "name": "x"}
    result = client.post("/resumes", {**destination, "copy_from": "missing"}, status=400)
    assert result == {"detail": "version not found"}
    assert [resume["id"] for resume in client.get("/resumes")] == [source["resume_id"]]  # type: ignore[attr-defined]

    # Fail at the last insert, after the destination and its sections have been written.
    with Studio(root) as studio:
        studio.conn.executescript(
            "CREATE TRIGGER fail_copy BEFORE INSERT ON version_bullets "
            "BEGIN SELECT RAISE(ABORT, 'copy interrupted'); END;"
        )
    with pytest.raises(sqlite3.IntegrityError, match="copy interrupted"):
        client.post("/resumes", {**destination, "copy_from": source["id"]})
    assert [resume["id"] for resume in client.get("/resumes")] == [source["resume_id"]]  # type: ignore[attr-defined]

    with Studio(root) as studio:
        studio.conn.execute("DROP TRIGGER fail_copy")
    copied = client.post("/resumes", {**destination, "copy_from": source["id"]})
    assert project_bullets(copied) == project_bullets(source)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        (
            "https://github.com/example-alex/notes",
            "ftp://github.com/example-alex/notes",
            "url must start with",
        ),
        ("Raised ", "x" * 2100, "bullet is longer than 2000 characters"),
    ],
    ids=["link that isn't a web or mail address", "bullet too long"],
)
def test_failed_import_changes_nothing_and_can_be_retried(api, old: str, new: str, message: str) -> None:
    client, _root = api
    imported(client)
    before = client.get("/resumes"), client.get("/library")
    # The education entry comes before the bad item and would update the shared library entry.
    tex = (FIXTURES / "jake-resume.tex").read_text(encoding="utf-8").replace("Los Angeles, CA", "Elsewhere")
    request = {"resume_name": "Globex", "name": ""}

    result = client.post("/resumes", {**request, "tex": tex.replace(old, new)}, status=400)
    assert message in result["detail"]  # type: ignore[index]
    assert (client.get("/resumes"), client.get("/library")) == before

    retried = client.post("/resumes", {**request, "tex": tex})
    assert retried["sections"][0]["entries"][0]["location"] == "Elsewhere"  # type: ignore[index]
    assert len(client.get("/library")) == len(before[1])  # type: ignore[arg-type]


def test_versions_download_and_checks(api) -> None:
    client, root = api
    version = imported(client)
    vid = version["id"]
    newer = client.post(f"/versions/{vid}/new-version")
    assert len(newer["versions"]) == 2  # type: ignore[index]
    before = sorted(path for path in root.rglob("*") if path.is_file() and "cache" not in path.parts)
    pdf = client.client.get(f"/api/studio/versions/{vid}/download/pdf")
    assert pdf.content.startswith(b"%PDF") and pdf.headers["content-type"] == "application/pdf"
    assert "attachment" in pdf.headers["content-disposition"]
    assert "Acme" in pdf.headers["content-disposition"]
    source = client.client.get(f"/api/studio/versions/{vid}/download/typ")
    assert source.headers["content-type"].startswith("text/plain") and b"Alex Rivera" in source.content
    assert client.client.get(f"/api/studio/versions/{vid}/download/exe").status_code == 422
    after = sorted(path for path in root.rglob("*") if path.is_file() and "cache" not in path.parts)
    assert before == after  # nothing is written to the workspace
    checks = client.get(f"/versions/{vid}/checks")
    assert checks["parse"]["result"] == "ok"  # type: ignore[index]
    client.post(
        f"/versions/{vid}/posting",
        {"text": "Interns use Python, Rust and Kubernetes. Rust and Kubernetes daily."},
    )
    terms = {t["term"]: t["covered"] for t in client.get(f"/versions/{vid}/checks")["keywords"]["terms"]}  # type: ignore[index]
    assert terms["Python"] and not terms["Rust"]
    remaining = client.post(f"/versions/{newer['id']}/delete")  # type: ignore[index]
    assert len(remaining["versions"]) == 1  # type: ignore[index]


def test_pin_is_persisted_for_the_selected_version_and_not_copied(api) -> None:
    client, root = api
    original = imported(client)
    vid = original["id"]
    pinned = client.post(f"/versions/{vid}/pin", {"pinned": True})
    assert pinned["pinned"] is True  # type: ignore[index]
    assert pinned["updated_at"] == original["updated_at"]  # type: ignore[index]

    reopened = Api(root)
    newer = reopened.post(f"/versions/{vid}/new-version")
    copy = reopened.post("/resumes", {"resume_name": "Globex", "name": "x", "copy_from": vid})
    assert newer["pinned"] is False and copy["pinned"] is False  # type: ignore[index]
    assert project_bullets(copy)[0]["text"] == project_bullets(original)[0]["text"]  # type: ignore[arg-type]
    flags = {v["id"]: v["pinned"] for r in reopened.get("/resumes") for v in r["versions"]}  # type: ignore[attr-defined]
    assert flags == {vid: True, newer["id"]: False, copy["id"]: False}  # type: ignore[index]

    reopened.post(f"/versions/{vid}/pin", {"pinned": False})
    assert client.get(f"/versions/{vid}")["pinned"] is False  # type: ignore[index]


def test_ask_ai_and_wording_review(api) -> None:
    client, root = api
    version = imported(client)
    vid = version["id"]
    section = version["sections"][1]
    request = client.post(
        f"/versions/{vid}/ask-ai", {"section_id": section["id"], "request": "Tighten these"}
    )
    folder = root / request["request_path"]  # type: ignore[index]
    bullet = project_bullets(version)[0]
    (folder / "drafts" / "variants.json").write_text(
        json.dumps(
            {"schema_version": "1.0", "variants": [{"bullet_id": bullet["id"], "text": "Tighter wording."}]}
        ),
        encoding="utf-8",
    )
    (folder / "response.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "request_id": folder.name,
                "status": "drafted",
                "artifacts": [{"path": "drafts/variants.json", "kind": "draft"}],
                "source_refs": [],
                "notes": "",
                "custom": {},
            }  # fmt: skip
        ),
        encoding="utf-8",
    )
    assert client.get(f"/versions/{vid}/requests")[0]["status"] == "drafted"  # type: ignore[index]
    path = request["request_path"]  # type: ignore[index]
    # removed in 0.4: suggestions are reviewed first
    client.post(f"/versions/{vid}/import-variants", {"request_path": path}, status=405)
    shown = client.get(f"/review?request_path={path}")
    row = shown["rows"][0]  # type: ignore[index]
    assert row["proposed"] == "Tighter wording." and row["no_evidence"]
    assert project_bullets(client.get(f"/versions/{vid}"))[0]["variants"] == []  # type: ignore[arg-type]
    after = client.post("/review", {"request_path": path, "key": row["key"], "choice": "use"})
    assert after["rows"][0]["decision"]["choice"] == "use"  # type: ignore[index]
    assert project_bullets(client.get(f"/versions/{vid}"))[0]["text"] == "Tighter wording."  # type: ignore[arg-type]
    client.post("/review", {"request_path": path, "key": row["key"], "choice": "maybe"}, status=400)


def test_evidence_import_and_links(api) -> None:
    client, root = api
    version = imported(client)
    folder = root / "applications" / "acme"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "evidence-matrix.md").write_text(
        "| Claim | Evidence |\n| --- | --- |\n| Nine models | Benchmark notes |\n", encoding="utf-8"
    )
    ids = client.post("/evidence/import", {"path": "applications/acme/evidence-matrix.md"})["ids"]  # type: ignore[index]
    bullet = project_bullets(version)[1]
    client.post(f"/evidence/{ids[0]}/links", {"kind": "bullet", "target_id": bullet["id"]})
    linked = project_bullets(client.get(f"/versions/{version['id']}"))[1]["evidence"]  # type: ignore[arg-type]
    assert linked[0]["title"] == "Nine models"
    client.post("/evidence/import", {"path": "../outside.md"}, status=400)


def _pdf_text(pdf: bytes) -> str:
    reader = PdfReader(io.BytesIO(pdf))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


def test_shared_entry_edit_invalidates_preview_across_versions(api) -> None:
    client, _root = api
    v1 = client.post("/resumes", {"resume_name": "Acme", "name": "Alex Rivera"})
    v1_id = v1["id"]  # type: ignore[index]
    v1 = client.post(f"/versions/{v1_id}/sections", {"title": "Education", "kind": "education"})
    sec_id = v1["sections"][0]["id"]  # type: ignore[index]
    v1 = client.post(
        f"/versions/{v1_id}/sections/{sec_id}/entries",
        {"kind": "education", "title": "Old College", "subtitle": "B.S. Computer Science", "dates": "2026"},
    )
    entry_id = v1["sections"][0]["entries"][0]["id"]  # type: ignore[index]
    v2 = client.post("/resumes", {"resume_name": "Globex", "name": "Alex Rivera", "copy_from": v1_id})
    v2_id = v2["id"]  # type: ignore[index]

    for vid in (v1_id, v2_id):
        preview = client.get(f"/versions/{vid}/preview")
        text = _pdf_text(base64.b64decode(preview["pdf_base64"]))  # type: ignore[index]
        assert "Old College" in text

    client.post(f"/versions/{v1_id}/entries/{entry_id}", {"title": "New College"})

    for vid in (v1_id, v2_id):
        preview = client.get(f"/versions/{vid}/preview")
        text = _pdf_text(base64.b64decode(preview["pdf_base64"]))  # type: ignore[index]
        assert "New College" in text
        assert "Old College" not in text


def test_render_cache_covers_all_inputs_and_matches_download_and_attachment(api) -> None:
    client, root = api
    v1 = imported(client)
    vid = v1["id"]  # type: ignore[index]
    v2 = client.post("/resumes", {"resume_name": "Globex", "name": "Alex Rivera", "copy_from": vid})
    v2_id = v2["id"]  # type: ignore[index]

    # Warm the cache for both versions before editing.
    client.get(f"/versions/{vid}/preview")
    client.get(f"/versions/{v2_id}/preview")

    edu_entry = v1["sections"][0]["entries"][0]  # type: ignore[index]
    proj_sec = v1["sections"][1]  # type: ignore[index]
    proj_entry = proj_sec["entries"][0]  # type: ignore[index]
    b1, b2 = proj_entry["bullets"]

    # Edit education, dates, header, skills, bullets (local + save-to-library),
    # order, visibility, template, and settings.
    client.post(
        f"/versions/{vid}/entries/{edu_entry['id']}",
        {"title": "Updated Institute", "dates": "Expected May 2029"},
    )
    client.post(
        f"/versions/{vid}/header",
        {
            "name": "Jordan Taylor",
            "contact": [{"text": "jordan@example.edu", "url": "mailto:jordan@example.edu"}],
        },
    )
    client.post(f"/versions/{vid}/skills", [{"label": "Languages", "value": "Python, Typst"}])
    client.post(f"/versions/{vid}/bullets/{b1['id']}/edit", {"text": "Shipped shared library bullet."})
    client.post(f"/versions/{vid}/bullets/{b1['id']}/save-to-library")
    client.post(f"/versions/{vid}/move", {"kind": "bullet", "id": b2["id"], "position": 0})
    client.post(f"/versions/{vid}/hide", {"kind": "bullet", "id": b2["id"], "hidden": True})
    client.post(f"/versions/{vid}/template", {"template": "modern"})
    client.post(f"/versions/{vid}/settings", {"font_size": 11.0, "margin": 0.6})

    preview = client.get(f"/versions/{vid}/preview")
    preview_pdf = base64.b64decode(preview["pdf_base64"])  # type: ignore[index]
    preview_text = _pdf_text(preview_pdf)
    for expected in (
        "Updated Institute",
        "Expected May 2029",
        "Jordan Taylor",
        "Python, Typst",
        "Shipped shared library bullet.",
    ):
        assert expected in preview_text
    assert b2["text"] not in preview_text

    # Shared entry & library bullet edits must also invalidate the other version's cached preview.
    v2_preview_text = _pdf_text(base64.b64decode(client.get(f"/versions/{v2_id}/preview")["pdf_base64"]))  # type: ignore[index]
    assert "Updated Institute" in v2_preview_text
    assert "Shipped shared library bullet." in v2_preview_text

    # Checks must inspect the same updated PDF.
    client.post(f"/versions/{vid}/posting", {"text": "Updated Institute Typst"})
    checks = client.get(f"/versions/{vid}/checks")
    assert checks["parse"]["result"] == "ok"  # type: ignore[index]
    terms = {t["term"]: t["covered"] for t in checks["keywords"]["terms"]}  # type: ignore[index]
    assert terms["Typst"]

    # Download PDF and attached application PDF must match the preview bytes & extracted text.
    download_resp = client.client.get(f"/api/studio/versions/{vid}/download/pdf")
    assert download_resp.status_code == 200
    download_pdf = download_resp.content

    app_resp = client.client.post(
        "/api/applications",
        json={"title": "Acme Internship"},
        headers={"origin": BASE, CSRF_HEADER: "1"},
    )
    assert app_resp.status_code == 200, app_resp.text
    app_id = app_resp.json()["application_id"]
    link_resp = client.client.post(
        f"/api/applications/{app_id}/resume",
        json={"version_id": vid},
        headers={"origin": BASE, CSRF_HEADER: "1"},
    )
    assert link_resp.status_code == 200, link_resp.text
    attach_resp = client.client.post(
        f"/api/applications/{app_id}/drafting/resume-pdf",
        json={"version_id": vid},
        headers={"origin": BASE, CSRF_HEADER: "1"},
    )
    assert attach_resp.status_code == 200, attach_resp.text
    attached_path = root / attach_resp.json()["attached"]
    attached_pdf = attached_path.read_bytes()

    assert preview_pdf == download_pdf == attached_pdf
    assert _pdf_text(preview_pdf) == _pdf_text(download_pdf) == _pdf_text(attached_pdf)


def test_a_blank_resume_starts_with_the_latest_contact_line(api) -> None:
    client, _root = api
    contact = [{"text": "alex@example.edu", "url": "mailto:alex@example.edu"}]
    client.post("/resumes", {"resume_name": "First", "name": "Alex Rivera", "contact": contact})
    client.post("/resumes", {"resume_name": "Empty", "name": "Alex Rivera"})
    blank = client.post("/resumes", {"resume_name": "Second", "name": "Alex Rivera"})
    assert blank["header"]["contact"] == contact


def test_a_resume_is_deleted_whole(api) -> None:
    client, root = api
    version = imported(client)
    other = client.post("/resumes", {"resume_name": "Kept", "name": "x"})
    client.post(f"/versions/{version['id']}/new-version")  # type: ignore[index]
    client.post(f"/resumes/{version['resume_id']}/delete")  # type: ignore[index]
    assert [r["name"] for r in client.get("/resumes")] == ["Kept"]
    with Studio(root) as studio:  # what its lines came from stays for the next résumé
        assert studio.library()
    refused = client.post(f"/versions/{other['id']}/delete", status=400)
    assert "Delete the résumé instead" in refused["detail"]  # type: ignore[index]
