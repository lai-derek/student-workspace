"""Public GitHub documentation as project evidence (W4G): preview, capture, claims, refresh."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from .. import project_evidence


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Preview(Body):
    repository: str = Field(min_length=3, max_length=200)
    ref: str = Field(default="HEAD", max_length=200)


class Capture(Body):
    repository: str = Field(min_length=3, max_length=200)
    commit: str = Field(min_length=40, max_length=40)
    paths: list[str] = Field(min_length=1, max_length=project_evidence.MAX_FILES)


class Decide(Body):
    decision: Literal["approved", "corrected", "rejected", "proposed"]
    text: str | None = Field(default=None, max_length=400)


class Undo(Body):
    token: str = Field(min_length=1, max_length=40)


class Notes(Body):
    notes: dict[str, str] = Field(max_length=len(project_evidence.NOTE_FIELDS))


class Refresh(Body):
    ref: str = Field(default="HEAD", max_length=200)


class Removed(Body):
    path: str = Field(min_length=1, max_length=300)


class Posting(Body):
    text: str = Field(min_length=1, max_length=20_000)


def project_evidence_router(root: Path) -> APIRouter:
    router = APIRouter(prefix="/api/studio/projects")

    @router.post("/evidence/preview")
    def preview(body: Preview) -> dict[str, Any]:
        return project_evidence.preview(body.repository, body.ref)

    @router.get("/{project_id}/evidence")
    def read(project_id: str) -> dict[str, Any]:
        return project_evidence.view(root, project_id)

    @router.post("/{project_id}/evidence")
    def capture(project_id: str, body: Capture) -> dict[str, Any]:
        return project_evidence.capture(root, project_id, body.repository, body.commit, body.paths)

    @router.post("/{project_id}/evidence/claims/{claim_id}")
    def decide(project_id: str, claim_id: str, body: Decide) -> dict[str, Any]:
        return project_evidence.decide(root, project_id, claim_id, body.decision, text=body.text)

    @router.post("/{project_id}/evidence/undo")
    def undo(project_id: str, body: Undo) -> dict[str, Any]:
        return project_evidence.undo(root, project_id, body.token)

    @router.post("/{project_id}/evidence/notes")
    def notes(project_id: str, body: Notes) -> dict[str, Any]:
        return project_evidence.set_notes(root, project_id, body.notes)

    @router.post("/{project_id}/evidence/refresh")
    def refresh(project_id: str, body: Refresh) -> dict[str, Any]:
        return project_evidence.refresh(root, project_id, body.ref)

    @router.post("/{project_id}/evidence/removed")
    def acknowledge_removed(project_id: str, body: Removed) -> dict[str, Any]:
        return project_evidence.acknowledge_removed(root, project_id, body.path)

    @router.post("/{project_id}/evidence/disconnect")
    def disconnect(project_id: str) -> dict[str, Any]:
        return project_evidence.disconnect(root, project_id)

    @router.post("/evidence/for-posting")
    def for_posting(body: Posting) -> list[dict[str, Any]]:
        return project_evidence.for_posting(root, body.text)

    return router
