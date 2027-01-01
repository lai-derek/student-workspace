"""One-click application preparation: one background job per application that ends at review.

A job reuses the posting, scouts the form (`scout.py`: from the role's link to the real form,
mapping every step; Greenhouse's hosted forms keep their own reader), chooses a starting résumé,
tailors a new working version of it, drafts requested documents and answers, attaches
the résumé PDF and leaves one editable package for the student to review. Every result
is saved through the existing functions (`applications`, `drafting`, `application_drafts`,
`studio.tailoring`) as each step finishes. Preparation never confirms, fills or submits:
those stay separate actions the student takes.

The job lives in the application's folder, `.drafting/preparation.json`, written
atomically. Its worker is a thread owned by the server process, not by any request.
While it runs, the worker holds the workspace lock `preparation-run-<application ID>`,
so two jobs for one application never run at once, in this process or another. When the
app starts, a job still marked running whose lock is free was stopped by the app closing:
it becomes `interrupted` and nothing is re-run until the student retries.

The student can keep editing while a job runs. Writes go through the existing
expected-hash guards: an answer the student changed meanwhile is kept and the drafted
one becomes a recoverable suggestion; a document draft or résumé proposal the student
made meanwhile is kept and the AI one is saved on the job as a suggestion; an answer to a
preparation question is saved only while the field is still empty, as it was when asked,
otherwise the student's value stays and the answer becomes a recoverable suggestion.
Preparation never changes a confirmed package: a scan, answer or attachment that would is
refused under the drafting lock, and the step asks for review instead.

A cancelled or superseded job checks before each write and before each model call, and
stops instead of writing. The check and the write happen under the workspace lock
`preparation-write-<application ID>`, which `cancel` takes too, in any server process.
Cancelling marks the job cancelled at once: it waits for a write already under way, never
for a model call, and the worker's result from a call still in flight is discarded.
Each model request and model lookup has a 90-second deadline. The preparation-write,
application-drafting and job-state locks are released during those requests. A timeout
pauses the step and drops any eventual response. The provider may still charge for the call.

Locks are always taken in one order: the drafting or applications lock first, then
`preparation-write`, then the job's state lock. A write takes `preparation-write` only once it
holds the others, and checks the job again right before it saves, so a cancel never waits
for another write's lock.

Start, retry, answer and résumé-choice act only on the job they read: after taking the run
lock they read it again under the state lock and leave a job another server changed alone.
A résumé choice is refused while any server runs the job. Cancel, retry, answer and
résumé-choice take an optional `job_id`, the job the page showed: when the application's job
is another one (it was replaced meanwhile), the request is refused with 409 "This preparation
changed" and nothing is written. An answer checks its job again under `preparation-write`
just before it changes the package.

Drafting answers is recorded as in flight before the model call, and the package keeps a
receipt of the saved draft. The in-flight mark stays through any error after the call, so a
later run first looks for the receipt. A step found in flight without its receipt (the app
closed during the call) is not called again on its own: it fails, the job becomes
`interrupted`, and only Retry calls again. With a receipt the answers are already saved and
nothing is called. A step that runs again also re-runs the finished steps that use its
result: attaching the résumé and the package after tailoring, and the package after
documents and answers. Each started step records an input revision. Finished steps carry
a checkpoint for change detection, with hashes or bindings instead of raw answer values.
A package edit can invalidate the review without re-drafting answers. A changed tailored
résumé can invalidate its PDF without re-tailoring. Reading a job, reconnecting a provider,
or dismissing a warning does not start work.

The job remembers the résumé PDF it attached to the package (and the upload field it put it
in). When the résumé is tailored again, the new PDF takes the old one's place only while the
student has left that attachment, its upload field and the package's résumé as preparation
set them. Otherwise the student's choice stays and the step asks for review.

Routes (behind the same request checks as every other route; see `web/preparation_api.py`):

    GET  /api/applications/{id}/preparation                -> job view, or {"job": null, ...}
    POST /api/applications/{id}/preparation/start          {"source"?, "model"?} -> job view
    POST /api/applications/{id}/preparation/cancel         {"job_id"?} -> job view
    POST /api/applications/{id}/preparation/retry          {"source"?, "model"?, "job_id"?} -> job view
    POST /api/applications/{id}/preparation/answer         {"blocker_id", "value"?, "do_myself"?,
                                                            "job_id"?} -> job view
    POST /api/applications/{id}/preparation/resume-choice  {"version_id", "job_id"?} -> job view
    POST /api/applications/{id}/drafting/resume-choice/reset {"binding"} -> drafting view

    Choosing a starting résumé hands its attachment back to preparation. The drafting reset
    does that without starting a job or changing files or uploads. Send the current drafting hash
    as `binding`. A changed or confirmed package is refused.

    A `job_id` that is not the application's current job: 409 {"detail": "This preparation
    changed. Reload it and try again."}
    For a choice blocker, send the displayed label as `value` (one label per line for a
    multi-select), or use `do_myself`. The job view includes only display labels in
    `options: [{"label": "…"}]`. An invalid or ambiguous label returns 400 with the choices.
    GET  /api/applications/{id}/drafting/form-map          -> {"map": <the scout's form map> | null}
    GET  /api/preparation/settings                         -> {"auto_prepare": bool}
    POST /api/preparation/settings                         {"auto_prepare": bool}

A job view:

    {
      "job": {
        "job_id": "prep_0123456789abcdef", "application_id": "app_…",
        "status": "running" | "waiting_for_student" | "paused" | "failed" | "interrupted"
                  | "cancelled" | "ready_for_review",
        "active": true,                      # a worker is running it now
        "cancel_requested": false,           # cancelled, and its worker is still stopping
        "trigger": "automatic" | "student",
        "run_trigger": "automatic" | "student" | "retry" | "answer" | "resume_choice",
        "created_at": "…", "updated_at": "…",
        "based_on": {"application_updated_at": "…", "posting_sha256": "…" | null,
                     "package_hash": "…" | null},
        "ai": {"source": "chatgpt" | "api_key" | "claude" | "gemini", "model": "…"} | null,
        "paused": {…failure, "steps": ["tailor", …]} | null,
        "error": {…failure, "step": "form_scan"} | null,
        "resume": {"available": true, "steps": ["answers", "package"], "count": 2,
                   "paid_calls_expected": 1, "reason": "provider_error"},
        "progress": {"done": 5, "total": 8},
        "steps": [{"id": "posting", "title": "Use the posting", "ai": false,
                   "status": "pending" | "running" | "done" | "skipped" | "blocked" | "paused"
                             | "failed" | "stale",
                   "message": "…", "needs_review": false, "produced": {…},
                   "input_revision": {…} | null, "failure": {…failure} | null,
                   "started_at": "…" | null, "finished_at": "…" | null}, …],
        "blockers": [{"id": "field:<field id>", "kind": "question", "field_id": "…",
                      "label": "…", "message": "…", "resolved": false,
                      "resolution": null | "answered" | "do_myself"},
                     {"id": "resume", "kind": "resume", …}],
        "questions": [ …the unresolved blockers… ],
        "links": {"resume_version": {"version_id", "label"} | null, "resume_pdf": "applications/…pdf"
                  | null, "document": {"title", "origin"} | null, "package_hash": "…" | null,
                  "answers": 4, "unscanned": false}
      },
      "auto_prepare": true,
      "ai_connected": true
    }

The application list and detail carry `preparation`: {"job_id", "status", "progress",
"questions", "updated_at"} or null. It is one small file read, with no model calls.

A failure is {"reason", "message", "actions", "retry_after"}. Shared reasons are
`provider_error`, `usage_limit`, `sign_in_expired`, `disconnected`, `bad_source`,
and `empty_result`. `workspace_error` covers local failures. The form scout pauses with
`needs_sign_in`, `human_check`, `needs_code` (the student does it in the browser window the scout
left open) or `call_limit` (its model-call budget is used); their action is `continue`, which is
the Retry route. `actions` is an array of
`retry`, `reconnect`, `open_workspace`, `fill_myself`, and `edit_source` IDs.
`retry_after` is a provider-supplied delay in seconds or null. `error.step` can be absent
for a job-level error. Non-blocking source failures can coexist with drafts ready for review.
The same failures appear under `failure` and `evaluation.failure` on collection status,
and under `evaluation_failure` on Home. Evaluation failure leaves collected picks visible.

`resume.steps` lists work in execution order and includes a finished step that needs to
be refreshed. `paid_calls_expected` counts AI steps expected to call the provider from
current inputs. A step can issue more than one request, and a refreshed source can uncover
new work. `resume.reason` is the last pause reason or null, including `missing_answer`,
`missing_resume`, `interrupted`, and `cancelled`. Use the existing Retry route with the
displayed `job_id` when `resume.available` is true. Older job files gain step revisions as
steps next run.
"""

from __future__ import annotations

import re
import secrets
import sqlite3
import threading
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager, suppress
from dataclasses import dataclass, field
from functools import cached_property, partial
from pathlib import Path
from typing import Any, cast

from . import application_drafts, applications, changes, drafting, form_map, form_scan, readiness, scout
from .agent import model_choice
from .agent import posting as posting_reader
from .agent.connections import connected
from .agent.failures import (
    Failure,
    Reason,
    bounded_call,
    choice_failure,
    failure,
    provider_failure,
)
from .agent.provider import Provider, ProviderError
from .agent.runs import Run
from .state import (
    STATE_DIR,
    WorkspaceStateError,
    atomic_json,
    counted,
    read_json,
    require_object,
    require_workspace,
    secure_workspace_path,
    utc_now,
    workspace_lock,
)
from .studio import tailoring
from .studio.db import DB_RELATIVE
from .studio.store import Studio
from .studio.usage import resume_label

SCHEMA_VERSION = "1.0"
JOB_FILE = "preparation.json"
JOB_ID = re.compile(r"prep_[0-9a-f]{16}")
STATE_LOCK = "application-preparation"
# Off only when the student turns it off. Tests switch the default off so other features'
# tests don't start background work; they turn it on where it is under test.
AUTO_PREPARE_DEFAULT = True
STEPS: tuple[tuple[str, str, bool], ...] = (
    ("posting", "Use the posting", False),
    ("form_scan", "Scan the application form", False),
    ("resume_choice", "Choose a starting résumé", False),
    ("tailor", "Tailor a new résumé version", True),
    ("documents", "Draft requested documents", True),
    ("answers", "Draft answers", True),
    ("attach", "Attach the résumé PDF", False),
    ("package", "Save the package for review", False),
)
STATUSES = (
    "running",
    "waiting_for_student",
    "paused",
    "failed",
    "interrupted",
    "cancelled",
    "ready_for_review",
)
STEP_STATUSES = ("pending", "running", "done", "skipped", "blocked", "paused", "failed", "stale")
FINISHED = frozenset({"done", "skipped"})
# The steps that use a step's result: when it runs again, they run again after it.
DEPENDENTS: dict[str, tuple[str, ...]] = {
    "form_scan": ("documents", "answers", "attach"),
    "resume_choice": ("tailor",),
    "tailor": ("attach",),
    "documents": ("package",),
    "answers": ("package",),
    "attach": ("package",),
}
_DOCUMENT = re.compile(
    r"\b(?:cover\s*letter|letter of (?:interest|motivation|intent)|motivation letter)\b", re.I
)
DOCUMENT_INSTRUCTION = (
    "Write a one-page cover letter for this application from supported facts in the workspace."
)
PROVIDER_TIMEOUT = 90.0
UNKNOWN_ANSWERS = (
    "Drafting answers stopped before its result was recorded, and it may have finished. "
    "Select Retry to draft the missing answers again."
)
CONFIRMED_PACKAGE = "You already confirmed this package. Edit it on the application page."
BUSY = "Preparation is still running. Change the starting résumé when it finishes, or cancel it."
CHANGED = "This preparation changed. Reload it and try again."
KEPT_ATTACHMENT = (
    "Saved the new résumé PDF in the application folder. You changed the package's résumé "
    "attachment, so your choice was kept: check which résumé the package sends."
)


class PreparationStopped(WorkspaceStateError):
    """The job was cancelled or replaced, so it stops before writing anything else."""


class PreparationChanged(WorkspaceStateError):
    """The student acted on a job that is no longer the application's job. Nothing was written."""

    def __init__(self) -> None:
        super().__init__(CHANGED)


def _same_job(job: dict[str, Any] | None, job_id: str | None) -> None:
    """Refuse a control meant for another job than this one (`job_id` None: any job)."""
    if job_id is not None and (job is None or job["job_id"] != job_id):
        raise PreparationChanged


class _Paused(Exception):
    """AI is unavailable for this run; the step is paused."""


class _Stale(Exception):
    """The job changed since it was read, so a control leaves it alone."""


def _identity(job: dict[str, Any] | None) -> tuple[str, str, str] | None:
    return None if job is None else (job["job_id"], str(job.get("attempt")), job["status"])


@dataclass
class Outcome:
    status: str
    message: str
    produced: dict[str, Any] = field(default_factory=dict)
    needs_review: bool = False
    blockers: list[dict[str, Any]] | None = None
    failure: Failure | None = None


# ---------- settings ----------


def auto_prepare_enabled(root: Path) -> bool:
    _root, metadata = require_workspace(root)
    custom = metadata.get("custom")
    setting = custom.get("context") if isinstance(custom, dict) else None
    value = setting.get("auto_prepare_applications") if isinstance(setting, dict) else None
    return value if isinstance(value, bool) else AUTO_PREPARE_DEFAULT


def set_auto_prepare(root: Path, enabled: bool) -> bool:
    """Record the student's choice in workspace.json, keeping its other settings."""
    root, _metadata = require_workspace(root)
    with changes._lock(root):
        path = root / STATE_DIR / "workspace.json"
        metadata = read_json(path, {})
        settings = metadata.setdefault("custom", {}).setdefault("context", {})
        require_object(settings, "workspace custom.context")["auto_prepare_applications"] = bool(enabled)
        atomic_json(path, metadata)
    return bool(enabled)


# ---------- the job file ----------


def _job_path(root: Path, application: dict[str, Any]) -> Path:
    folder = applications.application_folder(root, application["path"])
    return secure_workspace_path(root, folder, folder / ".drafting" / JOB_FILE, "preparation job")


def _read_job(root: Path, application: dict[str, Any]) -> dict[str, Any] | None:
    job = read_json(_job_path(root, application), {})
    if not job:
        return None
    if job.get("schema_version") != SCHEMA_VERSION or not JOB_ID.fullmatch(str(job.get("job_id", ""))):
        raise WorkspaceStateError("The preparation record can't be read. Start preparation again.")
    return job


def _missing_files(root: Path, job: dict[str, Any]) -> list[str]:
    """Required uploads other than the résumé that still have no file, once the rest is ready."""
    if job["status"] != "ready_for_review":
        return []
    try:
        package = drafting.saved(root, job["application_id"])["package"] or {}
    except WorkspaceStateError:
        return []
    uploads = package.get("uploads", {})
    return [
        field["label"].strip(" *\n")
        for field in package.get("fields", [])
        if field["kind"] == "file"
        and field.get("required")
        and not field.get("resume_upload")
        and not any(field.get(key) for key in ("hidden", "offscreen", "disabled", "voluntary", "never_held"))
        and not uploads.get(field["id"])
    ]


def _form_unread(root: Path, job: dict[str, Any]) -> bool:
    """Whether the form couldn't be read, so there is no package to review yet."""
    if job["status"] != "ready_for_review" or not _step(job, "form_scan").get("failure"):
        return False
    try:
        return drafting.saved(root, job["application_id"])["package"] is None
    except WorkspaceStateError:
        return False


def _is_confirmed(root: Path, job: dict[str, Any]) -> bool:
    """Whether the student confirmed the package, so filling in the form is what's left."""
    if job["status"] != "ready_for_review":
        return False
    try:
        return bool(drafting.saved(root, job["application_id"])["confirmed"])
    except WorkspaceStateError:
        return False


def _settled(root: Path, job: dict[str, Any]) -> dict[str, Any]:
    """The job as it stands once the student has answered everything on the page itself.

    Only the check for open questions was left, so there is nothing to run and nothing to ask."""
    _resolve_blockers(root, job)
    unfinished = [step for step in job["steps"] if step["status"] not in FINISHED]
    if (
        job["status"] != "waiting_for_student"
        or [step["id"] for step in unfinished] != ["package"]
        or not all(row["resolved"] for row in job["blockers"])
    ):
        return job
    package = {**unfinished[0], "status": "done", "message": "Saved one editable package for your review."}
    return {**job, "status": "ready_for_review", "steps": [*job["steps"][:-1], package]}


def summary(root: Path, application: dict[str, Any]) -> dict[str, Any] | None:
    """The compact job status for lists. Questions answered since are looked up in the form."""
    try:
        path = root.joinpath(*application["path"].split("/"), ".drafting", JOB_FILE)
        if not path.is_file():
            return None
        job = _read_job(root, application)
    except WorkspaceStateError, OSError, KeyError:
        return None
    if job is None:
        return None
    job = _settled(root, job)
    if job["status"] != "running" and application.get("status") not in {"not-started", "in-progress"}:
        return None  # Sent or closed: whatever its preparation still asked no longer needs the student.
    files = _missing_files(root, job)
    return {
        "job_id": job["job_id"],
        "status": "waiting_for_student" if files or _form_unread(root, job) else job["status"],
        "files": len(files),
        "confirmed": _is_confirmed(root, job),
        "progress": _progress(job),
        "questions": sum(
            1 for row in job.get("blockers", []) if row["kind"] == "question" and not row.get("resolved")
        ),
        "updated_at": job["updated_at"],
    }


def _progress(job: dict[str, Any]) -> dict[str, int]:
    return {
        "done": sum(1 for step in job["steps"] if step["status"] in FINISHED),
        "total": len(job["steps"]),
    }


def _new_job(application: dict[str, Any], trigger: str, package_hash: str | None) -> dict[str, Any]:
    now = utc_now()
    posting = application.get("posting") or {}
    return {
        "schema_version": SCHEMA_VERSION,
        "job_id": "prep_" + secrets.token_hex(8),
        "application_id": application["application_id"],
        "status": "running",
        "attempt": secrets.token_hex(8),
        "trigger": trigger,
        "run_trigger": trigger,
        "created_at": now,
        "updated_at": now,
        "based_on": {
            "application_updated_at": application["updated_at"],
            "posting_sha256": applications.posting_digest(posting.get("text")),
            "package_hash": package_hash,
        },
        "ai": None,
        "resume_choice": None,
        # The résumé PDF preparation put in the package: {"path", "field_id"} or None.
        "auto_attach": None,
        "cancel_requested": False,
        "paused": None,
        "last_pause_reason": None,
        "error": None,
        "blockers": [],
        "suggestions": [],
        "steps": [
            {
                "id": identifier,
                "title": title,
                "ai": ai,
                "status": "pending",
                "message": "",
                "needs_review": False,
                "produced": {},
                "started_at": None,
                "finished_at": None,
                "input_revision": None,
            }
            for identifier, title, ai in STEPS
        ],
    }


def _step(job: dict[str, Any], identifier: str) -> dict[str, Any]:
    return next(step for step in job["steps"] if step["id"] == identifier)


def _open_questions(package: dict[str, Any]) -> set[str]:
    """Fields the student still has to answer, by the same rule that decides if the package may be sent."""
    return {
        issue["field"]
        for issue in readiness.package_issues(package)
        if issue["severity"] == "blocking" and issue["action"] == "answer"
    }


def _resolve_blockers(root: Path, job: dict[str, Any], *, include_options: bool = False) -> None:
    """Mark question blockers answered when the package now holds an answer. Reads only."""
    questions = [row for row in job["blockers"] if row["kind"] == "question"]
    if not questions:
        return
    try:
        package = drafting.saved(root, job["application_id"])["package"] or {}
    except WorkspaceStateError:
        return
    still_open = _open_questions(package)
    fields = {field["id"]: field for field in package.get("fields", [])} if include_options else {}
    for row in questions:
        if row["field_id"] not in still_open and not row["resolved"]:
            row.update(resolved=True, resolution="answered")
        elif row["field_id"] in still_open and row["resolved"]:
            row.update(resolved=False, resolution=None)
        field = fields.get(row["field_id"])
        if field and field.get("options"):
            row["options"] = [{"label": label} for label in _choice_labels(field)]


def _choice_labels(field: dict[str, Any]) -> list[str]:
    return [item["label"] for item in drafting._choice_options(field) if item["label"]]


def _links(job: dict[str, Any]) -> dict[str, Any]:
    tailor = _step(job, "tailor")["produced"]
    attach = _step(job, "attach")["produced"]
    documents = _step(job, "documents")["produced"]
    answers = _step(job, "answers")["produced"]
    package = _step(job, "package")["produced"]
    scan = _step(job, "form_scan")["produced"]
    return {
        "resume_version": (
            {"version_id": tailor["version_id"], "label": tailor.get("label")}
            if tailor.get("version_id")
            else None
        ),
        "resume_pdf": attach.get("path"),
        "document": documents.get("document"),
        "package_hash": package.get("package_hash"),
        "answers": answers.get("answered", 0),
        "unscanned": bool(scan.get("unscanned")),
    }


class _Inputs:
    """Read the target revisions needed by a step or a resume plan."""

    def __init__(self, root: Path, job: dict[str, Any]) -> None:
        self.root = root
        self.job = job
        self.identifier = job["application_id"]
        self.application = applications.find_application(root, self.identifier)
        self.posting = applications.posting_digest((self.application.get("posting") or {}).get("text"))

    @cached_property
    def drafting(self) -> dict[str, Any]:
        return drafting.read(self.root, self.identifier)

    @cached_property
    def package(self) -> dict[str, Any]:
        return self.drafting["package"] or {}

    @cached_property
    def document(self) -> dict[str, Any]:
        return application_drafts.get(self.root, self.identifier)["document"] or {}

    @cached_property
    def proposal(self) -> dict[str, Any]:
        return tailoring.read(self.root, self.identifier, include_starting_points=False)

    def version_hash(self, identifier: str | None) -> str | None:
        if identifier is None or not (self.root / DB_RELATIVE).is_file():
            return None
        try:
            with Studio(self.root) as studio:
                return drafting.digest(studio.version(identifier))
        except WorkspaceStateError:
            return None

    def revision(self, step: str) -> dict[str, Any]:
        scan = (
            {key: self.package.get(key) for key in ("url", "scanned_at")}
            if step in {"form_scan", "attach"}
            else {}
        )
        if step == "posting":
            return {"posting_sha256": self.posting, "link": self.application["link"]}
        if step == "form_scan":
            return {"link": self.application["link"], "scan": scan}
        if step == "resume_choice":
            linked = (self.application.get("resume") or {}).get("version_id")
            tailored = self.job.get("auto_linked_resume") or _step(self.job, "tailor")["produced"].get(
                "version_id"
            )
            if tailored and linked == tailored:
                linked = (_step(self.job, step).get("input_revision") or {}).get("linked_resume")
            return {
                "choice": self.job.get("resume_choice"),
                "linked_resume": linked,
                "pinned": [row["id"] for row in _pinned(self.root)],
            }
        if step == "tailor":
            produced = _step(self.job, step)["produced"]
            chosen = _step(self.job, "resume_choice")["produced"]
            starter = produced.get("starting_point") or chosen.get("version_id")
            proposal = self.proposal["proposal"] or {}
            return {
                "posting_sha256": self.posting,
                "version_id": starter,
                "version_sha256": self.version_hash(starter),
                "proposal_binding": self.proposal["binding"],
                "saved_version": (proposal.get("saved") or {}).get("version"),
            }
        if step == "documents":
            return {
                "posting_sha256": self.posting,
                "requested": _document_requested(self.application, self.package),
                "document_sha256": drafting.digest(self.document) if self.document else None,
            }
        if step == "answers":
            return {
                "posting_sha256": self.posting,
                "package_hash": self.drafting["hash"],
                "fields_sha256": drafting.digest(self.package.get("fields", [])),
                "answers": {
                    key: drafting.digest(value)
                    for key, value in self.package.get("answers", {}).items()
                    if value
                },
            }
        if step == "attach":
            version_id = _step(self.job, "tailor")["produced"].get("version_id")
            return {"version_id": version_id, "version_sha256": self.version_hash(version_id), "scan": scan}
        return {"package_hash": self.drafting["hash"], "confirmed": self.drafting["confirmed"]}


def _document_requested(application: dict[str, Any], package: dict[str, Any]) -> bool:
    return any(
        _DOCUMENT.search(" ".join([row.get("label", ""), row.get("description", "")]))
        for row in package.get("fields", [])
    ) or bool(_DOCUMENT.search((application.get("posting") or {}).get("text") or ""))


def _missing_answers(package: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        row
        for row in package.get("fields", [])
        if (
            drafting._draftable(row)
            or (drafting._available(row) and (row["private"] or row.get("needs_label")))
        )
        and row["id"] not in package.get("answers", {})
    ]


def _answer_call_needed(package: dict[str, Any]) -> bool:
    return any(drafting._labelable(row) for row in package.get("fields", [])) or any(
        drafting._draftable(row) for row in _missing_answers(package)
    )


def _answers_need_model(inputs: _Inputs) -> bool:
    if not _missing_answers(inputs.package) or not _answer_call_needed(inputs.package):
        return False
    checked = _step(inputs.job, "answers").get("checked_revision")
    if checked is None:
        return True
    return (
        inputs.posting != checked["posting_sha256"]
        or drafting.digest(inputs.package.get("fields", [])) != checked["fields_sha256"]
    )


def _changed(inputs: _Inputs, step: dict[str, Any]) -> bool:
    identifier = step["id"]
    before = step.get("checked_revision") or step.get("input_revision")
    if before is None:  # Older jobs have only the output bindings.
        if identifier == "posting" and step["produced"].get("posting_sha256"):
            return inputs.posting != step["produced"]["posting_sha256"]
        if identifier == "package" and step["produced"].get("package_hash"):
            return inputs.drafting["hash"] != step["produced"]["package_hash"]
        return False
    now = inputs.revision(identifier)
    if identifier == "answers":
        return (
            before["fields_sha256"] != now["fields_sha256"]
            or bool(before["answers"].keys() - now["answers"].keys())
            or (before["posting_sha256"] != now["posting_sha256"] and _answer_call_needed(inputs.package))
        )
    if identifier == "documents" and inputs.document:
        return False  # A letter that's here is kept, also after the student edits or attaches it.
    if identifier == "attach":
        path = step["produced"].get("path")
        if (
            path
            and not secure_workspace_path(
                inputs.root, inputs.root, inputs.root / path, "résumé PDF"
            ).is_file()
        ):
            return True
    return before != now


def _can_reuse_proposal(inputs: _Inputs, *, choose_new_starter: bool = False) -> bool:
    proposal = inputs.proposal["proposal"]
    if not proposal or choose_new_starter:
        return False
    starter = _step(inputs.job, "resume_choice")["produced"].get("version_id")
    return (
        proposal["posting_hash"]
        == drafting.digest((inputs.application.get("posting") or {}).get("text") or "")
        and (starter is None or proposal["starting_point"] == starter)
        and proposal.get("starting_point_hash") == inputs.version_hash(proposal["starting_point"])
    )


def _preserve_proposal(inputs: _Inputs) -> bool:
    # A saved binding here refers to the last proposal this step successfully processed.
    step = _step(inputs.job, "tailor")
    previous = (step.get("checked_revision") or {}).get("proposal_binding")
    current = inputs.proposal["binding"]
    return bool(previous and current and current != previous)


def _with_dependents(steps: set[str]) -> set[str]:
    result = set(steps)
    waiting = list(steps)
    while waiting:
        for dependent in DEPENDENTS.get(waiting.pop(), ()):
            if dependent not in result:
                result.add(dependent)
                waiting.append(dependent)
    return result


def _job_gone(job: dict[str, Any]) -> bool:
    return bool(_step(job, "form_scan")["produced"].get("gone"))


def _resume_plan(
    inputs: _Inputs, *, active: bool = False, reset: tuple[str, ...] = (), include_stale: bool = True
) -> tuple[dict[str, Any], set[str]]:
    """Plan a resume. Without `include_stale`, finished steps an edit made stale are left for the
    student's Resume, so saving an answer never starts AI steps the student was not shown."""
    job = inputs.job
    stale = {
        step["id"]
        for step in job["steps"]
        if not active and step["status"] in FINISHED and _changed(inputs, step)
    }
    unfinished = {step["id"] for step in job["steps"] if step["status"] not in FINISHED}
    source_failures = {
        step["id"] for step in job["steps"] if (step.get("failure") or {}).get("reason") == "bad_source"
    }
    again = unfinished | (stale if include_stale else set()) | set(reset) | source_failures
    # A retry of a failed posting read may produce a posting where there was none.
    if "posting" in source_failures:
        again.update(("tailor", "documents", "answers"))
    if _job_gone(job):  # Nothing after the form was done.
        again.add("resume_choice")
    again = _with_dependents(again)
    steps = [identifier for identifier, _title, _ai in STEPS if identifier in again]
    # Only the student can move these on. A form or posting that couldn't be read can be read again,
    # and a starting résumé may have been saved since.
    pinned = bool(_pinned(inputs.root))
    waiting_for_answer = (
        job["status"] == "waiting_for_student"
        and not stale
        and not source_failures
        and any(not row["resolved"] and not (row["kind"] == "resume" and pinned) for row in job["blockers"])
    )
    confirmed = bool(inputs.drafting["confirmed"])
    choice = job.get("resume_choice") or {}
    answer_step = _step(job, "answers")
    in_flight = answer_step["produced"].get("in_flight")
    received = (
        in_flight
        and (drafting.answer_receipt(inputs.root, inputs.identifier) or {}).get("run_id") == in_flight
    )
    predicted = {
        "tailor": (
            "tailor" in again
            and not choice.get("do_myself")
            and pinned
            and not _preserve_proposal(inputs)
            and not _can_reuse_proposal(inputs, choose_new_starter="resume_choice" in stale)
        ),
        "documents": (
            "documents" in again
            and not inputs.document
            and _document_requested(inputs.application, inputs.package)
        ),
        "answers": ("answers" in again and not confirmed and not received and _answers_need_model(inputs)),
    }
    reason = job.get("last_pause_reason") or (job.get("paused") or {}).get("reason")
    if reason == "no_provider":
        reason = "disconnected"
    return {
        "available": bool(steps) and not active and not waiting_for_answer and not confirmed,
        "steps": steps,
        "count": len(steps),
        "paid_calls_expected": sum(predicted.values()),
        "reason": reason
        or (job["status"] if job["status"] in {"cancelled", "interrupted", "failed"} else None),
    }, _with_dependents(stale) - unfinished


def view(root: Path, job: dict[str, Any], *, active: bool) -> dict[str, Any]:
    hidden = {
        "attempt",
        "schema_version",
        "auto_attach",
        "auto_linked_resume",
        "student_attachment",
        "last_pause_reason",
    }
    if not active:
        job = _settled(root, {**job, "blockers": [dict(row) for row in job["blockers"]]})
    shown = {key: value for key, value in job.items() if key not in hidden}
    shown["blockers"] = [dict(row) for row in job["blockers"]]
    _resolve_blockers(root, shown, include_options=True)
    shown["questions"] = [row for row in shown["blockers"] if not row["resolved"]]
    shown.setdefault("run_trigger", job["trigger"])
    if paused := shown.get("paused"):
        reason: Reason = "disconnected" if paused["reason"] == "no_provider" else paused["reason"]
        shown["paused"] = {**failure(reason), **paused, "reason": reason}
    if isinstance(shown.get("error"), str):
        shown["error"] = {**failure("workspace_error"), "message": shown["error"]}
    job_for_plan = {**job, "blockers": shown["blockers"]}
    try:
        shown["resume"], stale = _resume_plan(_Inputs(root, job_for_plan), active=active)
    except WorkspaceStateError, sqlite3.Error, OSError:
        # An unreadable draft or résumé store must not hide the job and its controls.
        shown["resume"], stale = (
            {
                "available": False,
                "steps": [],
                "count": 0,
                "paid_calls_expected": 0,
                "reason": None,
            },
            set(),
        )
    shown["steps"] = [
        {
            "input_revision": None,
            "failure": None,
            **{key: value for key, value in step.items() if key != "checked_revision"},
            "status": "stale" if not active and step["id"] in stale else step["status"],
        }
        for step in job["steps"]
    ]
    shown["progress"] = _progress(shown)
    shown["active"] = active
    shown["cancel_requested"] = bool(job.get("cancel_requested")) and active
    shown["links"] = _links(job)
    shown["missing_files"] = _missing_files(root, job)
    if shown["missing_files"] or _form_unread(root, job):
        shown["status"] = "waiting_for_student"
    return shown


# ---------- the guarded provider ----------


class _Guarded:
    """The provider, refusing each call once the job was cancelled or replaced."""

    def __init__(self, provider: Provider, guard: Callable[[], None]) -> None:
        self._provider = provider
        self._guard = guard

    def status(self) -> dict[str, Any]:
        return self._provider.status()

    def models(self, source: str) -> list[str]:
        self._guard()
        return bounded_call(lambda: self._provider.models(source), PROVIDER_TIMEOUT)

    def respond(self, source: str, body: dict[str, Any]) -> dict[str, Any]:
        self._guard()
        return bounded_call(lambda: self._provider.respond(source, body), PROVIDER_TIMEOUT)


def _fetch_posting(root: Path, url: str) -> dict[str, Any]:
    """Read a role link's page locally, without AI (Opportunity Discovery's reader)."""
    return posting_reader._fetch(root, url)


# ---------- the manager ----------


_MANAGERS: dict[str, Preparations] = {}
_MANAGERS_LOCK = threading.Lock()


def manager_for(root: Path) -> Preparations:
    """The one manager for this workspace in this process."""
    resolved, _metadata = require_workspace(root)
    with _MANAGERS_LOCK:
        key = str(resolved).casefold()
        if key not in _MANAGERS:
            _MANAGERS[key] = Preparations(resolved)
        return _MANAGERS[key]


class Preparations:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.provider = Provider(root)
        self._lock = threading.RLock()
        self._threads: dict[str, threading.Thread] = {}
        self._stops: dict[str, threading.Event] = {}

    def write_lock(self, application_id: str) -> AbstractContextManager[None]:
        """Held by the worker from its last check through a write, and by `cancel`.

        A workspace lock, so it holds across server processes: a cancel either comes before
        the check, which then stops the write, or after the write has finished. Never held
        during a model call.
        """
        return workspace_lock(self.root, f"preparation-write-{application_id}")

    # ----- reading -----

    def active(self, application_id: str) -> bool:
        thread = self._threads.get(application_id)
        return bool(thread and thread.is_alive())

    def get(self, application_id: str) -> dict[str, Any]:
        status = self.provider.status()
        # On Windows an application record can be briefly unreadable during replacement.
        # Take the same lock as application writers while resolving the job and its inputs.
        with workspace_lock(self.root, applications.FOLDER):
            application = applications.find_application(self.root, application_id)
            job = _read_job(self.root, application)
            return {
                "job": None if job is None else view(self.root, job, active=self.active(application_id)),
                "auto_prepare": auto_prepare_enabled(self.root),
                "ai_connected": bool(connected(status)),
            }

    def wait(self, application_id: str, timeout: float = 120.0) -> None:
        """Wait for the worker to finish (tests and shutdown)."""
        thread = self._threads.get(application_id)
        if thread is not None:
            thread.join(timeout)

    # ----- writing the job file -----

    def _change(
        self, application: dict[str, Any], change: Callable[[dict[str, Any]], None], *, attempt: str | None
    ) -> dict[str, Any]:
        """Read, change and save the job under the state lock. With `attempt`, only that run may write."""
        with workspace_lock(self.root, STATE_LOCK):
            job = _read_job(self.root, application)
            if job is None or (attempt is not None and job.get("attempt") != attempt):
                raise PreparationStopped("This preparation was replaced.")
            change(job)
            job["updated_at"] = utc_now()
            atomic_json(_job_path(self.root, application), job)
            return job

    # ----- starting -----

    def auto_start(self, application_id: str, *, source: str | None = None, model: str | None = None) -> None:
        """Start preparation after an application is created, if AI is connected and it is on."""
        status = self.provider.status()
        if not auto_prepare_enabled(self.root) or not connected(status):
            return
        self.start(application_id, trigger="automatic", source=source, model=model)

    def start(
        self,
        application_id: str,
        *,
        trigger: str = "student",
        source: str | None = None,
        model: str | None = None,
    ) -> dict[str, Any]:
        """Start one job, or return the one there is. A cancelled job is replaced by a new one."""
        with self._lock:
            application = applications.find_application(self.root, application_id)
            existing = _read_job(self.root, application)
            if existing is not None and existing["status"] != "cancelled":
                return self.get(application_id)
            run_lock = self._run_lock(application_id)
            if run_lock is None:
                return self.get(application_id)
            try:
                view_now = drafting.read(self.root, application_id)
                job = _new_job(application, trigger, view_now["hash"])
                # The default as it is now: a later change affects the next run, not this one.
                job["ai_preference"] = model_choice.preference(self.root)
                if source and model:
                    job["ai"] = {"source": source, "model": model, "origin": "run"}
                with workspace_lock(self.root, STATE_LOCK):
                    # Another server may have started, run or replaced a job since it was read.
                    stale = _identity(_read_job(self.root, application)) != _identity(existing)
                    if not stale:
                        atomic_json(_job_path(self.root, application), job)
            except BaseException:
                run_lock.__exit__(None, None, None)
                raise
            if stale:
                run_lock.__exit__(None, None, None)
                return self.get(application_id)
            self._launch(application, job["attempt"], run_lock)
            return self.get(application_id)

    def retry(
        self,
        application_id: str,
        *,
        source: str | None = None,
        model: str | None = None,
        job_id: str | None = None,
    ) -> dict[str, Any]:
        """Run again only the steps that are not done. Finished steps, and their AI calls, stay."""
        with self._lock:
            application = applications.find_application(self.root, application_id)
            job = _read_job(self.root, application)
            _same_job(job, job_id)
            if job is None:
                raise WorkspaceStateError("There is no preparation to retry. Start one first.")
            # A job marked running with no worker here is continued only if no other process
            # holds its run lock (`_continue` checks).
            if self.active(application_id):
                return self.get(application_id)
            return self._continue(
                application,
                source=source,
                model=model,
                expect=_identity(job),
                explicit=True,
                job_id=job_id,
            )

    def _continue(
        self,
        application: dict[str, Any],
        *,
        source: str | None = None,
        model: str | None = None,
        reset: tuple[str, ...] = (),
        expect: tuple[str, str, str] | None = None,
        resume_choice: str | None = None,
        busy: str | None = None,
        explicit: bool = False,
        job_id: str | None = None,
    ) -> dict[str, Any]:
        """Run the steps that are not finished, with the steps in `reset` and their dependents.

        With `expect`, only the job that was read is continued. With `job_id`, another job
        raises `PreparationChanged`. With `busy`,
        a job another server is running raises it. `explicit` is the student's Retry: only it
        calls again a model call whose outcome is unknown.
        """
        application_id = application["application_id"]
        run_lock = self._run_lock(application_id)
        if run_lock is None:
            if busy is not None:
                raise WorkspaceStateError(busy)
            return self.get(application_id)
        attempt = secrets.token_hex(8)

        def change(job: dict[str, Any]) -> None:
            _same_job(job, job_id)
            if expect is not None and _identity(job) != expect:
                raise _Stale
            if resume_choice is not None:
                job["resume_choice"] = {"version_id": resume_choice, "do_myself": False}
                for row in job["blockers"]:
                    if row["kind"] == "resume":
                        row.update(resolved=True, resolution="answered")
            for step in job["steps"]:
                if step["id"] not in plan["steps"]:
                    continue
                if step["status"] in FINISHED:
                    step["produced"] = {}
                elif explicit and step["produced"].get("in_flight"):
                    step["produced"]["retry_allowed"] = True
                step.update(status="pending", message="", needs_review=False, failure=None)
            run_trigger = "retry" if explicit else "resume_choice" if resume_choice is not None else "answer"
            job.update(
                status="running",
                attempt=attempt,
                cancel_requested=False,
                paused=None,
                error=None,
                run_trigger=run_trigger,
            )
            if source and model:
                job["ai"] = {"source": source, "model": model, "origin": "run"}
            elif explicit and (job.get("ai") or {}).get("origin") != "run":
                # A retry is a new run: it uses the default saved now, and says if that changed.
                job["ai_previous"] = job.pop("ai", None)
                job["ai_preference"] = preference_now

        preference_now = model_choice.preference(self.root) if explicit else None
        try:
            if resume_choice is not None:
                _same_job(_read_job(self.root, application), job_id)
                drafting.reset_resume_choice(
                    self.root, application_id, guard=lambda: self.write_lock(application_id)
                )
            current = _read_job(self.root, application)
            _same_job(current, job_id)
            if current is None or (expect is not None and _identity(current) != expect):
                raise _Stale
            _resolve_blockers(self.root, current)
            plan, _stale = _resume_plan(_Inputs(self.root, current), reset=reset, include_stale=explicit)
            if explicit and not plan["available"]:
                if not plan["count"]:
                    raise WorkspaceStateError(
                        "Preparation already finished. The package is ready for your review."
                    )
                if drafting.read(self.root, application_id)["confirmed"]:
                    raise WorkspaceStateError(CONFIRMED_PACKAGE)
                raise _Stale
            self._change(application, change, attempt=None)
        except _Stale:
            run_lock.__exit__(None, None, None)
            return self.get(application_id)
        except BaseException:
            run_lock.__exit__(None, None, None)
            raise
        self._launch(application, attempt, run_lock)
        return self.get(application_id)

    def _run_lock(self, application_id: str) -> AbstractContextManager[None] | None:
        lock = workspace_lock(self.root, f"preparation-run-{application_id}", wait=0)
        try:
            lock.__enter__()
        except WorkspaceStateError:
            return None
        return lock

    def _launch(
        self, application: dict[str, Any], attempt: str, run_lock: AbstractContextManager[None]
    ) -> None:
        application_id = application["application_id"]
        stop = threading.Event()
        self._stops[application_id] = stop

        def work() -> None:
            try:
                _Worker(self, application_id, attempt, stop).run()
            finally:
                run_lock.__exit__(None, None, None)

        thread = threading.Thread(target=work, name=f"prepare-{application_id}", daemon=True)
        self._threads[application_id] = thread
        thread.start()

    # ----- the student's controls -----

    def cancel(self, application_id: str, *, job_id: str | None = None) -> dict[str, Any]:
        """Cancel now. Nothing the job hasn't saved yet is written, and no step runs after this.

        A new attempt ID ends the worker's right to write; the write lock makes sure no write it
        already checked, in any server process, is still under way when this returns. It does
        not wait for other applications' drafting work. Only the job that was read (or
        `job_id`) is cancelled: one that replaced it meanwhile raises `PreparationChanged`.
        """
        with self._lock:
            application = applications.find_application(self.root, application_id)
            job = _read_job(self.root, application)
            _same_job(job, job_id)
            if job is None:
                raise WorkspaceStateError("There is no preparation to cancel.")
            if job["status"] in {"ready_for_review", "cancelled"}:
                return self.get(application_id)
            target = job["job_id"]
            active = self.active(application_id)

            def stopped(job: dict[str, Any]) -> None:
                _same_job(job, target)
                if job["status"] in {"ready_for_review", "cancelled"}:
                    return  # It finished meanwhile.
                for step in job["steps"]:
                    if step["status"] == "running":
                        step.update(status="pending", message="Cancelled before this step finished.")
                job.update(
                    status="cancelled",
                    cancel_requested=active,
                    attempt=secrets.token_hex(8),
                    last_pause_reason="cancelled",
                )

            with self.write_lock(application_id):
                self._change(application, stopped, attempt=None)
            if active:
                self._stops[application_id].set()
            scout.release_application(self.root, application_id)
            return self.get(application_id)

    def answer(
        self,
        application_id: str,
        blocker_id: str,
        *,
        value: str | None = None,
        do_myself: bool = False,
        job_id: str | None = None,
    ) -> dict[str, Any]:
        """Supply a missing fact for a required question, or keep it for the student to do.

        Only the job that was read (or `job_id`) is answered. It is checked again under the
        write lock just before the package changes, and again before the job does: a job that
        replaced it raises `PreparationChanged` and nothing is written.
        """
        with self._lock:
            application = applications.find_application(self.root, application_id)
            job = _read_job(self.root, application)
            _same_job(job, job_id)
            if job is None:
                raise WorkspaceStateError("There is no preparation for this application.")
            blocker = next((row for row in job["blockers"] if row["id"] == blocker_id), None)
            if blocker is None:
                raise WorkspaceStateError("That question isn't part of this preparation.")
            if not do_myself and not (isinstance(value, str) and value.strip()):
                raise WorkspaceStateError("Enter an answer, or choose to do this yourself.")
            if blocker["kind"] != "question" and not do_myself:
                raise WorkspaceStateError("Choose a starting résumé, or choose to prepare it yourself.")
            target = job["job_id"]

            @contextmanager
            def still_this_job() -> Iterator[None]:
                with self.write_lock(application_id):
                    current = _read_job(self.root, application)
                    _same_job(current, target)
                    assert current is not None
                    if not any(row["id"] == blocker_id for row in current["blockers"]):
                        raise PreparationChanged
                    yield

            if blocker["kind"] == "question":
                _save_answer(
                    self.root,
                    application_id,
                    blocker["field_id"],
                    value,
                    do_myself=do_myself,
                    guard=still_this_job,
                )
            resolution = "do_myself" if do_myself else "answered"

            def change(job: dict[str, Any]) -> None:
                _same_job(job, target)
                for row in job["blockers"]:
                    if row["id"] == blocker_id:
                        row.update(resolved=True, resolution=resolution)
                if blocker["kind"] == "resume":
                    job["resume_choice"] = {"version_id": None, "do_myself": True}

            job = self._change(application, change, attempt=None)
            _resolve_blockers(self.root, job)
            # While the job runs, its worker picks the answer up before it finishes. A job
            # already waiting continues now; its worker, if any, is only exiting.
            if job["status"] == "waiting_for_student" and all(row["resolved"] for row in job["blockers"]):
                self.wait(application_id, timeout=10.0)
                return self._continue(application, expect=_identity(job), job_id=target)
            return self.get(application_id)

    def choose_resume(
        self, application_id: str, version_id: str, *, job_id: str | None = None
    ) -> dict[str, Any]:
        """Tailor from another starting résumé: only the résumé steps run again.

        The choice is saved together with the reset, under the run lock, so it is refused
        while any server runs the job instead of being saved where the running job won't see it.
        The exception is a running job that already asks for the résumé: like an answer, the
        choice is saved for its worker, which runs the blocked résumé steps before it finishes.
        With `job_id`, another job raises `PreparationChanged`.
        """
        with self._lock:
            application = applications.find_application(self.root, application_id)
            if version_id not in {row["id"] for row in _pinned(self.root)}:
                raise WorkspaceStateError("Choose one of your starting résumés.")
            existing = _read_job(self.root, application)
            _same_job(existing, job_id)
            if self.active(application_id):
                if existing is not None and self._choose_while_running(application, existing, version_id):
                    return self.get(application_id)
                # A job that just stopped leaves a worker that is only exiting.
                stored = _read_job(self.root, application)
                _same_job(stored, job_id)
                if stored is None or stored["status"] == "running":
                    raise WorkspaceStateError(BUSY)
                self.wait(application_id, timeout=10.0)
            if existing is None:
                view_now = drafting.read(self.root, application_id)
                job = _new_job(application, "student", view_now["hash"])
                with workspace_lock(self.root, STATE_LOCK):
                    if _read_job(self.root, application) is None:
                        atomic_json(_job_path(self.root, application), {**job, "status": "cancelled"})
                existing = job
            # The choice is for the job seen here, even when the client named none: one that
            # replaced it before the run lock is taken raises `PreparationChanged`.
            observed = existing["job_id"]

            return self._continue(
                application,
                reset=("resume_choice", "tailor", "attach", "package"),
                resume_choice=version_id,
                busy=BUSY,
                job_id=observed,
            )

    def _choose_while_running(
        self, application: dict[str, Any], seen: dict[str, Any], version_id: str
    ) -> bool:
        """Save the choice a running job waits for. False when it doesn't wait for one."""
        application_id = application["application_id"]
        target = seen["job_id"]

        def waits(job: dict[str, Any]) -> bool:
            return (
                job["status"] == "running"
                and not job["cancel_requested"]
                and any(row["kind"] == "resume" and not row["resolved"] for row in job["blockers"])
            )

        if not waits(seen):
            return False
        drafting.reset_resume_choice(self.root, application_id, guard=lambda: self.write_lock(application_id))
        saved = False

        def change(job: dict[str, Any]) -> None:
            nonlocal saved
            _same_job(job, target)
            if not waits(job):
                return  # It stopped meanwhile.
            job["resume_choice"] = {"version_id": version_id, "do_myself": False}
            for row in job["blockers"]:
                if row["kind"] == "resume":
                    row.update(resolved=True, resolution="answered")
            saved = True

        self._change(application, change, attempt=None)
        return saved


def _pinned(root: Path) -> list[dict[str, str]]:
    if not (root / DB_RELATIVE).is_file():
        return []
    return tailoring.options(root)


def _save_answer(
    root: Path,
    application_id: str,
    field_id: str,
    value: str | None,
    *,
    do_myself: bool,
    guard: drafting.Guard | None = None,
) -> None:
    """The student's answer to a question preparation asked, saved through the package's guards.

    It is bound to the field as it was when the question was asked, empty: if the student
    filled it on the application page meanwhile, their value stays and this answer becomes a
    recoverable suggestion. A confirmed package is never changed. `guard` is entered just
    before the package is written.
    """
    entered = drafting.STUDENT if do_myself else str(value).strip()
    for _attempt in range(3):
        current = drafting.read(root, application_id)
        package = current["package"]
        if not package:
            raise WorkspaceStateError("Scan the form before answering its questions.")
        if current["confirmed"]:
            raise WorkspaceStateError(CONFIRMED_PACKAGE)
        field = next((row for row in package["fields"] if row["id"] == field_id), None)
        if field is None:
            raise WorkspaceStateError("That question isn't on the current form. Reload it and try again.")
        text = entered
        if field.get("options") and not do_myself:
            mapped = drafting._map_choice(field, entered)
            if mapped is None:
                choices = ", ".join(_choice_labels(field))
                raise WorkspaceStateError(f"Choose an unambiguous option from the form ({choices}).")
            text = mapped
        newer = package["answers"].get(field_id)
        if newer:
            if newer != text:
                drafting.suggest(
                    root, application_id, field_id, text, "edited_during_preparation", guard=guard
                )
            return
        try:
            # The expected hash keeps the field as read (empty) until this write.
            drafting.edit(
                root,
                application_id,
                current["hash"],
                {field_id: text},
                [item["path"] for item in package["files"]],
                None,
                None,
                keep_confirmed=True,
                guard=guard,
            )
            return
        except drafting.PackageConfirmed:
            raise WorkspaceStateError(CONFIRMED_PACKAGE) from None
        except WorkspaceStateError as exc:
            if "package changed" not in str(exc):
                raise
    raise WorkspaceStateError("The package kept changing. Reload it and answer again.")


# ---------- the worker ----------


class _Worker:
    def __init__(self, manager: Preparations, application_id: str, attempt: str, stop: threading.Event):
        self.manager = manager
        self.root = manager.root
        self.application_id = application_id
        self.attempt = attempt
        self.stop = stop
        self.paused: Failure | None = None
        self.ai: tuple[str, str] | None = None
        self.provider = cast(Provider, _Guarded(manager.provider, self.guard))

    # ----- guards -----

    def guard(self) -> None:
        if self.stop.is_set():
            raise PreparationStopped("Preparation was cancelled.")
        application = applications.find_application(self.root, self.application_id)
        job = _read_job(self.root, application)
        if job is None or job.get("attempt") != self.attempt or job.get("cancel_requested"):
            raise PreparationStopped("Preparation was cancelled.")

    @contextmanager
    def guarded(self) -> Iterator[None]:
        """Check, then hold the write lock through the write, so no cancel comes in between.

        Passed as `guard` to every function preparation writes through. Each enters it after
        its own lock, just before it saves, so this lock is never held while waiting for
        another (see `Preparations.write_lock`).
        """
        with self.manager.write_lock(self.application_id):
            self.guard()
            yield

    @contextmanager
    def _guard_inputs(self, observed: _Inputs) -> Iterator[None]:
        """Reject model output for a posting, title or link edited while it ran."""
        with workspace_lock(self.root, applications.FOLDER), self.guarded():
            current = _Inputs(self.root, self._job())
            keys = ("link", "title")
            if current.posting != observed.posting or any(
                current.application[key] != observed.application[key] for key in keys
            ):
                raise WorkspaceStateError(
                    "The application changed during drafting. Resume to use its latest details."
                )
            yield

    def _application(self) -> dict[str, Any]:
        return applications.find_application(self.root, self.application_id)

    def _job(self) -> dict[str, Any]:
        job = _read_job(self.root, self._application())
        if job is None or job.get("attempt") != self.attempt:
            raise PreparationStopped("This preparation was replaced.")
        return job

    def _change(self, change: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
        return self.manager._change(self._application(), change, attempt=self.attempt)

    def _note(self, step: str, text: str) -> None:
        """What a running step is doing, for the page."""
        self._change(lambda current: _step(current, step).update(message=text))

    # ----- running -----

    def run(self) -> None:
        try:
            # A second pass runs the steps that were blocked on questions the student answered
            # while this run was going.
            for _pass in range(3):
                for identifier, _title, _ai in STEPS:
                    job = self._job()
                    if self.stop.is_set() or job.get("cancel_requested"):
                        self._finish(cancelled=True)
                        return
                    step = _step(job, identifier)
                    if step["status"] != "pending":
                        continue  # Finished, or left blocked, paused or failed in this run.
                    self._run_step(job, identifier)
                if not self._finish(cancelled=False):
                    return
            self._change(
                lambda job: job.update(
                    status="interrupted",
                    error={
                        **failure("workspace_error"),
                        "message": "Your answers kept changing during preparation. Retry it.",
                    },
                    last_pause_reason="interrupted",
                )
            )
        except PreparationStopped:
            with suppress(WorkspaceStateError, OSError):
                self._finish(cancelled=True)
        except Exception as exc:  # The job must end in a state the student can act on.
            message = (
                str(exc) if isinstance(exc, WorkspaceStateError) else "Preparation stopped unexpectedly."
            )

            def failed(job: dict[str, Any]) -> None:
                for step in job["steps"]:
                    if step["status"] == "running":
                        step.update(status="failed", message=message[:500], finished_at=utc_now())
                job.update(
                    status="failed",
                    error={**failure("workspace_error"), "message": message[:500]},
                    last_pause_reason="workspace_error",
                )

            with suppress(WorkspaceStateError, OSError):
                self._change(failed)

    def _run_step(self, job: dict[str, Any], identifier: str) -> None:
        revision = _Inputs(self.root, job).revision(identifier)

        def started(job: dict[str, Any]) -> None:
            _step(job, identifier).update(
                status="running",
                message="",
                started_at=utc_now(),
                finished_at=None,
                input_revision=revision,
            )

        self._change(started)
        handler: Callable[[dict[str, Any]], Outcome] = getattr(self, "_" + identifier)
        if identifier not in {"posting", "form_scan"} and _job_gone(job):
            handler = lambda _job: Outcome("skipped", "Not needed: the job is gone.")  # noqa: E731
        try:
            outcome = handler(self._job())
        except PreparationStopped:
            raise
        except _Paused:
            assert self.paused is not None
            outcome = Outcome("paused", self.paused["message"], failure=self.paused)
        except ProviderError as exc:
            self._pause(provider_failure(exc))
            assert self.paused is not None
            outcome = Outcome("paused", self.paused["message"], failure=self.paused)
        except (WorkspaceStateError, OSError, ValueError) as exc:
            message = str(exc) if isinstance(exc, WorkspaceStateError) else "This step could not finish."
            outcome = Outcome("failed", message[:500], failure=failure("workspace_error"))

        checked = dict(revision)
        if outcome.status in FINISHED:
            # These steps update their own input records. Keep the model's actual inputs
            # separately from the saved checkpoint used for change detection.
            after = _Inputs(self.root, self._job())
            if identifier == "posting":
                checked["posting_sha256"] = outcome.produced.get("posting_sha256", revision["posting_sha256"])
            elif identifier in {"form_scan", "documents", "answers", "tailor"}:
                after_revision = after.revision(identifier)
                checked.update(after_revision)
                if "posting_sha256" in revision:
                    checked["posting_sha256"] = revision["posting_sha256"]
                if identifier == "tailor" and outcome.produced.get("starting_point"):
                    starter = outcome.produced["starting_point"]
                    checked.update(
                        version_id=starter,
                        version_sha256=outcome.produced["starting_point_hash"],
                    )
            elif identifier == "package":
                checked["package_hash"] = outcome.produced.get("package_hash", revision["package_hash"])

        def finished(job: dict[str, Any]) -> None:
            current = _step(job, identifier)
            produced = outcome.produced
            in_flight = current["produced"].get("in_flight")
            if outcome.status == "failed" and in_flight and "in_flight" not in produced:
                # The model call may have finished before this error: keep its run ID, so the
                # next run looks for its saved receipt before calling again.
                produced = {**produced, "in_flight": in_flight}
            current.update(
                status=outcome.status,
                message=outcome.message,
                needs_review=outcome.needs_review,
                produced=produced,
                checked_revision=checked if outcome.status in FINISHED else current.get("checked_revision"),
                failure=outcome.failure,
                finished_at=utc_now(),
            )
            if outcome.blockers is not None:
                kind = "question" if identifier == "answers" else "resume"
                earlier = {row["id"]: row for row in job["blockers"] if row["resolved"]}
                job["blockers"] = [row for row in job["blockers"] if row["kind"] != kind] + [
                    earlier.get(row["id"], row) for row in outcome.blockers
                ]
            problem = self.paused or outcome.failure or job.get("paused")
            if outcome.status == "paused" and problem:
                steps = (job.get("paused") or {}).get("steps", [])
                job["paused"] = {**problem, "steps": list(dict.fromkeys([*steps, identifier]))}
                job["last_pause_reason"] = problem["reason"]
            if outcome.failure is not None and outcome.status != "paused":
                job["error"] = {**outcome.failure, "step": identifier}
                job["last_pause_reason"] = outcome.failure["reason"]
            if "suggestion" in outcome.produced:
                job["suggestions"] = [
                    *job.get("suggestions", []),
                    {"step": identifier, **outcome.produced["suggestion"]},
                ]

        self._change(finished)

    def _need_ai(self) -> None:
        """Connect once per run, or raise `_Paused` when AI isn't available."""
        if self.paused is None and self.ai is None:
            self._connect(self._job())
        if self.paused is not None:
            raise _Paused

    def _connect(self, job: dict[str, Any]) -> None:
        """Choose the connection and model once per run; pause when AI isn't available.

        The job keeps the model it recorded (an explicit choice, or the default it started
        with). A job without one resolves the default saved when it started, so changing the
        default mid-run affects only later runs. Nothing is chosen silently: a missing model or
        connection pauses with the student's choices instead.
        """
        if self.ai is not None:
            return
        status = self.provider.status()
        chosen = job.get("ai") or {}
        try:
            if chosen.get("source") and chosen.get("model"):
                choice = model_choice.resolve(
                    self.root,
                    status,
                    self.provider.models,
                    source=chosen["source"],
                    model=chosen["model"],
                    saved=job.get("ai_preference"),
                )
                choice = model_choice.Choice(choice.source, choice.model, chosen.get("origin") or "run")
            else:
                choice = model_choice.resolve(
                    self.root, status, self.provider.models, saved=job.get("ai_preference")
                )
        except model_choice.ModelChoiceError as exc:
            self._pause(choice_failure(exc))
            return
        self.ai = (choice.source, choice.model)
        ai: dict[str, Any] = choice.record()
        previous = job.get("ai_previous") or {}
        if previous.get("model") and previous.get("model") != choice.model:
            ai["change"] = (
                f"This retry uses {choice.model}. The earlier attempt used {previous['model']}, "
                "and your saved model changed since."
            )
        self._change(lambda job: job.update(ai=ai))

    def _pause(self, problem: Failure) -> None:
        if self.paused is None:
            self.paused = problem

    def _ai_run(self, kind: str) -> Run:
        self._need_ai()
        assert self.ai is not None
        return Run(self.root, kind, *self.ai)

    def _finish(self, *, cancelled: bool) -> bool:
        """Record how the run ended. True when answered questions unblocked steps to run now."""
        again = False

        def finish(job: dict[str, Any]) -> None:
            nonlocal again
            if cancelled:
                for step in job["steps"]:
                    if step["status"] == "running":
                        step.update(status="pending", message="Cancelled before this step finished.")
                job.update(status="cancelled", cancel_requested=False)
                return
            _resolve_blockers(self.root, job)
            failed = next((step for step in job["steps"] if step["status"] == "failed"), None)
            blocked = [step for step in job["steps"] if step["status"] == "blocked"]
            if failed is not None:
                unknown = failed["produced"].get("unknown_outcome")
                job.update(
                    status="interrupted" if unknown else "failed",
                    error={
                        **(failed.get("failure") or failure("workspace_error")),
                        "message": failed["message"] or "A step failed.",
                        "step": failed["id"],
                    },
                    last_pause_reason="interrupted"
                    if unknown
                    else (failed.get("failure") or failure("workspace_error"))["reason"],
                )
            elif any(step["status"] == "paused" for step in job["steps"]):
                job["status"] = "paused"
                if job.get("paused"):
                    job["paused"]["steps"] = [s["id"] for s in job["steps"] if s["status"] == "paused"]
            elif _step(job, "resume_choice")["status"] == "blocked" and all(
                row["resolved"] for row in job["blockers"] if row["kind"] == "resume"
            ):
                # The student chose the résumé while this run went on. Other questions can wait.
                for step in blocked:
                    step.update(status="pending", message="", needs_review=False)
                again = True
            elif any(not row["resolved"] for row in job["blockers"]):
                job["status"] = "waiting_for_student"
                job["last_pause_reason"] = (
                    "missing_answer"
                    if any(row["kind"] == "question" and not row["resolved"] for row in job["blockers"])
                    else "missing_resume"
                )
            elif blocked:
                # The student answered everything while this run went on: run those steps now.
                for step in blocked:
                    step.update(status="pending", message="", needs_review=False)
                again = True
            else:
                job["status"] = "ready_for_review"

        self.manager._change(self._application(), finish, attempt=self.attempt)
        return again

    # ----- steps -----

    def _posting(self, job: dict[str, Any]) -> Outcome:
        application = self._application()
        if application["posting"]:
            text = application["posting"]["text"]
            source = "the board" if application["opportunity_id"] else "this application"
            return Outcome(
                "done",
                f"Using the posting saved from {source}.",
                {"posting_sha256": applications.posting_digest(text), "source": "saved"},
            )
        if not application["link"]:
            return Outcome(
                "skipped",
                "There is no posting or link. Paste the posting in the Posting tab for better drafts.",
            )
        self.guard()
        try:
            fetched = _fetch_posting(self.root, application["link"])
        except Exception as exc:  # An unreadable page leaves the posting to the student.
            reason = str(exc) if isinstance(exc, WorkspaceStateError) else "the page couldn't be read"
            return Outcome(
                "skipped",
                f"The posting couldn't be read from the link ({reason[:300]}). Paste it in the Posting tab.",
                failure=failure("bad_source"),
            )
        text = str(fetched.get("text") or "").strip()[: applications.MAX_POSTING]
        if not text:
            return Outcome(
                "skipped",
                "The link's page had no posting text. Paste it in the Posting tab.",
                failure=failure("bad_source"),
            )
        saved = applications.set_posting(
            self.root, self.application_id, text, keep_existing=True, guard=self.guarded
        )
        return Outcome(
            "done",
            "Read the posting from the role link and saved a copy.",
            {"posting_sha256": applications.posting_digest(saved["posting"]["text"]), "source": "link"},
        )

    def _form_scan(self, job: dict[str, Any]) -> Outcome:
        application = self._application()
        current = drafting.read(self.root, self.application_id)
        package = current["package"]
        if (
            package
            and package["url"] == application["link"]
            and (
                current["confirmed"]
                or not any(drafting._question_needs_scan(field) for field in package["fields"])
            )
        ):
            return Outcome(
                "done",
                "Using the form scanned earlier.",
                {"package_hash": current["hash"], "field_count": len(package["fields"])},
            )
        if not application["link"]:
            return Outcome(
                "skipped",
                "There is no application link, so the form wasn't read.",
                {"unscanned": True},
            )
        self.guard()
        link = application["link"]
        mapped: dict[str, Any] = {}
        holder: dict[str, scout.ModelAsk] = {}

        def scouted() -> tuple[list[dict[str, Any]], bool]:
            found = scout.scan_application(self.root, self.application_id, link, self._scout_job(job, holder))
            mapped.update(found.form_map)
            return found.rows, found.fee

        try:
            scanned = drafting.snapshot(
                self.root,
                self.application_id,
                link,
                scouted if scout.applies(link) else None,
                guard=self.guarded,
                expected=current["hash"],
                keep_confirmed=True,
                route=lambda: form_map.route_of(mapped) if mapped else None,
            )
        except PreparationStopped:
            raise
        except drafting.PackageConfirmed:
            return Outcome(
                "done",
                "Your confirmed package was left unchanged, so the form wasn't scanned again. "
                "Scan it from the application page if the form changed.",
                {"package_hash": drafting.read(self.root, self.application_id)["hash"]},
                needs_review=True,
            )
        except scout.ScoutPaused as exc:
            # Only the form waits for the student. The résumé and drafts don't need it.
            waiting = failure(cast(Reason, exc.reason))
            return Outcome("paused", waiting["message"], failure=waiting)
        except Exception as exc:  # Any failure to read the form leaves it unscanned.
            gone = isinstance(exc, form_scan.JobGone)
            if "model" in holder:
                holder["model"].finish(error="The form scout stopped.")
            reason = (
                str(exc)[:300]
                if isinstance(exc, WorkspaceStateError)
                else "The application form couldn't be read. Check that the link opens the form, "
                "or apply on the site yourself."
            )
            problem: Failure = {**failure("bad_source"), "message": reason}
            if gone:
                problem["actions"] = ["edit_source", "retry"]
            return Outcome("skipped", reason, {"unscanned": True, "gone": gone}, failure=problem)
        if "model" in holder:
            holder["model"].finish()
        fields = scanned["package"]["fields"]
        produced: dict[str, Any] = {"package_hash": scanned["hash"], "field_count": len(fields)}
        if len(mapped.get("steps", ())) <= 1 and len(mapped.get("route", ())) <= 1:
            return Outcome("done", f"Read the form: {counted(len(fields), 'field')}.", produced)
        steps = len(mapped["steps"])
        produced.update(steps=steps, saves_each_step=mapped["saves_each_step"], map_id=mapped["map_id"])
        message = f"Read the form: {counted(steps, 'step')}, {counted(len(fields), 'field')}."
        autofill = mapped.get("autofill") or {}
        if autofill.get("uploaded"):
            message += (
                f" The site's autofill filled {counted(len(autofill['fields']), 'field')} from your résumé."
            )
        elif autofill.get("offered"):
            message += " The site offers autofill from a résumé."
        if mapped["stopped"]:
            message += " " + mapped["stopped"]["message"]
        return Outcome("done", message, produced, needs_review=bool(mapped["stopped"]))

    def _scout_job(self, job: dict[str, Any], holder: dict[str, scout.ModelAsk]) -> scout.ScoutJob:
        """What the scout may use: the public résumé and links, the guarded model, and this job's controls."""
        status = self.provider.status()

        def ask(
            instructions: str, name: str, output: dict[str, Any], content: list[dict[str, Any]]
        ) -> dict[str, Any]:
            if "model" not in holder:
                self._connect(self._job())
                if self.ai is None:
                    raise ProviderError("AI isn't connected.")
                holder["model"] = scout.ModelAsk(self.root, self.provider, self.ai)
            return holder["model"](instructions, name, output, content)

        return scout.ScoutJob(
            progress=lambda text: self._note("form_scan", text),
            check=self.guard,
            ask=ask if connected(status) else None,
            resume=lambda: scout.starting_resume(self.root, self._starting_version(job)),
            links=scout.public_links(self.root),
            guard=self.guarded,
            saved=self._scout_saved,
        )

    def _starting_version(self, job: dict[str, Any]) -> str | None:
        """The starting résumé the scout may upload: the student's choice, the linked one, the only pinned."""
        choice = job.get("resume_choice") or {}
        if choice.get("do_myself"):
            return None
        pinned = [row["id"] for row in _pinned(self.root)]
        linked = (self._application().get("resume") or {}).get("version_id")
        for version in (choice.get("version_id"), linked, pinned[0] if len(pinned) == 1 else None):
            if version and version in pinned:
                return str(version)
        return None

    def _scout_saved(self, saved: dict[str, bool]) -> None:
        """The scout saved the listing's posting: the posting step now rests on that copy."""
        if not saved.get("posting"):
            return
        digest = applications.posting_digest(self._application()["posting"]["text"])

        def change(job: dict[str, Any]) -> None:
            step = _step(job, "posting")
            step["produced"] = {"posting_sha256": digest, "source": "listing"}
            step["checked_revision"] = {**(step.get("checked_revision") or {}), "posting_sha256": digest}
            if step["status"] in {"skipped", "failed"}:
                step.update(status="done", message="Read the posting from the listing page.", failure=None)
                if (job.get("error") or {}).get("step") == "posting":
                    job["error"] = None
            else:
                step["message"] = "Using the full posting read from the listing page."

        self._change(change)

    def _resume_choice(self, job: dict[str, Any]) -> Outcome:
        choice = job.get("resume_choice") or {}
        if choice.get("do_myself"):
            return Outcome("skipped", "You'll prepare the résumé yourself.", {"do_myself": True})
        pinned = _pinned(self.root)
        labels = {row["id"]: row["label"] for row in pinned}
        linked = (self._application().get("resume") or {}).get("version_id")
        for version_id, how, message in (
            (choice.get("version_id"), "student", "Starting from the résumé you chose."),
            (linked, "linked", "Starting from the résumé linked to this application."),
            (
                pinned[0]["id"] if len(pinned) == 1 else None,
                "only_pinned",
                "Starting from your résumé.",
            ),
        ):
            if version_id and version_id in labels:
                return Outcome(
                    "done",
                    message,
                    {"version_id": version_id, "label": labels[version_id], "how": how},
                    blockers=[],
                )
        if pinned:
            return Outcome(
                "done",
                f"The AI will start from the closest of your {len(pinned)} starting résumés.",
                {"version_id": None, "how": "ai", "candidates": len(pinned)},
                blockers=[],
            )
        blocker = {
            "id": "resume",
            "kind": "resume",
            "field_id": None,
            "label": "Choose a starting résumé",
            "message": ("The app tailors the one you choose. Or prepare the résumé yourself."),
            "resolved": False,
            "resolution": None,
        }
        return Outcome("blocked", "No résumé to start from.", blockers=[blocker])

    def _tailor(self, job: dict[str, Any]) -> Outcome:
        chosen = _step(job, "resume_choice")
        if chosen["produced"].get("do_myself"):
            return Outcome("skipped", "You'll prepare the résumé yourself.")
        if chosen["status"] != "done":
            return _after(chosen, "résumé")
        starter = chosen["produced"].get("version_id")
        inputs = _Inputs(self.root, job)
        current = inputs.proposal
        proposal = current["proposal"]
        reused = _can_reuse_proposal(inputs)
        produced: dict[str, Any] = {}
        if not reused:
            if _preserve_proposal(inputs):
                return Outcome(
                    "done",
                    "Review the résumé proposal you edited on the application page.",
                    needs_review=True,
                )
            run = self._ai_run("resume-tailoring")
            try:
                proposal = tailoring.tailor(
                    self.provider,
                    run,
                    self.application_id,
                    starter,
                    guard=partial(self._guard_inputs, inputs),
                    keep_newer=True,
                    expected=current["binding"],
                    progress=lambda text: self._note("tailor", text),
                )
            except tailoring.ProposalChanged as exc:
                run.finish(output="The student's newer résumé proposal was kept.")
                return Outcome(
                    "done",
                    "You made a résumé proposal while preparation ran, so yours was kept. "
                    "The AI proposal is saved here as a suggestion.",
                    {
                        "run_id": run.data["id"],
                        "suggestion": {"title": "AI résumé proposal", "proposal": exc.proposal},
                    },
                    needs_review=True,
                )
            except BaseException as exc:
                run.finish(
                    error=str(exc) if isinstance(exc, WorkspaceStateError) else "The résumé proposal failed."
                )
                raise
            run.finish(output="The tailored résumé is ready for student review.")
            produced["run_id"] = run.data["id"]
        assert proposal is not None
        produced.update(
            starting_point=proposal["starting_point"],
            starting_point_hash=proposal["starting_point_hash"],
            questions=list((proposal.get("plan") or {}).get("questions") or [])[:10],
        )
        if proposal.get("saved"):
            saved = proposal["saved"]
        elif not proposal.get("preview") or proposal["checks"]["errors"]:
            problem = (proposal["checks"]["errors"] or ["The proposal can't be previewed."])[0]
            return Outcome(
                "done",
                f"The tailored résumé isn't ready to use: {problem}",
                produced,
                needs_review=True,
            )
        else:
            binding = tailoring._binding(proposal)
            # Automatic tailoring applies validated rewrites to a new working version at once;
            # View changes and Undo replace per-bullet approval.
            saved = tailoring.save_for_review(
                self.root,
                self.application_id,
                binding,
                guard=partial(self._guard_inputs, inputs),
                apply_wording=True,
            )
        version_id = saved["version"]
        with Studio(self.root) as studio:
            label = resume_label(studio.version(version_id))
        self._link_tailored(proposal["starting_point"], version_id, label)
        reviews = list(saved.get("wording_reviews") or [])
        applied = [row for row in saved.get("applied") or [] if row.get("status") == "applied"]
        flagged = [row for row in applied if row.get("flags")]
        message = "Saved a new working résumé. Your original is unchanged."
        if applied:
            message = (
                f"Made {counted(len(applied), 'change')} in a new working résumé. Your original is "
                "unchanged, and you can undo any of them."
            )
        if flagged:
            message += f" Check the claims in {len(flagged)} of them."
        if reviews:
            message += f" {counted(len(reviews), 'wording suggestion')} to look at."
        return Outcome(
            "done",
            message,
            {
                **produced,
                "version_id": version_id,
                "label": label,
                "wording_reviews": reviews,
                "applied": len(applied),
                "flagged": len(flagged),
            },
            needs_review=bool(reviews or flagged),
        )

    def _link_tailored(self, starting_point: str, version_id: str, label: str) -> None:
        """Link the tailored version when the application links none, or the version it started from."""
        current = (self._application().get("resume") or {}).get("version_id")
        if current not in (None, starting_point, self._job().get("auto_linked_resume")):
            return
        with suppress(applications.ApplicationError):
            applications.link_resume(
                self.root, self.application_id, version_id, label, expected=current, guard=self.guarded
            )
            self._change(lambda job: job.update(auto_linked_resume=version_id))

    def _documents(self, job: dict[str, Any]) -> Outcome:
        inputs = _Inputs(self.root, job)
        asked = _document_requested(inputs.application, inputs.package)
        if not asked:
            return Outcome("skipped", "The posting and form don't ask for a cover letter or other document.")
        existing = inputs.document
        if existing:
            return Outcome(
                "done",
                "Kept the document draft that's already here.",
                {"document": {"title": existing.get("title"), "origin": existing.get("origin")}},
            )
        chosen = _step(job, "resume_choice")
        if chosen["status"] == "blocked":
            return _after(chosen, "résumé")  # There is nothing to write a letter from yet.
        run = self._ai_run("application-document")
        try:
            result = application_drafts.generate(
                self.provider,
                run,
                self.application_id,
                DOCUMENT_INSTRUCTION,
                expected_state={},
                guard=partial(self._guard_inputs, inputs),
            )
        except application_drafts.DraftChanged as exc:
            run.finish(output="The student's newer draft was kept.")
            return Outcome(
                "done",
                "You started a document while it was being drafted, so yours was kept. "
                "The AI draft is saved here as a suggestion.",
                {"run_id": run.data["id"], "suggestion": {"title": exc.title, "text": exc.text}},
                needs_review=True,
            )
        except BaseException as exc:
            run.finish(
                error=str(exc) if isinstance(exc, WorkspaceStateError) else "The document draft failed."
            )
            raise
        run.finish(output="The document draft is ready for student review.")
        document = result["document"] or {}
        return Outcome(
            "done",
            "Drafted a cover letter for you to review.",
            {"run_id": run.data["id"], "document": {"title": document.get("title"), "origin": "ai"}},
            needs_review=True,
        )

    def _answers(self, job: dict[str, Any]) -> Outcome:
        if _step(job, "form_scan")["produced"].get("unscanned"):
            return Outcome(
                "skipped", "The form wasn't scanned, so there are no questions to draft.", blockers=[]
            )
        inputs = _Inputs(self.root, job)
        current = inputs.drafting
        package = current["package"]
        if not package:
            return Outcome("skipped", "There is no scanned form to answer.", blockers=[])
        if current["confirmed"]:
            return Outcome(
                "skipped", "You already confirmed the package, so it was left unchanged.", blockers=[]
            )
        produced: dict[str, Any] = {}
        # A call recorded in flight by an earlier run finished if its receipt was saved with the
        # answers. Without one its outcome is unknown: only the student's Retry calls again.
        earlier = _step(job, "answers")["produced"]
        in_flight = earlier.get("in_flight")
        receipt = drafting.answer_receipt(self.root, self.application_id) or {}
        saved_before = bool(in_flight) and receipt.get("run_id") == in_flight
        if in_flight and not saved_before and not earlier.get("retry_allowed"):
            return Outcome("failed", UNKNOWN_ANSWERS, {"in_flight": in_flight, "unknown_outcome": True})
        missing = _missing_answers(package)
        needs_review = False
        message = ""
        kept: dict[str, Any] = {}
        if saved_before:
            produced["run_id"] = in_flight
            kept = receipt.get("kept_newer") or {}
        elif missing and not _answer_call_needed(package):
            package = drafting.refresh_local_answers(
                self.root, self.application_id, current["hash"], guard=partial(self._guard_inputs, inputs)
            )["package"]
        elif missing and _answers_need_model(inputs):
            run = self._ai_run("application-answers")
            run_id = run.data["id"]
            self._change(lambda job: _step(job, "answers").update(produced={"in_flight": run_id}))
            try:
                result = drafting.draft(
                    self.provider,
                    run,
                    self.application_id,
                    current["hash"],
                    keep_newer=True,
                    guard=partial(self._guard_inputs, inputs),
                )
            except BaseException as exc:
                run.finish(
                    error=str(exc) if isinstance(exc, WorkspaceStateError) else "The answer draft failed."
                )
                raise
            run.finish(output="The answer draft is ready for student review.")
            produced["run_id"] = run.data["id"]
            kept = result.get("kept_newer") or {}
            package = result["package"]
        if kept.get("conflict"):
            needs_review = True
            count = kept.get("suggestions", 0)
            produced["suggestions"] = count
            message = (
                f"You edited the answers meanwhile, so {counted(count, 'drafted answer')} "
                f"{'was' if count == 1 else 'were'} kept as suggestions. "
            )
        answered = sum(1 for value in package["answers"].values() if value)
        blockers = [
            {
                "id": "field:" + row["id"],
                "kind": "question",
                "field_id": row["id"],
                "label": row["label"],
                "message": "This required question needs a fact only you can give.",
                "resolved": False,
                "resolution": None,
            }
            for row in package["fields"]
            if row["id"] in _open_questions(package)
        ]
        produced.update(answered=answered, questions=len(blockers))
        message += f"{counted(answered, 'answer')} filled in."
        if blockers:
            message += f" {counted(len(blockers), 'required question')} left for you."
        return Outcome(
            "done", message, produced, needs_review=needs_review or bool(blockers), blockers=blockers
        )

    def _attach(self, job: dict[str, Any]) -> Outcome:
        tailored = _step(job, "tailor")
        version_id = tailored["produced"].get("version_id")
        if tailored["status"] != "done" or not version_id:
            if tailored["status"] == "done":
                return Outcome("skipped", "Save the tailored résumé after reviewing it, then attach its PDF.")
            return _after(tailored, "tailored résumé")
        # The résumé the application shows is the one it sends: a version the student linked instead
        # of the tailored one (see `_link_tailored`) is attached, and the tailored one stays on offer.
        linked = (self._application().get("resume") or {}).get("version_id")
        chosen = linked if linked and linked != version_id else None
        with suppress(WorkspaceStateError):
            if chosen in {
                row["version_id"] for row in drafting.resume_versions(self.root, self._application())
            }:
                version_id = chosen
        attached = drafting.attach_resume(self.root, self.application_id, version_id, guard=self.guarded)
        pdf = attached["attached"]
        produced = {"path": pdf, "version_id": version_id}
        if not attached["package"]:
            return Outcome(
                "done",
                "Saved the tailored résumé PDF in the application folder. "
                "Scan the form to add it to a package.",
                produced,
            )
        try:
            if attached["confirmed"]:
                raise drafting.PackageConfirmed
            kept = self._add_to_package(pdf, job.get("auto_attach"))
        except drafting.PackageConfirmed:
            return Outcome(
                "done",
                "Saved the résumé PDF in the application folder. Your confirmed package was left unchanged.",
                produced,
                needs_review=True,
            )
        if kept:
            return Outcome("done", KEPT_ATTACHMENT, produced, needs_review=True)
        if version_id == chosen:
            return Outcome("done", "Attached the résumé you chose to the package.", produced)
        return Outcome("done", "Attached the tailored résumé PDF to the package.", produced)

    def _add_to_package(self, pdf: str, earlier: dict[str, Any] | None) -> bool:
        """Replace a résumé preparation manages or add the PDF to an eligible upload field.

        True when the student changed the earlier one's attachment: the package is left as
        they set it. `drafting.PackageConfirmed` when the package is confirmed.
        """
        for _attempt in range(3):
            current = drafting.read(self.root, self.application_id)
            package = current["package"]
            if current["confirmed"]:
                raise drafting.PackageConfirmed
            files = [item["path"] for item in package["files"]]
            uploads = {key: list(paths) for key, paths in package.get("uploads", {}).items()}
            path = self.root.joinpath(*pdf.split("/"))
            row = {"path": pdf, "name": path.name, "bytes": path.stat().st_size}
            fields = {candidate["id"]: candidate for candidate in package["fields"]}
            field_id: str | None = None
            resume = package.get("resume") or {}
            if package.get("student_resume_choice") or resume.get("marked"):
                return True
            if package.get("student_resume_choice") is False:
                old_pdf = resume.get("path")
            elif earlier:
                if not _untouched(package, earlier):
                    return True
                old_pdf = earlier["path"]
                if old_pdf == pdf:
                    return False
            else:
                old_pdf = None
                if pdf in files:
                    return False
            if old_pdf in files:
                files = list(dict.fromkeys(pdf if name == old_pdf else name for name in files))
            for key, paths in uploads.items():
                if old_pdf in paths or pdf in paths:
                    field_id = key
                    uploads[key] = [name for name in paths if name not in {old_pdf, pdf}]
            if pdf not in files:
                files.append(pdf)
            if field_id is None:
                field_id = next(
                    (
                        candidate["id"]
                        for candidate in package["fields"]
                        if candidate.get("resume_upload")
                        and not uploads.get(candidate["id"])
                        and not any(
                            candidate.get(key) for key in ("never_held", "hidden", "offscreen", "disabled")
                        )
                    ),
                    None,
                )
            if field_id:
                try:
                    drafting._fits(fields[field_id], row)
                    uploads[field_id] = list(dict.fromkeys([*uploads.get(field_id, []), pdf]))
                except WorkspaceStateError, KeyError:
                    field_id = None
            record = {"path": pdf, "field_id": field_id}
            try:
                drafting.edit(
                    self.root,
                    self.application_id,
                    current["hash"],
                    {},
                    files,
                    uploads,
                    None,
                    keep_confirmed=True,
                    guard=partial(self._recording_attachment, record),
                    by_student=False,
                )
                return False
            except WorkspaceStateError as exc:
                if "package changed" not in str(exc):
                    raise
        raise WorkspaceStateError("The package kept changing. Attach the résumé PDF on the application page.")

    @contextmanager
    def _recording_attachment(self, attached: dict[str, Any]) -> Iterator[None]:
        with self.guarded():
            yield
            self._change(lambda job: job.update(auto_attach=attached))

    def _package(self, job: dict[str, Any]) -> Outcome:
        for identifier in ("answers", "attach"):
            step = _step(job, identifier)
            if step["status"] in {"paused", "failed", "pending", "blocked"}:
                return _after(step, step["title"].lower())
        current = drafting.read(self.root, self.application_id)
        if not current["package"]:
            return Outcome(
                "skipped",
                "No package yet: the form wasn't scanned. "
                "Your résumé and drafts are saved with the application.",
            )
        _resolve_blockers(self.root, job)
        waiting = [row for row in job["blockers"] if row["kind"] == "question" and not row["resolved"]]
        if waiting:
            return Outcome(
                "blocked",
                f"{counted(len(waiting), 'required question')} left for you to answer.",
            )
        package = current["package"]
        return Outcome(
            "done",
            "Saved one editable package for your review. Nothing was confirmed or sent.",
            {
                "package_hash": current["hash"],
                "answers": sum(1 for value in package["answers"].values() if value),
                "files": len(package["files"]),
                "confirmed": current["confirmed"],
            },
        )


def _untouched(package: dict[str, Any], earlier: dict[str, Any]) -> bool:
    """Whether the package still holds the PDF where preparation previously attached it."""
    path, field_id = earlier["path"], earlier.get("field_id")
    uploads = package.get("uploads", {})
    holders = {key for key, paths in uploads.items() if path in paths}
    return (
        path in [item["path"] for item in package["files"]]
        and holders == ({field_id} if field_id else set())
        and (not field_id or uploads[field_id] == [path])
    )


def _after(step: dict[str, Any], what: str) -> Outcome:
    """The outcome of a step that depends on one that didn't finish."""
    if step["status"] == "paused":
        return Outcome("paused", f"Waiting for the {what} step, which is paused.")
    if step["status"] == "blocked":
        return Outcome("blocked", f"Waiting for the {what} step.")
    return Outcome("skipped", f"Skipped because the {what} step didn't finish.")


# ---------- recovery ----------


def recover(root: Path) -> list[str]:
    """Mark jobs left running by a closed app as interrupted. Nothing is re-run."""
    root, _metadata = require_workspace(root)
    marked = []
    for application in _applications(root):
        path = root.joinpath(*application["path"].split("/"), ".drafting", JOB_FILE)
        if not path.is_file():
            continue
        try:
            job = _read_job(root, application)
        except WorkspaceStateError:
            continue
        if job is None or job["status"] != "running":
            continue
        lock = workspace_lock(root, f"preparation-run-{application['application_id']}", wait=0)
        try:
            lock.__enter__()
        except WorkspaceStateError:
            continue  # Its worker is running now.
        try:
            with workspace_lock(root, STATE_LOCK):
                job = _read_job(root, application)
                if job is None or job["status"] != "running":
                    continue
                for step in job["steps"]:
                    if step["status"] == "running":
                        step.update(
                            status="failed",
                            message="Stopped when Student Workspace closed. Retry to continue.",
                            finished_at=utc_now(),
                        )
                job.update(
                    status="interrupted",
                    attempt=secrets.token_hex(8),
                    cancel_requested=False,
                    updated_at=utc_now(),
                    last_pause_reason="interrupted",
                )
                atomic_json(_job_path(root, application), job)
                marked.append(application["application_id"])
        finally:
            lock.__exit__(None, None, None)
    return marked


def _applications(root: Path) -> Iterator[dict[str, Any]]:
    yield from applications.list_applications(root)["applications"]


def recover_in_background(root: Path) -> threading.Thread:
    def work() -> None:
        with suppress(Exception):
            recover(root)

    thread = threading.Thread(target=work, name="preparation-recovery", daemon=True)
    thread.start()
    return thread
