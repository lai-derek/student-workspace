"""The AI connections a student can use, and what every one of them has in common.

Four connections reach three services. Everything above `provider.Provider` works in terms of a
connection's name and one request format (OpenAI's Responses API); `claude.py` and `gemini.py`
translate that format for the other two services, so no feature knows which one it is using.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal, get_args

from ..state import WorkspaceStateError

# The names are saved in workspaces ("chatgpt" and "api_key" since 0.12), so they never change.
Source = Literal["chatgpt", "api_key", "claude", "gemini"]
SOURCES: tuple[Source, ...] = get_args(Source)
# The service behind each connection, as error messages name it.
SERVICES: dict[str, str] = {"chatgpt": "OpenAI", "api_key": "OpenAI", "claude": "Claude", "gemini": "Gemini"}
# The connections that use an API key, and the file each key is stored in.
KEY_FILES: dict[str, str] = {
    "api_key": "api-key.bin",
    "claude": "claude-key.bin",
    "gemini": "gemini-key.bin",
}

Kind = Literal["", "usage_limit", "refused", "disconnected", "malformed"]


class ProviderError(WorkspaceStateError):
    """An AI request that didn't work. `kind` says why where the app acts on it: a used-up plan or
    credit, a refused connection, no connection, or an answer the service itself calls malformed."""

    def __init__(
        self, message: str, status: int = 0, *, retry_after: int | None = None, kind: Kind = ""
    ) -> None:
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after
        self.kind = kind


def connected(status: Mapping[str, Any]) -> list[Source]:
    """The connections that can be used now, in the order the app prefers them."""
    return [source for source in SOURCES if status.get(source)]
