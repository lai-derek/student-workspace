"""The Résumé Assistant tab as a conversation: edits apply at once, with Undo (5.4). Fake model only."""

from __future__ import annotations

import json
from collections import deque

import pytest

import test_ai_foundation as foundation
from student_workspace import applications
from student_workspace import project_evidence as pe
from student_workspace.agent.provider import OpenAI
from student_workspace.studio import assistant_chat
from student_workspace.studio.store import Studio
from test_ai_foundation import API_KEY, MODEL, client, message, post
from test_project_evidence import FakeGitHub

root = foundation.root
wire = foundation.wire

SHORT_A = "Built a Windows dictation app with local speech models."
SHORT_B = "Added a review screen for transcripts."
PRIVATE_NOTE = "Sam Example wrote the oscillator; never claim it"


@pytest.fixture
def keyed(monkeypatch):
    status = {"chatgpt": False, "chatgpt_signed_in": False, "api_key": True, "pending": False}
    monkeypatch.setattr(OpenAI, "status", lambda self: dict(status))
    monkeypatch.setattr(OpenAI, "credential", lambda self, source, rejected=None: API_KEY)


@pytest.fixture
def resume(root):
    with Studio(root) as studio:
        _resume, version = studio.create_resume(
            "Synthetic résumé",
            header={"name": "Casey Example", "contact": [{"text": "casey@example.test", "url": None}]},
        )
        section = studio.add_section(version, "Projects", "project")
        audio = studio.create_entry("project", "Audio Transcriber", dates="2026")
        synth = studio.create_entry("project", "Synth engine", dates="2025")
        studio.add_entry_to_section(section, audio)
        studio.add_entry_to_section(section, synth)
        a = studio.add_bullet(
            version,
            audio,
            "Built a desktop dictation application for Windows that runs speech models locally.",
        )
        b = studio.add_bullet(
            version, audio, "Added a screen where users can review and correct transcripts."
        )
        c = studio.add_bullet(version, synth, "Wrote the voice scheduler.")
        locked = studio.add_bullet(version, synth, "Presented the engine at a student showcase.")
        studio.set_wording_lock(version, locked, True)
    return {"version": version, "audio": audio, "synth": synth, "a": a, "b": b, "c": c, "locked": locked}


@pytest.fixture
def evidence(root, resume):
    """An approved project claim (2.4 ms per block) and private ownership notes for the same project."""
    github = FakeGitHub()
    found = pe.preview("https://github.com/synthetic-owner/synth-engine", transport=github)
    result = pe.capture(
        root, resume["synth"], found["repository"], found["commit"], ["README.md"], transport=github
    )
    claim = next(c["id"] for c in result["claims"].values() if c["observation"]["result"] == "2.4 ms")
    pe.decide(root, resume["synth"], claim, "approved")
    pe.set_notes(root, resume["synth"], {"collaboration": PRIVATE_NOTE})
    return claim


def answer(reply, *edits):
    return message({"reply": reply, "edits": list(edits)})


def rewrite(target, text, why="Shorter."):
    return {"op": "rewrite", "target": target, "text": text, "evidence": [], "why": why}


def toggle(op, target):
    return {"op": op, "target": target, "text": None, "evidence": [], "why": "Room for another project."}


def texts(root, version_id):
    with Studio(root) as studio:
        version = studio.version(version_id)
    return {b["id"]: b["text"] for s in version["sections"] for e in s["entries"] for b in e["bullets"]}


def hidden(root, version_id):
    with Studio(root) as studio:
        version = studio.version(version_id)
    return {b["id"] for s in version["sections"] for e in s["entries"] for b in e["bullets"] if b["hidden"]}


def chat(api, version_id, text, **extra):
    return post(api, f"/api/studio/versions/{version_id}/chat", {"message": text, **MODEL, **extra})


def sent(wire) -> str:
    return json.dumps([body for _auth, body in wire.calls], ensure_ascii=False)


def test_edits_apply_at_once_and_undo_one_turn_or_the_whole_conversation(root, wire, keyed, resume):
    api = client(root)
    version = resume["version"]
    original = texts(root, version)
    wire.output.append(
        answer(
            "I shortened both Audio Transcriber bullets.",
            rewrite(resume["a"], SHORT_A),
            rewrite(resume["b"], SHORT_B),
        )
    )
    first = chat(api, version, "Shorten the Audio Transcriber bullets")
    assert first["version_id"] == version  # an ordinary version is the working version
    assert [c["status"] for c in first["turn"]["changes"]] == ["applied", "applied"]
    now = texts(root, version)
    assert now[resume["a"]] == SHORT_A and now[resume["b"]] == SHORT_B  # no accept step
    assert first["version"]["sections"][0]["entries"][0]["bullets"][0]["text"] == SHORT_A
    # The library wording is untouched; the bullet's own history sees the chat edit.
    with Studio(root) as studio:
        assert studio.library()[0]["bullets"][0]["text"] == original[resume["a"]]
    history = api.get(f"/api/studio/versions/{version}/bullets/{resume['a']}/edits").json()
    assert history[0]["label"] == "Assistant chat" and history[0]["can_undo"]

    wire.output.append(answer("I hid the scheduler bullet to make room.", toggle("hide", resume["c"])))
    second = chat(api, version, "Make room for another project")
    assert second["turn"]["changes"][0]["status"] == "applied"
    assert hidden(root, version) == {resume["c"]}
    # The model saw the earlier turn.
    assert "Shorten the Audio Transcriber bullets" in json.dumps(wire.calls[-1][1], ensure_ascii=False)

    undone = post(api, f"/api/studio/versions/{version}/chat/undo", {"turn_id": first["turn"]["id"]})
    assert len(undone["undone"]) == 2 and undone["skipped"] == []
    assert texts(root, version) == original and hidden(root, version) == {resume["c"]}
    turns = undone["conversation"]["turns"]
    assert [c["status"] for c in turns[0]["changes"]] == ["undone", "undone"] and not turns[0]["can_undo"]
    assert turns[1]["can_undo"]

    everything = post(api, f"/api/studio/versions/{version}/chat/undo", {})
    assert len(everything["undone"]) == 1 and hidden(root, version) == set()
    assert not everything["conversation"]["can_undo"]
    # The conversation is kept with the version and read back as it is now.
    again = api.get(f"/api/studio/versions/{version}/chat").json()
    assert [t["request"] for t in again["turns"]] == [
        "Shorten the Audio Transcriber bullets",
        "Make room for another project",
    ]


def test_each_edit_passes_the_wording_checks_or_is_logged_as_not_applied(root, wire, keyed, resume, evidence):
    api = client(root)
    version = resume["version"]
    wire.output.append(
        answer(
            "Tailored to the posting.",
            rewrite(resume["a"], "Cut dictation latency by 47% with local speech models."),
            rewrite(resume["locked"], "Demoed the engine to 200 people."),
            rewrite(resume["b"], "Added a [review screen](https://example.test/x) for transcripts."),
            rewrite("bul_missing", "Something else."),
            rewrite(resume["c"], "Wrote the voice scheduler; renders a voice in 2.4 ms per block."),
            {"op": "delete", "target": resume["b"], "text": None, "evidence": [], "why": ""},
        )
    )
    turn = chat(api, version, "Tailor this to the posting")["turn"]
    status = {c["target"]: (c["status"], c["reason"]) for c in turn["changes"]}
    assert status[resume["a"]][0] == "not_applied" and "47" in status[resume["a"]][1]
    assert status[resume["locked"]] == ("not_applied", "This bullet's wording is locked, so it was kept.")
    assert status[resume["b"]][0] == "not_applied"
    assert any(c["target"] == resume["b"] and "link" in c["reason"] for c in turn["changes"])
    assert status["bul_missing"][0] == "not_applied"
    # A figure from an approved project claim is the student's own material.
    assert status[resume["c"]][0] == "applied"
    now = texts(root, version)
    assert now[resume["c"]].endswith("2.4 ms per block.")
    assert now[resume["locked"]] == "Presented the engine at a student showcase."
    assert now[resume["a"]].startswith("Built a desktop dictation application")


def test_private_notes_and_the_header_never_reach_the_model(root, wire, keyed, resume, evidence):
    api = client(root)
    wire.output.append(
        answer(
            "Nothing to change.",
        )
    )
    turn = chat(api, resume["version"], "Is my synth project strong enough?")["turn"]
    assert turn["changes"] == [] and turn["reply"] == "Nothing to change."
    request = sent(wire)
    assert "2.4 ms" in request  # the approved claim is offered
    assert PRIVATE_NOTE not in request and "Sam Example" not in request
    assert "casey@example.test" not in request and "Casey Example" not in request


def test_a_pinned_starting_point_is_copied_to_a_working_version_first(root, wire, keyed, resume):
    api = client(root)
    base = resume["version"]
    with Studio(root) as studio:
        studio.set_pinned(base, True)
        before = studio.version(base)
    wire.output.append(answer("Shortened.", rewrite(resume["a"], SHORT_A)))
    result = chat(api, base, "Shorten the first bullet")
    working = result["version_id"]
    assert working != base and result["version"]["id"] == working
    assert "stays as it is" in result["turn"]["notes"][0]
    with Studio(root) as studio:
        assert studio.version(base) == before  # the pinned version is never changed
        assert not studio.version(working)["pinned"]
    assert texts(root, working)[resume["a"]] == SHORT_A
    assert api.get(f"/api/studio/versions/{base}/chat").json()["turns"] == []
    assert len(api.get(f"/api/studio/versions/{working}/chat").json()["turns"]) == 1
    # A turn that changes nothing makes no copy.
    wire.output.append(answer("It already reads well."))
    assert chat(api, base, "Any thoughts?")["version_id"] == base


def test_a_version_an_application_submitted_is_protected(root, resume, monkeypatch):
    with Studio(root) as studio:
        version = studio.version(resume["version"])
    assert assistant_chat.protection(root, version) is None
    record = {"resume": {"version_id": resume["version"]}, "submissions": [{"submission_id": "sub_1"}]}
    monkeypatch.setattr(applications, "list_applications", lambda _root: {"applications": [record]})
    assert assistant_chat.protection(root, version) == "submitted"


def test_undo_keeps_wording_edited_after_the_turn(root, wire, keyed, resume):
    api = client(root)
    version = resume["version"]
    wire.output.append(answer("Shortened.", rewrite(resume["a"], SHORT_A), rewrite(resume["b"], SHORT_B)))
    turn = chat(api, version, "Shorten them")["turn"]
    with Studio(root) as studio:
        studio.edit_bullet(version, resume["b"], "My own wording.")
    view = api.get(f"/api/studio/versions/{version}/chat").json()
    assert [c["status"] for c in view["turns"][0]["changes"]] == ["applied", "changed"]
    result = post(api, f"/api/studio/versions/{version}/chat/undo", {"turn_id": turn["id"]})
    assert len(result["undone"]) == 1 and len(result["skipped"]) == 1
    now = texts(root, version)
    assert now[resume["b"]] == "My own wording." and not now[resume["a"]].startswith("Built a Windows")


def test_a_reply_after_the_resume_changed_applies_nothing(root, wire, keyed, resume):
    api = client(root)
    version = resume["version"]

    class Meanwhile(deque):
        def __init__(self):
            super().__init__([None])

        def reply(self, _body):
            with Studio(root) as studio:
                studio.edit_bullet(version, resume["b"], "Edited by hand meanwhile.")
            return answer("Shortened.", rewrite(resume["a"], SHORT_A))

    wire.output = Meanwhile()
    turn = chat(api, version, "Shorten the first bullet")["turn"]
    assert turn["changes"][0]["status"] == "not_applied"
    assert "changed while the assistant was working" in turn["changes"][0]["reason"]
    assert not texts(root, version)[resume["a"]].startswith("Built a Windows")


def test_a_turn_needs_a_message_and_an_existing_version(root, wire, keyed, resume):
    api = client(root)
    post(api, f"/api/studio/versions/{resume['version']}/chat", {"message": "  ", **MODEL}, status=400)
    post(api, "/api/studio/versions/ver_000000000000/chat/undo", {}, status=400)
    assert wire.calls == []
