"""Agent requests for board opportunities, built on student-workspace."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from student_workspace.agent_requests import create_request, requests_linked_to
from student_workspace.state import WorkspaceStateError

from .board import list_workspace_board
from .review import OPPORTUNITY_ID


def opportunity_item(
    root: Path, opportunity_id: str, *, include_posting_details: bool = False
) -> dict[str, Any]:
    if not OPPORTUNITY_ID.fullmatch(opportunity_id):
        raise WorkspaceStateError("opportunity_id must be a stable opportunity ID")
    matches = list_workspace_board(
        root, view="all", search=opportunity_id, limit=200, include_posting_details=include_posting_details
    )["items"]
    item = next((value for value in matches if value["opportunity_id"] == opportunity_id), None)
    if item is None:
        raise WorkspaceStateError(f"{opportunity_id} is not on the private board")
    return dict(item)


def request_for_opportunity(
    root: Path,
    opportunity_id: str,
    artifact_type: str,
    request_text: str,
    *,
    references: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Create a request with the board snapshot, linked to the open application if there is one."""
    item = opportunity_item(root, opportunity_id)
    links = [{"kind": "opportunity", "id": opportunity_id}]
    if item["application"] and item["application"]["open"]:
        links.append({"kind": "application", "id": item["application"]["application_id"]})
    return create_request(
        root,
        {**item, "kind": "opportunity", "id": opportunity_id, "url": None},
        artifact_type,
        request_text,
        links=links,
        references=references,
    )


def requests_for_opportunity(root: Path, opportunity_id: str) -> list[dict[str, Any]]:
    return requests_linked_to(root, "opportunity", opportunity_id)[:10]
