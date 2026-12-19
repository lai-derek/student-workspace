"""Google, Handshake, Wellfound and Work at a Startup finds, brought into one saved list (W1 extension)."""

from __future__ import annotations

import json
import socket

import pytest
from student_workspace.state import WorkspaceStateError

from opportunity_discovery import adding, elsewhere, finder, single
from opportunity_discovery.finder import Filters
from tests.section import register
from tests.test_review import make_workspace

GREENHOUSE = "https://boards.greenhouse.io/quietoscillator/jobs/7001"
HANDSHAKE = "https://app.joinhandshake.com/stu/jobs/123456"
WELLFOUND = "https://wellfound.com/jobs/1234567-hardware-intern"
YC = "https://www.workatastartup.com/jobs/55555"


@pytest.fixture
def root(tmp_path, monkeypatch):
    path = make_workspace(tmp_path)
    register(path)

    def refuse(*_args, **_kwargs):
        raise AssertionError("no request may be made to any site here")

    # Every path in this file must work without a single network connection.
    monkeypatch.setattr(socket, "create_connection", refuse)
    return path


def board(root):
    return json.loads((root / ".student-workspace/board.json").read_text(encoding="utf-8"))["opportunities"]


def test_shortcuts_send_only_generic_words_and_are_not_feeds(root):
    filters = Filters(location="Los Angeles", category="hardware", interests=["oscillator"])
    links = {item["origin"]: item for item in elsewhere.shortcuts(filters)}
    assert set(links) == {"google-jobs", "handshake", "wellfound", "work-at-a-startup"}
    assert links["google-jobs"]["sends"] == "hardware internship Los Angeles jobs"
    assert "oscillator" not in links["google-jobs"]["url"]  # interests are private matching inputs
    assert all(item["automatic"] is False for item in links.values())
    street = elsewhere.shortcuts(Filters(location="123 Main St"))
    assert "Main" not in street[0]["url"]
    assert elsewhere.coverage(root)["shortcuts_are_feeds"] is False


@pytest.mark.parametrize("url", [HANDSHAKE, WELLFOUND, YC, "https://www.ycombinator.com/companies/x/jobs/y"])
def test_restricted_boards_are_never_read(root, url):
    result = adding.add_link(root, url)
    assert result["status"] == "needs-input"
    assert finder.gated(url) or single.login_only(url)
    assert single.fetch_posting(None, url).raw is None  # type: ignore[arg-type]


def test_a_reference_is_private_unverified_and_keeps_its_origin(root):
    result = elsewhere.add_reference(
        root,
        origin="handshake",
        role="Analog Test Intern",
        company="Quiet Oscillator Co",
        link=HANDSHAKE,
        deadline="2027-02-01",
        notes="Campus-only post; asked about summer start.",
    )
    assert result["status"] == "added"
    record = board(root)[result["opportunity_id"]]
    assert record["board_state"] == "research_needed"  # a save never starts an application
    assert record["collector_snapshot"]["opening"] == "unknown"
    assert record["collector_snapshot"]["canonical_url"] is None  # a sign-in link is not the posting
    assert record["added"]["notes"].startswith("Campus-only")
    assert [o["origin"] for o in record["added"]["origins"]] == ["handshake"]
    role = finder.role_result(record["collector_snapshot"], origin="added")
    assert role["opening"] == "unknown" and role["deadline"] == "2027-02-01"
    with pytest.raises(WorkspaceStateError, match="where you found it"):
        elsewhere.add_reference(root, origin="indeed", role="X Intern", company="Y")


def test_one_requisition_from_two_sites_is_one_role_with_both_origins(root):
    first = elsewhere.add_reference(
        root, origin="google-jobs", role="Analog Test Intern", company="Quiet Oscillator Co", link=GREENHOUSE
    )
    second = elsewhere.add_reference(
        root, origin="wellfound", role="Analog Test Intern", company="Quiet Oscillator Co", link=GREENHOUSE
    )
    assert first["opportunity_id"] == second["opportunity_id"] == single.link_identity(GREENHOUSE)
    assert second["status"] == "existing" and second["origins"] == ["google-jobs", "wellfound"]
    other = elsewhere.add_reference(
        root,
        origin="google-jobs",
        role="Analog Test Intern",
        company="Quiet Oscillator Co",
        link="https://boards.greenhouse.io/quietoscillator/jobs/7002",
    )
    assert other["opportunity_id"] != first["opportunity_id"]  # a distinct requisition stays distinct
    coverage = elsewhere.coverage(root)
    assert coverage["references"] == 2
    assert coverage["references_by_origin"] == {"google-jobs": 2, "wellfound": 1}
