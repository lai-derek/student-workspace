"""student-workspace command-line interface."""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import __version__
from . import applications as records
from .agent_requests import ARTIFACT_TYPES, create_request, list_requests, url_target
from .application_checks import check_application_request
from .changes import cancel, confirm, list_changes, propose, set_autosave, undo
from .check import check_workspace
from .context import autosave_enabled, overview, topic
from .migration import UNGATED_COMMANDS, migrate_workspace, require_current_data
from .recovery import (
    audit_workspace,
    backup_workspace,
    compare_knowledge_snapshot,
    list_knowledge_snapshots,
    restore_knowledge_snapshot,
    restore_workspace_backup,
)
from .search import find
from .sources import import_source, register_source
from .state import WorkspaceStateError, require_workspace
from .tools import (
    instruction_blocks,
    refresh_workspace,
    register_app_packages,
    register_tool,
    unregister_tool,
)
from .workspace import WorkspaceInitError, initialize_workspace, location_warnings, set_up_agent_files


def _emit(args: argparse.Namespace, payload: Any, lines: list[str]) -> None:
    if args.json_output:
        print(json.dumps(payload, indent=2))
    elif not args.quiet:
        for line in lines:
            print(line)


def _warnings(warnings: list[str]) -> None:
    for warning in warnings:
        print(f"WARNING {warning}", file=sys.stderr)


def cmd_init(args: argparse.Namespace) -> int:
    if args.warnings_only:
        warnings = location_warnings(Path(args.workspace))
        _emit(args, {"schema_version": "1.0", "warnings": warnings}, [f"WARNING {w}" for w in warnings])
        return 0
    result = initialize_workspace(Path(args.workspace), agent_instructions=args.agent_files)
    added = register_app_packages(result.root)
    if args.agent_files:
        set_up_agent_files(result.root)
    _emit(
        args,
        {**result.to_dict(), "registered": added},
        [
            f"workspace ready at {result.root}",
            f"created {len(result.created_files)} files; updated {len(result.updated_files)}; "
            f"preserved {len(result.preserved_files)}",
        ]
        + ([f"registered {', '.join(added)}"] if added else []),
    )
    _warnings(list(result.warnings))
    return 0


def cmd_agent_files(args: argparse.Namespace) -> int:
    result = set_up_agent_files(Path(args.workspace))
    _emit(args, result, [f"created {len(result['created'])}; updated {len(result['updated'])}"])
    _warnings(result["warnings"])
    return 0


def cmd_migrate(args: argparse.Namespace) -> int:
    result = migrate_workspace(Path(args.workspace))
    lines = (
        [f"migrated {', '.join(result['migrated'])}; backup: {result['backup']}"]
        if result["migrated"]
        else ["the workspace's data is current; nothing to migrate"]
    )
    lines += [f"Before migrating: {problem}" for problem in result["preexisting_problems"]]
    _emit(args, result, lines)
    return 0


def cmd_register(args: argparse.Namespace) -> int:
    result = register_tool(
        Path(args.workspace),
        args.tool,
        options=tuple(args.option),
        run_setup=not args.no_setup,
        agent_instructions=not args.preserve_instructions,
    )
    tool = result["tool"]
    _emit(args, result, [f"registered {tool['name']} (data version {tool['data_version']})"])
    _warnings(result["warnings"])
    return 0


def cmd_unregister(args: argparse.Namespace) -> int:
    result = unregister_tool(Path(args.workspace), args.name)
    _emit(args, result, [f"unregistered {args.name}; its files and data were left in place"])
    _warnings(result["warnings"])
    return 0


def cmd_refresh(args: argparse.Namespace) -> int:
    result = refresh_workspace(Path(args.workspace), create_instructions=False)
    _emit(args, result, [f"created {len(result['created'])}; updated {len(result['updated'])}"])
    _warnings(result["warnings"])
    return 0


def cmd_instructions(args: argparse.Namespace) -> int:
    blocks = instruction_blocks(Path(args.workspace))
    if args.json_output:
        print(json.dumps(blocks, indent=2))
    else:
        for name, body in blocks.items():
            print(f"<!-- student-workspace:begin {name} -->\n{body}<!-- student-workspace:end {name} -->\n")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    report = check_workspace(Path(args.workspace))
    lines = [f"workspace check: {report['status']} (Student Workspace {report['version']})"]
    for item in report["results"]:
        label = {0: "ok", 1: "error", 2: "stale"}[item["status"]]
        lines.append(f"  [{label}] {item['name']}")
        lines.extend(f"      {line}" for line in item["detail"])
    _emit(args, report, lines)
    return int(report["exit_code"])


def cmd_source_import(args: argparse.Namespace) -> int:
    result = import_source(Path(args.workspace), Path(args.file), folder=args.folder)
    _emit(args, result, [("reused " if result["reused"] else "saved ") + result["stored_path"]])
    return 0


def cmd_source_register(args: argparse.Namespace) -> int:
    result = register_source(Path(args.workspace), args.stored_path, original_name=args.original_name)
    _emit(
        args, result, [("already registered " if result["reused"] else "registered ") + result["stored_path"]]
    )
    return 0


def cmd_backup(args: argparse.Namespace) -> int:
    result = backup_workspace(Path(args.workspace), Path(args.output), kind=args.kind)
    _emit(
        args,
        result.to_dict(),
        [f"created {result.kind} backup with {result.file_count} files -> {result.path}"],
    )
    locked = [
        f"not in this backup, because another program was using it: {name}"
        for name in result.skipped_unreadable
    ]
    _warnings([*locked, result.warning])
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    result = restore_workspace_backup(
        Path(args.workspace),
        Path(args.archive),
        pre_restore_path=Path(args.pre_restore_output) if args.pre_restore_output else None,
    )
    _emit(
        args,
        result.to_dict(),
        [
            f"restored {result.restored_files} files from {result.archive}",
            f"pre-restore backup: {result.pre_restore_backup}",
        ],
    )
    return 0


def cmd_snapshot(args: argparse.Namespace) -> int:
    root = Path(args.workspace)
    if args.snapshot_command == "list":
        snapshots = list_knowledge_snapshots(root)
        _emit(
            args,
            {"schema_version": "1.0", "snapshots": [item.to_dict() for item in snapshots]},
            [f"{item.snapshot_id}  {item.created_at}  {len(item.files)} files" for item in snapshots]
            or ["No snapshots yet. Tools save one before they change generated knowledge."],
        )
    elif args.snapshot_command == "compare":
        result = compare_knowledge_snapshot(root, args.snapshot_id)
        _emit(
            args,
            result,
            [f"snapshot {args.snapshot_id}: {len(result['changes'])} changed paths"]
            + [f"  {change['change']}: {change['path']}" for change in result["changes"]],
        )
    else:
        result = restore_knowledge_snapshot(root, args.snapshot_id)
        _emit(
            args,
            result,
            [
                f"restored {len(result['restored_files'])} files from {args.snapshot_id}",
                f"pre-restore snapshot: {result['pre_restore_snapshot_id']}",
            ],
        )
    return 0


def _unavailable(result: dict[str, Any]) -> None:
    _warnings([f"could not read {item['tool']}: {item['error']}" for item in result["unavailable"]])


def _topic_lines(result: dict[str, Any]) -> list[str]:
    record = result["record"]
    lines = [f"{record['title']} [{record['status'] or record['kind']}]  {record['id']}"]
    if record["summary"]:
        lines.append(f"  {record['summary']}")
    lines.append(f"  record: {record['path']}")
    lines += [f"  {key}: {value}" for key, value in record["details"].items() if value not in (None, "", [])]
    for item in result["evidence"]:
        notes = "".join(f" (superseded for: {scope})" for scope in item["superseded_for"])
        lines.append(f"  evidence: {item['path']}{notes}" + ("" if item["exists"] else " (missing)"))
    return lines + [f"  also matches: {row['title']}  {row['id']}" for row in result["other_matches"]]


def _overview_lines(result: dict[str, Any]) -> list[str]:
    lines = [f"Profile ({result['profile']['path']}):", result["profile"]["excerpt"], ""]
    for title, key in (("Current plans", "plans"), ("Recommendation rules", "rules")):
        lines.append(f"{title}:")
        rows = [f"  [{row['status']}] {row['title']}: {row['summary']}  {row['id']}" for row in result[key]]
        lines += rows or ["  none"]
    lines.append("Open applications:")
    lines += [
        f"  [{row['status']}] {row['title']}: {row['summary']}  ({row['path']})"
        for row in result["applications"]
    ] or ["  none"]
    lines.append("Topics:")
    lines += [f"  {row['title']}  {row['id']}  ({row['path']})" for row in result["topics"]] or ["  none"]
    if result["waiting_for_confirmation"]:
        lines.append("Waiting for the student's confirmation:")
    for row in result["waiting_for_confirmation"]:
        lines.append(f"  {row['change_id']}: {row['summary']} {row['scope']}")
    state = "on" if result["autosave_tentative_plans"] else "off"
    return [*lines, f"Automatic saving of tentative plans: {state}"]


def cmd_context(args: argparse.Namespace) -> int:
    root = Path(args.workspace)
    if args.topic:
        result = topic(root, args.topic)
        _emit(args, result, _topic_lines(result))
    else:
        result = overview(root)
        _emit(args, result, _overview_lines(result))
        _warnings(result["warnings"])
    _unavailable(result)
    return 0


def cmd_find(args: argparse.Namespace) -> int:
    result = find(Path(args.workspace), " ".join(args.query), limit=args.limit)
    lines = ["Current records:"]
    records = [
        f"  [{row['status'] or row['kind']}] {row['title']}  {row['id']}  ({row['path']})"
        for row in result["records"]
    ]
    lines += records or ["  none"]
    lines.append("Evidence:")
    for item in result["evidence"]:
        notes = "".join(f"; {note}" for note in item["notes"])
        lines += [f"  {item['path']}:{item['line']}  [{item['status']}{notes}]", f"      {item['excerpt']}"]
    if not result["evidence"]:
        lines.append("  nothing found")
    if result["skipped_files"]:
        lines.append(f"Skipped files ({result['index']['unreadable']} total):")
        lines.extend(f"  {item['path']}: {item['reason']}" for item in result["skipped_files"])
    _emit(args, result, lines)
    _warnings(result["warnings"])
    _unavailable(result)
    return 0


def _change_lines(change: dict[str, Any]) -> list[str]:
    if change["status"] == "unchanged":
        return [change["summary"]]
    lines = [f"{change['change_id']} [{change['status']}] {change['summary']}", f"  Scope: {change['scope']}"]
    if change["status"] == "proposed":
        lines.append("  Not saved. Show the student this change and wait for an explicit reply.")
    return lines


def cmd_change(args: argparse.Namespace) -> int:
    root = Path(args.workspace)
    if args.change_command == "list":
        warnings: list[str] = []
        changes = list_changes(root, limit=args.limit, warnings=warnings)
        _emit(
            args,
            {"schema_version": "1.0", "changes": changes, "warnings": warnings},
            [line for change in changes for line in _change_lines(change)[:1]] or ["No changes yet."],
        )
        _warnings(warnings)
        return 0
    if args.change_command == "propose":
        raw = sys.stdin.buffer.read() if args.payload == "-" else Path(args.payload).read_bytes()
        try:
            payload = json.loads(raw.decode("utf-8-sig"))
        except ValueError as exc:
            raise WorkspaceStateError(f"the change payload is not valid UTF-8 JSON: {exc}") from exc
        result = propose(root, args.tool, args.kind, payload)
    elif args.change_command == "confirm":
        result = confirm(root, args.change_id, reply=args.reply)
    elif args.change_command == "cancel":
        result = cancel(root, args.change_id)
    else:
        result = undo(root, args.change_id)
    _emit(args, result, _change_lines(result))
    return 0


def cmd_autosave(args: argparse.Namespace) -> int:
    root = Path(args.workspace)
    if args.setting:
        set_autosave(root, args.setting == "on")
    enabled = autosave_enabled(require_workspace(root)[1])
    _emit(
        args,
        {"schema_version": "1.0", "autosave_tentative_plans": enabled},
        [f"automatic saving of tentative plans is {'on' if enabled else 'off'}"],
    )
    return 0


def cmd_audit(args: argparse.Namespace) -> int:
    report = audit_workspace(Path(args.workspace))
    _emit(
        args,
        report.to_dict(),
        [
            f"workspace audit: {len(report.errors)} errors, "
            f"{len(report.findings) - len(report.errors)} warnings"
        ]
        + [f"  [{f.severity}] {f.rule}: {f.path} {f.detail}" for f in report.findings],
    )
    return 1 if report.errors else 0


def _request_target(root: Path, args: argparse.Namespace) -> tuple[dict[str, Any], list[dict[str, str]]]:
    if args.application:
        application = records.find_application(root, args.application)
        links = records.application_links(application)
        if not args.url:
            return records.application_target(application), links
        return url_target(args.url), links
    if not args.url:
        raise WorkspaceStateError("name what the request is for with --application or --url")
    return url_target(args.url), []


def _application_lines(item: dict[str, Any]) -> list[str]:
    deadline = item.get("effective_deadline") or item["deadline"]
    lines = [
        f"{item['title']} [{item['status']}{', archived' if item['archived'] else ''}]"
        f"  {item['application_id']}",
        f"  folder: {item['path']}",
    ]
    if deadline:
        unverified = " (unverified)" if deadline["source"] == "stated" else ""
        when = " ".join(str(deadline[key]) for key in ("date", "time", "time_zone") if deadline[key])
        lines.append(f"  deadline: {when}{unverified}")
    if item["next_action"]:
        due = f" by {item['next_action']['date']}" if item["next_action"]["date"] else ""
        lines.append(f"  next: {item['next_action']['text']}{due}")
    if item["resume"]:
        lines.append(f"  resume: {item['resume']['label']}  {item['resume']['version_id']}")
    if item["posting"]:
        lines.append(f"  posting: {item['posting']['kind']}, copied {item['posting']['copied_at'][:10]}")
    return lines + [f"  note: {note}" for note in item.get("notes", [])]


def cmd_application(args: argparse.Namespace) -> int:
    """Applications from the command line, through the same functions as the app."""
    root = Path(args.workspace)
    action = args.application_command
    if action == "list":
        found = records.list_applications(root)
        shown = [item for item in found["applications"] if args.all or item["open"]]
        _emit(
            args,
            {**found, "applications": shown},
            [line for item in shown for line in _application_lines(item)] or ["no open applications"],
        )
        _warnings([f"{row['path']}: {row['error']}" for row in found["problems"]])
        _warnings([f"{' and '.join(row['paths'])} share an ID" for row in found["duplicates"]])
        return 0
    if action == "start":
        result = records.start_application(
            root,
            opportunity_id=args.opportunity,
            title=args.title,
            link=args.link,
            folder=args.folder,
        )
    elif action == "add-folder":
        result = records.add_existing_folder(
            root, args.folder, title=args.title, opportunity_id=args.opportunity, link=args.link
        )
    elif action == "status":
        if not args.student_said.strip():
            raise WorkspaceStateError("--student-said must hold what the student said happened")
        result = records.set_status(
            root,
            args.application_id,
            args.status,
            on=args.on,
            interview_on=args.interview_on,
            note=f"Reported by an agent. The student said: {args.student_said.strip()}",
        )
    elif action == "next-action":
        value = None if args.clear else {"text": args.text, "date": args.date}
        result = records.set_details(root, args.application_id, next_action=value)
    elif action == "deadline":
        deadline = None if args.clear else {"date": args.date, "time": args.time, "time_zone": args.time_zone}
        result = records.set_details(root, args.application_id, deadline=deadline)
    elif action == "posting":
        raw = sys.stdin.buffer.read() if args.file == "-" else Path(args.file).read_bytes()
        result = records.set_posting(root, args.application_id, raw.decode("utf-8-sig"))
    elif action == "link":
        result = records.set_details(root, args.application_id, link=args.url or None)
    elif action == "opportunity":
        result = records.link_opportunity(root, args.application_id, args.opportunity_id or None)
    elif action == "resume":
        from .studio.store import Studio
        from .studio.usage import use_version

        with Studio(root) as studio:
            result = use_version(studio, args.application_id, args.version_id or None)
    elif action in ("archive", "unarchive"):
        result = records.set_archived(root, args.application_id, action == "archive")
    elif action == "submit":
        from .submissions import record_submission

        if not args.student_said.strip():
            raise WorkspaceStateError("--student-said must hold what the student said they sent")
        sent = record_submission(
            root,
            args.application_id,
            on=args.on,
            note=args.note or f"Reported by an agent. The student said: {args.student_said.strip()}",
            files=args.file,
            version_id=args.resume_version,
            resume_file=args.resume_file,
        )
        _emit(args, sent, [f"recorded {sent['path']} with {len(sent['files'])} file(s)"])
        return 0
    elif action == "submissions":
        from .submissions import list_submissions

        rows = list_submissions(root, records.find_application(root, args.application_id))
        lines = [
            f"{row['folder']}: {len(row.get('files', []))} file(s)"
            + "".join(f"\n  problem: {problem}" for problem in row["problems"])
            for row in rows
        ]
        _emit(args, rows, lines or ["no submissions recorded"])
        return 1 if any(row["problems"] for row in rows) else 0
    else:
        result = records.find_application(root, args.application_id)
    result = records.describe(root, records.find_application(root, result["application_id"]))
    _emit(args, result, _application_lines(result))
    return 0


def cmd_apply(args: argparse.Namespace) -> int:
    root = Path(args.workspace)
    if args.apply_command == "request":
        target, links = _request_target(root, args)
        result = create_request(
            root, target, args.artifact_type, args.request_text, links=links, references=tuple(args.reference)
        )
        _emit(
            args,
            result,
            [
                f"request created: {result['request_path']}",
                "Open HANDOFF.md in that folder with your chosen agent to prepare the artifact.",
            ],
        )
        return 0
    if args.apply_command == "list":
        link = next(
            (
                (kind, value)
                for kind in ("application", "resume", "opportunity")
                if (value := getattr(args, kind))
            ),
            None,
        )
        found = list_requests(root, link=link, limit=args.limit)
        lines = [
            f"{row['path']}  {row['artifact_type']}  {row['response_status']}" for row in found["requests"]
        ]
        _emit(args, found, lines or ["no requests"])
        _warnings([f"{row['path']}: {row['error']}" for row in found["problems"]])
        return 0
    result = check_application_request(root, args.request_path)
    lines = [
        f"application check: {len(result['errors'])} errors, "
        f"{len(result['warnings'])} warnings; {result['response_status']}"
    ]
    lines += [f"[{level[:-1]}] {message}" for level in ("errors", "warnings") for message in result[level]]
    lines += [
        f"{field['path']}: {field['words']} words, {field['characters']} characters"
        for field in result["fields"]
    ]
    _emit(args, result, lines)
    return 0 if result["valid"] else 1


def cmd_resume(args: argparse.Namespace) -> int:
    """Application Studio from the command line (for scripts and AI agents)."""
    from .studio import ats, export, handoff, importer, usage
    from .studio.render import Renderer
    from .studio.store import Studio

    root = Path(args.workspace)
    with Studio(root) as studio:
        action = args.resume_command
        if action == "list":
            rows = studio.resumes()
            lines = [
                f"{r['name']}: " + ", ".join(f"{v['name']} ({v['id']})" for v in r["versions"]) for r in rows
            ] or ["no resumes yet"]
            _emit(args, rows, lines)
        elif action == "import-tex":
            text = Path(args.tex_file).read_text(encoding="utf-8")
            result = importer.import_resume(studio, args.name, text, template=args.template)
            _emit(
                args,
                result,
                [
                    f"imported version {result['version_id']}: {result['sections']} sections, "
                    f"{result['bullets']} bullets, {result['skills']} skill lines"
                ],
            )
        elif action == "import":
            from .agent.provider import Provider
            from .studio import resume_import

            path = Path(args.file)
            if path.stat().st_size > resume_import.MAX_FILE_BYTES:
                raise WorkspaceStateError("That file is too large to import.")
            provider = Provider(root)
            latex = path.suffix.casefold() == ".tex"
            ai = None if args.no_ai or latex else resume_import.choose_ai(provider, root=root)
            result = resume_import.import_resume(
                root,
                args.name,
                path.read_bytes(),
                file_name=path.name,
                template=args.template,
                provider=provider,
                ai=ai,
            )
            lines = [
                f"imported version {result['version_id']}: {result['sections']} sections, "
                f"{result['bullets']} bullets, {result['skills']} skill lines",
                f"original kept at {result['source']}",
                *result["notes"],
            ]
            if result["omitted"]:
                lines.append("lines of the file that weren't placed:")
                lines += [f"  {line}" for line in result["omitted"]]
            _emit(args, result, lines)
        elif action == "import-evidence":
            ids = importer.import_evidence_matrix(studio, Path(args.matrix))
            _emit(args, {"evidence_ids": ids}, [f"imported {len(ids)} evidence notes"])
        elif action == "show":
            version = studio.version(args.version_id)
            lines = [f"{version['resume_name']}: {version['name']} ({version['template']})"]
            for section in version["sections"]:
                lines.append(
                    f"## {section['title']}{' (hidden)' if section['hidden'] else ''}  [{section['id']}]"
                )
                for entry in section["entries"]:
                    lines.append(
                        f"- {entry['title']}{' (hidden)' if entry['hidden'] else ''}  [{entry['id']}]"
                    )
                    for bullet in entry["bullets"]:
                        mark = " (hidden)" if bullet["hidden"] else ""
                        lines.append(f"    * {bullet['text']}{mark}  [{bullet['id']}]")
            _emit(args, version, lines)
        elif action == "export":
            path = export.write_file(studio, args.version_id, Path(args.path), replace=args.replace)
            _emit(args, {"path": str(path)}, [f"wrote {path}"])
        elif action == "check":
            version = studio.version(args.version_id)
            data = studio.render_data(args.version_id)
            rendered = Renderer().render(data, version["template"])
            report = ats.parse_check(rendered.pdf, data, margin_in=data["settings"]["margin"])
            posting = usage.posting_text(studio, version, args.application)
            coverage = ats.keyword_coverage(posting, report["extracted_text"], studio.evidence())
            report.pop("extracted_text")
            lines = [f"[{f['level']}] {f['message']}" for f in report["findings"]]
            if coverage["terms"]:
                lines.append(f"posting terms covered: {coverage['covered']} of {len(coverage['terms'])}")
            _emit(args, {"parse": report, "keywords": coverage}, lines)
            return 1 if report["result"] == "error" else 0
        elif action == "review":
            from .studio import review

            shown = review.wording_review(studio, args.request_path, args.version)
            lines = []
            for row in shown["rows"]:
                if "problem" in row:
                    lines.append(f"#{row['index']}: {row['problem']}")
                    continue
                decision = row["decision"]["choice"] if row["decision"] else "not reviewed"
                flags = [
                    *(["bullet changed since the request"] if row["conflict"] else []),
                    *(["no evidence cited"] if row["no_evidence"] else []),
                    *(
                        [f"unknown evidence {', '.join(row['unknown_evidence'])}"]
                        if row["unknown_evidence"]
                        else []
                    ),
                ]
                lines += [f"{row['key']} [{decision}] {row['proposed']}"] + [f"  {flag}" for flag in flags]
            _emit(args, shown, lines or ["no suggestions"])
        elif action == "choose":
            from .studio import review

            shown = review.choose(studio, args.request_path, args.key, args.choice, args.version)
            _emit(args, shown, [f"{args.choice}: {args.key}"])
        elif action == "ask-ai":
            result = handoff.ask_ai(
                studio,
                args.version_id,
                args.section_id,
                args.request_text,
                application_id=args.application,
            )
            _emit(args, result, [f"created {result['request_path']}; give its HANDOFF.md to your AI agent"])
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    # Imported here so the other commands don't pay for loading the web stack.
    from .web.serve import serve, serve_app

    if args.app:
        return serve_app(Path(args.workspace))
    require_current_data(Path(args.workspace))
    with contextlib.suppress(KeyboardInterrupt):  # Ctrl+C is the normal way to stop it
        serve(
            Path(args.workspace),
            port=args.port,
            open_browser=not args.no_browser,
            dev_origins=tuple(args.dev_origin),
        )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="student-workspace",
        description="Shared setup, state and recovery for a private student workspace.",
    )
    parser.add_argument("--version", action="version", version=f"student-workspace {__version__}")
    parser.add_argument("--quiet", "-q", action="store_true", help="suppress normal output")
    parser.add_argument(
        "--json", dest="json_output", action="store_true", help="machine-readable JSON output"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def add(
        name: str, function: Callable[[argparse.Namespace], int], help_text: str
    ) -> argparse.ArgumentParser:
        command = sub.add_parser(name, help=help_text)
        command.set_defaults(func=function)
        command.add_argument("workspace", help="private workspace root")
        return command

    p = add("init", cmd_init, "create or repair a workspace and register the app's packages")
    p.add_argument(
        "--agent-files",
        action="store_true",
        help="also set up WORKSPACE.md, AGENTS.md, CLAUDE.md and skills for outside AI agents",
    )
    p.add_argument("--warnings-only", action="store_true", help="only report warnings about the location")
    add("agent-files", cmd_agent_files, "set up the files outside AI agents (Claude Code, Codex) read")
    add("migrate", cmd_migrate, "update the workspace's data to this version (backs up first)")
    p = add("register", cmd_register, "register one of the app's packages and run its setup")
    p.add_argument("tool", help="package name, such as opportunity-discovery")
    p.add_argument("--option", action="append", default=[], help="setup option named by the tool manifest")
    p.add_argument("--no-setup", action="store_true", help="record the tool without running its setup")
    p.add_argument("--preserve-instructions", action="store_true", help="leave outside-agent files alone")
    p = add("unregister", cmd_unregister, "remove a tool from the workspace registry")
    p.add_argument("name")
    add("refresh", cmd_refresh, "update existing WORKSPACE.md blocks and skill pointers")
    add("instructions", cmd_instructions, "print the generated WORKSPACE.md blocks")
    add("check", cmd_check, "check the workspace and every tool (0 current, 2 stale, 1 error)")
    source = sub.add_parser("source", help="preserve and register evidence below sources/")
    source_sub = source.add_subparsers(dest="source_command", required=True)
    p = source_sub.add_parser("import", help="copy a file unchanged into sources/FOLDER and register it")
    p.set_defaults(func=cmd_source_import)
    p.add_argument("workspace")
    p.add_argument("file")
    p.add_argument("--folder", required=True, help="one folder name below sources/")
    p = source_sub.add_parser("register", help="register a file already saved below sources/")
    p.set_defaults(func=cmd_source_register)
    p.add_argument("workspace")
    p.add_argument("stored_path", help="workspace-relative path below sources/")
    p.add_argument("--original-name")
    p = add("context", cmd_context, "short overview of the workspace, or one topic by id, title or alias")
    p.add_argument("topic", nargs="?", help="record id, title or alias")
    p = add("find", cmd_find, "find current records and search every readable file in the workspace")
    p.add_argument("query", nargs="+")
    p.add_argument("--limit", type=int, default=10)
    p = add("autosave", cmd_autosave, "show or set automatic saving of clearly stated tentative plans")
    p.add_argument("setting", nargs="?", choices=("on", "off"))
    change = sub.add_parser("change", help="propose, confirm, cancel or undo a change to a tool's records")
    change_sub = change.add_subparsers(dest="change_command", required=True)

    def change_cmd(name: str, help_text: str, *extra: str) -> argparse.ArgumentParser:
        command = change_sub.add_parser(name, help=help_text)
        command.set_defaults(func=cmd_change)
        command.add_argument("workspace")
        for argument in extra:
            command.add_argument(argument)
        return command

    p = change_cmd("propose", "prepare a change and report whether it was saved or needs confirmation")
    p.add_argument("tool", help="registered tool that owns the record, e.g. opportunity-discovery")
    p.add_argument("kind", help="change kind, e.g. exclude-window")
    p.add_argument("payload", help="JSON file describing the change, or - for standard input")
    p = change_cmd("confirm", "apply a proposed change after the student's explicit reply", "change_id")
    p.add_argument("--reply", required=True, help="the student's explicit Yes or Confirm reply")
    change_cmd("cancel", "drop a proposed change", "change_id")
    change_cmd("undo", "put back the record a saved change replaced", "change_id")
    p = change_cmd("list", "list changes, newest first")
    p.add_argument("--limit", type=int, default=20)
    p = add("backup", cmd_backup, "create an unencrypted workspace ZIP")
    p.add_argument("output", help="backup ZIP destination")
    p.add_argument("--kind", choices=("full", "state"), default="full")
    p = add("restore", cmd_restore, "restore a verified workspace ZIP")
    p.add_argument("archive")
    p.add_argument("--pre-restore-output", help="path for the automatic full pre-restore backup")
    snapshot = sub.add_parser("snapshot", help="knowledge snapshots taken before tool changes")
    snapshot_sub = snapshot.add_subparsers(dest="snapshot_command", required=True)
    for name, help_text in (
        ("list", "list knowledge snapshots"),
        ("compare", "compare current knowledge with a snapshot"),
        ("restore", "restore a snapshot after snapshotting the current state"),
    ):
        p = snapshot_sub.add_parser(name, help=help_text)
        p.set_defaults(func=cmd_snapshot)
        p.add_argument("workspace")
        if name != "list":
            p.add_argument("snapshot_id")
    add("audit", cmd_audit, "audit workspace exposure and references without changes")
    application = sub.add_parser("application", help="the applications the student is working on")
    application_sub = application.add_subparsers(dest="application_command", required=True)

    def application_cmd(name: str, help_text: str, *extra: str) -> argparse.ArgumentParser:
        command = application_sub.add_parser(name, help=help_text)
        command.set_defaults(func=cmd_application)
        command.add_argument("workspace")
        for argument in extra:
            command.add_argument(argument)
        return command

    p = application_cmd("list", "list open applications")
    p.add_argument("--all", action="store_true", help="include archived, rejected and withdrawn ones")
    application_cmd("show", "show one application", "application_id")
    p = application_cmd("start", "create an application's folder and record, and copy its posting")
    p.add_argument("--opportunity", help="board opportunity ID")
    p.add_argument("--title", help="needed without --opportunity")
    p.add_argument("--link")
    p.add_argument("--folder", help="use this folder below applications/ instead of the suggested one")
    p = application_cmd("add-folder", "turn an existing folder into an application", "folder")
    p.add_argument("--opportunity", help="board opportunity ID")
    p.add_argument("--title")
    p.add_argument("--link")
    p = application_cmd("status", "record a status change the student reported", "application_id")
    p.add_argument("status", choices=records.STATUSES)
    p.add_argument("--student-said", required=True, help="what the student said happened")
    p.add_argument("--on", help="date it happened, YYYY-MM-DD (default: today)")
    p.add_argument("--interview-on", help="interview date, YYYY-MM-DD")
    p = application_cmd("next-action", "set or clear the next action", "application_id")
    p.add_argument("text", nargs="?")
    p.add_argument("--date", help="YYYY-MM-DD")
    p.add_argument("--clear", action="store_true", help="go back to the suggested next action")
    p = application_cmd("deadline", "set or clear the student's own deadline", "application_id")
    p.add_argument("date", nargs="?", help="YYYY-MM-DD")
    p.add_argument("--time", help="HH:MM")
    p.add_argument("--time-zone")
    p.add_argument("--clear", action="store_true")
    application_cmd("posting", "replace the posting copy with a text file", "application_id", "file")
    p = application_cmd("link", "set the application's link; leave it out to clear it", "application_id")
    p.add_argument("url", nargs="?")
    p = application_cmd("opportunity", "link a board item; leave it out to unlink", "application_id")
    p.add_argument("opportunity_id", nargs="?")
    p = application_cmd("resume", "link a resume version; leave it out to unlink", "application_id")
    p.add_argument("version_id", nargs="?")
    application_cmd("archive", "hide an application", "application_id")
    application_cmd("unarchive", "show an archived application again", "application_id")
    p = application_cmd("submit", "record what the student sent (copies the files)", "application_id")
    p.add_argument("--student-said", required=True, help="what the student said they sent")
    p.add_argument("--on", help="date it was sent, YYYY-MM-DD (default: today)")
    p.add_argument("--note")
    p.add_argument(
        "--file", action="append", default=[], metavar="PATH", help="one of the application's files"
    )
    p.add_argument("--resume-version", metavar="VERSION_ID", help="freeze this resume version's PDF")
    p.add_argument("--resume-file", metavar="PATH", help="which --file is a resume made elsewhere")
    application_cmd("submissions", "list recorded submissions and check their hashes", "application_id")
    apply = sub.add_parser("apply", help="requests for the student's AI agent")
    apply_sub = apply.add_subparsers(dest="apply_command", required=True)
    p = apply_sub.add_parser("request", help="create a request for an application or a link")
    p.set_defaults(func=cmd_apply)
    p.add_argument("workspace")
    p.add_argument("artifact_type", choices=ARTIFACT_TYPES)
    p.add_argument("request_text", help="what the chosen agent should prepare")
    p.add_argument("--application", metavar="ID", help="the application it is for")
    p.add_argument("--url", help="HTTP(S) link it is about; not fetched")
    p.add_argument(
        "--reference", action="append", default=[], metavar="PATH", help="sources/ or knowledge/ path"
    )
    p = apply_sub.add_parser("list", help="list requests, newest first")
    p.set_defaults(func=cmd_apply)
    p.add_argument("workspace")
    p.add_argument("--application", metavar="ID")
    p.add_argument("--resume", metavar="VERSION_ID")
    p.add_argument("--opportunity", metavar="ID")
    p.add_argument("--limit", type=int, default=20)
    p = apply_sub.add_parser("check", help="check a request and its response without changing them")
    p.set_defaults(func=cmd_apply)
    p.add_argument("workspace")
    p.add_argument("request_path", help="requests/req_... folder")
    resume = sub.add_parser("resume", help="Application Studio: resumes as data, typeset with Typst")
    resume_sub = resume.add_subparsers(dest="resume_command", required=True)

    def resume_cmd(name: str, help_text: str, *extra: str) -> argparse.ArgumentParser:
        command = resume_sub.add_parser(name, help=help_text)
        command.set_defaults(func=cmd_resume)
        command.add_argument("workspace")
        for argument in extra:
            command.add_argument(argument)
        return command

    resume_cmd("list", "list resumes and their versions")
    p = resume_cmd("import-tex", "create a resume from a LaTeX file", "name", "tex_file")
    p.add_argument(
        "--template",
        choices=("jake", "classic", "modern"),
        default="jake",
        help="template (jake = Technical, classic, modern)",
    )
    p = resume_cmd("import", "create a resume from a PDF, Word, text, Markdown or LaTeX file", "file")
    p.add_argument("--name", required=True, help="the new resume's name")
    p.add_argument(
        "--template",
        choices=("jake", "classic", "modern"),
        default="jake",
        help="template (jake = Technical, classic, modern)",
    )
    p.add_argument("--no-ai", action="store_true", help="read it on this computer, even if AI is connected")
    resume_cmd("import-evidence", "add an evidence-matrix.md table's rows as evidence notes", "matrix")
    resume_cmd("show", "print a version with its ids", "version_id")
    p = resume_cmd("export", "write a version to a .pdf or .typ file you name", "version_id", "path")
    p.add_argument("--replace", action="store_true", help="overwrite an existing file")
    p = resume_cmd("check", "resume screening checks (parse check and posting keywords)", "version_id")
    p.add_argument("--application", metavar="ID", help="check against this application's posting")
    p = resume_cmd(
        "ask-ai",
        "create a handoff asking your AI for variants of one section",
        "version_id",
        "section_id",
        "request_text",
    )
    p.add_argument("--application", metavar="ID", help="use this application's posting")
    p = resume_cmd("review", "show an answered ask-ai request's suggestions", "request_path")
    p.add_argument(
        "--version", metavar="VERSION_ID", help="compare with this version (default: the request's)"
    )
    p = resume_cmd("choose", "use, keep or reject one suggestion", "request_path", "key")
    p.add_argument("choice", choices=("use", "keep", "reject"))
    p.add_argument("--version", metavar="VERSION_ID", help="use it in this version (default: the request's)")
    p = add("serve", cmd_serve, "open the Student Workspace app in the browser (runs until stopped)")
    p.add_argument(
        "--app",
        action="store_true",
        help="started by the desktop app: migrate if needed, report the port on stdout, stop at stdin's end",
    )
    p.add_argument("--port", type=int, default=0, help="port on 127.0.0.1 (default: any free port)")
    p.add_argument("--no-browser", action="store_true", help="print the link instead of opening it")
    p.add_argument(
        "--dev-origin",
        action="append",
        default=[],
        metavar="URL",
        help="also accept this origin, e.g. http://localhost:5173 for the Vite dev server",
    )
    return parser


def _initialized(root: Path) -> bool:
    return (root / ".student-workspace" / "workspace.json").is_file()


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        workspace = getattr(args, "workspace", None)
        gated = args.command not in UNGATED_COMMANDS | {"serve", "init"}
        if workspace and (gated or args.command == "init" and _initialized(Path(workspace))):
            require_current_data(Path(workspace))
        return int(args.func(args))
    except (OSError, WorkspaceStateError, WorkspaceInitError) as exc:
        print(f"ERROR {args.command}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
