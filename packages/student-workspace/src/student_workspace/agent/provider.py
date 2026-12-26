"""Sign in with ChatGPT and OpenAI API key access to the Responses API."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from math import ceil
from pathlib import Path
from typing import Any, BinaryIO, cast
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ..state import WorkspaceStateError
from .credentials import ConnectionStore

ISSUER = "https://auth.openai.com"
CONFIG = ISSUER + "/.well-known/openid-configuration"
API = "https://api.openai.com/v1"
AUTHORIZE = ISSUER + "/api/accounts/authorize"
TOKEN = ISSUER + "/api/accounts/oauth/token"
PLAN_SCOPE = "chatgpt.tokens.use.direct"
SCOPES = f"openid profile email offline_access resource.invoke {PLAN_SCOPE}"
CALLBACK = "/auth/callback"
DIGEST_INFO = bytes.fromhex("3031300d060960864801650304020105000420")
CHATGPT = "chatgpt.bin"
API_KEY = "api-key.bin"
REGISTRATION = "registration.bin"


class ProviderError(WorkspaceStateError):
    def __init__(self, message: str, status: int = 0, *, retry_after: int | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        # Neither bearer credentials nor a request carrying student data may be redirected.
        return None


def _object(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ProviderError("OpenAI returned an invalid response.")
    return value


def _error(value: Any, status: int = 0) -> ProviderError:
    if isinstance(value, dict):
        err = value.get("error", value)
        code = err.get("code") if isinstance(err, dict) else err
        if code in ("subscription_sharing_usage_limit_exceeded", "insufficient_quota"):
            return ProviderError(
                "Your ChatGPT plan has reached its usage limit. Try again later or use an API key."
            )
    if status in (401, 403):
        return ProviderError(
            "OpenAI refused the connection. Reconnect ChatGPT or check your API key.", status
        )
    if status == 429:
        return ProviderError("OpenAI rate limited the request. Try again later.", status)
    suffix = f" (HTTP {status})" if status else ""
    return ProviderError(f"OpenAI could not complete the request{suffix}.", status)


def _retry_after(value: str | None) -> int | None:
    if not value:
        return None
    try:
        if value.isascii() and value.isdigit():
            return int(value)
        date = parsedate_to_datetime(value)
        return max(0, ceil((date.replace(tzinfo=date.tzinfo or UTC) - datetime.now(UTC)).total_seconds()))
    except ValueError, OverflowError:
        return None


def _open(url: str, *, data: bytes | None = None, headers: dict[str, str] | None = None) -> Any:
    try:
        return build_opener(NoRedirect()).open(Request(url, data=data, headers=headers or {}), timeout=75)
    except HTTPError as exc:
        with exc:
            try:
                detail = json.loads(exc.read(16384))
            except ValueError, OSError:
                detail = {}
        error = _error(detail, exc.code)
        error.retry_after = _retry_after(exc.headers.get("Retry-After")) if exc.headers else None
        raise error from None
    except URLError, OSError:
        raise ProviderError("Could not reach OpenAI. Check your connection and try again.") from None


def _json(url: str, *, headers: dict[str, str] | None = None) -> dict[str, Any]:
    try:
        with _open(url, headers=headers) as response:
            return _object(json.load(response))
    except (ValueError, OSError) as exc:
        if isinstance(exc, ProviderError):
            raise
        raise ProviderError("OpenAI returned an unreadable response.") from None


def _form(url: str, fields: dict[str, str]) -> dict[str, Any]:
    with _open(
        url, data=urlencode(fields).encode(), headers={"Content-Type": "application/x-www-form-urlencoded"}
    ) as response:
        try:
            content = response.read(65537)
            return _object(json.loads(content)) if content else {}
        except (ValueError, OSError) as exc:
            if isinstance(exc, ProviderError):
                raise
            raise ProviderError("OpenAI returned an unreadable sign-in response.") from None


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _decode(segment: str) -> bytes:
    return base64.b64decode(segment + "=" * (-len(segment) % 4), altchars=b"-_", validate=True)


def _endpoint(config: dict[str, Any], name: str) -> str:
    url = config.get(name)
    if not isinstance(url, str) or not url.startswith(ISSUER + "/"):
        raise ProviderError("OpenAI sign-in metadata has an unexpected endpoint.")
    return url


def validate_id_token(token: str, client_id: str, nonce: str | None) -> dict[str, Any]:
    try:
        encoded_header, encoded_claims, encoded_signature = token.split(".")
        header = _object(json.loads(_decode(encoded_header)))
        claims = _object(json.loads(_decode(encoded_claims)))
        kid = header.get("kid")
        if header.get("alg") != "RS256" or not isinstance(kid, str):
            raise ValueError
        config = _json(CONFIG)
        if config.get("issuer") != ISSUER:
            raise ValueError
        keys = _json(_endpoint(config, "jwks_uri"))["keys"]
        key = next(candidate for candidate in keys if candidate.get("kid") == kid)
        if key.get("kty") != "RSA" or key.get("use", "sig") != "sig":
            raise ValueError
        modulus = int.from_bytes(_decode(key["n"]))
        exponent = int.from_bytes(_decode(key["e"]))
        size = (modulus.bit_length() + 7) // 8
        signature = _decode(encoded_signature)
        number = int.from_bytes(signature)
        if size < 256 or not 3 <= exponent <= 2**32 or len(signature) != size or number >= modulus:
            raise ValueError
        signed = f"{encoded_header}.{encoded_claims}".encode()
        digest = DIGEST_INFO + hashlib.sha256(signed).digest()
        expected = b"\x00\x01" + b"\xff" * (size - len(digest) - 3) + b"\x00" + digest
        if not hmac.compare_digest(pow(number, exponent, modulus).to_bytes(size), expected):
            raise ValueError
        audience = claims.get("aud")
        if isinstance(audience, list):
            if client_id not in audience or (len(audience) > 1 and claims.get("azp") != client_id):
                raise ValueError
        elif audience != client_id:
            raise ValueError
        if (
            claims["iss"] != ISSUER
            or not isinstance(claims["exp"], (int, float))
            or not claims["exp"] > time.time() - 60
            or not isinstance(claims["sub"], str)
            or not claims["sub"]
            or (nonce is not None and claims.get("nonce") != nonce)
        ):
            raise ValueError
    except (KeyError, StopIteration, AttributeError, TypeError, ValueError) as exc:
        if isinstance(exc, ProviderError):
            raise
        raise ProviderError("OpenAI sign-in returned an ID token that could not be verified.") from None
    return claims


def _listen(state: str, result: dict[str, str]) -> HTTPServer:
    class CallbackHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            parsed = urlsplit(self.path)
            callback = parse_qs(parsed.query)
            actual_state = callback.get("state", [])
            if (
                self.headers.get("Host") != f"127.0.0.1:{cast(HTTPServer, self.server).server_port}"
                or parsed.path != CALLBACK
                or len(actual_state) != 1
                or not hmac.compare_digest(actual_state[0].encode(), state.encode())
                or result
            ):
                self.send_error(400, "Invalid sign-in callback")
                return
            result.update({key: values[0] for key, values in callback.items() if len(values) == 1})
            body = b"<p>Return to Student Workspace to see the result of sign-in.</p>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            # The OAuth code appears in the callback URL.
            pass

    server = HTTPServer(("127.0.0.1", 0), CallbackHandler)
    server.timeout = 0.5
    return server


def _tokens(value: dict[str, Any], previous: dict[str, Any]) -> dict[str, Any]:
    access = value.get("access_token")
    refresh = value.get("refresh_token", previous.get("refresh_token"))
    expiry = value.get("expires_in", 3600)
    scope = value.get("scope", " ".join(previous.get("scopes", [])))
    if (
        not isinstance(access, str)
        or not access
        or not isinstance(refresh, str)
        or not refresh
        or type(expiry) is not int
        or expiry <= 0
        or not isinstance(scope, str)
        or str(value.get("token_type", "bearer")).casefold() != "bearer"
    ):
        raise ProviderError("OpenAI did not return a usable ChatGPT connection.")
    return {
        **previous,
        "access_token": access,
        "refresh_token": refresh,
        "expires_at": time.time() + expiry,
        "scopes": scope.split(),
    }


def sse_events(response: BinaryIO) -> Iterator[tuple[str, dict[str, Any]]]:
    event = ""
    lines: list[str] = []
    for raw in response:
        line = raw.decode().rstrip("\r\n")
        if not line:
            if lines and lines != ["[DONE]"]:
                data = _object(json.loads("\n".join(lines)))
                yield event or str(data.get("type", "")), data
            event, lines = "", []
        elif line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            lines.append(line[5:].lstrip())


class OpenAI:
    def __init__(self, root: Path):
        self.store = ConnectionStore(root)
        self.pending = False
        self._sign_in_url = ""
        self.sign_in_error = ""
        self._sign_in_lock = threading.Lock()

    def status(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "chatgpt": False,
            "chatgpt_signed_in": False,
            "api_key": False,
            "pending": self.pending,
        }
        if self.sign_in_error:
            result["error"] = self.sign_in_error
        try:
            record = self.store.read(CHATGPT)
            result["chatgpt_signed_in"] = bool(record.get("access_token"))
            result["chatgpt"] = result["chatgpt_signed_in"] and PLAN_SCOPE in record.get("scopes", [])
            result["api_key"] = bool(self.store.read(API_KEY).get("key"))
            if record.get("access_token") and not result["chatgpt"]:
                result.setdefault(
                    "error", "ChatGPT plan usage was declined. Connect again or use an API key."
                )
        except WorkspaceStateError as exc:
            result["error"] = str(exc)
        return result

    def start_sign_in(self) -> str:
        with self._sign_in_lock:
            if self.pending:
                return self._sign_in_url  # The student closed or lost the page; open the same one.
            with self.store.lock():
                previous = self.store.read(CHATGPT)
                if PLAN_SCOPE in previous.get("scopes", []):
                    raise ProviderError("Disconnect the current ChatGPT session before signing in again.")
                registration = self.store.read(REGISTRATION)
                if "host" not in registration:
                    registration["host"] = f"urn:uuid:{uuid.uuid4()}"
                    self.store.write(REGISTRATION, registration)
            verifier = _b64(secrets.token_bytes(48))
            state = secrets.token_urlsafe(32)
            nonce = secrets.token_urlsafe(32)
            result: dict[str, str] = {}
            listener = _listen(state, result)
            redirect = f"http://127.0.0.1:{listener.server_port}{CALLBACK}"
            client_id = registration.get("client_id", "dynamic_agent_client")
            params = {
                "client_id": client_id,
                "ext_agent_host_id": registration["host"],
                "response_type": "code",
                "redirect_uri": redirect,
                "scope": SCOPES,
                "resource": API,
                "state": state,
                "nonce": nonce,
                "code_challenge_method": "S256",
                "code_challenge": _b64(hashlib.sha256(verifier.encode()).digest()),
            }
            if client_id == "dynamic_agent_client":
                params["agent_name_hint"] = "Student Workspace"
            elif previous.get("access_token"):
                params["prompt"] = "consent"

            def finish() -> None:
                try:
                    with listener:
                        deadline = time.monotonic() + 300
                        while not result and time.monotonic() < deadline:
                            listener.handle_request()
                    if not result.get("code") or "error" in result:
                        raise ProviderError("ChatGPT sign-in was declined or timed out.")
                    issued = result.get("client_id") if client_id == "dynamic_agent_client" else client_id
                    if (
                        not issued
                        or issued == "dynamic_agent_client"
                        or result.get("client_id", issued) != issued
                    ):
                        raise ProviderError("ChatGPT sign-in returned an unexpected client ID.")
                    value = _form(
                        TOKEN,
                        {
                            "grant_type": "authorization_code",
                            "client_id": issued,
                            "code": result["code"],
                            "code_verifier": verifier,
                            "redirect_uri": redirect,
                            "resource": API,
                        },
                    )
                    claims = validate_id_token(str(value.get("id_token", "")), issued, nonce)
                    if registration.get("subject", claims["sub"]) != claims["sub"]:
                        raise ProviderError("ChatGPT returned a different account for this registration.")
                    record = _tokens(value, {"client_id": issued, "subject": claims["sub"]})
                    with self.store.lock():
                        if self.store.read(CHATGPT).get("access_token") != previous.get("access_token"):
                            raise ProviderError(
                                "ChatGPT is already connected in another Student Workspace window."
                            )
                        self.store.write(
                            REGISTRATION,
                            {
                                "host": registration["host"],
                                "client_id": issued,
                                "subject": claims["sub"],
                            },
                        )
                        self.store.write(CHATGPT, record)
                except (WorkspaceStateError, OSError) as exc:
                    self.sign_in_error = (
                        str(exc) if isinstance(exc, WorkspaceStateError) else "ChatGPT sign-in failed."
                    )
                finally:
                    self.pending = False

            self.pending = True
            self.sign_in_error = ""
            threading.Thread(target=finish, name="chatgpt-sign-in", daemon=True).start()
            self._sign_in_url = AUTHORIZE + "?" + urlencode(params)
            return self._sign_in_url

    def set_key(self, key: str) -> None:
        if not key or len(key) > 1024 or any(not ch.isascii() or ch.isspace() for ch in key):
            raise ProviderError("Enter a valid OpenAI API key.")
        self._models(key, "api_key")
        with self.store.lock():
            self.store.write(API_KEY, {"key": key})

    def disconnect(self, source: str) -> str:
        with self._sign_in_lock, self.store.lock():
            if self.pending:
                raise ProviderError("Wait for the ChatGPT sign-in in progress.")
            if source == "api_key":
                self.store.delete(API_KEY)
                return "API key removed from this device."
            self.sign_in_error = ""
            record = self.store.read(CHATGPT)
            if not record:
                return "ChatGPT is disconnected."
            message = "ChatGPT session revoked."
            try:
                endpoint = _endpoint(_json(CONFIG), "revocation_endpoint")
                _form(
                    endpoint,
                    {
                        "token": record["refresh_token"],
                        "token_type_hint": "refresh_token",
                        "client_id": record["client_id"],
                    },
                )
            except ProviderError:
                message = (
                    "Disconnected locally. OpenAI did not confirm revocation. "
                    "Disconnect the app in ChatGPT settings."
                )
            finally:
                self.store.delete(CHATGPT)
            return message

    def credential(self, source: str, *, rejected: str | None = None) -> str:
        if source == "api_key":
            key = self.store.read(API_KEY).get("key")
            if not isinstance(key, str):
                raise ProviderError("Connect an OpenAI API key first.")
            return key
        if source != "chatgpt":
            raise ProviderError("Choose an AI connection.")
        initial = self.store.read(CHATGPT)
        if PLAN_SCOPE not in initial.get("scopes", []):
            raise ProviderError("Connect ChatGPT and enable plan usage first.")
        if rejected is None and initial["expires_at"] > time.time() + 120:
            return str(initial["access_token"])
        with self.store.lock():
            record = self.store.read(CHATGPT)
            if PLAN_SCOPE not in record.get("scopes", []):
                raise ProviderError("Connect ChatGPT and enable plan usage first.")
            if record["access_token"] != (rejected or initial["access_token"]):
                return str(record["access_token"])
            value = _form(
                TOKEN,
                {
                    "grant_type": "refresh_token",
                    "client_id": record["client_id"],
                    "refresh_token": record["refresh_token"],
                    "resource": API,
                },
            )
            updated = _tokens(value, record)
            if value.get("id_token"):
                claims = validate_id_token(value["id_token"], record["client_id"], None)
                if claims["sub"] != record["subject"]:
                    raise ProviderError("ChatGPT refresh returned a different account.")
            self.store.write(CHATGPT, updated)
            if PLAN_SCOPE not in updated["scopes"]:
                raise ProviderError("ChatGPT plan usage is no longer authorized. Reconnect ChatGPT.")
            return str(updated["access_token"])

    def _models(self, key: str, source: str) -> list[str]:
        value = _json(API + "/models", headers={"Authorization": f"Bearer {key}"})
        if source == "chatgpt":
            return [model["slug"] for model in value.get("models", []) if model.get("visibility") == "list"]
        # The API key endpoint also lists non-Responses models. Users may enter a model ID.
        return sorted(model["id"] for model in value.get("data", []) if isinstance(model.get("id"), str))

    def models(self, source: str) -> list[str]:
        return self._models(self.credential(source), source)

    def respond(
        self, source: str, body: dict[str, Any], on_text: Callable[[str], None] | None = None
    ) -> dict[str, Any]:
        """One model response. `on_text` gets the reply as it's written; raising there stops it."""
        key = self.credential(source)
        content = json.dumps({**body, "store": False, "stream": True}).encode()
        try:
            return self._respond(key, content, on_text)
        except ProviderError as exc:
            if exc.status != 401 or source != "chatgpt":
                raise
            return self._respond(self.credential(source, rejected=key), content, on_text)

    def _respond(
        self, key: str, content: bytes, on_text: Callable[[str], None] | None = None
    ) -> dict[str, Any]:
        try:
            with _open(
                API + "/responses",
                data=content,
                headers={
                    "Authorization": f"Bearer {key}",
                    "Content-Type": "application/json",
                    "Accept": "text/event-stream",
                },
            ) as response:
                done: list[Any] = []
                for event, item in sse_events(response):
                    if on_text is not None:
                        delta = item.get("delta") if event == "response.output_text.delta" else ""
                        on_text(delta if isinstance(delta, str) else "")
                    if event == "response.output_item.done":
                        done.append(item.get("item"))
                    if event == "response.completed":
                        completed = _object(item.get("response"))
                        # A ChatGPT sign-in sends the output only as it streams, and an empty list here.
                        return completed if completed.get("output") else {**completed, "output": done}
                    if event in {"response.failed", "response.incomplete", "error"}:
                        raise _error(item.get("response") or item)
        except (ValueError, OSError) as exc:
            if isinstance(exc, ProviderError):
                raise
            raise ProviderError("OpenAI returned an unreadable or interrupted response.") from None
        raise ProviderError("The OpenAI response ended before it completed.")
