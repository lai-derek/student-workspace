"""Synthetic Home and Explore behavior across the public/private boundary."""

import hashlib
import json

import pytest
from student_workspace.state import WorkspaceStateError

from opportunity_discovery.actions import mark_workspace_opportunity
from opportunity_discovery.discovery import list_curated_home, list_explore
from opportunity_discovery.review import apply_workspace_review
from tests.section import section
from tests.test_review import make_generation, make_workspace, materialize_review

PROMOTED = "opp_239f53013db5046110ffb26dfb5c5188"
RESEARCH = "opp_62275629da8a983b921695cc4ce53996"
UNREVIEWED = "opp_3cf744c778c9ceccceb50d064383d337"


def add_review_queue(manifest_path):
    output = manifest_path.parent
    payload = (output / "candidates.jsonl").read_bytes()
    (output / "review_queue.jsonl").write_bytes(payload)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["files"].append(
        {
            "filename": "review_queue.jsonl",
            "sha256": hashlib.sha256(payload).hexdigest(),
            "bytes": len(payload),
        }
    )
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")


def test_imported_decisions_drive_home_order_and_user_state(tmp_path):
    root = make_workspace(tmp_path)
    manifest = make_generation(tmp_path)
    add_review_queue(manifest)

    def reverse_priority(document):
        first, second = document["decisions"][:2]
        first["disposition"] = "defer"
        first["reason_codes"] = ["research-missing-facts"]
        second["disposition"] = "promote"
        second["reason_codes"] = ["profile-relevant", "official-page-current"]
        second["official_evidence"]["availability"] = "open"
        second["verification"]["supports_current_opportunity"] = True
        second["eligibility"]["conclusion"] = "no-known-hard-failure"

    apply_workspace_review(root, materialize_review(tmp_path, reverse_priority), manifest_path=manifest)
    curated = list_curated_home(root)
    assert [item["opportunity_id"] for item in curated["items"]] == [RESEARCH, PROMOTED]
    first, second = curated["items"]
    assert first["review"]["reason_codes"] == ["profile-relevant", "official-page-current"]
    assert first["next_action"].startswith("Recheck the official page")
    assert "availability or eligibility facts" in second["next_action"]

    # Imported reviews are optional evidence on Recommended, not a gate.
    from datetime import UTC, datetime

    now = datetime.now(UTC).isoformat()
    payload_rows = [
        json.loads(line) for line in (manifest.parent / "candidates.jsonl").read_text().splitlines()
    ]
    for row in payload_rows:
        row.update(active=True, first_seen=now, last_changed=now, routing_state="included")
    payload = "".join(json.dumps(row, sort_keys=True) + "\n" for row in payload_rows).encode()
    (manifest.parent / "candidates.jsonl").write_bytes(payload)
    manifest_data = json.loads(manifest.read_text(encoding="utf-8"))
    next(entry for entry in manifest_data["files"] if entry["filename"] == "candidates.jsonl")["sha256"] = (
        hashlib.sha256(payload).hexdigest()
    )
    manifest.write_text(json.dumps(manifest_data), encoding="utf-8")
    with section(root, manifest) as app:
        rec = app.get("/items", view="recommended")
        by_id = {item["opportunity_id"]: item for item in rec["items"]}
        assert RESEARCH in by_id and PROMOTED in by_id and UNREVIEWED in by_id
        assert by_id[RESEARCH]["review_status"] == "reviewed"
        assert by_id[RESEARCH]["next_action"].startswith("Recheck the official page")
        assert "availability or eligibility facts" in by_id[PROMOTED]["next_action"]
        assert by_id[UNREVIEWED]["review_status"] == "unreviewed"

    mark_workspace_opportunity(root, RESEARCH, "done")
    assert [item["opportunity_id"] for item in list_curated_home(root)["items"]] == [PROMOTED]
    explore = list_explore(root, manifest)
    assert explore["reviewed_count"] == 4  # Done remains a reviewed private decision.


def test_unreviewed_outside_imported_batch_remains_searchable_in_explore(tmp_path):
    root = make_workspace(tmp_path)
    manifest = make_generation(tmp_path)
    add_review_queue(manifest)
    apply_workspace_review(root, materialize_review(tmp_path), manifest_path=manifest)

    page = list_explore(root, manifest, search="Embedded Firmware Internship", review_status="unreviewed")
    assert page["queue_count"] == 5
    assert page["reviewed_count"] == 4
    assert page["unreviewed_count"] == 1
    assert [item["opportunity_id"] for item in page["items"]] == [UNREVIEWED]
    with section(root, manifest) as app:
        found = app.get(
            "/items", view="explore", search="Embedded Firmware Internship", review_status="unreviewed"
        )
        assert [item["opportunity_id"] for item in found["items"]] == [UNREVIEWED]
        summary = found["summary"]
        assert (summary["queue_count"], summary["reviewed_count"], summary["unreviewed_count"]) == (5, 4, 1)


def test_absent_or_failed_review_is_not_an_empty_opportunity_judgment(tmp_path):
    root = make_workspace(tmp_path)
    manifest = make_generation(tmp_path)
    add_review_queue(manifest)
    with section(root, manifest) as app:
        home = app.get("/items", view="home")
        assert home["items"] == [] and home["reviewed_count"] == 0
        assert app.get("/summary")["unreviewed_count"] == 5
        assert UNREVIEWED in app.ids(view="explore")

    def bad_generation(document):
        document["packet_generation_id"] = "b" * 64

    with pytest.raises(WorkspaceStateError, match="generation_id does not match"):
        apply_workspace_review(root, materialize_review(tmp_path, bad_generation), manifest_path=manifest)
    with section(root, manifest) as app:
        assert app.get("/items", view="home")["reviewed_count"] == 0

    queue_path = manifest.parent / "review_queue.jsonl"
    queue_path.write_text(queue_path.read_text(encoding="utf-8") + "{}\n", encoding="utf-8")
    with section(root, manifest) as app:
        unavailable = app.get("/items", view="explore")
        assert unavailable["items"] == [] and "hash does not match" in unavailable["summary"]["error"]
        assert unavailable["summary"]["queue_count"] is None
        assert unavailable["summary"]["not_collected"] is False
        assert app.get("/items", view="home")["items"] == []  # the rest still works


def test_before_the_first_collection_explore_is_empty_not_broken(tmp_path):
    root = make_workspace(tmp_path)
    missing = tmp_path / "never-collected" / "export_manifest.json"
    with section(root, missing) as app:
        for summary in (app.get("/summary"), app.get("/items", view="explore")["summary"]):
            assert summary["not_collected"] is True
            assert "No leads collected yet" in summary["error"] and "Errno" not in summary["error"]


def test_explore_filters_type_and_shows_newly_discovered_first(tmp_path):
    root = make_workspace(tmp_path)
    manifest_path = make_generation(tmp_path)
    add_review_queue(manifest_path)
    queue_path = manifest_path.parent / "review_queue.jsonl"
    rows = [json.loads(line) for line in queue_path.read_text(encoding="utf-8").splitlines()]
    rows[0].update(engagement_type="internship", first_seen="2026-09-28T00:00:00Z", location_text="Boston")
    rows[1].update(engagement_type="program", first_seen="2026-09-29T00:00:00Z")
    payload = "".join(json.dumps(row) + "\n" for row in rows).encode("utf-8")
    queue_path.write_bytes(payload)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    next(entry for entry in manifest["files"] if entry["filename"] == "review_queue.jsonl")["sha256"] = (
        hashlib.sha256(payload).hexdigest()
    )
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    page = list_explore(root, manifest_path)
    assert page["items"][0]["opportunity_id"] == RESEARCH
    internship = list_explore(root, manifest_path, engagement_type="internship")
    assert [item["opportunity_id"] for item in internship["items"]] == [PROMOTED]
    assert [
        item["opportunity_id"] for item in list_explore(root, manifest_path, search="Boston")["items"]
    ] == [PROMOTED]
    with section(root, manifest_path) as app:
        [program] = app.get("/items", view="explore", engagement_type="program")["items"]
    assert program["first_seen"].startswith("2026-09-29")


def test_explore_returns_source_text_as_data(tmp_path):
    root = make_workspace(tmp_path)
    manifest_path = make_generation(tmp_path)
    add_review_queue(manifest_path)
    queue_path = manifest_path.parent / "review_queue.jsonl"
    rows = [json.loads(line) for line in queue_path.read_text(encoding="utf-8").splitlines()]
    rows[0]["title"] = '<script>alert("lead")</script>'
    payload = "".join(json.dumps(row) + "\n" for row in rows).encode("utf-8")
    queue_path.write_bytes(payload)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    next(entry for entry in manifest["files"] if entry["filename"] == "review_queue.jsonl")["sha256"] = (
        hashlib.sha256(payload).hexdigest()
    )
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    with section(root, manifest_path) as app:
        response = app.client.get(
            "/api/tools/opportunity-discovery/items", params={"view": "explore", "search": "script"}
        )
    # JSON, which the interface shows as text; the app's policy also blocks inline scripts.
    assert response.headers["content-type"] == "application/json"
    assert "script-src 'self'" in response.headers["content-security-policy"]
    assert response.json()["items"][0]["title"] == '<script>alert("lead")</script>'


def test_review_timestamp_without_imported_disposition_does_not_count_as_review(tmp_path):
    root = make_workspace(tmp_path)
    manifest_path = make_generation(tmp_path)
    add_review_queue(manifest_path)
    board = {
        "schema_version": "1.0",
        "updated_at": None,
        "opportunities": {
            UNREVIEWED: {
                "opportunity_id": UNREVIEWED,
                "review": {"reviewed_at": "2026-09-29T00:00:00Z"},
            }
        },
        "custom": {},
    }
    (root / ".student-workspace" / "board.json").write_text(json.dumps(board), encoding="utf-8")
    assert list_curated_home(root)["reviewed_count"] == 0
    assert list_explore(root, manifest_path)["unreviewed_count"] == 5
