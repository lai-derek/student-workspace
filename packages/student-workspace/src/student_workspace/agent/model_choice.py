"""One saved AI model choice per connection, and the resolver every AI feature uses.

The student picks a connection and a model once, in Assistant. Chat, preparation, the form
scout, drafting, tailoring, résumé import and Studio actions all resolve the model through
`resolve`, in the same order:

1. a permitted explicit choice for this one run (``origin == "run"``);
2. the saved default for the connection (``origin == "saved"``);
3. when nothing is saved, the connection's suggested model if it lists one (``origin ==
   "suggested"``): Sol for OpenAI, the newest Sonnet for Claude, the newest Flash for Gemini.

Anything else needs the student's explicit choice: another model, a
saved model the connection no longer lists, or switching to a different connection than the
saved one (which can change billing). The resolver never falls back to the first listed model.

The preference lives in ``workspace.json`` under ``custom.ai``. Older workspaces have none,
which reads as "nothing saved". Background opportunity evaluation keeps its own budget model.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from ..state import (
    STATE_DIR,
    WorkspaceStateError,
    atomic_json,
    read_json,
    require_workspace,
    utc_now,
    workspace_lock,
)
from .connections import SOURCES, connected

# Sol is the one OpenAI model the app may use without an explicit choice. Identified by suffix so a
# provider's version prefix (gpt-6.2-sol, gpt-6.3-sol) doesn't matter.
SOL_SUFFIX = "-sol"
# A family's released models by version. Previews, dated copies and other variants don't match.
_FAMILIES = {
    "claude-sonnet": re.compile(r"claude-sonnet-(\d+)(?:-(\d{1,2}))?"),
    "claude-haiku": re.compile(r"claude-haiku-(\d+)(?:-(\d{1,2}))?"),
    "gemini-flash": re.compile(r"gemini-(\d+)(?:\.(\d+))?-flash"),
    "gemini-flash-lite": re.compile(r"gemini-(\d+)(?:\.(\d+))?-flash-lite"),
}
SETTINGS_LOCK = "ai-settings"

Origin = Literal["run", "saved", "suggested"]
Problem = Literal["no_connection", "choose_connection", "choose_model", "model_unavailable"]


class ModelChoiceError(WorkspaceStateError):
    """The model can't be resolved without the student. Carries the supported alternatives."""

    def __init__(
        self,
        problem: Problem,
        message: str,
        *,
        source: str | None = None,
        alternatives: list[str] | None = None,
    ) -> None:
        super().__init__(message)
        self.problem = problem
        self.source = source
        self.alternatives = alternatives or []

    def detail(self) -> dict[str, Any]:
        return {
            "problem": self.problem,
            "message": str(self),
            "source": self.source,
            "alternatives": self.alternatives,
        }


@dataclass(frozen=True)
class Choice:
    """The effective connection and model for one started job. Child steps inherit it."""

    source: str
    model: str
    origin: Origin
    notes: list[str] = field(default_factory=list)

    def record(self) -> dict[str, Any]:
        return {"source": self.source, "model": self.model, "origin": self.origin}


def is_sol(model: str) -> bool:
    return model.casefold().endswith(SOL_SUFFIX)


def sol_in(models: list[str]) -> str | None:
    return next((name for name in models if is_sol(name)), None)


def newest(models: list[str], family: str) -> str | None:
    """The newest released model of a family that the connection lists."""
    found = [
        (int(match[1]), int(match[2] or 0), name)
        for name in models
        if (match := _FAMILIES[family].fullmatch(name))
    ]
    return max(found)[2] if found else None


def suggested(source: str, models: list[str]) -> str | None:
    """The model a connection starts with until the student saves one."""
    if source == "claude":
        return newest(models, "claude-sonnet")
    if source == "gemini":
        return newest(models, "gemini-flash")
    return sol_in(models)


def _path(root: Path) -> Path:
    return root / STATE_DIR / "workspace.json"


def preference(root: Path) -> dict[str, Any]:
    """The saved preference: {connection, models: {source: model}, revision, updated_at}."""
    root, metadata = require_workspace(root)
    saved = metadata.get("custom", {}).get("ai", {})
    saved = saved if isinstance(saved, dict) else {}
    models = saved.get("models") if isinstance(saved.get("models"), dict) else {}
    connection = saved.get("connection")
    return {
        "connection": connection if connection in SOURCES else None,
        "models": {
            source: value
            for source, value in (models or {}).items()
            if source in SOURCES and isinstance(value, str) and value.strip()
        },
        "revision": saved.get("revision") if isinstance(saved.get("revision"), int) else 0,
        "updated_at": saved.get("updated_at") if isinstance(saved.get("updated_at"), str) else None,
    }


def save_preference(
    root: Path,
    *,
    source: str,
    model: str | None,
    make_default_connection: bool = True,
    expect_revision: int | None = None,
) -> dict[str, Any]:
    """Save the default model for one connection. `model=None` clears it.

    With `expect_revision`, a save based on an older revision is refused, so a late response
    from an earlier chooser can't overwrite a newer choice.
    """
    if source not in SOURCES:
        raise WorkspaceStateError("Choose one of the AI connections.")
    if model is not None:
        model = model.strip()
        if not model or len(model) > 128:
            raise WorkspaceStateError("Choose a model name under 128 characters.")
    root, _metadata = require_workspace(root)
    with workspace_lock(root, SETTINGS_LOCK):
        path = _path(root)
        metadata = read_json(path, {})
        custom = metadata.setdefault("custom", {})
        if not isinstance(custom, dict):
            raise WorkspaceStateError("workspace custom settings are not an object.")
        raw = custom.get("ai")
        saved: dict[str, Any] = raw if isinstance(raw, dict) else {}
        found = saved.get("revision")
        revision: int = found if isinstance(found, int) else 0
        if expect_revision is not None and expect_revision != revision:
            raise WorkspaceStateError(
                "The model choice changed in another window. Reload Assistant and choose again."
            )
        models = dict(saved.get("models") or {}) if isinstance(saved.get("models"), dict) else {}
        if model is None:
            models.pop(source, None)
        else:
            models[source] = model
        updated: dict[str, Any] = {
            "connection": source if make_default_connection else saved.get("connection"),
            "models": models,
            "revision": revision + 1,
            "updated_at": utc_now(),
        }
        custom["ai"] = updated
        atomic_json(path, metadata)
    return preference(root)


def connection_for(available: Sequence[str], chosen: str | None) -> str:
    """Only a single connected account can be used without an explicit choice."""
    if not available:
        raise ModelChoiceError("no_connection", "AI isn't connected. Connect ChatGPT or an API key.")
    if chosen is None:
        if len(available) == 1:
            return available[0]
        raise ModelChoiceError("choose_connection", "Choose which AI connection to use in Assistant.")
    if chosen not in available:
        raise ModelChoiceError(
            "choose_connection",
            "Your saved AI connection isn't connected. Reconnect it, or choose another connection "
            "in Assistant.",
            source=chosen,
        )
    return chosen


def resolve(
    root: Path,
    status: dict[str, Any],
    list_models: Callable[[str], list[str]],
    *,
    source: str | None = None,
    model: str | None = None,
    saved: dict[str, Any] | None = None,
) -> Choice:
    """The effective connection and model, or `ModelChoiceError` saying what the student must do.

    `saved` is a snapshot of `preference` taken when the job started, so changing the default
    mid-run affects only later runs. `list_models` is the provider's model listing; it is
    called at most once and never sends workspace content.
    """
    saved = saved if saved is not None else preference(root)
    available = connected(status)
    explicit_source = source if source in SOURCES else None
    if available and explicit_source is not None and explicit_source not in available:
        raise ModelChoiceError(
            "no_connection",
            "That AI connection isn't connected any more. Reconnect it or choose another in Assistant.",
            source=explicit_source,
        )
    chosen = connection_for(available, explicit_source or saved.get("connection"))
    explicit_model = (
        model.strip() if model and (explicit_source is None or explicit_source == chosen) else None
    )
    saved_model = (saved.get("models") or {}).get(chosen)
    if explicit_model:
        # An explicit choice for this run is used as given; the provider refuses an unknown one.
        return Choice(chosen, explicit_model, "run")
    models = list_models(chosen)
    if saved_model:
        if saved_model in models or chosen == "api_key":
            return Choice(chosen, saved_model, "saved")
        raise ModelChoiceError(
            "model_unavailable",
            f"Your saved model {saved_model} isn't offered any more. Choose another model in Assistant.",
            source=chosen,
            alternatives=models,
        )
    usual = suggested(chosen, models)
    if usual is not None:
        return Choice(
            chosen, usual, "suggested", notes=[f"Using {usual}. Save a model in Assistant to change it."]
        )
    raise ModelChoiceError(
        "choose_model",
        "Choose a model in Assistant before starting. This connection doesn't offer the default model.",
        source=chosen,
        alternatives=models,
    )


def describe(root: Path, status: dict[str, Any], list_models: Callable[[str], list[str]]) -> dict[str, Any]:
    """What Assistant's chooser shows: the saved preference and what the next run would use."""
    saved = preference(root)
    view: dict[str, Any] = {**saved, "effective": None, "problem": None}
    try:
        view["effective"] = resolve(root, status, list_models, saved=saved).record()
    except ModelChoiceError as exc:
        view["problem"] = exc.detail()
    return view
