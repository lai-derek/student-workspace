"""The app's requests in the Gemini API's format (streamGenerateContent), and its replies back in the app's.

Format: https://ai.google.dev/api/generate-content. This module sends nothing; `provider.Provider`
does. A Gemini 3 or later tool call carries a `thoughtSignature` that has to come back with it in
the next request, so it travels on the app's copy of the call.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
from typing import Any
from urllib.parse import quote

from .connections import ProviderError
from .pictures import gif_to_png
from .translation import (
    MIN_OUTPUT_TOKENS,
    arguments_of,
    call_item,
    functions,
    in_words,
    message_item,
    output_format,
    schema_for,
    searches_web,
    tool_name,
    turns,
)

API = "https://generativelanguage.googleapis.com/v1beta"
# Google's documented stand-in for a call whose own signature can't be used.
NO_SIGNATURE = "skip_thought_signature_validator"
# Listed beside the text models, but made for something else.
_OTHER_USES = ("image", "tts", "live", "audio", "embedding", "robotics", "computer-use", "omni", "translate")


def headers(key: str) -> dict[str, str]:
    return {"x-goog-api-key": key}


def address(model: str) -> str:
    # The name can be typed by hand, so nothing in it may change the address.
    return f"{API}/models/{quote(model.removeprefix('models/'), safe='')}:streamGenerateContent?alt=sse"


def text_model(entry: dict[str, Any]) -> str | None:
    """The model's name when it writes text, from an entry in the models list."""
    name = str(entry.get("name", "")).removeprefix("models/")
    writes = "generateContent" in (entry.get("supportedGenerationMethods") or [])
    return name if writes and name.startswith("gemini-") and not any(w in name for w in _OTHER_USES) else None


def _digest(arguments: str) -> str:
    return hashlib.sha256(arguments.encode()).hexdigest()


def _early(model: str) -> bool:
    return model.startswith(("gemini-1", "gemini-2"))


def _image(mime: str, data: str) -> dict[str, Any]:
    if mime == "image/gif":  # the one kind the app takes that Gemini doesn't
        try:
            mime, data = "image/png", base64.b64encode(gif_to_png(base64.b64decode(data))).decode()
        except ValueError:
            raise ProviderError("The picture could not be read. Save it as PNG and try again.") from None
    return {"inlineData": {"mimeType": mime, "data": data}}


def _contents(body: dict[str, Any]) -> list[dict[str, Any]]:
    # The call that each result answers: the last one before it with its ID.
    calls: dict[str, dict[str, Any]] = {}
    answered = []
    for item in body["input"]:
        if item.get("type") == "function_call":
            calls[item["call_id"]] = item
        elif item.get("type") == "function_call_output":
            answered.append(calls.get(item["call_id"]) or {"name": "unknown"})
    answering = iter(answered)
    needs_signature = not _early(body["model"])

    def call(item: dict[str, Any]) -> dict[str, Any]:
        own = item.get("gemini") or {}
        made: dict[str, Any] = {
            "functionCall": {
                "name": tool_name(item.get("namespace"), item["name"]),
                "args": arguments_of(item),
                **({"id": item["call_id"]} if own.get("id") else {}),
            }
        }
        if signature := own.get("signature"):
            # A private value taken out of the call means it's no longer what was signed.
            made["thoughtSignature"] = (
                signature if own.get("signed") == _digest(item["arguments"]) else NO_SIGNATURE
            )
        return made

    def result(item: dict[str, Any]) -> dict[str, Any]:
        asked = next(answering)
        own = asked.get("gemini") or {}
        return {
            "functionResponse": {
                "name": tool_name(asked.get("namespace"), asked["name"]),
                "response": {"result": item["output"]},
                **({"id": item["call_id"]} if own.get("id") else {}),
            }
        }

    found = []
    for role, parts in turns(body, text=lambda text: {"text": text}, image=_image, call=call, result=result):
        first = next((part for part in parts if "functionCall" in part), None)
        if needs_signature and role == "assistant" and first is not None:
            first.setdefault("thoughtSignature", NO_SIGNATURE)
        # A tool's results go in a turn of their own, right after the calls.
        results = [part for part in parts if "functionResponse" in part]
        others = [part for part in parts if "functionResponse" not in part]
        found += [
            {"role": "model" if role == "assistant" else "user", "parts": group}
            for group in (results, others)
            if group
        ]
    return found


def payload(body: dict[str, Any], *, plain: bool = False) -> dict[str, Any]:
    """The request. `plain` describes the answer's schema in words and holds no tool call to one, for
    a schema the API refuses."""
    system = str(body.get("instructions") or "")
    schema = output_format(body)
    own = functions(body)
    # Gemini 2.5 takes tools or a schema for the answer, not both.
    held = schema is not None and not plain and not (own and _early(body["model"]))
    # Thoughts are read only to keep the reply moving, so Stop works while the model thinks.
    thinking: dict[str, Any] = {"includeThoughts": True}
    effort = (body.get("reasoning") or {}).get("effort")
    if effort and not _early(body["model"]):
        thinking["thinkingLevel"] = effort
    config: dict[str, Any] = {"thinkingConfig": thinking}
    if limit := body.get("max_output_tokens"):
        config["maxOutputTokens"] = max(limit, MIN_OUTPUT_TOKENS)
    if held:
        config["responseMimeType"] = "application/json"
        config["responseJsonSchema"] = schema_for(schema)
    elif schema is not None:
        system = in_words(system, schema)
    # Projects made since October 2026 keep a log of each request unless it says not to.
    request: dict[str, Any] = {"contents": _contents(body), "generationConfig": config, "store": False}
    if system:
        request["systemInstruction"] = {"parts": [{"text": system}]}
    if searches_web(body):
        request["tools"] = [{"googleSearch": {}}, {"urlContext": {}}]
    elif own:
        request["tools"] = [
            {
                "functionDeclarations": [
                    {
                        "name": name,
                        "description": tool["description"],
                        "parametersJsonSchema": schema_for(tool["parameters"]),
                    }
                    for name, (_namespace, tool) in own.items()
                ]
            }
        ]
        # Validated calls match the tool's schema, as OpenAI's strict tools do.
        mode = "NONE" if body.get("tool_choice") == "none" else "AUTO" if plain else "VALIDATED"
        request["toolConfig"] = {"functionCallingConfig": {"mode": mode}}
    return request


def holds(request: dict[str, Any]) -> bool:
    """Whether the service itself holds the answer to its schema."""
    return "responseJsonSchema" in request["generationConfig"]


class Reader:
    """One streamed reply, put together from its chunks."""

    def __init__(self, body: dict[str, Any]) -> None:
        self.body = body
        self.output: list[dict[str, Any]] = []
        self.written: list[str] = []
        self.stop = ""
        self.blocked = False
        self.usage: dict[str, Any] = {}
        self.suggestions = ""

    def feed(self, _event: str, data: dict[str, Any]) -> str:
        """Take in one chunk and return the text it adds to the answer."""
        self.usage = data.get("usageMetadata") or self.usage
        self.blocked |= bool((data.get("promptFeedback") or {}).get("blockReason"))
        added = ""
        for candidate in (data.get("candidates") or [])[:1]:
            self.stop = candidate.get("finishReason") or self.stop
            entry = (candidate.get("groundingMetadata") or {}).get("searchEntryPoint") or {}
            self.suggestions = str(entry.get("renderedContent") or self.suggestions)
            for part in (candidate.get("content") or {}).get("parts") or []:
                if part.get("thought"):
                    continue
                if call := part.get("functionCall"):
                    self._close()
                    arguments = json.dumps(call.get("args") or {}, ensure_ascii=False)
                    given = call.get("id")
                    own = {"id": bool(given), "signed": _digest(arguments)}
                    if signature := part.get("thoughtSignature"):
                        own["signature"] = signature
                    self.output.append(
                        call_item(
                            self.body,
                            str(call.get("name", "")),
                            given or "call_" + secrets.token_hex(8),
                            arguments,
                            gemini=own,
                        )
                    )
                elif isinstance(part.get("text"), str):
                    self.written.append(part["text"])
                    added += part["text"]
        return added

    def _close(self) -> None:
        if text := "".join(self.written).strip():
            self.output.append(message_item(text))
        self.written.clear()

    def finish(self) -> dict[str, Any]:
        """The reply in the app's format, or ProviderError when it isn't one to use."""
        if self.blocked:
            raise ProviderError("Gemini declined this request. Reword it, or choose another model.")
        if not self.stop:
            raise ProviderError("The Gemini response ended before it completed.")
        if self.stop in {"MAX_TOKENS", "CONTINUATION"}:
            raise ProviderError("Gemini could not complete the request: its answer was cut off.")
        if self.stop in {"MALFORMED_FUNCTION_CALL", "MALFORMED_RESPONSE", "UNEXPECTED_TOOL_CALL"}:
            raise ProviderError("Gemini could not complete the request. Try again.", kind="malformed")
        if self.stop != "STOP":
            raise ProviderError("Gemini declined this request. Reword it, or choose another model.")
        self._close()
        usage = self.usage
        return {
            "output": self.output,
            "usage": {
                "input_tokens": usage.get("promptTokenCount", 0) + usage.get("toolUsePromptTokenCount", 0),
                "output_tokens": usage.get("candidatesTokenCount", 0) + usage.get("thoughtsTokenCount", 0),
            },
            **({"search_suggestions": self.suggestions} if self.suggestions else {}),
        }
