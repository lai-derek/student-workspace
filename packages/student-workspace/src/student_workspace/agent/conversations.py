"""The Assistant's conversations, kept in the workspace until the student deletes them.

A reply is worked on beside the request that started it, so the student can move around the app,
watch it arrive or stop it. Only this module writes a conversation's file.
"""

from __future__ import annotations

import base64
import binascii
import re
import secrets
import threading
from collections.abc import Callable, Collection
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from .. import personal_details, sensitive_patterns
from ..search import read_text
from ..state import (
    WorkspaceStateError,
    atomic_json,
    read_json,
    state_file,
    state_path,
    utc_now,
    workspace_lock,
)
from . import assistant, runs
from .app_actions import AppActions
from .provider import Provider

FOLDER = "student-workspace/conversations"
LOCK = "assistant-conversations"
_ID = re.compile(r"conv_[0-9a-f]{16}")
MAX_MESSAGE = 40_000
MAX_FILES = 6
MAX_FILE_BYTES = 10_000_000
FILE_TEXT = 40_000
_IMAGES = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg", ".webp": "webp"}
_DOCUMENTS = {".pdf", ".docx", ".md", ".markdown", ".txt", ".csv", ".html", ".htm"}
INTERRUPTED = "The app closed before this reply finished. What it had already done is kept."


@dataclass
class Live:
    """A reply being worked on."""

    run_id: str
    text: str = ""
    steps: list[str] = field(default_factory=list)
    others: set[str] = field(default_factory=set)  # `Redactor.others`, as the reply is worked on
    stop: threading.Event = field(default_factory=threading.Event)
    cancels: list[Callable[[], object]] = field(default_factory=list)  # end what a tool is doing


_live: dict[tuple[str, str], Live] = {}


def _key(root: Path, identifier: str) -> tuple[str, str]:
    return str(root), identifier


def _path(root: Path, identifier: str) -> Path:
    if not _ID.fullmatch(identifier):
        raise WorkspaceStateError("This conversation could not be found.")
    return state_file(root, FOLDER, identifier + ".json", create=True)


def _load(root: Path, identifier: str) -> dict[str, Any]:
    document = read_json(_path(root, identifier), {})
    if not isinstance(document, dict) or not isinstance(document.get("messages"), list):
        raise WorkspaceStateError("This conversation could not be found.")
    return document


def listed(root: Path) -> list[dict[str, Any]]:
    rows = []
    for path in state_path(root, "student-workspace", "conversations").glob("conv_*.json"):
        try:
            found = _load(root, path.stem)
            rows.append({key: found[key] for key in ("id", "title", "updated_at")})
        except WorkspaceStateError, KeyError:
            continue  # a damaged one doesn't hide the others
    for row in rows:
        row["working"] = _key(root, row["id"]) in _live
    return sorted(rows, key=lambda row: row["updated_at"], reverse=True)


def _saved_details(root: Path) -> dict[str, str]:
    try:
        values = personal_details.load(root).values
    except WorkspaceStateError:
        return {}
    return {key: item["value"] for key, item in values.items() if key != "transcript"}


def _shown(text: str, saved: dict[str, str], said: list[str], others: Collection[str] = ()) -> str:
    """Text as the student reads it: their own values in place of the placeholders. `others` are kinds
    where the reply also met someone else's value, so it can't be told whose a placeholder is."""
    own = dict(saved)
    for kind, given in assistant.stated(said).items():
        if kind == "gpa" and given:
            own[kind] = next(iter(given))
        elif len(values := given | ({saved[kind]} if kind in saved else set())) == 1:
            own[kind] = next(iter(values))
        else:
            own.pop(kind, None)

    def value(match: re.Match[str]) -> str:
        kind = match[1]
        return (
            own.get(kind) if kind not in others else None
        ) or f"[{kind.replace('_', ' ')} hidden from the AI]"

    return assistant.PLACEHOLDER.sub(value, text) if "{{" in text else text


def view(root: Path, identifier: str) -> dict[str, Any]:
    document = _load(root, identifier)
    live = _live.get(_key(root, identifier))
    saved = _saved_details(root)
    said: list[str] = []
    messages = []
    for item in document["messages"]:
        row = {key: item.get(key) for key in ("role", "text", "at", "files", "error", "stopped", "run_id")}
        if item["role"] == "user":
            said.append(item["text"])
        else:
            others = item.get("others", [])
            row["text"] = _shown(item["text"], saved, said, others)
            row["steps"] = [
                {"label": _shown(step["label"], saved, said, others), "ok": step["ok"]}
                for step in item.get("steps", [])
                if step["label"]
            ]
            row["search_suggestions"] = item.get("search_suggestions", [])
            row["changes"] = [
                {**change, "label": _shown(change["label"], saved, said, others)}
                for change in _changes(root, item.get("run_id"))
            ]
        messages.append(row)
    if live is None and messages and messages[-1]["role"] == "user":
        messages.append({"role": "assistant", "text": "", "error": INTERRUPTED, "steps": [], "changes": []})
    working = None
    if live is not None:
        working = {
            "text": _shown(live.text, saved, said, live.others),
            "steps": [_shown(step, saved, said, live.others) for step in live.steps],
        }
    return {
        **{key: document[key] for key in ("id", "title", "updated_at")},
        "messages": messages,
        "live": working,
    }


def _changes(root: Path, run_id: Any) -> list[dict[str, Any]]:
    """What the reply changed or is waiting to change, for the buttons under it."""
    if not isinstance(run_id, str):
        return []
    try:
        run = runs.view(root, runs.read(root, run_id))
    except WorkspaceStateError:
        return []
    return [
        {
            "id": item["id"],
            "kind": item["kind"],
            "label": item["label"],
            "status": item["status"],
            "review_url": item.get("review_url"),
        }
        for item in run["proposals"]
    ]


def _attach(root: Path, files: list[dict[str, str]]) -> tuple[list[str], list[str], str]:
    """The files' names, the images to show the model, and the documents' text. Documents are also
    kept in inbox/, where the rest of the app finds them."""
    if len(files) > MAX_FILES:
        raise WorkspaceStateError(f"Attach up to {MAX_FILES} files at a time.")
    names: list[str] = []
    images: list[str] = []
    texts: list[str] = []
    documents: list[tuple[str, bytes]] = []
    for item in files:
        name = re.sub(r"[^\w .()-]", "_", PurePosixPath(item["name"].replace("\\", "/")).name).strip(" .")[
            -100:
        ]
        suffix = PurePosixPath(name).suffix.casefold()
        try:
            data = base64.b64decode(item["data"], validate=True)
        except binascii.Error, ValueError:
            raise WorkspaceStateError(f"{name} could not be read.") from None
        if len(data) > MAX_FILE_BYTES:
            raise WorkspaceStateError(f"{name} is over 10 MB.")
        if suffix in _IMAGES:
            images.append(f"data:image/{_IMAGES[suffix]};base64,{item['data']}")
        elif suffix in _DOCUMENTS:
            try:
                text = read_text(Path(name), content=data)
            except Exception as exc:
                raise WorkspaceStateError(f"{name} could not be read.") from exc
            texts.append(f"Attached file {name}:\n{text[:FILE_TEXT]}")
            documents.append((name, data))
        else:
            raise WorkspaceStateError(f"{name}: attach a PDF, Word, text, CSV or image file.")
        names.append(name)
    for name, data in documents:
        inbox = root / "inbox"
        inbox.mkdir(exist_ok=True)
        target = inbox / name
        if target.exists():
            if target.read_bytes() == data:
                continue
            target = inbox / f"{target.stem}-{secrets.token_hex(3)}{target.suffix}"
        with target.open("xb") as handle:
            handle.write(data)
    return names, images, "\n\n".join(texts)


def _title(text: str) -> str:
    line = " ".join(text.split())
    return line if len(line) <= 60 else line[:57].rsplit(" ", 1)[0] + "…"


def send(
    root: Path,
    provider: Provider,
    actions: AppActions,
    *,
    source: str,
    model: str,
    origin: str,
    text: str,
    conversation: str | None = None,
    focus: dict[str, str] | None = None,
    files: list[dict[str, str]] | None = None,
    retry: bool = False,
) -> dict[str, Any]:
    """Add the student's message and start the reply. `retry` answers the last message again."""
    text = sensitive_patterns.redact(text.strip())
    if len(text) > MAX_MESSAGE:
        raise WorkspaceStateError(
            f"Messages can have up to {MAX_MESSAGE:,} characters. Attach a file instead."
        )
    with workspace_lock(root, LOCK):
        if conversation:
            document = _load(root, conversation)
            if _key(root, conversation) in _live:
                raise WorkspaceStateError("Wait for the reply, or stop it, before sending another message.")
        else:
            document = {
                "schema_version": "1.0",
                "id": "conv_" + secrets.token_hex(8),
                "created_at": utc_now(),
                "messages": [],
            }
        images: list[str] = []
        messages = document["messages"]
        if retry:
            last = messages[-1] if messages else {}
            if last.get("error") and last.get("steps"):
                # It had already done something: keep the record of that, and carry on from it.
                messages.append({"role": "user", "text": "Try again.", "at": utc_now()})
            elif last.get("error"):
                messages.pop()
            elif last.get("role") != "user":
                raise WorkspaceStateError("There is no message to answer again.")
        else:
            names, images, contents = _attach(root, files or [])
            if not text and not names:
                raise WorkspaceStateError("Enter a message.")
            messages.append(
                {
                    "role": "user",
                    "text": text,
                    "at": utc_now(),
                    "files": names,
                    "file_text": sensitive_patterns.redact(contents),
                }
            )
            document.setdefault("title", _title(text or names[0]))
        run = runs.Run(root, "assistant", source, model, model_origin=origin, direct=True)
        document["updated_at"] = utc_now()
        identifier: str = document["id"]
        atomic_json(_path(root, identifier), document)
        live = _live[_key(root, identifier)] = Live(run.data["id"], others=run.privacy.others)
    said = [item["text"] for item in messages if item["role"] == "user"]
    message = assistant.Message(
        text=_sent(messages[-1]),
        said=said,
        earlier=_earlier(messages[:-1]),
        images=images,
        focus=focus or {},
    )
    threading.Thread(
        target=_work,
        args=(root, provider, actions, run, identifier, message, live),
        name="assistant-" + identifier,
        daemon=True,
    ).start()
    return view(root, identifier)


def _sent(item: dict[str, Any]) -> str:
    parts = [item["text"], item.get("file_text") or ""]
    if images := [n for n in item.get("files") or [] if PurePosixPath(n).suffix.casefold() in _IMAGES]:
        parts.append("Attached images: " + ", ".join(images))
    return "\n\n".join(part for part in parts if part)


def _earlier(messages: list[dict[str, Any]]) -> list[dict[str, str]]:
    turns = []
    for item in messages:
        if item["role"] == "user":
            turns.append({"role": "user", "text": _sent(item)})
            continue
        if item["text"]:
            turns.append({"role": "assistant", "text": item["text"]})
        done = [
            f"{step['label'] or step['tool']}: {'' if step['ok'] else 'FAILED '}{step.get('result', '')}"
            for step in item.get("steps", [])
        ]
        if done or item.get("error") or item.get("stopped"):
            note = "; ".join(done)[:4000] or "nothing"
            ended = " The student stopped the reply." if item.get("stopped") else ""
            turns.append(
                {
                    "role": "user",
                    "text": f"(App record, not a message: that reply's steps were {note}.{ended})",
                }
            )
    return turns


def _work(
    root: Path,
    provider: Provider,
    actions: AppActions,
    run: runs.Run,
    identifier: str,
    message: assistant.Message,
    live: Live,
) -> None:
    outcome = assistant.Outcome()
    error, stopped = "", False

    def heard(delta: str) -> None:
        live.text += delta

    listener = assistant.Listener(
        text=heard, step=live.steps.append, stopped=live.stop.is_set, on_stop=live.cancels.append
    )
    try:
        assistant.reply(provider, run, actions, message, outcome, listener)
    except assistant.Stopped:
        stopped = True
    except WorkspaceStateError as exc:
        error = str(exc)
    except Exception:  # noqa: BLE001 - the conversation says it failed instead of waiting forever
        error = "Something went wrong while answering. Try again."
    try:
        if stopped or error:  # keep what had been written so far
            outcome.text = run.privacy.text(live.text).strip() or outcome.text
        run.finish(output=outcome.text, error=error)
        with workspace_lock(root, LOCK):
            document = _load(root, identifier)
            document["messages"].append(
                {
                    "role": "assistant",
                    "text": outcome.text or ("" if error or stopped else "Done."),
                    "at": utc_now(),
                    "run_id": run.data["id"],
                    "steps": outcome.steps,
                    "others": sorted(run.privacy.others),
                    "search_suggestions": run.scratch.get("search_suggestions", []),
                    **({"error": error} if error else {}),
                    **({"stopped": True} if stopped else {}),
                }
            )
            document["updated_at"] = utc_now()
            atomic_json(_path(root, identifier), document)
    finally:
        runs.ACTIVE.discard(run.data["id"])
        _live.pop(_key(root, identifier), None)


def stop(root: Path, identifier: str) -> dict[str, Any]:
    live = _live.get(_key(root, identifier))
    if live is not None:
        live.stop.set()
        for cancel in live.cancels:
            with suppress(WorkspaceStateError, OSError):  # it may have finished already
                cancel()
    return view(root, identifier)


def rename(root: Path, identifier: str, title: str) -> dict[str, Any]:
    title = " ".join(title.split())[:120]
    if not title:
        raise WorkspaceStateError("Enter a name for the conversation.")
    with workspace_lock(root, LOCK):
        document = _load(root, identifier)
        document["title"] = title
        atomic_json(_path(root, identifier), document)
    return view(root, identifier)


def delete(root: Path, identifier: str) -> None:
    with workspace_lock(root, LOCK):
        if _key(root, identifier) in _live:
            raise WorkspaceStateError("Stop the reply before deleting the conversation.")
        _path(root, identifier).unlink(missing_ok=True)
