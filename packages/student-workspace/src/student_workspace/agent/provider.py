"""The connections to AI services: sign in with ChatGPT, API keys, and one way to ask any of them.

Requests are written once, in OpenAI's Responses format. A Claude or Gemini key's requests are
translated on the way out and their replies on the way back (`claude.py`, `gemini.py`). Only this
module sends anything, and each key goes only to its own service.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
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
from . import claude, gemini
from .connections import KEY_FILES, SERVICES, ProviderError, connected
from .credentials import ConnectionStore
from .translation import answer_text, output_format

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
REGISTRATION = "registration.bin"
# How long a silent connection is kept. The other services can think longer before the first word.
TIMEOUTS = {"OpenAI": 75, "Claude": 180, "Gemini": 180}
# How each service's keys begin, so one pasted in the wrong place is never sent to another service.
_KEY_STARTS = {"claude": ("sk-ant-",), "gemini": ("AIza", "AQ."), "api_key": ("sk-",)}
_KEY_NAMES = {"api_key": "an OpenAI", "claude": "a Claude", "gemini": "a Gemini"}
_SECONDS = re.compile(r"(\d+)(?:\.\d+)?s")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        # Neither bearer credentials nor a request carrying student data may be redirected.
        return None


def _object(value: Any, service: str = "OpenAI") -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ProviderError(f"{service} returned an invalid response.")
    return value


def _error(value: Any, status: int = 0, source: str = "chatgpt") -> ProviderError:
    """What went wrong, in the app's words. A service's own text can quote the request, so none is kept."""
    service = SERVICES[source]
    if isinstance(value, list) and len(value) == 1:  # how Gemini reports an error on a stream
        value = value[0]
    err = value.get("error", value) if isinstance(value, dict) else {}
    err = err if isinstance(err, dict) else {"code": err}
    details = err.get("details")
    code, wait = err.get("code"), None
    if source == "claude":
        code = (details.get("error_code") if isinstance(details, dict) else None) or err.get("type")
    elif source == "gemini":
        code = err.get("status")
        status = status or (err["code"] if isinstance(err.get("code"), int) else 0)
        for item in details if isinstance(details, list) else []:
            if isinstance(item, dict):
                if item.get("reason") == "API_KEY_INVALID":  # reported as 400, not 401
                    status = 401
                if match := _SECONDS.fullmatch(str(item.get("retryDelay", ""))):
                    wait = int(match[1]) + 1
    if status == 402 or code in (
        "subscription_sharing_usage_limit_exceeded",
        "insufficient_quota",
        "billing_error",
        "enforced_spend_limit_reached",
    ):
        message = (
            "Your ChatGPT plan has reached its usage limit. Try again later or use an API key."
            if source == "chatgpt"
            else f"Your {service} API key has reached its usage limit. Check its credit and spending "
            "limit, or use another AI connection."
        )
        return ProviderError(message, kind="usage_limit")
    if status in (401, 403) or code in ("authentication_error", "permission_error"):
        fix = "Reconnect ChatGPT or check your API key." if service == "OpenAI" else "Check your API key."
        return ProviderError(f"{service} refused the connection. {fix}", status, kind="refused")
    if source == "gemini" and code == "FAILED_PRECONDITION":
        return ProviderError(
            "Gemini needs billing turned on for this key's project. Turn it on in Google AI Studio.", status
        )
    if status == 404:
        return ProviderError(f"{service} doesn't offer this model. Choose another in Assistant.", status)
    if status == 429 or code == "rate_limit_error":
        return ProviderError(
            f"{service} rate limited the request. Try again later.", status, retry_after=wait
        )
    if status in (503, 529) or code == "overloaded_error":
        return ProviderError(f"{service} is busy right now. Try again shortly.", status, retry_after=wait)
    suffix = f" (HTTP {status})" if status else ""
    return ProviderError(f"{service} could not complete the request{suffix}.", status)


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


def _open(
    url: str, *, data: bytes | None = None, headers: dict[str, str] | None = None, source: str = "chatgpt"
) -> Any:
    service = SERVICES[source]
    try:
        return build_opener(NoRedirect()).open(
            Request(url, data=data, headers=headers or {}), timeout=TIMEOUTS[service]
        )
    except HTTPError as exc:
        with exc:
            try:
                detail = json.loads(exc.read(16384))
            except ValueError, OSError:
                detail = {}
        error = _error(detail, exc.code, source)
        if exc.headers and (after := _retry_after(exc.headers.get("Retry-After"))) is not None:
            error.retry_after = after
        raise error from None
    except URLError, OSError:
        raise ProviderError(f"Could not reach {service}. Check your connection and try again.") from None


def _json(url: str, *, headers: dict[str, str] | None = None, source: str = "chatgpt") -> dict[str, Any]:
    try:
        with _open(url, headers=headers, source=source) as response:
            return _object(json.load(response), SERVICES[source])
    except (ValueError, OSError) as exc:
        if isinstance(exc, ProviderError):
            raise
        raise ProviderError(f"{SERVICES[source]} returned an unreadable response.") from None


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


class Provider:
    """Every AI connection of this computer's user. `source` names the one to use."""

    def __init__(self, root: Path):
        self.store = ConnectionStore(root)
        self.pending = False
        self._sign_in_url = ""
        self.sign_in_error = ""
        self._sign_in_lock = threading.Lock()
        # Requests a service refused with their schema as a setting, so the next one like it is
        # described in words from the start.
        self._in_words: set[tuple[str, str]] = set()

    def status(self) -> dict[str, Any]:
        """What is connected: one true or false per connection, and `connected` when any is."""
        result: dict[str, Any] = {
            "chatgpt": False,
            "chatgpt_signed_in": False,
            **dict.fromkeys(KEY_FILES, False),
            "pending": self.pending,
        }
        if self.sign_in_error:
            result["error"] = self.sign_in_error
        try:
            record = self.store.read(CHATGPT)
            result["chatgpt_signed_in"] = bool(record.get("access_token"))
            result["chatgpt"] = result["chatgpt_signed_in"] and PLAN_SCOPE in record.get("scopes", [])
            if record.get("access_token") and not result["chatgpt"]:
                result.setdefault(
                    "error", "ChatGPT plan usage was declined. Connect again or use an API key."
                )
        except WorkspaceStateError as exc:
            result["error"] = str(exc)
        for source, name in KEY_FILES.items():
            try:
                result[source] = bool(self.store.read(name).get("key"))
            except WorkspaceStateError as exc:
                # One that can't be read doesn't hide the others.
                result["error"] = str(exc)
        result["connected"] = bool(connected(result))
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

    def set_key(self, key: str, source: str = "api_key") -> None:
        """Check an API key with its service, then save it."""
        key = key.strip()
        if source not in KEY_FILES:
            raise ProviderError("Choose which service the API key is for.")
        if not key or len(key) > 1024 or any(not ch.isascii() or ch.isspace() for ch in key):
            raise ProviderError(f"Enter a valid {SERVICES[source]} API key.")
        belongs = next((name for name, starts in _KEY_STARTS.items() if key.startswith(starts)), source)
        if belongs != source:
            raise ProviderError(
                f"That looks like {_KEY_NAMES[belongs]} API key. Enter it under {SERVICES[belongs]} instead. "
                "It wasn't sent or saved."
            )
        self._models(key, source)
        with self.store.lock():
            self.store.write(KEY_FILES[source], {"key": key})

    def disconnect(self, source: str) -> str:
        with self._sign_in_lock, self.store.lock():
            if source in KEY_FILES:
                self.store.delete(KEY_FILES[source])
                return f"{SERVICES[source]} API key removed from this device."
            if self.pending:
                raise ProviderError("Wait for the ChatGPT sign-in in progress.")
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
        if source in KEY_FILES:
            key = self.store.read(KEY_FILES[source]).get("key")
            if not isinstance(key, str):
                raise ProviderError(f"Connect {_KEY_NAMES[source]} API key first.", kind="disconnected")
            return key
        if source != "chatgpt":
            raise ProviderError("Choose an AI connection.", kind="disconnected")
        initial = self.store.read(CHATGPT)
        if PLAN_SCOPE not in initial.get("scopes", []):
            raise ProviderError("Connect ChatGPT and enable plan usage first.", kind="disconnected")
        if rejected is None and initial["expires_at"] > time.time() + 120:
            return str(initial["access_token"])
        with self.store.lock():
            record = self.store.read(CHATGPT)
            if PLAN_SCOPE not in record.get("scopes", []):
                raise ProviderError("Connect ChatGPT and enable plan usage first.", kind="disconnected")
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
        if source == "claude":
            value = _json(claude.API + "/models?limit=1000", headers=claude.headers(key), source=source)
            return [model["id"] for model in value.get("data", []) if isinstance(model.get("id"), str)]
        if source == "gemini":
            value = _json(gemini.API + "/models?pageSize=1000", headers=gemini.headers(key), source=source)
            return sorted(filter(None, map(gemini.text_model, value.get("models", []))), reverse=True)
        value = _json(API + "/models", headers={"Authorization": f"Bearer {key}"}, source=source)
        if source == "chatgpt":
            return [model["slug"] for model in value.get("models", []) if model.get("visibility") == "list"]
        # The API key endpoint also lists non-Responses models. Users may enter a model ID.
        return sorted(model["id"] for model in value.get("data", []) if isinstance(model.get("id"), str))

    def models(self, source: str) -> list[str]:
        return self._models(self.credential(source), source)

    def respond(
        self, source: str, body: dict[str, Any], on_text: Callable[[str], None] | None = None
    ) -> dict[str, Any]:
        """One model response, in OpenAI's Responses format whichever service gives it. `on_text` gets
        the reply as it's written; raising there stops it."""
        key = self.credential(source)
        if source in ("claude", "gemini"):
            return self._translated(source, key, body, on_text)
        content = json.dumps({**body, "store": False, "stream": True}).encode()
        try:
            return self._respond(key, content, on_text, source)
        except ProviderError as exc:
            if exc.status != 401 or source != "chatgpt":
                raise
            return self._respond(self.credential(source, rejected=key), content, on_text, source)

    def _respond(
        self,
        key: str,
        content: bytes,
        on_text: Callable[[str], None] | None = None,
        source: str = "api_key",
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
                source=source,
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
                        raise _error(item.get("response") or item, source=source)
        except (ValueError, OSError) as exc:
            if isinstance(exc, ProviderError):
                raise
            raise ProviderError("OpenAI returned an unreadable or interrupted response.") from None
        raise ProviderError("The OpenAI response ended before it completed.")

    def _translated(
        self, source: str, key: str, body: dict[str, Any], on_text: Callable[[str], None] | None
    ) -> dict[str, Any]:
        """A response from Claude or Gemini, asked again once where the service says that can help."""
        schema = output_format(body)
        shape = (str(body["model"]), json.dumps([schema, body.get("tools")], sort_keys=True))
        shaped = schema is not None or bool(body.get("tools"))
        plain = shape in self._in_words
        said = False

        def heard(text: str) -> None:
            nonlocal said
            said = said or bool(text)
            if on_text is not None:
                on_text(text)

        for last in (False, True):
            try:
                response = self._stream(source, key, body, heard, plain=plain)
                if plain:
                    self._in_words.add(shape)
                return response
            except ProviderError as exc:
                if plain and exc.kind == "malformed":  # it took the request, so words are the way
                    self._in_words.add(shape)
                # Nothing is asked twice once the student has read part of the answer.
                if last or (said and on_text is not None):
                    raise
                if exc.status == 400 and shaped and not plain:
                    plain = True
                elif exc.kind != "malformed":
                    raise
        raise AssertionError("unreachable")

    def _stream(
        self, source: str, key: str, body: dict[str, Any], heard: Callable[[str], None], *, plain: bool
    ) -> dict[str, Any]:
        """Send one request to Claude or Gemini and read the reply as it's written."""
        service = SERVICES[source]
        module: Any = claude if source == "claude" else gemini
        address = claude.API + "/messages" if source == "claude" else gemini.address(body["model"])
        headers = {
            **module.headers(key),
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
        }
        request = module.payload(body, plain=plain)
        for _pause in range(8):
            reader = module.Reader(body)
            try:
                with _open(
                    address, data=json.dumps(request).encode(), headers=headers, source=source
                ) as reply:
                    for event, item in sse_events(reply):
                        if event == "error" or "error" in item:
                            raise _error(item, source=source)
                        heard(reader.feed(event, item))
            except (ValueError, OSError, KeyError, TypeError, StopIteration) as exc:
                if isinstance(exc, ProviderError):
                    raise
                raise ProviderError(f"{service} returned an unreadable or interrupted response.") from None
            turn = reader.paused() if source == "claude" else None
            if turn is None:
                break
            request["messages"].append(turn)
        result: dict[str, Any] = reader.finish()
        output, schema = result["output"], output_format(body)
        # The last message is the answer, unless the model is still using tools.
        if schema is not None and output and all(item["type"] == "message" for item in output):
            part = output[-1]["content"][0]
            part["text"] = answer_text(part["text"], schema, held=module.holds(request))
            del output[:-1]
        return result
