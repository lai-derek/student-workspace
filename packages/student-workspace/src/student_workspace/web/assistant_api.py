"""The Assistant's conversations behind the local app guard."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from ..agent import conversations, model_choice, runner
from ..agent.app_actions import AppActions
from ..agent.provider import Provider


class FileBody(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    data: str = Field(max_length=13_400_000)  # base64 of up to 10 MB


class MessageBody(BaseModel):
    text: str = Field(default="", max_length=conversations.MAX_MESSAGE)
    conversation: str | None = None
    # The page the student is on, so "this application" means something.
    focus: dict[str, str] = Field(default_factory=dict, max_length=8)
    files: list[FileBody] = Field(default_factory=list, max_length=conversations.MAX_FILES)
    retry: bool = False
    source: runner.Source | None = None
    model: str = Field(default="", max_length=128)


class TitleBody(BaseModel):
    title: str = Field(max_length=200)


def assistant_router(root: Path, actions: AppActions) -> APIRouter:
    router = APIRouter(prefix="/api/ai/conversations")
    provider = Provider(root)

    @router.get("")
    def listed() -> list[dict[str, Any]]:
        return conversations.listed(root)

    @router.post("")
    def send(body: MessageBody) -> dict[str, Any]:
        """Send a message. The reply arrives in the conversation while it's worked on."""
        choice = model_choice.resolve(
            root, provider.status(), provider.models, source=body.source, model=body.model or None
        )
        return conversations.send(
            root,
            provider,
            actions,
            source=choice.source,
            model=choice.model,
            origin=choice.origin,
            text=body.text,
            conversation=body.conversation,
            focus={key: value[:320] for key, value in body.focus.items()},
            files=[item.model_dump() for item in body.files],
            retry=body.retry,
        )

    @router.get("/{identifier}")
    def read(identifier: str) -> dict[str, Any]:
        return conversations.view(root, identifier)

    @router.post("/{identifier}/stop")
    def stop(identifier: str) -> dict[str, Any]:
        return conversations.stop(root, identifier)

    @router.post("/{identifier}/rename")
    def rename(identifier: str, body: TitleBody) -> dict[str, Any]:
        return conversations.rename(root, identifier, body.title)

    @router.post("/{identifier}/delete")
    def delete(identifier: str) -> list[dict[str, Any]]:
        conversations.delete(root, identifier)
        return conversations.listed(root)

    return router
