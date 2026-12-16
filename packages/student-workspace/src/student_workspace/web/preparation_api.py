"""One-click application preparation routes. The contract is in `preparation`'s docstring.

Reading a job never starts one: only the start, retry, answer and résumé-choice routes, and
creating an application (see `applications_api`), start work. A control sent for a job that is
no longer the application's job (`job_id`) is refused with 409.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .. import preparation
from ..agent.runner import Source
from ..state import WorkspaceStateError

JobId = Field(default=None, pattern=preparation.JOB_ID.pattern)


class StartBody(BaseModel):
    source: Source | None = None
    model: str | None = Field(default=None, min_length=1, max_length=128)


class JobBody(BaseModel):
    """The job the page showed; another job refuses the request."""

    job_id: str | None = JobId


class RetryBody(StartBody, JobBody):
    pass


class AnswerBody(JobBody):
    blocker_id: str = Field(min_length=1, max_length=300)
    value: str | None = Field(default=None, max_length=60_000)
    do_myself: bool = False


class ResumeChoiceBody(JobBody):
    version_id: str = Field(min_length=1, max_length=80)


class SettingsBody(BaseModel):
    auto_prepare: bool


def preparation_router(root: Path) -> APIRouter:
    router = APIRouter(tags=["preparation"])
    base = "/api/applications/{application_id}/preparation"

    def manager() -> preparation.Preparations:
        return preparation.manager_for(root)

    @contextmanager
    def same_job() -> Iterator[None]:
        try:
            yield
        except preparation.PreparationChanged as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None

    def selection(body: StartBody) -> dict[str, Any]:
        jobs = manager()
        if body.source is not None and not jobs.provider.status()[body.source]:
            raise WorkspaceStateError("Connect the selected AI provider before preparing the application.")
        return {"source": body.source, "model": body.model}

    @router.get(base)
    def read(application_id: str) -> dict[str, Any]:
        return manager().get(application_id)

    @router.post(base + "/start")
    def start(application_id: str, body: StartBody) -> dict[str, Any]:
        return manager().start(application_id, trigger="student", **selection(body))

    @router.post(base + "/cancel")
    def cancel(application_id: str, body: JobBody | None = None) -> dict[str, Any]:
        with same_job():
            return manager().cancel(application_id, job_id=body.job_id if body else None)

    @router.post(base + "/retry")
    def retry(application_id: str, body: RetryBody) -> dict[str, Any]:
        with same_job():
            return manager().retry(application_id, **selection(body), job_id=body.job_id)

    @router.post(base + "/answer")
    def answer(application_id: str, body: AnswerBody) -> dict[str, Any]:
        with same_job():
            return manager().answer(
                application_id,
                body.blocker_id,
                value=body.value,
                do_myself=body.do_myself,
                job_id=body.job_id,
            )

    @router.post(base + "/resume-choice")
    def resume_choice(application_id: str, body: ResumeChoiceBody) -> dict[str, Any]:
        with same_job():
            return manager().choose_resume(application_id, body.version_id, job_id=body.job_id)

    @router.get("/api/preparation/settings")
    def settings() -> dict[str, bool]:
        return {"auto_prepare": preparation.auto_prepare_enabled(root)}

    @router.post("/api/preparation/settings")
    def set_settings(body: SettingsBody) -> dict[str, bool]:
        return {"auto_prepare": preparation.set_auto_prepare(root, body.auto_prepare)}

    return router
