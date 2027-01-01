"""The app's requests in the Claude API's format (POST /v1/messages), and its replies back in the app's.

Format: https://platform.claude.com/docs/en/api/messages/create. This module sends nothing;
`provider.Provider` does. Thinking blocks are never sent back: the API accepts a conversation
without them, and rejects one whose earlier turns were redacted after they were written.
"""

from __future__ import annotations

import json
import re
from typing import Any

from .connections import ProviderError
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

API = "https://api.anthropic.com/v1"
VERSION = "2026-10-21"
# The API needs a limit. Every current model can write this much, and only what is written is billed.
MAX_TOKENS = 64_000
MAX_IMAGE = 10_000_000  # base64 characters, per picture
# Not accepted in a schema the answer or a tool call is held to. The app checks these itself.
_UNSUPPORTED = frozenset({"minimum", "maximum", "minLength", "maxLength"})
# Limits on such schemas for Claude 5.5 and earlier; later models have no fixed limit on choices.
_STRICT_TOOLS = 20
_CHOICES = 16
_MODEL = re.compile(r"claude-(?:[a-z]+-)+(\d+)(?:-(\d{1,2}))?(?:-\d{8})?")
# Models from before the effort setting (Opus 4.5 has it, Haiku 4.5 and Sonnet 4.5 don't).
_NO_EFFORT = re.compile(r"claude-(?:\d|(?:haiku|sonnet)-4(?:-5)?(?:-\d{8})?$|opus-4(?:-[01])?(?:-\d{8})?$)")
# The basic versions run no code on the service's side and work with every model.
_WEB_TOOLS = [
    {"type": "web_search_20250305", "name": "web_search", "max_uses": 5},
    {"type": "web_fetch_20250910", "name": "web_fetch", "max_uses": 5},
]


def _choices(schema: Any) -> int:
    """How many places in a schema allow more than one type."""
    if isinstance(schema, list):
        return sum(map(_choices, schema))
    if not isinstance(schema, dict):
        return 0
    here = isinstance(schema.get("type"), list) or "anyOf" in schema
    return here + sum(map(_choices, schema.values()))


def _closed(schema: Any) -> bool:
    """Whether every object in a schema rules out other fields, as a tool held to it must."""
    if isinstance(schema, list):
        return all(map(_closed, schema))
    if not isinstance(schema, dict):
        return True
    if schema.get("type") == "object" and schema.get("additionalProperties") is not False:
        return False
    return all(map(_closed, schema.values()))


def _early(model: str) -> bool:
    match = _MODEL.fullmatch(model)
    return match is None or (int(match[1]), int(match[2] or 0)) <= (5, 5)


def headers(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}", "anthropic-version": VERSION}


def _image(mime: str, data: str) -> dict[str, Any]:
    if len(data) > MAX_IMAGE:
        raise ProviderError("Claude takes pictures up to 7.5 MB. Attach a smaller one.")
    return {"type": "image", "source": {"type": "base64", "media_type": mime, "data": data}}


def payload(body: dict[str, Any], *, plain: bool = False) -> dict[str, Any]:
    """The request. `plain` describes the answer's schema in words and holds no tool call to one, for
    a schema the API refuses."""
    system = str(body.get("instructions") or "")
    schema = output_format(body)
    held = schema is not None and not plain
    if held and _early(body["model"]) and _choices(schema) > _CHOICES:
        held = False
    limit = body.get("max_output_tokens")
    request: dict[str, Any] = {
        "model": body["model"],
        "max_tokens": max(limit, MIN_OUTPUT_TOKENS) if limit else MAX_TOKENS,
        "stream": True,
        "messages": [
            {"role": role, "content": parts}
            for role, parts in turns(
                body,
                text=lambda text: {"type": "text", "text": text},
                image=_image,
                call=lambda item: {
                    "type": "tool_use",
                    "id": item["call_id"],
                    "name": tool_name(item.get("namespace"), item["name"]),
                    "input": arguments_of(item),
                },
                result=lambda item: {
                    "type": "tool_result",
                    "tool_use_id": item["call_id"],
                    "content": item["output"],
                },
            )
        ],
    }
    if schema is not None and not held:
        system = in_words(system, schema)
    if system:
        request["system"] = system
    output: dict[str, Any] = {}
    if held:
        output["format"] = {"type": "json_schema", "schema": schema_for(schema, drop=_UNSUPPORTED)}
    effort = (body.get("reasoning") or {}).get("effort")
    if effort and not _NO_EFFORT.match(body["model"]):
        output["effort"] = effort
    if output:
        request["output_config"] = output
    if searches_web(body):
        request["tools"] = _WEB_TOOLS
    elif own := functions(body):
        choices = sum(_choices(tool["parameters"]) for _, tool in own.values()) + _choices(schema)
        strict = (
            not plain
            and len(own) <= _STRICT_TOOLS
            and choices <= _CHOICES
            and all(_closed(tool["parameters"]) for _, tool in own.values())
        )
        request["tools"] = [
            {
                "name": name,
                "description": tool["description"],
                "input_schema": schema_for(tool["parameters"], drop=_UNSUPPORTED)
                if strict
                else tool["parameters"],
                **({"strict": True} if strict else {}),
            }
            for name, (_namespace, tool) in own.items()
        ]
        if body.get("tool_choice") == "none":
            request["tool_choice"] = {"type": "none"}
        elif body.get("parallel_tool_calls") is False:
            request["tool_choice"] = {"type": "auto", "disable_parallel_tool_use": True}
        # Each step of a task sends the same start again. OpenAI and Gemini reuse it by themselves.
        request["cache_control"] = {"type": "ephemeral"}
    return request


def holds(request: dict[str, Any]) -> bool:
    """Whether the service itself holds the answer to its schema."""
    return "format" in request.get("output_config", {})


class Reader:
    """One streamed reply, put together from its events."""

    def __init__(self, body: dict[str, Any]) -> None:
        self.body = body
        self.blocks: list[dict[str, Any]] = []
        self.stop = ""
        self.ended = False
        self.usage: dict[str, Any] = {}

    def feed(self, event: str, data: dict[str, Any]) -> str:
        """Take in one event and return the text it adds to the answer."""
        if event == "message_start":
            self._count((data.get("message") or {}).get("usage"))
        elif event == "content_block_start":
            self.blocks.append({**data["content_block"], "_index": data["index"]})
        elif event == "content_block_delta":
            block = next(item for item in reversed(self.blocks) if item["_index"] == data["index"])
            delta = data["delta"]
            kind = delta.get("type")
            if kind == "text_delta":
                block["text"] = block.get("text", "") + delta["text"]
                return str(delta["text"])
            if kind == "input_json_delta":
                block["_json"] = block.get("_json", "") + delta["partial_json"]
            elif kind == "thinking_delta":
                block["thinking"] = block.get("thinking", "") + delta["thinking"]
            elif kind == "signature_delta":
                block["signature"] = delta["signature"]
            elif kind == "citations_delta":
                block["citations"] = [*(block.get("citations") or []), delta["citation"]]
        elif event == "message_delta":
            self.stop = str((data.get("delta") or {}).get("stop_reason") or self.stop)
            self._count(data.get("usage"))
        elif event == "message_stop":
            self.ended = True
        return ""

    def _count(self, usage: Any) -> None:
        if isinstance(usage, dict):
            self.usage.update({key: value for key, value in usage.items() if isinstance(value, int)})

    def paused(self) -> dict[str, Any] | None:
        """A web search that needs another request to go on: the reply so far, to send back as it is."""
        if not self.ended or self.stop != "pause_turn":
            return None
        content = []
        for block in self.blocks:
            sent = {key: value for key, value in block.items() if not key.startswith("_")}
            if "_json" in block:
                sent["input"] = json.loads(block["_json"] or "{}")
            content.append(sent)
        return {"role": "assistant", "content": content}

    def finish(self) -> dict[str, Any]:
        """The reply in the app's format, or ProviderError when it isn't one to use."""
        if not self.ended:
            raise ProviderError("The Claude response ended before it completed.")
        if self.stop == "refusal":
            raise ProviderError("Claude declined this request. Reword it, or choose another model.")
        if self.stop == "schema_enforcement_failed":
            raise ProviderError("Claude could not complete the request. Try again.", kind="malformed")
        if self.stop in {"max_tokens", "model_context_window_exceeded", "pause_turn"}:
            raise ProviderError("Claude could not complete the request: its answer was cut off.")
        output: list[dict[str, Any]] = []
        written: list[str] = []

        def close() -> None:
            if text := "".join(written).strip():
                output.append(message_item(text))
            written.clear()

        for block in self.blocks:
            kind = block["type"]
            if kind == "text":
                written.append(block.get("text", ""))
            elif kind == "tool_use" and self.stop == "tool_use":
                close()
                arguments = block.get("_json") or json.dumps(block.get("input") or {})
                output.append(call_item(self.body, block["name"], block["id"], arguments))
            elif kind.endswith("_tool_result"):
                written.clear()  # what it said before searching isn't the answer
        close()
        cached = ("cache_creation_input_tokens", "cache_read_input_tokens")
        return {
            "output": output,
            "usage": {
                "input_tokens": sum(self.usage.get(key, 0) for key in ("input_tokens", *cached)),
                "output_tokens": self.usage.get("output_tokens", 0),
            },
        }
