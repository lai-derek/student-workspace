"""Tools add their own sections to the app, the way they publish records for context.

A tool declares an entry point in the `student_workspace.web` group, named like
the tool, that loads a module with:

- `INTERFACE_VERSION`: 1
- `router(root)`: a FastAPI `APIRouter` with relative paths

Its routes are served below `/api/tools/<tool>/`, behind the same request checks
as every other route (`security.py` runs before routing). Only registered tools
are asked. A tool that fails to load shows its error in its own section and
doesn't stop the others.
"""

from __future__ import annotations

from importlib.metadata import EntryPoint, entry_points
from pathlib import Path

from fastapi import APIRouter, FastAPI

from ..state import WorkspaceStateError, require_workspace

INTERFACE_VERSION = 1
ENTRY_POINT_GROUP = "student_workspace.web"


def _entry_points() -> list[EntryPoint]:
    return list(entry_points(group=ENTRY_POINT_GROUP))


def mount_tools(app: FastAPI, root: Path) -> dict[str, str | None]:
    """Add each registered tool's routes; the result says which tools have them and why one failed."""
    root, metadata = require_workspace(root)
    registered = {item.get("name") for item in metadata.get("tools", [])}
    mounted: dict[str, str | None] = {}
    for point in sorted(_entry_points(), key=lambda item: item.name):
        if point.name not in registered:
            continue
        try:
            module = point.load()
            version = getattr(module, "INTERFACE_VERSION", None)
            if version != INTERFACE_VERSION:
                raise WorkspaceStateError(f"unsupported app interface version {version!r}")
            router = module.router(root)
            if not isinstance(router, APIRouter):
                raise WorkspaceStateError("router() must return a FastAPI APIRouter")
            app.include_router(router, prefix=f"/api/tools/{point.name}", tags=[point.name])
        except Exception as exc:  # A broken tool must not stop the rest of the app.
            mounted[point.name] = f"{type(exc).__name__}: {exc}"
            continue
        mounted[point.name] = None
    return mounted
