"""End-to-end synthetic walkthrough from fresh workspace to the app and its request files."""

import json
import runpy
from pathlib import Path

from opportunity_discovery.board import list_workspace_board
from tests.section import section

SCRIPT = Path(__file__).parent.parent / "scripts" / "demo_workspace.py"
SCENARIO = json.loads(
    (Path(__file__).parent / "fixtures" / "demo" / "phase8-application.json").read_text(encoding="utf-8")
)


def test_synthetic_demo_app_and_request(tmp_path):
    create_demo = runpy.run_path(str(SCRIPT))["create_demo"]
    root = tmp_path / "Opportunity-Demo"
    result = create_demo(root)
    assert result["counts"] == {"active": 1, "waiting": 1, "dismissed": 2, "history": 1}
    original_request = root / result["request_path"]
    assert (original_request / "response.json").is_file()
    assert (original_request / "drafts" / "synthetic-resume.md").is_file()

    promoted = SCENARIO["opportunity_id"]
    with section(root) as app:  # the demo's own collection, where the app looks for it
        assert app.ids(view="home") == [promoted]
        explore = app.get("/items", view="explore", review_status="unreviewed")
        assert [item["title"] for item in explore["items"]] == ["Unreviewed Materials Internship"]
        assert explore["summary"]["unreviewed_count"] == 1
        counts = app.get("/counts")
        assert {view: counts[view] for view in result["counts"]} == result["counts"]
        started = app.post("", {"opportunity_id": promoted}, prefix="/api/applications")
        assert list_workspace_board(root, view="active", application_status="in-progress")["total"] == 1
        made = app.post(
            f"/items/{promoted}/requests",
            {
                "artifact_type": "essay",
                "request_text": "Prepare a fictional essay using the synthetic source.",
                "references": ["sources/synthetic-project.md"],
            },
        )
        application = app.get(f"/{started['application_id']}", prefix="/api/applications")
    paths = [row["path"] for row in application["requests"]]
    assert made["request_path"] in paths and result["request_path"] in paths  # also the one made before it
    latest = root / made["request_path"]
    request = json.loads((latest / "request.json").read_text(encoding="utf-8"))
    assert request["artifact_type"] == "essay"
    assert not (latest / "response.json").exists()
    assert list((latest / "drafts").iterdir()) == []
