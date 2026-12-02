"""Application handoffs for board opportunities, built on student-workspace."""

import json
from pathlib import Path

import jsonschema
import pytest
from student_workspace.agent_requests import requests_linked_to
from student_workspace.applications import start_application
from student_workspace.state import WorkspaceStateError

from opportunity_discovery.board import list_workspace_board
from opportunity_discovery.cli import main
from opportunity_discovery.handoff import request_for_opportunity, requests_for_opportunity
from opportunity_discovery.review import apply_workspace_review
from tests.section import register, section
from tests.test_review import make_generation, make_workspace, materialize_review

ROOT = Path(__file__).parent.parent
DEMO = ROOT / "tests" / "fixtures" / "demo"
SCENARIO = json.loads((DEMO / "phase8-application.json").read_text(encoding="utf-8"))
PROMOTED_ID = SCENARIO["opportunity_id"]


def seeded_workspace(tmp_path):
    root = make_workspace(tmp_path)
    manifest = make_generation(tmp_path)
    apply_workspace_review(root, materialize_review(tmp_path), manifest_path=manifest)
    source = root / "sources" / "synthetic-project.md"
    source.write_text("# Synthetic project\nA fictional classroom sensor logger.\n", encoding="utf-8")
    return root


def test_request_snapshots_the_board_record_and_links_the_opportunity(tmp_path, capsys):
    root = seeded_workspace(tmp_path)
    request = SCENARIO["request"]
    result = request_for_opportunity(
        root,
        PROMOTED_ID,
        request["artifact_type"],
        request["request_text"],
        references=tuple(request["references"]),
    )
    assert result["request_path"].startswith("requests/req_")
    assert result["links"] == [{"kind": "opportunity", "id": PROMOTED_ID}]
    assert result["target"] == {"kind": "opportunity", "id": PROMOTED_ID, "url": None}
    folder = root / result["request_path"]
    target = json.loads((folder / "target.json").read_text(encoding="utf-8"))
    board_schema = json.loads((ROOT / "schemas" / "opportunity-board-page.schema.json").read_text())
    snapshot = {key: value for key, value in target.items() if key not in {"kind", "id", "url"}}
    jsonschema.validate(snapshot, board_schema["properties"]["items"]["items"])
    assert target["official_url"] == "https://synthetic.example/official/intern-open"
    assert target["eligibility"]["conclusion"] == "no-known-hard-failure"
    assert requests_for_opportunity(root, PROMOTED_ID)[0]["request_id"] == result["request_id"]
    assert list_workspace_board(root, view="active")["total"] == 2

    assert main(["--json", "request", str(root), PROMOTED_ID, "essay", "Prepare a fake essay."]) == 0
    cli_result = json.loads(capsys.readouterr().out)
    assert (root / cli_result["request_path"] / "request.json").is_file()


def test_request_requires_a_board_record(tmp_path):
    root = seeded_workspace(tmp_path)
    with pytest.raises(WorkspaceStateError, match="not on the private board"):
        request_for_opportunity(root, "opp_" + "0" * 32, "resume", "Synthetic request")
    with pytest.raises(WorkspaceStateError, match="stable opportunity ID"):
        request_for_opportunity(root, "../escape", "resume", "Synthetic request")
    assert list((root / "requests").iterdir()) == []


def test_a_request_made_from_the_board_appears_on_the_open_application(tmp_path):
    root = seeded_workspace(tmp_path)
    register(root)
    application = start_application(root, opportunity_id=PROMOTED_ID)
    result = request_for_opportunity(root, PROMOTED_ID, "essay", "Synthetic request")
    [row] = requests_linked_to(root, "application", application["application_id"])
    assert row["path"] == result["request_path"]
    assert requests_for_opportunity(root, PROMOTED_ID)[0]["path"] == result["request_path"]


def test_the_app_creates_a_request_and_shows_response_states(tmp_path):
    root = seeded_workspace(tmp_path)
    with section(root) as app:
        made = app.post(
            f"/items/{PROMOTED_ID}/requests",
            {
                "artifact_type": "short-answer",
                "request_text": "Write a synthetic short answer using cited private facts.",
                "references": ["sources/synthetic-project.md"],
            },
        )
        [row] = made["item"]["requests"]
        assert row["path"] == made["request_path"] and row["response_status"] == "awaiting-response"

        folder = root / row["path"]
        (folder / "response.json").write_text("{invalid", encoding="utf-8")
        [row] = app.get(f"/items/{PROMOTED_ID}")["requests"]
        assert row["response_status"] == "invalid-response" and row["response_errors"]
        (folder / "drafts" / "answer.txt").write_text("A simple prototype.\n", encoding="utf-8")
        draft = {
            "schema_version": "1.0",
            "request_id": row["request_id"],
            "status": "drafted",
            "artifacts": [{"path": "drafts/answer.txt", "kind": "draft"}],
            "source_refs": ["sources/synthetic-project.md"],
            "notes": "Fictional handoff, not a submission.",
            "custom": {},
        }
        (folder / "response.json").write_text(json.dumps(draft), encoding="utf-8")
        assert app.get(f"/items/{PROMOTED_ID}")["requests"][0]["response_status"] == "drafted"
