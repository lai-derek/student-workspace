"""What `claude.py` and `gemini.py` share: reading the app's requests and checking structured answers.

The app writes every request in OpenAI's Responses format, and OpenAI holds an answer to its JSON
schema exactly. The other services come close: some keywords aren't accepted, some schemas are refused
and have to be described in words, and an enum's capitals may differ. `answer_text` closes that gap,
so the code that asked gets the same thing from each.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

from .connections import ProviderError

NOT_AS_ASKED = "The model did not return the requested fields."
# Thinking counts toward the output limit here, so a budget sized for a short answer would cut it off.
MIN_OUTPUT_TOKENS = 16_000
_FENCE = re.compile(r"\A```(?:json)?\s*\n(.*?)\n?```\Z", re.S)
_DATA_URL = re.compile(r"data:([\w/+.-]+);base64,(.+)", re.S)


def tool_name(namespace: Any, name: Any) -> str:
    """One name for a tool and its namespace, which the other services don't have."""
    return f"{namespace}__{name}" if namespace else str(name)


def functions(body: dict[str, Any]) -> dict[str, tuple[str | None, dict[str, Any]]]:
    """The request's own tools by that one name, each with its namespace."""
    found: dict[str, tuple[str | None, dict[str, Any]]] = {}
    for spec in body.get("tools") or []:
        if spec.get("type") == "namespace":
            for tool in spec["tools"]:
                found[tool_name(spec["name"], tool["name"])] = (spec["name"], tool)
        elif spec.get("type") == "function":
            found[spec["name"]] = (None, spec)
    return found


def searches_web(body: dict[str, Any]) -> bool:
    return any(spec.get("type") == "web_search" for spec in body.get("tools") or [])


def output_format(body: dict[str, Any]) -> dict[str, Any] | None:
    """The JSON schema the answer must match, when the request has one."""
    asked = (body.get("text") or {}).get("format") or {}
    return asked.get("schema") if asked.get("type") == "json_schema" else None


def in_words(instructions: str, schema: dict[str, Any]) -> str:
    """The schema as an instruction, for when the service doesn't take it as a setting."""
    return (
        f"{instructions}\n\nAnswer with one JSON object and nothing else: no introduction and no code "
        f"fence. It must match this JSON Schema, with every required field present:\n{json.dumps(schema)}"
    )


def turns(
    body: dict[str, Any],
    *,
    text: Callable[[str], dict[str, Any]],
    image: Callable[[str, str], dict[str, Any]],
    call: Callable[[dict[str, Any]], dict[str, Any]],
    result: Callable[[dict[str, Any]], dict[str, Any]],
) -> list[tuple[str, list[dict[str, Any]]]]:
    """The conversation as alternating turns, each a role and its parts made by the given functions."""
    found: list[tuple[str, list[dict[str, Any]]]] = []

    def add(role: str, part: dict[str, Any]) -> None:
        if not found:
            if role == "assistant":  # a conversation cut to fit can start with a reply
                found.append(("user", [text("(Earlier messages are left out.)")]))
                found.append((role, [part]))
                return
            found.append((role, [part]))
        elif found[-1][0] == role:
            found[-1][1].append(part)
        else:
            found.append((role, [part]))

    for item in body["input"]:
        kind = item.get("type", "message")
        if kind == "function_call":
            add("assistant", call(item))
        elif kind == "function_call_output":
            add("user", result(item))
        elif kind == "message":
            role = "assistant" if item.get("role") == "assistant" else "user"
            content = item.get("content") or []
            for part in [{"text": content}] if isinstance(content, str) else content:
                if part.get("type") == "input_image":
                    match = _DATA_URL.fullmatch(str(part.get("image_url")))
                    if match is None:
                        raise ProviderError("The picture could not be read.")
                    add(role, image(match[1], match[2]))
                elif isinstance(part.get("text"), str) and part["text"].strip():
                    add(role, text(part["text"]))
    return found


def schema_for(schema: Any, *, drop: frozenset[str] = frozenset()) -> Any:
    """The same schema without the keywords in `drop`, and with a nullable enum written as a choice
    between the enum and null, which both services take."""
    if isinstance(schema, list):
        return [schema_for(item, drop=drop) for item in schema]
    if not isinstance(schema, dict):
        return schema
    changed: dict[str, Any] = {}
    for key, value in schema.items():
        if key == "properties":
            changed[key] = {name: schema_for(item, drop=drop) for name, item in value.items()}
        elif key == "enum":
            changed[key] = value
        elif key not in drop:
            changed[key] = schema_for(value, drop=drop)
    if "enum" in changed and isinstance(changed.get("type"), list) and "null" in changed["type"]:
        kinds = [kind for kind in changed["type"] if kind != "null"]
        about = {key: changed[key] for key in ("title", "description") if key in changed}
        choices = {"type": kinds[0] if len(kinds) == 1 else kinds}
        choices["enum"] = [value for value in changed["enum"] if value is not None]
        return {**about, "anyOf": [choices, {"type": "null"}]}
    return changed


_TYPES: dict[str, Callable[[Any], bool]] = {
    "object": lambda value: isinstance(value, dict),
    "array": lambda value: isinstance(value, list),
    "string": lambda value: isinstance(value, str),
    "boolean": lambda value: isinstance(value, bool),
    "integer": lambda value: isinstance(value, int) and not isinstance(value, bool),
    "number": lambda value: isinstance(value, (int, float)) and not isinstance(value, bool),
    "null": lambda value: value is None,
}


def _fitted(value: Any, schema: dict[str, Any], held: bool) -> Any:
    """The value as the schema has it. One that can't be made to fit raises ValueError, or is left
    as it is when the service itself `held` the answer to the schema."""
    kinds = schema.get("type", [])
    kinds = [kinds] if isinstance(kinds, str) else kinds
    fits = not kinds or any(_TYPES[kind](value) for kind in kinds)
    if fits and "enum" in schema and value not in schema["enum"]:
        same = [
            item
            for item in schema["enum"]
            if isinstance(item, str) and isinstance(value, str) and item.casefold() == value.casefold()
        ]
        if len(same) == 1:
            return same[0]
        fits = False
    if isinstance(value, dict) and set(schema.get("required", [])) - set(value):
        fits = False
    if not fits and not held:
        raise ValueError
    if isinstance(value, dict) and "properties" in schema:
        parts = schema["properties"]
        # A field nobody asked for is left out; it was never part of the answer.
        return {
            key: _fitted(item, parts[key], held) if key in parts else item
            for key, item in value.items()
            if held or key in parts
        }
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        return [_fitted(item, schema["items"], held) for item in value]
    return value


def answer_text(text: str, schema: dict[str, Any], *, held: bool) -> str:
    """A structured answer as JSON that matches the schema.

    A service that `held` the answer to the schema can still write an enum in other capitals. One
    that was only told about the schema can get anything wrong: that raises ProviderError.
    """
    text = text.strip()
    if fenced := _FENCE.fullmatch(text):
        text = fenced[1]
    try:
        return json.dumps(_fitted(json.loads(text), schema, held), ensure_ascii=False)
    except ValueError:
        if held:
            return text
        raise ProviderError(NOT_AS_ASKED, kind="malformed") from None


def message_item(text: str) -> dict[str, Any]:
    return {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": text}]}


def call_item(body: dict[str, Any], name: str, call_id: str, arguments: str, **extra: Any) -> dict[str, Any]:
    """A tool call in the app's format, under the tool's own name and namespace."""
    namespace, tool = functions(body).get(name, (None, {"name": name}))
    return {
        "type": "function_call",
        **({"namespace": namespace} if namespace else {}),
        "name": tool["name"],
        "call_id": call_id,
        "arguments": arguments,
        **extra,
    }


def arguments_of(item: dict[str, Any]) -> dict[str, Any]:
    """A past call's arguments. The privacy filter can leave them as text that is no longer JSON."""
    raw = item.get("arguments") or "{}"
    try:
        value = json.loads(raw)
    except ValueError:
        value = None
    return value if isinstance(value, dict) else {"arguments": raw}
