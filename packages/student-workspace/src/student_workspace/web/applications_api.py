"""Application API. Every route calls `applications` (the same code as the CLI and the tools)."""

from __future__ import annotations

from contextlib import suppress
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from pydantic import BaseModel, ValidationError
from starlette.requests import ClientDisconnect

from .. import (
    application_files,
    diagnostics,
    document_review,
    drafting,
    guided_practice,
    interview_prep,
    practice_notes,
    preparation,
    submissions,
)
from .. import applications as records
from ..agent.provider import Provider
from ..agent_requests import create_request, list_requests, request_folder
from ..context import opportunity_facts
from ..state import WorkspaceStateError
from ..studio import usage
from ..studio.store import Studio


async def _practice_body(request: Request, limit: int, error: str) -> bytearray:
    # FastAPI's normal validation response includes the rejected input.
    body = bytearray()
    try:
        async for chunk in request.stream():
            if len(body) + len(chunk) > limit:
                raise records.ApplicationError(error)
            body.extend(chunk)
    except ClientDisconnect:
        raise records.ApplicationError(error) from None
    return body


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
    # An import may finish after the student has chosen a different version.
    expected_version_id: str | None = None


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


class AnswerBody(BaseModel):
    prompt: str = ""
    text: str


class SubmissionBody(BaseModel):
    on: str | None = None
    note: str | None = None
    files: list[str] = []
    answers: list[AnswerBody] = []
    version_id: str | None = None
    resume_file: str | None = None
    resume_lines: list[str] | None = None
    corrects: str | None = None


class ReviewRequestBody(BaseModel):
    document: str
    request_text: str


class CommentChoiceBody(BaseModel):
    document: str
    request_path: str
    key: str
    choice: str


def _download(path: Path) -> Response:
    """A file's bytes, never shown as a page in the app's origin."""
    return Response(
        path.read_bytes(),
        media_type="application/pdf" if path.suffix.lower() == ".pdf" else "application/octet-stream",
        headers={"Content-Disposition": "attachment", "X-Content-Type-Options": "nosniff"},
    )


def confirm_forget(value: str) -> None:
    if value != "FORGET":
        raise records.ApplicationError("Type FORGET to confirm complete removal")


def applications_router(root: Path) -> APIRouter:
    router = APIRouter(prefix="/api/applications", tags=["applications"])
    provider = Provider(root)

    def shown(
        application: dict[str, Any],
        facts: dict[str, Any] | None = None,
        *,
        labels: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        result = records.describe(root, application, facts)
        result["resume"] = usage.linked_resume(root, application, labels=labels)
        return result

    def full(application_id: str) -> dict[str, Any]:
        application = records.find_application(root, application_id)
        # A request made for its opportunity before the application existed belongs here too.
        wanted = [{"kind": "application", "id": application_id}]
        if application["opportunity_id"]:
            wanted.append({"kind": "opportunity", "id": application["opportunity_id"]})
        requests = list_requests(root)
        related = [row for row in requests["requests"] if any(link in wanted for link in row["links"])]
        sent = submissions.list_submissions(root, application)
        reviewed = {
            row["path"] for row in related if (request_folder(root, row["path"]) / "review.json").is_file()
        }
        result = shown(application)
        return {
            **result,
            "requests": related,
            "request_problems": requests["problems"],
            "files": application_files.list_files(root, application, requests=related),
            "submissions": sent,
            "preparation": preparation.summary(root, application),
            "suggested_action": application_files.suggested_next_action(
                result, related, sent, reviewed=reviewed
            ),
        }

    @router.get("")
    def listing(for_home: bool = False) -> dict[str, Any]:
        found = records.list_applications(root)
        ids = [item["opportunity_id"] for item in found["applications"] if item["opportunity_id"]]
        facts = opportunity_facts(root, list(dict.fromkeys(ids)))
        labels = (
            {}
            if for_home
            else usage.version_labels(
                root,
                (item["resume"]["version_id"] for item in found["applications"] if item["resume"]),
            )
        )
        known_paths = {item["path"] for item in found["applications"]}
        return {
            **found,
            "applications": [
                {
                    **(
                        records.describe(root, item, facts) if for_home else shown(item, facts, labels=labels)
                    ),
                    "has_recorded_submission": bool(item.get("submissions")),
                    "preparation": preparation.summary(root, item),
                }
                for item in found["applications"]
                if not for_home or item["open"]
            ],
            "folders": [] if for_home else records.folders_without_record(root, known_paths=known_paths),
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
        if not body.applied_on:
            # Starting an application prepares it in the background when AI is connected and
            # the student hasn't turned this off. A failure to start never fails the creation.
            with suppress(WorkspaceStateError, OSError):
                preparation.manager_for(root).auto_start(application["application_id"])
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
        result = full(application_id)
        diagnostics.record(root, application_id, "navigation.application", deduplicate_nav=True)
        return result

    @router.get("/{application_id}/diagnostics/report")
    def diagnostics_report(application_id: str) -> dict[str, Any]:
        return diagnostics.build_markdown_report(root, application_id)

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
            if "expected_version_id" in body.model_fields_set:
                label = usage.resume_label(studio.version(body.version_id)) if body.version_id else ""
                records.link_resume(
                    root, application_id, body.version_id, label, expected=body.expected_version_id
                )
            else:
                usage.use_version(studio, application_id, body.version_id)
        if body.version_id:
            drafting.follow_resume(root, application_id, body.version_id)
        return full(application_id)

    @router.post("/{application_id}/archive")
    def archive(application_id: str, body: ArchivedBody) -> dict[str, Any]:
        records.set_archived(root, application_id, body.archived)
        return full(application_id)

    @router.post("/{application_id}/requests")
    def request(application_id: str, body: RequestBody) -> dict[str, Any]:
        application = records.find_application(root, application_id)
        created = create_request(
            root,
            records.application_target(application),
            body.artifact_type,
            body.request_text,
            links=records.application_links(application),
            references=tuple(body.references),
        )
        diagnostics.record(
            root,
            application_id,
            "application.request",
            meta={
                "request_id": created.get("request_id"),
                "request_path": created.get("path"),
                "artifact_type": body.artifact_type,
                "reference_count": len(body.references),
            },
        )
        return full(application_id)

    @router.get("/{application_id}/preview")
    def preview(application_id: str, path: str) -> Any:
        shown_file = application_files.preview(root, application_id, path)
        if shown_file["kind"] == "pdf":
            return Response(
                shown_file["bytes"],
                media_type="application/pdf",
                headers={"X-Content-Type-Options": "nosniff"},
            )
        return shown_file

    @router.post("/{application_id}/open-folder")
    def open_folder(application_id: str) -> dict[str, str]:
        return {"opened": application_files.open_folder(root, application_id)}

    @router.post("/{application_id}/submissions")
    def record(application_id: str, body: SubmissionBody) -> dict[str, Any]:
        submissions.record_submission(
            root,
            application_id,
            on=body.on,
            note=body.note,
            files=body.files,
            answers=[row.model_dump() for row in body.answers],
            version_id=body.version_id,
            resume_file=body.resume_file,
            resume_lines=body.resume_lines,
            corrects=body.corrects,
        )
        return full(application_id)

    @router.get("/{application_id}/submissions/{folder}/{name}")
    def submitted_file(application_id: str, folder: str, name: str) -> Response:
        return _download(submissions.submission_file(root, application_id, folder, name))

    @router.get("/{application_id}/interview-prep/{submission_id}")
    def recall(
        application_id: str, submission_id: str
    ) -> interview_prep.OutlineRecall | interview_prep.LineRecall:
        return interview_prep.recall_material(root, application_id, submission_id)

    @router.get("/{application_id}/interview-prep/{submission_id}/guided")
    def guided_material(application_id: str, submission_id: str) -> guided_practice.PracticeMaterial:
        return guided_practice.practice_material(root, application_id, submission_id)

    @router.post("/{application_id}/interview-prep/{submission_id}/guided")
    async def guided_step(
        application_id: str, submission_id: str, request: Request
    ) -> guided_practice.PracticeQuestion | guided_practice.PracticeDebrief:
        """Take the next guided practice turn. This is done on the interview preparation page."""
        error = "This practice turn is invalid or too long."
        body = await _practice_body(request, guided_practice.MAX_REQUEST_BYTES, error)
        try:
            turn = guided_practice.PracticeRequest.model_validate_json(body)
        except ValidationError:
            raise records.ApplicationError(error) from None
        return await run_in_threadpool(
            guided_practice.practice_step, root, provider, application_id, submission_id, turn
        )

    @router.get("/{application_id}/interview-prep/{submission_id}/notes")
    def notes(application_id: str, submission_id: str) -> practice_notes.PracticeNotes:
        return practice_notes.list_notes(root, application_id, submission_id)

    @router.post("/{application_id}/interview-prep/{submission_id}/notes")
    async def save_note(application_id: str, submission_id: str, request: Request) -> dict[str, bool]:
        """Save, edit or delete a practice note. This is done on the interview preparation page."""
        error = "Use a short practice note about your work and leave out sensitive details."
        body = await _practice_body(request, practice_notes.MAX_REQUEST_BYTES, error)
        try:
            change = practice_notes.NOTE_CHANGE.validate_json(body)
        except ValidationError:
            raise records.ApplicationError(error) from None
        await run_in_threadpool(practice_notes.change_note, root, application_id, submission_id, change)
        return {"saved": True}

    @router.get("/{application_id}/extracted-lines")
    def extracted(application_id: str, path: str) -> dict[str, Any]:
        return {"lines": submissions.extracted_lines(root, application_id, path)}

    @router.get("/{application_id}/documents")
    def reviewable(application_id: str) -> list[dict[str, Any]]:
        return document_review.documents(root, application_id)

    @router.get("/{application_id}/review")
    def review(
        application_id: str,
        document: str,
        compare_with: str | None = None,
        request_path: str | None = None,
        words: int | None = None,
        characters: int | None = None,
    ) -> dict[str, Any]:
        result = document_review.review(
            root,
            application_id,
            document,
            compare_with=compare_with or None,
            request_path=request_path or None,
            words=words,
            characters=characters,
        )
        diagnostics.record(
            root,
            application_id,
            "navigation.document_review",
            meta={"document_ref": document},
            deduplicate_nav=True,
        )
        return result

    @router.post("/{application_id}/review/request")
    def review_request(application_id: str, body: ReviewRequestBody) -> dict[str, Any]:
        created = document_review.request_review(root, application_id, body.document, body.request_text)
        diagnostics.record(
            root,
            application_id,
            "document_review.request",
            meta={"document_ref": body.document, "request_path": created.get("request_path")},
        )
        return created

    @router.post("/{application_id}/review/choose")
    def review_choice(application_id: str, body: CommentChoiceBody) -> dict[str, Any]:
        result = document_review.decide(
            root, application_id, body.document, body.request_path, body.key, body.choice
        )
        diagnostics.record(
            root,
            application_id,
            "document_review.decide",
            meta={
                "document_ref": body.document,
                "request_path": body.request_path,
                "choice": body.choice,
            },
        )
        return result

    @router.get("/{application_id}/forget")
    def forget_preview(application_id: str) -> dict[str, Any]:
        return records.forget_preview(root, application_id)

    @router.post("/{application_id}/forget")
    def forget(application_id: str, body: ConfirmBody) -> dict[str, Any]:
        confirm_forget(body.confirm)
        return records.forget_application(root, application_id)

    return router
