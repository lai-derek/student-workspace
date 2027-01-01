"""Practice continuity works offline and stays out of shared and model-facing records."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest
import typst
from tests import test_guided_practice, test_submissions
from tests.test_guided_practice import _body
from tests.test_submissions import WRITE, client, recall_url

from student_workspace import applications, drafting, search, submissions
from student_workspace.agent import ToolContext, workspace_tools
from student_workspace.agent.privacy import clean_text
from student_workspace.agent.provider import Provider
from student_workspace.state import WorkspaceStateError
from student_workspace.studio.store import Studio

PRIVATE_PATH = ".student-workspace/interview-prep/notes.json"
GAP = "Rehearse the synthetic cobaltquartz observation."
workspace_root = test_submissions.root
provider_fixture = test_guided_practice.model


def _external(root: Path, app: dict) -> dict:
    file = f"{app['path']}/Example.pdf"
    (root / file).write_bytes(typst.compile(b"Example external resume"))
    return submissions.record_submission(
        root,
        app["application_id"],
        files=[file],
        resume_file=file,
        resume_lines=["Projects", "Calibrated the filter circuit.", "Calibrated the filter circuit."],
    )


def _target(view: dict, label: str) -> str:
    return next(item["id"] for item in view["targets"] if item["label"] == label)


def _create(target: str, text: str = GAP, kind: str = "gap") -> dict:
    return {"action": "create", "consent": True, "kind": kind, "text": text, "target": target}


def test_offline_notes_require_consent_and_keep_external_lines_isolated(
    workspace_root: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def no_provider(*_args, **_kwargs):
        pytest.fail("Offline notes must not access the AI provider")

    monkeypatch.setattr(Provider, "status", no_provider)
    monkeypatch.setattr(Provider, "respond", no_provider)
    root = workspace_root
    app = applications.start_application(root, title="Example")
    first, second = _external(root, app), _external(root, app)
    session = client(root)
    recall = recall_url(app, first)
    path, other = recall + "/notes", recall_url(app, second) + "/notes"
    assert session.get(recall).status_code == 200
    view = session.get(path)
    assert view.headers["cache-control"] == "no-store"
    assert view.json()["notes"] == []
    target = _target(view.json(), "PDF line 3 · Calibrated the filter circuit.")
    assert target != _target(view.json(), "PDF line 2 · Calibrated the filter circuit.")
    assert target != _target(session.get(other).json(), "PDF line 3 · Calibrated the filter circuit.")
    body = _create(target)
    assert session.post(path, json=body).status_code == 403
    for invalid in (
        {key: value for key, value in body.items() if key != "consent"},
        body | {"consent": False},
        body | {"consent": 1},
        body | {"unexpected": GAP},
        body | {"text": "Password: cobaltquartz-shadow"},
        body | {"text": "I tested an endpoint. Access token: cobaltquartz-inline"},
        body | {"text": "Refresh token:\n\ncobaltquartz-next"},
        body | {"text": "Auth token： cobaltquartz-normalized"},
        body | {"text": "The API key is cobaltquartz-declaration"},
        body | {"text": "The tests passed, and THE API KEY IS\ncobaltquartz-split-declaration"},
        body | {"text": "The private key\ncobaltquartz-bare-split"},
        body | {"text": "Synthetic 123-45-6789"},
        body | {"text": "My medication is cobaltquartz."},
        body | {"text": "Tax document: cobaltquartz"},
        body | {"text": "CVV: cobaltquartz"},
        body | {"text": "0123456789 cobaltquartz " * 250},
    ):
        rejected = session.post(path, headers=WRITE, json=invalid)
        assert rejected.status_code == 400
        assert "cobaltquartz" not in rejected.text and "123-45-6789" not in rejected.text
    assert session.post(other, headers=WRITE, json=body).status_code == 400
    assert not (root / PRIVATE_PATH).exists()
    assert "cobaltquartz" not in caplog.text

    assert session.post(path, headers=WRITE, json=body).status_code == 200
    assert session.post(path, headers=WRITE, json=body).status_code == 200
    [note] = client(root).get(path).json()["notes"]
    assert note["text"] == GAP and note["target"] == target and not note["resolved"]
    assert session.get(other).json()["notes"] == []
    edit = {
        "action": "edit",
        "id": note["id"],
        "revision": note["revision"],
        "kind": "gap",
        "text": "I tested API key rotation.",
        "resolved": True,
    }
    assert session.post(other, headers=WRITE, json=edit).status_code == 400
    before_edit = (root / PRIVATE_PATH).read_bytes()
    for text in (
        "Private key\ncobaltquartz-edit",
        "The fixture passed. Its API key was cobaltquartz-inline-edit.",
        "• **THE API KEY IS:**\n\ncobaltquartz-split-edit",
    ):
        invalid = session.post(path, headers=WRITE, json=edit | {"text": text})
        assert invalid.status_code == 400 and "cobaltquartz" not in invalid.text
        assert (root / PRIVATE_PATH).read_bytes() == before_edit
    assert session.post(path, headers=WRITE, json=edit).status_code == 200
    assert session.post(path, headers=WRITE, json=edit).status_code == 400
    [edited] = session.get(path).json()["notes"]
    assert edited["text"] == edit["text"] and edited["resolved"]
    delete = {"action": "delete", "id": edited["id"], "revision": edited["revision"]}
    assert session.post(path, headers=WRITE, json=delete).status_code == 200
    assert session.post(path, headers=WRITE, json=edit).status_code == 400
    assert session.get(path).json()["notes"] == []
    assert edited["text"] not in (root / PRIVATE_PATH).read_text(encoding="utf-8")


def test_studio_notes_share_only_an_unchanged_archived_item_and_survive_archive_loss(
    workspace_root: Path,
) -> None:
    root = workspace_root
    original = "Measured drift over five repeat runs."
    with Studio(root) as studio:
        _, a = studio.create_resume("Test résumé", header={"name": "Synthetic Student", "contact": []})
        section = studio.add_section(a, "Projects", "project")
        entry = studio.create_entry("project", "Synthetic fixture")
        studio.add_entry_to_section(section, entry)
        bullet = studio.add_bullet(a, entry, original)
        b = studio.new_version(a)
        studio.edit_bullet(b, bullet, "Measured drift over nine repeat runs.")
        other_entry = studio.create_entry("project", "Synthetic fixture")
        other_section = studio.add_section(b, "Projects", "project")
        studio.add_entry_to_section(other_section, other_entry)
        studio.add_bullet(b, other_entry, original)
    app = applications.start_application(root, title="Example")
    second_app = applications.start_application(root, title="Example other")
    first = submissions.record_submission(root, app["application_id"], version_id=a)
    unchanged = submissions.record_submission(root, second_app["application_id"], version_id=a)
    changed = submissions.record_submission(root, app["application_id"], version_id=b)
    path = recall_url(app, first) + "/notes"
    session = client(root)
    source = _target(session.get(path).json(), f"Synthetic fixture · {original}")
    for kind, text in (
        ("original", "I chose the test window."),
        ("later", "I learned to check temperature drift."),
    ):
        assert session.post(path, headers=WRITE, json=_create(source, text, kind)).status_code == 200
    shared_view = session.get(recall_url(second_app, unchanged) + "/notes").json()
    assert {note["kind"] for note in shared_view["notes"]} == {"original", "later"}
    assert {note["target"] for note in shared_view["notes"]} == {
        _target(shared_view, f"Synthetic fixture · {original}")
    }
    assert session.get(recall_url(app, changed) + "/notes").json()["notes"] == []
    wrong_app = recall_url(second_app, first) + "/notes"
    assert session.get(wrong_app).status_code == 400

    (root / first["path"] / "resume-structure.json").write_text("{}", encoding="utf-8")
    assert session.get(path.removesuffix("/notes")).status_code == 400
    detached = session.get(path).json()
    assert not detached["targets"] and len(detached["notes"]) == 2
    assert all(note["target"] is None for note in detached["notes"])
    assert session.post(path, headers=WRITE, json=_create(source)).status_code == 400
    (root / first["path"] / "submission.json").unlink()
    record = session.get(f"/api/applications/{app['application_id']}").json()
    [missing] = [row for row in record["submissions"] if row["path"] == first["path"]]
    assert missing["submission_id"] == first["submission_id"]
    note = detached["notes"][0]
    assert (
        session.post(
            path,
            headers=WRITE,
            json={
                "action": "delete",
                "id": note["id"],
                "revision": note["revision"],
            },
        ).status_code
        == 200
    )
    assert len(session.get(path).json()["notes"]) == 1


def test_saved_notes_stay_out_of_search_agent_drafts_applications_and_provider(
    workspace_root: Path, provider_fixture: tuple[list, list], caplog: pytest.LogCaptureFixture
) -> None:
    root = workspace_root
    app = applications.start_application(root, title="Example")
    sent = _external(root, app)
    session = client(root)
    recall = recall_url(app, sent)
    guided, notes = recall + "/guided", recall + "/notes"
    material = session.get(guided).json()
    calls, results = provider_fixture
    question = "How did you check the effect of calibration?"
    results.extend(
        [
            {"line": 2, "question": question},
            {
                "items": [
                    {
                        "line": 2,
                        "observation": "You described a test.",
                        "practice": "Explain the test window.",
                    }
                ]
            },
            {"line": 2, "question": question},
        ]
    )
    body = _body(material, line=2)
    assert session.post(guided, headers=WRITE, json=body).status_code == 200
    debrief = session.post(
        guided,
        headers=WRITE,
        json=body
        | {
            "action": "finish",
            "turns": [{"line": 2, "question": question, "answer": "I ran repeated bench tests."}],
        },
    )
    [item] = debrief.json()["items"]
    target = _target(session.get(notes).json(), "PDF line 3 · Calibrated the filter circuit.")
    assert item["note_target"] == target
    assert not (root / PRIVATE_PATH).exists()

    identifier = app["application_id"]
    application_url = f"/api/applications/{identifier}"
    before = session.get(application_url).json()
    draft_before = drafting.read(root, identifier)
    assert session.post(notes, headers=WRITE, json=_create(target)).status_code == 200
    assert session.get(application_url).json() == before
    assert drafting.read(root, identifier) == draft_before
    outcome = search.find(root, "cobaltquartz")
    assert outcome["evidence"] == [] and outcome["records"] == []
    tools = {tool.name: tool for tool in workspace_tools.declare().tools}
    context = ToolContext(root, {}, lambda: None, lambda *_: {}, lambda *_: {}, clean_text)
    with pytest.raises(WorkspaceStateError):
        tools["read_file"].invoke(context, {"path": PRIVATE_PATH})
    with pytest.raises(WorkspaceStateError):
        tools["search_workspace"].invoke(context, {"path": PRIVATE_PATH, "query": "cobaltquartz"})
    assert tools["search_workspace"].invoke(context, {"query": "cobaltquartz"})["matches"] == []
    assert session.post(guided, headers=WRITE, json=body).status_code == 200
    assert "cobaltquartz" not in json.dumps(calls)
    assert target not in json.dumps(calls)
    assert "cobaltquartz" not in caplog.text


@pytest.mark.parametrize(
    "damage",
    [
        "resume-null",
        "files-null",
        "forged-identity",
        "missing-record",
        "unreadable-record",
        "invalid-json-with-matching-hash",
        "malformed-resume-with-matching-hash",
        "malformed-files-with-matching-hash",
        "malformed-file-entry-with-matching-hash",
        "missing-folder",
        "missing-pdf",
        "changed-structure",
    ],
)
def test_damaged_submission_keeps_saved_notes_accessible(workspace_root: Path, damage: str) -> None:
    root = workspace_root
    app = applications.start_application(root, title="Example")
    sent = _external(root, app)
    session = client(root)
    recall = recall_url(app, sent)
    notes = recall + "/notes"
    target = _target(session.get(notes).json(), "Whole résumé")
    assert session.post(notes, headers=WRITE, json=_create(target)).status_code == 200

    archive = root / sent["path"]
    record_path = archive / "submission.json"
    record = json.loads(record_path.read_bytes())
    if damage == "missing-folder":
        shutil.rmtree(archive)
    elif damage == "missing-record":
        record_path.unlink()
    elif damage == "unreadable-record":
        record_path.unlink()
        record_path.mkdir()
    elif damage == "missing-pdf":
        (archive / record["resume"]["file"]).unlink()
    elif damage == "changed-structure":
        (archive / record["resume"]["structure"]).write_text("{}", encoding="utf-8")
    else:
        updates = {
            "resume-null": {"resume": None},
            "files-null": {"files": None},
            "forged-identity": {
                "submission_id": "sub_000000000000",
                "note": "untrusted-record-note",
                "files": [{"name": "untrusted-file"}],
            },
            "malformed-resume-with-matching-hash": {"resume": ["untrusted-resume"]},
            "malformed-files-with-matching-hash": {"files": None},
            "malformed-file-entry-with-matching-hash": {"files": [*record["files"], None]},
        }
        raw = (
            b"{"
            if damage == "invalid-json-with-matching-hash"
            else json.dumps(record | updates[damage]).encode("utf-8")
        )
        record_path.write_bytes(raw)
        if damage.endswith("-with-matching-hash"):
            # Exercise malformed data independently of the hash-mismatch path.
            identifier = app["application_id"]
            folder = root / app["path"]
            document = applications.read_record(root, folder)
            document["submissions"][0]["sha256"] = hashlib.sha256(raw).hexdigest()
            applications._save(root, folder, document)
            assert applications.find_application(root, identifier)["submissions"] == document["submissions"]

    response = session.get(f"/api/applications/{app['application_id']}")
    assert response.status_code == 200, response.text
    [row] = response.json()["submissions"]
    assert row["submission_id"] == sent["submission_id"]
    assert row["path"] == sent["path"]
    assert row["problems"]
    if damage not in {"missing-pdf", "changed-structure"}:
        assert not {"resume", "files", "note"}.intersection(row)
        assert "untrusted" not in response.text
    for path in (recall, recall + "/guided"):
        assert session.get(path).status_code == 400

    view = session.get(notes).json()
    assert view["targets"] == []
    [saved] = view["notes"]
    assert saved["text"] == GAP and saved["target"] is None
    assert session.post(notes, headers=WRITE, json=_create(target)).status_code == 400
    delete = {"action": "delete", "id": saved["id"], "revision": saved["revision"]}
    assert session.post(notes, headers=WRITE, json=delete).status_code == 200
    assert session.get(notes).json()["notes"] == []


def test_interrupted_legacy_submission_is_listed_without_practice(workspace_root: Path) -> None:
    root = workspace_root
    app = applications.start_application(root, title="Example")
    sent = _external(root, app)
    folder = root / app["path"]
    document = applications.read_record(root, folder)
    document["submissions"] = []
    applications._save(root, folder, document)

    session = client(root)
    [row] = session.get(f"/api/applications/{app['application_id']}").json()["submissions"]
    assert row["interrupted"] is True
    assert row["files"] == sent["files"]
    assert "interrupted" in row["problems"][0]
    recall = recall_url(app, sent)
    for path in (recall, recall + "/guided", recall + "/notes"):
        assert session.get(path).status_code == 400
