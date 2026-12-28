"""The shared collection job behind Collect now and the Assistant.

Pause closes the collector's stdin. It stops within STOP_GRACE_SECONDS (see
`cli._run_for_app`), keeping each source it finished in a paused run, and this job then
publishes what was collected so far. Starting again resumes the paused run. If the app
stopped before publishing, `recover` does it at the next launch.
"""

from __future__ import annotations

import json
import logging
import subprocess
from contextlib import closing, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event, Lock, Thread
from typing import Any

from student_workspace.agent.failures import failure
from student_workspace.state import WorkspaceStateError, parse_timestamp, read_json
from student_workspace.tools import hidden_window, python_command

from . import paused_run, screening_worker
from .auto_evaluation import after_collection, evaluations
from .config import EngineConfig, collector_dir, load_workspace_config
from .discovery import default_manifest_path, load_current_queue
from .export import export_all
from .lock import RunLock
from .models import RunSummary
from .runner import ensure_ready

log = logging.getLogger(__name__)
FRESH_FOR = timedelta(hours=24)
STOP_GRACE_SECONDS = 1.5
_guard = Lock()
_publishing = Lock()
_jobs: dict[Path, CollectionJob] = {}


@dataclass
class CollectionJob:
    result: dict[str, Any] = field(default_factory=lambda: {"status": "running", "checked": 0})
    finished: Event = field(default_factory=Event)
    process: subprocess.Popen[str] | None = None
    pause_requested: bool = False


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


# Why a site couldn't be read, for the student.
UNREAD = {
    "check-failed": "didn't answer",
    "degraded": "didn't answer properly",
    "rate-limited": "asked the app to try later",
    "format-changed": "changed its page",
    "coverage-warning": "listed far fewer roles than before",
}


NO_ANSWER = "None of the job sites answered. Check your internet connection, then try again."


def _progress(summary: RunSummary, status: str) -> dict[str, Any]:
    sources = summary.detail.get("sources", {})
    failures = summary.detail.get("failures", {})
    messages = {source: UNREAD["check-failed"] for source in failures if source not in sources}
    for source, result in sources.items():
        if isinstance(result, dict) and result.get("state") not in {"healthy", "valid-empty"}:
            reason = UNREAD.get(str(result.get("state")), UNREAD["check-failed"])
            messages[str(result.get("name") or source)] = reason
    return {
        "status": status,
        "checked": summary.sources_succeeded + summary.sources_failed,
        "total": summary.detail.get("due_sources", 0),
        "failed": summary.sources_failed,
        "failures": messages,
        # A few unreadable sites among many are listed beside the count, not raised as a problem.
        "failure": {**failure("bad_source"), "message": NO_ANSWER, "actions": ["retry"]}
        if status not in {"running", "paused"} and summary.sources_failed and not summary.sources_succeeded
        else None,
    }


def _paused_progress(root: Path) -> dict[str, Any] | None:
    run = paused_run.load(collector_dir(root) / "data")
    if run is None or run.targets is None:
        return None
    progress = _progress(run.run_summary(), "paused")
    return {**progress, "checked": len(run.finished), "total": len(run.targets)}


def _publish_paused(root: Path) -> None:
    """Export what the paused run collected, so it shows before the run resumes.

    The delta checkpoint stays put: the finished run's delta covers the whole refresh.
    """
    run = paused_run.load(collector_dir(root) / "data")
    if run is None or not run.finished:
        return
    cfg, errors = load_workspace_config(root)
    if errors:
        raise WorkspaceStateError("; ".join(errors))
    with RunLock(cfg.paths.data_dir / "run.lock"), closing(ensure_ready(cfg)) as conn:
        export_all(conn, cfg, None, checkpoint=False)


def _prepare_lists(root: Path) -> None:
    """Screen what the check changed now, so the next list the student opens doesn't wait for it."""
    with suppress(WorkspaceStateError):
        screening_worker.run("explore", root, manifest_path=str(default_manifest_path(root)), limit=1)


def recover(root: Path) -> None:
    """At launch, publish in the background what a run cut off with the app had saved."""
    root = root.resolve()
    if not paused_run.unpublished(collector_dir(root) / "data", default_manifest_path(root)):
        return
    # Taken here so that a Resume right after launch waits for the export's run lock.
    _publishing.acquire()

    def publish() -> None:
        try:
            _publish_paused(root)
        except Exception:
            log.exception("Could not publish the interrupted collection")
        finally:
            _publishing.release()

    Thread(target=publish, name="collection-recovery", daemon=True).start()


def _failed(message: str | None = None) -> dict[str, Any]:
    problem = failure("workspace_error")
    return {"status": "failed", "message": message or problem["message"], "failure": problem}


def _result(cfg: EngineConfig, code: int, summary: RunSummary) -> dict[str, Any]:
    if code == 2:
        return _failed()
    result = _progress(summary, "completed" if not code else "failed")
    if not code and not summary.sources_failed:
        try:
            written = read_json(cfg.paths.output_dir / "run_summary.json", {})
        except WorkspaceStateError, OSError:
            written = {}
        if (
            written.get("run_id") == summary.run_id
            and written.get("artifacts", {}).get("candidates", {}).get("count") == 0
        ):
            result["failure"] = failure("empty_result")
    return result


def _collect(job: CollectionJob, force: bool, root: Path, auto_evaluate: bool) -> None:
    command = [
        *python_command(),
        "-I",
        "-X",
        "utf8",
        "-m",
        "opportunity_discovery.cli",
        "--quiet",
        "--workspace",
        str(root),
        "run",
        "--app-progress",
    ]
    if force:
        command.append("--force")
    evaluate = False
    try:
        with _publishing:
            pass
        with subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8", **hidden_window()
        ) as process:
            assert process.stdin is not None and process.stdout is not None
            with _guard:
                job.process = process
                if job.pause_requested:
                    process.stdin.close()
            final = {}
            for line in process.stdout:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue  # A line cut short when a pause stopped the collector mid-source.
                if "progress" in event:
                    job.result = (
                        {**event["progress"], "status": "pausing"}
                        if job.pause_requested
                        else event["progress"]
                    )
                else:
                    final = event
            code = process.wait()
            if code == 4:
                try:
                    _publish_paused(root)
                except Exception:
                    log.exception("Could not publish the paused collection")
                _prepare_lists(root)
                job.result = _paused_progress(root) or {**job.result, "status": "paused", "failure": None}
            elif code == 3:
                job.result = _failed("Collection is already running outside the app.")
            elif code in {0, 1, 2} and "result" in final:
                _prepare_lists(root)
                evaluate = auto_evaluate and not code and final["collected"]
                job.result = final["result"]
                if evaluate:
                    job.result["evaluating"] = True
            else:
                job.result = _failed()
    except Exception:
        log.exception("Could not complete opportunity collection")
        job.result = _failed()
    finally:
        with _guard:
            job.process = None
            job.finished.set()
    if evaluate:
        try:
            after_collection(root, screen_in_worker=True)
        finally:
            job.result = {**job.result, "evaluating": False}


def start(root: Path, *, force: bool, auto_evaluate: bool = False) -> CollectionJob | None:
    """Join an active app job, resume a paused one, or start the normal collector under its CLI lock."""
    root = root.resolve()
    paused = _paused_progress(root)
    current_data = not force and paused is None and _fresh(root)
    with _guard:
        current = _jobs.get(root)
        if current is not None and not current.finished.is_set():
            return current
        if current_data:
            return None
        if any(not job.finished.is_set() for job in _jobs.values()):
            raise WorkspaceStateError("Collection is already running in another workspace.")
        job = CollectionJob()
        if paused is not None:
            job.result = {**paused, "status": "running"}
        _jobs[root] = job
        try:
            Thread(
                target=_collect, args=(job, force, root, auto_evaluate), name="collection", daemon=True
            ).start()
        except RuntimeError:
            _jobs.pop(root)
            raise WorkspaceStateError("Collection could not be started.") from None
        return job


def pause(root: Path) -> None:
    """Stop the running collection, keeping what it finished for Resume."""
    with _guard:
        job = _jobs.get(root.resolve())
        if job is not None and not job.finished.is_set() and job.result.get("status") == "running":
            job.pause_requested = True
            job.result = {**job.result, "status": "pausing"}
            if job.process is not None and job.process.stdin is not None:
                job.process.stdin.close()


def status(root: Path) -> dict[str, Any]:
    with _guard:
        job = _jobs.get(root.resolve())
        result: dict[str, Any] | None = dict(job.result) if job else None
    if result is None or result.get("status") == "paused":
        # After a restart, or a collector stopped with the app, the saved paused run is what remains.
        result = _paused_progress(root) or {"status": "idle", "failure": None}
    try:
        ledger = evaluations(root)
    except WorkspaceStateError:
        ledger = {"failure": failure("workspace_error")}
    result["evaluation"] = {"status": ledger.get("status"), "failure": ledger.get("failure")}
    return result
