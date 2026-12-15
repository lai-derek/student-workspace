"""Lightweight, opt-in local application diagnostics with strict privacy and retention."""

from __future__ import annotations

import json
import os
import platform
import re
import secrets
import stat
import sys
import time
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Lock
from typing import Any
from urllib.parse import urlsplit

from . import __version__, personal_details, practice_privacy, sensitive_patterns
from .agent.privacy import Redactor
from .state import (
    STATE_DIR,
    WorkspaceStateError,
    parse_timestamp,
    read_json,
    require_workspace,
    secure_workspace_path,
    state_path,
    utc_now,
    workspace_lock,
)

DIAGNOSTICS_FOLDER = "diagnostics"
RETENTION_DAYS = 7
MAX_TOTAL_BYTES = 100 * 1024 * 1024
MAX_EVENTS_PER_APP = 400
MAX_DRAFT_BYTES = 200_000
MAX_INSTRUCTION_CHARS = 800
REPORT_CHAR_LIMIT = 45_000
PRUNE_INTERVAL_SECONDS = 12 * 3600

_APP_ID = re.compile(r"app_[0-9a-f]{16}")
_RUN_ID = re.compile(r"(?:airun_[0-9a-f]{16}|widget_[0-9a-f]{12})")
_LOCK_NAME = "diagnostics"
_SETTINGS_LOCK_NAME = "workspace-metadata"
_DIAG_TMP_PREFIX = ".diag-"
_SETTINGS_TMP_PREFIX = ".workspace-diag-"
_PACKAGE_ROOT = Path(__file__).resolve().parent

_CREDENTIAL_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)\b(authorization\s*[:=]\s*)(?:bearer|basic|token)\s+[^\s,;\"']+"), r"\1{{credential}}"),
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{10,}"), r"\1 {{credential}}"),
    (re.compile(r"(?i)\b(set-cookie|cookie)\s*[:=]\s*[^\r\n]+"), r"\1: {{cookie}}"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\b"), "{{jwt}}"),
    (re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), "{{aws_key}}"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{8,}\b"), "{{github_token}}"),
    (
        re.compile(
            r"(?i)([?&](?:token|code|secret|key|auth|session|cookie|password|sig|access_token)=)[^&\s#\"']+"
        ),
        r"\1{{redacted}}",
    ),
    (
        re.compile(
            r"(?i)\b(password|passcode|api[_-]?key|access[_-]?token|refresh[_-]?token|"
            r"session[_-]?token|client[_-]?secret)\s*[:=]\s*[^\s,;\"']+"
        ),
        r"\1={{credential}}",
    ),
)
_WINDOWS_ABS_PATH = re.compile(r"[A-Za-z]:\\[^\s\"'`<>|*?]+")
_POSIX_ABS_PATH = re.compile(r"(?<![\w:/])/(?:Users|home|tmp|var|etc|opt|mnt)/[^\s\"'`<>|]+")
_URL_IN_TEXT = re.compile(r"(?i)\bhttps?://[^\s<>\"'`]+")

_SESSIONS_LOCK = Lock()
_SESSIONS: dict[Path, dict[str, Any]] = {}
_LAST_PRUNE: dict[Path, float] = {}


def _os_label() -> str:
    release = platform.release()
    system = platform.system() or sys.platform
    return f"{system} {release} ({sys.platform})".strip()


def begin_session(root: Path) -> dict[str, Any]:
    """Start a fresh diagnostic session for this workspace launch and prune expired records."""
    resolved = Path(root).expanduser().resolve()
    session = {
        "session_id": "sess_" + secrets.token_hex(6),
        "started_at": utc_now(),
        "app_version": __version__,
        "os": _os_label(),
    }
    with _SESSIONS_LOCK:
        _SESSIONS[resolved] = session
    with suppress(Exception):
        prune(resolved)
    return dict(session)


def current_session(root: Path) -> dict[str, Any]:
    resolved = Path(root).expanduser().resolve()
    with _SESSIONS_LOCK:
        existing = _SESSIONS.get(resolved)
        if existing is not None:
            return dict(existing)
        session = {
            "session_id": "sess_" + secrets.token_hex(6),
            "started_at": utc_now(),
            "app_version": __version__,
            "os": _os_label(),
        }
        _SESSIONS[resolved] = session
        return dict(session)


def _is_link(path: Path) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return bool(
        stat.S_ISLNK(info.st_mode)
        or path.is_symlink()
        or path.is_junction()
        or getattr(info, "st_reparse_tag", 0) == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", -1)
    )


def _validate_app_id(application_id: str) -> str:
    if not isinstance(application_id, str) or not _APP_ID.fullmatch(application_id):
        raise WorkspaceStateError("Invalid application ID for diagnostics.")
    return application_id


def _diag_root(root: Path, *, create: bool = False) -> Path:
    root, _metadata = require_workspace(root)
    state_folder = root / STATE_DIR
    if _is_link(state_folder):
        raise WorkspaceStateError("workspace state folder cannot be a link")
    base = state_path(root, DIAGNOSTICS_FOLDER)
    if create:
        base.mkdir(parents=True, exist_ok=True)
    if base.exists() and (_is_link(base) or not base.is_dir()):
        raise WorkspaceStateError("diagnostics folder must be a regular directory")
    return secure_workspace_path(root, state_folder, base, "diagnostics")


def _app_dir(root: Path, application_id: str, *, create: bool = False) -> Path:
    _validate_app_id(application_id)
    base = _diag_root(root, create=create)
    target = secure_workspace_path(root, base, base / application_id, "application diagnostics")
    if create:
        target.mkdir(parents=True, exist_ok=True)
    if target.exists() and (_is_link(target) or not target.is_dir()):
        raise WorkspaceStateError("application diagnostics path must be a regular directory")
    return target


def _safe_child(root: Path, parent: Path, *parts: str, create_parent: bool = False) -> Path:
    target = parent.joinpath(*parts)
    if create_parent:
        target.parent.mkdir(parents=True, exist_ok=True)
    checked = secure_workspace_path(root, parent, target, "diagnostic record")
    if checked.exists() and _is_link(checked):
        raise WorkspaceStateError("diagnostic record cannot be a link")
    return checked


def _is_diag_temp(name: str) -> bool:
    return bool(re.fullmatch(r"\.diag-[0-9a-f]{16}\.tmp", name)) or name == "events.json.tmp"


def _is_diagnostic_json(folder: str, name: str) -> bool:
    if folder == "ai":
        return name.endswith(".json") and bool(_RUN_ID.fullmatch(name[:-5]))
    return folder == "drafts" and bool(
        re.fullmatch(r"[a-z0-9_-]{1,32}-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}\.json", name)
    )


def _replace_file(temporary: Path, path: Path) -> None:
    for attempt in range(20):
        try:
            os.replace(temporary, path)
            return
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.05)


def _atomic_json_exclusive(
    root: Path,
    allowed_root: Path,
    path: Path,
    document: dict[str, Any],
    *,
    label: str = "diagnostic record",
    tmp_prefix: str = _DIAG_TMP_PREFIX,
) -> None:
    """Atomically write JSON via an exclusive random temp file in a validated directory."""
    parent = path.parent
    parent.mkdir(parents=True, exist_ok=True)
    if _is_link(parent) or not parent.is_dir():
        raise WorkspaceStateError(f"{label} directory cannot be a link")
    checked = secure_workspace_path(root, allowed_root, path, label)
    if checked.exists() and (_is_link(checked) or checked.is_dir()):
        raise WorkspaceStateError(f"{label} target must be a regular file")
    with suppress(FileNotFoundError):
        if checked.lstat().st_nlink != 1:
            raise WorkspaceStateError(f"{label} target has multiple filesystem links")
    temporary = secure_workspace_path(
        root, allowed_root, checked.parent / f"{tmp_prefix}{secrets.token_hex(8)}.tmp", label
    )
    payload = (json.dumps(document, indent=2, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
    created = False
    try:
        with open(temporary, "xb") as handle:
            created = True
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        _replace_file(temporary, checked)
    finally:
        with suppress(OSError):
            if created and not _is_link(temporary):
                temporary.unlink(missing_ok=True)


def _application_exists(root: Path, application_id: str) -> bool:
    from . import applications

    try:
        applications.find_application(root, application_id)
        return True
    except Exception:
        return False


def is_enabled(root: Path) -> bool:
    """Opt-in workspace toggle; defaults to False and never raises during normal app flows."""
    try:
        root, metadata = require_workspace(root)
        diag = metadata.get("custom", {}).get("diagnostics", {})
        return isinstance(diag, dict) and diag.get("enabled") is True
    except Exception:
        return False


def set_enabled(root: Path, enabled: bool) -> dict[str, Any]:
    """Persist the opt-in workspace diagnostics toggle in workspace.json."""
    root, _metadata = require_workspace(root)
    state_folder = root / STATE_DIR
    if _is_link(state_folder) or not state_folder.is_dir():
        raise WorkspaceStateError("workspace state folder cannot be a link")
    with workspace_lock(root, _LOCK_NAME):
        with workspace_lock(root, _SETTINGS_LOCK_NAME):
            path = secure_workspace_path(
                root, state_folder, state_folder / "workspace.json", "workspace metadata"
            )
            metadata = read_json(path, {})
            custom = metadata.setdefault("custom", {})
            if not isinstance(custom, dict):
                raise WorkspaceStateError("workspace.json custom must be an object")
            diag = custom.setdefault("diagnostics", {})
            if not isinstance(diag, dict):
                raise WorkspaceStateError("workspace.json custom.diagnostics must be an object")
            diag["enabled"] = bool(enabled)
            _atomic_json_exclusive(
                root,
                state_folder,
                path,
                metadata,
                label="workspace metadata",
                tmp_prefix=_SETTINGS_TMP_PREFIX,
            )
        return _status_locked(root)


class Sanitizer:
    """Strict allowlisting and redaction helper backed by workspace privacy rules."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root).expanduser().resolve()
        try:
            self._redactor: Redactor | None = Redactor(self.root, fail_closed=False)
        except Exception:
            self._redactor = None
        self._extra_literals = self._extra_detail_literals()

    def _extra_detail_literals(self) -> re.Pattern[str] | None:
        try:
            details = personal_details.load(self.root)
        except Exception:
            return None
        if details.unreadable:
            return None
        items: list[str] = []
        for key, row in details.values.items():
            if key == "transcript":
                continue
            val = row.get("value", "")
            if isinstance(val, str) and val.strip():
                items.append(val.strip())
        if not items:
            return None
        parts = [re.escape(v) for v in sorted(set(items), key=len, reverse=True)]
        return re.compile("|".join(parts), re.I)

    def _strip_paths(self, value: str) -> str:
        ws_str = str(self.root)
        ws_posix = self.root.as_posix()

        def replace_win(match: re.Match[str]) -> str:
            raw = match.group(0)
            if raw.casefold().startswith(ws_str.casefold()):
                rel = raw[len(ws_str) :].lstrip("\\/").replace("\\", "/")
                return rel or "<workspace>"
            return "<external-path>"

        def replace_posix(match: re.Match[str]) -> str:
            raw = match.group(0)
            if raw.casefold().startswith(ws_posix.casefold()):
                rel = raw[len(ws_posix) :].lstrip("/")
                return rel or "<workspace>"
            return "<external-path>"

        value = _WINDOWS_ABS_PATH.sub(replace_win, value)
        value = _POSIX_ABS_PATH.sub(replace_posix, value)
        return value

    def _strip_urls(self, value: str) -> str:
        def replace_url(match: re.Match[str]) -> str:
            raw = match.group(0)
            trimmed = raw.rstrip(".,;:!?)]}")
            trailing = raw[len(trimmed) :]
            cleaned = sanitize_url(trimmed)
            return (cleaned or "<url>") + trailing

        return _URL_IN_TEXT.sub(replace_url, value)

    def text(
        self,
        raw: Any,
        *,
        max_len: int = 1000,
        omit_private_lines: bool = True,
    ) -> str | None:
        if not isinstance(raw, str):
            return None
        try:
            value = self._strip_urls(raw)
            value = self._strip_paths(value)
            if self._extra_literals is not None:
                value = self._extra_literals.sub("{{private_value}}", value)
            if self._redactor is not None:
                value = self._redactor.text(value)
            for pattern, replacement in _CREDENTIAL_PATTERNS:
                value = pattern.sub(replacement, value)
            value = sensitive_patterns.redact(value)
            if sensitive_patterns.warnings(value):
                return None
            if omit_private_lines:
                kept: list[str] = []
                skip_next = False
                for line in value.splitlines():
                    stripped = line.strip()
                    if skip_next:
                        if stripped:
                            kept.append("[omitted: sensitive content]")
                            skip_next = False
                        continue
                    decl = practice_privacy.private_declaration(line)
                    if decl is not None:
                        kept.append("[omitted: sensitive content]")
                        if decl is True:
                            skip_next = True
                    else:
                        kept.append(line)
                value = "\n".join(kept)
            value = value.strip()
            if len(value) > max_len:
                value = value[: max(0, max_len - 1)].rstrip() + "…"
            return value
        except Exception:
            return None

    def instruction(self, raw: Any) -> tuple[str | None, bool]:
        if not isinstance(raw, str) or not raw.strip():
            return None, False
        cleaned = self.text(raw, max_len=MAX_INSTRUCTION_CHARS, omit_private_lines=True)
        if cleaned is None:
            return None, True
        lines = [line.strip() for line in cleaned.splitlines() if line.strip()]
        if not lines or all(line == "[omitted: sensitive content]" for line in lines):
            return None, True
        return cleaned, "[omitted: sensitive content]" in lines

    def data(self, value: Any, *, depth: int = 0) -> Any:
        if depth > 12:
            return "[truncated]"
        if value is None or isinstance(value, (bool, int, float)):
            return value
        if isinstance(value, str):
            cleaned = self.text(value, max_len=12_000, omit_private_lines=True)
            return cleaned if cleaned is not None else "[omitted: sensitive content]"
        if isinstance(value, dict):
            return {str(k)[:120]: self.data(v, depth=depth + 1) for k, v in list(value.items())[:100]}
        if isinstance(value, (list, tuple)):
            return [self.data(item, depth=depth + 1) for item in list(value)[:200]]
        return str(type(value).__name__)


def sanitize_url(url: str | None) -> str | None:
    """Return origin-only http(s) URL (scheme://host[:port]) or None; never raises."""
    if not isinstance(url, str) or not url.strip():
        return None
    try:
        parts = urlsplit(url.strip())
        scheme = parts.scheme.lower()
        if scheme not in {"http", "https"} or not parts.hostname:
            return None
        host = parts.hostname.lower()
        port = parts.port
    except ValueError:
        return None
    host_fmt = f"[{host}]" if ":" in host else host
    port_str = f":{port}" if port is not None else ""
    return f"{scheme}://{host_fmt}{port_str}"


def source_location(exc: BaseException | None = None, *, fallback: str = "") -> str:
    """Return a package-relative file:line location without exposing OS user paths."""
    try:
        tb = exc.__traceback__ if exc is not None else None
        last_match = ""
        while tb is not None:
            frame_file = Path(tb.tb_frame.f_code.co_filename)
            with suppress(ValueError, OSError):
                rel = frame_file.resolve().relative_to(_PACKAGE_ROOT).as_posix()
                if not rel.startswith("diagnostics.py"):
                    last_match = f"student_workspace/{rel}:{tb.tb_lineno}"
            tb = tb.tb_next
        return last_match or fallback
    except Exception:
        return fallback


def classify_error(
    root: Path,
    exc: BaseException | None,
    *,
    fallback_category: str = "unexpected_error",
    fallback_location: str = "",
) -> tuple[str, str, str | None]:
    """Map an exception to a sanitized failure category, location, and safe hint. Never raises."""
    try:
        if not is_enabled(root):
            return fallback_category, fallback_location, None
        loc = source_location(exc, fallback=fallback_location)
        if exc is None:
            return fallback_category, loc, None
        name = type(exc).__name__
        if name == "FolderTaken":
            return "folder_taken", loc, "Application folder already exists."
        if name == "ProviderError":
            status_code = getattr(exc, "status", 0)
            if status_code in {401, 403}:
                cat = "provider_auth_error"
            elif status_code == 429:
                cat = "provider_rate_limit"
            else:
                cat = "provider_error"
            hint = Sanitizer(root).text(str(exc), max_len=200)
            return cat, loc, hint
        if isinstance(exc, WorkspaceStateError):
            msg = str(exc)
            low = msg.casefold()
            if "personal details changed" in low:
                cat = "details_revision_stale"
            elif "attachment changed" in low or "sha-256" in low:
                cat = "attachment_mismatch"
            elif "confirm this exact package" in low or "approved package changed" in low:
                cat = "package_not_confirmed"
            elif "package changed" in low or "link changed" in low:
                cat = "package_stale"
            elif "not on the board" in low:
                cat = "opportunity_missing"
            elif "exceeds" in low or "within" in low:
                cat = "field_limit_exceeded"
            elif "authorize" in low:
                cat = "unauthorized_personal_detail"
            elif "available choices" in low:
                cat = "invalid_option"
            elif "larger than" in low or "file type" in low:
                cat = "attachment_constraint"
            elif "résumé" in low or "studio" in low:
                cat = "resume_mismatch"
            elif "application browser" in low or "open the form" in low:
                cat = "browser_not_open"
            elif "left the" in low:
                cat = "browser_navigation_mismatch"
            elif "greenhouse" in low:
                cat = "greenhouse_verification_error"
            elif "pdf" in low or "typst" in low:
                cat = "pdf_render_error"
            elif "another change is being saved" in low:
                cat = "lock_timeout"
            else:
                cat = "validation_error"
            hint = Sanitizer(root).text(msg, max_len=200)
            return cat, loc, hint
        if "Timeout" in name:
            return "browser_timeout" if "playwright" in type(exc).__module__ else "timeout", loc, None
        if "playwright" in type(exc).__module__:
            return "browser_error", loc, None
        if isinstance(exc, OSError):
            return "io_error", loc, None
        return fallback_category, loc, None
    except Exception:
        return fallback_category, fallback_location, None


def _sanitize_counts(value: Any) -> dict[str, int]:
    if not isinstance(value, dict):
        return {}
    cleaned: dict[str, int] = {}
    for k, v in list(value.items())[:30]:
        if isinstance(k, str) and k.strip() and isinstance(v, int) and not isinstance(v, bool) and v >= 0:
            cleaned[re.sub(r"[^a-zA-Z0-9_.-]", "_", k.strip())[:40]] = v
    return cleaned


def _sanitize_meta(sanitizer: Sanitizer, meta: dict[str, Any] | None) -> dict[str, Any]:
    """Strict allowlist of diagnostic event metadata fields."""
    if not meta:
        return {}
    allowed_scalars = {
        "opportunity_id",
        "status",
        "from_status",
        "to_status",
        "has_link",
        "has_posting",
        "posting_kind",
        "char_count",
        "word_count",
        "has_source_sha256",
        "has_interview_date",
        "archived",
        "version_id",
        "request_id",
        "artifact_type",
        "reference_count",
        "is_rescan",
        "replaced_prior_package",
        "prior_answer_count",
        "prior_file_count",
        "prior_confirmed",
        "via_browser",
        "field_count",
        "needs_label_count",
        "private_field_count",
        "never_held_count",
        "fee_detected",
        "warning_count",
        "added_count",
        "revealed_count",
        "cleared_count",
        "run_id",
        "model",
        "source",
        "task",
        "template",
        "starting_point",
        "chosen_version_id",
        "author_rounds",
        "reader_rounds",
        "stop",
        "pages",
        "error_count",
        "finding_count",
        "can_preview",
        "question_count",
        "ambiguous_label_count",
        "ai_labelled_count",
        "drafted_count",
        "skipped_count",
        "private_placeholder_count",
        "manual_placeholder_count",
        "edited_answer_count",
        "total_answer_count",
        "answer_count",
        "file_count",
        "upload_field_count",
        "resume_designated",
        "wording_review_count",
        "browser",
        "hosted",
        "state",
        "from_state",
        "to_state",
        "filled_count",
        "missed_count",
        "unsupported_count",
        "unreachable_count",
        "reload_passes",
        "mismatch_count",
        "structure_mismatch_count",
        "value_mismatch_count",
        "helper_attempts",
        "helper_successes",
        "notes_count",
        "submission_id",
        "method",
        "has_resume",
        "corrects",
        "retries",
        "turns",
        "evidence_count",
        "proposal_count",
        "failure_category",
        "source_location",
        "instruction_omitted",
        "choice",
    }
    allowed_hashes = {"package_hash", "prior_package_hash", "binding"}
    allowed_paths = {
        "folder",
        "request_path",
        "attached_path",
        "revision_path",
        "pdf_path",
        "output_ref",
        "ai_record_ref",
        "superseded_draft_ref",
        "document_ref",
    }
    allowed_counts = {"field_kinds", "missed_by_kind", "unsupported_by_kind", "mismatch_kinds", "coverage"}
    allowed_lists = {"changed_fields", "proposal_kinds", "tools", "artifact_refs"}

    out: dict[str, Any] = {}
    for key, val in meta.items():
        if val is None:
            continue
        if key in allowed_scalars:
            if isinstance(val, (bool, int)):
                out[key] = val
            elif isinstance(val, str):
                cleaned = sanitizer.text(val, max_len=240, omit_private_lines=True)
                if cleaned:
                    out[key] = cleaned
        elif key in allowed_hashes and isinstance(val, str) and re.fullmatch(r"[0-9a-f]{8,64}", val):
            out[key] = val[:12]
        elif key == "url" and isinstance(val, str):
            u = sanitize_url(val)
            if u:
                out["url_origin"] = u
        elif key == "student_instruction" and isinstance(val, str):
            instr, omitted = sanitizer.instruction(val)
            if instr:
                out["student_instruction"] = instr
            if omitted:
                out["instruction_omitted"] = True
        elif key == "failure_hint" and isinstance(val, str):
            cleaned = sanitizer.text(val, max_len=200, omit_private_lines=True)
            if cleaned:
                out["failure_hint"] = cleaned
        elif key in allowed_paths and isinstance(val, str):
            cleaned_path = sanitizer.text(val.replace("\\", "/"), max_len=240, omit_private_lines=True)
            if cleaned_path and not cleaned_path.startswith("/") and ".." not in cleaned_path.split("/"):
                out[key] = cleaned_path
        elif key in allowed_counts:
            c = _sanitize_counts(val)
            if c:
                out[key] = c
        elif key in allowed_lists and isinstance(val, (list, tuple)):
            if key == "tools":
                tools_out: list[dict[str, Any]] = []
                for item in val[:30]:
                    if isinstance(item, dict) and isinstance(item.get("tool"), str):
                        tools_out.append(
                            {
                                "tool": re.sub(r"[^a-zA-Z0-9_.-]", "_", item["tool"])[:64],
                                "outcome": "error" if item.get("outcome") == "error" else "ok",
                            }
                        )
                if tools_out:
                    out["tools"] = tools_out
            else:
                items = [
                    cleaned
                    for item in val[:20]
                    if isinstance(item, str)
                    and (cleaned := sanitizer.text(item, max_len=160, omit_private_lines=True))
                ]
                if items:
                    out[key] = items
    return out


def _read_events_file(root: Path, app_dir: Path) -> dict[str, Any]:
    path = _safe_child(root, app_dir, "events.json")
    default: dict[str, Any] = {"schema_version": "1.0", "application_id": app_dir.name, "events": []}
    if not path.exists():
        return default
    try:
        doc = read_json(path, default)
    except WorkspaceStateError:
        return default
    events = doc.get("events")
    if not isinstance(events, list):
        return default
    return {
        "schema_version": "1.0",
        "application_id": app_dir.name,
        "events": [row for row in events if isinstance(row, dict) and isinstance(row.get("ts"), str)],
    }


def _file_timestamp(path: Path) -> datetime:
    if path.suffix == ".json":
        with suppress(Exception):
            doc = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(doc, dict):
                for key in ("created_at", "ts"):
                    val = doc.get(key)
                    if isinstance(val, str):
                        return parse_timestamp(val, key)
                events = doc.get("events")
                if isinstance(events, list) and events and isinstance(events[-1], dict):
                    ts = events[-1].get("ts")
                    if isinstance(ts, str):
                        return parse_timestamp(ts, "ts")
    return datetime.fromtimestamp(path.stat().st_mtime, tz=UTC)


def _owned_app_dirs(root: Path, diag_root: Path) -> list[Path]:
    if not diag_root.is_dir() or _is_link(diag_root):
        return []
    dirs: list[Path] = []
    for entry in sorted(diag_root.iterdir(), key=lambda p: p.name):
        if not _APP_ID.fullmatch(entry.name):
            continue
        if _is_link(entry) or not entry.is_dir():
            continue
        dirs.append(secure_workspace_path(root, diag_root, entry, "application diagnostics"))
    return dirs


def _safe_remove_empty_dir(root: Path, allowed_root: Path, folder: Path) -> None:
    if not folder.exists() or _is_link(folder) or not folder.is_dir():
        return
    checked = secure_workspace_path(root, allowed_root, folder, "diagnostics folder")
    if not any(checked.iterdir()):
        checked.rmdir()


def _safe_unlink_file(root: Path, allowed_root: Path, path: Path) -> int:
    if not path.exists() or _is_link(path) or not path.is_file():
        return 0
    checked = secure_workspace_path(root, allowed_root, path, "diagnostic file")
    size = checked.stat().st_size
    checked.unlink()
    return size


def _safe_remove_app_dir(root: Path, diag_root: Path, app_dir: Path) -> int:
    """Delete only owned diagnostic files inside a validated app_dir without following links."""
    if not app_dir.exists() or _is_link(app_dir) or not app_dir.is_dir():
        return 0
    app_dir = secure_workspace_path(root, diag_root, app_dir, "application diagnostics")
    removed_bytes = 0
    for sub_name in ("ai", "drafts"):
        sub = app_dir / sub_name
        if sub.exists() and not _is_link(sub) and sub.is_dir():
            sub_checked = secure_workspace_path(root, app_dir, sub, "diagnostics subdir")
            for child in list(sub_checked.iterdir()):
                if _is_link(child):
                    continue
                if child.is_file() and (
                    _is_diagnostic_json(sub_name, child.name) or _is_diag_temp(child.name)
                ):
                    removed_bytes += _safe_unlink_file(root, sub_checked, child)
            _safe_remove_empty_dir(root, app_dir, sub_checked)
    for child in list(app_dir.iterdir()):
        if _is_link(child):
            continue
        if child.is_file() and (child.name == "events.json" or _is_diag_temp(child.name)):
            removed_bytes += _safe_unlink_file(root, app_dir, child)
    _safe_remove_empty_dir(root, diag_root, app_dir)
    return removed_bytes


def _owned_artifacts(root: Path, app_dir: Path) -> list[tuple[str, Path]]:
    """Return all owned diagnostic files under app_dir as (kind, path)."""
    items: list[tuple[str, Path]] = []
    for child in sorted(app_dir.iterdir()):
        if not child.is_file() or _is_link(child):
            continue
        if child.name == "events.json":
            items.append(("events", secure_workspace_path(root, app_dir, child, "events")))
        elif _is_diag_temp(child.name):
            items.append(("temp", secure_workspace_path(root, app_dir, child, "diagnostic temp")))
    for sub_name in ("ai", "drafts"):
        sub = app_dir / sub_name
        if sub.exists() and not _is_link(sub) and sub.is_dir():
            sub_checked = secure_workspace_path(root, app_dir, sub, sub_name)
            for child in sorted(sub_checked.iterdir()):
                if not child.is_file() or _is_link(child):
                    continue
                if _is_diagnostic_json(sub_name, child.name):
                    items.append((sub_name, secure_workspace_path(root, sub_checked, child, sub_name)))
                elif _is_diag_temp(child.name):
                    items.append(("temp", secure_workspace_path(root, sub_checked, child, "diagnostic temp")))
    return items


def _prune_locked(
    root: Path, *, now: datetime | None = None, max_bytes: int = MAX_TOTAL_BYTES
) -> dict[str, int]:
    diag_root = _diag_root(root, create=False)
    if not diag_root.exists():
        return {"expired_files": 0, "evicted_files": 0, "total_bytes": 0}
    current_time = now.astimezone(UTC) if now is not None else datetime.now(UTC)
    cutoff = current_time - timedelta(days=RETENTION_DAYS)
    expired_files = 0
    evicted_files = 0

    for app_dir in _owned_app_dirs(root, diag_root):
        for kind, path in _owned_artifacts(root, app_dir):
            if kind in {"ai", "drafts", "temp"}:
                try:
                    ts = _file_timestamp(path)
                except OSError, WorkspaceStateError:
                    ts = current_time
                if ts < cutoff:
                    _safe_unlink_file(root, app_dir, path)
                    expired_files += 1
            elif kind == "events":
                doc = _read_events_file(root, app_dir)
                kept_events = []
                dropped = 0
                for ev in doc["events"]:
                    try:
                        ev_ts = parse_timestamp(ev["ts"], "ts")
                    except WorkspaceStateError:
                        dropped += 1
                        continue
                    if ev_ts >= cutoff:
                        kept_events.append(ev)
                    else:
                        dropped += 1
                if not kept_events:
                    _safe_unlink_file(root, app_dir, path)
                    if dropped:
                        expired_files += 1
                elif dropped:
                    _atomic_json_exclusive(root, app_dir, path, {**doc, "events": kept_events})
                    expired_files += 1

        for sub_name in ("ai", "drafts"):
            _safe_remove_empty_dir(root, app_dir, app_dir / sub_name)
        _safe_remove_empty_dir(root, diag_root, app_dir)

    # Enforce workspace total byte cap, evicting abandoned temps and oldest artifacts first.
    artifacts: list[tuple[int, datetime, int, Path, Path, str, int]] = []
    total_bytes = 0
    for app_dir in _owned_app_dirs(root, diag_root):
        for kind, path in _owned_artifacts(root, app_dir):
            try:
                size = path.stat().st_size
                ts = _file_timestamp(path)
            except OSError, WorkspaceStateError:
                continue
            total_bytes += size
            # Evict abandoned temps first, then bulky drafts/AI records before events.json summaries.
            tier = 0 if kind == "temp" else 1
            priority = 0 if kind in {"temp", "drafts", "ai"} else 1
            artifacts.append((tier, ts, priority, app_dir, path, kind, size))

    if total_bytes > max_bytes:
        artifacts.sort(key=lambda item: (item[0], item[1], item[2], item[4].name))
        for _tier, _ts, _prio, app_dir, path, kind, size in artifacts:
            if total_bytes <= max_bytes:
                break
            if kind in {"temp", "drafts", "ai"}:
                total_bytes -= _safe_unlink_file(root, app_dir, path)
                evicted_files += 1
                _safe_remove_empty_dir(root, app_dir, path.parent)
                _safe_remove_empty_dir(root, diag_root, app_dir)
            else:
                doc = _read_events_file(root, app_dir)
                events = doc["events"]
                if len(events) > 1 and size > max_bytes // 4:
                    kept = events[len(events) // 2 :]
                    _atomic_json_exclusive(root, app_dir, path, {**doc, "events": kept})
                    new_size = path.stat().st_size
                    total_bytes -= max(0, size - new_size)
                    evicted_files += 1
                if total_bytes > max_bytes and path.exists():
                    total_bytes -= _safe_unlink_file(root, app_dir, path)
                    evicted_files += 1
                    _safe_remove_empty_dir(root, diag_root, app_dir)

    final_bytes = 0
    for app_dir in _owned_app_dirs(root, diag_root):
        for _kind, path in _owned_artifacts(root, app_dir):
            with suppress(OSError):
                final_bytes += path.stat().st_size
    with _SESSIONS_LOCK:
        _LAST_PRUNE[root.resolve()] = time.monotonic()
    return {"expired_files": expired_files, "evicted_files": evicted_files, "total_bytes": final_bytes}


def prune(root: Path, *, now: datetime | None = None, max_bytes: int = MAX_TOTAL_BYTES) -> dict[str, int]:
    """Delete expired (>7 days) and over-cap (>100 MB) diagnostic records even when turned off."""
    root, _metadata = require_workspace(root)
    diag_root = _diag_root(root, create=False)
    if not diag_root.exists():
        with _SESSIONS_LOCK:
            _LAST_PRUNE[root.resolve()] = time.monotonic()
        return {"expired_files": 0, "evicted_files": 0, "total_bytes": 0}
    with workspace_lock(root, _LOCK_NAME):
        return _prune_locked(root, now=now, max_bytes=max_bytes)


def prune_if_due(root: Path) -> None:
    try:
        resolved = Path(root).expanduser().resolve()
        with _SESSIONS_LOCK:
            last = _LAST_PRUNE.get(resolved)
        if last is not None and (time.monotonic() - last) < PRUNE_INTERVAL_SECONDS:
            return
        prune(resolved)
    except Exception:
        return


def _status_locked(root: Path, *, prune_due: bool = False) -> dict[str, Any]:
    if prune_due:
        resolved = root.resolve()
        with _SESSIONS_LOCK:
            last = _LAST_PRUNE.get(resolved)
        if last is None or (time.monotonic() - last) >= PRUNE_INTERVAL_SECONDS:
            with suppress(Exception):
                _prune_locked(root)
    diag_root = _diag_root(root, create=False)
    total_bytes = 0
    app_count = 0
    if diag_root.exists():
        for app_dir in _owned_app_dirs(root, diag_root):
            files = _owned_artifacts(root, app_dir)
            if files:
                app_count += 1
            for _kind, path in files:
                with suppress(OSError):
                    total_bytes += path.stat().st_size
    return {
        "enabled": is_enabled(root),
        "retention_days": RETENTION_DAYS,
        "cap_mb": MAX_TOTAL_BYTES // (1024 * 1024),
        "total_bytes": total_bytes,
        "application_count": app_count,
    }


def status(root: Path) -> dict[str, Any]:
    root, _metadata = require_workspace(root)
    with workspace_lock(root, _LOCK_NAME):
        return _status_locked(root, prune_due=True)


def clear_all(root: Path) -> dict[str, Any]:
    """Delete only owned diagnostic records under .student-workspace/diagnostics/."""
    root, _metadata = require_workspace(root)
    diag_root = _diag_root(root, create=False)
    cleared_apps = 0
    cleared_bytes = 0
    with workspace_lock(root, _LOCK_NAME):
        if diag_root.exists():
            for app_dir in _owned_app_dirs(root, diag_root):
                removed = _safe_remove_app_dir(root, diag_root, app_dir)
                cleared_bytes += removed
                cleared_apps += 1
            _safe_remove_empty_dir(root, root / STATE_DIR, diag_root)
        return {"cleared_apps": cleared_apps, "cleared_bytes": cleared_bytes, **_status_locked(root)}


def on_forget(root: Path, application_id: str) -> None:
    """Remove diagnostics for a forgotten application; never raises into caller."""
    try:
        _validate_app_id(application_id)
        root, _metadata = require_workspace(root)
        diag_root = _diag_root(root, create=False)
        if not diag_root.exists():
            return
        with workspace_lock(root, _LOCK_NAME):
            app_dir = _app_dir(root, application_id, create=False)
            if app_dir.exists():
                _safe_remove_app_dir(root, diag_root, app_dir)
            _safe_remove_empty_dir(root, root / STATE_DIR, diag_root)
    except Exception:
        return


def _sanitize_str(
    sanitizer: Sanitizer, value: Any, *, max_len: int = 1000, omit_private_lines: bool = True
) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = sanitizer.text(value, max_len=max_len, omit_private_lines=omit_private_lines)
    if cleaned is None:
        return "[omitted: sensitive content]" if value.strip() else None
    return cleaned


def _sanitize_str_list(
    sanitizer: Sanitizer, value: Any, *, max_items: int = 50, max_len: int = 1000
) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    out: list[str] = []
    for item in value[:max_items]:
        cleaned = _sanitize_str(sanitizer, item, max_len=max_len)
        if cleaned is not None:
            out.append(cleaned)
    return out


def _sanitize_rel_path(sanitizer: Sanitizer, value: Any, *, max_len: int = 240) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    cleaned = sanitizer.text(value.replace("\\", "/"), max_len=max_len, omit_private_lines=True)
    if not cleaned or cleaned.startswith("/") or ".." in cleaned.split("/"):
        return None
    return cleaned


def _sanitize_hash(value: Any) -> str | None:
    if isinstance(value, str) and re.fullmatch(r"[0-9a-f]{8,64}", value):
        return value[:12]
    return None


def _sanitize_document_draft(sanitizer: Sanitizer, payload: dict[str, Any]) -> dict[str, Any] | None:
    out: dict[str, Any] = {}
    if (title := _sanitize_str(sanitizer, payload.get("title"), max_len=240)) is not None:
        out["title"] = title
    if (text := _sanitize_str(sanitizer, payload.get("text"), max_len=100_000)) is not None:
        out["text"] = text
    origin = payload.get("origin")
    if origin in {"ai", "student"}:
        out["origin"] = origin
    if (source := _sanitize_rel_path(sanitizer, payload.get("source"))) is not None:
        out["source"] = source
    created_at = payload.get("created_at")
    if isinstance(created_at, str):
        with suppress(WorkspaceStateError):
            parse_timestamp(created_at, "created_at")
            out["created_at"] = created_at
    return out or None


def _sanitize_tailored_plan(sanitizer: Sanitizer, raw_plan: Any) -> dict[str, Any]:
    if not isinstance(raw_plan, dict):
        return {}
    plan_out: dict[str, Any] = {}
    raw_sections = raw_plan.get("sections")
    if isinstance(raw_sections, list):
        sections_out: list[dict[str, Any]] = []
        for sec in raw_sections[:20]:
            if not isinstance(sec, dict):
                continue
            entries_out: list[dict[str, Any]] = []
            raw_entries = sec.get("entries")
            if isinstance(raw_entries, list):
                for entry in raw_entries[:40]:
                    if not isinstance(entry, dict):
                        continue
                    fields_out: dict[str, str | None] = {}
                    raw_fields = entry.get("fields")
                    if isinstance(raw_fields, dict):
                        for fkey in ("title", "subtitle", "tech", "details", "note", "dates", "location"):
                            if fkey in raw_fields:
                                val = raw_fields[fkey]
                                fields_out[fkey] = (
                                    None if val is None else _sanitize_str(sanitizer, val, max_len=600)
                                )
                    bullets_out: list[dict[str, Any]] = []
                    raw_bullets = entry.get("bullets")
                    if isinstance(raw_bullets, list):
                        for bullet in raw_bullets[:30]:
                            if not isinstance(bullet, dict):
                                continue
                            bullets_out.append(
                                {
                                    "id": None
                                    if bullet.get("id") is None
                                    else _sanitize_str(sanitizer, bullet.get("id"), max_len=80),
                                    "text": _sanitize_str(sanitizer, bullet.get("text"), max_len=1500),
                                    "evidence": _sanitize_str_list(
                                        sanitizer, bullet.get("evidence"), max_items=20, max_len=80
                                    ),
                                    "addresses": _sanitize_str_list(
                                        sanitizer, bullet.get("addresses"), max_items=20, max_len=240
                                    ),
                                }
                            )
                    entries_out.append(
                        {
                            "id": None
                            if entry.get("id") is None
                            else _sanitize_str(sanitizer, entry.get("id"), max_len=80),
                            "kind": _sanitize_str(sanitizer, entry.get("kind"), max_len=60),
                            "fields": fields_out,
                            "bullets": bullets_out,
                        }
                    )
            sections_out.append(
                {
                    "id": None
                    if sec.get("id") is None
                    else _sanitize_str(sanitizer, sec.get("id"), max_len=80),
                    "kind": _sanitize_str(sanitizer, sec.get("kind"), max_len=60),
                    "title": _sanitize_str(sanitizer, sec.get("title"), max_len=160),
                    "entries": entries_out,
                }
            )
        plan_out["sections"] = sections_out
    raw_skills = raw_plan.get("skills")
    if isinstance(raw_skills, list):
        skills_out = []
        for sk in raw_skills[:20]:
            if isinstance(sk, dict):
                skills_out.append(
                    {
                        "label": _sanitize_str(sanitizer, sk.get("label"), max_len=120),
                        "value": _sanitize_str(sanitizer, sk.get("value"), max_len=500),
                    }
                )
        plan_out["skills"] = skills_out
    if "questions" in raw_plan:
        plan_out["questions"] = _sanitize_str_list(
            sanitizer, raw_plan.get("questions"), max_items=30, max_len=600
        )
    if "highlights" in raw_plan:
        plan_out["highlights"] = _sanitize_str_list(
            sanitizer, raw_plan.get("highlights"), max_items=20, max_len=600
        )
    return plan_out


def _sanitize_tailored_resume_draft(sanitizer: Sanitizer, payload: dict[str, Any]) -> dict[str, Any] | None:
    out: dict[str, Any] = {}
    for key, max_len in (("starting_point", 120), ("template", 80), ("stop", 240)):
        if (val := _sanitize_str(sanitizer, payload.get(key), max_len=max_len)) is not None:
            out[key] = val
    for key in ("starting_point_hash", "posting_hash", "library_hash"):
        if (h := _sanitize_hash(payload.get(key))) is not None:
            out[key] = h
    rounds = payload.get("reader_rounds")
    if isinstance(rounds, int) and not isinstance(rounds, bool) and rounds >= 0:
        out["reader_rounds"] = rounds
    if isinstance(payload.get("preview"), bool):
        out["preview"] = payload["preview"]
    if isinstance(payload.get("plan"), dict):
        out["plan"] = _sanitize_tailored_plan(sanitizer, payload["plan"])
    raw_checks = payload.get("checks")
    if isinstance(raw_checks, dict):
        checks_out: dict[str, Any] = {}
        pages = raw_checks.get("pages")
        if isinstance(pages, int) and not isinstance(pages, bool) and pages >= 0:
            checks_out["pages"] = pages
        fill = raw_checks.get("fill")
        if isinstance(fill, (int, float)) and not isinstance(fill, bool):
            checks_out["fill"] = fill
        if "errors" in raw_checks:
            checks_out["errors"] = _sanitize_str_list(sanitizer, raw_checks.get("errors"), max_items=30)
        if "warnings" in raw_checks:
            checks_out["warnings"] = _sanitize_str_list(sanitizer, raw_checks.get("warnings"), max_items=30)
        if cov := _sanitize_counts(raw_checks.get("coverage")):
            checks_out["coverage"] = cov
        if "overflow_passages" in raw_checks:
            checks_out["overflow_passages"] = _sanitize_str_list(
                sanitizer, raw_checks.get("overflow_passages"), max_items=20, max_len=400
            )
        if isinstance(raw_checks.get("findings"), list):
            checks_out["findings"] = [
                {
                    "level": _sanitize_str(sanitizer, row.get("level"), max_len=40),
                    "code": _sanitize_str(sanitizer, row.get("code"), max_len=80),
                    "message": _sanitize_str(sanitizer, row.get("message"), max_len=400),
                }
                for row in raw_checks["findings"][:30]
                if isinstance(row, dict)
            ]
        out["checks"] = checks_out
    raw_findings = payload.get("findings")
    if isinstance(raw_findings, list):
        findings_out: list[Any] = []
        for item in raw_findings[:30]:
            if isinstance(item, str):
                cleaned = _sanitize_str(sanitizer, item, max_len=600)
                if cleaned is not None:
                    findings_out.append(cleaned)
            elif isinstance(item, dict):
                findings_out.append(
                    {
                        "id": _sanitize_str(sanitizer, item.get("id"), max_len=80),
                        "kind": _sanitize_str(sanitizer, item.get("kind"), max_len=80),
                        "quote": _sanitize_str(sanitizer, item.get("quote"), max_len=600),
                        "comment": _sanitize_str(sanitizer, item.get("comment"), max_len=600),
                    }
                )
        out["findings"] = findings_out
    raw_saved = payload.get("saved")
    if isinstance(raw_saved, dict):
        saved_out: dict[str, Any] = {}
        if (ver := _sanitize_str(sanitizer, raw_saved.get("version"), max_len=80)) is not None:
            saved_out["version"] = ver
        reviews = raw_saved.get("wording_reviews")
        if isinstance(reviews, list):
            saved_out["wording_review_count"] = len(reviews)
        if saved_out:
            out["saved"] = saved_out
    return out or None


def _sanitize_superseded_draft(sanitizer: Sanitizer, kind: str, payload: Any) -> dict[str, Any] | None:
    """Explicitly allowlist expected fields for superseded AI drafts; drop unrecognized keys."""
    if not isinstance(payload, dict):
        return None
    if kind == "document":
        return _sanitize_document_draft(sanitizer, payload)
    if kind == "tailored-resume":
        return _sanitize_tailored_resume_draft(sanitizer, payload)
    out: dict[str, Any] = {}
    if (title := _sanitize_str(sanitizer, payload.get("title"), max_len=240)) is not None:
        out["title"] = title
    if (text := _sanitize_str(sanitizer, payload.get("text"), max_len=100_000)) is not None:
        out["text"] = text
    return out or None


def _sanitize_output_summary(sanitizer: Sanitizer, summary: Any) -> dict[str, Any] | None:
    if not isinstance(summary, dict):
        return None
    allowed_ints = (
        "char_count",
        "word_count",
        "pages",
        "error_count",
        "warning_count",
        "finding_count",
        "question_count",
        "drafted_count",
        "ai_labelled_count",
    )
    out: dict[str, Any] = {}
    for key in allowed_ints:
        val = summary.get(key)
        if isinstance(val, int) and not isinstance(val, bool) and val >= 0:
            out[key] = val
    if (stop := _sanitize_str(sanitizer, summary.get("stop"), max_len=240)) is not None:
        out["stop"] = stop
    if isinstance(summary.get("truncated"), bool):
        out["truncated"] = summary["truncated"]
    return out or None


def preserve_superseded_draft(root: Path, application_id: str, kind: str, payload: Any) -> str | None:
    """Preserve a sanitized copy of a superseded AI-generated draft in temporary diagnostics."""
    try:
        if not is_enabled(root):
            return None
        _validate_app_id(application_id)
        root, _metadata = require_workspace(root)
        sanitizer = Sanitizer(root)
        safe_kind = re.sub(r"[^a-z0-9_-]", "-", kind.lower()).strip("-")[:32] or "draft"
        cleaned_payload = _sanitize_superseded_draft(sanitizer, safe_kind, payload)
        if cleaned_payload is None:
            return None
        document = {
            "schema_version": "1.0",
            "created_at": utc_now(),
            "application_id": application_id,
            "kind": safe_kind,
            "draft": cleaned_payload,
        }
        raw = (json.dumps(document, indent=2, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
        if len(raw) > MAX_DRAFT_BYTES:
            document["draft"] = {
                "truncated": True,
                "summary": sanitizer.text(json.dumps(cleaned_payload, ensure_ascii=False), max_len=2000),
            }
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        name = f"{safe_kind}-{stamp}-{secrets.token_hex(4)}.json"
        with workspace_lock(root, _LOCK_NAME):
            if not is_enabled(root) or not _application_exists(root, application_id):
                return None
            app_dir = _app_dir(root, application_id, create=True)
            path = _safe_child(root, app_dir, "drafts", name, create_parent=True)
            _atomic_json_exclusive(root, app_dir, path, document)
            _prune_locked(root)
            return path.relative_to(root).as_posix()
    except Exception:
        return None


def _append_event(
    root: Path, application_id: str, event: dict[str, Any], *, deduplicate_nav: bool = False
) -> None:
    app_dir = _app_dir(root, application_id, create=True)
    path = _safe_child(root, app_dir, "events.json")
    doc = _read_events_file(root, app_dir)
    events = doc["events"]
    if deduplicate_nav and events:
        last = events[-1]
        if last.get("session_id") == event["session_id"] and last.get("action") == event["action"]:
            return
    events.append(event)
    if len(events) > MAX_EVENTS_PER_APP:
        events = events[-MAX_EVENTS_PER_APP:]
    _atomic_json_exclusive(root, app_dir, path, {**doc, "events": events})
    _prune_locked(root)


def record(
    root: Path,
    application_id: str,
    action: str,
    *,
    outcome: str = "ok",
    duration_ms: float = 0.0,
    meta: dict[str, Any] | None = None,
    deduplicate_nav: bool = False,
) -> None:
    """Record one allowlisted, sanitized diagnostic event for an application. Never raises."""
    try:
        if not is_enabled(root):
            return
        _validate_app_id(application_id)
        root, _metadata = require_workspace(root)
        session = current_session(root)
        sanitizer = Sanitizer(root)
        safe_action = re.sub(r"[^a-zA-Z0-9_.-]", "_", action)[:64]
        safe_outcome = outcome if outcome in {"ok", "error", "skipped", "partial"} else "ok"
        event = {
            "ts": utc_now(),
            "session_id": session["session_id"],
            "session_started_at": session["started_at"],
            "app_version": session["app_version"],
            "os": session["os"],
            "action": safe_action,
            "outcome": safe_outcome,
            "duration_ms": int(max(0.0, duration_ms)),
            "meta": _sanitize_meta(sanitizer, meta),
        }
        with workspace_lock(root, _LOCK_NAME):
            if not is_enabled(root) or not _application_exists(root, application_id):
                return
            _append_event(root, application_id, event, deduplicate_nav=deduplicate_nav)
    except Exception:
        return


def record_ai_interaction(
    root: Path,
    application_id: str,
    *,
    action: str,
    run_id: str,
    task: str,
    model: str,
    source: str,
    outcome: str = "ok",
    duration_ms: float = 0.0,
    student_instruction: str | None = None,
    template: str | None = None,
    tools: list[dict[str, Any]] | None = None,
    evidence_count: int | None = None,
    retries: int = 0,
    output_ref: str | None = None,
    output_summary: dict[str, Any] | None = None,
    artifact_refs: list[str] | None = None,
    superseded_draft_ref: str | None = None,
    failure_category: str | None = None,
    source_location: str | None = None,
    failure_hint: str | None = None,
    extra_meta: dict[str, Any] | None = None,
) -> None:
    """Save a detailed sanitized AI record locally and append a compact correlated event."""
    try:
        if not is_enabled(root):
            return
        _validate_app_id(application_id)
        root, _metadata = require_workspace(root)
        session = current_session(root)
        sanitizer = Sanitizer(root)
        safe_run_id = run_id if _RUN_ID.fullmatch(run_id) else "airun_" + secrets.token_hex(8)
        instr, instr_omitted = sanitizer.instruction(student_instruction)
        safe_tools = [
            {
                "tool": re.sub(r"[^a-zA-Z0-9_.-]", "_", str(item.get("tool", "")))[:64],
                "outcome": "error" if item.get("outcome") == "error" else "ok",
            }
            for item in (tools or [])[:40]
            if isinstance(item, dict) and item.get("tool")
        ]
        safe_refs = [
            cleaned
            for item in (artifact_refs or [])[:20]
            if (cleaned := _sanitize_rel_path(sanitizer, item, max_len=200)) is not None
        ]
        safe_output_ref = _sanitize_rel_path(sanitizer, output_ref, max_len=200)
        safe_superseded_ref = _sanitize_rel_path(sanitizer, superseded_draft_ref, max_len=240)
        local_record: dict[str, Any] = {
            "schema_version": "1.0",
            "created_at": utc_now(),
            "session_id": session["session_id"],
            "application_id": application_id,
            "run_id": safe_run_id,
            "task": sanitizer.text(task, max_len=80) or "ai",
            "template": sanitizer.text(template, max_len=120) if template else None,
            "source": sanitizer.text(source, max_len=40),
            "model": sanitizer.text(model, max_len=120),
            "outcome": outcome if outcome in {"ok", "error", "partial"} else "ok",
            "duration_ms": int(max(0.0, duration_ms)),
            "retries": int(max(0, retries)),
            "student_instruction": instr,
            "instruction_omitted": instr_omitted,
            "tools": safe_tools,
            "evidence_count": evidence_count if isinstance(evidence_count, int) else None,
            "output_ref": safe_output_ref,
            "output_summary": _sanitize_output_summary(sanitizer, output_summary),
            "artifact_refs": safe_refs,
            "superseded_draft_ref": safe_superseded_ref,
            "failure_category": sanitizer.text(failure_category, max_len=80) if failure_category else None,
            "source_location": sanitizer.text(source_location, max_len=120) if source_location else None,
            "failure_hint": sanitizer.text(failure_hint, max_len=200) if failure_hint else None,
        }
        with workspace_lock(root, _LOCK_NAME):
            if not is_enabled(root) or not _application_exists(root, application_id):
                return
            app_dir = _app_dir(root, application_id, create=True)
            ai_path = _safe_child(root, app_dir, "ai", f"{safe_run_id}.json", create_parent=True)
            raw = (json.dumps(local_record, indent=2, ensure_ascii=False, sort_keys=True) + "\n").encode(
                "utf-8"
            )
            if len(raw) > MAX_DRAFT_BYTES:
                local_record["output_summary"] = {"truncated": True}
            _atomic_json_exclusive(root, app_dir, ai_path, local_record)
            ai_rel = ai_path.relative_to(root).as_posix()

            meta: dict[str, Any] = {
                **(extra_meta or {}),
                "run_id": safe_run_id,
                "task": task,
                "template": template,
                "source": source,
                "model": model,
                "retries": retries if retries else None,
                "tools": safe_tools or None,
                "evidence_count": evidence_count,
                "student_instruction": student_instruction,
                "instruction_omitted": True if instr_omitted else None,
                "output_ref": safe_output_ref,
                "artifact_refs": safe_refs or None,
                "superseded_draft_ref": safe_superseded_ref,
                "ai_record_ref": ai_rel,
                "failure_category": failure_category,
                "source_location": source_location,
                "failure_hint": failure_hint,
            }
            event = {
                "ts": utc_now(),
                "session_id": session["session_id"],
                "session_started_at": session["started_at"],
                "app_version": session["app_version"],
                "os": session["os"],
                "action": re.sub(r"[^a-zA-Z0-9_.-]", "_", action)[:64],
                "outcome": outcome if outcome in {"ok", "error", "partial"} else "ok",
                "duration_ms": int(max(0.0, duration_ms)),
                "meta": _sanitize_meta(sanitizer, meta),
            }
            _append_event(root, application_id, event)
    except Exception:
        return


def _format_meta(meta: dict[str, Any]) -> str:
    parts: list[str] = []
    for key, val in meta.items():
        if key == "tools" and isinstance(val, list):
            names = [f"{item['tool']}({item['outcome']})" for item in val if isinstance(item, dict)]
            if names:
                parts.append(f"tools=[{', '.join(names[:8])}]")
        elif isinstance(val, dict):
            compact = ", ".join(f"{k}:{v}" for k, v in val.items())
            if compact:
                parts.append(f"{key}={{{compact}}}")
        elif isinstance(val, list):
            compact = ", ".join(str(x) for x in val[:8])
            if compact:
                parts.append(f"{key}=[{compact}]")
        elif isinstance(val, bool):
            parts.append(f"{key}={'true' if val else 'false'}")
        else:
            parts.append(f"{key}={val!r}" if key == "student_instruction" else f"{key}=`{val}`")
    return ", ".join(parts)


def build_markdown_report(root: Path, application_id: str) -> dict[str, Any]:
    """Build a compact, chronological, strictly sanitized Markdown report for one application."""
    from . import applications, drafting, submissions

    root, _metadata = require_workspace(root)
    _validate_app_id(application_id)
    app = applications.find_application(root, application_id)
    prune_if_due(root)
    enabled = is_enabled(root)

    pkg_summary = "none"
    try:
        pkg_view = drafting.read(root, application_id)
        pkg = pkg_view.get("package")
        if isinstance(pkg, dict):
            h = str(pkg_view.get("hash") or "")[:12]
            pkg_summary = (
                f"`{h}` (confirmed: {bool(pkg_view.get('confirmed'))}, "
                f"valid: {pkg_view.get('valid')}, "
                f"fields: {len(pkg.get('fields', []))}, "
                f"answers: {sum(1 for v in pkg.get('answers', {}).values() if v)}, "
                f"files: {len(pkg.get('files', []))})"
            )
    except Exception:
        pkg_summary = "unavailable"

    sub_ids: list[str] = []
    try:
        for row in submissions.list_submissions(root, app):
            sid = row.get("submission_id")
            if isinstance(sid, str):
                sub_ids.append(sid)
    except Exception:
        pass

    events: list[dict[str, Any]] = []
    diag_root = _diag_root(root, create=False)
    if diag_root.exists():
        with workspace_lock(root, _LOCK_NAME):
            app_dir = _app_dir(root, application_id, create=False)
            if app_dir.exists():
                events = _read_events_file(root, app_dir)["events"]

    sanitizer = Sanitizer(root)
    safe_title = sanitizer.text(app.get("title", ""), max_len=160) or application_id
    safe_url = sanitize_url(app.get("link")) or "none"
    resume_info = app.get("resume") or {}
    resume_ref = resume_info.get("version_id") or "none"

    lines = [
        "# Application Debug Context",
        "",
        f"- **Application ID**: `{application_id}`",
        f"- **Title**: {safe_title}",
        f"- **Status**: `{app.get('status')}` (archived: `{bool(app.get('archived'))}`)",
        f"- **Folder**: `{app.get('path')}`",
        f"- **Opportunity ID**: `{app.get('opportunity_id') or 'none'}`",
        f"- **Form URL**: `{safe_url}`",
        f"- **Linked Resume**: `{resume_ref}`",
        f"- **Package**: {pkg_summary}",
        f"- **Submissions**: {', '.join(f'`{s}`' for s in sub_ids) if sub_ids else 'none'}",
        f"- **Diagnostics enabled**: `{'true' if enabled else 'false'}` "
        f"(7-day retention, {MAX_TOTAL_BYTES // (1024 * 1024)} MB workspace cap)",
        f"- **Local diagnostic folder**: `.student-workspace/{DIAGNOSTICS_FOLDER}/{application_id}/`",
        f"- **Generated at**: `{utc_now()}` (app `{__version__}`, OS `{_os_label()}`)",
        "",
    ]

    if not events:
        lines.append(
            "No diagnostic events recorded for this application yet."
            if enabled
            else "Diagnostics recording is currently off and no prior events remain for this application. "
            "Enable local diagnostics in Workspace settings to capture workflow events."
        )
    else:
        sessions: dict[str, list[dict[str, Any]]] = {}
        session_meta: dict[str, dict[str, Any]] = {}
        for event in events:
            sid = str(event.get("session_id") or "sess_unknown")
            sessions.setdefault(sid, []).append(event)
            if sid not in session_meta:
                session_meta[sid] = {
                    "started_at": event.get("session_started_at") or event.get("ts"),
                    "app_version": event.get("app_version") or __version__,
                    "os": event.get("os") or _os_label(),
                }
        header_block = "\n".join(lines)
        session_groups: list[tuple[str, list[str]]] = []
        for sid, group in sessions.items():
            meta = session_meta[sid]
            heading = (
                f"## Session `{sid}` (started `{meta['started_at']}` "
                f"· app `{meta['app_version']}` · `{meta['os']}`)"
            )
            ev_lines: list[str] = []
            for ev in group:
                ts = str(ev.get("ts") or "")
                time_part = ts[11:19] + "Z" if len(ts) >= 19 and ts[10] == "T" else ts
                raw_meta = ev.get("meta")
                detail = _format_meta(raw_meta if isinstance(raw_meta, dict) else {})
                suffix = f" — {detail}" if detail else ""
                ev_lines.append(
                    f"- `{time_part}` **{ev.get('action')}** `{ev.get('outcome')}` "
                    f"({ev.get('duration_ms', 0)}ms){suffix}"
                )
            session_groups.append((heading, ev_lines))

        # Keep header + newest complete events within REPORT_CHAR_LIMIT in chronological order.
        total_events = sum(len(ev_lines) for _, ev_lines in session_groups)
        max_note = (
            f"_Note: omitted {total_events} earlier event(s) "
            f"({len(session_groups)} earlier session(s)) to stay compact._\n"
        )
        budget = max(0, REPORT_CHAR_LIMIT - len(header_block) - len(max_note) - 16)
        kept_groups: list[tuple[str, list[str]]] = []
        kept_event_count = 0
        stop = False
        for heading, ev_lines in reversed(session_groups):
            kept_for_session: list[str] = []
            wrapper_cost = len(heading) + 3
            for ev_line in reversed(ev_lines):
                ev_cost = len(ev_line) + 1
                needed = ev_cost + (wrapper_cost if not kept_for_session else 0)
                if needed <= budget:
                    kept_for_session.append(ev_line)
                    budget -= needed
                    kept_event_count += 1
                elif kept_event_count == 0 and budget > wrapper_cost + 8:
                    avail = budget - wrapper_cost - 2
                    kept_for_session.append(ev_line[:avail].rstrip() + "…")
                    kept_event_count += 1
                    stop = True
                    break
                else:
                    stop = True
                    break
            if kept_for_session:
                kept_for_session.reverse()
                kept_groups.append((heading, kept_for_session))
            if stop:
                break
        kept_groups.reverse()

        omitted_events = total_events - kept_event_count
        omitted_sessions = len(session_groups) - len(kept_groups)
        if omitted_events > 0:
            if omitted_sessions > 0:
                lines.append(
                    f"_Note: omitted {omitted_events} earlier event(s) "
                    f"({omitted_sessions} earlier session(s)) to stay compact._\n"
                )
            else:
                lines.append(f"_Note: omitted {omitted_events} earlier event(s) to stay compact._\n")
        for heading, ev_lines in kept_groups:
            lines.extend([heading, "", *ev_lines, ""])

    raw_markdown = "\n".join(lines).strip() + "\n"
    final_markdown = sanitizer.text(raw_markdown, max_len=REPORT_CHAR_LIMIT, omit_private_lines=False)
    if final_markdown is None:
        final_markdown = (
            "# Application Debug Context\n\n"
            "Debug context omitted because unsafe sensitive patterns were detected.\n"
        )
    return {
        "application_id": application_id,
        "enabled": enabled,
        "event_count": len(events),
        "markdown": final_markdown,
    }
