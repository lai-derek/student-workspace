"""Reusable profile facts: view, correct, remember from an application, and undo (F2)."""

from __future__ import annotations

from contextlib import suppress
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from .. import applications, drafting, reusable_facts, ui_preferences
from ..state import WorkspaceStateError


class Correction(BaseModel):
    key: str = Field(min_length=1, max_length=40)
    value: str = Field(max_length=300)  # empty clears it


class Remember(Correction):
    value: str = Field(min_length=1, max_length=300)
    application_id: str = Field(min_length=1, max_length=80)
    scope: Literal["profile", "application"] = "profile"
    replace: bool = False


class Undo(BaseModel):
    key: str = Field(min_length=1, max_length=40)
    token: str = Field(min_length=1, max_length=40)


class Preferences(BaseModel):
    changes: dict[str, Any] = Field(max_length=10)


def ui_router(root: Path) -> APIRouter:
    """Display preferences for the shell: theme, sidebar, tracker view and pins, Assistant geometry."""
    router = APIRouter(prefix="/api/ui-preferences")

    @router.get("")
    def read() -> dict[str, Any]:
        return ui_preferences.read(root)

    @router.post("")
    def update(body: Preferences) -> dict[str, Any]:
        """Change the display: theme (system, light, dark), sidebar, tracker_view (board, table) or pins."""
        return ui_preferences.update(root, body.changes)

    return router


def profile_router(root: Path) -> APIRouter:
    router = APIRouter(prefix="/api/profile/facts")

    @router.get("")
    def read() -> dict[str, Any]:
        return reusable_facts.view(root)

    @router.post("")
    def correct(body: Correction) -> dict[str, Any]:
        before = reusable_facts.lookup(root)
        result = reusable_facts.correct(root, body.key, body.value)
        with suppress(WorkspaceStateError, OSError):  # It is saved either way.
            drafting.apply_profile(root, before)
        return result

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
