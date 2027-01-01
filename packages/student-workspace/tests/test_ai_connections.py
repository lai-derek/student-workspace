"""Every AI connection from connecting to disconnecting, and what the app sends each service.

Most tests here run on all four connections. The other suites that ask a model run on one at a time
(see test_ai_foundation).
"""

from __future__ import annotations

import base64
import io
import json
import struct
import zipfile
import zlib
from email.message import Message
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest

import ai_services
import test_ai_foundation as foundation
import test_assistant as assistant_tests
from student_workspace import form_widget
from student_workspace.agent import claude, failures, gemini, model_choice, pictures, provider, translation
from student_workspace.agent.connections import KEY_FILES, SERVICES, SOURCES, ProviderError
from student_workspace.agent.opportunity_evaluation import OpportunityEvaluator, budget_model
from student_workspace.agent.privacy import Redactor, clean_text
from student_workspace.recovery import backup_workspace
from test_ai_foundation import APP, HEADERS, MODEL, call, client, connect, message, post

root, wire = foundation.root, foundation.wire
SCHEMA = {
    "type": "object",
    "properties": {
        "fit": {"type": ["string", "null"], "enum": ["Strong", "Weak", None]},
        "years": {"type": "integer", "minimum": 0, "maximum": 9},
    },
    "required": ["fit", "years"],
    "additionalProperties": False,
}


@pytest.fixture(params=SOURCES)
def source(request, monkeypatch):
    monkeypatch.setitem(MODEL, "source", request.param)
    monkeypatch.setitem(MODEL, "model", ai_services.MODELS[request.param])
    return request.param


def structured_body(model, **more):
    form = {"type": "json_schema", "strict": True, "name": "fit", "schema": SCHEMA}
    return {
        "model": model,
        "instructions": "Judge it.",
        "input": [{"role": "user", "content": "A role."}],
    } | {
        "text": {"format": form},
        **more,
    }


# ---------- connecting ----------


def test_a_connection_is_made_checked_chosen_used_and_removed(root, wire, source, tmp_path):
    api = client(root)
    connect(api)
    settings = api.get(APP + "/settings").json()
    assert [name for name in SOURCES if settings[name]] == [source] and settings["connected"]
    listed = api.get(f"{APP}/models/{source}").json()["models"]
    assert MODEL["model"] in listed and ai_services.OTHER[source] in listed
    saved = post(api, APP + "/model-choice", {"source": source, "model": ai_services.OTHER[source]})
    assert saved["effective"] == {"source": source, "model": ai_services.OTHER[source], "origin": "saved"}

    wire.output.append([call("read_file", {"path": "knowledge/PROFILE.md"}, 7)])
    wire.output.append(message("Your profile is short."))
    run = post(api, APP + "/runs", {"prompt": "Read my profile"})
    assert run["status"] == "completed" and run["output"] == "Your profile is short."
    first, second = wire.calls
    key = ai_services.KEYS.get(source, foundation.API_KEY)
    assert first[0] == second[0] == f"Bearer {key}" and first[1]["store"] is False
    # The file's text went back as the result of that call.
    asked, result = second[1]["input"][-2:]
    assert asked["call_id"] == result["call_id"] and "Profile" in result["output"]

    folder = provider.Provider(root).store.folder
    assert all(key.encode() not in path.read_bytes() for path in folder.iterdir() if path.is_file())
    backup_workspace(root, tmp_path / "backup.zip", kind="full")
    with zipfile.ZipFile(tmp_path / "backup.zip") as archive:
        assert all(key.encode() not in archive.read(name) for name in archive.namelist())

    post(api, f"{APP}/disconnect/{source}")
    settings = api.get(APP + "/settings").json()
    assert not settings["connected"] and not any(settings[name] for name in SOURCES)
    refused = api.post(APP + "/runs", json={"prompt": "Hi"}, headers=HEADERS)
    assert refused.status_code == 400 and refused.json()["model_choice"]["problem"] == "no_connection"
    assert len(wire.calls) == 2


def test_two_keys_without_a_saved_choice_wait_for_the_student(root, wire):
    api = client(root)
    evaluator = OpportunityEvaluator(root)
    for name in ("gemini", "claude"):
        post(api, APP + "/connect-key", {"key": ai_services.KEYS[name], "source": name})
        if name == "gemini":
            assert api.get(APP + "/model-choice").json()["effective"]["source"] == "gemini"
            assert evaluator.available()

    view = api.get(APP + "/model-choice").json()
    assert view["effective"] is None and view["problem"]["problem"] == "choose_connection"
    refused = post(api, APP + "/runs", {"prompt": "Hello"}, status=400)
    assert refused["model_choice"]["problem"] == "choose_connection"
    assert not evaluator.available()
    assert evaluator.connection_failure()["message"] == view["problem"]["message"]
    with pytest.raises(ProviderError, match="unavailable"):
        evaluator.evaluate({})
    assert not wire.calls

    saved = post(api, APP + "/model-choice", {"source": "gemini", "model": None})
    assert saved["effective"]["source"] == "gemini"
    wire.output.append(message({"assessment": "promising", "reason": "It fits."}))
    evaluator.evaluate({"public_posting": {"title": "Role"}})
    assert wire.calls[-1][1]["model"] == "gemini-3.5-flash-lite"


def test_keys_are_kept_apart(root, wire):
    api = client(root)
    for name in KEY_FILES:
        post(api, APP + "/connect-key", {"key": ai_services.KEYS[name], "source": name})
    assert len(wire.gets) == 3
    connections = provider.Provider(root)
    # A damaged key is reported and hides none of the others.
    (connections.store.folder / KEY_FILES["claude"]).write_bytes(b"damaged")
    status = connections.status()
    assert status["api_key"] and status["gemini"] and not status["claude"] and "error" in status
    post(api, APP + "/disconnect/claude")
    status = api.get(APP + "/settings").json()
    assert status["api_key"] and status["gemini"] and "error" not in status


@pytest.mark.parametrize(
    ("box", "belongs"),
    [(box, belongs) for box in KEY_FILES for belongs in KEY_FILES if box != belongs],
)
def test_a_key_in_the_wrong_box_is_never_sent(root, wire, box, belongs):
    api = client(root)
    body = {"key": ai_services.KEYS[belongs], "source": box}
    detail = post(api, APP + "/connect-key", body, status=400)["detail"]
    assert SERVICES[belongs] in detail and body["key"] not in detail
    assert not wire.gets and not api.get(APP + "/settings").json()["connected"]


def test_a_key_the_service_refuses_is_not_saved(root, monkeypatch):
    for name in ("claude", "gemini"):
        status, body = ai_services.failure(name, "unauthorized")
        monkeypatch.setattr(provider, "build_opener", refusing(status, body))
        with pytest.raises(ProviderError, match=f"{SERVICES[name]} refused the connection") as refused:
            provider.Provider(root).set_key(ai_services.KEYS[name], name)
        assert refused.value.kind == "refused"
    assert not provider.Provider(root).status()["connected"]


def test_what_1_0_0_saved_still_works(root, wire):
    """A key, a sign-in and a model choice from before there were other services."""
    old = provider.Provider(root).store
    with old.lock():
        old.write("api-key.bin", {"key": ai_services.KEYS["api_key"]})
        old.write("chatgpt.bin", foundation.CHATGPT_RECORD)
    path = root / ".student-workspace" / "workspace.json"
    metadata = json.loads(path.read_text(encoding="utf-8"))
    metadata.setdefault("custom", {})["ai"] = {
        "connection": "api_key",
        "models": {"api_key": "synthetic-model", "chatgpt": "synthetic-sol"},
        "revision": 4,
        "updated_at": "2026-12-20T00:00:00Z",
    }
    path.write_text(json.dumps(metadata), encoding="utf-8")
    api = client(root)
    settings = api.get(APP + "/settings").json()
    assert settings["chatgpt"] and settings["api_key"] and not settings["claude"] and not settings["gemini"]
    choice = api.get(APP + "/model-choice").json()
    assert choice["effective"] == {"source": "api_key", "model": "synthetic-model", "origin": "saved"}
    assert choice["models"]["chatgpt"] == "synthetic-sol" and choice["revision"] == 4
    # A window left open during the update still connects an OpenAI key without naming the service.
    assert post(api, APP + "/connect-key", {"key": ai_services.KEYS["api_key"]})["api_key"]
    # Another service's key changes neither the connection nor the model in use.
    post(api, APP + "/connect-key", {"key": ai_services.KEYS["claude"], "source": "claude"})
    assert api.get(APP + "/model-choice").json() == choice


# ---------- when something goes wrong ----------


def refusing(status, body, **headers):
    """An opener whose every request gets this error."""
    given = Message()
    for name, value in headers.items():
        given[name.replace("_", "-")] = value

    def fail(request, timeout):
        raise HTTPError(request.full_url, status, "", given, io.BytesIO(json.dumps(body).encode()))

    return lambda *_handlers: SimpleNamespace(open=fail)


@pytest.mark.parametrize(
    ("scripted", "reason"), [("limit", "usage_limit"), ("unauthorized", "sign_in_expired")]
)
def test_a_used_up_or_refused_connection_reads_the_same(root, wire, source, scripted, reason):
    api = client(root)
    connect(api)
    if source == "chatgpt" and scripted == "unauthorized":
        wire.output.append(scripted)  # a sign-in is refreshed once first
    wire.output.append(scripted)
    run = post(api, APP + "/runs", {**MODEL, "prompt": "Hi"})
    assert run["status"] == "error" and not run["proposals"]
    assert ("usage limit" if scripted == "limit" else "refused the connection") in run["error"]
    others = {"OpenAI", "Claude", "Gemini"} - {SERVICES[source]}
    assert not any(name in run["error"] for name in others)
    kind = "usage_limit" if scripted == "limit" else "refused"
    assert failures.provider_failure(ProviderError(run["error"], kind=kind))["reason"] == reason


@pytest.mark.parametrize(
    ("name", "status", "error", "said", "wait"),
    [
        ("claude", 529, {"type": "overloaded_error"}, "Claude is busy", 7),
        ("claude", 429, {"type": "rate_limit_error"}, "Claude rate limited", 7),
        (
            "claude",
            429,
            {"type": "rate_limit_error", "details": {"error_code": "enforced_spend_limit_reached"}},
            "usage limit",
            7,
        ),
        ("claude", 404, {"type": "not_found_error"}, "doesn't offer this model", 7),
        ("gemini", 503, {"status": "UNAVAILABLE"}, "Gemini is busy", 7),
        ("gemini", 400, {"status": "FAILED_PRECONDITION"}, "needs billing", 7),
        ("api_key", 429, {"code": "insufficient_quota"}, "OpenAI API key has reached its usage limit", 7),
    ],
)
def test_errors_name_the_service_and_keep_nothing_it_said(root, monkeypatch, name, status, error, said, wait):
    body = {"error": {**error, "message": "quoted private request"}}
    monkeypatch.setattr(provider, "build_opener", refusing(status, body, Retry_After="7"))
    monkeypatch.setattr(provider.Provider, "credential", lambda *_args, **_more: "synthetic")
    with pytest.raises(ProviderError, match=said) as raised:
        provider.Provider(root).respond(name, structured_body("claude-sonnet-5-6"))
    assert "private" not in str(raised.value) and raised.value.retry_after == wait


def test_gemini_says_how_long_to_wait_in_its_own_way(root, monkeypatch):
    details = [{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "34.07s"}]
    body = [{"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "details": details}}]
    monkeypatch.setattr(provider, "build_opener", refusing(429, body))
    monkeypatch.setattr(provider.Provider, "credential", lambda *_args, **_more: "synthetic")
    with pytest.raises(ProviderError, match="Gemini rate limited") as raised:
        provider.Provider(root).models("gemini")
    assert raised.value.retry_after == 35


# ---------- one request at a time ----------


class Service:
    """A service that answers with these streams, in order, or refuses with an int's status."""

    def __init__(self, monkeypatch, *answers):
        self.answers, self.sent = list(answers), []
        monkeypatch.setattr(provider.Provider, "credential", lambda *_args, **_more: "synthetic")
        monkeypatch.setattr(provider, "build_opener", lambda *_handlers: SimpleNamespace(open=self.open))

    def open(self, request, timeout):
        self.sent.append(json.loads(request.data))
        answer = self.answers.pop(0)
        if isinstance(answer, int):
            raise HTTPError(request.full_url, answer, "", Message(), io.BytesIO(b"{}"))
        return io.BytesIO(answer)


def answer(name, text):
    if name == "claude":
        return ai_services.stream_claude(message(text))
    return ai_services.stream_gemini(message(text), {})


BOTH = pytest.mark.parametrize("name", ["claude", "gemini"])


@BOTH
def test_a_structured_answer_is_held_to_its_schema(root, monkeypatch, name):
    service = Service(monkeypatch, answer(name, {"fit": "strong", "years": 3}))
    response = provider.Provider(root).respond(name, structured_body(ai_services.MODELS[name]))
    # A service can write an enum in other capitals; the app's code never sees that.
    assert json.loads(response["output"][0]["content"][0]["text"]) == {"fit": "Strong", "years": 3}
    assert response["usage"] == {"input_tokens": 120, "output_tokens": 40}
    (sent,) = service.sent
    if name == "claude":
        held = sent["output_config"]["format"]["schema"]
        assert held["properties"]["years"] == {"type": "integer"}  # limits aren't taken there
    else:
        held = sent["generationConfig"]["responseJsonSchema"]
        assert held["properties"]["years"] == {"type": "integer", "minimum": 0, "maximum": 9}
    choices = [{"type": "string", "enum": ["Strong", "Weak"]}, {"type": "null"}]
    assert held["properties"]["fit"] == {"anyOf": choices}


@BOTH
def test_a_schema_the_service_refuses_is_described_instead(root, monkeypatch, name):
    good = answer(name, "```json\n" + json.dumps({"fit": None, "years": 1, "extra": True}) + "\n```")
    service = Service(monkeypatch, 400, good, good)
    connections = provider.Provider(root)
    body = structured_body(ai_services.MODELS[name])
    for _attempt in range(2):
        response = connections.respond(name, body)
        assert json.loads(response["output"][0]["content"][0]["text"]) == {"fit": None, "years": 1}
    # It remembers, so only the first request was refused.
    refused, again, later = service.sent
    module = claude if name == "claude" else gemini
    assert module.holds(refused) and not module.holds(again) and not module.holds(later)


@BOTH
def test_a_described_answer_that_does_not_fit_is_asked_for_once_more(root, monkeypatch, name):
    wrong, right = answer(name, {"fit": "Strong"}), answer(name, {"fit": "Weak", "years": 2})
    service = Service(monkeypatch, 400, wrong)
    connections, body = provider.Provider(root), structured_body(ai_services.MODELS[name])
    with pytest.raises(ProviderError, match=translation.NOT_AS_ASKED):
        connections.respond(name, body)
    service.answers += [wrong, right]
    response = connections.respond(name, body)
    assert json.loads(response["output"][0]["content"][0]["text"]) == {"fit": "Weak", "years": 2}


@BOTH
def test_text_arrives_as_written_and_stopping_ends_the_request(root, monkeypatch, name):
    body = {"model": ai_services.MODELS[name], "input": [{"role": "user", "content": "Hi"}]}
    Service(monkeypatch, answer(name, "Good morning."), answer(name, "Good morning."))
    connections, heard = provider.Provider(root), []
    connections.respond(name, body, heard.append)
    # Something arrives while the model is still thinking, so a stop is noticed then too.
    assert "".join(heard) == "Good morning." and heard[0] == ""

    class Stopped(Exception):
        pass

    def stop(_text):
        raise Stopped

    with pytest.raises(Stopped):
        connections.respond(name, body, stop)


def test_an_answer_already_shown_is_never_asked_for_twice(root, monkeypatch):
    lines = answer("claude", "Half an answer").replace(b'"end_turn"', b'"schema_enforcement_failed"')
    body = {"model": "claude-sonnet-5-6", "input": [{"role": "user", "content": "Hi"}]}
    service = Service(monkeypatch, lines)
    with pytest.raises(ProviderError):
        provider.Provider(root).respond("claude", body, lambda _text: None)
    assert len(service.sent) == 1
    service.answers += [lines, answer("claude", "Whole")]
    response = provider.Provider(root).respond("claude", body)
    assert response["output"][0]["content"][0]["text"] == "Whole"


FAILED = b'event: error\ndata: {"error": {"type": "api_error"}}\n\n'


def _changed(raw, old, new):
    assert old in raw
    return raw.replace(old, new)


@pytest.mark.parametrize(
    ("name", "old", "new", "said"),
    [
        ("claude", b'"end_turn"', b'"max_tokens"', "cut off"),
        ("claude", b'"end_turn"', b'"refusal"', "Claude declined"),
        ("claude", b"event: message_stop", b"event: ping", "ended before it completed"),
        ("claude", b"event: message_stop", FAILED + b"event: x", "could not complete"),
        ("gemini", b'"STOP"', b'"MAX_TOKENS"', "cut off"),
        ("gemini", b'"STOP"', b'"SAFETY"', "Gemini declined"),
        ("gemini", b'"finishReason": "STOP"', b'"index": 0', "ended before it completed"),
        ("gemini", b'"usageMetadata"', b'"error": {"code": 503}, "x"', "Gemini is busy"),
    ],
)
def test_an_unfinished_reply_is_never_used(root, monkeypatch, name, old, new, said):
    Service(monkeypatch, _changed(answer(name, "Some text"), old, new))
    body = {"model": ai_services.MODELS[name], "input": [{"role": "user", "content": "Hi"}]}
    with pytest.raises(ProviderError, match=said):
        provider.Provider(root).respond(name, body)


def test_a_long_claude_web_search_goes_on_where_it_paused(root, monkeypatch):
    def events(*blocks, stop):
        rows = [("message_start", {"message": {"usage": {"input_tokens": 10}}})]
        for index, block in enumerate(blocks):
            rows.append(("content_block_start", {"index": index, "content_block": block}))
        rows += [("message_delta", {"delta": {"stop_reason": stop}}), ("message_stop", {})]
        return "".join(f"event: {name}\ndata: {json.dumps(data)}\n\n" for name, data in rows).encode()

    search = {"type": "server_tool_use", "id": "srv_1", "name": "web_search", "input": {"query": "acme"}}
    found = {"type": "web_search_tool_result", "tool_use_id": "srv_1", "content": []}
    looking = {"type": "text", "text": "I'll search."}
    service = Service(
        monkeypatch,
        events(looking, search, stop="pause_turn"),
        events(
            found, *({"type": "text", "text": text} for text in ("Acme makes ", "radios.")), stop="end_turn"
        ),
    )
    body = {
        "model": "claude-sonnet-5-6",
        "input": [{"role": "user", "content": "acme"}],
        "tools": [{"type": "web_search"}],
    }
    response = provider.Provider(root).respond("claude", body)
    # What it says before it has looked isn't the answer.
    assert response["output"][0]["content"][0]["text"] == "Acme makes radios."
    first, second = service.sent
    assert {tool["name"] for tool in first["tools"]} == {"web_search", "web_fetch"}
    assert second["messages"][-1] == {"role": "assistant", "content": [looking, search]}


def test_an_assistant_web_search_shows_what_google_asks_apps_to_show(root, wire, source):
    api = client(root)
    connect(api)
    wire.output.append([call("web_search", {"query": "acme"}, namespace="sw_assistant")])
    wire.output.append(message("Acme makes radios."))
    wire.output.append(message("They make radios."))
    chat = assistant_tests.say(api, "What does Acme make?")
    assert chat["messages"][-1]["text"] == "They make radios."
    search, final = wire.calls[1][1], wire.calls[2][1]
    assert search["tools"] == [{"type": "web_search"}] and "Acme make?" not in json.dumps(search)
    assert "Acme makes radios." in json.dumps(final)
    # Only Gemini's searches come with them, and no model reads them.
    shown = [ai_services.SUGGESTIONS] if source == "gemini" else []
    assert chat["messages"][-1]["search_suggestions"] == shown
    assert ai_services.SUGGESTIONS not in json.dumps(final)


def test_the_form_helper_takes_the_step_the_model_names(root, wire, source):
    connect(client(root))
    acted = []

    class List:
        def describe(self, _redact):
            return {"options": ["Springfield"]}

        def act(self, name, data, _expected, *, image):
            acted.append((name, data, image))
            return True

        def settle(self, _read_back):
            return len(acted) == 2

    steps = [("click_reference", {"ref": "field"}), ("click_reference", {"ref": "option-1"})]
    wire.output.extend([call(name, data, namespace=None)] for name, data in steps)
    filled = form_widget.fill_widget(
        provider.Provider(root), source, MODEL["model"], List(), "City", "Springfield", bool, Redactor(root),
        allow_images=False,
    )  # fmt: skip
    assert filled and acted == [(name, data, False) for name, data in steps]


# ---------- the requests themselves ----------


def _tools(count, choices=0):
    properties = {f"p{index}": {"type": ["string", "null"]} for index in range(choices)}
    parameters = {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }
    return [
        {
            "type": "namespace",
            "name": "sw",
            "tools": [
                {"type": "function", "name": f"t{index}", "description": "", "parameters": parameters}
                for index in range(count)
            ],
        }
    ]


def test_claude_requests_stay_within_its_limits():
    body = {"model": "claude-haiku-5-5", "input": [{"role": "user", "content": "Hi"}]}
    # A model and settings Claude would refuse as strict are sent without that, not refused.
    for count, choices, strict in ((20, 0, True), (21, 0, False), (2, 8, True), (2, 9, False)):
        tools = claude.payload({**body, "tools": _tools(count, choices)})["tools"]
        assert len(tools) == count and all(tool.get("strict", False) is strict for tool in tools)
    small = claude.payload({**body, "max_output_tokens": 600, "reasoning": {"effort": "low"}})
    assert small["max_tokens"] == translation.MIN_OUTPUT_TOKENS  # its thinking counts too
    assert small["output_config"] == {"effort": "low"} and "temperature" not in small
    older = claude.payload({**body, "model": "claude-haiku-4-5", "reasoning": {"effort": "low"}})
    assert "output_config" not in older
    image = {"type": "input_image", "image_url": "data:image/png;base64," + "A" * (claude.MAX_IMAGE + 1)}
    with pytest.raises(ProviderError, match="7.5 MB"):
        claude.payload({**body, "input": [{"role": "user", "content": [image]}]})


def test_a_gemini_call_goes_back_with_its_signature_unless_it_changed():
    reader = gemini.Reader({"tools": _tools(1)})
    signatures: dict[str, str] = {}
    script = ai_services.stream_gemini([call("t0", {"email": "a@b.co"}, namespace="sw")], signatures)
    for line in script.decode().split("\n\n")[:-1]:
        reader.feed("", json.loads(line.removeprefix("data: ")))
    (made,) = reader.finish()["output"]
    assert made["namespace"] == "sw" and made["name"] == "t0" and "a@b.co" not in json.dumps(made["gemini"])
    result = {"type": "function_call_output", "call_id": made["call_id"], "output": "{}"}

    def signed(item, model="gemini-3.8-flash"):
        history = [{"role": "user", "content": "Hi"}, item, result]
        turns = gemini.payload({"model": model, "input": history, "tools": _tools(1)})["contents"]
        assert turns[2]["parts"][0]["functionResponse"]["id"] == made["call_id"]
        return turns[1]["parts"][0].get("thoughtSignature")

    assert signed(made) in signatures
    # The privacy filter took the address out, so it's no longer the call that was signed.
    assert signed({**made, "arguments": '{"email": "{{email}}"}'}) == gemini.NO_SIGNATURE


# Four colors, 9 by 7 pixels, the fourth see-through.
GIF = (
    "R0lGODlhCQAHAIEAAP8AAAD/AAAA/wkJCSH5BAEAAAMALAAAAAAJAAcAAAgmAAEIHEgwgIABAAwiBCCAocOGAAYICBBx"
    "IsGLAhUmPCiwoUeHAQEAOw=="
)


def test_a_gif_reaches_gemini_as_png():
    png = pictures.gif_to_png(base64.b64decode(GIF))
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and struct.unpack(">II", png[16:24]) == (9, 7)
    packed = png[png.index(b"IDAT") + 4 : png.index(b"IEND") - 8]
    rows = [bytes([0, *((x * y) % 4 for x in range(9))]) for y in range(7)]
    assert zlib.decompress(packed) == b"".join(rows)
    assert png[png.index(b"PLTE") + 4 :][:9] == b"\xff\0\0\0\xff\0\0\0\xff"
    assert png[png.index(b"tRNS") + 4 :][:4] == b"\xff\xff\xff\0"
    image = {"type": "input_image", "image_url": "data:image/gif;base64," + GIF}
    body = {"model": "gemini-3.8-flash", "input": [{"role": "user", "content": [image]}]}
    (part,) = gemini.payload(body)["contents"][0]["parts"]
    assert part["inlineData"] == {"mimeType": "image/png", "data": base64.b64encode(png).decode()}
    for broken in (GIF[:40], base64.b64encode(b"GIF89a").decode(), GIF[:16]):
        image["image_url"] = "data:image/gif;base64," + broken
        with pytest.raises(ProviderError, match="Save it as PNG"):
            gemini.payload(body)


def test_a_typed_gemini_model_cannot_change_the_address():
    address = gemini.address("../../x?key=1#")
    assert address.startswith(gemini.API + "/models/..%2F..%2Fx%3Fkey%3D1%23:streamGenerateContent")


def test_a_conversation_that_starts_with_a_reply_still_starts_with_the_student():
    history = [{"role": "assistant", "content": "Hello."}, {"role": "user", "content": "Go on."}]
    for module, turns in ((claude, "messages"), (gemini, "contents")):
        sent = module.payload({"model": "claude-sonnet-5-6", "input": history})[turns]
        assert [turn["role"] for turn in sent] == ["user", sent[1]["role"], "user"]


# ---------- privacy and model choice ----------


@pytest.mark.parametrize(
    "key",
    [
        "sk-proj-" + "a1B2" * 8,
        "sk-ant-api03-" + "a1B2_-" * 12 + "AA",
        "AIza" + "a1B2_" * 7,
        "AQ." + "a1B2-_" * 6,
    ],
)
def test_no_service_key_reaches_a_request(key):
    assert clean_text(f"my key is {key}, ok") == "my key is {{api_key}}, ok"


def test_the_usual_model_is_the_newest_released_one():
    listed = [
        "claude-sonnet-4-5-20250929",
        "claude-sonnet-5",
        "claude-sonnet-5-6",
        "claude-opus-5-6",
        "claude-haiku-5-5",
        "gemini-3.8-flash",
        "gemini-10-flash",
        "gemini-11-flash-preview",
        "gemini-3.5-flash-lite",
    ]
    assert model_choice.suggested("claude", listed) == "claude-sonnet-5-6"
    assert model_choice.suggested("gemini", listed) == "gemini-10-flash"
    assert model_choice.suggested("claude", ["claude-opus-5-6"]) is None
    assert budget_model("claude", listed) == "claude-haiku-5-5"
    assert budget_model("claude", ["claude-sonnet-5-6"]) == "claude-sonnet-5-6"
    assert budget_model("gemini", listed) == "gemini-3.5-flash-lite"


def test_background_work_uses_the_chosen_connection_and_no_other(root, wire, source):
    api = client(root)
    connect(api)
    evaluator = OpportunityEvaluator(root)
    assert evaluator.available()  # nothing saved: the one that's connected
    model = {"claude": "claude-haiku-5-5", "gemini": "gemini-3.5-flash-lite"}.get(source)
    if model is not None:
        wire.output.append(message({"assessment": "promising", "reason": "It fits your major."}))
        assert evaluator.evaluate({"public_posting": {"title": "Role"}}).assessment == "promising"
        assert wire.calls[-1][1]["model"] == model
    other = "gemini" if source != "gemini" else "claude"
    model_choice.save_preference(root, source=other, model=None)
    assert not evaluator.available()
    assert evaluator.connection_failure()["reason"] == "choose_model"
    with pytest.raises(ProviderError, match="unavailable"):
        evaluator.evaluate({})


def test_the_notice_covers_every_service(root):
    notice = client(root).get(APP + "/settings").json()["notice"]
    assert all(name in notice for name in ("OpenAI", "Claude", "Gemini", "18 or older"))
