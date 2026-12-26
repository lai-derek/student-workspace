"""Persisted AI run review and undo using workspace-owned proposal records."""

from __future__ import annotations

import base64
import difflib
import hashlib
import os
import re
import secrets
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from .. import applications, changes, document_review, sources
from ..context import autosave_enabled
from ..state import (
    WorkspaceStateError,
    atomic_json,
    read_json,
    require_workspace,
    secure_workspace_path,
    state_file,
    state_path,
    utc_now,
    workspace_lock,
)
from ..studio import review
from .privacy import Redactor, decode_document

RUN_ID = re.compile(r"airun_[0-9a-f]{16}")
ARTIFACTS = "artifacts/student-workspace/ai"
# Runs in progress in this process, so closing the app can ask first.
ACTIVE: set[str] = set()


@contextmanager
def active(identifier: str) -> Iterator[None]:
    """Count work that isn't a `Run` of its own, such as a Find, as in progress while it runs."""
    ACTIVE.add(identifier)
    try:
        yield
    finally:
        ACTIVE.discard(identifier)


def _run_path(root: Path, identifier: str) -> Path:
    if not RUN_ID.fullmatch(identifier):
        raise WorkspaceStateError("Invalid AI run ID.")
    return state_file(root, "student-workspace/ai-runs", identifier + ".json")


def read(root: Path, identifier: str) -> dict[str, Any]:
    run = read_json(_run_path(root, identifier), {})
    if not run:
        raise WorkspaceStateError("This AI run could not be found.")
    return run


def recent(root: Path) -> list[dict[str, Any]]:
    """The latest runs. A damaged record is listed as unreadable and doesn't hide the others."""
    folder = state_path(root, "student-workspace", "ai-runs")
    keys = ("id", "kind", "created_at", "status")
    rows = []
    for path in folder.glob("airun_*.json"):
        if not RUN_ID.fullmatch(path.stem):
            continue
        try:
            run = read(root, path.stem)
            if not all(isinstance(run.get(key), str) for key in keys):
                raise WorkspaceStateError("This AI run's record is incomplete.")
            rows.append({key: run[key] for key in keys})
        except WorkspaceStateError:
            try:
                changed = datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat()
            except FileNotFoundError:
                continue
            rows.append({"id": path.stem, "kind": "unknown", "created_at": changed, "status": "unreadable"})
    rows.sort(key=lambda row: row["created_at"], reverse=True)
    return rows[:50]


def _path(root: Path, relative: str) -> Path:
    parts = PurePosixPath(relative)
    if (
        not parts.parts
        or parts.parts[0] not in {"artifacts", "applications", "knowledge"}
        or any(part.casefold() in {"..", "submissions", "tools", "requests"} for part in parts.parts)
        or any(part.startswith(".") or ":" in part or "\\" in part for part in parts.parts)
        or parts.suffix.casefold() not in {".md", ".txt", ".json"}
        or (parts.suffix.casefold() == ".json" and not parts.is_relative_to(ARTIFACTS))
    ):
        raise WorkspaceStateError("That workspace file cannot be changed by the assistant.")
    return secure_workspace_path(root, root / parts.parts[0], root.joinpath(*parts.parts), "AI proposal file")


def _contents(path: Path) -> bytes | None:
    try:
        if path.stat().st_nlink != 1:
            raise WorkspaceStateError("The proposal file has more than one filesystem link.")
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _hash(data: bytes | None) -> str | None:
    return hashlib.sha256(data).hexdigest() if data is not None else None


def _file_apply(root: Path, proposal: dict[str, Any]) -> None:
    path = _path(root, proposal["output"])
    replacement = base64.b64decode(proposal["content"])
    if _hash(replacement) != proposal["sha256"]:
        raise WorkspaceStateError("The proposed content changed after it was prepared.")
    existing = _contents(path)
    if proposal["status"] == "applying" and _hash(existing) == _hash(replacement):
        return
    if existing is not None:
        raise WorkspaceStateError("The proposed output already exists. Nothing was overwritten.")
    original = proposal.get("original")
    if original and _hash(_contents(_path(root, original))) != proposal.get("before_hash"):
        raise WorkspaceStateError("The original changed after this revision was proposed.")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(".ai-" + secrets.token_hex(8) + ".tmp")
    try:
        with temporary.open("xb") as handle:
            handle.write(replacement)
            handle.flush()
            os.fsync(handle.fileno())
        # Publishing with a new link refuses a concurrent destination creation.
        os.link(temporary, _path(root, proposal["output"]))
    finally:
        temporary.unlink(missing_ok=True)


class Run:
    def __init__(
        self,
        root: Path,
        kind: str,
        source: str,
        model: str,
        *,
        model_origin: str = "run",
        direct: bool = False,
    ):
        """`direct` is the Assistant chat: what the student asks for there is done at once, shown in
        the conversation and undone from it, instead of waiting for a review."""
        self.root, metadata = require_workspace(root)
        # Saved details that can't be opened can't be kept out of a request, so no run starts.
        self.privacy = Redactor(self.root, fail_closed=True)
        self.resources = ExitStack()
        self.scratch: dict[str, Any] = {}
        self.direct = direct
        self.progress: Callable[[str], None] | None = None
        self.on_stop: Callable[[Callable[[], object]], None] | None = None
        self.autosave = autosave_enabled(metadata, assistant=True)
        self.data: dict[str, Any] = {
            "id": "airun_" + secrets.token_hex(8),
            "kind": kind,
            "created_at": utc_now(),
            "source": source,
            "model": model,
            # How the model was chosen: "run" (explicit), "saved" (the default) or "suggested".
            "model_origin": model_origin,
            "untrusted": False,
            "status": "running",
            "proposals": [],
        }
        self.save()
        ACTIVE.add(self.data["id"])

    def save(self) -> None:
        path = _run_path(self.root, self.data["id"])
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_json(path, self.data)

    def _waits(self, tier: str, *, inert: bool = False) -> bool:
        return not self.direct and changes.needs_review(
            tier, opted_in=self.autosave, untrusted=self.data["untrusted"], inert=inert
        )

    def mark_untrusted(self) -> None:
        self.data["untrusted"] = True

    def add(self, kind: str, label: str, **fields: Any) -> dict[str, Any]:
        proposal = {
            "id": "proposal-" + secrets.token_hex(8),
            "kind": kind,
            "label": label,
            "status": "proposed",
            **fields,
        }
        self.data["proposals"].append(proposal)
        self.save()
        return proposal

    def put_file(
        self,
        relative: str,
        before: bytes | None,
        content: bytes,
        *,
        tier: str = "review",
        inert: bool = False,
        label: str = "Proposed file revision",
    ) -> dict[str, Any]:
        if len(content) > 500_000 or (before is not None and len(before) > 500_000):
            raise WorkspaceStateError("The proposed document is too large.")
        target = _path(self.root, relative)
        if _contents(target) != before:
            raise WorkspaceStateError("The original changed while the revision was being prepared.")
        output = relative
        if before is not None:
            name = target.stem + ".ai-" + secrets.token_hex(6) + target.suffix
            output = target.with_name(name).relative_to(self.root).as_posix()
        old_text = self.privacy.text(decode_document(before)) if before is not None else ""
        new_text = decode_document(content)
        diff = "\n".join(
            difflib.unified_diff(
                old_text.splitlines(),
                new_text.splitlines(),
                fromfile=relative,
                tofile=output,
                lineterm="",
            )
        )
        with workspace_lock(self.root, "agent-review"):
            proposal = self.add(
                "file",
                label,
                output=output,
                original=relative if before is not None else None,
                before_hash=_hash(before),
                diff=diff,
                content=base64.b64encode(content).decode(),
                sha256=_hash(content),
            )
            if not self._waits(tier, inert=inert):
                _apply_file_proposal(self.root, self.data, proposal)
                proposal["status"] = "applied"
                self.save()
        return {"id": proposal["id"], "status": proposal["status"], "path": output}

    def record(
        self, tool: str, kind: str, payload: dict[str, Any], tier: str, *, inert: bool = False
    ) -> dict[str, Any]:
        with workspace_lock(self.root, "agent-review"):
            result = changes.propose(
                self.root,
                tool,
                kind,
                payload,
                exact_undo=True,
                force_review=self._waits(tier, inert=inert),
                requested=self.direct,
            )
            if result.get("change_id"):
                self.add(
                    "record",
                    result["summary"],
                    change_id=result["change_id"],
                    status=result["status"],
                    before=result["before"],
                    after=result["after"],
                )
        return {"status": result["status"], "summary": result["summary"]}

    def import_source(self, path: str) -> dict[str, Any]:
        from .workspace_tools import inbox_bytes

        digest = _hash(inbox_bytes(self.root, path))
        with workspace_lock(self.root, "agent-review"):
            proposal = self.add("inbox-import", "Import inbox evidence", inbox_path=path, sha256=digest)
            if self.autosave or self.direct:
                _apply_inbox(self.root, self.data, proposal)
                self.save()
        return {"status": proposal["status"], "id": proposal["id"], "path": proposal.get("output")}

    def application(self, identifier: str, fields: dict[str, Any], tier: str) -> dict[str, Any]:
        with workspace_lock(self.root, "agent-review"):
            prepared = applications.prepare_agent_details(self.root, identifier, fields)
            proposal = self.add(
                "application",
                "Application details",
                snapshot=prepared,
                output=prepared["relative"],
                after=prepared["values"],
            )
            if not self._waits(tier):
                _apply_application(self.root, self.data, proposal)
                self.save()
        with suppress(Exception):
            from .. import diagnostics

            diagnostics.record(
                self.root,
                identifier,
                "ai.application_proposal",
                meta={
                    "run_id": self.data.get("id"),
                    "changed_fields": sorted(str(key) for key in fields),
                    "choice": proposal.get("status"),
                },
            )
        return {"id": proposal["id"], "status": proposal["status"]}

    def finish(self, *, output: Any = None, error: str = "") -> dict[str, Any]:
        self.data["status"] = "error" if error else "completed"
        self.data["output"] = output
        self.data["error"] = self.privacy.text(error)
        ACTIVE.discard(self.data["id"])
        self.save()
        return view(self.root, self.data)


def _review_decision(root: Path, item: dict[str, Any]) -> dict[str, Any]:
    if item["status"] == "undone" or not item.get("review_key"):
        return {}
    try:
        decision = review.read_decisions(root, item["request_path"]).get(item["review_key"])
    except WorkspaceStateError:
        return {}
    return decision if isinstance(decision, dict) else {}


def view(root: Path, run: dict[str, Any]) -> dict[str, Any]:
    visible = []
    for item in run["proposals"]:
        shown = {
            key: value for key, value in item.items() if key not in {"content", "snapshot", "source_entry"}
        }
        decision = _review_decision(root, item)
        if decision:
            shown["status"] = "applied" if decision.get("choice") in {"use", "keep", "accept"} else "reviewed"
        visible.append(shown)
    return {**run, "proposals": visible}


def save_review(root: Path, run: dict[str, Any]) -> None:
    atomic_json(_run_path(root, run["id"]), run)


def _apply_file_proposal(root: Path, run: dict[str, Any], proposal: dict[str, Any]) -> None:
    if proposal["status"] != "applying":
        if _contents(_path(root, proposal["output"])) is not None:
            raise WorkspaceStateError("The proposed output already exists. Nothing was overwritten.")
        proposal["status"] = "applying"
        save_review(root, run)
    try:
        _file_apply(root, proposal)
    except WorkspaceStateError, OSError:
        proposal["status"] = "proposed"
        save_review(root, run)
        raise


def _apply_inbox(root: Path, run: dict[str, Any], proposal: dict[str, Any]) -> None:
    from .workspace_tools import inbox_bytes

    relative = proposal["inbox_path"]
    content = inbox_bytes(root, relative)
    if _hash(content) != proposal["sha256"]:
        raise WorkspaceStateError("The inbox file changed after the import was proposed.")
    proposal["status"] = "applying"
    save_review(root, run)
    entry, reused = sources.import_inbox_copy(root, PurePosixPath(relative).name, content, proposal["id"])
    proposal.update(status="reused" if reused else "applied", output=entry["stored_path"], source_entry=entry)


def _apply_application(root: Path, run: dict[str, Any], proposal: dict[str, Any]) -> None:
    prior = proposal["status"]
    proposal["status"] = "applying"
    save_review(root, run)
    snapshot = proposal["snapshot"]
    try:
        applications.write_agent_details(
            root, snapshot["relative"], snapshot["before"], snapshot["after"], resume=prior == "applying"
        )
    except WorkspaceStateError, OSError:
        proposal["status"] = "proposed"
        save_review(root, run)
        raise
    proposal["status"] = "applied"


def decide(root: Path, identifier: str, proposal_id: str, choice: str) -> dict[str, Any]:
    with workspace_lock(root, "agent-review"):
        run = read(root, identifier)
        proposal = next((p for p in run["proposals"] if p["id"] == proposal_id), None)
        if (
            run["status"] == "running"
            or proposal is None
            or proposal["status"] not in {"proposed", "applying"}
        ):
            raise WorkspaceStateError("That AI proposal is not awaiting review.")
        if proposal["kind"] == "file":
            if choice == "confirm":
                _apply_file_proposal(root, run, proposal)
            elif proposal["status"] == "applying":
                raise WorkspaceStateError("Resolve the interrupted file write by confirming first.")
            proposal["status"] = "applied" if choice == "confirm" else "cancelled"
        elif proposal["kind"] == "inbox-import":
            if choice == "confirm":
                _apply_inbox(root, run, proposal)
            elif proposal["status"] == "applying":
                raise WorkspaceStateError("Resolve the interrupted import by confirming first.")
            else:
                proposal["status"] = "cancelled"
        elif proposal["kind"] == "record":
            result = (
                changes.confirm(root, proposal["change_id"], reply="Confirm")
                if choice == "confirm"
                else changes.cancel(root, proposal["change_id"])
            )
            proposal["status"] = result["status"]
        elif proposal["kind"] == "application":
            if choice == "confirm":
                _apply_application(root, run, proposal)
            elif proposal["status"] != "applying":
                proposal["status"] = "cancelled"
            else:
                raise WorkspaceStateError("Resolve the interrupted application write by confirming first.")
        else:
            raise WorkspaceStateError("Open the proposal's review screen to make this choice.")
        save_review(root, run)
        return view(root, run)


def undo(root: Path, identifier: str) -> dict[str, Any]:
    with workspace_lock(root, "agent-review"):
        run = read(root, identifier)
        if run["status"] == "running":
            raise WorkspaceStateError("Wait for the run to finish before undoing it.")
        skipped = []
        reviewed = [(item, _review_decision(root, item)) for item in reversed(run["proposals"])]
        reviewed.sort(key=lambda pair: pair[1].get("decided_at", ""), reverse=True)
        for proposal, decision in reviewed:
            saved_review = decision.get("choice") in {"use", "keep", "accept"}
            if proposal["status"] != "applied" and not saved_review:
                continue
            try:
                if saved_review and decision.get("revision"):
                    document_review.undo_run_revision(
                        root, proposal["request_path"], proposal["review_key"], decision
                    )
                elif saved_review:
                    review.undo_run_choice(root, proposal["request_path"], proposal["review_key"], decision)
                elif proposal["kind"] == "inbox-import":
                    sources.undo_inbox_copy(root, proposal["source_entry"])
                elif proposal["kind"] == "record":
                    changes.undo(root, proposal["change_id"])
                elif proposal["kind"] == "application":
                    snapshot = proposal["snapshot"]
                    applications.write_agent_details(
                        root, snapshot["relative"], snapshot["after"], snapshot["before"], resume=True
                    )
                elif proposal["kind"] == "resume":
                    from ..studio import assistant_chat

                    result = assistant_chat.undo(root, proposal["version_id"], proposal["turn_id"])
                    if result["skipped"]:
                        skipped.append(proposal["label"])
                    if not result["undone"]:
                        continue
                elif proposal["kind"] == "file":
                    path = _path(root, proposal["output"])
                    current = _hash(_contents(path))
                    if current != proposal["sha256"]:
                        raise WorkspaceStateError("Output changed after it was saved.")
                    path.unlink()
                else:
                    continue
            except OSError, WorkspaceStateError:
                skipped.append(proposal.get("output", proposal["label"]))
                continue
            proposal["status"] = "undone"
            save_review(root, run)
        return {"run": view(root, run), "skipped": skipped}
