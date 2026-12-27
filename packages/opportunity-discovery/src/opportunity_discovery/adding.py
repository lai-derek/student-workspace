"""Postings the student adds to the private board, by link, text or image.

An added posting is marked `added` on its board record, is saved only there, and
is screened like any other. It gets the ID the collector would give it, so a
later collection of the same posting is the same item. The public sources, the
collection database and the shared registry are never changed.

Text and images are saved before anything else, as a draft in
`opportunities/drafts/`, so nothing is lost if the rest isn't finished.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import shutil
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path
from typing import Any

from student_workspace.state import (
    LINK_NEEDED,
    STATE_DIR,
    WorkspaceStateError,
    atomic_json,
    require_object,
    require_workspace,
    secure_workspace_path,
    typed_url,
    utc_now,
    valid_url,
    workspace_lock,
)

from . import db as dbm
from .adapters.base import DEFAULT_EXCERPT_CHARS, bounded_excerpt
from .availability import ENGAGEMENT_TYPES
from .config import load_workspace_config
from .discovery import default_manifest_path, load_current_queue
from .export import _row_to_candidate, attach_provenance
from .extraction import extract_description
from .http_client import Fetcher
from .identity import _hash
from .models import RawOpportunity, RunSummary, SourceSpec
from .pipeline import Pipeline
from .registry import sync_sources_to_db
from .review import OPPORTUNITY_ID, _validated_board
from .single import NOT_READ_REASON, FetchedPosting, fetch_posting, link_identity, login_only, not_read
from .urlnorm import normalize_url

SOURCE_ID = "added-by-you"
MAX_TEXT = 50_000
MAX_IMAGE = 10_000_000
IMAGE_TYPES = {
    "image/png": (".png", b"\x89PNG\r\n\x1a\n"),
    "image/jpeg": (".jpg", b"\xff\xd8\xff"),
    "image/webp": (".webp", b"RIFF"),
    "image/gif": (".gif", b"GIF8"),
}
_DRAFT_ID = re.compile(r"draft_[0-9a-f]{16}")
_FIELDS = ("name", "organization", "location", "deadline", "deadline_time_zone", "engagement_type", "link")


def _board_path(root: Path) -> Path:
    return secure_workspace_path(root, root / STATE_DIR, root / STATE_DIR / "board.json", "private board")


def _link(value: Any) -> str | None:
    if value in (None, ""):
        return None
    link = typed_url(value) if isinstance(value, str) else ""
    if len(link) > 2000 or not valid_url(link):
        raise WorkspaceStateError(LINK_NEEDED)
    return link


def _urls(record: dict[str, Any]) -> set[str]:
    snapshot = record.get("collector_snapshot") or record
    facts = record.get("verified_facts") or {}
    values = [snapshot.get(key) for key in ("canonical_url", "official_url", "application_url")]
    values += [facts.get("official_url"), (record.get("added") or {}).get("link")]
    return {normalize_url(value) for value in values if isinstance(value, str) and value}


# ---------- one list of collected and added postings ----------


def with_added(root: Path, candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The collection plus the postings the student added, each posting once.

    A collected posting that is the same as an added one, by ID or by link, keeps
    the added item's ID, so the board item and everything linked to it stay valid.
    """
    board = require_object(_validated_board(_board_path(root))["opportunities"], "board.opportunities")
    added = {key: record for key, record in board.items() if record.get("added")}
    if not added:
        return candidates
    ids = {candidate["opportunity_id"] for candidate in candidates}
    by_url = {url: key for key, record in added.items() for url in _urls(record) if key not in ids}
    result: list[dict[str, Any]] = []
    for candidate in candidates:
        same = next((by_url[url] for url in _urls(candidate) if url in by_url), None)
        if same is None:
            result.append(candidate)
        elif same not in ids:
            ids.add(same)
            result.append({**candidate, "opportunity_id": same})
    result += [
        record["collector_snapshot"]
        for key, record in added.items()
        if key not in ids and (record.get("collector_snapshot") or {}).get("opportunity_id") == key
    ]
    return result


def collected(root: Path, manifest_path: Path | None = None) -> list[dict[str, Any]]:
    """The current collection, or nothing before the first one."""
    manifest_path = manifest_path or default_manifest_path(root)
    if not manifest_path.is_file():
        return []
    return load_current_queue(manifest_path, filename="candidates.jsonl")[1]


# ---------- normalizing and saving ----------


def normalized(root: Path, raw: RawOpportunity, opportunity_id: str | None = None) -> dict[str, Any]:
    """The candidate the collector would produce for this posting, built in memory only."""
    cfg, errors = load_workspace_config(root)
    if errors:
        raise WorkspaceStateError("configuration errors: " + "; ".join(errors))
    source = SourceSpec(
        source_id=SOURCE_ID,
        display_name="Added by you",
        organization=raw.organization or "Unknown organization",
        adapter="added",
        endpoint_config={"url": raw.canonical_url},
        enabled=False,
    )
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.row_factory = sqlite3.Row
        dbm.migrate(conn)
        sync_sources_to_db(conn, [source])
        pipeline = Pipeline(conn, cfg, "added", RunSummary(run_id="added", started_at=utc_now()))
        pipeline._ingest_record(source, raw)
        row = conn.execute("SELECT * FROM opportunities").fetchone()
        candidate = attach_provenance(
            conn, _row_to_candidate(row, cfg.export.excerpt_chars, cfg.routing.active_profile)
        )
    candidate["organization"] = raw.organization
    if not raw.canonical_url:
        candidate["canonical_url"] = None
        candidate["provenance"] = []
    if opportunity_id is not None:
        candidate["opportunity_id"] = opportunity_id
    return candidate


def _find(root: Path, opportunity_id: str, link: str | None) -> tuple[str, dict[str, Any] | None] | None:
    """An existing board item (id, None) or collected posting (id, candidate) for this ID or link."""
    board = require_object(_validated_board(_board_path(root))["opportunities"], "board.opportunities")
    wanted = normalize_url(link) if link else None
    if opportunity_id in board:
        return opportunity_id, None
    for identifier, record in board.items():
        if wanted and wanted in _urls(record):
            return identifier, None
    for candidate in collected(root):
        if candidate["opportunity_id"] == opportunity_id or (wanted and wanted in _urls(candidate)):
            identifier = candidate["opportunity_id"]
            return (identifier, None) if identifier in board else (identifier, candidate)
    return None


def _save(root: Path, candidate: dict[str, Any], added: dict[str, Any]) -> str:
    identifier = str(candidate["opportunity_id"])
    if not OPPORTUNITY_ID.fullmatch(identifier):
        raise WorkspaceStateError("the posting has no valid ID")
    now = utc_now()
    with workspace_lock(root, "board"):
        board = _validated_board(_board_path(root))
        opportunities = require_object(board["opportunities"], "board.opportunities")
        if identifier not in opportunities:
            opportunities[identifier] = {
                "opportunity_id": identifier,
                "collector_snapshot": candidate,
                "board_state": "research_needed",
                "added": {"by": "student", "at": now, **added},
                "user_state": {"status": "unreviewed", "custom": {}},
                "updated_at": now,
                "custom": {},
            }
            board["updated_at"] = now
            atomic_json(_board_path(root), board)
    return identifier


def _result(status: str, **values: Any) -> dict[str, Any]:
    return {"status": status, "opportunity_id": None, "reason": None, **values}


# ---------- by link ----------


def add_link(
    root: Path, link: str, *, name: str | None = None, fetcher: Fetcher | None = None
) -> dict[str, Any]:
    """Add the posting a link points to.

    `status` is `added`, `existing` (it was already on the board), or
    `needs-input` (the page can't be read; the student adds its text or an image).
    """
    root, _metadata = require_workspace(root)
    url = _link(link)
    if url is None:
        raise WorkspaceStateError("enter the posting's link")
    match = _find(root, link_identity(url), url)
    if match is not None:
        return _open_or_take(root, match, method="link", link=url)
    if login_only(url):
        fetched = FetchedPosting(None, "this site needs a sign-in, so its postings are not read", login=True)
    elif not_read(url):
        fetched = FetchedPosting(None, NOT_READ_REASON)
    else:
        fetched = _fetch(root, url, fetcher)
    if fetched.raw is None:
        return _result("needs-input", reason=fetched.reason, login=fetched.login)
    raw = fetched.raw
    if name and name.strip():
        raw.title = _name(name)
    if not raw.title.strip():
        return _result("needs-input", reason="the page doesn't say what the posting is called")
    candidate = normalized(root, raw)
    # The page can name the posting more precisely than its link did.
    match = _find(root, candidate["opportunity_id"], url)
    if match is not None:
        return _open_or_take(root, match, method="link", link=url)
    identifier = _save(root, candidate, {"method": "link", "link": url, "original": None})
    return _result("added", opportunity_id=identifier)


def _fetch(root: Path, url: str, fetcher: Fetcher | None, *, for_ai: bool = False) -> FetchedPosting:
    def fetch(client: Fetcher) -> FetchedPosting:
        return fetch_posting(client, url, for_ai=True) if for_ai else fetch_posting(client, url)

    if fetcher is not None:
        return fetch(fetcher)
    cfg, errors = load_workspace_config(root)
    if errors:
        raise WorkspaceStateError("configuration errors: " + "; ".join(errors))
    cfg.fetch.max_retries = min(cfg.fetch.max_retries, 1)  # the student is waiting
    own = Fetcher(cfg)  # in-memory cache: the collection database is not touched
    try:
        return fetch(own)
    finally:
        own.close()
        own.conn.close()


def _open_or_take(
    root: Path, match: tuple[str, dict[str, Any] | None], *, method: str, link: str | None
) -> dict[str, Any]:
    identifier, candidate = match
    if candidate is None:
        return _result("existing", opportunity_id=identifier)
    _save(root, candidate, {"method": method, "link": link, "original": None})
    return _result("added", opportunity_id=identifier)


def add_collected(root: Path, opportunity_id: str) -> dict[str, Any]:
    """Put a posting from Explore on the board, from what was already collected."""
    root, _metadata = require_workspace(root)
    if not OPPORTUNITY_ID.fullmatch(opportunity_id):
        raise WorkspaceStateError("opportunity_id must be a stable opportunity ID")
    match = _find(root, opportunity_id, None)
    if match is None:
        raise WorkspaceStateError(f"{opportunity_id} is not in the current collection")
    return _open_or_take(root, match, method="collected", link=None)


# ---------- by text or image ----------


def _drafts(root: Path) -> Path:
    base = root / "opportunities"
    return secure_workspace_path(root, base, base / "drafts", "posting drafts")


def _draft_folder(root: Path, draft_id: str) -> Path:
    if not _DRAFT_ID.fullmatch(draft_id):
        raise WorkspaceStateError("not a posting draft")
    base = _drafts(root)
    folder = secure_workspace_path(root, base, base / draft_id, "posting draft")
    if not (folder / "draft.json").is_file():
        raise WorkspaceStateError("this draft was already finished or discarded")
    return folder


def save_original(
    root: Path, *, text: str | None = None, image: bytes | None = None, link: str | None = None
) -> dict[str, Any]:
    """Save the text or image the student has, before asking for anything else about it."""
    root, _metadata = require_workspace(root)
    url = _link(link)
    if (text is None) == (image is None):
        raise WorkspaceStateError("add either the posting's text or an image of it")
    if text is not None:
        if not text.strip() or len(text) > MAX_TEXT:
            raise WorkspaceStateError(f"the text must have 1 to {MAX_TEXT} characters")
        data, name, kind = text.strip().encode("utf-8"), "original.txt", "text"
    else:
        assert image is not None
        if not image or len(image) > MAX_IMAGE:
            raise WorkspaceStateError("the image must be smaller than 10 MB")
        suffix = next(
            (
                suffix
                for mime, (suffix, magic) in IMAGE_TYPES.items()
                if image.startswith(magic) and (mime != "image/webp" or image[8:12] == b"WEBP")
            ),
            None,
        )
        if suffix is None:
            raise WorkspaceStateError("the image must be a PNG, JPEG, WebP or GIF file")
        data, name, kind = image, f"original{suffix}", "image"
    digest = hashlib.sha256(data).hexdigest()
    draft_id = f"draft_{digest[:16]}"
    folder = secure_workspace_path(root, _drafts(root), _drafts(root) / draft_id, "posting draft")
    folder.mkdir(parents=True, exist_ok=True)
    temporary = folder / f".{name}.tmp"
    with open(temporary, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, folder / name)
    atomic_json(
        folder / "draft.json",
        {
            "draft_id": draft_id,
            "kind": kind,
            "file": name,
            "sha256": digest,
            "link": url,
            "saved_at": utc_now(),
        },
    )
    return read_draft(root, draft_id)


def decode_image(value: str) -> bytes:
    try:
        return base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise WorkspaceStateError("the image could not be read") from exc


def read_draft(root: Path, draft_id: str) -> dict[str, Any]:
    folder = _draft_folder(root, draft_id)
    try:
        draft = require_object(json.loads((folder / "draft.json").read_text(encoding="utf-8")), "draft")
    except (OSError, ValueError) as exc:
        raise WorkspaceStateError(f"the posting draft can't be read: {exc}") from exc
    text = (folder / "original.txt").read_text(encoding="utf-8") if draft["kind"] == "text" else None
    return {**draft, "path": folder.relative_to(root).as_posix(), "text": text}


def list_drafts(root: Path) -> list[dict[str, Any]]:
    """Postings whose original is saved but whose fields aren't filled in yet."""
    root, _metadata = require_workspace(root)
    base = _drafts(root)
    rows = []
    for path in sorted(base.iterdir()) if base.is_dir() else []:
        try:
            rows.append(read_draft(root, path.name))
        except WorkspaceStateError:
            continue
    return rows


def draft_file(root: Path, draft_id: str) -> tuple[Path, str]:
    folder = _draft_folder(root, draft_id)
    draft = read_draft(root, draft_id)
    path = secure_workspace_path(root, folder, folder / draft["file"], "posting original")
    media = next((mime for mime, (suffix, _m) in IMAGE_TYPES.items() if suffix == path.suffix), "text/plain")
    return path, media


def discard_draft(root: Path, draft_id: str) -> None:
    shutil.rmtree(_draft_folder(root, draft_id))


def _name(value: Any) -> str:
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 300:
        raise WorkspaceStateError("a posting needs a name of at most 300 characters")
    return value.strip()


def finish_draft(root: Path, draft_id: str, fields: dict[str, Any]) -> dict[str, Any]:
    """Put a saved text or image on the board with what the student filled in. The rest stays unknown."""
    root, _metadata = require_workspace(root)
    draft = read_draft(root, draft_id)
    if set(fields) - set(_FIELDS):
        raise WorkspaceStateError(f"unknown fields: {', '.join(sorted(set(fields) - set(_FIELDS)))}")
    values = {key: value.strip() or None for key, value in fields.items() if isinstance(value, str)}
    name = _name(values.get("name"))
    url = _link(values.get("link") or draft["link"])
    for key in ("organization", "location", "deadline_time_zone"):
        if len(values.get(key) or "") > 300:
            raise WorkspaceStateError(f"{key.replace('_', ' ')} must have at most 300 characters")
    if values.get("deadline"):
        try:
            date.fromisoformat(str(values["deadline"]))
        except ValueError as exc:
            raise WorkspaceStateError("the deadline must be a date like 2027-01-15") from exc
    kind = values.get("engagement_type")
    if kind is not None and kind not in ENGAGEMENT_TYPES:
        raise WorkspaceStateError("choose a known opportunity type")
    # A link gives the ID a later collection would use. Without one, the saved original does.
    identifier = link_identity(url) if url else _hash(f"added:{draft['sha256']}")
    match = _find(root, identifier, url)
    if match is not None:
        result = _open_or_take(root, match, method=draft["kind"], link=url)
        _keep_original(root, draft, result["opportunity_id"])
        discard_draft(root, draft_id)
        return result
    text = draft["text"] or ""
    facts = extract_description(text)
    raw = RawOpportunity(
        title=name,
        canonical_url=url or "",
        organization=values.get("organization"),
        location_text=values.get("location"),
        engagement_type=kind if kind != "unknown" else None,
        employment_type="internship" if re.search(r"\bintern(?:ship)?\b", name, re.I) else None,
        description_excerpt=bounded_excerpt(text, DEFAULT_EXCERPT_CHARS),
        **facts,
    )
    if values.get("deadline"):
        raw.deadline, raw.deadline_tz = values["deadline"], values.get("deadline_time_zone")
    candidate = normalized(root, raw, identifier)
    original = f"opportunities/{identifier}/{draft['file']}"
    _keep_original(root, draft, identifier)
    _save(root, candidate, {"method": draft["kind"], "link": url, "original": original})
    discard_draft(root, draft_id)
    return _result("added", opportunity_id=identifier)


def _keep_original(root: Path, draft: dict[str, Any], opportunity_id: str) -> None:
    """Copy the original beside the board item; the draft stays until the item is saved."""
    base = root / "opportunities"
    folder = secure_workspace_path(root, base, base / opportunity_id, "posting folder")
    folder.mkdir(parents=True, exist_ok=True)
    source = _draft_folder(root, draft["draft_id"]) / draft["file"]
    target = folder / draft["file"]
    if not target.exists():
        shutil.copyfile(source, target)


def _original(root: Path, record: dict[str, Any]) -> Path | None:
    original = (record.get("added") or {}).get("original")
    if not isinstance(original, str):
        return None
    base = root / "opportunities"
    path = secure_workspace_path(root, base, root.joinpath(*original.split("/")), "posting original")
    return path if path.is_file() else None


def added_text(root: Path, record: dict[str, Any]) -> str | None:
    """The full text the student pasted for an added posting."""
    path = _original(root, record)
    return path.read_text(encoding="utf-8") if path and path.suffix == ".txt" else None


def original_file(root: Path, record: dict[str, Any]) -> tuple[Path, str]:
    path = _original(root, record)
    if path is None:
        raise WorkspaceStateError("this posting has no saved original")
    media = next((mime for mime, (suffix, _m) in IMAGE_TYPES.items() if suffix == path.suffix), "text/plain")
    return path, media


def board_snapshots(root: Path) -> dict[str, dict[str, Any]]:
    """The collected (or added) facts saved with each board item."""
    board = require_object(_validated_board(_board_path(root))["opportunities"], "board.opportunities")
    return {
        key: record["collector_snapshot"]
        for key, record in board.items()
        if isinstance(record.get("collector_snapshot"), dict) and record["collector_snapshot"]
    }
