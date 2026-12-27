"""Files the app saves in Downloads."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from student_workspace import downloads
from student_workspace.web.app import create_app
from student_workspace.web.security import CSRF_HEADER, SESSION_START_PATH
from student_workspace.workspace import initialize_workspace

BASE = "http://127.0.0.1:8767"
WRITE = {"origin": BASE, CSRF_HEADER: "1"}


@pytest.fixture
def saved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "Downloads"
    monkeypatch.setattr(downloads, "folder", lambda: path)
    return path


@pytest.fixture
def session(tmp_path: Path) -> TestClient:
    initialize_workspace(tmp_path / "Workspace")
    client = TestClient(create_app(tmp_path / "Workspace", "test-token", port=8767), base_url=BASE)
    client.get(f"{SESSION_START_PATH}?token=test-token", follow_redirects=False)
    return client


def test_a_download_never_replaces_a_file(session: TestClient, saved: Path) -> None:
    names = [
        session.post(
            "/api/downloads", params={"name": "Lab: Résumé.pdf"}, content=body, headers=WRITE
        ).json()["name"]
        for body in (b"first", b"second")
    ]
    assert names == ["Lab- Résumé.pdf", "Lab- Résumé (1).pdf"]
    assert [(saved / name).read_bytes() for name in names] == [b"first", b"second"]


@pytest.mark.parametrize("name", ["../../escape.pdf", "C:\\escape.pdf", "..", ""])
def test_a_download_stays_in_the_folder(saved: Path, name: str) -> None:
    made = downloads.save(name, b"x")
    assert [path.name for path in saved.iterdir()] == [made]


def test_show_opens_only_a_file_in_downloads(
    session: TestClient, saved: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[object] = []
    monkeypatch.setattr(subprocess, "Popen", lambda command, **_: opened.append(command))
    name = downloads.save("Lab.pdf", b"x")
    assert session.post("/api/downloads/show", params={"name": name}, headers=WRITE).status_code == 200
    gone = session.post("/api/downloads/show", params={"name": "other.pdf"}, headers=WRITE)
    assert gone.status_code == 400 and "no longer in Downloads" in gone.json()["detail"]
    assert len(opened) == 1


def test_only_the_app_may_save(session: TestClient, saved: Path) -> None:
    refused = session.post("/api/downloads", params={"name": "a.pdf"}, content=b"x")
    assert refused.status_code == 403 and not saved.exists()
