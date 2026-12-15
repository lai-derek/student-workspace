"""The shared collection job behind Collect now and the Assistant."""

from __future__ import annotations

import logging
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event, Lock, Thread
from typing import Any

from student_workspace.state import WorkspaceStateError, parse_timestamp, read_json

from .auto_evaluation import after_collection
from .config import EngineConfig, load_workspace_config
from .discovery import default_manifest_path, load_current_queue
from .lock import RunLock
from .models import RunSummary
from .runner import ensure_ready, run_full_workflow

log = logging.getLogger(__name__)
FRESH_FOR = timedelta(hours=24)
_guard = Lock()
_jobs: dict[Path, CollectionJob] = {}


@dataclass
class CollectionJob:
    result: dict[str, Any] = field(default_factory=lambda: {"status": "running", "checked": 0})
    finished: Event = field(default_factory=Event)


def _fresh(root: Path) -> bool:
    try:
        path = default_manifest_path(root)
        manifest = read_json(path, {})
        summary = read_json(path.with_name("run_summary.json"), {})
        generated = parse_timestamp(manifest.get("generated_at"), "collection date")
        if summary.get("exit_code", 0) or not timedelta(0) <= datetime.now(UTC) - generated < FRESH_FOR:
            return False
        load_current_queue(path, filename="candidates.jsonl")
        return True
    except WorkspaceStateError:
        return False


def _progress(summary: RunSummary, status: str) -> dict[str, Any]:
    sources = summary.detail.get("sources", {})
    failures = summary.detail.get("failures", {})
    messages = {source: "Source could not be checked." for source in failures}
    for source, result in sources.items():
        if isinstance(result, dict) and result.get("state") not in {"healthy", "valid-empty"}:
            messages[source] = str(result.get("state") or "Source could not be checked.")[:300]
    return {
        "status": status,
        "checked": summary.sources_succeeded + summary.sources_failed,
        "total": summary.detail.get("due_sources", 0),
        "failed": summary.sources_failed,
        "failures": messages,
    }


def _collect(
    job: CollectionJob,
    cfg: EngineConfig,
    lock: RunLock,
    force: bool,
    root: Path,
    auto_evaluate: bool,
) -> None:
    evaluate = False
    try:

        def progress(summary: RunSummary) -> None:
            job.result = _progress(summary, "running")

        with closing(ensure_ready(cfg)) as conn:
            code, summary = run_full_workflow(conn, cfg, force=force, progress=progress)
        job.result = _progress(summary, "completed" if not code else "failed")
        evaluate = auto_evaluate and not code and summary.sources_succeeded > 0
        if evaluate:
            job.result["evaluating"] = True
    except Exception:
        log.exception("Could not complete opportunity collection")
        job.result = {"status": "failed", "message": "Collection could not finish. See the collector log."}
    finally:
        lock.release()
        job.finished.set()
    if evaluate:
        try:
            after_collection(root)
        finally:
            job.result = {**job.result, "evaluating": False}


def start(root: Path, *, force: bool, auto_evaluate: bool = False) -> CollectionJob | None:
    """Join an active app job or start the normal collector under its CLI lock."""
    root = root.resolve()
    with _guard:
        current = _jobs.get(root)
        if current is not None and not current.finished.is_set():
            return current
        if not force and _fresh(root):
            return None
        cfg, errors = load_workspace_config(root)
        if errors:
            raise WorkspaceStateError("Collection configuration could not be loaded: " + errors[0])
        lock = RunLock(cfg.paths.data_dir / "run.lock")
        if not lock.acquire():
            raise WorkspaceStateError("Collection is already running outside the app.")
        job = CollectionJob()
        _jobs[root] = job
        try:
            Thread(target=_collect, args=(job, cfg, lock, force, root, auto_evaluate), daemon=True).start()
        except RuntimeError:
            _jobs.pop(root)
            lock.release()
            raise WorkspaceStateError("Collection could not be started.") from None
        return job


def status(root: Path) -> dict[str, Any]:
    with _guard:
        job = _jobs.get(root.resolve())
        return dict(job.result) if job else {"status": "idle"}
