"""API routes and static files for the local app.

Routes call the same functions as the command line (for example
`check_workspace`), so the app and the CLI can't disagree about the workspace.
FastAPI publishes the response models in its OpenAPI schema. The React app's
TypeScript types live in frontend/src/api.ts.
"""

from __future__ import annotations

import mimetypes
import threading
import time
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from .. import diagnostics, downloads, preparation, search
from ..agent import runs
from ..agent.app_actions import AppActions
from ..agent.model_choice import ModelChoiceError
from ..application_browser import browser_for
from ..check import ERROR, STALE, check_workspace
from ..state import WorkspaceStateError
from ..tools import registered_tools
from ..workspace import agent_files_enabled, set_up_agent_files
from .agent_api import agent_router
from .applications_api import applications_router
from .assistant_api import assistant_router
from .drafting_api import drafting_router
from .personal_details_api import personal_details_router
from .preparation_api import preparation_router
from .profile_api import profile_router, ui_router
from .project_evidence_api import project_evidence_router
from .security import LocalGuard
from .studio_api import studio_router
from .tool_routes import mount_tools

STATIC_DIR = Path(__file__).parent / "static"

# On Windows, Python's mimetypes reads the registry, which can map .js to text/plain;
# browsers refuse to run module scripts served that way.
for _type, _suffix in (("text/javascript", ".js"), ("text/javascript", ".mjs"), ("text/css", ".css")):
    mimetypes.add_type(_type, _suffix)
NOT_BUILT = """<!doctype html><meta charset="utf-8"><title>Student Workspace</title>
<p>The Student Workspace interface is missing. If you installed from source,
build the frontend with <code>npm run build</code> in <code>frontend/</code> and
restart Student Workspace. For an installed app, run its Setup again to repair it.</p>
"""

Status = Literal["ok", "stale", "error"]
_STATUS: dict[int, Status] = {0: "ok", STALE: "stale", ERROR: "error"}

# The app is organized by student task. A section appears when its tool is
# registered in the workspace; the others belong to the core and always appear.
_SECTIONS: tuple[tuple[str, str, str | None], ...] = (
    ("home", "Home", None),
    ("applications", "Applications", None),
    ("resumes", "Résumés", None),
    ("opportunities", "Opportunities", "opportunity-discovery"),
)
# Sections made of their tool's own routes, so they can't work without them.
_ROUTED_TOOLS = frozenset({"opportunity-discovery"})


class Section(BaseModel):
    id: str
    label: str
    path: str
    error: str | None = None


class ToolStatus(BaseModel):
    name: str
    status: Status
    detail: list[str]


class AppBusy(BaseModel):
    busy: bool
    ai_run: bool
    form_filling: bool
    unsaved: str = ""  # where the window has text not saved yet, such as "your cover letter"


class UnsavedBody(BaseModel):
    where: str = Field(max_length=200)


class WorkspaceSettings(BaseModel):
    agent_files: bool


class DiagnosticsSettingBody(BaseModel):
    enabled: bool


class DiagnosticsStatus(BaseModel):
    enabled: bool
    retention_days: int
    cap_mb: int
    total_bytes: int
    application_count: int


class DiagnosticsCleared(DiagnosticsStatus):
    cleared_apps: int
    cleared_bytes: int


class WorkspaceStatus(BaseModel):
    root: str
    version: str
    status: Literal["current", "stale", "error"]
    findings: list[str]
    tools: list[ToolStatus]


def create_app(root: Path, token: str, *, port: int, dev_origins: Iterable[str] = ()) -> FastAPI:
    """The app for one workspace. `token` is the secret in the launch URL."""
    diagnostics.begin_session(root)

    # No /docs page: FastAPI's docs page loads scripts from a CDN, which the
    # content security policy blocks. The schema itself is served locally.
    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        stop_prune = threading.Event()

        def daily_prune() -> None:
            while not stop_prune.wait(diagnostics.PRUNE_INTERVAL_SECONDS):
                with suppress(Exception):
                    diagnostics.prune(root)

        pruner = threading.Thread(target=daily_prune, name="diagnostics-prune", daemon=True)
        pruner.start()
        # Jobs a closed app left running become interrupted; nothing is re-run.
        preparation.recover_in_background(root)
        try:
            yield
        finally:
            stop_prune.set()
            pruner.join(timeout=1.0)
            await run_in_threadpool(browser_for(root).shutdown)

    app = FastAPI(
        title="Student Workspace",
        docs_url=None,
        redoc_url=None,
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )
    app.add_middleware(LocalGuard, token=token, port=port, dev_origins=tuple(dev_origins))

    @app.exception_handler(WorkspaceStateError)
    async def refused(_request: Request, exc: WorkspaceStateError) -> JSONResponse:
        # The store's messages are written for the student; show them as they are.
        if isinstance(exc, ModelChoiceError):
            # The chooser shows the supported alternatives; nothing was sent to the provider.
            return JSONResponse({"detail": str(exc), "model_choice": exc.detail()}, status_code=400)
        return JSONResponse({"detail": str(exc)}, status_code=400)

    app.include_router(applications_router(root))
    app.include_router(studio_router(root))
    app.include_router(project_evidence_router(root))
    actions = AppActions(app, token=token, port=port)
    app.include_router(agent_router(root, actions))
    app.include_router(assistant_router(root, actions))
    app.include_router(personal_details_router(root))
    app.include_router(profile_router(root))
    app.include_router(ui_router(root))
    app.include_router(drafting_router(root))
    app.include_router(preparation_router(root))
    tools = mount_tools(app, root)

    def section_error(tool: str | None) -> str | None:
        if tool not in _ROUTED_TOOLS:
            return tools.get(tool) if tool else None
        return tools.get(tool, "this version of the tool has no section in the app; run Setup again")

    @app.get("/api/sections")
    def sections() -> list[Section]:
        installed = {str(record.get("name")) for record, *_rest in registered_tools(root)}
        return [
            Section(id=key, label=label, path=f"/{key}", error=section_error(tool))
            for key, label, tool in _SECTIONS
            if tool is None or tool in installed
        ]

    refreshed = {"at": 0.0}

    @app.get("/api/search")
    def search_palette(q: str = "", limit: int = 8) -> dict[str, Any]:
        """The search palette's knowledge results: record titles and file paths, no passages.

        The index is refreshed at most every 20 seconds, never on every keystroke.
        """
        if len(q.strip()) < 2:
            return {"records": [], "files": []}
        now = time.monotonic()
        refresh = now - refreshed["at"] > 20
        try:
            found = search.find(root, q[:200], limit=max(1, min(limit, 20)), refresh=refresh)
        except WorkspaceStateError:
            return {"records": [], "files": []}
        if refresh:
            refreshed["at"] = now
        return {
            "records": [
                {key: record.get(key) for key in ("id", "title", "kind", "path")}
                for record in found["records"][:limit]
            ],
            "files": [{"path": item.get("path")} for item in found["evidence"][:limit] if item.get("path")],
        }

    unsaved = {"where": ""}

    @app.post("/api/app/unsaved")
    def set_unsaved(body: UnsavedBody) -> dict[str, bool]:
        unsaved["where"] = body.where
        return {"noted": True}

    @app.get("/api/app/busy")
    def busy() -> AppBusy:
        # Asked by the desktop app before it closes the window.
        ai_run = bool(runs.ACTIVE)
        form_filling = browser_for(root).is_open()
        return AppBusy(
            busy=ai_run or form_filling, ai_run=ai_run, form_filling=form_filling, unsaved=unsaved["where"]
        )

    @app.get("/api/workspace/settings")
    def settings() -> WorkspaceSettings:
        return WorkspaceSettings(agent_files=agent_files_enabled(root))

    @app.post("/api/workspace/agent-files")
    def agent_files() -> WorkspaceSettings:
        set_up_agent_files(root)
        return WorkspaceSettings(agent_files=agent_files_enabled(root))

    @app.post("/api/downloads")
    async def save_download(name: str, request: Request) -> dict[str, str]:
        return {"name": await run_in_threadpool(downloads.save, name, await request.body())}

    @app.post("/api/downloads/show")
    def show_download(name: str) -> dict[str, bool]:
        downloads.show(name)
        return {"shown": True}

    @app.get("/api/workspace/diagnostics")
    def diagnostics_status() -> DiagnosticsStatus:
        return DiagnosticsStatus(**diagnostics.status(root))

    @app.post("/api/workspace/diagnostics")
    def set_diagnostics(body: DiagnosticsSettingBody) -> DiagnosticsStatus:
        return DiagnosticsStatus(**diagnostics.set_enabled(root, body.enabled))

    @app.post("/api/workspace/diagnostics/clear")
    def clear_diagnostics() -> DiagnosticsCleared:
        return DiagnosticsCleared(**diagnostics.clear_all(root))

    @app.get("/api/workspace")
    def workspace() -> WorkspaceStatus:
        # Runs every tool's own check, so this can take a few seconds.
        result = check_workspace(root)
        audit, *tools = result["results"]
        return WorkspaceStatus(
            root=result["workspace"],
            version=result["version"],
            status=result["status"],
            findings=audit["messages"],
            tools=[
                ToolStatus(
                    name=item["name"],
                    status=_STATUS[item["status"]],
                    detail=item["detail"],
                )
                for item in tools
            ],
        )

    _mount_interface(app)
    return app


def _mount_interface(app: FastAPI) -> None:
    """Serve the built React app; any non-API path returns index.html (client-side routing)."""
    index = STATIC_DIR / "index.html"
    if not index.is_file():

        @app.get("/{path:path}", include_in_schema=False)
        def not_built(path: str) -> HTMLResponse:
            _not_an_api_path(path)
            return HTMLResponse(NOT_BUILT)

        return

    app.mount("/assets", StaticFiles(directory=STATIC_DIR / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def interface(path: str) -> FileResponse:
        _not_an_api_path(path)
        return FileResponse(index)


def _not_an_api_path(path: str) -> None:
    if path == "api" or path.startswith("api/"):
        raise HTTPException(status_code=404, detail="no such API route")
