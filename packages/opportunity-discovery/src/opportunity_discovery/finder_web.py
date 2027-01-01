"""Routes for finding roles and companies, shared by Opportunities, Outreach and the Assistant."""

from __future__ import annotations

import threading
from datetime import date
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints
from student_workspace.state import WorkspaceStateError, typed_url

from . import find_flow, finder, ideas, search_key, skills, web_search
from .finder import Filters, Limits, Mode, SearchRequest


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class InterpretBody(Body):
    text: Annotated[str, StringConstraints(max_length=2000)] = ""


class RunBody(Body):
    text: Annotated[str, StringConstraints(max_length=2000)] = ""
    filters: Filters
    # Fields the student set by hand; they win over the AI's reading of the request.
    edited: list[Literal["location", "term", "interests", "engagement", "level", "other_wants"]] = Field(
        default_factory=list, max_length=6
    )
    # The panel showed what Find sends to AI before this Find.
    notice_seen: bool = False
    mode: Mode = "local"
    limits: Limits = Limits()
    # The same key from a repeated click returns the run already started.
    client_key: Annotated[str, StringConstraints(max_length=64)] = ""


class FollowUpBody(Body):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class ChoicesBody(Body):
    text: Annotated[str, StringConstraints(max_length=1500)] = ""


class SaveSearchBody(Body):
    run_id: str
    name: Annotated[str, StringConstraints(max_length=80)] = ""


class SavedSearchBody(Body):
    weekly: bool | None = None
    max_web_calls: int | None = Field(default=None, ge=1, le=100)
    name: Annotated[str, StringConstraints(max_length=80)] | None = None


class SettingsBody(Body):
    external_search: bool


class KeyBody(Body):
    key: SecretStr


class DismissBody(Body):
    id: str
    dismissed: bool = True
    # Optional; send null to clear a reason chosen earlier. Leaving it out keeps the reason.
    reason: (
        Literal["too-senior", "wrong-field", "too-far", "not-interested-in-company", "too-old", "other"]
        | None
    ) = None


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


def applications_for(root: Path, run: dict[str, Any]) -> dict[str, dict[str, Any]]:
    from student_workspace.applications import for_opportunity, list_applications

    saved = {item["id"]: item for item in ideas.items(root)}
    try:
        listing = list_applications(root)
    except WorkspaceStateError:
        listing = {"applications": [], "problems": []}
    links: dict[str, dict[str, Any]] = {}
    for result in run["results"]:
        item = saved.get(result["id"])
        if result.get("kind") != "role":
            in_outreach = bool((item or {}).get("links", {}).get("outreach_id"))
            links[result["id"]] = {"saved": in_outreach, "board_id": None, "application_id": None}
            continue
        board_id = (item or {}).get("links", {}).get("board_id") or (
            result["id"] if result.get("origin") in {"collected", "added"} else None
        )
        application = for_opportunity(listing, board_id)["application"] if board_id else None
        links[result["id"]] = {
            "saved": item is not None,
            "board_id": (item or {}).get("links", {}).get("board_id"),
            "application_id": application["application_id"]
            if application and application.get("open")
            else None,
        }
    return links


def router(root: Path) -> APIRouter:
    api = APIRouter(prefix="/finder")
    started: dict[str, str] = {}
    started_lock = threading.Lock()

    def execute(request: SearchRequest, run: dict[str, Any], edited: set[str], notice: bool) -> None:
        from student_workspace.agent import runs

        from .fit import approved_projects

        try:
            with runs.active(run["id"]):  # so closing the app asks first
                find_flow.run(
                    root,
                    request,
                    profile=_profile(root),
                    projects=approved_projects(root),
                    reader=web_search.safe_reader(root) if request.mode == "combined" else None,
                    run=run,
                    edited=edited,
                    notice_seen=notice,
                )
        except Exception as exc:  # noqa: BLE001 - the run records the failure; local results stay
            current = finder.read_run(root, run["id"])
            current["status"] = "partial"
            # Only the app's own sentences are for the student; anything else is a program error.
            detail = str(exc)[:300] if isinstance(exc, WorkspaceStateError) else ""
            current["sources"].setdefault("web", {}).update({"status": "failed", "detail": detail})
            finder.write_run(root, current)

    @api.get("/settings")
    def get_settings() -> dict[str, Any]:
        return web_search.settings(root)

    @api.post("/settings")
    def post_settings(body: SettingsBody) -> dict[str, Any]:
        return web_search.set_external_search(root, body.external_search)

    @api.post("/settings/key")
    def save_key(body: KeyBody) -> dict[str, Any]:
        """Save the Exa key on this device, outside the workspace. It's used from the next search on."""
        search_key.save_key(root, body.key.get_secret_value())
        return web_search.set_external_search(root, True)

    @api.post("/settings/key/remove")
    def remove_key() -> dict[str, Any]:
        search_key.remove_key(root)
        return web_search.settings(root)

    @api.post("/settings/key/test")
    def test_key() -> dict[str, Any]:
        return web_search.test_key(root)

    @api.post("/interpret")
    def interpret(body: InterpretBody) -> dict[str, Any]:
        read = finder.interpret(body.text, _profile(root), date.today())
        read["settings"] = web_search.settings(root)
        return read

    @api.post("/runs")
    def start(body: RunBody) -> dict[str, Any]:
        with started_lock:
            if body.client_key and body.client_key in started:
                return finder.read_run(root, started[body.client_key])
            # Find uses web search whenever a key is set up and web search isn't turned off.
            current = web_search.settings(root)
            mode: Mode = "combined" if current["configured"] and current["external_search"] else "local"
            request = SearchRequest(text=body.text, filters=body.filters, mode=mode, limits=body.limits)
            if body.notice_seen:
                web_search.notice_seen(root)
            notice = body.notice_seen or bool(current["ai_notice_seen"])
            # The run opens at once; reading, searching and the review happen beside it.
            run = finder.new_run(root, request)
            run["progress"] = [{"at": run["created_at"], "text": "Reading your request…"}]
            finder.write_run(root, run)
            if body.client_key:
                started[body.client_key] = run["id"]
        threading.Thread(
            target=execute,
            args=(request, run, set(body.edited), notice),
            name="finder-" + run["id"],
            daemon=True,
        ).start()
        return run

    @api.get("/latest")
    def latest() -> dict[str, Any]:
        from . import find_follow_up

        run_id = finder.latest_find(root)
        return {"run": find_follow_up.recovered(root, run_id) if run_id else None}

    @api.get("/runs/{run_id}")
    def get_run(run_id: str) -> dict[str, Any]:
        from . import find_follow_up

        return find_follow_up.recovered(root, run_id)

    @api.get("/runs/{run_id}/applications")
    def run_applications(run_id: str) -> dict[str, Any]:
        """For each role in the run: whether it's saved, and the application started for it, if any."""
        return {"links": applications_for(root, finder.read_run(root, run_id))}

    @api.post("/runs/{run_id}/follow-up")
    def follow_up(run_id: str, body: FollowUpBody) -> dict[str, Any]:
        """Accept a follow-up on a finished search; the answer and any new result arrive in the run."""
        from student_workspace.agent import runs

        from . import find_follow_up
        from .fit import approved_projects

        run = find_follow_up.start(root, run_id, body.text)

        def answer() -> None:
            try:
                find_follow_up.follow_up(
                    root,
                    run_id,
                    body.text,
                    profile=_profile(root),
                    projects=approved_projects(root),
                    reader=web_search.safe_reader(root),
                    pending=True,
                )
            except Exception:  # noqa: BLE001 - the run says the follow-up failed; its results stay
                find_follow_up.give_up(root, finder.read_run(root, run_id), find_follow_up.FAILED_REPLY)
            finally:
                runs.ACTIVE.discard(find_follow_up.key(run_id))

        threading.Thread(target=answer, name="finder-follow-up-" + run_id, daemon=True).start()
        return run

    @api.get("/runs/{run_id}/rounds/{index}")
    def run_round(run_id: str, index: int) -> dict[str, Any]:
        from . import find_follow_up

        return find_follow_up.show_round(root, run_id, index)

    @api.post("/runs/{run_id}/cancel")
    def cancel(run_id: str) -> dict[str, Any]:
        return finder.cancel(root, run_id)

    @api.post("/dismiss")
    def dismiss(body: DismissBody) -> dict[str, Any]:
        if "reason" in body.model_fields_set:
            state = finder.set_dismissed(root, body.id, body.dismissed, body.reason)
        else:
            state = finder.set_dismissed(root, body.id, body.dismissed)
        reason = state.get("dismiss_reasons", {}).get(body.id) or {}
        return {"id": body.id, "dismissed": body.dismissed, "reason": reason.get("reason")}

    @api.post("/company-url")
    def company_url(body: CompanyUrlBody) -> dict[str, Any]:
        from .fit import approved_projects, explain

        found = web_search.add_company_url(
            root, typed_url(body.url), body.filters, web_search.safe_reader(root)
        )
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
    def run_skills(run_id: str, round: int | None = None) -> dict[str, Any]:
        return skills.for_run(root, run_id, round)

    @api.get("/saved-searches")
    def saved_searches() -> list[dict[str, Any]]:
        """Saved searches; opening them also starts the hourly check for due weekly runs."""
        from . import saved_searches as saved

        saved.watch(root)
        return saved.listed(root)

    @api.post("/saved-searches")
    def save_search(body: SaveSearchBody) -> dict[str, Any]:
        from . import saved_searches as saved

        return saved.save(root, body.run_id, body.name)

    @api.post("/saved-searches/{identifier}")
    def update_search(identifier: str, body: SavedSearchBody) -> dict[str, Any]:
        from . import saved_searches as saved

        return saved.update(
            root, identifier, weekly=body.weekly, max_web_calls=body.max_web_calls, name=body.name
        )

    @api.post("/saved-searches/{identifier}/remove")
    def remove_search(identifier: str) -> list[dict[str, Any]]:
        from . import saved_searches as saved

        return saved.remove(root, identifier)

    @api.get("/choices")
    def get_choices() -> dict[str, Any]:
        """The summary of recent choices that guides the AI, as it's sent."""
        from . import choices

        return choices.summary(root)

    @api.post("/choices")
    def correct_choices(body: ChoicesBody) -> dict[str, Any]:
        from . import choices

        return choices.correct(root, body.text)

    @api.post("/choices/clear")
    def clear_choices() -> dict[str, Any]:
        from . import choices

        return choices.clear(root)

    @api.get("/skills/recent")
    def recent_skills() -> dict[str, Any]:
        """Recurring skills across recent searches, each role once."""
        from . import skill_names

        return skill_names.recent(root)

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
        from student_workspace.agent.provider import Provider

        from .fit import approved_projects

        result = result_of(root, body.run_id, body.result_id)
        project = next((p for p in approved_projects(root) if p["id"] == body.project_id), None)
        provider = Provider(root)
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
