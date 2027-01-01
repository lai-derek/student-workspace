"""Student-driven form scanning and preparation routes."""

from __future__ import annotations

from contextlib import suppress
from pathlib import Path
from typing import Any, cast

from fastapi import APIRouter, Response
from pydantic import BaseModel, Field

from .. import (
    application_drafts,
    applications,
    diagnostics,
    drafting,
    form_map,
    preparation,
    readiness,
    scout,
)
from ..agent import model_choice
from ..agent.provider import Provider, ProviderError
from ..agent.runner import Source
from ..agent.runs import Run
from ..application_browser import browser_for
from ..state import WorkspaceStateError
from ..studio import tailoring
from ..studio.store import Studio
from ..studio.usage import use_version


class ScanBody(BaseModel):
    url: str = Field(min_length=1, max_length=4096)
    # Read the page the student opened, and perhaps signed in to, in the application browser.
    browser: bool = False


class PackageHash(BaseModel):
    binding: str = Field(min_length=64, max_length=64, pattern="[0-9a-f]{64}")


class DraftBody(PackageHash):
    # Optional: without them the student's saved model choice is used.
    source: Source | None = None
    model: str | None = Field(default=None, max_length=128)


class AnswerTurn(BaseModel):
    request: str = Field(max_length=3000)
    reply: str = Field(max_length=4000)
    suggestion: str = Field(max_length=60000)


class AnswerReview(DraftBody):
    field_id: str = Field(min_length=1, max_length=200)
    answer: str = Field(max_length=60000)
    instruction: str = Field(min_length=1, max_length=3000)
    history: list[AnswerTurn] = Field(default_factory=list, max_length=5)


class EditBody(PackageHash):
    answers: dict[str, str] = Field(default_factory=dict, max_length=250)
    files: list[str] = Field(default_factory=list, max_length=30)
    uploads: dict[str, list[str]] | None = Field(default=None, max_length=30)
    # The attachment the student marks as the résumé, or "" for none. Left out, the app chooses.
    resume: str | None = Field(default=None, max_length=4096)


class ResumeBody(BaseModel):
    version_id: str = Field(min_length=1, max_length=80)
    replace_path: str | None = Field(default=None, max_length=4096)


class BrowserStart(PackageHash):
    source: Source | None = None
    model: str | None = Field(default=None, max_length=128)


class ManualBody(PackageHash):
    sent: bool


class DocumentDraftBody(BaseModel):
    source: Source | None = None
    model: str | None = Field(default=None, max_length=128)
    instruction: str = Field(min_length=1, max_length=1500)


class DocumentBody(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    text: str = Field(min_length=1, max_length=100_000)
    source: str | None = None


class DocumentPdfBody(BaseModel):
    source: str


class UndoBody(BaseModel):
    changes: list[str] = Field(default_factory=list, max_length=200)


class TailorBody(BaseModel):
    source: Source | None = None
    model: str | None = Field(default=None, max_length=128)
    starting_point: str | None = None


def drafting_router(root: Path) -> APIRouter:
    router = APIRouter(prefix="/api/applications/{application_id}/drafting")
    provider = Provider(root)

    def started(kind: str, source: str | None, model: str | None) -> Run:
        """A run on the explicit model, or the saved default. Never the first listed model."""
        choice = model_choice.resolve(root, provider.status(), provider.models, source=source, model=model)
        return Run(root, kind, choice.source, choice.model, model_origin=choice.origin)

    @router.get("")
    def read(application_id: str, refresh: bool = False) -> dict[str, Any]:
        result = drafting.read(root, application_id)
        if not refresh:
            diagnostics.record(root, application_id, "navigation.prepare", deduplicate_nav=True)
        return result

    @router.get("/readiness")
    def readiness_view(application_id: str) -> dict[str, Any]:
        """One readiness result: issue keys, counts, editors per field and the next action."""
        return readiness.compute(root, application_id)

    @router.post("/scan")
    def scan(application_id: str, body: ScanBody) -> dict[str, Any]:
        if body.browser or not scout.applies(body.url):
            scanned = (lambda: browser_for(root).scan(application_id)) if body.browser else None
            return drafting.snapshot(root, application_id, body.url, scanned)
        # The link may be a listing: the scout follows Apply to the real form and maps all of it.
        job, ask = scout.student_job(root, application_id)
        mapped: dict[str, Any] = {}

        def scouted() -> tuple[list[dict[str, Any]], bool]:
            found = scout.scan_application(root, application_id, body.url, job)
            mapped.update(found.form_map)
            return found.rows, found.fee

        try:
            return drafting.snapshot(
                root,
                application_id,
                body.url,
                scouted,
                route=lambda: form_map.route_of(mapped) if mapped else None,
            )
        except scout.ScoutPaused as exc:
            raise WorkspaceStateError(
                f"{exc}. Do it yourself in the browser window the app opened, then scan again."
            ) from None
        finally:
            if ask is not None:
                ask.finish()

    @router.get("/form-map")
    def read_form_map(application_id: str) -> dict[str, Any]:
        return form_map.view(form_map.read(root, application_id))

    @router.post("/draft")
    def draft(application_id: str, body: DraftBody) -> dict[str, Any]:
        run = started("application-answers", body.source, body.model)
        try:
            result = drafting.draft(provider, run, application_id, body.binding)
        except (WorkspaceStateError, OSError, ValueError) as exc:
            message = str(exc) if isinstance(exc, WorkspaceStateError) else "The application draft failed."
            run.finish(error=message)
            raise WorkspaceStateError(message) from None
        run.finish(output="The answer draft is ready for student review.")
        return result

    @router.post("/review-answer")
    def review_answer(application_id: str, body: AnswerReview) -> dict[str, str]:
        run = started("application-answers", body.source, body.model)
        try:
            result = drafting.review_answer(
                provider,
                run,
                application_id,
                body.binding,
                body.field_id,
                body.answer,
                body.instruction,
                [turn.model_dump() for turn in body.history],
            )
        except (WorkspaceStateError, OSError, ValueError) as exc:
            message = str(exc) if isinstance(exc, WorkspaceStateError) else "The answer review failed."
            run.finish(error=message)
            raise WorkspaceStateError(message) from None
        run.finish(output="Reviewed one written answer. No answers were changed.")
        return result

    @router.post("/edit")
    def edit(application_id: str, body: EditBody) -> dict[str, Any]:
        return drafting.edit(
            root, application_id, body.binding, body.answers, body.files, body.uploads, body.resume
        )

    @router.post("/resume-pdf")
    def attach_resume(application_id: str, body: ResumeBody) -> dict[str, Any]:
        return drafting.attach_resume(root, application_id, body.version_id, replace_path=body.replace_path)

    @router.post("/resume-choice/reset")
    def reset_resume_choice(application_id: str, body: PackageHash) -> dict[str, Any]:
        manager = preparation.manager_for(root)
        return drafting.reset_resume_choice(
            root, application_id, body.binding, guard=lambda: manager.write_lock(application_id)
        )

    @router.post("/confirm")
    def confirm(application_id: str, body: PackageHash) -> dict[str, Any]:
        return drafting.confirm(root, application_id, body.binding)

    @router.post("/browser/open")
    def open_browser(application_id: str) -> dict[str, Any]:
        return browser_for(root).call("open", application_id)

    @router.post("/browser/start")
    def start_browser(application_id: str, body: BrowserStart) -> dict[str, Any]:
        selection: tuple[Source, str] | None = (
            (body.source, body.model) if body.source and body.model else None
        )
        if selection is None:
            # The browser reads unusual controls with AI only when a model resolves without asking.
            with suppress(model_choice.ModelChoiceError, ProviderError):
                choice = model_choice.resolve(root, provider.status(), provider.models)
                selection = (cast(Source, choice.source), choice.model)
        return browser_for(root).call("start", application_id, body.binding, selection)

    @router.get("/browser")
    def browser_status(application_id: str) -> dict[str, Any]:
        return browser_for(root).call("status", application_id)

    @router.post("/browser/recheck")
    def recheck_browser(application_id: str, body: PackageHash) -> dict[str, Any]:
        return browser_for(root).call("recheck", application_id, body.binding)

    @router.post("/browser/submit")
    def submit_browser(application_id: str, body: PackageHash) -> dict[str, Any]:
        return browser_for(root).call("submit", application_id, body.binding)

    @router.post("/browser/record")
    def record_browser(application_id: str, body: PackageHash) -> dict[str, Any]:
        return browser_for(root).call("record", application_id, body.binding)

    @router.post("/browser/close")
    def close_browser(application_id: str) -> dict[str, Any]:
        return browser_for(root).call("close", application_id)

    @router.get("/copy-sheet")
    def copy_sheet(application_id: str) -> dict[str, Any]:
        return drafting.copy_sheet(root, application_id)

    @router.get("/transcript")
    def transcript(application_id: str) -> Response:
        return Response(
            drafting.download_transcript(root, application_id),
            media_type="application/pdf",
            headers={
                "Content-Disposition": 'attachment; filename="transcript.pdf"',
                "Cache-Control": "no-store",
            },
        )

    @router.post("/record")
    def record(application_id: str, body: ManualBody) -> dict[str, Any]:
        if not body.sent:
            raise WorkspaceStateError(
                "Confirm that you submitted the application yourself before recording it."
            )
        return drafting.record_manual(root, application_id, body.binding)

    @router.get("/document")
    def document(application_id: str, source: str | None = None) -> dict[str, Any]:
        return application_drafts.get(root, application_id, source)

    @router.post("/document/draft")
    def draft_document(application_id: str, body: DocumentDraftBody) -> dict[str, Any]:
        run = started("application-document", body.source, body.model)
        try:
            result = application_drafts.generate(provider, run, application_id, body.instruction)
        except (WorkspaceStateError, ValueError, OSError) as exc:
            message = str(exc) if isinstance(exc, WorkspaceStateError) else "The document draft failed."
            run.finish(error=message)
            raise WorkspaceStateError(message) from None
        run.finish(output="The document draft is ready for student review.")
        return result

    @router.post("/document/save")
    def save_document(application_id: str, body: DocumentBody) -> dict[str, Any]:
        return application_drafts.save(root, application_id, body.title, body.text, body.source)

    @router.post("/document/pdf")
    def render_document(application_id: str, body: DocumentPdfBody) -> dict[str, str]:
        return application_drafts.render_pdf(root, application_id, body.source)

    @router.get("/tailoring")
    def tailored(application_id: str) -> dict[str, Any]:
        return tailoring.read(root, application_id)

    @router.post("/tailoring")
    def tailor(application_id: str, body: TailorBody) -> dict[str, Any]:
        run = started("resume-tailoring", body.source, body.model)
        try:
            tailoring.tailor(provider, run, application_id, body.starting_point)
        except (WorkspaceStateError, ValueError, OSError) as exc:
            message = str(exc) if isinstance(exc, WorkspaceStateError) else "The résumé proposal failed."
            run.finish(error=message)
            raise WorkspaceStateError(message) from None
        run.finish(output="The résumé proposal is ready for student review.")
        return tailoring.read(root, application_id)

    @router.get("/tailoring/preview")
    def preview_tailored(application_id: str) -> Response:
        return Response(tailoring.preview(root, application_id), media_type="application/pdf")

    @router.post("/tailoring/save")
    def save_tailored(application_id: str, body: PackageHash) -> dict[str, Any]:
        saved = tailoring.save_for_review(root, application_id, body.binding)
        # An application without a résumé uses the one just tailored for it. A chosen résumé stays.
        if not applications.find_application(root, application_id).get("resume"):
            with Studio(root) as studio:
                use_version(studio, application_id, saved["version"])
        return saved

    @router.get("/tailoring/changes")
    def tailoring_changes(application_id: str) -> dict[str, Any]:
        """What automatic tailoring applied to the working résumé (View changes)."""
        return tailoring.applied_changes(root, application_id)

    @router.post("/tailoring/undo")
    def undo_tailoring(application_id: str, body: UndoBody) -> dict[str, Any]:
        """Undo the whole run, or the changes named. Later edits are kept."""
        manager = preparation.manager_for(root)
        with manager.write_lock(application_id):
            return tailoring.undo_applied(root, application_id, body.changes or None)

    return router
