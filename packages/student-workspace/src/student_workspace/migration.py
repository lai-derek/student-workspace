"""Workspace data between app versions: data versions, the migration step and the command-line gate.

Each package's data version is the length of its migration list (see `tools.data_version`), and
`workspace.json` records the version each tool's data is at. When the app is newer, one migration
step brings every tool up to date: check, back up, migrate, check again, and restore the backup if
the check finds an error that wasn't there before. An app never opens data newer than its own.
"""

from __future__ import annotations

import re
import signal
import threading
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import __version__
from .state import STATE_DIR, WorkspaceStateError, read_json, require_workspace, workspace_lock

BACKUPS = f"{STATE_DIR}/backups"
KEEP_BACKUPS = 3
# Commands that work on a workspace whose data still needs migrating.
UNGATED_COMMANDS = frozenset({"check", "backup", "restore", "migrate"})
_PATH = re.compile(r"[A-Za-z]:[\\/][^\s'\"`]*|(?<![\w.])/(?:[^\s/'\"`]+/)+[^\s'\"`]*")


class MigrationNeeded(WorkspaceStateError):
    """The workspace's data is older than the app; run the migration step first."""


class NewerDataError(WorkspaceStateError):
    """The workspace's data is newer than this app."""

    def __init__(self, message: str, *, needed: str | None, backup: str | None) -> None:
        super().__init__(message)
        self.needed = needed
        self.backup = backup


class MissingPackageError(WorkspaceStateError):
    """The workspace uses a package this copy of the app doesn't have: the app needs repairing."""

    def __init__(self, packages: list[str]) -> None:
        names = ", ".join(packages)
        super().__init__(
            f"This copy of Student Workspace is missing the {names} package that this workspace uses. "
            "Run Setup again to repair the app; the workspace wasn't changed."
        )
        self.packages = packages


class MigrationFailed(WorkspaceStateError):
    """A migration failed and the workspace was restored from the backup made just before it."""


def data_status(root: Path) -> list[dict[str, Any]]:
    """Each registered tool's recorded data version and the version this app's code expects.

    A registered tool whose package the app lacks is a damaged install, never newer data: a version
    that drops a package unregisters it in its own migration first (docs/decisions.md, 2026-12-10).
    Until the core has run that migration, the dropped package's registration is skipped here.
    """
    from .tools import CORE_TOOL, MANIFEST_NAME, data_module, data_version, package_dir
    from .workspace_data import RETIRED_PACKAGES

    _root, metadata = require_workspace(root)
    records = metadata.get("tools", [])
    core: dict[str, Any] = next((record for record in records if record.get("name") == CORE_TOOL), {})
    core_recorded = core.get("data_version")
    core_behind = isinstance(core_recorded, int) and core_recorded < data_version(CORE_TOOL)
    rows = []
    missing = []
    for record in records:
        name = str(record.get("name"))
        if name in RETIRED_PACKAGES and core_behind:
            continue  # the core's migration unregisters it
        recorded = record.get("data_version")
        if not isinstance(recorded, int) or isinstance(recorded, bool) or recorded < 0:
            raise WorkspaceStateError(f"workspace.json has no valid data version for {name}")
        module = data_module(name)
        if module is None and not (package_dir(name) / MANIFEST_NAME).is_file():
            missing.append(name)
            continue
        rows.append({"name": name, "recorded": recorded, "current": data_version(name)})
    if missing:
        raise MissingPackageError(missing)
    return rows


def _refuse_newer(root: Path, rows: list[dict[str, Any]]) -> None:
    newer = [row["name"] for row in rows if row["recorded"] > row["current"]]
    if not newer:
        return
    metadata = read_json(Path(root) / STATE_DIR / "workspace.json", {})
    needed = metadata.get("app_version") if isinstance(metadata.get("app_version"), str) else None
    backup = metadata.get("migration_backup") if isinstance(metadata.get("migration_backup"), str) else None
    version = f"Student Workspace {needed} or later" if needed else "a newer Student Workspace"
    message = (
        f"This workspace was updated by a newer version of Student Workspace than this one "
        f"({__version__}). Install {version} to open it."
    )
    if backup:
        message += f" Or restore the backup made before that update: {backup}"
    raise NewerDataError(message, needed=needed, backup=backup)


def pending_migrations(root: Path) -> list[str]:
    """Tools whose data is behind this app. Refuses data that is ahead of it."""
    rows = data_status(root)
    _refuse_newer(root, rows)
    return [row["name"] for row in rows if row["recorded"] < row["current"]]


def require_current_data(root: Path) -> None:
    """The command-line gate: stop on data that needs migrating or is newer than this app."""
    if pending_migrations(root):
        raise MigrationNeeded(
            "This workspace's data is from an earlier version of Student Workspace. "
            f'Run `student-workspace migrate "{Path(root)}"` first; it backs up the workspace before '
            "changing anything."
        )


def _without_paths(line: str, root: Path) -> str:
    return _PATH.sub("<path>", line.replace(str(root), "<workspace>"))


def check_errors(root: Path) -> Counter[tuple[str, str]]:
    """The workspace check's error lines, without folder paths, so two runs can be compared."""
    from .check import ERROR, check_workspace

    report = check_workspace(root)
    errors: Counter[tuple[str, str]] = Counter()
    for entry in report["results"]:
        if entry["status"] != ERROR:
            continue
        detail = entry["detail"]
        if entry["name"] == "workspace":
            detail = [line for line in detail if line.startswith("[error] ")]
        lines = [_without_paths(line, Path(report["workspace"])) for line in detail]
        errors.update((entry["name"], line) for line in lines or ["check returned an error"])
    return errors


def _prune_backups(root: Path) -> None:
    """Keep the newest few migration backups, failed attempts included, and always the one
    workspace.json names: the backup from before the last successful migration, which an older app
    offers to restore."""
    named = read_json(root / STATE_DIR / "workspace.json", {}).get("migration_backup")
    folder = root / BACKUPS
    for old in sorted(folder.glob("pre-migration-*.zip"))[:-KEEP_BACKUPS]:
        if old.relative_to(root).as_posix() != named:
            old.unlink(missing_ok=True)


@contextmanager
def _no_interruptions() -> Iterator[None]:
    """Ignore Ctrl+C while a rollback runs, so a second one can't leave the workspace half restored."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    previous = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, previous)


def _record_versions(root: Path, names: list[str], backup: str) -> None:
    from .state import atomic_json
    from .tools import data_version

    path = root / STATE_DIR / "workspace.json"
    metadata = read_json(path, {})
    for record in metadata.get("tools", []):
        if record.get("name") in names:
            record["data_version"] = data_version(str(record["name"]))
    metadata["app_version"] = __version__
    metadata["migration_backup"] = backup
    atomic_json(path, metadata)


def migrate_workspace(root: Path) -> dict[str, Any]:
    """The migration step. Without pending migrations it changes nothing and makes no backup."""
    from .recovery import backup_workspace, remove_files_not_in_backup, restore_workspace_backup
    from .tools import data_module

    root, _metadata = require_workspace(root)
    todo = pending_migrations(root)
    if not todo:
        return {"migrated": [], "backup": None, "preexisting_problems": []}
    with workspace_lock(root, "migration", wait=0):
        baseline = check_errors(root)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        relative = f"{BACKUPS}/pre-migration-{stamp}.zip"
        backup = root / relative
        backup_workspace(root, backup, kind="full")
        try:
            for name in todo:
                module = data_module(name)
                if module is not None:
                    module.migrate(root)
            _record_versions(root, todo, relative)
            new = check_errors(root) - baseline
            if new:
                details = "; ".join(f"{name}: {line}" for name, line in new.elements())
                raise WorkspaceStateError(f"the workspace check found new problems: {details}")
        except BaseException as exc:
            # Ctrl+C or any other interruption rolls back too.
            with _no_interruptions():
                undo = root / BACKUPS / f"failed-migration-{stamp}.zip"
                restore_workspace_backup(root, backup, pre_restore_path=undo)
                undo.unlink(missing_ok=True)
                remove_files_not_in_backup(root, backup)
                _prune_backups(root)
            if not isinstance(exc, Exception):
                raise
            raise MigrationFailed(
                f"Updating this workspace's data failed, and the workspace was restored from {relative}. "
                f"What failed: {exc}"
            ) from exc
        _prune_backups(root)
    return {
        "migrated": todo,
        "backup": relative,
        "preexisting_problems": [f"{name}: {line}" for name, line in baseline.elements()],
    }
