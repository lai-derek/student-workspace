"""Reusable profile facts: view, correct, remember from an application, and undo (F2)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from .. import applications, reusable_facts
from ..state import WorkspaceStateError


class Correction(BaseModel):
    key: str = Field(min_length=1, max_length=40)
    value: str = Field(min_length=1, max_length=300)


class Remember(Correction):
    application_id: str = Field(min_length=1, max_length=80)
    scope: Literal["profile", "application"] = "profile"
    replace: bool = False


class Undo(BaseModel):
    key: str = Field(min_length=1, max_length=40)
    token: str = Field(min_length=1, max_length=40)


def profile_router(root: Path) -> APIRouter:
    router = APIRouter(prefix="/api/profile/facts")

    @router.get("")
    def read() -> dict[str, Any]:
        return reusable_facts.view(root)

    @router.post("")
    def correct(body: Correction) -> dict[str, Any]:
        return reusable_facts.correct(root, body.key, body.value)

    @router.post("/remember")
    def remember(body: Remember) -> dict[str, Any]:
        if not applications.APPLICATION_ID.fullmatch(body.application_id):
            raise WorkspaceStateError("Choose an application.")
        applications.find_application(root, body.application_id)
        return reusable_facts.remember(
            root,
            body.key,
            body.value,
            application_id=body.application_id,
            scope=body.scope,
            replace=body.replace,
        )

    @router.post("/undo")
    def undo(body: Undo) -> dict[str, Any]:
        return reusable_facts.undo(root, body.key, body.token)

    return router
