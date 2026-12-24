"""Saved searches, with an optional weekly run the student turns on per search.

A saved search keeps the request, the fields and which fields the student set by hand. Its
weekly run is off until the student turns it on for that search. Once on, it runs the same Find
about every seven days, with no further approval: from the scheduled collection run when daily
collection is on, and while the app is open (checked every hour). Each weekly run has its own
limit on web search calls (`max_web_calls`, 1 to 100, 30 unless the student changes it) and
counts once toward the daily AI limit, which it respects like any Find. A run shows only roles
it hadn't found before: `new` holds them, with the date of the last run. A weekly run never
saves, applies, dismisses or sends anything; it only finds. Turning it off stops it at once.
"""

from __future__ import annotations

import re
import secrets
import threading
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from student_workspace.state import WorkspaceStateError, atomic_json, read_json, utc_now, workspace_lock

from . import finder, web_search
from .finder import Filters, Limits, Mode, SearchRequest

FILE = "saved-searches.json"
EVERY = timedelta(days=7)
MAX_SAVED = 20
SEEN_KEPT = 3000
DEFAULT_WEB_CALLS = 30
CHECK_EVERY = 3600.0
SAVED_ID = "saved_"


def _path(root: Path, *, create: bool = False) -> Path:
    return finder._file(root, FILE, create=create)


def _load(root: Path) -> dict[str, Any]:
    return read_json(_path(root), {"searches": {}})


# Searches saved before names were kept apart stored the request cut at this many characters.
OLD_NAME_LIMIT = 80


def custom_name(search: dict[str, Any]) -> str | None:
    """The name the student gave the search, or None when it's named by its request.

    Records saved before this was kept say so with `named`; older ones stored the request cut at 80
    characters as the name, which is recognized and treated as no name. Any other stored name is
    kept as the student's, since it may be one."""
    name = " ".join(str(search.get("name") or "").split())
    if "named" in search:
        return (name or None) if search["named"] else None
    text = " ".join(str(search.get("text") or "").split())
    if not name or name == "Saved search" or (text and name == text[:OLD_NAME_LIMIT]):
        return None
    return name


def label(search: dict[str, Any]) -> str:
    """What the search is shown as: its own name, or its whole request."""
    text = " ".join(str(search.get("text") or "").split())
    return custom_name(search) or text or "Saved search"


def _readable(search: Any) -> bool:
    """Whether a stored search has what a run and the list need."""
    if not isinstance(search, dict) or not all(
        isinstance(search.get(key), str) for key in ("id", "text", "created_at")
    ):
        return False
    try:
        Filters(**search["filters"])
        for key in ("created_at", "last_run", "weekly_since"):
            if search.get(key) and datetime.fromisoformat(search[key]).tzinfo is None:
                return False
    except KeyError, TypeError, ValueError:
        return False
    calls = search.get("max_web_calls")
    return (
        type(calls) is int
        and 1 <= calls <= 100
        and all(isinstance(search.get(key), list) for key in ("edited", "seen", "new"))
    )


def _view(search: dict[str, Any]) -> dict[str, Any]:
    return {
        **search,
        "name": label(search),
        "named": custom_name(search) is not None,
        "next_run": _next(search),
    }


def listed(root: Path) -> list[dict[str, Any]]:
    """Saved searches as shown. Stored records are read, never rewritten, to show them."""
    stored = _load(root)["searches"]
    searches = [_view(search) for search in stored.values() if _readable(search)]
    damaged: list[dict[str, Any]] = [
        {
            "id": identifier,
            "name": "A saved search that can't be read",
            "text": "",
            "weekly": False,
            "max_web_calls": DEFAULT_WEB_CALLS,
            "last_run": None,
            "last_run_id": None,
            "last_status": None,
            "new": [],
            "next_run": None,
            "damaged": True,
        }
        for identifier, search in stored.items()
        if not _readable(search)
    ]
    return [*sorted(searches, key=lambda search: search["created_at"]), *damaged]


def _next(search: dict[str, Any]) -> str | None:
    if not search.get("weekly"):
        return None
    last = search.get("last_run")
    if not last:
        return search.get("weekly_since") or search["created_at"]
    return (datetime.fromisoformat(last) + EVERY).isoformat(timespec="seconds")


def save(root: Path, run_id: str, name: str = "") -> dict[str, Any]:
    """Save the search a run made, with the fields as they were. The weekly run starts off."""
    run = finder.read_run(root, run_id)
    if run.get("status") not in {"done", "partial", "question"}:
        raise WorkspaceStateError("Save a search once it has finished.")
    text = str(run.get("request_text") or "").strip()
    edited = sorted(field for field, origin in (run.get("origins") or {}).items() if origin == "you")
    now = utc_now()
    search = {
        "id": SAVED_ID + secrets.token_hex(8),
        # A name only when the student gives one; otherwise the search is shown by its whole request.
        "name": " ".join(name.split())[:80] or None,
        "named": bool(name.strip()),
        "text": text[:2000],
        "filters": run.get("filters") or {},
        "edited": edited,
        "weekly": False,
        "max_web_calls": DEFAULT_WEB_CALLS,
        "created_at": now,
        "weekly_since": None,
        "last_run": None,
        "last_run_id": None,
        "last_status": None,
        # What this search has already shown: a weekly run lists only roles found since.
        "seen": [result["id"] for result in run.get("results") or [] if result.get("kind") == "role"][
            -SEEN_KEPT:
        ],
        "new": [],
    }
    with workspace_lock(root, "finder-saved-searches"):
        data = _load(root)
        if len(data["searches"]) >= MAX_SAVED:
            raise WorkspaceStateError(f"You can keep {MAX_SAVED} saved searches. Remove one first.")
        data["searches"][search["id"]] = search
        atomic_json(_path(root, create=True), data)
    return _view(search)


def update(
    root: Path,
    identifier: str,
    *,
    weekly: bool | None = None,
    max_web_calls: int | None = None,
    name: str | None = None,
) -> dict[str, Any]:
    """Turn the weekly run on or off, change its web search limit, or rename the search."""
    with workspace_lock(root, "finder-saved-searches"):
        data = _load(root)
        if identifier not in data["searches"]:
            raise WorkspaceStateError("That saved search can't be found.")
        search = data["searches"][identifier]
        if not _readable(search):
            raise WorkspaceStateError("That saved search can't be read. Remove it and save it again.")
        if weekly is not None:
            if weekly and not search["weekly"]:
                search["weekly_since"] = utc_now()
            search["weekly"] = weekly
        if max_web_calls is not None:
            if not 1 <= max_web_calls <= 100:
                raise WorkspaceStateError("Choose a limit from 1 to 100 web search calls.")
            search["max_web_calls"] = max_web_calls
        if name is not None and name.strip():
            search["name"] = " ".join(name.split())[:80]
            search["named"] = True
        atomic_json(_path(root, create=True), data)
    return _view(search)


def remove(root: Path, identifier: str) -> list[dict[str, Any]]:
    """Remove a saved search. The searches it ran stay in the workspace."""
    with workspace_lock(root, "finder-saved-searches"):
        data = _load(root)
        data["searches"].pop(identifier, None)
        atomic_json(_path(root, create=True), data)
    return listed(root)


def due(root: Path, now: datetime | None = None) -> list[dict[str, Any]]:
    now = now or datetime.now(UTC)
    return [
        search
        for search in _load(root)["searches"].values()
        if _readable(search)
        and search.get("weekly")
        and datetime.fromisoformat(_next(search) or now.isoformat()) <= now
    ]


def run_one(
    root: Path,
    identifier: str,
    *,
    reviewer: Any = None,
    transport: web_search.Transport | None = None,
    reader: web_search.Reader | None = None,
    now: datetime | None = None,
    only_due: bool = False,
) -> dict[str, Any] | None:
    """Run one saved search now, if it's still turned on and not already running, here or in the
    other process that runs them (the open app and the scheduled collection)."""
    from student_workspace.agent import runs

    from . import find_flow
    from .finder_web import _profile
    from .fit import approved_projects

    if not re.fullmatch(SAVED_ID + "[0-9a-f]{16}", identifier):
        return None
    with ExitStack() as held:
        try:
            held.enter_context(workspace_lock(root, "weekly-" + identifier, wait=0))
        except WorkspaceStateError:
            return None
        search = _load(root)["searches"].get(identifier)
        if not _readable(search) or not search.get("weekly"):
            return None  # turned off or removed meanwhile: nothing runs
        if only_due and identifier not in {row["id"] for row in due(root, now)}:
            return None  # the other process has just run it
        held.enter_context(runs.active("weekly:" + identifier))
        current = web_search.settings(root)
        mode: Mode = "combined" if current["configured"] and current["external_search"] else "local"
        limits = Limits(tool_calls=search["max_web_calls"])
        request = SearchRequest(
            text=search["text"], filters=Filters(**search["filters"]), mode=mode, limits=limits
        )
        state = finder.new_run(root, request)
        state["saved_search"] = identifier
        finder.write_run(root, state)
        try:
            finished = find_flow.run(
                root,
                request,
                profile=_profile(root),
                projects=approved_projects(root),
                transport=transport,
                reader=reader
                if reader is not None
                else web_search.safe_reader(root)
                if mode == "combined"
                else None,
                reviewer=reviewer,
                run=state,
                edited=set(search["edited"]),
                notice_seen=bool(current["ai_notice_seen"]),
                ask=False,
            )
        except Exception:  # noqa: BLE001 - the run keeps what it found; the search says it failed
            finished = finder.read_run(root, state["id"])
            finished["status"] = "partial" if finished.get("results") else "failed"
            finder.write_run(root, finished)
        roles = [result["id"] for result in finished.get("results") or [] if result.get("kind") == "role"]
        with workspace_lock(root, "finder-saved-searches"):
            data = _load(root)
            search = data["searches"].get(identifier)
            if search is None:
                return finished
            seen = set(search.get("seen") or [])
            new = [role for role in roles if role not in seen]
            search.update(
                {
                    "last_run": (now or datetime.now(UTC)).isoformat(timespec="seconds"),
                    "last_run_id": finished["id"],
                    "last_status": finished.get("status"),
                    "new": new,
                    "seen": [*(search.get("seen") or []), *new][-SEEN_KEPT:],
                }
            )
            atomic_json(_path(root, create=True), data)
        finished["only_new"] = new
        finished["saved_search_name"] = label(search)
        finder.write_run(root, finished)
        return finished


def run_due(root: Path, now: datetime | None = None, **options: Any) -> list[str]:
    """Run every saved search whose weekly run is on and due. Returns the run ids."""
    ran = []
    for search in due(root, now):
        finished = run_one(root, search["id"], now=now, only_due=True, **options)
        if finished is not None:
            ran.append(finished["id"])
    return ran


_WATCHED: set[Path] = set()
_WATCH_LOCK = threading.Lock()


def watch(root: Path) -> None:
    """While the app is open, check for due weekly runs now and every hour. Started once per
    workspace, the first time the Find panel asks for saved searches."""
    root = root.resolve()
    with _WATCH_LOCK:
        if root in _WATCHED:
            return
        _WATCHED.add(root)

    def loop() -> None:
        stop = threading.Event()
        while not stop.is_set():
            try:
                if due(root):
                    run_due(root)
            except Exception:  # noqa: BLE001 - try again at the next check
                pass
            stop.wait(CHECK_EVERY)

    threading.Thread(target=loop, name="saved-searches", daemon=True).start()
