"""The app's application routes, and the routes tools add: same checks, isolated failures."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient

from student_workspace import applications as records
from student_workspace.studio.store import Studio
from student_workspace.web import app as app_module
from student_workspace.web import tool_routes
from student_workspace.web.security import CSRF_HEADER, SESSION_START_PATH
from student_workspace.workspace import initialize_workspace

PORT = 8767
TOKEN = "test-token-not-secret"
BASE = f"http://127.0.0.1:{PORT}"
WRITE = {"origin": BASE, CSRF_HEADER: "1"}


@pytest.fixture
def root(tmp_path: Path) -> Path:
    path = tmp_path / "Student Workspace"
    initialize_workspace(path)
    return path


def client(root: Path, *, signed_in: bool = True) -> TestClient:
    session = TestClient(
        app_module.create_app(root, TOKEN, port=PORT), base_url=BASE, raise_server_exceptions=False
    )
    if signed_in:
        session.get(f"{SESSION_START_PATH}?token={TOKEN}", follow_redirects=False)
    return session


def post(session: TestClient, path: str, body: object = None, status: int = 200) -> dict:
    response = session.post(path, json=body or {}, headers=WRITE)
    assert response.status_code == status, response.text
    return response.json()


# ---------- applications ----------


def test_an_application_through_the_app(root: Path) -> None:
    session = client(root)
    made = post(session, "/api/applications", {"title": "Example Lab"})
    identifier = made["application_id"]
    assert made["status"] == "in-progress" and made["requests"] == []
    changed = post(
        session,
        f"/api/applications/{identifier}/status",
        {"status": "interview", "interview_on": "2027-02-03"},
    )
    assert changed["interview_on"] == "2027-02-03"
    changed = post(
        session,
        f"/api/applications/{identifier}/details",
        {"deadline": {"date": "2027-01-15"}, "next_action": {"text": "Practice"}},
    )
    assert changed["effective_deadline"]["source"] == "student"
    # Only what was sent changes; null clears.
    changed = post(session, f"/api/applications/{identifier}/details", {"next_action": None})
    assert changed["next_action"] is None and changed["deadline"]["date"] == "2027-01-15"
    changed = post(
        session,
        f"/api/applications/{identifier}/requests",
        {"artifact_type": "essay", "request_text": "Draft the essay"},
    )
    assert changed["requests"][0]["links"] == [{"kind": "application", "id": identifier}]
    listing = session.get("/api/applications").json()
    assert [item["title"] for item in listing["applications"]] == ["Example Lab"]
    assert post(session, f"/api/applications/{identifier}/archive", {"archived": True})["archived"] is True
    assert post(session, "/api/applications/app_0000000000000000/status", {"status": "offered"}, 400)


def test_i_already_applied_sets_the_status_and_its_date(root: Path) -> None:
    session = client(root)
    made = post(session, "/api/applications", {"title": "Example", "applied_on": "2026-11-30"})
    assert made["status"] == "submitted" and made["history"][0]["on"] == "2026-11-30"


def test_late_resume_import_cannot_replace_a_newer_link(root: Path) -> None:
    session = client(root)
    identifier = post(session, "/api/applications", {"title": "Example"})["application_id"]
    path = f"/api/applications/{identifier}"
    with Studio(root) as studio:
        older, newer = [
            studio.create_resume(name, header={"name": "Alex", "contact": []})[1]
            for name in ("Older", "Newer")
        ]
    post(session, path + "/resume", {"version_id": newer, "expected_version_id": None})
    post(session, path + "/resume", {"version_id": older, "expected_version_id": None}, 400)
    assert session.get(path).json()["resume"]["version_id"] == newer
    post(session, path + "/resume", {"version_id": None})
    post(session, path + "/resume", {"version_id": older, "expected_version_id": newer}, 400)
    assert session.get(path).json()["resume"] is None


def test_resume_link_and_posting_based_checks(root: Path) -> None:
    session = client(root)
    identifier = post(session, "/api/applications", {"title": "Example"})["application_id"]
    made = post(
        session, "/api/studio/resumes", {"resume_name": "Hardware", "name": "Alex Rivera", "contact": []}
    )
    linked = post(session, f"/api/applications/{identifier}/resume", {"version_id": made["id"]})
    assert linked["resume"]["label"] == f"Hardware · {made['name']}" and not linked["resume"]["deleted"]
    version = session.get(f"/api/studio/versions/{made['id']}").json()
    assert version["used_by"][0]["title"] == "Example"
    assert session.get("/api/studio/resumes").json()[0]["versions"][0]["used_by"][0]["title"] == "Example"
    post(session, f"/api/applications/{identifier}/posting", {"text": "Use Verilog. Verilog daily."})
    checks = f"/api/studio/versions/{made['id']}/checks"
    assert session.get(checks).json()["keywords"]["terms"] == []
    terms = session.get(f"{checks}?application={identifier}").json()["keywords"]["terms"]
    assert "Verilog" in {row["term"] for row in terms}
    post(session, f"/api/studio/versions/{made['id']}/new-version")
    post(session, f"/api/studio/versions/{made['id']}/delete", {}, 400)
    post(session, f"/api/studio/versions/{made['id']}/delete", {"confirmed": True})
    assert session.get(f"/api/applications/{identifier}").json()["resume"]["deleted"] is True


def test_forget_needs_the_typed_word_and_keeps_the_resume(root: Path) -> None:
    session = client(root)
    identifier = post(session, "/api/applications", {"title": "Example"})["application_id"]
    with Studio(root) as studio:
        version = studio.create_resume("Hardware", header={"name": "Alex", "contact": []})[1]
    post(session, f"/api/applications/{identifier}/resume", {"version_id": version})
    plan = session.get(f"/api/applications/{identifier}/forget").json()
    assert plan["folder"] == "applications/example" and plan["resume_kept"].startswith("Hardware")
    post(session, f"/api/applications/{identifier}/forget", {"confirm": "forget"}, 400)
    post(session, f"/api/applications/{identifier}/forget", {"confirm": "FORGET"})
    assert session.get("/api/applications").json()["applications"] == []
    with Studio(root) as studio:
        assert studio.version(version)["resume_name"] == "Hardware"


def test_damaged_and_duplicate_records_are_listed(root: Path) -> None:
    made = records.start_application(root, title="Lab")
    for name, content in (
        ("copy", (root / made["path"] / "application.json").read_bytes()),
        ("bad", b"{"),
    ):
        folder = root / "applications" / name
        folder.mkdir()
        (folder / "application.json").write_bytes(content)
    session = client(root)
    listing = session.get("/api/applications").json()
    assert [row["path"] for row in listing["problems"]] == ["applications/bad"]
    assert sorted(listing["duplicates"][0]["paths"]) == ["applications/copy", "applications/lab"]
    post(session, "/api/applications/keep-duplicate", {"path": "applications/lab"})
    assert session.get("/api/applications").json()["duplicates"] == []


def test_applications_list_batches_studio_and_reuses_scan(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with Studio(root) as studio:
        _r1, live_ver = studio.create_resume("Live Resume", header={"name": "Student"})
        deleted_ver = studio.new_version(live_ver)
        studio.delete_version(deleted_ver)

    app_live = records.start_application(root, title="Live App")
    app_deleted = records.start_application(root, title="Deleted App")
    app_plain = records.start_application(root, title="Plain App")
    records.link_resume(root, app_live["application_id"], live_ver, "Stale Label")
    records.link_resume(root, app_deleted["application_id"], deleted_ver, "Old Resume · Kept")
    (root / "applications" / "loose-dir").mkdir()

    counts = {"list_applications": 0, "studio_enter": 0}
    orig_list = records.list_applications
    orig_enter = Studio.__enter__

    def count_list(*args: object, **kwargs: object) -> dict:
        counts["list_applications"] += 1
        return orig_list(*args, **kwargs)  # type: ignore[arg-type]

    def count_enter(self: Studio) -> Studio:
        counts["studio_enter"] += 1
        return orig_enter(self)

    monkeypatch.setattr(records, "list_applications", count_list)
    monkeypatch.setattr(Studio, "__enter__", count_enter)

    session = client(root)
    response = session.get("/api/applications")
    assert response.status_code == 200
    data = response.json()

    assert counts == {"list_applications": 1, "studio_enter": 1}
    assert data["folders"] == ["applications/loose-dir"]
    by_id = {item["application_id"]: item for item in data["applications"]}
    assert by_id[app_live["application_id"]]["resume"]["deleted"] is False
    assert by_id[app_live["application_id"]]["resume"]["label"].startswith("Live Resume")
    assert by_id[app_deleted["application_id"]]["resume"]["deleted"] is True
    assert by_id[app_deleted["application_id"]]["resume"]["label"] == "Old Resume · Kept"
    assert by_id[app_plain["application_id"]]["resume"] is None


def test_application_detail_avoids_full_scan_and_checks_duplicates(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = records.start_application(root, title="Target")
    for idx in range(4):
        records.start_application(root, title=f"Other {idx}")

    counts = {"list_applications": 0, "validate": 0}
    orig_list = records.list_applications
    orig_validate = records._validate

    def count_list(*args: object, **kwargs: object) -> dict:
        counts["list_applications"] += 1
        return orig_list(*args, **kwargs)  # type: ignore[arg-type]

    def count_validate(document: object) -> dict:
        counts["validate"] += 1
        return orig_validate(document)

    monkeypatch.setattr(records, "list_applications", count_list)
    monkeypatch.setattr(records, "_validate", count_validate)

    session = client(root)
    detail = session.get(f"/api/applications/{target['application_id']}")
    assert detail.status_code == 200
    assert detail.json()["application_id"] == target["application_id"]
    assert counts == {"list_applications": 0, "validate": 1}

    copy_dir = root / "applications" / "target-copy"
    copy_dir.mkdir()
    copied = (root / target["path"] / "application.json").read_text(encoding="utf-8")
    identifier = target["application_id"]
    escaped = copied.replace(f'"{identifier}"', r'"\u0061' + identifier[1:] + '"')
    (copy_dir / "application.json").write_text(escaped, encoding="utf-8")
    dup = session.get(f"/api/applications/{target['application_id']}")
    assert dup.status_code == 400
    assert "share the ID" in dup.json()["detail"]


# ---------- tool routes ----------


def register(root: Path, *names: str) -> None:
    path = root / ".student-workspace/workspace.json"
    metadata = json.loads(path.read_text(encoding="utf-8"))
    metadata["tools"] = [
        {"name": name, "version": "0", "path": f"tools/{name}", "options": []} for name in names
    ]
    path.write_text(json.dumps(metadata), encoding="utf-8")


def tool(**changes: object) -> SimpleNamespace:
    def router(_root: Path) -> APIRouter:
        api = APIRouter()

        @api.get("/ping")
        def ping() -> dict[str, str]:
            return {"answer": "pong"}

        @api.post("/write")
        def write() -> dict[str, str]:
            return {"answer": "written"}

        @api.get("/crash")
        def crash() -> None:
            raise RuntimeError("synthetic crash")

        return api

    return SimpleNamespace(**{"INTERFACE_VERSION": 1, "router": router, **changes})


def install(monkeypatch: pytest.MonkeyPatch, **modules: object) -> None:
    def load(module: object) -> object:
        if isinstance(module, Exception):
            raise module
        return module

    points = [
        SimpleNamespace(name=name.replace("_", "-"), load=lambda module=module: load(module))
        for name, module in modules.items()
    ]
    monkeypatch.setattr(tool_routes, "_entry_points", lambda: points)


def test_tool_routes_pass_the_same_request_checks(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    register(root, "opportunity-discovery")
    install(monkeypatch, opportunity_discovery=tool())
    base = "/api/tools/opportunity-discovery"
    assert client(root, signed_in=False).get(f"{base}/ping").status_code == 401
    session = client(root)
    assert session.get(f"{base}/ping").json() == {"answer": "pong"}
    assert session.get(f"{base}/ping", headers={"host": "evil.example"}).status_code == 400
    assert session.post(f"{base}/write").status_code == 403
    assert session.post(f"{base}/write", headers={"origin": BASE}).status_code == 403
    assert (
        session.post(f"{base}/write", headers={**WRITE, "origin": "http://evil.example"}).status_code == 403
    )
    assert session.post(f"{base}/write", headers=WRITE).json() == {"answer": "written"}
    assert session.get(f"{base}/missing").status_code == 404


@pytest.mark.parametrize(
    "broken",
    [
        ImportError("no module named synthetic"),
        tool(INTERFACE_VERSION=2),
        tool(router=lambda _root: {"not": "a router"}),
        tool(router=lambda _root: 1 / 0),
        SimpleNamespace(INTERFACE_VERSION=1),
    ],
)
def test_a_broken_tool_shows_its_error_in_its_own_section(
    root: Path, monkeypatch: pytest.MonkeyPatch, broken: object
) -> None:
    register(root, "opportunity-discovery")
    install(monkeypatch, opportunity_discovery=broken)
    session = client(root)
    sections = {row["id"]: row["error"] for row in session.get("/api/sections").json()}
    assert sections["opportunities"] and sections["applications"] is None
    assert session.get("/api/tools/opportunity-discovery/ping").status_code == 404
    assert post(session, "/api/applications", {"title": "Still works"})["status"] == "in-progress"


def test_a_tool_route_that_crashes_stops_nothing_else(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    register(root, "opportunity-discovery")
    install(monkeypatch, opportunity_discovery=tool())
    session = client(root)
    assert session.get("/api/tools/opportunity-discovery/crash").status_code == 500
    assert session.get("/api/applications").status_code == 200


def test_only_registered_tools_are_asked(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    install(monkeypatch, opportunity_discovery=RuntimeError("must not load"))
    session = client(root)
    assert "opportunities" not in {row["id"] for row in session.get("/api/sections").json()}
    assert session.get("/api/tools/opportunity-discovery/ping").status_code == 404


def test_an_older_tool_without_routes_says_so(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    register(root, "opportunity-discovery")
    install(monkeypatch)
    sections = {row["id"]: row["error"] for row in client(root).get("/api/sections").json()}
    assert "run Setup again" in sections["opportunities"]


def test_home_reads_recent_resumes_without_initializing_or_rewriting_studio(root: Path) -> None:
    session = client(root)
    before = {path.relative_to(root) for path in root.rglob("*")}
    assert session.get("/api/studio/resumes/recent").json() == []
    assert {path.relative_to(root) for path in root.rglob("*")} == before

    with Studio(root) as studio:
        shown, version = studio.create_resume("Synthetic résumé", header={"name": "Synthetic Student"})
        hidden, _ = studio.create_resume("Archived résumé", header={"name": "Synthetic Student"})
        studio.set_archived(hidden, True)
    before_content = {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()}
    assert session.get("/api/studio/resumes/recent").json() == [
        {"id": shown, "name": "Synthetic résumé", "version_id": version}
    ]
    assert {
        path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()
    } == before_content


def test_start_application_from_valid_role_link_without_title_or_folder(root: Path) -> None:
    session = client(root)
    made = post(session, "/api/applications", {"link": "https://synthetic.example/jobs/firmware-intern"})
    assert made["title"] == "firmware intern (synthetic.example)"
    assert made["link"] == "https://synthetic.example/jobs/firmware-intern"
    assert made["path"] == "applications/firmware-intern-synthetic-example"
