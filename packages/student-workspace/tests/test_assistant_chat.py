"""The Résumé Assistant tab as a conversation: edits apply at once, with Undo (5.4). Fake model only."""

from __future__ import annotations

import io
import json
from collections import deque

import pytest

import test_ai_foundation as foundation
from student_workspace import applications
from student_workspace import project_evidence as pe
from student_workspace.agent import provider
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
        audio = studio.create_entry("project", "Dictation App", dates="2026")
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
            "I shortened both Dictation App bullets.",
            rewrite(resume["a"], SHORT_A),
            rewrite(resume["b"], SHORT_B),
        )
    )
    first = chat(api, version, "Shorten the Dictation App bullets")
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
    assert "Shorten the Dictation App bullets" in json.dumps(wire.calls[-1][1], ensure_ascii=False)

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
        "Shorten the Dictation App bullets",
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


ENTRY_NOTE = "Private: only list this if the role is audio"


def add(target, text=None):
    return {"op": "add", "target": target, "text": text, "evidence": [], "why": "Room for another project."}


@pytest.fixture
def library(root, resume):
    """Library items this version doesn't have: a project, a job, and one more Dictation App bullet."""
    with Studio(root) as studio:
        modular = studio.create_entry("project", "Modular synth playground", dates="2025", note=ENTRY_NOTE)
        patch = studio.create_bullet(modular, "Built a browser patching surface for modular synthesis.")
        voices = studio.create_bullet(modular, "Wrote 12 oscillator and filter modules.")
        job = studio.create_entry("experience", "Lab assistant", subtitle="Campus lab", dates="2024")
        duty = studio.create_bullet(job, "Kept the lab's measurement benches calibrated.")
        extra = studio.create_bullet(resume["audio"], "Packaged the app as a signed installer.")
    return {"modular": modular, "patch": patch, "voices": voices, "job": job, "duty": duty, "extra": extra}


def entry_ids(root, version_id):
    with Studio(root) as studio:
        version = studio.version(version_id)
    return {s["title"]: [e["id"] for e in s["entries"]] for s in version["sections"]}


def test_making_room_adds_a_library_project_with_its_wording_and_undo_takes_it_out(
    root, wire, keyed, resume, library
):
    api = client(root)
    version = resume["version"]
    wire.output.append(
        answer(
            "I hid the scheduler bullet and added your modular synth project.",
            toggle("hide", resume["c"]),
            add(library["modular"], "Invented wording the model should not get to place."),
        )
    )
    turn = chat(api, version, "Make room for another project")["turn"]
    assert [(c["op"], c["status"]) for c in turn["changes"]] == [("hide", "applied"), ("add", "applied")]
    assert turn["changes"][1]["label"] == "Modular synth playground" and turn["changes"][1]["after"] == 2
    assert entry_ids(root, version)["Projects"] == [resume["audio"], resume["synth"], library["modular"]]
    now = texts(root, version)
    # The library wording, in library order; the model's text is never used.
    assert now[library["patch"]] == "Built a browser patching surface for modular synthesis."
    assert now[library["voices"]] == "Wrote 12 oscillator and filter modules."
    assert "Invented" not in json.dumps(now)
    # The library is the student's own: what it offered, and never an entry's private note.
    request = sent(wire)
    assert "Modular synth playground" in request and library["patch"] in request
    assert ENTRY_NOTE not in request

    result = post(api, f"/api/studio/versions/{version}/chat/undo", {"turn_id": turn["id"]})
    assert len(result["undone"]) == 2 and result["skipped"] == []
    assert entry_ids(root, version)["Projects"] == [resume["audio"], resume["synth"]]
    assert library["patch"] not in texts(root, version) and hidden(root, version) == set()
    with Studio(root) as studio:  # the library keeps the entry and its bullets
        kept = {e["id"]: [b["id"] for b in e["bullets"]] for e in studio.library()}
    assert kept[library["modular"]] == [library["patch"], library["voices"]]


def test_single_library_bullets_join_their_entry_or_bring_it_in_a_new_section(
    root, wire, keyed, resume, library
):
    api = client(root)
    version = resume["version"]
    wire.output.append(
        answer(
            "Added the installer bullet and your lab job.",
            add(library["extra"]),
            add(library["duty"]),
            add(library["voices"]),
            add(resume["a"]),  # already shown: no change
            add("bul_000000000000"),
        )
    )
    turn = chat(api, version, "Add the installer bullet, my lab job and the modules bullet")["turn"]
    status = {c["target"]: (c["status"], c["reason"]) for c in turn["changes"]}
    assert status[library["extra"]][0] == "applied"
    assert status[library["job"]][0] == "applied"  # the bullet brought its entry in
    assert status[library["modular"]][0] == "applied"
    assert status["bul_000000000000"] == (
        "not_applied",
        "The assistant named something that isn't in your résumé library.",
    )
    assert resume["a"] not in status
    sections = entry_ids(root, version)
    assert sections["Experience"] == [library["job"]]  # made, since the version had none
    assert sections["Projects"] == [resume["audio"], resume["synth"], library["modular"]]
    now = texts(root, version)
    assert library["extra"] in now and library["duty"] in now
    assert library["voices"] in now and library["patch"] not in now  # only the bullet asked for

    post(api, f"/api/studio/versions/{version}/chat/undo", {"turn_id": turn["id"]})
    assert entry_ids(root, version) == {"Projects": [resume["audio"], resume["synth"]]}
    assert library["extra"] not in texts(root, version)


def test_an_added_item_edited_since_is_kept_by_undo(root, wire, keyed, resume, library):
    api = client(root)
    version = resume["version"]
    wire.output.append(answer("Added.", add(library["extra"]), add(library["modular"])))
    turn = chat(api, version, "Add the installer bullet and the synth playground")["turn"]
    with Studio(root) as studio:
        studio.edit_bullet(version, library["extra"], "Shipped a signed installer.")
    view = api.get(f"/api/studio/versions/{version}/chat").json()
    assert [c["status"] for c in view["turns"][0]["changes"]] == ["changed", "applied"]
    result = post(api, f"/api/studio/versions/{version}/chat/undo", {"turn_id": turn["id"]})
    assert len(result["undone"]) == 1 and len(result["skipped"]) == 1
    assert texts(root, version)[library["extra"]] == "Shipped a signed installer."
    assert library["modular"] not in entry_ids(root, version)["Projects"]


def test_adding_to_a_pinned_version_goes_to_a_working_copy(root, wire, keyed, resume, library):
    api = client(root)
    base = resume["version"]
    with Studio(root) as studio:
        studio.set_pinned(base, True)
        before = studio.version(base)
    wire.output.append(answer("Added.", add(library["modular"])))
    result = chat(api, base, "Make room for my synth playground")
    working = result["version_id"]
    assert working != base and result["turn"]["changes"][0]["status"] == "applied"
    assert library["modular"] in entry_ids(root, working)["Projects"]
    with Studio(root) as studio:
        assert studio.version(base) == before


def test_an_entry_is_not_added_into_a_hidden_section(root, wire, keyed, resume, library):
    api = client(root)
    version = resume["version"]
    with Studio(root) as studio:
        section = studio.version(version)["sections"][0]["id"]
        studio.set_hidden(version, "section", section, True)
    wire.output.append(answer("Added.", add(library["modular"])))
    change = chat(api, version, "Add my synth playground")["turn"]["changes"][0]
    assert change["status"] == "not_applied" and "hidden" in change["reason"]
    assert library["modular"] not in entry_ids(root, version)["Projects"]


# ---------- the assistant can change anything the editor can ----------

from student_workspace import personal_details, reusable_facts  # noqa: E402
from student_workspace.agent.privacy import clean_text  # noqa: E402
from student_workspace.studio import chat_actions  # noqa: E402


def edit(op, target="", why="Asked for.", **parts):
    return {"op": op, "target": target, "text": None, "evidence": [], "why": why, **parts}


def fields(**values):
    return {"kind": None, **dict.fromkeys(chat_actions.EDITABLE), **values}


@pytest.fixture
def vault(monkeypatch):
    """The encrypted file without Windows encryption, so the test also runs elsewhere."""
    monkeypatch.setattr(personal_details, "dpapi", lambda data, protect: data)


@pytest.fixture
def student(root):
    with Studio(root) as studio:
        _resume, version = studio.create_resume(
            "Student",
            header={"name": "Casey Example", "contact": [{"text": "old@example.test", "url": None}]},
        )
        education = studio.add_section(version, "Education", "education")
        school = studio.create_entry(
            "education", "Synthetic University", subtitle="B.S. in Electrical Engineering", location="3.2 GPA"
        )
        earlier = studio.create_entry("education", "Example High School", details="Honors | 4.4 weighted GPA")
        studio.add_entry_to_section(education, school)
        studio.add_entry_to_section(education, earlier)
        leading = studio.add_section(version, "Leadership", "leadership")
        club = studio.create_entry("leadership", "President, Culture Club", dates="2024 - 2026")
        golf = studio.create_entry("leadership", "Founder, Golf Club")
        studio.add_entry_to_section(leading, club)
        studio.add_entry_to_section(leading, golf)
        studio.add_bullet(version, club, "Ran weekly meetings.")
    return {
        "version": version,
        "school": school,
        "earlier": earlier,
        "leading": leading,
        "club": club,
        "golf": golf,
    }


def entries(root, version_id):
    with Studio(root) as studio:
        version = studio.version(version_id)
    return {e["id"]: e | {"section": s["title"]} for s in version["sections"] for e in s["entries"]}


def test_a_new_gpa_and_a_new_job_replace_the_old_ones_in_one_turn(root, wire, keyed, student, vault):
    api, version = client(root), student["version"]
    before = entries(root, version)
    wire.output.append(
        answer(
            "I updated your GPA and swapped in the internship.",
            edit("set_gpa", student["school"]),
            toggle("hide", student["club"]),
            edit(
                "new_entry",
                student["leading"],
                fields=fields(
                    kind="experience",
                    title="Growth & Operations Intern",
                    subtitle="Synthetic Fragrance",
                    dates="Nov. 2026 \u2013 Present",
                ),
                bullets=["Automated Shopify workflows handling 5,000+ transactions per month."],
                position=0,
            ),
            edit("rename_section", student["leading"], text="Experience"),
        )
    )
    turn = chat(
        api,
        version,
        "change my gpa to 3.9 and replace the culture club with my internship at Synthetic Fragrance, "
        "started nov 26, automated shopify workflows handling 5000+ transactions monthly",
    )["turn"]
    assert [c["status"] for c in turn["changes"]] == ["applied"] * 4, turn["changes"]
    now = entries(root, version)
    assert now[student["school"]]["location"] == "3.9 GPA"
    assert now[student["earlier"]]["details"] == "Honors | 4.4 weighted GPA"  # another school's GPA
    assert now[student["club"]]["hidden"]
    made = next(e for key, e in now.items() if key not in before)
    assert (made["title"], made["section"], made["dates"]) == (
        "Growth & Operations Intern",
        "Experience",
        "Nov. 2026 \u2013 Present",
    )
    assert (
        len(made["bullets"]) == 1
        and next(k for k, e in now.items() if e["section"] == "Experience") == (made["id"])
    )
    # It's saved for later applications, and the number itself never reached the model.
    assert personal_details.load(root).authorized()["gpa"] == "3.9"
    assert any("Personal details" in line for line in turn["notes"])
    assert "3.9" not in sent(wire) and "3.2 GPA" not in sent(wire) and "4.4" not in sent(wire)

    undone = post(api, f"/api/studio/versions/{version}/chat/undo", {"turn_id": turn["id"]})
    assert len(undone["undone"]) == 4 and undone["skipped"] == []
    assert entries(root, version) == before
    with Studio(root) as studio:
        assert made["id"] not in {row["id"] for row in studio.library()}


def test_edits_stay_in_this_version(root, wire, keyed, student):
    api, version = client(root), student["version"]
    with Studio(root) as studio:
        other = studio.new_version(version)
    wire.output.append(
        answer("Done.", edit("edit_entry", student["golf"], fields=fields(dates="2024 - 2025")))
    )
    assert chat(api, version, "golf was 2024 to 2025")["turn"]["changes"][0]["status"] == "applied"
    assert entries(root, version)[student["golf"]]["dates"] == "2024 - 2025"
    assert entries(root, other)[student["golf"]]["dates"] == ""


def test_changes_to_a_pinned_version_land_in_its_copy(root, wire, keyed, student):
    api, version = client(root), student["version"]
    with Studio(root) as studio:
        studio.set_pinned(version, True)
    wire.output.append(answer("Renamed.", edit("rename_section", student["leading"], text="Experience")))
    result = chat(api, version, "call that section Experience")
    assert result["version_id"] != version
    titles = {e["section"] for e in entries(root, result["version_id"]).values()}
    assert "Experience" in titles and "Experience" not in {
        e["section"] for e in entries(root, version).values()
    }


def test_skills_layout_order_and_contact_change_and_undo(root, wire, keyed, student, vault):
    api, version = client(root), student["version"]
    with Studio(root) as studio:
        before = studio.version(version)
    wire.output.append(
        answer(
            "Done.",
            edit("set_skills", skills=[{"label": "Languages", "value": "Python, C++"}]),
            edit(
                "set_layout",
                layout={"template": "modern", "font_size": 10, "spacing": None, "margin": None},
            ),
            edit("move", student["golf"], position=0),
            edit("set_contact", "email"),
            edit("set_contact", "github", text="https://github.com/casey-example"),
        )
    )
    turn = chat(
        api,
        version,
        "add python and c++, tighten it, golf first, my email is new@example.test and "
        "https://github.com/casey-example",
    )["turn"]
    assert [c["status"] for c in turn["changes"]] == ["applied"] * 5, turn["changes"]
    with Studio(root) as studio:
        now = studio.version(version)
    assert now["template"] == "modern" and now["settings"]["font_size"] == 10
    assert [e["id"] for e in now["sections"][1]["entries"]] == [student["golf"], student["club"]]
    assert [c["text"] for c in now["header"]["contact"]] == ["new@example.test", "github.com/casey-example"]
    assert "new@example.test" not in sent(wire)
    assert reusable_facts.lookup(root)["github"] == "https://github.com/casey-example"
    post(api, f"/api/studio/versions/{version}/chat/undo", {})
    with Studio(root) as studio:
        after = studio.version(version)
    assert {k: v for k, v in after.items() if k != "updated_at"} == {
        k: v for k, v in before.items() if k != "updated_at"
    }


def test_new_wording_uses_only_figures_and_links_the_student_gave(root, wire, keyed, student):
    api, version = client(root), student["version"]
    wire.output.append(
        answer(
            "Added.",
            edit("new_bullet", student["golf"], text="Managed accounts with 600K+ followers."),
            edit("new_bullet", student["golf"], text="Grew sales by 40%."),
            edit("edit_entry", student["golf"], fields=fields(url="https://made-up.example")),
            edit("set_gpa"),
        )
    )
    turn = chat(api, version, "i managed social accounts with over 600k followers")["turn"]
    assert [c["status"] for c in turn["changes"]] == ["applied"] + ["not_applied"] * 3
    reasons = [c["reason"] for c in turn["changes"]]
    assert "40" in reasons[1] and "link" in reasons[2] and "GPA" in reasons[3]


def test_it_looks_something_up_then_answers_with_what_it_found(root, wire, keyed, student):
    api = client(root)
    wire.output.append(message({"reply": "", "edits": [], "look_up": "Synthetic Fragrance company"}))
    wire.output.append(
        [{"type": "message", "content": [{"type": "output_text", "text": "It sells perfume online."}]}]
    )
    wire.output.append(answer("It sells perfume online, so I'd say e-commerce."))
    turn = chat(api, student["version"], "look up Synthetic Fragrance")["turn"]
    assert "e-commerce" in turn["reply"]
    search, final = wire.calls[-2][1], wire.calls[-1][1]
    assert search["tools"] == [{"type": "web_search"}]
    assert json.dumps(search["input"]).count("Synthetic Fragrance") == 1
    assert "Culture Club" not in json.dumps(search)  # only the search is sent
    assert "It sells perfume online." in json.dumps(final, ensure_ascii=False)


def test_output_sent_only_while_streaming_is_kept(root, monkeypatch):
    # What a ChatGPT sign-in returns for a web search: the items as they finish, then an empty output.
    item = {"type": "message", "content": [{"type": "output_text", "text": "It sells perfume."}]}
    events = [
        ("response.output_item.done", {"item": item}),
        ("response.completed", {"response": {"output": []}}),
    ]
    body = "".join(f"event: {name}\ndata: {json.dumps(data)}\n\n" for name, data in events).encode()
    monkeypatch.setattr(provider, "_open", lambda *args, **kwargs: io.BytesIO(body))
    assert provider.OpenAI(root)._respond("synthetic-key", b"{}")["output"] == [item]


def test_an_entry_added_without_bullets_then_edited_undoes_completely(root, wire, keyed, student):
    api, version = client(root), student["version"]
    before = entries(root, version)
    new = edit("new_entry", student["leading"], fields=fields(kind="experience", title="Intern"))
    wire.output.append(answer("Added.", new))
    made = chat(api, version, "add my internship")["turn"]["changes"][0]
    assert made["status"] == "applied"
    entry = next(key for key in entries(root, version) if key not in before)
    wire.output.append(
        answer(
            "Filled in.",
            edit("edit_entry", entry, fields=fields(subtitle="Synthetic Fragrance")),
            edit("new_bullet", entry, text="Automated order workflows."),
        )
    )
    chat(api, version, "it's Synthetic Fragrance, i automated order workflows")
    undone = post(api, f"/api/studio/versions/{version}/chat/undo", {})
    assert len(undone["undone"]) == 3 and undone["skipped"] == []
    assert entries(root, version) == before


@pytest.mark.parametrize(
    "text, value",
    [
        ("change gpa to 3.9", "3.9"),
        ("my GPA is 3.85 now", "3.85"),
        ("gpa went from 3.7 to 3.9", "3.9"),
        ("I have a 4.0 GPA", "4.0"),
        ("3.8/4.0 cumulative GPA", "3.8"),
        ("raise the gpa line above the 5000 one", None),
    ],
)
def test_a_stated_gpa_is_read_here_and_hidden_from_the_model(text, value):
    assert chat_actions.stated([text]).get("gpa") == value
    if value:
        assert value not in clean_text(text)
