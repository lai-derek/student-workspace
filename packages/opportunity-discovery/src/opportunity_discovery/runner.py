"""Deterministic end-to-end workflow shared by the CLI and scheduled runs."""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime

from student_workspace.state import replace_file

from . import db as dbm
from . import paused_run
from .config import EngineConfig
from .export import export_all
from .http_client import Fetcher
from .models import RunSummary
from .paused_run import PausedRun
from .pipeline import Pipeline, expected_opportunities_from_sources
from .registry import clean_names, collectable, due_sources, load_sources, sync_sources_to_db

log = logging.getLogger(__name__)


class CollectionCancelled(Exception):
    """The app requested a stop before publishing this collection."""


def _now() -> str:
    return datetime.now(UTC).isoformat()


def new_run_id() -> str:
    return "run-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")


def workflow_exit_code(summary: RunSummary) -> int:
    """Tolerant scheduling contract shared by `opdisc run` and `opdisc collect`.

    - 0 when no source failed, no sources were due, or at least one
      attempted source succeeded (partial failure is tolerated by design;
      per-source health records the failures).
    - 1 only when sources were attempted, every attempt failed, and no other
      source is still current from a recent successful check. A repeat run
      soon after a full one retries only the sources that failed; those
      failing again is already recorded in source health, not a new outage.
    Fatal/configuration errors return 2 before this helper is consulted;
    a competing lock returns 3 from the CLI.
    """
    if (
        summary.sources_attempted
        and summary.sources_failed == summary.sources_attempted
        and not summary.detail.get("current_sources")
    ):
        return 1
    return 0


def ensure_ready(cfg: EngineConfig) -> sqlite3.Connection:
    """Initialize/migrate storage and sync the registry into the DB."""
    conn = dbm.connect(cfg.paths.data_dir / "opdisc.sqlite3")
    dbm.migrate(conn)
    sources, errors = load_sources(cfg.sources_file)
    if errors:
        for err in errors:
            log.warning("registry warning: %s", err)
    sync_sources_to_db(conn, sources)
    return conn


def run_collect(
    conn: sqlite3.Connection,
    cfg: EngineConfig,
    run_id: str,
    summary: RunSummary,
    *,
    force: bool = False,
    fetcher: Fetcher | None = None,
    progress: Callable[[RunSummary], None] | None = None,
    paused: PausedRun | None = None,
) -> RunSummary:
    """Fetch due sources and ingest. Isolated per source.

    With `paused`, the app's run records each finished source in it and saves it, so a
    paused refresh resumes with the sources it had not finished. A started `paused` run
    resumes: its summary, sources and closure evidence carry on.
    """
    sources, errors = load_sources(cfg.sources_file)
    for err in errors:
        log.warning("registry warning: %s", err)
    successful: set[str] = set()
    observed: dict[str, set[str]] = {}
    if paused is not None and paused.targets is not None:
        done = set(paused.finished)
        by_id = {s.source_id: s for s in sources if collectable(s)}
        # A source removed or disabled since the pause is no longer part of this refresh.
        paused.targets = [sid for sid in paused.targets if sid in done or sid in by_id]
        summary.detail["due_sources"] = len(paused.targets)
        targets = [by_id[sid] for sid in paused.targets if sid not in done]
        successful = set(paused.successful)
        observed = {sid: set(ids) for sid, ids in paused.observed.items()}
        expected = {oid: set(sids) for oid, sids in paused.expected.items()}
    else:
        targets = due_sources(conn, sources, force=force)
        summary.detail["due_sources"] = len(targets)
        # Collectable sources that are not due succeeded within their cadence window.
        summary.detail["current_sources"] = sum(map(collectable, sources)) - len(targets)
        expected = expected_opportunities_from_sources(conn, [s.source_id for s in targets])
        if paused is not None:
            paused.run_id, paused.started_at = run_id, summary.started_at
            paused.targets = [s.source_id for s in targets]
            paused.expected = {oid: sorted(sids) for oid, sids in sorted(expected.items())}
    if paused is not None:
        paused.summary = summary.to_dict()
        paused_run.save(cfg.paths.data_dir, paused)

    if progress is not None:
        progress(summary)
    own_fetcher = fetcher is None
    fetcher = fetcher or Fetcher(cfg, conn=conn)
    try:
        pipeline = Pipeline(conn, cfg, run_id, summary)
        for sid, ids in observed.items():
            pipeline._observed_by_source.setdefault(sid, set()).update(ids)
        for spec in targets:
            try:
                pipeline.process_source(spec, fetcher)
            except Exception as exc:  # absolute isolation boundary
                log.exception("unexpected failure processing %s", spec.source_id)
                summary.sources_failed += 1
                summary.detail.setdefault("failures", {})[spec.source_id] = str(exc)
            row = conn.execute(
                "SELECT state, truncated FROM source_checks WHERE source_id=? AND run_id=?"
                " ORDER BY check_id DESC LIMIT 1",
                (spec.source_id, run_id),
            ).fetchone()
            if row and row["state"] in ("healthy", "valid-empty") and not int(row["truncated"] or 0):
                successful.add(spec.source_id)
            if paused is not None:
                paused.finished.append(spec.source_id)
                paused.successful = sorted(successful)
                paused.observed = {
                    sid: sorted(pipeline._observed_by_source.get(sid, set())) for sid in paused.successful
                }
                paused.summary = summary.to_dict()
                paused_run.save(cfg.paths.data_dir, paused)
            if progress is not None:
                progress(summary)
        if paused is None or not paused.closed:
            pipeline.detect_closures(successful, expected)
            if paused is not None:
                paused.closed, paused.summary = True, summary.to_dict()
                paused_run.save(cfg.paths.data_dir, paused)
    finally:
        if own_fetcher:
            fetcher.close()
    return summary


def finalize_run(conn: sqlite3.Connection, cfg: EngineConfig, run_id: str, summary: RunSummary) -> None:
    """Write exports + run summary atomically; persist run row."""
    clean_names(conn)  # The roles this run added can also spell one another's company.
    conn.commit()
    artifacts = export_all(conn, cfg, run_id, run_summary=summary)
    summary.review_queue_count = artifacts.get("review_queue", {}).get("count", 0)
    summary.finished_at = _now()
    existing = conn.execute("SELECT 1 FROM collection_runs WHERE run_id=?", (run_id,)).fetchone()
    if existing:
        conn.execute(
            """
            UPDATE collection_runs SET finished_at=?, mode=?, exit_code=?,
                sources_attempted=?, sources_succeeded=?, sources_failed=?,
                records_seen=?, opportunities_new=?, opportunities_changed=?,
                opportunities_closed=?, summary_json=?
            WHERE run_id=?
            """,
            (
                summary.finished_at,
                summary.mode,
                summary.exit_code,
                summary.sources_attempted,
                summary.sources_succeeded,
                summary.sources_failed,
                summary.records_seen,
                summary.opportunities_new,
                summary.opportunities_changed,
                summary.opportunities_closed,
                json.dumps(summary.to_dict()["detail"]),
                run_id,
            ),
        )
    else:
        conn.execute(
            """
        INSERT INTO collection_runs (run_id, started_at, finished_at, mode, exit_code,
            sources_attempted, sources_succeeded, sources_failed, records_seen,
            opportunities_new, opportunities_changed, opportunities_closed, summary_json)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
            (
                run_id,
                summary.started_at,
                summary.finished_at,
                summary.mode,
                summary.exit_code,
                summary.sources_attempted,
                summary.sources_succeeded,
                summary.sources_failed,
                summary.records_seen,
                summary.opportunities_new,
                summary.opportunities_changed,
                summary.opportunities_closed,
                json.dumps(summary.to_dict()["detail"]),
            ),
        )
    # run_summary.json artifact
    from pathlib import Path

    out_path = Path(cfg.paths.output_dir) / "run_summary.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(".json.tmp")
    doc = {"schema_version": "1.0", **summary.to_dict(), "artifacts": {k: v for k, v in artifacts.items()}}
    tmp.write_text(json.dumps(doc, sort_keys=True, indent=2), encoding="utf-8")
    replace_file(tmp, out_path)
    conn.commit()


def run_full_workflow(
    conn: sqlite3.Connection,
    cfg: EngineConfig,
    *,
    force: bool = False,
    fetcher: Fetcher | None = None,
    do_export: bool = True,
    progress: Callable[[RunSummary], None] | None = None,
    paused: PausedRun | None = None,
) -> tuple[int, RunSummary]:
    """The normal deterministic workflow behind `opdisc run` / Task Scheduler.

    A started `paused` run continues under its own run ID. Any run that completes
    supersedes a paused one, which is then removed.
    """
    if paused is not None and paused.targets is not None:
        run_id = paused.run_id
        summary = paused.run_summary()
    else:
        run_id = new_run_id()
        summary = RunSummary(run_id=run_id, started_at=_now())
    exit_code = 0
    try:
        sources, errors = load_sources(cfg.sources_file)
        fatal_errors = [e for e in errors if "missing required keys" in e or "not found" in e]
        if fatal_errors:
            summary.exit_code = 2
            summary.detail["fatal"] = fatal_errors
            return 2, summary
        run_collect(
            conn, cfg, run_id, summary, force=force, fetcher=fetcher, progress=progress, paused=paused
        )
        exit_code = workflow_exit_code(summary)
        summary.exit_code = exit_code
        if do_export:
            finalize_run(conn, cfg, run_id, summary)
        else:
            summary.finished_at = _now()
            conn.execute(
                """UPDATE collection_runs SET finished_at=?, mode=?, exit_code=?,
                   sources_attempted=?, sources_succeeded=?, sources_failed=?,
                   records_seen=?, opportunities_new=?, opportunities_changed=?,
                   opportunities_closed=?, summary_json=?
                   WHERE run_id=?""",
                (
                    summary.finished_at,
                    summary.mode,
                    exit_code,
                    summary.sources_attempted,
                    summary.sources_succeeded,
                    summary.sources_failed,
                    summary.records_seen,
                    summary.opportunities_new,
                    summary.opportunities_changed,
                    summary.opportunities_closed,
                    json.dumps(summary.detail),
                    run_id,
                ),
            )
            conn.commit()
        paused_run.clear(cfg.paths.data_dir)
    except CollectionCancelled:
        raise
    except Exception as exc:
        log.exception("workflow failed")
        summary.exit_code = 2
        summary.detail["fatal"] = str(exc)
        if paused is not None:
            # A failed run is not a paused one; the next Refresh starts over.
            paused_run.clear(cfg.paths.data_dir)
        return 2, summary
    summary.exit_code = exit_code
    return exit_code, summary
