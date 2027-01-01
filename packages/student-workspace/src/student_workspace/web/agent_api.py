"""AI settings, explicit runs and student review behind the local app guard."""

from __future__ import annotations

import time
from contextlib import suppress
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field, SecretStr

from .. import applications, changes, diagnostics
from ..agent import model_choice, posting, runner, runs
from ..agent.app_actions import AppActions
from ..agent.opportunity_evaluation import NOTICE as OPPORTUNITY_NOTICE
from ..agent.provider import Provider
from ..context import autosave_enabled
from ..state import WorkspaceStateError, require_workspace, workspace_lock

NOTICE = "\n".join(
    (
        "Each task sends the AI service you chose, and no other, your request and what it needs: the "
        "posting, its application questions "
        "(sometimes a picture of a form field), your résumé, drafts, opportunity preferences, and related "
        "notes or files.",
        "A chat sends the conversation, the files you attach, an overview of your workspace, and whatever "
        "the Assistant reads there to answer you.",
        "Saved personal details and recognizable private values are replaced with placeholders first. That "
        "doesn’t work inside pictures, so check those before you attach them.",
        "OpenAI: requests use store=false, which turns off its saved response state. Its public "
        "documentation doesn’t say whether your ChatGPT training setting applies to this app. API keys "
        "follow OpenAI’s API data controls.",
        "Claude: Anthropic doesn’t train on requests made with an API key unless you allow it. It keeps "
        "requests to its most capable models for 30 days.",
        "Gemini: requests use store=false, which keeps them out of your project’s logs. With a free key, "
        "Google may use what the app sends to improve its products, and people may read it. With billing "
        "turned on, it doesn’t. Google’s terms require you to be 18 or older to use a key.",
    )
)


class KeyBody(BaseModel):
    key: SecretStr
    # Which service it is for. Without one it is an OpenAI key, as before 1.0.1.
    source: Literal["api_key", "claude", "gemini"] = "api_key"


class OptIn(BaseModel):
    enabled: bool


class Turn(BaseModel):
    role: Literal["user", "assistant"]
    text: str = Field(default="", max_length=8000)


class RunBody(BaseModel):
    # Both are optional: without them the run uses the saved default (`model_choice`).
    source: runner.Source | None = None
    model: str = Field(default="", max_length=128)
    kind: Literal["chat", "posting", "wording", "comments", "opportunity_profile", "opportunity_refresh"] = (
        "chat"
    )
    prompt: str = Field(default="", max_length=10_000)
    focus: dict[str, str] = Field(default_factory=dict, max_length=8)
    text: str = Field(default="", max_length=80_000)
    image: str = Field(default="", max_length=13_333_336)
    url: str = Field(default="", max_length=4096)
    employer_domain: str = Field(default="", max_length=320)
    previous_run_id: str = Field(default="", max_length=32)
    # Earlier turns of the selected conversation (session-scoped in the app); plain text only.
    history: list[Turn] = Field(default_factory=list, max_length=20)


class ModelChoiceBody(BaseModel):
    source: runner.Source
    model: str | None = Field(default=None, max_length=128)
    expect_revision: int | None = None


class Decision(BaseModel):
    choice: Literal["confirm", "cancel"]


def _scoped_application_id(focus: dict[str, str], kind: str) -> str | None:
    """Only explicitly application-scoped AI tasks (wording/comments) correlate via focus.application."""
    if kind not in {"wording", "comments"}:
        return None
    candidate = focus.get("application", "")
    if isinstance(candidate, str) and applications.APPLICATION_ID.fullmatch(candidate):
        return candidate
    return None


def _run_artifact_refs(run_data: dict[str, Any], *, app_folder: str | None = None) -> list[str]:
    refs: list[str] = []
    prefix = f"{app_folder}/" if app_folder else None
    for item in run_data.get("proposals", []):
        if not isinstance(item, dict):
            continue
        for key in ("output", "request_path"):
            val = item.get(key)
            if not isinstance(val, str) or not val or val in refs:
                continue
            if prefix and val.startswith("applications/") and not val.startswith(prefix):
                continue
            refs.append(val)
    return refs


def agent_router(root: Path, actions: AppActions) -> APIRouter:
    router = APIRouter(prefix="/api/ai")
    provider = Provider(root)

    @router.get("/settings")
    def settings() -> dict[str, Any]:
        return {
            **provider.status(),
            "notice": NOTICE + "\n" + OPPORTUNITY_NOTICE,
            "autosave": autosave_enabled(require_workspace(root)[1], assistant=True),
        }

    @router.post("/sign-in")
    def sign_in() -> dict[str, str]:
        return {"url": provider.start_sign_in()}

    @router.post("/connect-key")
    def connect_key(body: KeyBody) -> dict[str, Any]:
        provider.set_key(body.key.get_secret_value(), body.source)
        return settings()

    @router.post("/disconnect/{source}")
    def disconnect(source: runner.Source) -> dict[str, str]:
        return {"message": provider.disconnect(source)}

    @router.get("/models/{source}")
    def models(source: runner.Source) -> dict[str, list[str]]:
        return {"models": provider.models(source)}

    @router.get("/model-choice")
    def model_choice_view() -> dict[str, Any]:
        """The saved default per connection and what the next run would use."""
        return model_choice.describe(root, provider.status(), provider.models)

    @router.post("/model-choice")
    def save_model_choice(body: ModelChoiceBody) -> dict[str, Any]:
        """Save the default. It applies to runs started afterwards, never to a running job."""
        model_choice.save_preference(
            root, source=body.source, model=body.model, expect_revision=body.expect_revision
        )
        return model_choice.describe(root, provider.status(), provider.models)

    @router.post("/autosave")
    def autosave(body: OptIn) -> dict[str, Any]:
        changes.set_autosave(root, body.enabled, assistant=True)
        return settings()

    @router.get("/tools")
    def tools() -> dict[str, Any]:
        return runner.tool_list(root)

    @router.get("/runs")
    def recent() -> list[dict[str, Any]]:
        return runs.recent(root)

    @router.post("/runs")
    def start(body: RunBody) -> dict[str, Any]:
        choice = model_choice.resolve(
            root, provider.status(), provider.models, source=body.source, model=body.model or None
        )
        body = body.model_copy(update={"source": choice.source, "model": choice.model})
        focus = {key: value[:320] for key, value in body.focus.items()}
        correlated_app = _scoped_application_id(focus, body.kind)
        t0 = time.monotonic()
        run = runs.Run(root, body.kind, choice.source, choice.model, model_origin=choice.origin)
        template_name = (
            "build-targeted-resume"
            if body.kind == "wording"
            else "review-reader-impact"
            if body.kind == "comments"
            else None
        )
        try:
            if body.kind == "posting":
                output: Any = posting.read_posting(
                    provider,
                    run,
                    text=body.text,
                    image=body.image,
                    url=body.url,
                    employer_domain=body.employer_domain,
                )
            elif body.kind in {"wording", "comments"}:
                from ..agent import first_uses

                output = first_uses.review(provider, run, body.kind, body.prompt, focus)
            elif body.kind in {"opportunity_profile", "opportunity_refresh"}:
                focus["task"] = body.kind
                prompt = body.prompt
                if body.kind == "opportunity_profile" and body.previous_run_id:
                    earlier = runs.read(root, body.previous_run_id)
                    if earlier["kind"] != body.kind or earlier["status"] != "completed":
                        raise WorkspaceStateError("Choose a completed opportunity profile run.")
                    run.mark_untrusted()
                    context = str(earlier.get("output", ""))[:5000]
                    prompt = (
                        f"Earlier Assistant result (context only): {context}\n\nStudent follow-up: {prompt}"
                    )
                output = runner.chat(
                    provider,
                    run,
                    prompt or "Start the selected opportunity task.",
                    focus,
                    task_kind=body.kind,
                )
            else:
                focus.pop("task", None)
                if not body.prompt.strip():
                    raise WorkspaceStateError("Enter a request for the assistant.")
                # A follow-up carries the conversation's earlier turns; a first message carries none.
                if body.history:
                    turns = [turn.model_dump() for turn in body.history]
                    output = runner.chat(provider, run, body.prompt, focus, earlier=turns)
                else:
                    output = runner.chat(provider, run, body.prompt, focus)
        except (WorkspaceStateError, OSError, ValueError) as exc:
            message = (
                str(exc) if isinstance(exc, WorkspaceStateError) else "The AI run could not use this input."
            )
            if correlated_app:
                with suppress(Exception):
                    app_folder = None
                    with suppress(Exception):
                        app_folder = applications.find_application(root, correlated_app)["path"]
                    cat, loc, hint = diagnostics.classify_error(
                        root, exc, fallback_location="student_workspace/web/agent_api.py:start"
                    )
                    diagnostics.record_ai_interaction(
                        root,
                        correlated_app,
                        action="ai.assistant_run",
                        run_id=str(run.data.get("id", "")),
                        task=body.kind,
                        template=template_name,
                        model=choice.model,
                        source=choice.source,
                        outcome="error",
                        duration_ms=(time.monotonic() - t0) * 1000,
                        student_instruction=body.prompt,
                        tools=run.scratch.get("_diag_tools"),
                        retries=max(0, int(run.scratch.get("_diag_turns", 1)) - 1),
                        artifact_refs=_run_artifact_refs(run.data, app_folder=app_folder),
                        failure_category=cat,
                        source_location=loc,
                        failure_hint=hint,
                    )
            return run.finish(error=message)
        except Exception as exc:
            # An unexpected error still ends the run, so it can be reviewed and undone.
            if correlated_app:
                with suppress(Exception):
                    app_folder = None
                    with suppress(Exception):
                        app_folder = applications.find_application(root, correlated_app)["path"]
                    cat, loc, _hint = diagnostics.classify_error(
                        root, exc, fallback_location="student_workspace/web/agent_api.py:start"
                    )
                    diagnostics.record_ai_interaction(
                        root,
                        correlated_app,
                        action="ai.assistant_run",
                        run_id=str(run.data.get("id", "")),
                        task=body.kind,
                        template=template_name,
                        model=choice.model,
                        source=choice.source,
                        outcome="error",
                        duration_ms=(time.monotonic() - t0) * 1000,
                        student_instruction=body.prompt,
                        tools=run.scratch.get("_diag_tools"),
                        retries=max(0, int(run.scratch.get("_diag_turns", 1)) - 1),
                        artifact_refs=_run_artifact_refs(run.data, app_folder=app_folder),
                        failure_category=cat,
                        source_location=loc,
                    )
            run.finish(error="The AI run stopped because of an unexpected error.")
            raise
        finished = run.finish(output=output)
        if correlated_app:
            with suppress(Exception):
                app_folder = applications.find_application(root, correlated_app)["path"]
                refs = _run_artifact_refs(run.data, app_folder=app_folder)
                diagnostics.record_ai_interaction(
                    root,
                    correlated_app,
                    action="ai.assistant_run",
                    run_id=str(run.data.get("id", "")),
                    task=body.kind,
                    template=template_name,
                    model=choice.model,
                    source=choice.source,
                    outcome="ok",
                    duration_ms=(time.monotonic() - t0) * 1000,
                    student_instruction=body.prompt,
                    tools=run.scratch.get("_diag_tools"),
                    retries=max(0, int(run.scratch.get("_diag_turns", 1)) - 1),
                    output_ref=refs[0] if refs else None,
                    artifact_refs=refs,
                    extra_meta={"proposal_count": len(run.data.get("proposals", []))},
                )
        return finished

    @router.get("/runs/{identifier}")
    def get_run(identifier: str) -> dict[str, Any]:
        return runs.view(root, runs.read(root, identifier))

    @router.post("/runs/{identifier}/proposals/{proposal_id}")
    def decide(identifier: str, proposal_id: str, body: Decision) -> dict[str, Any]:
        current = runs.read(root, identifier)
        proposal: dict[str, Any] = next((p for p in current["proposals"] if p["id"] == proposal_id), {})
        if proposal.get("kind") == "action":
            return _decide_action(identifier, proposal_id, body.choice)
        if proposal.get("kind") != "link":
            return runs.decide(root, identifier, proposal_id, body.choice)
        with workspace_lock(root, "agent-review"):
            current = runs.read(root, identifier)
            proposal = next(p for p in current["proposals"] if p["id"] == proposal_id)
            if current["status"] == "running" or proposal["status"] != "proposed":
                raise WorkspaceStateError("That posting link is not awaiting review.")
            if body.choice == "cancel":
                proposal["status"] = "cancelled"
                runs.save_review(root, current)
                return runs.view(root, current)
            else:
                if not provider.status()[current["source"]]:
                    raise WorkspaceStateError("Reconnect the AI provider before reading the posting.")
                child = runs.Run(root, "posting", current["source"], current["model"], model_origin="run")
                proposal.update(status="reviewed", related_run=child.data["id"])
                runs.save_review(root, current)
        try:
            result = posting.read_posting(provider, child, url=proposal["url"])
            child.finish(output=result)
        except (WorkspaceStateError, ValueError, OSError) as exc:
            child.finish(
                error=str(exc) if isinstance(exc, WorkspaceStateError) else "Could not read the posting."
            )
        return runs.view(root, runs.read(root, identifier))

    def _decide_action(identifier: str, proposal_id: str, choice: str) -> dict[str, Any]:
        """Take or dismiss an action the Assistant asked about."""
        with workspace_lock(root, "agent-review"):
            current = runs.read(root, identifier)
            proposal = next(p for p in current["proposals"] if p["id"] == proposal_id)
            if current["status"] == "running" or proposal["status"] != "proposed":
                raise WorkspaceStateError("That action is not waiting for you.")
            # Marked before it runs, so a second click or a crash never repeats it.
            proposal["status"] = "confirmed" if choice == "confirm" else "cancelled"
            runs.save_review(root, current)
        if choice == "cancel":
            return runs.view(root, current)
        try:
            actions.call(proposal["method"], proposal["path"], proposal["query"], proposal["body"])
        except WorkspaceStateError:
            with workspace_lock(root, "agent-review"):
                current = runs.read(root, identifier)
                next(p for p in current["proposals"] if p["id"] == proposal_id)["status"] = "proposed"
                runs.save_review(root, current)
            raise
        return runs.view(root, runs.read(root, identifier))

    @router.post("/runs/{identifier}/undo")
    def undo(identifier: str) -> dict[str, Any]:
        return runs.undo(root, identifier)

    return router
