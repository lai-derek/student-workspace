"""Application Studio API. Every route calls `studio.store` (the same code as the CLI).

Changes return the whole updated version, so the interface redraws from one
response; the preview route returns the PDF and where each bullet landed.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import threading
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from .. import drafting, personal_details, source_passages
from ..agent import model_choice
from ..agent.provider import OpenAI
from ..sources import read_source_manifest
from ..state import WorkspaceStateError, secure_workspace_path
from ..studio import (
    assistant_chat,
    ats,
    bullet_edits,
    export,
    handoff,
    importer,
    resume_import,
    review,
    usage,
)
from ..studio.render import Rendered, Renderer
from ..studio.store import ENTRY_KINDS, Studio, StudioError, recent_resumes

Kind = Literal["section", "entry", "bullet"]


class TextBody(BaseModel):
    text: str


class OptionalText(BaseModel):
    text: str | None = None


class PinBody(BaseModel):
    pinned: bool


class VariantChoice(BaseModel):
    variant_id: str | None = None


class HiddenBody(BaseModel):
    kind: Kind
    id: str
    hidden: bool


class MoveBody(BaseModel):
    kind: Kind
    id: str
    position: int = Field(ge=0)


class SectionBody(BaseModel):
    title: str
    kind: str


class NewEntryBody(BaseModel):
    entry_id: str | None = None  # an existing library entry, or create one from the fields below
    kind: str | None = None
    title: str | None = None
    subtitle: str = ""
    location: str = ""
    dates: str = ""
    tech: str = ""
    details: str = ""
    note: str = ""
    url: str | None = None


class EntryPatch(BaseModel):
    title: str | None = None
    subtitle: str | None = None
    location: str | None = None
    dates: str | None = None
    tech: str | None = None
    details: str | None = None
    note: str | None = None
    url: str | None = None


class TemplateBody(BaseModel):
    template: str


class SettingsBody(BaseModel):
    font_size: float | None = None
    spacing: float | None = None
    margin: float | None = None


class ContactItem(BaseModel):
    text: str
    url: str | None = None


class HeaderBody(BaseModel):
    name: str
    contact: list[ContactItem] = []


class SkillLine(BaseModel):
    label: str
    value: str


class NewResumeBody(BaseModel):
    resume_name: str
    name: str
    contact: list[ContactItem] = []
    template: str = "jake"
    tex: str | None = None  # import a LaTeX resume instead of starting empty
    copy_from: str | None = None  # or start from an existing version (its sections and bullets)


class ArchivedBody(BaseModel):
    archived: bool


class DeleteBody(BaseModel):
    confirmed: bool = False


class AskBody(BaseModel):
    section_id: str
    request: str
    application_id: str | None = None


class ChoiceBody(BaseModel):
    request_path: str
    key: str
    choice: str
    version_id: str | None = None


class EvidenceBody(BaseModel):
    title: str
    body: str = ""


class EvidenceLinkBody(BaseModel):
    kind: Literal["entry", "bullet"]
    target_id: str
    linked: bool = True


class EvidenceImportBody(BaseModel):
    path: str  # workspace-relative, e.g. applications/acme/evidence-matrix.md


class ProjectSourceBody(BaseModel):
    path: str = Field(max_length=1000)  # a workspace file such as sources/projects/report.pdf, or a web link
    label: str = Field(max_length=120)


class AssistantEditBody(BaseModel):
    action: bullet_edits.Action
    request: str = Field(default="", max_length=1500)
    base_text: str = Field(max_length=4000)
    sources: list[str] = Field(default_factory=list, max_length=12)
    application_id: str | None = None
    use_role: bool = False
    source: Literal["chatgpt", "api_key"] | None = None
    model: str | None = Field(default=None, max_length=128)


class ChatBody(BaseModel):
    message: str = Field(max_length=4000)
    application_id: str | None = None
    use_role: bool = False
    source: Literal["chatgpt", "api_key"] | None = None
    model: str | None = Field(default=None, max_length=128)


class ChatUndoBody(BaseModel):
    turn_id: str | None = Field(default=None, max_length=64)


MAX_SOURCE_FILES = 400
MAX_WALK_ENTRIES = 20_000


def _readable_files(root: Path, base: Path) -> Iterator[Path]:
    """Readable files below `base`, without following links or junctions or leaving the workspace."""
    workspace = root.resolve()
    stack, seen = [base], 0
    while stack:
        folder = stack.pop()
        try:
            with os.scandir(folder) as scan:
                entries = sorted(scan, key=lambda item: item.name, reverse=True)
        except OSError:
            continue
        for item in entries:
            seen += 1
            if seen > MAX_WALK_ENTRIES:
                return
            path = Path(item.path)
            if item.name.startswith(".") or item.is_symlink() or path.is_junction():
                continue
            try:
                inside = path.resolve().is_relative_to(workspace)
            except OSError:
                continue
            if not inside:
                continue
            if item.is_dir(follow_symlinks=False):
                stack.append(path)
            elif item.is_file(follow_symlinks=False) and path.suffix.casefold() in source_passages.READABLE:
                yield path


def _source_files(root: Path) -> list[dict[str, str]]:
    """Saved files a project can cite: registered sources, then readable files in sources/ and knowledge/."""
    found: dict[str, str] = {}
    try:
        for row in read_source_manifest(root)["imports"]:
            found.setdefault(row["stored_path"], row["original_name"])
    except WorkspaceStateError:
        pass
    for folder in ("sources", "knowledge"):
        base = root / folder
        if not base.is_dir() or base.is_symlink() or base.is_junction():
            continue
        for path in _readable_files(root, base):
            if len(found) >= MAX_SOURCE_FILES:
                break
            found.setdefault(path.relative_to(root).as_posix(), path.name)
    return [{"path": path, "name": name} for path, name in found.items()]


class _PreviewCache:
    """The last few renders, keyed by template and rendered content digest, so repeat requests are free."""

    def __init__(self, size: int = 16) -> None:
        self._items: OrderedDict[tuple[str, str], Rendered] = OrderedDict()
        self._size = size
        self._lock = threading.Lock()

    def get(self, key: tuple[str, str]) -> Rendered | None:
        with self._lock:
            item = self._items.get(key)
            if item is not None:
                self._items.move_to_end(key)
            return item

    def put(self, key: tuple[str, str], value: Rendered) -> None:
        with self._lock:
            self._items[key] = value
            self._items.move_to_end(key)
            while len(self._items) > self._size:
                self._items.popitem(last=False)


def _render_cache_key(template: str, data: dict[str, Any]) -> tuple[str, str]:
    encoded = json.dumps(data, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return template, hashlib.sha256(encoded).hexdigest()


def studio_router(root: Path) -> APIRouter:
    router = APIRouter(prefix="/api/studio", tags=["studio"])
    renderer = Renderer()
    provider = OpenAI(root)
    cache = _PreviewCache()

    @contextmanager
    def opened() -> Iterator[Studio]:
        studio = Studio(root)
        try:
            yield studio
        finally:
            studio.close()

    def full(studio: Studio, version_id: str) -> dict[str, Any]:
        version = studio.version(version_id)
        users = usage.used_by(root)
        version["used_by"] = users.get(version_id, [])
        version["versions"] = [
            {"id": v["id"], "name": v["name"], "used_by": len(users.get(v["id"], []))}
            for r in studio.resumes()
            if r["id"] == version["resume_id"]
            for v in r["versions"]
        ]
        return version

    def render(studio: Studio, version_id: str) -> tuple[dict[str, Any], Rendered]:
        with studio.transaction(write=False):
            template = studio.version(version_id)["template"]
            data = studio.render_data(version_id)
        key = _render_cache_key(template, data)
        rendered = cache.get(key)
        if rendered is None:
            rendered = renderer.render(data, template)
            cache.put(key, rendered)
        return data, rendered

    # ---------- resumes ----------

    @router.get("/resumes/recent")
    def list_recent_resumes() -> list[dict[str, str]]:
        return recent_resumes(root)

    @router.get("/resumes")
    def list_resumes() -> list[dict[str, Any]]:
        users = usage.used_by(root)
        with opened() as s:
            resumes = s.resumes()
        for resume in resumes:
            for version in resume["versions"]:
                version["used_by"] = users.get(version["id"], [])
        return resumes

    @router.post("/resumes/{resume_id}/rename")
    def rename(resume_id: str, body: TextBody) -> dict[str, str]:
        with opened() as s:
            s.rename(resume_id, body.text)
        return {"status": "ok"}

    @router.post("/resumes/{resume_id}/archive")
    def archive(resume_id: str, body: ArchivedBody) -> dict[str, str]:
        with opened() as s:
            s.set_archived(resume_id, body.archived)
        return {"status": "ok"}

    @router.post("/resumes/{resume_id}/delete")
    def delete_resume(resume_id: str, body: DeleteBody) -> dict[str, str]:
        """Delete a résumé with all its versions. `confirmed` is needed when an application uses it."""
        with opened() as s:
            usage.delete_resume(s, resume_id, confirmed=body.confirmed)
        return {"status": "ok"}

    @router.post("/resumes")
    def create_resume(body: NewResumeBody) -> dict[str, Any]:
        with opened() as s:
            if body.tex is not None:
                result = importer.import_resume(s, body.resume_name, body.tex, template=body.template)
                return full(s, result["version_id"])
            contact = [c.model_dump() for c in body.contact]
            if not contact:
                # A new resume starts with the contact line of the last one that has it.
                headers = (s.version(r["versions"][0]["id"])["header"] for r in s.resumes() if r["versions"])
                contact = next((header["contact"] for header in headers if header.get("contact")), [])
            _resume_id, version_id = s.create_resume(
                body.resume_name,
                header={"name": body.name, "contact": contact},
                template=body.template,
                copy_from=body.copy_from,
            )
            return full(s, version_id)

    @router.post("/resumes/import")
    async def import_file(
        request: Request,
        name: str,
        file_name: str = resume_import.PASTED_NAME,
        template: str = "jake",
        use_ai: bool = True,
        source: Literal["chatgpt", "api_key"] | None = None,
        model: str | None = None,
    ) -> dict[str, Any]:
        """The request body is the file's bytes, or pasted text in UTF-8."""
        content = bytearray()
        async for chunk in request.stream():
            if len(content) + len(chunk) > resume_import.MAX_FILE_BYTES:
                raise StudioError(source_passages.TOO_LARGE)
            content.extend(chunk)

        def work() -> dict[str, Any]:
            latex = file_name.casefold().endswith(".tex")  # read by the LaTeX importer, never by AI
            ai = resume_import.choose_ai(provider, source, model, root=root) if use_ai and not latex else None
            result = resume_import.import_resume(
                root,
                name,
                bytes(content),
                file_name=file_name,
                template=template,
                provider=provider,
                ai=ai,
            )
            with opened() as s:
                contact = s.version(result["version_id"])["header"]["contact"]
            # The résumé is imported by now, so a detail that can't be saved never loses it.
            with suppress(WorkspaceStateError, OSError):
                if saved := personal_details.save_from_resume(root, contact):
                    result["notes"].append(
                        f"Saved your {' and '.join(saved)} to Profile, to fill in application forms."
                    )
                    for field in saved:
                        drafting.apply_profile(root, added=field)
            return result

        return await run_in_threadpool(work)

    @router.get("/resumes/{resume_id}/source")
    def original_file(resume_id: str) -> Response:
        with opened() as s:
            path, name = s.resume_source(resume_id)
        # Always saved, never shown: the file is the student's own, but it isn't a page of this app.
        return Response(
            path.read_bytes(),
            media_type="application/octet-stream",
            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"},
        )

    @router.get("/library")
    def library() -> list[dict[str, Any]]:
        with opened() as s:
            return s.library()

    # ---------- one version ----------

    @router.get("/versions/{version_id}")
    def get_version(version_id: str) -> dict[str, Any]:
        with opened() as s:
            return full(s, version_id)

    @router.get("/versions/{version_id}/preview")
    def preview(version_id: str) -> dict[str, Any]:
        with opened() as s:
            _data, rendered = render(s, version_id)
        return {
            "pages": rendered.pages,
            "fill": rendered.fill,
            "page_width": rendered.page_width,
            "page_height": rendered.page_height,
            "boxes": rendered.boxes,
            "warnings": rendered.warnings,
            "pdf_base64": base64.b64encode(rendered.pdf).decode("ascii"),
        }

    @router.get("/versions/{version_id}/checks")
    def checks(version_id: str, application: str | None = None) -> dict[str, Any]:
        with opened() as s:
            data, rendered = render(s, version_id)
            report = ats.parse_check(rendered.pdf, data, margin_in=data["settings"]["margin"])
            version = s.version(version_id)
            posting = usage.posting_text(s, version, application)
            coverage = ats.keyword_coverage(posting, report.pop("extracted_text"), s.evidence())
        return {"parse": report, "keywords": coverage}

    def change(version_id: str, action: Any) -> dict[str, Any]:
        with opened() as s:
            action(s)
            return full(s, version_id)

    @router.post("/versions/{version_id}/rename")
    def rename_version(version_id: str, body: TextBody) -> dict[str, Any]:
        return change(version_id, lambda s: s.rename_version(version_id, body.text))

    @router.post("/versions/{version_id}/pin")
    def set_pinned(version_id: str, body: PinBody) -> dict[str, Any]:
        return change(version_id, lambda s: s.set_pinned(version_id, body.pinned))

    @router.post("/versions/{version_id}/bullets/{bullet_id}/edit")
    def edit_bullet(version_id: str, bullet_id: str, body: TextBody) -> dict[str, Any]:
        return change(version_id, lambda s: s.edit_bullet(version_id, bullet_id, body.text))

    @router.post("/versions/{version_id}/bullets/{bullet_id}/save-to-library")
    def save_to_library(version_id: str, bullet_id: str) -> dict[str, Any]:
        return change(version_id, lambda s: s.save_bullet_to_library(version_id, bullet_id))

    @router.post("/versions/{version_id}/bullets/{bullet_id}/variant")
    def choose_variant(version_id: str, bullet_id: str, body: VariantChoice) -> dict[str, Any]:
        return change(version_id, lambda s: s.choose_variant(version_id, bullet_id, body.variant_id))

    @router.post("/versions/{version_id}/bullets/{bullet_id}/variants")
    def add_variant(version_id: str, bullet_id: str, body: TextBody) -> dict[str, Any]:
        return change(version_id, lambda s: s.add_variant(bullet_id, body.text))

    @router.post("/versions/{version_id}/bullets/{bullet_id}/raw")
    def set_raw(version_id: str, bullet_id: str, body: OptionalText) -> dict[str, Any]:
        return change(version_id, lambda s: s.set_raw(version_id, bullet_id, body.text))

    @router.post("/versions/{version_id}/bullets/{bullet_id}/remove")
    def remove_bullet(version_id: str, bullet_id: str) -> dict[str, Any]:
        return change(version_id, lambda s: s.remove_bullet(version_id, bullet_id))

    @router.post("/versions/{version_id}/entries/{entry_id}/bullets")
    def add_bullet(version_id: str, entry_id: str, body: TextBody) -> dict[str, Any]:
        return change(version_id, lambda s: s.add_bullet(version_id, entry_id, body.text))

    @router.post("/versions/{version_id}/entries/{entry_id}")
    def update_entry(version_id: str, entry_id: str, body: EntryPatch) -> dict[str, Any]:
        fields = body.model_dump(exclude_none=True)
        return change(version_id, lambda s: s.update_version_entry(version_id, entry_id, **fields))

    @router.post("/versions/{version_id}/hide")
    def hide(version_id: str, body: HiddenBody) -> dict[str, Any]:
        return change(version_id, lambda s: s.set_hidden(version_id, body.kind, body.id, body.hidden))

    @router.post("/versions/{version_id}/move")
    def move(version_id: str, body: MoveBody) -> dict[str, Any]:
        return change(version_id, lambda s: s.move(version_id, body.kind, body.id, body.position))

    @router.post("/versions/{version_id}/sections")
    def add_section(version_id: str, body: SectionBody) -> dict[str, Any]:
        return change(version_id, lambda s: s.add_section(version_id, body.title, body.kind))

    @router.post("/versions/{version_id}/sections/{section_id}/entries")
    def add_entry(version_id: str, section_id: str, body: NewEntryBody) -> dict[str, Any]:
        def action(s: Studio) -> None:
            entry_id = body.entry_id
            if entry_id is None:
                if body.kind not in ENTRY_KINDS or not body.title:
                    raise StudioError("a new entry needs a kind and a title")
                fields = body.model_dump(exclude={"entry_id", "kind"}, exclude_none=True)
                entry_id = s.create_entry(body.kind, **fields)
            s.add_entry_to_section(section_id, entry_id)

        return change(version_id, action)

    @router.post("/versions/{version_id}/template")
    def set_template(version_id: str, body: TemplateBody) -> dict[str, Any]:
        return change(version_id, lambda s: s.set_template(version_id, body.template))

    @router.post("/versions/{version_id}/settings")
    def set_settings(version_id: str, body: SettingsBody) -> dict[str, Any]:
        return change(version_id, lambda s: s.set_settings(version_id, body.model_dump(exclude_none=True)))

    @router.post("/versions/{version_id}/header")
    def set_header(version_id: str, body: HeaderBody) -> dict[str, Any]:
        return change(version_id, lambda s: s.set_header(version_id, body.model_dump()))

    @router.post("/versions/{version_id}/skills")
    def set_skills(version_id: str, body: list[SkillLine]) -> dict[str, Any]:
        return change(version_id, lambda s: s.set_skills(version_id, [line.model_dump() for line in body]))

    @router.post("/versions/{version_id}/posting")
    def set_posting(version_id: str, body: TextBody) -> dict[str, Any]:
        return change(version_id, lambda s: s.set_posting(s.version(version_id)["resume_id"], body.text))

    @router.post("/versions/{version_id}/new-version")
    def new_version(version_id: str) -> dict[str, Any]:
        with opened() as s:
            return full(s, s.new_version(version_id))

    @router.post("/versions/{version_id}/delete")
    def delete_version(version_id: str, body: DeleteBody) -> dict[str, Any]:
        with opened() as s:
            resume_id = s.version(version_id)["resume_id"]
            usage.delete_version(s, version_id, confirmed=body.confirmed)
            remaining = next(r for r in s.resumes() if r["id"] == resume_id)["versions"]
            return full(s, remaining[0]["id"])

    @router.get("/versions/{version_id}/download/{kind}")
    def download(version_id: str, kind: export.Format) -> Response:
        with opened() as s, s.transaction(write=False):
            data = export.build(s, version_id, kind)
            name = export.file_name(s, version_id, kind)
        return Response(
            data,
            media_type="application/pdf" if kind == "pdf" else "text/plain; charset=utf-8",
            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"},
        )

    @router.get("/versions/{version_id}/requests")
    def requests(version_id: str) -> list[dict[str, Any]]:
        with opened() as s:
            return handoff.requests_for(s, version_id)

    @router.post("/versions/{version_id}/ask-ai")
    def ask_ai(version_id: str, body: AskBody) -> dict[str, Any]:
        with opened() as s:
            return handoff.ask_ai(
                s, version_id, body.section_id, body.request, application_id=body.application_id
            )

    @router.get("/review")
    def wording(request_path: str, version_id: str | None = None) -> dict[str, Any]:
        with opened() as s:
            return review.wording_review(s, request_path, version_id)

    @router.post("/review")
    def choose(body: ChoiceBody) -> dict[str, Any]:
        with opened() as s:
            return review.choose(s, body.request_path, body.key, body.choice, body.version_id)

    # ---------- a project's sources and the assistant's bullet edits ----------

    def sources_of(s: Studio, entry_id: str) -> list[dict[str, Any]]:
        rows = []
        for note in s.project_sources(entry_id):
            found = source_passages.read_passages(root, note["source_path"])
            rows.append(
                {
                    "id": note["id"],
                    "label": note["title"],
                    "path": note["source_path"],
                    "link": source_passages.is_link(note["source_path"]),
                    "readable": found["readable"],
                    "reason": found["reason"],
                    "passages": len(found["passages"]),
                }
            )
        return rows

    @router.get("/source-files")
    def source_files() -> list[dict[str, str]]:
        return _source_files(root)

    @router.get("/entries/{entry_id}/sources")
    def project_sources(entry_id: str) -> list[dict[str, Any]]:
        with opened() as s:
            return sources_of(s, entry_id)

    @router.post("/entries/{entry_id}/sources")
    def link_project_source(entry_id: str, body: ProjectSourceBody) -> list[dict[str, Any]]:
        with opened() as s:
            s.link_project_source(entry_id, body.path, body.label)
            return sources_of(s, entry_id)

    @router.post("/entries/{entry_id}/sources/{note_id}/remove")
    def unlink_project_source(entry_id: str, note_id: str) -> list[dict[str, Any]]:
        with opened() as s:
            s.unlink_project_source(entry_id, note_id)
            return sources_of(s, entry_id)

    @router.post("/entries/{entry_id}/contribution")
    def set_contribution(entry_id: str, body: TextBody) -> dict[str, str]:
        with opened() as s:
            s.set_contribution(entry_id, body.text)
        return {"status": "ok"}

    @router.get("/versions/{version_id}/bullets/{bullet_id}/edits")
    def bullet_edit_history(version_id: str, bullet_id: str) -> list[dict[str, Any]]:
        with opened() as s:
            return bullet_edits.edits(s, version_id, bullet_id)

    def chosen_model(source: str | None, model: str | None) -> tuple[str, str]:
        try:
            choice = model_choice.resolve(
                root, provider.status(), provider.models, source=source or None, model=model or None
            )
        except model_choice.ModelChoiceError as exc:
            if exc.problem == "no_connection" and not source:
                raise WorkspaceStateError("Connect AI in Assistant to edit with it.") from None
            raise
        return choice.source, choice.model

    @router.post("/versions/{version_id}/bullets/{bullet_id}/assistant")
    def assistant_edit(version_id: str, bullet_id: str, body: AssistantEditBody) -> dict[str, Any]:
        source, model = chosen_model(body.source, body.model)
        result = bullet_edits.request_edit(
            root,
            provider,
            source=source,
            model=model,
            version_id=version_id,
            bullet_id=bullet_id,
            action=body.action,
            request=body.request,
            base_text=body.base_text,
            source_ids=body.sources,
            application_id=body.application_id or None,
            use_role=body.use_role,
        )
        with opened() as s:
            result["version"] = full(s, version_id)
        return result

    @router.post("/edits/{edit_id}/undo")
    def undo_edit(edit_id: str) -> dict[str, Any]:
        with opened() as s:
            edit = bullet_edits.undo(s, edit_id)
            return {"edit": edit, "version": full(s, edit["version_id"])}

    # ---------- the Assistant tab's conversation: edits apply at once, with Undo ----------

    @router.get("/versions/{version_id}/chat")
    def chat(version_id: str) -> dict[str, Any]:
        return assistant_chat.conversation(root, version_id)

    @router.post("/versions/{version_id}/chat")
    def chat_turn(version_id: str, body: ChatBody) -> dict[str, Any]:
        source, model = chosen_model(body.source, body.model)
        result = assistant_chat.turn(
            root,
            provider,
            source=source,
            model=model,
            version_id=version_id,
            message=body.message,
            application_id=body.application_id or None,
            use_role=body.use_role,
        )
        with opened() as s:
            result["version"] = full(s, result["version_id"])
        return result

    @router.post("/versions/{version_id}/chat/undo")
    def chat_undo(version_id: str, body: ChatUndoBody) -> dict[str, Any]:
        result = assistant_chat.undo(root, version_id, body.turn_id)
        with opened() as s:
            result["version"] = full(s, version_id)
        return result

    # ---------- evidence ----------

    @router.get("/evidence")
    def evidence() -> list[dict[str, Any]]:
        with opened() as s:
            return s.evidence()

    @router.post("/evidence")
    def add_evidence(body: EvidenceBody) -> dict[str, str]:
        with opened() as s:
            return {"id": s.add_evidence(body.title, body.body)}

    @router.post("/evidence/import")
    def import_evidence(body: EvidenceImportBody) -> dict[str, Any]:
        with opened() as s:
            path = secure_workspace_path(s.root, s.root, s.root / body.path, "evidence matrix")
            if not path.is_file():
                raise StudioError(f"{body.path} doesn't exist")
            return {"ids": importer.import_evidence_matrix(s, path, source_label=body.path)}

    @router.post("/evidence/{note_id}/links")
    def link_evidence(note_id: str, body: EvidenceLinkBody) -> dict[str, str]:
        with opened() as s:
            s.link_evidence(note_id, body.kind, body.target_id, linked=body.linked)
            return {"status": "ok"}

    return router
