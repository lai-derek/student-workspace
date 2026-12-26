"""Everything the student can do in the app, as actions the Assistant can take.

The app's own API is the list of what it can do, so the Assistant uses that instead of a second
set of tools: a feature added to the app is one the Assistant has too. Each call goes through the
same request checks as the student's browser (`web/security.py`) and the same validation.

A few actions aren't the Assistant's to take, whatever a conversation or a document says:

* `never`: credentials, the AI connection, and confirming or sending an application, which needs
  the student's own confirmation of the exact package;
* `ask`: what can't be taken back, or acts outside the app. The student confirms it in the chat.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import MutableMapping
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import quote, urlencode, urlsplit

from starlette.types import ASGIApp

from ..state import WorkspaceStateError

Policy = Literal["allow", "ask", "never"]
METHODS = ("get", "post", "put", "patch", "delete")
_NEVER = re.compile(
    r"^/api/ai/(?!model-choice$)"
    r"|/settings/key(?:/|$)"
    r"|/drafting/(?:confirm|transcript|browser/submit)$"
    r"|^/api/workspace/agent-files$"
    r"|^/api/(?:app|session|ui-preferences)(?:/|$)"
)
_ASK = re.compile(
    r"/(?:delete|forget|clear|discard|disconnect)$"
    r"|/drafting/(?:record|browser/(?:start|open|record))$"
    r"|/submissions$"
    r"|/daily-collection$"
    r"|^/api/workspace/diagnostics$"
)
_NEVER_REASON = (
    "This one is the student's to do in the app: AI connections and keys, and confirming or sending an "
    "application. Tell them where to do it."
)
_MAX_RESPONSE = 5_000_000


@dataclass(frozen=True)
class Action:
    method: str
    path: str
    summary: str
    operation: dict[str, Any]
    pattern: re.Pattern[str]

    @property
    def policy(self) -> Policy:
        if _NEVER.search(self.path):
            return "never"
        if self.method == "DELETE" or (self.method != "GET" and _ASK.search(self.path)):
            return "ask"
        return "allow"


class AppActions:
    def __init__(self, app: Any, *, token: str, port: int):
        self.app = app
        self._token, self._port = token, port
        self._actions: list[Action] | None = None

    def actions(self) -> list[Action]:
        """The app's actions, read from its own API description once every section is mounted."""
        if self._actions is None:
            self._actions = [
                Action(
                    method.upper(),
                    path,
                    str(operation.get("description") or operation.get("summary") or "").split("\n")[0],
                    operation,
                    re.compile(re.sub(r"\\{\w+\\}", "[^/]+", re.escape(path))),
                )
                for path, methods in self.app.openapi()["paths"].items()
                for method, operation in methods.items()
                if method in METHODS
            ]
        return self._actions

    def index(self) -> str:
        """One line per action the Assistant may take, with the names of what it takes."""
        return "\n".join(
            f"{action.method} {action.path} - {action.summary}{self._takes(action)}"
            + (" (asks the student first)" if action.policy == "ask" else "")
            for action in self.actions()
            if action.policy != "never"
        )

    def _takes(self, action: Action) -> str:
        named = [item["name"] for item in action.operation.get("parameters", []) if item["in"] == "query"]
        body = action.operation.get("requestBody", {}).get("content", {}).get("application/json", {})
        schema = body.get("schema", {})
        if name := str(schema.get("$ref", "")).rpartition("/")[2]:
            schema = self.app.openapi()["components"]["schemas"].get(name, {})
        named += schema.get("properties", {})
        return f" ({', '.join(named)})" if named else ""

    def find(self, method: Any, path: Any) -> Action:
        if not isinstance(method, str) or not isinstance(path, str):
            raise WorkspaceStateError("Give an action's method and path.")
        method = method.upper()
        parts = urlsplit(path)
        if (
            parts.scheme
            or parts.netloc
            or parts.query
            or not path.startswith("/api/")
            or ".." in path.split("/")
            or re.search(r"[%\\\s#?]|//", path)
        ):
            raise WorkspaceStateError("Use a path from the list of actions, with its IDs filled in.")
        # The path as listed also names the action, for reading about it before the IDs are known.
        found = [
            a
            for a in self.actions()
            if a.method == method and (a.path == path or a.pattern.fullmatch(path) is not None)
        ]
        if not found:
            raise WorkspaceStateError(f"There is no action {method} {path}.")
        # /runs/recent matches /runs/{id} too: the more exact path is the one the app answers.
        return min(found, key=lambda action: action.path.count("{"))

    def describe(self, method: Any, path: Any) -> dict[str, Any]:
        """What an action takes, with its body's schema written out."""
        action = self.find(method, path)
        schemas = self.app.openapi().get("components", {}).get("schemas", {})

        def written_out(value: Any, depth: int = 0) -> Any:
            if isinstance(value, dict):
                name = str(value.get("$ref", "")).rpartition("/")[2]
                if name:
                    return written_out(schemas.get(name, {}), depth + 1) if depth < 6 else {"type": "object"}
                return {key: written_out(item, depth) for key, item in value.items() if key != "title"}
            if isinstance(value, list):
                return [written_out(item, depth) for item in value]
            return value

        body = action.operation.get("requestBody", {}).get("content", {}).get("application/json", {})
        return {
            "action": f"{action.method} {action.path}",
            "about": action.operation.get("description") or action.summary,
            "parameters": [
                {
                    "name": item["name"],
                    "in": item["in"],
                    "required": item.get("required", False),
                    "schema": written_out(item.get("schema", {})),
                }
                for item in action.operation.get("parameters", [])
            ],
            "body": written_out(body.get("schema")) if body else None,
        }

    def call(self, method: str, path: str, query: dict[str, Any] | None = None, body: Any = None) -> Any:
        """Take an action the way the student's browser would. Returns what the app answered."""
        action = self.find(method, path)
        if action.policy == "never":
            raise WorkspaceStateError(_NEVER_REASON)
        if "{" in path:
            raise WorkspaceStateError("Fill in the IDs in the path first.")
        pairs = [
            (key, item)
            for key, value in (query or {}).items()
            if value is not None
            for item in (value if isinstance(value, list) else [value])
        ]
        encoded = urlencode([(key, str(v).lower() if isinstance(v, bool) else str(v)) for key, v in pairs])
        content = b"" if body is None and action.method == "GET" else json.dumps(body or {}).encode()
        status, kind, data = asyncio.run(self._request(action.method, path, encoded, content))
        if "json" in kind:
            result = json.loads(data) if data else None
        elif kind.startswith("text/") and "html" not in kind:
            result = {"text": data.decode("utf-8", "replace")}
        else:
            result = {"file": kind or "none", "note": "This is a file. Point the student to it in the app."}
        if status >= 400:
            detail = result.get("detail") if isinstance(result, dict) else None
            raise WorkspaceStateError(
                detail if isinstance(detail, str) else f"The app refused this: {json.dumps(detail)[:1500]}"
            )
        return result

    async def _request(self, method: str, path: str, query: str, body: bytes) -> tuple[int, str, bytes]:
        from ..web.security import CSRF_HEADER, cookie_name

        host = f"127.0.0.1:{self._port}"
        headers = {
            "host": host,
            "origin": f"http://{host}",
            "cookie": f"{cookie_name(self._port)}={self._token}",
            CSRF_HEADER.lower(): "1",
            "content-type": "application/json",
            "content-length": str(len(body)),
        }
        scope: dict[str, Any] = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": method,
            "scheme": "http",
            "path": path,
            "raw_path": quote(path).encode(),
            "query_string": query.encode(),
            "root_path": "",
            "headers": [(key.encode(), value.encode()) for key, value in headers.items()],
            "client": ("127.0.0.1", 0),
            "server": ("127.0.0.1", self._port),
        }
        sent = False
        finished = asyncio.Event()
        answer: dict[str, Any] = {"status": 500, "type": "", "body": bytearray()}

        async def receive() -> dict[str, Any]:
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            await finished.wait()
            return {"type": "http.disconnect"}

        async def send(message: MutableMapping[str, Any]) -> None:
            if message["type"] == "http.response.start":
                answer["status"] = message["status"]
                answer["type"] = next(
                    (v.decode() for k, v in message.get("headers", []) if k.lower() == b"content-type"), ""
                )
            elif message["type"] == "http.response.body":
                answer["body"] += message.get("body", b"")
                if len(answer["body"]) > _MAX_RESPONSE:
                    raise WorkspaceStateError("That answer is too large to read at once.")
                if not message.get("more_body"):
                    finished.set()

        app: ASGIApp = self.app
        await app(scope, receive, send)
        return answer["status"], answer["type"], bytes(answer["body"])
