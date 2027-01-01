"""Claude and Gemini as the tests' fake AI server plays them, so one suite runs on every connection.

The suites script a model in OpenAI's format and read the requests in it. For the other two services
this module does the opposite of `agent/claude.py` and `agent/gemini.py`, written from the services'
documentation and not from that code:

* `refuse` rejects a request the real API would reject;
* `same` reads what a request asks for and compares it with what the app asked, so a lost message,
  picture, tool or rule fails the test that sent it;
* `stream` writes the scripted answer as the service streams one.
"""

from __future__ import annotations

import json
from typing import Any

MODELS = {
    "chatgpt": "synthetic-model",
    "api_key": "synthetic-model",
    "claude": "claude-sonnet-5-6",
    "gemini": "gemini-3.8-flash",
}
# Another model each fake service lists, and the one used when none is saved.
OTHER = {
    "chatgpt": "synthetic-sol",
    "api_key": "synthetic-sol",
    "claude": "claude-opus-5-6",
    "gemini": "gemini-4-argon",
}
SUGGESTED = {**MODELS, "chatgpt": "synthetic-sol", "api_key": "synthetic-sol"}
KEYS = {
    "api_key": "sk-example-synthetic-only",
    "claude": "sk-ant-example-synthetic-only",
    "gemini": "AIzaExampleSyntheticOnly",
}
SUGGESTIONS = "<div>synthetic suggestions</div>"
_LIMITS = {"minimum", "maximum", "minLength", "maxLength"}


class Refused(Exception):
    """What the service answers with a 400."""


# ---------- schemas ----------


def _objects(schema: Any) -> list[dict[str, Any]]:
    """The schema and every schema inside it."""
    if isinstance(schema, list):
        return [found for item in schema for found in _objects(item)]
    if not isinstance(schema, dict):
        return []
    inner = [*schema.get("properties", {}).values(), schema.get("items"), schema.get("anyOf")]
    return [schema, *(found for item in inner for found in _objects(item))]


def _meaning(schema: Any) -> Any:
    """A schema without the limits a service may not take, and a nullable enum in one spelling."""
    if not isinstance(schema, dict):
        return schema
    if "anyOf" in schema:
        some, null = schema["anyOf"]
        assert null == {"type": "null"}, schema
        rest = {key: value for key, value in schema.items() if key != "anyOf"}
        merged = {**rest, "type": sorted([some["type"], "null"]), "enum": [*some["enum"], None]}
        return _meaning(merged)
    kept: dict[str, Any] = {}
    for key, value in schema.items():
        if key == "properties":
            kept[key] = {name: _meaning(item) for name, item in value.items()}
        elif key == "items":
            kept[key] = _meaning(value)
        elif key == "enum":
            kept[key] = [item for item in value if item is not None] + [None] * (None in value)
        elif key == "type" and isinstance(value, list):
            kept[key] = sorted(value)
        elif key not in _LIMITS:
            kept[key] = value
    return kept


# ---------- what was asked ----------


def _app_asks(body: dict[str, Any]) -> dict[str, Any]:
    """What the app's own request holds, in a form both sides can be compared in."""
    talk: list[tuple[Any, ...]] = []
    for item in body["input"]:
        kind = item.get("type", "message")
        if kind == "function_call":
            name = f"{item['namespace']}__{item['name']}" if item.get("namespace") else item["name"]
            talk.append(("call", name, _loads(item["arguments"])))
        elif kind == "function_call_output":
            talk.append(("result", item["output"]))
        elif kind == "message":
            content = item["content"]
            for part in [{"text": content}] if isinstance(content, str) else content:
                if "image_url" in part:
                    talk.append(("image", *part["image_url"].removeprefix("data:").split(";base64,")))
                elif part["text"].strip():
                    talk.append((item["role"], part["text"]))
    tools: dict[str, Any] = {}
    web = False
    for spec in body.get("tools") or []:
        web |= spec["type"] == "web_search"
        for tool in spec.get("tools", [spec] if spec["type"] == "function" else []):
            name = f"{spec['name']}__{tool['name']}" if spec["type"] == "namespace" else tool["name"]
            tools[name] = (tool["description"], _meaning(tool["parameters"]))
    form = (body.get("text") or {}).get("format") or {}
    return {
        "model": body["model"],
        "talk": talk,
        "tools": tools,
        "web": web,
        "answer": _meaning(form.get("schema")),
        "effort": (body.get("reasoning") or {}).get("effort"),
        "no_tools": bool(tools) and body.get("tool_choice") == "none",
    }


def _loads(arguments: str) -> Any:
    try:
        return json.loads(arguments)
    except ValueError:
        return {"arguments": arguments}


def _in_words(system: str) -> Any:
    """The schema at the end of the instructions, when it was sent in words."""
    _, found, schema = system.partition(
        "It must match this JSON Schema, with every required field present:\n"
    )
    return _meaning(json.loads(schema)) if found else None


def _claude_asks(sent: dict[str, Any]) -> dict[str, Any]:
    talk: list[tuple[Any, ...]] = []
    for turn in sent["messages"]:
        for part in turn["content"]:
            if part["type"] == "text":
                talk.append((turn["role"], part["text"]))
            elif part["type"] == "image":
                talk.append(("image", part["source"]["media_type"], part["source"]["data"]))
            elif part["type"] == "tool_use":
                talk.append(("call", part["name"], part["input"]))
            elif part["type"] == "tool_result":
                talk.append(("result", part["content"]))
    own = [tool for tool in sent.get("tools", []) if "input_schema" in tool]
    output = sent.get("output_config") or {}
    return {
        "model": sent["model"],
        "talk": talk,
        "tools": {tool["name"]: (tool["description"], _meaning(tool["input_schema"])) for tool in own},
        "web": any(tool.get("type", "").startswith("web_search") for tool in sent.get("tools", [])),
        "answer": _meaning((output.get("format") or {}).get("schema")) or _in_words(sent.get("system", "")),
        "effort": output.get("effort"),
        "no_tools": (sent.get("tool_choice") or {}).get("type") == "none",
    }


def _gemini_asks(sent: dict[str, Any], model: str) -> dict[str, Any]:
    talk: list[tuple[Any, ...]] = []
    for turn in sent["contents"]:
        for part in turn["parts"]:
            if "text" in part:
                talk.append(("assistant" if turn["role"] == "model" else "user", part["text"]))
            elif "inlineData" in part:
                talk.append(("image", part["inlineData"]["mimeType"], part["inlineData"]["data"]))
            elif "functionCall" in part:
                talk.append(("call", part["functionCall"]["name"], part["functionCall"]["args"]))
            elif "functionResponse" in part:
                talk.append(("result", part["functionResponse"]["response"]["result"]))
    config = sent["generationConfig"]
    system = sent["systemInstruction"]["parts"][0]["text"] if "systemInstruction" in sent else ""
    declared = [tool for group in sent.get("tools", []) for tool in group.get("functionDeclarations", [])]
    mode = ((sent.get("toolConfig") or {}).get("functionCallingConfig") or {}).get("mode")
    return {
        "model": model,
        "talk": talk,
        "tools": {
            tool["name"]: (tool["description"], _meaning(tool["parametersJsonSchema"])) for tool in declared
        },
        "web": any("googleSearch" in group for group in sent.get("tools", [])),
        "answer": _meaning(config.get("responseJsonSchema")) or _in_words(system),
        "effort": config["thinkingConfig"].get("thinkingLevel"),
        "no_tools": mode == "NONE",
    }


def same(source: str, body: dict[str, Any], sent: dict[str, Any], model: str = "") -> bool:
    """Whether the service was asked what the app asked."""
    asked = _claude_asks(sent) if source == "claude" else _gemini_asks(sent, model)
    system = sent.get("system", "") if source == "claude" else ""
    if source == "gemini" and "systemInstruction" in sent:
        system = sent["systemInstruction"]["parts"][0]["text"]
    talk = [part for part in asked["talk"] if part != ("user", "(Earlier messages are left out.)")]
    return {**asked, "talk": talk} == _app_asks(body) and system.startswith(body.get("instructions") or "")


# ---------- what the real API would refuse ----------


def _need(condition: Any, why: str) -> None:
    if not condition:
        raise Refused(why)


def refuse_claude(headers: Any, sent: dict[str, Any]) -> None:
    """https://platform.claude.com/docs/en/api/messages/create and the structured output rules."""
    known = {
        "model",
        "max_tokens",
        "stream",
        "system",
        "messages",
        "tools",
        "tool_choice",
        "output_config",
        "cache_control",
    }
    _need(set(sent) <= known, f"unknown fields {set(sent) - known}")
    _need(headers.get("anthropic-version") == "2026-10-21", "version")
    _need(sent["max_tokens"] >= 1 and sent["stream"] is True, "max_tokens and stream")
    turns = sent["messages"]
    _need(
        turns and turns[0]["role"] == "user" and turns[-1]["role"] == "user", "starts and ends with the user"
    )
    waiting: list[str] = []
    used = False
    for turn in turns:
        parts = turn["content"]
        _need(parts and all(part["type"] != "text" or part["text"].strip() for part in parts), "empty text")
        if turn["role"] == "user":
            results = [part["tool_use_id"] for part in parts if part["type"] == "tool_result"]
            _need(sorted(results) == sorted(waiting), "each tool_use needs its tool_result next")
            _need([part["type"] for part in parts][: len(results)] == ["tool_result"] * len(results), "order")
            waiting = []
        else:
            waiting = [part["id"] for part in parts if part["type"] == "tool_use"]
            used |= bool(waiting)
            _need(all(isinstance(part.get("input", {}), dict) for part in parts), "input is an object")
    _need(not used or sent.get("tools"), "tools must be defined when tool_use is in the conversation")
    strict = [tool for tool in sent.get("tools", []) if tool.get("strict")]
    _need(len(strict) <= 20, "too many strict tools")
    for tool in sent.get("tools", []):
        _need(len(tool["name"]) <= 64, "tool name")
    held = [tool["input_schema"] for tool in strict]
    if form := (sent.get("output_config") or {}).get("format"):
        _need(set(form) == {"type", "schema"} and form["type"] == "json_schema", "format")
        held.append(form["schema"])
    for schema in _objects(held):
        _need(not _LIMITS & set(schema), "limits aren't supported")
        _need(schema.get("type") != "object" or schema.get("additionalProperties") is False, "extra fields")
        _need(not (isinstance(schema.get("type"), list) and "enum" in schema), "a nullable enum needs anyOf")


def refuse_gemini(sent: dict[str, Any], signatures: dict[str, str]) -> None:
    """https://ai.google.dev/api/generate-content, and the rules on thought signatures."""
    known = {"contents", "systemInstruction", "generationConfig", "tools", "toolConfig", "store"}
    _need(set(sent) <= known, f"unknown fields {set(sent) - known}")
    _need(sent["store"] is False, "requests must not be logged")
    turns = sent["contents"]
    _need(
        turns and turns[0]["role"] == "user" and turns[-1]["role"] == "user", "starts and ends with the user"
    )
    waiting: list[tuple[str, Any]] = []
    for turn in turns:
        parts = turn["parts"]
        _need(parts, "empty turn")
        results = [part["functionResponse"] for part in parts if "functionResponse" in part]
        _need([(item["name"], item.get("id")) for item in results] == waiting, "a response for each call")
        _need(not results or len(results) == len(parts), "responses go in a turn of their own")
        calls = [part for part in parts if "functionCall" in part]
        waiting = [(part["functionCall"]["name"], part["functionCall"].get("id")) for part in calls]
        if calls:
            given = calls[0].get("thoughtSignature")
            _need(given, "Function call is missing a thought_signature")
            own = signatures.get(given)
            real = json.dumps(calls[0]["functionCall"]["args"], sort_keys=True)
            _need(given == "skip_thought_signature_validator" or own == real, "signature of another call")
    for part in (part for turn in turns for part in turn["parts"] if "inlineData" in part):
        _need(part["inlineData"]["mimeType"] in {"image/png", "image/jpeg", "image/webp"}, "picture type")


# ---------- the answer ----------


def _sse(events: list[tuple[str, dict[str, Any]]], *, named: bool) -> bytes:
    return "".join(
        (f"event: {name}\n" if named else "") + f"data: {json.dumps(data)}\n\n" for name, data in events
    ).encode()


def _halves(text: str) -> list[str]:
    middle = len(text) // 2
    return [part for part in (text[:middle], text[middle:]) if part]


def _tool(item: dict[str, Any]) -> str:
    return f"{item['namespace']}__{item['name']}" if item.get("namespace") else str(item["name"])


def _texts(item: dict[str, Any]) -> str:
    return "\n".join(part["text"] for part in item["content"])


def stream_claude(output: list[dict[str, Any]]) -> bytes:
    """https://platform.claude.com/docs/en/build-with-claude/streaming"""
    usage = {"input_tokens": 100, "cache_read_input_tokens": 20, "output_tokens": 1}
    events: list[tuple[str, dict[str, Any]]] = [
        ("message_start", {"message": {"role": "assistant", "content": [], "usage": usage}}),
        ("content_block_start", {"index": 0, "content_block": {"type": "thinking", "thinking": ""}}),
        ("ping", {}),
        ("content_block_delta", {"index": 0, "delta": {"type": "signature_delta", "signature": "abc"}}),
        ("content_block_stop", {"index": 0}),
    ]
    for index, item in enumerate(output, 1):
        if item["type"] == "message":
            start: dict[str, Any] = {"type": "text", "text": ""}
            deltas = [{"type": "text_delta", "text": part} for part in _halves(_texts(item))]
        else:
            start = {"type": "tool_use", "id": item["call_id"], "name": _tool(item), "input": {}}
            deltas = [
                {"type": "input_json_delta", "partial_json": part} for part in _halves(item["arguments"])
            ]
        events += [
            ("content_block_start", {"index": index, "content_block": start}),
            *(("content_block_delta", {"index": index, "delta": delta}) for delta in deltas),
            ("content_block_stop", {"index": index}),
        ]
    stop = "tool_use" if any(item["type"] == "function_call" for item in output) else "end_turn"
    events += [
        ("message_delta", {"delta": {"stop_reason": stop}, "usage": {"output_tokens": 40}}),
        ("message_stop", {}),
    ]
    return _sse([(name, {"type": name, **data}) for name, data in events], named=True)


def stream_gemini(
    output: list[dict[str, Any]], signatures: dict[str, str], *, searched: bool = False
) -> bytes:
    """https://ai.google.dev/gemini-api/docs/text-generation, streaming with alt=sse"""

    def chunk(parts: list[dict[str, Any]], **more: Any) -> tuple[str, dict[str, Any]]:
        return "", {"candidates": [{"content": {"role": "model", "parts": parts}, **more}]}

    events = [chunk([{"text": "Thinking about it.", "thought": True}])]
    first = True
    for item in output:
        if item["type"] == "message":
            events += [chunk([{"text": part}]) for part in _halves(_texts(item))]
            continue
        args = _loads(item["arguments"])
        part: dict[str, Any] = {"functionCall": {"id": item["call_id"], "name": _tool(item), "args": args}}
        if first:
            # Only the first call of a reply is signed.
            part["thoughtSignature"] = f"signed-{len(signatures)}"
            signatures[part["thoughtSignature"]] = json.dumps(args, sort_keys=True)
            first = False
        events.append(chunk([part]))
    name, last = chunk([{"text": ""}], finishReason="STOP")
    if searched:
        last["candidates"][0]["groundingMetadata"] = {"searchEntryPoint": {"renderedContent": SUGGESTIONS}}
    last["usageMetadata"] = {"promptTokenCount": 120, "candidatesTokenCount": 30, "thoughtsTokenCount": 10}
    return _sse([*events, (name, last)], named=False)


def failure(source: str, kind: str) -> tuple[int, Any]:
    """The status and body of an error each service documents."""
    if source == "claude":
        if kind == "limit":
            error = {"type": "billing_error", "message": "Your credit balance is too low."}
            return 402, {"type": "error", "error": error}
        return 401, {
            "type": "error",
            "error": {"type": "authentication_error", "message": "invalid x-api-key"},
        }
    if kind == "limit":
        return 402, {"error": {"code": 402, "status": "FAILED_PRECONDITION", "message": "Out of credit."}}
    reason = {"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": "API_KEY_INVALID"}
    error = {"code": 400, "status": "INVALID_ARGUMENT", "message": "API key not valid.", "details": [reason]}
    return 400, {"error": error}
