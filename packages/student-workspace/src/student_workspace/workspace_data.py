"""The core's data version: one step per resume (Studio) database migration and per workspace change.

A workspace change, such as unregistering a package a version removed, joins this list too, so the
data version rises with it. Every step is safe to run again. Migrations are never deleted.
"""

from __future__ import annotations

import contextlib
import hashlib
import re
from pathlib import Path, PurePosixPath

from .state import STATE_DIR, atomic_json, atomic_text, read_json
from .studio import db as studio_db

# Packages a version removed, with the skills they generated pointers for. The core's migrations
# unregister them; their records stay in the workspace as the student's own.
RETIRED_PACKAGES: dict[str, frozenset[str]] = {
    "academic-planning": frozenset(
        {"plan-academics", "plan-course-schedules", "ucla-class-planner", "audit-academic-planning"}
    ),
}


def migrations() -> list[str]:
    studio = [f"studio/{name}" for name in studio_db.migration_names()]
    # Keep the five 0.9.2 Studio migrations first and append later changes in order.
    return [*studio[:5], "workspace/0001_unregister_academic_planning", *studio[5:]]


def migrate(root: Path) -> None:
    root = Path(root)
    if (root / studio_db.DB_RELATIVE).is_file():
        studio_db.connect(root, upgrade=True).close()
    unregister_retired(root, "academic-planning")


def _digest(path: Path) -> str:
    # Read as refresh_workspace recorded it: text, so line endings compare the same way.
    return hashlib.sha256(path.read_text(encoding="utf-8").encode("utf-8")).hexdigest()


def unregister_retired(root: Path, name: str) -> None:
    """Unregister a removed package and remove only what the app generated for it.

    Its WORKSPACE.md block goes and the rest of the file stays as it was. Its skill pointers go
    while they still match generated.json; one the student edited stays as theirs. Its records
    stay where they are.
    """
    metadata_path = root / STATE_DIR / "workspace.json"
    metadata = read_json(metadata_path, {})
    tools = metadata.get("tools", [])
    kept = [record for record in tools if record.get("name") != name]
    if len(kept) != len(tools):
        metadata["tools"] = kept
        atomic_json(metadata_path, metadata)

    workspace_md = root / "WORKSPACE.md"
    if workspace_md.is_file():
        text = workspace_md.read_text(encoding="utf-8")
        block = re.compile(
            rf"<!-- student-workspace:begin {re.escape(name)} -->\n.*?"
            rf"<!-- student-workspace:end {re.escape(name)} -->\n?",
            re.S,
        )
        trimmed = block.sub("", text)
        if trimmed != text:
            atomic_text(workspace_md, trimmed)

    state_path = root / STATE_DIR / "generated.json"
    state = read_json(state_path, {})
    files = state.get("files")
    if not isinstance(files, dict):
        return
    skills = RETIRED_PACKAGES[name]
    remaining = {}
    for relative, digest in files.items():
        if PurePosixPath(relative).parent.name not in skills:
            remaining[relative] = digest
            continue
        path = root / relative
        if path.is_file() and _digest(path) == digest:
            path.unlink()
            with contextlib.suppress(OSError):
                path.parent.rmdir()
    if remaining != files:
        atomic_json(state_path, {**state, "files": remaining})
