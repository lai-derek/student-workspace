"""Student-facing failures shared by preparation and collection evaluation."""

from __future__ import annotations

from collections.abc import Callable
from queue import Empty, Queue
from threading import Thread
from typing import Any, Literal, TypedDict, cast

from .provider import ProviderError

Reason = Literal[
    "provider_error",
    "usage_limit",
    "sign_in_expired",
    "disconnected",
    "bad_source",
    "empty_result",
    "workspace_error",
    "needs_sign_in",
    "human_check",
    "needs_code",
    "call_limit",
    "choose_model",
]


class Failure(TypedDict):
    reason: Reason
    message: str
    actions: list[str]
    retry_after: int | None


_DETAILS: dict[Reason, tuple[str, tuple[str, ...]]] = {
    "provider_error": (
        "The AI service couldn't finish the request. Try again shortly.",
        ("retry", "open_workspace"),
    ),
    "usage_limit": (
        "The AI usage limit was reached. Try again when usage resets.",
        ("retry", "open_workspace"),
    ),
    "sign_in_expired": (
        "The AI sign-in expired or was refused. Reconnect your account.",
        ("reconnect", "open_workspace"),
    ),
    "disconnected": (
        "AI isn't connected. Connect ChatGPT or an API key to continue.",
        ("reconnect", "open_workspace"),
    ),
    "bad_source": (
        "The source couldn't be read. Check the link or add the information yourself.",
        ("edit_source", "fill_myself", "retry"),
    ),
    "empty_result": ("The check succeeded but returned no results.", ("edit_source", "retry")),
    "workspace_error": ("This workspace step couldn't finish.", ("open_workspace", "retry")),
    # The form scout waits for the student in the browser window it left open; Continue goes on.
    "needs_sign_in": (
        "The site asks you to sign in or create an account. Sign in yourself in the browser window "
        "the app opened, then select Continue. The app never types a password.",
        ("continue", "fill_myself"),
    ),
    "human_check": (
        "The site shows a check that only a person can pass. Complete it in the browser window "
        "the app opened, then select Continue.",
        ("continue", "fill_myself"),
    ),
    "needs_code": (
        "The site sent a code to you. Enter it yourself in the browser window the app opened, "
        "then select Continue.",
        ("continue", "fill_myself"),
    ),
    # The saved model is gone, nothing is saved and Sol isn't offered, or the saved connection
    # isn't connected. The message from `model_choice` names the model; Assistant has the chooser.
    "choose_model": (
        "Choose an AI model in Assistant, then retry.",
        ("choose_model", "retry", "open_workspace"),
    ),
    "call_limit": (
        "The scout used its AI calls on this application. Select Continue to allow more.",
        ("continue", "fill_myself"),
    ),
}


def failure(reason: Reason, *, retry_after: int | None = None) -> Failure:
    message, actions = _DETAILS[reason]
    return {"reason": reason, "message": message, "actions": list(actions), "retry_after": retry_after}


def provider_failure(exc: ProviderError) -> Failure:
    message = str(exc).casefold()
    reason: Reason = "provider_error"
    if "usage limit" in message:
        reason = "usage_limit"
    elif exc.status in (401, 403) or "reconnect" in message or "sign-in" in message:
        reason = "sign_in_expired"
    elif (
        "connect chatgpt" in message
        or "connect an openai api key" in message
        or "connection is unavailable" in message
    ):
        reason = "disconnected"
    return failure(reason, retry_after=exc.retry_after)


def choice_failure(exc: Any) -> Failure:
    """A `model_choice.ModelChoiceError` as a pause the student can act on."""
    if getattr(exc, "problem", "") == "no_connection":
        result = failure("disconnected")
    else:
        result = failure("choose_model")
    result["message"] = str(exc) or result["message"]
    return result


def connection_failure(status: dict[str, Any]) -> Failure:
    return failure("sign_in_expired" if status.get("chatgpt_signed_in") else "disconnected")


def bounded_call[T](call: Callable[[], T], timeout: float) -> T:
    """Wait at most timeout seconds. The detached transport can only return a value or exception."""
    result: Queue[tuple[bool, T | BaseException]] = Queue(maxsize=1)

    def invoke() -> None:
        try:
            result.put((True, call()))
        except BaseException as exc:
            result.put((False, exc))

    Thread(target=invoke, name="model-transport", daemon=True).start()
    try:
        ok, value = result.get(timeout=timeout)
    except Empty:
        raise ProviderError("The AI request timed out.") from None
    if not ok:
        assert isinstance(value, BaseException)
        raise value
    return cast(T, value)
