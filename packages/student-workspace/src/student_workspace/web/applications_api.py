"""Application API. Every route calls `applications` (the same code as the CLI and the tools)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel

from .. import applications as records
from ..agent_requests import create_request, list_requests
from ..context import opportunity_facts
from ..studio import usage
from ..studio.store import Studio


class StartBody(BaseModel):
    title: str | None = None
    link: str | None = None
    opportunity_id: str | None = None
    folder: str | None = None
    applied_on: str | None = None  # "I already applied": record it as submitted on this date


class FolderBody(BaseModel):
    folder: str
    title: str | None = None
    link: str | None = None
    opportunity_id: str | None = None


class StatusBody(BaseModel):
    status: str
    on: str | None = None
    interview_on: str | None = None
    note: str | None = None


class DeadlineBody(BaseModel):
    date: str
    time: str | None = None
    time_zone: str | None = None


class ActionBody(BaseModel):
    text: str
    date: str | None = None


class DetailsBody(BaseModel):
    title: str | None = None
    link: str | None = None
    deadline: DeadlineBody | None = None
    next_action: ActionBody | None = None


class PostingBody(BaseModel):
    text: str


class LinkBody(BaseModel):
    opportunity_id: str | None = None


class ResumeBody(BaseModel):
    version_id: str | None = None


class ArchivedBody(BaseModel):
    archived: bool


class KeepBody(BaseModel):
    path: str


class ConfirmBody(BaseModel):
    confirm: str = ""


class RequestBody(BaseModel):
    artifact_type: str
    request_text: str
    references: list[str] = []


def confirm_forget(value: str) -> None:
    if value != "FORGET":
        raise records.ApplicationError("Type FORGET to confirm complete removal")


def applications_router(root: Path) -> APIRouter:
    router = APIRouter(prefix="/api/applications", tags=["applications"])

    def shown(application: dict[str, Any], facts: dict[str, Any] | None = None) -> dict[str, Any]:
        result = records.describe(root, application, facts)
        result["resume"] = usage.linked_resume(root, application)
        return result

    def full(application_id: str) -> dict[str, Any]:
        application = records.find_application(root, application_id)
        # A request made for its opportunity before the application existed belongs here too.
        wanted = [{"kind": "application", "id": application_id}]
        if application["opportunity_id"]:
            wanted.append({"kind": "opportunity", "id": application["opportunity_id"]})
        requests = list_requests(root)
        return {
            **shown(application),
            "requests": [row for row in requests["requests"] if any(link in wanted for link in row["links"])],
            "request_problems": requests["problems"],
        }

    @router.get("")
    def listing() -> dict[str, Any]:
        found = records.list_applications(root)
        ids = [item["opportunity_id"] for item in found["applications"] if item["opportunity_id"]]
        facts = opportunity_facts(root, list(dict.fromkeys(ids)))
        return {
            **found,
            "applications": [shown(item, facts) for item in found["applications"]],
            "folders": records.folders_without_record(root),
            "statuses": records.STATUSES,
            "unavailable": facts["unavailable"],
        }

    @router.post("")
    def start(body: StartBody) -> dict[str, Any]:
        application = records.start_application(
            root,
            opportunity_id=body.opportunity_id,
            title=body.title,
            link=body.link,
            folder=body.folder,
            status="submitted" if body.applied_on else "in-progress",
            on=body.applied_on,
        )
        return full(application["application_id"])

    @router.post("/add-folder")
    def add_folder(body: FolderBody) -> dict[str, Any]:
        application = records.add_existing_folder(
            root, body.folder, title=body.title, link=body.link, opportunity_id=body.opportunity_id
        )
        return full(application["application_id"])

    @router.post("/keep-duplicate")
    def keep(body: KeepBody) -> dict[str, Any]:
        return full(records.keep_duplicate(root, body.path)["application_id"])

    @router.get("/{application_id}")
    def get(application_id: str) -> dict[str, Any]:
        return full(application_id)

    @router.post("/{application_id}/status")
    def status(application_id: str, body: StatusBody) -> dict[str, Any]:
        records.set_status(
            root, application_id, body.status, on=body.on, interview_on=body.interview_on, note=body.note
        )
        return full(application_id)

    @router.post("/{application_id}/details")
    def details(application_id: str, body: DetailsBody) -> dict[str, Any]:
        records.set_details(root, application_id, **body.model_dump(exclude_unset=True))
        return full(application_id)

    @router.post("/{application_id}/posting")
    def posting(application_id: str, body: PostingBody) -> dict[str, Any]:
        records.set_posting(root, application_id, body.text)
        return full(application_id)

    @router.post("/{application_id}/opportunity")
    def opportunity(application_id: str, body: LinkBody) -> dict[str, Any]:
        records.link_opportunity(root, application_id, body.opportunity_id)
        return full(application_id)

    @router.post("/{application_id}/resume")
    def resume(application_id: str, body: ResumeBody) -> dict[str, Any]:
        with Studio(root) as studio:
            usage.use_version(studio, application_id, body.version_id)
        return full(application_id)

    @router.post("/{application_id}/archive")
    def archive(application_id: str, body: ArchivedBody) -> dict[str, Any]:
        records.set_archived(root, application_id, body.archived)
        return full(application_id)

    @router.post("/{application_id}/requests")
    def request(application_id: str, body: RequestBody) -> dict[str, Any]:
        application = records.find_application(root, application_id)
        create_request(
            root,
            records.application_target(application),
            body.artifact_type,
            body.request_text,
            links=records.application_links(application),
            references=tuple(body.references),
        )
        return full(application_id)

    @router.get("/{application_id}/forget")
    def forget_preview(application_id: str) -> dict[str, Any]:
        return records.forget_preview(root, application_id)

    @router.post("/{application_id}/forget")
    def forget(application_id: str, body: ConfirmBody) -> dict[str, Any]:
        confirm_forget(body.confirm)
        return records.forget_application(root, application_id)

    return router
