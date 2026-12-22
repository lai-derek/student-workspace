"""opdisc command-line interface."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from student_workspace.agent_requests import ARTIFACT_TYPES
from student_workspace.state import WorkspaceStateError

from . import __version__, adding
from . import audit as audit_mod
from . import db as dbm
from .actions import (
    change_workspace_opportunity,
    list_workspace_history,
    mark_workspace_opportunity,
    purge_preview,
    set_application_status,
)
from .board import APPLICATION_STATUSES, BOARD_VIEWS, list_workspace_board
from .config import EngineConfig, load_config, load_workspace_config
from .constraints import compact_review_batch
from .discovery import default_manifest_path
from .export import build_source_health, export_all
from .handoff import request_for_opportunity
from .lock import RunLock
from .models import SourceSpec
from .prune import apply_prune, plan_prune
from .registry import load_sources, sync_sources_to_db
from .review import apply_workspace_feedback, apply_workspace_review
from .review_contract import ReviewContractError, import_review_response
from .runner import ensure_ready, run_full_workflow
from .screening import (
    LANES,
    REVIEW_ACTIONS,
    STATES,
    apply_screening_response,
    list_personal_feed,
    screen_collection,
    set_screening_profile,
)
from .tool_setup import check_workspace, setup_workspace
from .validate_sources import validate_all


def cmd_workspace_screening(args: argparse.Namespace) -> int:
    try:
        root = Path(args.workspace)
        if args.command == "profile":
            result = set_screening_profile(root, json.loads(Path(args.profile).read_text(encoding="utf-8")))
        else:
            manifest = Path(args.manifest) if args.manifest else default_manifest_path(root)
            if args.command == "screen":
                result = screen_collection(root, manifest)
            elif args.command == "apply-screening":
                result = apply_screening_response(
                    root, json.loads(Path(args.response).read_text(encoding="utf-8")), manifest
                )
            else:
                result = list_personal_feed(
                    root,
                    manifest,
                    state_filter="all" if args.audit_sample else args.state,
                    lane=args.lane,
                    search=args.search,
                    uncapped=args.uncapped or args.audit_sample,
                    offset=args.offset,
                    limit=args.limit,
                    review_only=not args.include_deferred
                    and not args.audit_sample
                    and not args.review_action
                    and args.state not in ("all", "low-relevance"),
                    review_action=args.review_action,
                    audit_sample=args.audit_sample,
                )
                if args.compact:
                    result = compact_review_batch(result)
        print(json.dumps(result, indent=2))
        return 0
    except (WorkspaceStateError, OSError, ValueError) as exc:
        print(f"ERROR private screening: {exc}", file=sys.stderr)
        return 2


def _setup_logging(quiet: bool) -> None:
    level = logging.WARNING if quiet else logging.INFO
    logging.basicConfig(level=level, format="%(levelname)s %(name)s: %(message)s")
    # One INFO line per HTTP request buries the run summary; failures still surface as warnings.
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def _load(args: argparse.Namespace):  # type: ignore[no-untyped-def]
    config_path = Path(args.config) if args.config else None
    if args.collector_workspace:
        return load_workspace_config(Path(args.collector_workspace), config_path)
    return load_config(config_path)


# --------------------------------------------------------------------------- commands
def cmd_init(args: argparse.Namespace) -> int:
    cfg, errors = _load(args)
    if errors:
        print("config errors:", file=sys.stderr)
        for e in errors:
            print(f"  - {e}", file=sys.stderr)
        return 2
    conn = dbm.connect(cfg.paths.data_dir / "opdisc.sqlite3")
    # A workspace's database is upgraded only by the core's migration step.
    applied = dbm.migrate(conn, upgrade=not args.collector_workspace)
    sources, src_errors = load_sources(cfg.sources_file)
    sync_sources_to_db(conn, sources)
    for d in (cfg.paths.data_dir, cfg.paths.output_dir, cfg.paths.logs_dir):
        Path(d).mkdir(parents=True, exist_ok=True)
    if not args.quiet:
        print(f"storage ready at {cfg.paths.data_dir}")
        print(f"migrations applied: {applied or 'none pending'}")
        print(f"registry synced: {len(sources)} sources")
        if src_errors:
            print("registry warnings:", file=sys.stderr)
            for e in src_errors:
                print(f"  - {e}", file=sys.stderr)
    conn.close()
    return 0


def cmd_validate_config(args: argparse.Namespace) -> int:
    cfg, errors = _load(args)
    sources: list[SourceSpec] = []
    src_errors: list[str] = []
    if cfg:
        sources, src_errors = load_sources(cfg.sources_file)
    all_errors = errors + [f"sources.toml:{e}" for e in src_errors]
    payload = {
        "ok": not all_errors,
        "config": str(cfg.config_path) if cfg else None,
        "sources_file": str(cfg.sources_file) if cfg else None,
        "source_count": len(sources),
        "enabled_sources": sum(1 for s in sources if s.enabled),
        "errors": all_errors,
    }
    if args.json_output:
        print(json.dumps(payload, indent=2))
    elif not args.quiet:
        if all_errors:
            for e in all_errors:
                print(f"ERROR {e}")
        else:
            print(f"OK config={payload['config']} sources={payload['source_count']}")
    return 0 if not all_errors else 2


def cmd_workspace_apply_review(args: argparse.Namespace) -> int:
    try:
        manifest = Path(args.manifest) if args.manifest else default_manifest_path(Path(args.workspace))
        result = apply_workspace_review(
            Path(args.workspace),
            Path(args.response),
            manifest_path=manifest,
        )
    except (OSError, WorkspaceStateError) as exc:
        print(f"ERROR workspace review not applied: {exc}", file=sys.stderr)
        return 2
    payload = result.to_dict()
    if args.json_output:
        print(json.dumps(payload, indent=2))
    elif not args.quiet:
        print(
            f"applied {result.decision_count} decisions: {result.promoted} active, "
            f"{result.research_needed} research needed, {result.dismissed} dismissed, "
            f"{result.duplicates} duplicates"
        )
        print(f"material changes: {len(result.material_changes)} -> {result.report_path}")
    return 0


def cmd_workspace_apply_feedback(args: argparse.Namespace) -> int:
    try:
        result = apply_workspace_feedback(Path(args.workspace), Path(args.feedback))
    except (OSError, WorkspaceStateError) as exc:
        print(f"ERROR workspace feedback not applied: {exc}", file=sys.stderr)
        return 2
    if args.json_output:
        print(json.dumps(result.to_dict(), indent=2))
    elif not args.quiet:
        print(
            f"applied {result.feedback_count} reasoned feedback entries; "
            f"updated {result.preference_signals_updated} soft preference signals"
        )
    return 0


def cmd_workspace_board(args: argparse.Namespace) -> int:
    try:
        page = list_workspace_board(
            Path(args.workspace),
            view=args.view,
            board_state=args.board_state,
            user_status=args.user_status,
            application_status=args.application_status,
            availability=args.availability,
            search=args.search,
            offset=args.offset,
            limit=args.limit,
        )
    except (OSError, WorkspaceStateError) as exc:
        print(f"ERROR workspace board not read: {exc}", file=sys.stderr)
        return 2
    if args.json_output:
        print(json.dumps(page, indent=2))
    elif not args.quiet:
        print(
            f"{page['total']} records in {page['view']}; showing {len(page['items'])} from {page['offset']}"
        )
        for item in page["items"]:
            print(f"{item['opportunity_id']}  {item['title'] or '(untitled)'}  [{item['lane']}]")
    return 0


def cmd_workspace_action(args: argparse.Namespace) -> int:
    try:
        if args.board_action in {"done", "delete"}:
            result = mark_workspace_opportunity(
                Path(args.workspace),
                args.opportunity_id,
                args.board_action,
                reason_code=args.reason_code,
                reason_text=args.reason_text,
                prefer=tuple(args.prefer),
                avoid=tuple(args.avoid),
            )
        else:
            result = change_workspace_opportunity(
                Path(args.workspace),
                args.opportunity_id,
                args.board_action,
                wait_reason=getattr(args, "reason", None),
                wait_until=getattr(args, "until", None),
            )
    except (OSError, WorkspaceStateError) as exc:
        print(f"ERROR workspace action not applied: {exc}", file=sys.stderr)
        return 2
    if args.json_output:
        print(json.dumps(result, indent=2))
    elif not args.quiet:
        print(f"{args.board_action}: {args.opportunity_id}")
    return 0


def cmd_workspace_history(args: argparse.Namespace) -> int:
    try:
        page = list_workspace_history(
            Path(args.workspace),
            opportunity_id=args.opportunity_id,
            offset=args.offset,
            limit=args.limit,
        )
    except (OSError, WorkspaceStateError) as exc:
        print(f"ERROR workspace history not read: {exc}", file=sys.stderr)
        return 2
    if args.json_output:
        print(json.dumps(page, indent=2))
    elif not args.quiet:
        print(f"{page['total']} history events; showing {len(page['events'])} from {page['offset']}")
        for event in page["events"]:
            print(f"{event['at']}  {event['action']}  {event.get('opportunity_id', '')}")
    return 0


def cmd_pipeline(args: argparse.Namespace) -> int:
    try:
        result = set_application_status(
            Path(args.workspace), args.opportunity_id, args.status, student_said=args.student_said
        )
    except (OSError, WorkspaceStateError) as exc:
        print(f"ERROR application status not changed: {exc}", file=sys.stderr)
        return 2
    if args.json_output:
        print(json.dumps(result, indent=2))
    elif not args.quiet:
        print(f"{result['path']}: {result['status']}")
    return 0


def cmd_purge(args: argparse.Namespace) -> int:
    """Name what Forget Completely would remove; remove it only with --confirm FORGET."""
    root = Path(args.workspace)
    try:
        plan = purge_preview(root, args.opportunity_id)
        if args.confirm == "FORGET":
            result = change_workspace_opportunity(root, args.opportunity_id, "purge")
        else:
            result = {"action": "preview", **plan}
    except (OSError, WorkspaceStateError) as exc:
        print(f"ERROR workspace action not applied: {exc}", file=sys.stderr)
        return 2
    if args.json_output:
        print(json.dumps(result, indent=2))
    elif not args.quiet:
        verb = "removed" if result["action"] == "purge" else "would remove"
        print(f"{verb} the board record of {plan['title']}")
        for application in plan["applications"]:
            print(f"{verb} {application['folder']} ({len(application['files'])} files)")
            for name in application["submissions"]:
                print(f"{verb} {application['folder']}/submissions/{name}")
            for path in application["requests"]:
                print(f"{verb} {path}")
        for path in (*plan["folders"], *plan["requests"]):
            print(f"{verb} {path}")
        if result["action"] == "preview":
            print("Nothing was removed. Pass --confirm FORGET to remove all of this.")
    return 0


def cmd_add(args: argparse.Namespace) -> int:
    """Add a posting to the private board. The student's own original is saved first."""
    root = Path(args.workspace)
    try:
        if args.link and not args.text and not args.image:
            result = adding.add_link(root, args.link, name=args.name)
        else:
            if args.text and args.image:
                raise WorkspaceStateError("add either --text or --image")
            if not args.text and not args.image:
                raise WorkspaceStateError("add a posting with --link, --text or --image")
            text = Path(args.text).read_text(encoding="utf-8-sig") if args.text else None
            image = Path(args.image).read_bytes() if args.image else None
            draft = adding.save_original(root, text=text, image=image, link=args.link)
            fields = ("name", "organization", "location", "deadline", "deadline_time_zone", "engagement_type")
            values = {key: getattr(args, key) for key in fields if getattr(args, key)}
            if not values.get("name"):
                raise WorkspaceStateError(f"the original is saved in {draft['path']}; now give --name")
            result = adding.finish_draft(root, draft["draft_id"], values)
    except (OSError, WorkspaceStateError) as exc:
        print(f"ERROR posting not added: {exc}", file=sys.stderr)
        return 2
    if args.json_output:
        print(json.dumps(result, indent=2))
    elif not args.quiet:
        print(
            f"not added: {result['reason']}; add its text or an image"
            if result["status"] == "needs-input"
            else f"{result['status']}: {result['opportunity_id']}"
        )
    return 2 if result["status"] == "needs-input" else 0


def cmd_request(args: argparse.Namespace) -> int:
    try:
        result = request_for_opportunity(
            Path(args.workspace),
            args.opportunity_id,
            args.artifact_type,
            args.request_text,
            references=tuple(args.reference),
        )
    except (OSError, WorkspaceStateError) as exc:
        print(f"ERROR application request not created: {exc}", file=sys.stderr)
        return 2
    if args.json_output:
        print(json.dumps(result, indent=2))
    elif not args.quiet:
        print(f"request created: {result['request_path']}")
        print("Open HANDOFF.md in that folder with your chosen agent to prepare the artifact.")
    return 0


def cmd_setup(args: argparse.Namespace) -> int:
    try:
        result = setup_workspace(Path(args.workspace), schedule=args.schedule)
    except (OSError, WorkspaceStateError) as exc:
        print(f"ERROR setup failed: {exc}", file=sys.stderr)
        return 1
    if args.json_output:
        print(json.dumps(result, indent=2))
    elif not args.quiet:
        print(f"collector storage: {result['collector_state']}")
        if result["scheduled_task"]:
            print(f"scheduled task: {result['scheduled_task']}")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    try:
        code, messages = check_workspace(Path(args.workspace))
    except (OSError, WorkspaceStateError) as exc:
        print(f"ERROR {exc}", file=sys.stderr)
        return 1
    if args.json_output:
        print(json.dumps({"exit_code": code, "messages": messages}, indent=2))
    elif not args.quiet:
        for message in messages:
            print(message)
    return code


def cmd_validate_sources(args: argparse.Namespace) -> int:
    cfg, errors = _load(args)
    if errors:
        for e in errors:
            print(f"ERROR {e}", file=sys.stderr)
        return 2
    conn = dbm.connect(cfg.paths.data_dir / "opdisc.sqlite3")
    dbm.migrate(conn)
    sources, _src_errors = load_sources(cfg.sources_file)
    sync_sources_to_db(conn, sources)
    if args.source_id:
        sources = [s for s in sources if s.source_id == args.source_id]
        if not sources:
            print(f"unknown source: {args.source_id}", file=sys.stderr)
            return 2
    results = validate_all(sources, conn, cfg, concurrency=args.concurrency)
    counts: dict[str, int] = {}
    for r in results.values():
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    if args.json_output:
        print(json.dumps({"counts": counts, "results": results}, indent=2))
    elif not args.quiet:
        for sid, r in sorted(results.items()):
            print(f"{r['status']:>18}  {sid}: {r['detail']}")
        print(f"\ncounts: {counts}")
    conn.close()
    return 0


def cmd_collect(args: argparse.Namespace) -> int:
    cfg, errors = _load(args)
    if errors:
        for e in errors:
            print(f"ERROR {e}", file=sys.stderr)
        return 2
    from .models import RunSummary
    from .runner import new_run_id, run_collect, workflow_exit_code

    conn = ensure_ready(cfg)
    run_id = new_run_id()
    summary = RunSummary(run_id=run_id, started_at=datetime.now(UTC).isoformat())
    try:
        with RunLock(cfg.paths.data_dir / "run.lock"):
            run_collect(conn, cfg, run_id, summary, force=args.force)
    except BlockingIOError as exc:
        print(f"another run is active: {exc}", file=sys.stderr)
        return 3
    finally:
        conn.close()
    if args.json_output:
        print(json.dumps(summary.to_dict(), indent=2))
    elif not args.quiet:
        print(_summary_line(summary))
    return workflow_exit_code(summary)


def cmd_run(args: argparse.Namespace) -> int:
    cfg, errors = _load(args)
    if errors:
        for e in errors:
            print(f"ERROR {e}", file=sys.stderr)
        return 2
    if args.app_progress:
        return _run_for_app(cfg, force=args.force)
    try:
        with RunLock(cfg.paths.data_dir / "run.lock"), closing(ensure_ready(cfg)) as conn:
            code, summary = run_full_workflow(conn, cfg, force=args.force)
    except BlockingIOError as exc:
        print(f"another run is active: {exc}", file=sys.stderr)
        return 3
    if args.collector_workspace and not code and summary.sources_succeeded > 0:
        from .auto_evaluation import after_collection

        after_collection(Path(args.collector_workspace).resolve())
    if args.collector_workspace:
        from .saved_searches import run_due

        # Saved searches the student turned on for a weekly run, when they're due.
        run_due(Path(args.collector_workspace).resolve())
    if args.json_output:
        print(json.dumps(summary.to_dict(), indent=2))
    elif not args.quiet:
        print(_summary_line(summary))
    return code


def _run_for_app(cfg: EngineConfig, *, force: bool) -> int:
    """Stream job progress for the app; EOF on stdin pauses the run.

    The run stops at the next source boundary, or after STOP_GRACE_SECONDS in the middle of
    a source, which a resume then checks again. Each finished source is saved first, along
    with the paused run's record, and every file write is atomic, so stopping leaves no
    half-written file. A saved paused run, unless expired, is resumed instead of starting over.
    """
    import os
    import time
    from threading import Event, Thread

    from . import paused_run
    from .collection import STOP_GRACE_SECONDS, _progress, _result
    from .models import RunSummary
    from .runner import CollectionCancelled

    stopped = Event()
    collecting = Event()
    run = paused_run.PausedRun()
    lock = RunLock(cfg.paths.data_dir / "run.lock")

    def watch() -> None:
        # An unbuffered read also lets the child exit when the parent keeps the pipe open.
        os.read(0, 1)
        stopped.set()
        time.sleep(STOP_GRACE_SECONDS)
        if collecting.is_set():
            # Still inside one source: drop that source's unfinished check. SQLite rolls back
            # what was not committed, and Resume checks the source again.
            lock.release()
            os._exit(4)

    def emit(message: dict[str, Any]) -> None:
        print(json.dumps(message), flush=True)

    def progress(summary: RunSummary) -> None:
        if stopped.is_set():
            collecting.clear()
            raise CollectionCancelled
        # Past the last source only closures and publishing remain; they always finish.
        if run.collecting:
            collecting.set()
        else:
            collecting.clear()
        try:
            emit({"progress": _progress(summary, "running")})
        except OSError:
            # The app is gone. Windows can report a closed pipe as a plain OSError.
            collecting.clear()
            raise CollectionCancelled from None

    Thread(target=watch, daemon=True).start()
    try:
        with lock, closing(ensure_ready(cfg)) as conn:
            run = paused_run.load(cfg.paths.data_dir) or run
            code, summary = run_full_workflow(conn, cfg, force=force, progress=progress, paused=run)
    except BlockingIOError:
        return 3
    except CollectionCancelled:
        return 4
    emit(
        {
            "result": _result(cfg, code, summary),
            "collected": not code and summary.sources_succeeded > 0,
        }
    )
    return code


def cmd_export(args: argparse.Namespace) -> int:
    cfg, errors = _load(args)
    if errors:
        for e in errors:
            print(f"ERROR {e}", file=sys.stderr)
        return 2
    conn = ensure_ready(cfg)
    artifacts = export_all(conn, cfg, None)
    conn.close()
    if args.json_output:
        print(json.dumps(artifacts, indent=2))
    elif not args.quiet:
        for k, v in artifacts.items():
            if isinstance(v, dict):
                print(f"{k}: {v.get('path')} count={v.get('count')}")
            else:
                print(f"{k}: {v}")
    return 0


def cmd_source_health(args: argparse.Namespace) -> int:
    cfg, errors = _load(args)
    if errors and not args.quiet:
        for e in errors:
            print(f"WARN config: {e}", file=sys.stderr)
    conn = ensure_ready(cfg)
    doc = build_source_health(conn, datetime.now(UTC).isoformat())
    conn.close()
    if args.json_output:
        print(json.dumps(doc, indent=2))
    elif not args.quiet:
        print(f"summary: {doc['summary']}")
        for s in doc["sources"]:
            print(f"  {s['health_state']:>14}  {s['source_id']} ({s['validation_status']})")
    return 0


def cmd_import_review(args: argparse.Namespace) -> int:
    cfg, errors = _load(args)
    if errors:
        for error in errors:
            print(f"ERROR {error}", file=sys.stderr)
        return 2
    manifest_path = cfg.paths.output_dir / "export_manifest.json"
    try:
        result = import_review_response(
            Path(args.response),
            cfg.paths.output_dir / "review_response.json",
            manifest_path=manifest_path,
        )
    except ReviewContractError as exc:
        print(f"ERROR review response not imported: {exc}", file=sys.stderr)
        return 2
    if args.json_output:
        print(json.dumps(result, indent=2))
    elif not args.quiet:
        print(f"validated {result['decision_count']} decisions -> {result['path']}")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    cfg, _errors = _load(args)
    conn = ensure_ready(cfg)
    last_run = conn.execute("SELECT * FROM collection_runs ORDER BY started_at DESC LIMIT 1").fetchone()
    opp_counts = {
        "total": conn.execute("SELECT COUNT(*) n FROM opportunities").fetchone()["n"],
        "active": conn.execute("SELECT COUNT(*) n FROM opportunities WHERE active=1").fetchone()["n"],
        "new_last_run": conn.execute(
            "SELECT COUNT(*) n FROM changes WHERE change_type='new' AND detected_at > COALESCE("
            "(SELECT MAX(exported_at) FROM export_checkpoints), '1970-01-01')"
        ).fetchone()["n"],
        "review_queue_est": conn.execute(
            "SELECT COUNT(*) n FROM opportunities o WHERE o.active=1 AND"
            " NOT EXISTS (SELECT 1 FROM json_each(o.reason_codes_json) je WHERE je.value LIKE 'exclude:%')"
            " AND json_array_length(o.role_family_tags_json) > 0 AND o.generic_score > 0"
        ).fetchone()["n"],
    }
    health = build_source_health(conn, datetime.now(UTC).isoformat())
    conn.close()
    payload = {
        "schema_version": "1.0",
        "database": str(cfg.paths.data_dir / "opdisc.sqlite3"),
        "last_run": dict(last_run) if last_run else None,
        "opportunities": opp_counts,
        "source_health_summary": health["summary"],
    }
    if args.json_output:
        print(json.dumps(payload, indent=2))
    elif not args.quiet:
        print(
            f"opportunities: {opp_counts['total']} total, {opp_counts['active']} active,"
            f" ~{opp_counts['review_queue_est']} review-queue candidates"
        )
        print(f"last run: {payload['last_run']['run_id'] if payload['last_run'] else 'none'}")
        print(f"sources: {health['summary']}")
    return 0


def cmd_audit(args: argparse.Namespace) -> int:
    root = Path(args.repo_root) if args.repo_root else Path.cwd().resolve()
    report = audit_mod.audit_repository(root)
    if args.json_output:
        print(json.dumps(report.to_dict(), indent=2))
    elif not args.quiet:
        print(
            f"scanned {report.files_scanned} publication-candidate files;"
            f" {len(report.errors)} errors, "
            f"{len(report.findings) - len(report.errors)} warnings"
        )
        for f in report.findings:
            loc = f.path + (f":{f.line}" if f.line else "")
            print(f"  [{f.severity}] {f.rule}: {loc} {f.detail or ''}")
    return 1 if report.errors else 0


def cmd_add_source(args: argparse.Namespace) -> int:
    """Append a source to the registry file (documented equivalent to hand-editing)."""
    cfg, errors = _load(args)
    if errors:
        for e in errors:
            print(f"ERROR {e}", file=sys.stderr)
        return 2
    spec = SourceSpec(
        source_id=args.source_id,
        display_name=args.display_name or args.source_id,
        organization=args.organization,
        adapter=args.adapter,
        landing_url=args.landing_url,
        endpoint_config=json.loads(args.endpoint_json) if args.endpoint_json else {},
        categories=args.category.split(",") if args.category else [],
        official_source=bool(args.official),
    )
    spec_errors = spec.validate()
    if spec_errors:
        for e in spec_errors:
            print(f"ERROR {e}", file=sys.stderr)
        return 2
    block = [
        "[[sources]]",
        f'source_id = "{spec.source_id}"',
        f'display_name = "{spec.display_name}"',
        f'organization = "{spec.organization}"',
        f'adapter = "{spec.adapter}"',
    ]
    if spec.landing_url:
        block.append(f'landing_url = "{spec.landing_url}"')
    block.append("endpoint_config = " + json.dumps(spec.endpoint_config))
    if spec.categories:
        cats = ", ".join(f'"{c.strip()}"' for c in spec.categories)
        block.append(f"categories = [{cats}]")
    if spec.official_source:
        block.append("official_source = true")
    text = "\n".join(block) + "\n\n"
    existing = cfg.sources_file.read_text(encoding="utf-8") if cfg.sources_file.exists() else ""
    if f'source_id = "{spec.source_id}"' in existing:
        print(f"source already present: {spec.source_id}", file=sys.stderr)
        return 1
    cfg.sources_file.parent.mkdir(parents=True, exist_ok=True)
    with open(cfg.sources_file, "a", encoding="utf-8") as fh:
        if existing and not existing.endswith("\n"):
            fh.write("\n")
        fh.write(text)
    if not args.quiet:
        print(f"appended {spec.source_id} to {cfg.sources_file}; run `opdisc validate-sources`")
    return 0


def cmd_prune(args: argparse.Namespace) -> int:
    cfg, errors = _load(args)
    if errors:
        for e in errors:
            print(f"ERROR {e}", file=sys.stderr)
        return 2
    conn = ensure_ready(cfg)
    plans = plan_prune(
        conn,
        cache_days=cfg.fetch.cache_days,
        log_days=cfg.log_retention_days,
        check_days=cfg.source_check_retention_days,
    )
    deleted = 0 if args.dry_run else apply_prune(conn, plans)
    conn.close()
    if args.json_output:
        print(json.dumps({"dry_run": args.dry_run, "plans": plans, "deleted": deleted}, indent=2))
    elif not args.quiet:
        for p in plans:
            print(f"would delete {p['rows']} rows from {p['table']}")
        print(f"deleted: {deleted}" + (" (dry-run; pass --apply)" if args.dry_run else ""))
    return 0


def _summary_line(summary) -> str:  # type: ignore[no-untyped-def]
    current = summary.detail.get("current_sources") or 0
    return (
        f"{summary.run_id}: source checks: {summary.sources_succeeded} succeeded,"
        f" {summary.sources_failed} failed, {summary.sources_attempted} attempted"
        f"{f' ({current} others still current, not due yet)' if current else ''};"
        f" source records: {summary.records_seen}; unverified leads:"
        f" {summary.opportunities_new} new, {summary.opportunities_changed} changed,"
        f" {summary.opportunities_closed} closed, {summary.review_queue_count} in review queue"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="opdisc",
        description="Deterministic public opportunity-discovery engine.",
    )
    parser.add_argument("--version", action="version", version=f"opdisc {__version__}")
    parser.add_argument("--quiet", "-q", action="store_true", help="suppress normal output")
    parser.add_argument(
        "--json", dest="json_output", action="store_true", help="machine-readable JSON output"
    )
    parser.add_argument("--config", help="path to engine TOML config")
    parser.add_argument(
        "--workspace",
        dest="collector_workspace",
        help="keep collector data, exports and logs in this student workspace",
    )

    sub = parser.add_subparsers(dest="command", required=True)

    def add(name: str, fn, help_text: str) -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=help_text)
        p.set_defaults(func=fn)
        return p

    add("init", cmd_init, "initialize/migrate local storage and sync the registry")
    p = add("setup", cmd_setup, "prepare a student workspace for this tool (run by student-workspace)")
    p.add_argument("workspace", help="private workspace root")
    p.add_argument("--schedule", action="store_true", help="register the daily collection task (Windows)")
    p = add("check", cmd_check, "check collection freshness and board state (0 current, 2 stale, 1 error)")
    p.add_argument("workspace", help="private workspace root")
    p = add("profile", cmd_workspace_screening, "import an AI-normalized private screening profile")
    p.add_argument("workspace")
    p.add_argument("profile", help="private JSON matching opportunity-screening-profile.schema.json")
    for name, help_text in (
        ("screen", "screen the entire collection without AI calls"),
        ("screening", "read a bounded personal screening/research batch"),
        ("apply-screening", "import a semantic screening pass, separate from research"),
    ):
        p = add(name, cmd_workspace_screening, help_text)
        p.add_argument("workspace")
        p.add_argument("--manifest")
        if name == "apply-screening":
            p.add_argument("response")
        if name == "screening":
            p.add_argument(
                "--compact", action="store_true", help="share the profile once in a focused AI evidence batch"
            )
            p.add_argument(
                "--audit-sample",
                action="store_true",
                help="read a reproducible stratified sample of selected, deferred and excluded leads",
            )
            p.add_argument(
                "--review-action",
                choices=REVIEW_ACTIONS,
                help="read a specific next-action lane, including deferred follow-up",
            )
            p.add_argument(
                "--include-deferred",
                action="store_true",
                help="read the broader feed, including unchanged checks and deferred questions",
            )
            p.add_argument("--state", choices=("all", *STATES))
            p.add_argument("--lane", choices=LANES)
            p.add_argument("--search")
            p.add_argument("--uncapped", action="store_true")
            p.add_argument("--offset", type=int, default=0)
            p.add_argument("--limit", type=int, default=25)
    p = add("apply-review", cmd_workspace_apply_review, "apply validated agent review to the private board")
    p.add_argument("workspace", help="private workspace root")
    p.add_argument("response", help="opportunity-review JSON")
    p.add_argument("--manifest", help="export_manifest.json (default: the workspace's collector output)")
    p = add(
        "apply-feedback",
        cmd_workspace_apply_feedback,
        "apply explicit reasoned Done/Delete feedback to private board state",
    )
    p.add_argument("workspace", help="private workspace root")
    p.add_argument("feedback", help="opportunity-feedback JSON")
    p = add("board", cmd_workspace_board, "read a filtered private board page")
    p.add_argument("workspace", help="private workspace root")
    p.add_argument("--view", choices=BOARD_VIEWS, default="active")
    p.add_argument("--board-state")
    p.add_argument("--user-status")
    p.add_argument("--application-status", choices=APPLICATION_STATUSES)
    p.add_argument("--availability")
    p.add_argument("--search")
    p.add_argument("--offset", type=int, default=0)
    p.add_argument("--limit", type=int, default=50)
    for action in ("done", "delete", "restore", "resume"):
        p = add(action, cmd_workspace_action, f"{action} a private board record")
        p.set_defaults(board_action=action)
        p.add_argument("workspace", help="private workspace root")
        p.add_argument("opportunity_id", help="stable opportunity ID")
        if action in {"done", "delete"}:
            p.add_argument("--reason-code")
            p.add_argument("--reason-text")
            p.add_argument("--prefer", action="append", default=[], metavar="SIGNAL")
            p.add_argument("--avoid", action="append", default=[], metavar="SIGNAL")
    p = add("purge", cmd_purge, "name everything Forget Completely would remove, and remove it")
    p.add_argument("workspace", help="private workspace root")
    p.add_argument("opportunity_id", help="stable opportunity ID")
    p.add_argument("--confirm", help="FORGET removes what the command names")
    p = add("pipeline", cmd_pipeline, "set the status of this opportunity's application")
    p.add_argument("workspace", help="private workspace root")
    p.add_argument("opportunity_id", help="stable opportunity ID")
    p.add_argument("status", choices=APPLICATION_STATUSES)
    p.add_argument("--student-said", required=True, help="what the student said happened")
    p = add("add", cmd_add, "add a posting to the private board by link, text or image")
    p.add_argument("workspace", help="private workspace root")
    p.add_argument("--link")
    p.add_argument("--text", help="UTF-8 file with the posting's text")
    p.add_argument("--image", help="PNG, JPEG, WebP or GIF of the posting")
    p.add_argument("--name", help="required for text and images")
    p.add_argument("--organization")
    p.add_argument("--location")
    p.add_argument("--deadline", help="YYYY-MM-DD")
    p.add_argument("--deadline-time-zone")
    p.add_argument("--engagement-type")
    p = add("wait", cmd_workspace_action, "mark a private board record as waiting")
    p.set_defaults(board_action="wait")
    p.add_argument("workspace", help="private workspace root")
    p.add_argument("opportunity_id", help="stable opportunity ID")
    p.add_argument("--reason", required=True)
    p.add_argument("--until", help="optional ISO date")
    p = add("history", cmd_workspace_history, "read private board and operation history")
    p.add_argument("workspace", help="private workspace root")
    p.add_argument("--opportunity-id")
    p.add_argument("--offset", type=int, default=0)
    p.add_argument("--limit", type=int, default=50)
    p = add("request", cmd_request, "create a manual application handoff for a board opportunity")
    p.add_argument("workspace", help="private workspace root")
    p.add_argument("opportunity_id", help="stable opportunity ID")
    p.add_argument("artifact_type", choices=ARTIFACT_TYPES)
    p.add_argument("request_text", help="what the chosen agent should prepare")
    p.add_argument(
        "--reference", action="append", default=[], metavar="PATH", help="sources/ or knowledge/ path"
    )
    add("validate-config", cmd_validate_config, "validate configuration and registry files")
    p = add("validate-sources", cmd_validate_sources, "live-probe enabled sources and record health")
    p.add_argument("--source-id", help="validate a single source")
    p.add_argument("--concurrency", type=int, default=6)
    p = add("collect", cmd_collect, "fetch due sources once (no export)")
    p.add_argument("--force", action="store_true", help="ignore cadence windows")
    p = add("run", cmd_run, "full workflow: collect, reconcile, score, export, summarize")
    p.add_argument("--force", action="store_true", help="ignore cadence windows")
    p.add_argument("--app-progress", action="store_true", help=argparse.SUPPRESS)
    add("export", cmd_export, "write export artifacts atomically")
    p = add("import-review", cmd_import_review, "validate a source-backed review response")
    p.add_argument("response", help="path to provider-neutral review-response JSON")
    add("source-health", cmd_source_health, "show per-source health states")
    add("status", cmd_status, "concise engine status")
    p = add("audit", cmd_audit, "repository publication safety audit")
    p.add_argument("repo_root", nargs="?", default=None)
    p = add("add-source", cmd_add_source, "append a source entry to the registry")
    p.add_argument("source_id")
    p.add_argument("--display-name")
    p.add_argument("--organization", required=True)
    p.add_argument("--adapter", required=True)
    p.add_argument("--endpoint-json", help='endpoint_config JSON, e.g. {"board":"acme"}')
    p.add_argument("--landing-url")
    p.add_argument("--category", help="comma-separated categories")
    p.add_argument("--official", action="store_true")
    p = add("prune", cmd_prune, "prune caches/logs (dry-run by default)")
    p.add_argument("--apply", dest="dry_run", action="store_false", default=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    _setup_logging(getattr(args, "quiet", False))
    workspace = getattr(args, "workspace", None) or args.collector_workspace
    if workspace and args.command != "check":
        from student_workspace.migration import require_current_data

        try:
            require_current_data(Path(workspace))
        except WorkspaceStateError as exc:
            print(f"ERROR {args.command}: {exc}", file=sys.stderr)
            return 2
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
