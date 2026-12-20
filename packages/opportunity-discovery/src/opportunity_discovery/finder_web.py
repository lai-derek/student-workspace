"""Routes for finding roles and companies, shared by Opportunities, Outreach and the Assistant."""

from __future__ import annotations

import threading
from datetime import date
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from student_workspace.state import WorkspaceStateError

from . import finder, ideas, skills, web_search
from .finder import Filters, Limits, Mode, SearchRequest


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class InterpretBody(Body):
    text: Annotated[str, StringConstraints(max_length=2000)] = ""


class RunBody(Body):
    text: Annotated[str, StringConstraints(max_length=2000)] = ""
    filters: Filters
    mode: Mode = "local"
    limits: Limits = Limits()
    # The same key from a repeated click returns the run already started.
    client_key: Annotated[str, StringConstraints(max_length=64)] = ""


class SettingsBody(Body):
    external_search: bool


class DismissBody(Body):
    id: str
    dismissed: bool = True


class CompanyUrlBody(Body):
    url: Annotated[str, StringConstraints(max_length=2000)]
    filters: Filters = Field(default_factory=Filters)


class SaveBody(Body):
    run_id: str
    result_id: str
    idea: ideas.Idea | None = None
    expect_revision: int | None = None


class TrackBody(Body):
    skill: Annotated[str, StringConstraints(max_length=60)]
    sources: list[dict[str, Any]] = Field(default_factory=list, max_length=50)


class IdeaBody(Body):
    idea: ideas.Idea
    expect_revision: int


class UndoBody(Body):
    revision: int


class ProposeBody(Body):
    run_id: str
    result_id: str
    requirement: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
    project_id: Annotated[str, StringConstraints(max_length=128)] = ""
    source: str | None = None
    model: str | None = None


def _profile(root: Path) -> dict[str, Any] | None:
    from .screening import load_profile

    try:
        return load_profile(root)
    except WorkspaceStateError:
        return None


def result_of(root: Path, run_id: str, result_id: str) -> dict[str, Any]:
    """A result as the run found it: the client sends IDs, never the result itself."""
    run = finder.read_run(root, run_id)
    for result in run["results"]:
        if result["id"] == result_id:
            return dict(result)
    raise WorkspaceStateError("That result is no longer in this search. Search again.")


def router(root: Path) -> APIRouter:
    api = APIRouter(prefix="/finder")
    started: dict[str, str] = {}
    started_lock = threading.Lock()

    def execute(request: SearchRequest, run: dict[str, Any]) -> None:
        from .fit import approved_projects

        try:
            web_search.run_search(
                root,
                request,
                profile=_profile(root),
                projects=approved_projects(root),
                reader=web_search.safe_reader(root),
                run=run,
            )
        except Exception as exc:  # noqa: BLE001 - the run records the failure; local results stay
            current = finder.read_run(root, run["id"])
            current["status"] = "partial"
            current["sources"].setdefault("web", {}).update({"status": "failed", "detail": str(exc)[:300]})
            finder.write_run(root, current)

    @api.get("/settings")
    def get_settings() -> dict[str, Any]:
        return web_search.settings(root)

    @api.post("/settings")
    def post_settings(body: SettingsBody) -> dict[str, Any]:
        return web_search.set_external_search(root, body.external_search)

    @api.post("/interpret")
    def interpret(body: InterpretBody) -> dict[str, Any]:
        read = finder.interpret(body.text, _profile(root), date.today())
        read["estimate"] = web_search.estimate(Filters(**read["filters"]), Limits())
        read["settings"] = web_search.settings(root)
        return read

    @api.post("/estimate")
    def estimate(body: RunBody) -> dict[str, Any]:
        return web_search.estimate(body.filters, body.limits)

    @api.post("/runs")
    def start(body: RunBody) -> dict[str, Any]:
        from .fit import approved_projects

        with started_lock:
            if body.client_key and body.client_key in started:
                return finder.read_run(root, started[body.client_key])
            request = SearchRequest(text=body.text, filters=body.filters, mode=body.mode, limits=body.limits)
            run = finder.run_local(root, request, profile=_profile(root), projects=approved_projects(root))
            if body.client_key:
                started[body.client_key] = run["id"]
        if body.mode == "combined":
            threading.Thread(
                target=execute, args=(request, run), name="finder-" + run["id"], daemon=True
            ).start()
        return run

    @api.get("/runs/{run_id}")
    def get_run(run_id: str) -> dict[str, Any]:
        return finder.read_run(root, run_id)

    @api.post("/runs/{run_id}/cancel")
    def cancel(run_id: str) -> dict[str, Any]:
        return finder.cancel(root, run_id)

    @api.post("/dismiss")
    def dismiss(body: DismissBody) -> dict[str, Any]:
        finder.set_dismissed(root, body.id, body.dismissed)
        return {"id": body.id, "dismissed": body.dismissed}

    @api.post("/company-url")
    def company_url(body: CompanyUrlBody) -> dict[str, Any]:
        from .fit import approved_projects, explain

        found = web_search.add_company_url(root, body.url, body.filters, web_search.safe_reader(root))
        request = SearchRequest(filters=body.filters.model_copy(update={"kinds": ["company"]}))
        run = finder.new_run(root, request)
        results = [found["company"], *found["roles"]]
        for result in results:
            result["fit"] = explain(result, body.filters, _profile(root), approved_projects(root))
        run.update(
            {
                "status": "done",
                "results": finder.rank(results),
                "sources": {"local": {"status": "skipped"}, "manual": {"status": "ok", "url": body.url}},
            }
        )
        finder.write_run(root, run)
        return run

    @api.get("/runs/{run_id}/skills")
    def run_skills(run_id: str) -> dict[str, Any]:
        return skills.for_run(root, run_id)

    @api.get("/skills")
    def tracked_skills() -> list[dict[str, Any]]:
        return skills.tracked(root)

    @api.post("/skills")
    def track_skill(body: TrackBody) -> dict[str, Any]:
        return skills.track(root, body.skill, body.sources)

    @api.post("/skills/remove")
    def untrack_skill(body: TrackBody) -> list[dict[str, Any]]:
        return skills.untrack(root, body.skill)

    @api.get("/projects")
    def projects() -> list[dict[str, str]]:
        from .fit import approved_projects

        return [{"id": project["id"], "title": project["title"]} for project in approved_projects(root)]

    @api.get("/saved")
    def saved() -> list[dict[str, Any]]:
        return ideas.items(root)

    @api.get("/saved/{identifier}")
    def saved_item(identifier: str) -> dict[str, Any]:
        return ideas.item(root, identifier)

    @api.post("/saved")
    def save(body: SaveBody) -> dict[str, Any]:
        try:
            return ideas.save(
                root,
                result_of(root, body.run_id, body.result_id),
                body.idea,
                expect_revision=body.expect_revision,
            )
        except ideas.StaleSave as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None

    @api.post("/saved/{identifier}/idea")
    def edit(identifier: str, body: IdeaBody) -> dict[str, Any]:
        try:
            return ideas.update_idea(root, identifier, body.idea, body.expect_revision)
        except ideas.StaleSave as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None

    @api.post("/saved/{identifier}/undo")
    def undo(identifier: str, body: UndoBody) -> dict[str, Any]:
        try:
            return ideas.undo(root, identifier, body.revision)
        except ideas.StaleSave as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None

    @api.post("/propose")
    def propose(body: ProposeBody) -> dict[str, Any]:
        from student_workspace.agent import model_choice
        from student_workspace.agent.provider import OpenAI

        from .fit import approved_projects

        result = result_of(root, body.run_id, body.result_id)
        project = next((p for p in approved_projects(root) if p["id"] == body.project_id), None)
        provider = OpenAI(root)
        try:
            choice = model_choice.resolve(
                root, provider.status(), provider.models, source=body.source or None, model=body.model or None
            )
        except model_choice.ModelChoiceError as exc:
            return {"status": "manual", "message": f"{exc} You can write the experiment yourself."}
        return ideas.propose(
            root,
            provider,
            source=choice.source,
            model=choice.model,
            model_origin=choice.origin,
            result=result,
            requirement=body.requirement,
            project=project,
        )

    return api
