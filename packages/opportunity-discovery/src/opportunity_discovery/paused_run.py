"""A paused refresh: the sources one app collection has finished, so Resume skips them.

Only the app's collection writes this file, after each source it finishes. A run that
completes, from the app or the command line, removes it. A paused run expires after a day:
its first results are then as old as the app's idea of current data (`collection.FRESH_FOR`),
so Refresh starts over instead of publishing a mix of old and new checks.
"""

from __future__ import annotations

import contextlib
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from student_workspace.state import WorkspaceStateError, atomic_json, parse_timestamp, read_json

from .models import RunSummary

FILENAME = "paused_run.json"
EXPIRES_AFTER = timedelta(hours=24)


@dataclass
class PausedRun:
    run_id: str = ""
    started_at: str = ""
    # None until the run has chosen its sources; then every source this refresh checks.
    targets: list[str] | None = None
    finished: list[str] = field(default_factory=list)
    successful: list[str] = field(default_factory=list)
    # Closure detection needs what each successful source saw and what was expected at the start.
    observed: dict[str, list[str]] = field(default_factory=dict)
    expected: dict[str, list[str]] = field(default_factory=dict)
    # Closures are counted once, even if the app stops while the run is publishing.
    closed: bool = False
    summary: dict[str, Any] = field(default_factory=dict)

    @property
    def collecting(self) -> bool:
        """Sources remain; past the last one the run only finishes and publishes."""
        return self.targets is not None and len(self.finished) < len(self.targets)

    def run_summary(self) -> RunSummary:
        fields = {key: value for key, value in self.summary.items() if key in RunSummary.__dataclass_fields__}
        return RunSummary(**{"run_id": self.run_id, "started_at": self.started_at, **fields})


def path(data_dir: Path) -> Path:
    return data_dir / FILENAME


def load(data_dir: Path, *, now: datetime | None = None) -> PausedRun | None:
    """The paused run to resume, or None when there is none, it is unreadable or it expired."""
    try:
        doc = read_json(path(data_dir), {})
        if not doc:
            return None
        run = PausedRun(**{key: doc[key] for key in PausedRun.__dataclass_fields__ if key in doc})
        started = parse_timestamp(run.started_at, "paused run start")
    except WorkspaceStateError, TypeError, ValueError:
        return None
    if not run.run_id or run.targets is None:
        return None
    if not timedelta(0) <= (now or datetime.now(UTC)) - started < EXPIRES_AFTER:
        return None
    return run


def unpublished(data_dir: Path, manifest: Path) -> bool:
    """A paused run saved results after the last export: the app stopped before publishing them."""
    run = load(data_dir)
    if run is None or not run.finished:
        return False
    try:
        return path(data_dir).stat().st_mtime_ns > manifest.stat().st_mtime_ns
    except FileNotFoundError:
        return True


def save(data_dir: Path, run: PausedRun) -> None:
    atomic_json(path(data_dir), asdict(run))


def clear(data_dir: Path) -> None:
    with contextlib.suppress(FileNotFoundError):
        path(data_dir).unlink()
