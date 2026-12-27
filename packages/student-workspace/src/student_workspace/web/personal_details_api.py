"""Local, student-only personal details settings."""

from __future__ import annotations

import json
from contextlib import suppress
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from starlette.concurrency import run_in_threadpool

from .. import drafting, personal_details, sensitive_patterns
from ..state import WorkspaceStateError


async def _body(request: Request, limit: int) -> dict[str, Any]:
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > limit:
            raise WorkspaceStateError("The supplied data is too large.")
        data.extend(chunk)
    try:
        result = json.loads(data)
        if not isinstance(result, dict):
            raise ValueError
    except ValueError, UnicodeError:
        raise WorkspaceStateError("The supplied data could not be read.") from None
    return result


def personal_details_router(root: Path) -> APIRouter:
    router = APIRouter(prefix="/api/personal-details")

    @router.get("")
    def read() -> dict[str, Any]:
        return personal_details.view(personal_details.load(root))

    @router.post("/inspect")
    async def inspect(request: Request) -> dict[str, Any]:
        payload = await _body(request, 500_000)
        if set(payload) != {"text"} or not isinstance(payload["text"], str):
            raise WorkspaceStateError("Paste text to check it for sensitive number patterns.")
        return {"findings": sensitive_patterns.warnings(payload["text"])}

    @router.post("/{field}")
    async def change(field: str, request: Request) -> dict[str, Any]:
        """Save one personal detail. The body is JSON: `value` (text, or null to remove it),
        `may_include` (whether applications may use it) and `revision` from the current details."""
        limit = 4 * ((personal_details.MAX_TRANSCRIPT_BYTES + 2) // 3) + 4096
        payload = await _body(request, limit if field == "transcript" else 12_000)
        earlier = await run_in_threadpool(personal_details.load, root)
        updated = await run_in_threadpool(personal_details.save, root, field, payload)
        usable = [
            field in saved.values and saved.values[field]["may_include"] for saved in (earlier, updated)
        ]
        added = field if usable == [False, True] else None
        with suppress(WorkspaceStateError, OSError):  # It is saved; each application's page fills it in too.
            await run_in_threadpool(drafting.apply_profile, root, added=added)
        return personal_details.view(updated)

    return router
