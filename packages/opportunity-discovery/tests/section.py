"""Opportunity Discovery's section of the real app, signed in, for tests."""

import json
import secrets
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from student_workspace.tools import data_version
from student_workspace.web.app import create_app
from student_workspace.web.security import CSRF_HEADER, SESSION_START_PATH

from opportunity_discovery import adding, web

PORT = 8768
TOKEN = secrets.token_urlsafe(16)
BASE = f"http://127.0.0.1:{PORT}"
PREFIX = "/api/tools/opportunity-discovery"


def register(root: Path) -> None:
    """Record the tool as installed, without running its setup."""
    path = root / ".student-workspace/workspace.json"
    metadata = json.loads(path.read_text(encoding="utf-8"))
    if not any(item["name"] == "opportunity-discovery" for item in metadata["tools"]):
        metadata["tools"].append(
            {
                "name": "opportunity-discovery",
                "options": [],
                "data_version": data_version("opportunity-discovery"),
            }
        )
        path.write_text(json.dumps(metadata), encoding="utf-8")


class Section:
    def __init__(self, root: Path) -> None:
        register(root)
        self.client = TestClient(create_app(root, TOKEN, port=PORT), base_url=BASE)
        self.client.get(f"{SESSION_START_PATH}?token={TOKEN}", follow_redirects=False)

    def get(self, path, status=200, *, prefix=PREFIX, **params):
        response = self.client.get(f"{prefix}{path}", params=params)
        assert response.status_code == status, response.text
        return response.json()

    def post(self, path, body=None, status=200, *, prefix=PREFIX):
        response = self.client.post(
            f"{prefix}{path}", json=body or {}, headers={"origin": BASE, CSRF_HEADER: "1"}
        )
        assert response.status_code == status, response.text
        return response.json()

    def ids(self, **params):
        return [item["opportunity_id"] for item in self.get("/items", **params)["items"]]


@contextmanager
def section(root, manifest=None):
    """The section reading `manifest` instead of the workspace's own collection."""
    if manifest is None:
        app = Section(root)
        with app.client:
            yield app
        return
    with (
        patch.object(web, "default_manifest_path", lambda _root: manifest),
        patch.object(adding, "default_manifest_path", lambda _root: manifest),
    ):
        app = Section(root)
        with app.client:
            yield app
