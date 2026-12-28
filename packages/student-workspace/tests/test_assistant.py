"""The Assistant chat through the app's routes: it answers, acts, asks, stops and keeps its conversations.
Fake model only."""

from __future__ import annotations

import base64
import json
import threading
import time
from collections import deque

import pytest

import test_ai_foundation as foundation
import test_assistant_chat as resume_chat
from student_workspace import applications, personal_details
from student_workspace.agent import Module, Tool, assistant, conversations
from student_workspace.agent.app_actions import AppActions
from student_workspace.state import WorkspaceStateError, read_json, state_path
from student_workspace.studio.store import Studio
from student_workspace.web.app import create_app
from test_ai_foundation import APP, BASE, MODEL, SESSION, call, client, message, post

root = foundation.root
wire = foundation.wire
keyed = resume_chat.keyed
student = resume_chat.student
vault = resume_chat.vault

CHATS = APP + "/conversations"


def act(doing, method, path, body=None, *, query=None, index=1):
    return call(
        "app_action",
        {
            "doing": doing,
            "method": method,
            "path": path,
            "query": json.dumps(query) if query else None,
            "body": json.dumps(body) if body is not None else None,
        },
        index,
        namespace="sw_assistant",
    )


def settle(api, chat):
    for _ in range(400):
        view = api.get(f"{CHATS}/{chat['id']}").json()
        if view["live"] is None:
            return view
        time.sleep(0.02)
    raise AssertionError("the reply never finished")


def say(api, text, *, chat=None, **extra):
    sent = post(api, CHATS, {"text": text, "conversation": chat and chat["id"], **MODEL, **extra})
    return settle(api, sent)


def requests(wire):
    return [json.dumps(body, ensure_ascii=False) for _key, body in wire.calls]


def outputs(wire):
    """What the model was told its last tool call did."""
    return [i["output"] for i in wire.calls[-1][1]["input"] if i.get("type") == "function_call_output"]


@pytest.fixture
def role(root):
    return applications.start_application(root, title="Synthetic Labs, Engineer Intern")


def test_a_conversation_is_kept_and_carries_on(root, wire, keyed):
    api = client(root)
    wire.output.append(message("**Hello!**"))
    first = say(api, "Hi there")
    assert [row["text"] for row in first["messages"]] == ["Hi there", "**Hello!**"]
    assert first["title"] == "Hi there"
    wire.output.append(message("You said hi."))
    second = say(api, "What did I say?", chat=first)
    assert len(second["messages"]) == 4
    assert "Hi there" in requests(wire)[-1] and "**Hello!**" in requests(wire)[-1]
    # Kept in the workspace: a new session of the app lists it and can rename and delete it.
    again = client(root)
    assert [row["title"] for row in again.get(CHATS).json()] == ["Hi there"]
    assert post(again, f"{CHATS}/{first['id']}/rename", {"title": "Greeting"})["title"] == "Greeting"
    assert post(again, f"{CHATS}/{first['id']}/delete") == []
    assert again.get(f"{CHATS}/{first['id']}").status_code == 400
    post(api, CHATS, {"text": "  ", **MODEL}, status=400)


def test_it_does_what_the_student_can_do_at_once(root, wire, keyed, role):
    api = client(root)
    wire.output.extend(
        [
            [act("Read your applications", "GET", "/api/applications")],
            [
                act(
                    "Rename the application",
                    "POST",
                    f"/api/applications/{role['application_id']}/details",
                    {"title": "Synthetic Labs, Robotics Intern"},
                )
            ],
            message("Renamed it."),
        ]
    )
    chat = say(api, "Rename the Synthetic Labs one to Robotics Intern")
    done = chat["messages"][-1]
    assert done["text"] == "Renamed it."
    assert [step["label"] for step in done["steps"]] == [
        "Read your applications",
        "Rename the application",
    ], outputs(wire)
    assert all(step["ok"] for step in done["steps"]), outputs(wire)
    assert (
        applications.find_application(root, role["application_id"])["title"]
        == "Synthetic Labs, Robotics Intern"
    )


def test_what_cant_be_taken_back_waits_for_the_student(root, wire, keyed, role):
    api = client(root)
    path = f"/api/applications/{role['application_id']}/forget"
    ask = [act("Delete the Synthetic Labs application", "POST", path, {"confirm": "forget"})]
    wire.output.extend([ask, message("It's waiting for you.")])
    chat = say(api, "delete the synthetic labs application")
    reply = chat["messages"][-1]
    (change,) = reply["changes"]
    assert (change["kind"], change["status"]) == ("action", "proposed")
    assert applications.find_application(root, role["application_id"])  # nothing yet
    decide = f"{APP}/runs/{reply['run_id']}/proposals/{change['id']}"
    body = read_json(state_path(root, "student-workspace", "ai-runs") / f"{reply['run_id']}.json", {})
    assert body["proposals"][0]["path"] == path
    # Dismissed: it never happens, and can't be confirmed later.
    post(api, decide, {"choice": "cancel"})
    post(api, decide, {"choice": "confirm"}, status=400)
    assert applications.find_application(root, role["application_id"])


def test_confirming_takes_the_action_once(root, wire, keyed, student):
    api = client(root)
    copy = post(api, f"/api/studio/versions/{student['version']}/new-version")["id"]
    assert copy != student["version"]
    delete = f"/api/studio/versions/{copy}/delete"
    wire.output.extend(
        [[act("Delete the copy", "POST", delete, {"confirmed": True})], message("Confirm it.")]
    )
    reply = say(api, "delete that copy")["messages"][-1]
    assert api.get(f"/api/studio/versions/{copy}").status_code == 200
    decide = f"{APP}/runs/{reply['run_id']}/proposals/{reply['changes'][0]['id']}"
    assert post(api, decide, {"choice": "confirm"})["proposals"][0]["status"] == "confirmed"
    assert api.get(f"/api/studio/versions/{copy}").status_code == 400
    post(api, decide, {"choice": "confirm"}, status=400)


def test_an_action_the_app_refuses_is_still_there_to_dismiss(root, wire, keyed, student):
    api = client(root)
    delete = "/api/studio/versions/ver_000000000000/delete"
    wire.output.extend([[act("Delete it", "POST", delete, {"confirmed": True})], message("Confirm it.")])
    reply = say(api, "delete it")["messages"][-1]
    decide = f"{APP}/runs/{reply['run_id']}/proposals/{reply['changes'][0]['id']}"
    post(api, decide, {"choice": "confirm"}, status=400)
    assert post(api, decide, {"choice": "cancel"})["proposals"][0]["status"] == "cancelled"


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/ai/connect-key"),
        ("POST", "/api/ai/runs"),
        ("POST", "/api/ai/runs/airun_1/proposals/proposal-1"),
        ("POST", "/api/ai/conversations"),
        ("POST", "/api/applications/app_1/drafting/confirm"),
        ("POST", "/api/applications/app_1/drafting/browser/submit"),
        ("GET", "/api/applications/app_1/drafting/transcript"),
    ],
)
def test_it_never_gets_the_student_only_actions(root, method, path):
    actions = AppActions(create_app(root, SESSION, port=8767), token=SESSION, port=8767)
    with pytest.raises(WorkspaceStateError, match="student's to do"):
        actions.call(method, path, body={})
    assert actions.find(method, path).path not in {
        line.split(" - ")[0].split(" ", 1)[1] for line in actions.index().splitlines()
    }


def test_actions_go_through_the_apps_own_checks(root):
    app = create_app(root, SESSION, port=8767)
    actions = AppActions(app, token=SESSION, port=8767)
    assert actions.call("GET", "/api/applications") is not None
    assert "/details - Details (title, link, deadline, next_action)" in actions.index()
    assert actions.call("POST", "/api/ui-preferences", body={"changes": {"theme": "dark"}})["theme"] == "dark"
    for path in ("http://example.test/api/applications", "/api/../x", "/api/applications?x=1", "/other"):
        with pytest.raises(WorkspaceStateError):
            actions.find("GET", path)
    with pytest.raises(WorkspaceStateError):  # the app's validation error comes back as something to fix
        actions.call("POST", "/api/applications", body={"employer": 3})
    wrong = AppActions(app, token="someone-else", port=8767)
    with pytest.raises(WorkspaceStateError):
        wrong.call("GET", "/api/applications")
    with pytest.raises(WorkspaceStateError, match="Fill in"):
        actions.call("GET", "/api/applications/{application_id}")


def test_private_values_stay_here_but_can_be_saved(root, wire, keyed, vault):
    api = client(root)
    revision = api.get("/api/personal-details").json()["revision"]
    wire.output.extend(
        [
            [
                act(
                    "Save your GPA",
                    "POST",
                    "/api/personal-details/gpa",
                    {"value": "{{gpa}}", "may_include": True, "revision": revision},
                )
            ],
            message("Saved your GPA as {{gpa}}."),
        ]
    )
    chat = say(api, "My GPA is 3.87 now, save it")
    assert personal_details.load(root).values["gpa"]["value"] == "3.87", outputs(wire)
    assert chat["messages"][-1]["text"] == "Saved your GPA as 3.87."
    assert not any("3.87" in text for text in requests(wire))
    # One the student never typed can't be guessed, and the original isn't overwritten.
    revision = api.get("/api/personal-details").json()["revision"]
    body = {"value": "{{phone}}", "may_include": True, "revision": revision}
    wire.output.extend([[act("Save", "POST", "/api/personal-details/phone", body)], message("I can't.")])
    say(api, "Save my phone number", chat=chat)
    assert "stands for a private value" in outputs(wire)[-1]
    assert "phone" not in personal_details.load(root).values


def test_someone_elses_value_is_never_shown_as_the_students():
    saved = {"email": "me@example.test", "gpa": "3.9"}
    shown = conversations._shown
    assert shown("Yours is {{email}}", saved, []) == "Yours is me@example.test"
    assert shown("Write to {{email}}", saved, [], ["email"]) == "Write to [email hidden from the AI]"
    assert "hidden" in shown("{{email}}", saved, ["Their email is them@example.test"])
    assert shown("{{gpa}}", saved, ["my GPA is 3.7"]) == "3.7"


def test_a_resume_change_applies_and_undoes_from_the_chat(root, wire, keyed, student):
    api = client(root)
    version = student["version"]

    def golf_shown():
        with Studio(root) as studio:
            sections = studio.version(version)["sections"]
        return any(e["id"] == student["golf"] and not e["hidden"] for s in sections for e in s["entries"])

    assert golf_shown()
    wire.output.extend(
        [
            [
                call(
                    "edit_resume",
                    {"version_id": version, "request": "Take out the Golf Club."},
                    namespace="sw_assistant",
                )
            ],
            resume_chat.answer("Took it out.", resume_chat.toggle("hide", student["golf"])),
            message("Done: the Golf Club is off your résumé."),
        ]
    )
    chat = say(api, "take the golf club off my resume")
    reply = chat["messages"][-1]
    assert [c["status"] for c in reply["changes"]] == ["applied"], outputs(wire)
    assert not golf_shown()
    asked = json.loads(wire.calls[1][1]["input"][0]["content"][0]["text"])
    assert asked["student_request"] == "Take out the Golf Club."
    assert asked["student_said"] == ["take the golf club off my resume"]
    # The résumé's own chat keeps the student's words, never the model's as if they were theirs.
    history = api.get(f"/api/studio/versions/{version}/chat").json()
    assert "take the golf club off my resume" in json.dumps(history)
    assert "Take out the Golf Club." not in json.dumps(history)
    undone = post(api, f"{APP}/runs/{reply['run_id']}/undo")
    assert undone["skipped"] == []
    assert golf_shown()


def test_stop_keeps_what_was_done_and_the_chat_carries_on(root, wire, keyed, monkeypatch):
    api = client(root)
    reached, release = threading.Event(), threading.Event()

    def slow(provider, run, query, limit=200):
        reached.set()
        release.wait(10)
        return "Nothing."

    monkeypatch.setattr("student_workspace.studio.assistant_chat._look_up", slow)
    wire.output.extend(
        [
            [*message("Looking."), call("web_search", {"query": "x"}, namespace="sw_assistant")],
            message("Never sent."),
        ]
    )
    sent = post(api, CHATS, {"text": "look it up", **MODEL})
    assert reached.wait(10)
    assert api.get(f"{CHATS}/{sent['id']}").json()["live"]["steps"] == ["Searching the web: x"]
    assert api.get("/api/app/busy").json()["ai_run"] is True
    # One reply at a time, and a conversation in use isn't deleted.
    post(api, CHATS, {"text": "more", "conversation": sent["id"], **MODEL}, status=400)
    post(api, f"{CHATS}/{sent['id']}/delete", status=400)
    post(api, f"{CHATS}/{sent['id']}/stop")
    release.set()
    stopped = settle(api, sent)["messages"][-1]
    assert stopped["stopped"] is True and stopped["error"] is None
    assert stopped["steps"][0]["label"] == "Searching the web: x"
    assert api.get("/api/app/busy").json()["ai_run"] is False
    wire.output = deque([message("Back.")])
    assert say(api, "go on", chat=sent)["messages"][-1]["text"] == "Back."
    assert "stopped the reply" in requests(wire)[-1]


def test_stop_ends_a_search_and_its_progress_shows(root, wire, keyed, monkeypatch):
    searching, ended = threading.Event(), threading.Event()

    def find(ctx, args):
        ctx.on_stop(ended.set)
        ctx.progress("Searching the web for robotics")
        searching.set()
        assert ended.wait(10)
        return {"status": "cancelled"}

    slow = Tool("find", "Find.", {"type": "object", "properties": {}}, "read", find)
    monkeypatch.setattr(assistant, "discover", lambda root: ({"finder": Module((slow,))}, {}))
    api = client(root)
    wire.output.append([call("find", {}, namespace="sw_finder")])
    sent = post(api, CHATS, {"text": "find robotics", **MODEL})
    assert searching.wait(10)
    assert api.get(f"{CHATS}/{sent['id']}").json()["live"]["steps"][-1] == "Searching the web for robotics"
    post(api, f"{CHATS}/{sent['id']}/stop")
    assert settle(api, sent)["messages"][-1]["stopped"] is True


def test_a_failed_or_interrupted_reply_can_be_tried_again(root, wire, keyed):
    api = client(root)
    wire.output.append("limit")
    chat = say(api, "Hello")
    assert chat["messages"][-1]["error"]
    wire.output.append(message("Hi."))
    again = say(api, "", chat=chat, retry=True)
    assert [row["text"] for row in again["messages"]] == ["Hello", "Hi."]
    post(api, CHATS, {"conversation": chat["id"], "retry": True, **MODEL}, status=400)
    # The app closed mid-reply: only the student's message was saved.
    path = state_path(root, "student-workspace", "conversations") / f"{chat['id']}.json"
    saved = read_json(path, {})
    path.write_text(json.dumps({**saved, "messages": saved["messages"][:1]}), encoding="utf-8")
    assert "closed" in api.get(f"{CHATS}/{chat['id']}").json()["messages"][-1]["error"]
    wire.output.append(message("Here I am."))
    assert say(api, "", chat=chat, retry=True)["messages"][-1]["text"] == "Here I am."


def test_it_wraps_up_instead_of_running_forever(root, wire, keyed, monkeypatch):
    monkeypatch.setattr(assistant, "MAX_STEPS", 2)
    api = client(root)
    read = [act("Look", "GET", "/api/applications")]
    wire.output.extend([read, read, message("That's as far as I got.")])
    assert say(api, "keep looking")["messages"][-1]["text"] == "That's as far as I got."
    assert wire.calls[-1][1]["tool_choice"] == "none"


def test_attachments_are_read_and_kept(root, wire, keyed):
    api = client(root)
    png = base64.b64encode(b"\x89PNG\r\n\x1a\nsynthetic").decode()
    note = base64.b64encode(b"The deadline is March 3.").decode()
    files = [{"name": "../posting.txt", "data": note}, {"name": "shot.png", "data": png}]
    wire.output.append(message("March 3."))
    chat = say(api, "When is it due?", files=files)
    assert chat["messages"][0]["files"] == ["posting.txt", "shot.png"]
    assert "The deadline is March 3." in requests(wire)[0]
    assert f"data:image/png;base64,{png}" in requests(wire)[0]
    assert (root / "inbox" / "posting.txt").read_bytes() == b"The deadline is March 3."
    # The document stays part of the conversation; the picture was for that message.
    wire.output.append(message("Yes."))
    say(api, "Sure?", chat=chat)
    assert "The deadline is March 3." in requests(wire)[-1] and png not in requests(wire)[-1]
    bad = [{"name": "run.exe", "data": note}]
    post(api, CHATS, {"text": "x", "files": bad, **MODEL}, status=400)
    assert not (root / "inbox" / "run.exe").exists()


def test_the_routes_need_the_apps_session(root):
    api = client(root, sign_in=False)
    assert api.get(CHATS).status_code in {401, 403}
    signed_in = client(root)
    assert signed_in.post(CHATS, json={"text": "hi"}, headers={"origin": BASE}).status_code == 403
