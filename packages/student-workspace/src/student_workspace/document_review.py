"""Reviewing a document before it goes out: changes, automatic checks and agent comments.

A document is one of an application's files (Markdown, text, Word, PDF) or a
Studio resume version (`studio:<version id>`). Nothing here calls an AI or the
network: checks are deterministic, and comments come from an ordinary agent
request whose agent writes `drafts/comments.json`.

A comment quotes a passage. It is current while the passage is in the document,
outdated when the passage was in the copy the agent read but has been edited
since, and flagged when the passage was never there. Accepting a suggestion
never changes the original: Markdown and text get a new revision in the
request's `revisions/`, Word and PDF give text to copy, and a Studio resume uses
the wording review's Use, Keep or Reject.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any
from xml.etree import ElementTree

from .agent_requests import create_request, read_request, request_folder
from .application_checks import inspect_application_response, notes_to_student
from .application_files import application_file, kind_of, list_files
from .applications import ApplicationError, application_links, find_application
from .state import secure_workspace_path, valid_url

TARGET_KIND = "document-review"
COMMENTS_FILE = "drafts/comments.json"
COMMENT_KINDS = ("unclear-claim", "weak-evidence", "generic", "not-answering-prompt", "other")
MAX_COMMENTS = 200
MAX_TEXT = 300_000
STUDIO = "studio:"
_WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_PLACEHOLDERS = (
    re.compile(r"\b(?:TODO|TBD|TKTK|FIXME|XXX)\b"),
    re.compile(r"\[(?:insert|add|your|company|school|name|position|role|program)\b[^\]\n]{0,60}\]", re.I),
    re.compile(r"<(?:insert|your)\b[^>\n]{0,60}>", re.I),
    re.compile(r"\{\{[^}\n]{0,60}\}\}"),
    re.compile(r"\blorem ipsum\b", re.I),
)
_URL = re.compile(r"\bhttps?://[^\s<>()\[\]\"']+", re.I)
_MD_LINK = re.compile(r"\[[^\]\n]*\]\(([^)\s]+)\)")


def _squash(text: str) -> str:
    return " ".join(text.split())


def _decode(raw: bytes) -> str:
    encoding = "utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
    return raw.decode(encoding, errors="replace")


def _docx_text(path: Path) -> str:
    """Paragraph text from a Word file; formatting, comments and tracked changes are ignored."""
    with zipfile.ZipFile(path) as archive:
        info = archive.getinfo("word/document.xml")
        if info.file_size > 20_000_000:
            raise ApplicationError("this Word file is too large to read in the app")
        tree = ElementTree.fromstring(archive.read(info))
    paragraphs = []
    for paragraph in tree.iter(f"{_WORD}p"):
        parts = []
        for node in paragraph.iter():
            if node.tag == f"{_WORD}t" and node.text:
                parts.append(node.text)
            elif node.tag == f"{_WORD}tab":
                parts.append("\t")
            elif node.tag in (f"{_WORD}br", f"{_WORD}cr"):
                parts.append("\n")
        paragraphs.append("".join(parts))
    return "\n".join(paragraphs)


def _studio_document(root: Path, version_id: str) -> dict[str, Any]:
    from .studio.markup import plain
    from .studio.store import Studio
    from .studio.usage import resume_label

    with Studio(root) as studio:
        version = studio.version(version_id)
    lines = [str(version["header"].get("name", ""))]
    bullets: dict[str, str] = {}
    for section in version["sections"]:
        if section["hidden"]:
            continue
        lines += ["", section["title"]]
        for entry in section["entries"]:
            if entry["hidden"]:
                continue
            lines.append(
                " | ".join(part for part in (entry["title"], entry["subtitle"], entry["dates"]) if part)
            )
            for bullet in entry["bullets"]:
                if not bullet["hidden"]:
                    bullets[bullet["id"]] = bullet["text"]
                    lines.append("- " + plain(bullet["text"]))
    return {
        "ref": STUDIO + version_id,
        "kind": "studio",
        "name": resume_label(version),
        "text": "\n".join(lines).strip() + "\n",
        "readable": True,
        "bullets": bullets,
        "version_id": version_id,
        "resume_id": version["resume_id"],
    }


def read_document(root: Path, application_id: str, ref: str) -> dict[str, Any]:
    """A document's text as the review reads it. A scanned PDF is marked unreadable."""
    if ref.startswith(STUDIO):
        return _studio_document(root, ref[len(STUDIO) :])
    path = application_file(root, application_id, ref)
    kind = kind_of(ref)
    if kind == "other":
        raise ApplicationError("only Markdown, text, Word and PDF files can be reviewed")
    if path.stat().st_size > 25_000_000:
        raise ApplicationError("this file is too large to review in the app")
    try:
        if kind in ("markdown", "text"):
            text = _decode(path.read_bytes())
        elif kind == "word":
            text = _docx_text(path)
        else:
            from .submissions import pdf_lines

            text = "\n".join(pdf_lines(path))
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, ElementTree.ParseError) as exc:
        raise ApplicationError(f"{ref} can't be read: {exc}") from exc
    except Exception as exc:  # pypdf raises its own errors for damaged files
        raise ApplicationError(f"{ref} can't be read: {exc}") from exc
    readable = bool(text.strip())
    return {
        "ref": ref,
        "kind": kind,
        "name": PurePosixPath(ref).name,
        "text": text[:MAX_TEXT] if readable else None,
        "readable": readable,
    }


def documents(root: Path, application_id: str) -> list[dict[str, Any]]:
    """What can be reviewed for this application: its linked resume, and its files that hold text."""
    application = find_application(root, application_id)
    rows: list[dict[str, Any]] = []
    resume = application.get("resume")
    if resume:
        from .studio.usage import linked_resume

        linked = linked_resume(root, application)
        if linked and not linked["deleted"]:
            rows.append({"ref": STUDIO + resume["version_id"], "kind": "studio", "name": linked["label"]})
    rows += [
        {
            "ref": row["path"],
            "kind": row["kind"],
            "name": PurePosixPath(row["path"]).name,
            "source": row["source"],
        }
        for row in list_files(root, application)
        if row["kind"] in ("markdown", "text", "word", "pdf")
    ]
    return rows


def _compare_options(root: Path, application_id: str, document: dict[str, Any]) -> list[dict[str, Any]]:
    if document["kind"] != "studio":
        return [
            row
            for row in documents(root, application_id)
            if row["kind"] != "studio" and row["ref"] != document["ref"]
        ]
    from .studio.store import Studio

    with Studio(root) as studio:
        rows = studio.conn.execute(
            "SELECT id, name FROM versions WHERE resume_id = ? AND id != ? ORDER BY name DESC",
            (document["resume_id"], document["version_id"]),
        ).fetchall()
    return [{"ref": STUDIO + row["id"], "kind": "studio", "name": row["name"]} for row in rows]


# ---------- changes ----------


def changes(before: str, after: str) -> list[dict[str, Any]]:
    """Line changes from one text to another; a changed line also lists its changed words."""
    from .studio.review import word_diff

    old, new = before.splitlines(), after.splitlines()
    rows: list[dict[str, Any]] = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if tag == "equal":
            rows.append({"change": "same", "lines": i2 - i1, "text": old[i1:i2]})
            continue
        paired = min(i2 - i1, j2 - j1) if tag == "replace" else 0
        for offset in range(paired):
            rows.append(
                {
                    "change": "changed",
                    "old": old[i1 + offset],
                    "new": new[j1 + offset],
                    "words": word_diff(old[i1 + offset], new[j1 + offset]),
                }
            )
        rows += [{"change": "removed", "old": line} for line in old[i1 + paired : i2]]
        rows += [{"change": "added", "new": line} for line in new[j1 + paired : j2]]
    return rows


# ---------- automatic checks ----------


def _finding(level: str, code: str, message: str) -> dict[str, str]:
    return {"level": level, "code": code, "message": message}


def _line_of(text: str, index: int) -> int:
    return text.count("\n", 0, index) + 1


def checks(
    root: Path, document: dict[str, Any], *, words: int | None = None, characters: int | None = None
) -> list[dict[str, str]]:
    """Length limits, missing answers, placeholder text, broken links, and Studio's PDF checks."""
    text = document["text"] or ""
    found: list[dict[str, str]] = []
    count_words, count_characters = len(text.split()), len(text.strip())
    found.append(_finding("ok", "length", f"{count_words} words, {count_characters} characters."))
    for limit, count, unit in ((words, count_words, "words"), (characters, count_characters, "characters")):
        if limit is not None:
            found.append(
                _finding("error", "limit", f"{count - limit} {unit} over the limit of {limit}.")
                if count > limit
                else _finding("ok", "limit", f"Within the limit of {limit} {unit}.")
            )
    if document["kind"] == "markdown":
        found += _missing_answers(text)
    for pattern in _PLACEHOLDERS:
        for match in pattern.finditer(text):
            found.append(
                _finding(
                    "error", "placeholder", f'Line {_line_of(text, match.start())}: placeholder "{match[0]}".'
                )
            )
    found += [_finding("error", "placeholder", f"Still to answer: {note}") for note in notes_to_student(text)]
    found += _links(root, document, text)
    if document["kind"] == "studio":
        found += _studio_checks(root, document["version_id"])
    if not any(row["level"] != "ok" for row in found[1:]):
        found.append(_finding("ok", "clean", "No placeholders, missing answers or broken links found."))
    return found


def _missing_answers(text: str) -> list[dict[str, str]]:
    """A Markdown heading with nothing under it before the next heading at the same level or above."""
    lines = text.splitlines()
    headings = [
        (index, len(match[1]), match[2].strip())
        for index, line in enumerate(lines)
        if (match := re.match(r"^(#{1,6})\s+(.*)$", line))
    ]
    found = []
    for position, (index, level, title) in enumerate(headings):
        end = next(
            (other for other, other_level, _ in headings[position + 1 :] if other_level <= level), len(lines)
        )
        nested = any(other < end for other, _, _ in headings[position + 1 :])
        body = [line for line in lines[index + 1 : end] if line.strip()]
        if not body and not nested:
            found.append(_finding("error", "missing-answer", f'Nothing under "{title}".'))
    return found


def _links(root: Path, document: dict[str, Any], text: str) -> list[dict[str, str]]:
    """Malformed links and links to local files that don't exist. Web links are not visited."""
    found = []
    targets = [match[0].rstrip(".,;:") for match in _URL.finditer(text)]
    targets += [match[1] for match in _MD_LINK.finditer(text)]
    for target in dict.fromkeys(targets):
        scheme = target.split(":", 1)[0].lower() if ":" in target else ""
        if scheme in ("http", "https"):
            if not valid_url(target):
                found.append(_finding("error", "link", f"Malformed link: {target}"))
        elif scheme == "mailto":
            if "@" not in target:
                found.append(_finding("error", "link", f"Malformed email link: {target}"))
        elif scheme:
            continue
        elif not target.startswith("#") and document["kind"] != "studio":
            local = PurePosixPath(document["ref"]).parent / target.split("#", 1)[0]
            path = root.joinpath(*local.parts)
            if (
                ".." in PurePosixPath(target).parts
                or not path.resolve().is_relative_to(root.resolve())
                or not path.exists()
            ):
                found.append(_finding("error", "link", f"Link to a file that doesn't exist: {target}"))
    return found


def _studio_checks(root: Path, version_id: str) -> list[dict[str, str]]:
    from .studio import ats
    from .studio.render import Renderer
    from .studio.store import Studio

    with Studio(root) as studio:
        data = studio.render_data(version_id)
        template = studio.version(version_id)["template"]
    report = ats.parse_check(
        Renderer().render(data, template).pdf, data, margin_in=data["settings"]["margin"]
    )
    return [dict(row) for row in report["findings"]]


# ---------- agent comments ----------


def request_review(
    root: Path,
    application_id: str,
    ref: str,
    instruction: str,
    *,
    references: tuple[str, ...] = (),
    document: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """An agent request to comment on a document. The agent reads the copy saved in target.json."""
    application = find_application(root, application_id)
    if document is None:
        document = read_document(root, application_id, ref)
    if not document["readable"]:
        raise ApplicationError("no text can be read from this document; it may be scanned")
    instruction = instruction.strip()
    if not instruction or len(instruction) > 1500:
        raise ApplicationError("say what to look for in 1 to 1500 characters")
    target = {
        "kind": TARGET_KIND,
        "id": ref,
        "url": None,
        "application_id": application_id,
        "document": ref,
        "document_kind": document["kind"],
        "name": document["name"],
        "text": document["text"],
        "sha256": hashlib.sha256(document["text"].encode("utf-8")).hexdigest(),
    }
    links = application_links(application)
    if document["kind"] == "studio":
        links.append({"kind": "resume", "id": document["version_id"]})
    request_text = (
        f'Review "{document["name"]}" for the application "{application["title"]}" and comment on '
        "passages a reader would question. Use the review-reader-impact skill as the starting point.\n\n"
        f"What the student asked: {instruction}\n\n"
        "The document's text is in target.json (text). Write drafts/comments.json as\n"
        '{"schema_version": "1.0", "comments": [{"quote": "<exact passage from the text>", "kind": '
        '"unclear-claim | weak-evidence | generic | not-answering-prompt | other", "comment": "<why>", '
        '"suggestion": "<replacement for the quoted passage, or null>"}]}\n'
        "Quote the passage exactly as it appears, long enough to be unique. Never invent facts in a "
        'suggestion. Then write response.json with status "drafted" and artifacts '
        '[{"path": "drafts/comments.json", "kind": "draft"}], and run the apply check. Don\'t edit the '
        "document: the student reviews each comment in the app, and accepting one never changes the original."
    )
    artifact = "resume" if document["kind"] == "studio" else "other"
    return create_request(root, target, artifact, request_text, links=links, references=references)


def _comments(root: Path, request_path: str) -> tuple[dict[str, Any], list[dict[str, Any]], list[str]]:
    folder = request_folder(root, request_path)
    target = json.loads((folder / "target.json").read_text(encoding="utf-8"))
    if not isinstance(target, dict) or target.get("kind") != TARGET_KIND:
        raise ApplicationError("this request isn't a document review")
    response = inspect_application_response(root, folder, request_id=folder.name)
    if response["status"] != "drafted":
        return target, [], [f"the request isn't answered yet ({response['status']})", *response["errors"]]
    try:
        document = json.loads((folder / COMMENTS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return target, [], [f"{COMMENTS_FILE} is missing or isn't valid JSON: {exc}"]
    rows = document.get("comments") if isinstance(document, dict) else None
    if not isinstance(rows, list) or document.get("schema_version") != "1.0":
        return target, [], [f'{COMMENTS_FILE} needs "schema_version": "1.0" and a comments list']
    problems: list[str] = []
    comments = []
    for index, row in enumerate(rows[:MAX_COMMENTS]):
        quote = row.get("quote") if isinstance(row, dict) else None
        comment = row.get("comment") if isinstance(row, dict) else None
        suggestion = row.get("suggestion") if isinstance(row, dict) else None
        if (
            not isinstance(quote, str)
            or not quote.strip()
            or not isinstance(comment, str)
            or not comment.strip()
        ):
            problems.append(f"comment {index + 1} needs a quote and a comment")
            continue
        if suggestion is not None and not isinstance(suggestion, str):
            problems.append(f"comment {index + 1} has a suggestion that isn't text")
            suggestion = None
        kind = row.get("kind")
        comments.append(
            {
                "index": index,
                "key": comment_key(index, quote),
                "quote": quote[:2000],
                "kind": kind if kind in COMMENT_KINDS else "other",
                "comment": comment.strip()[:4000],
                "suggestion": suggestion[:8000] if suggestion is not None else None,
            }
        )
    if len(rows) > MAX_COMMENTS:
        problems.append(f"only the first {MAX_COMMENTS} comments are shown")
    return target, comments, problems


def comment_key(index: int, quote: str) -> str:
    return f"comment:{index}:{hashlib.sha256(quote.encode('utf-8')).hexdigest()[:16]}"


def _latest_revision(root: Path, decisions: dict[str, Any]) -> str | None:
    revisions = [
        row["revision"] for row in decisions.values() if isinstance(row, dict) and row.get("revision")
    ]
    return revisions[-1] if revisions else None


def review(
    root: Path,
    application_id: str,
    ref: str,
    *,
    compare_with: str | None = None,
    request_path: str | None = None,
    words: int | None = None,
    characters: int | None = None,
) -> dict[str, Any]:
    """Everything the review screen shows for one document."""
    from .studio.review import read_decisions

    document = read_document(root, application_id, ref)
    result: dict[str, Any] = {
        "document": {key: document[key] for key in ("ref", "kind", "name", "readable")},
        "text": document["text"],
        "compare_options": _compare_options(root, application_id, document) if document["readable"] else [],
        "changes": None,
        "checks": [],
        "requests": [],
        "comments": [],
        "comment_problems": [],
    }
    if not document["readable"]:
        result["unreadable"] = (
            "No text can be read from this PDF; it may be scanned. It can't be reviewed here."
        )
        return result
    if compare_with:
        other = read_document(root, application_id, compare_with)
        if not other["readable"]:
            raise ApplicationError("no text can be read from the document to compare with")
        result["changes"] = {"with": other["name"], "rows": changes(other["text"], document["text"])}
    result["checks"] = checks(root, document, words=words, characters=characters)
    result["requests"] = review_requests(root, application_id, ref)
    if request_path is None and result["requests"]:
        request_path = result["requests"][0]["path"]
    if request_path is None:
        return result
    target, comments, problems = _comments(root, request_path)
    if target.get("document") != ref:
        raise ApplicationError("that review request is for another document")
    decisions = read_decisions(root, request_path)
    latest = _latest_revision(root, decisions)
    current = document["text"]
    if latest and document["kind"] in ("markdown", "text"):
        current = _decode(_revision_path(root, request_path, latest).read_bytes())
        result["revision"] = latest
    now, then = _squash(current), _squash(str(target.get("text") or ""))
    rows = []
    for row in comments:
        quote = _squash(row["quote"])
        state = "current" if quote in now else "outdated" if quote in then else "not-found"
        rows.append(
            {
                **row,
                "state": state,
                "decision": decisions.get(row["key"]),
                "accept": _accept_kind(document, row, state),
            }
        )
        decision = decisions.get(row["key"]) or {}
        if decision.get("bullet_id") and decision.get("proposed"):
            # Chosen before: the passage may have changed because of that choice, which can still change.
            rows[-1].update(accept="choose", bullet_id=decision["bullet_id"], proposed=decision["proposed"])
        elif document["kind"] == "studio" and state == "current" and row["suggestion"] is not None:
            rows[-1].update(_studio_proposal(document, row))
    result.update(request_path=request_path, comments=rows, comment_problems=problems)
    return result


def _accept_kind(document: dict[str, Any], row: dict[str, Any], state: str) -> str | None:
    if row["suggestion"] is None or state != "current":
        return None
    if document["kind"] in ("markdown", "text"):
        return "revision"
    return "choose" if document["kind"] == "studio" else "copy"


def _studio_proposal(document: dict[str, Any], row: dict[str, Any]) -> dict[str, Any]:
    from .studio.markup import plain

    quote = _squash(row["quote"])
    for bullet_id, text in document["bullets"].items():
        if row["quote"] in text:
            return {"bullet_id": bullet_id, "proposed": text.replace(row["quote"], row["suggestion"], 1)}
        if quote in _squash(plain(text)):
            return {
                "bullet_id": bullet_id,
                "proposed": _squash(plain(text)).replace(quote, row["suggestion"], 1),
            }
    return {"accept": "copy"}  # a passage outside the bullets: the student edits it in Studio


def review_requests(root: Path, application_id: str, ref: str) -> list[dict[str, Any]]:
    from .application_files import related_requests

    application = find_application(root, application_id)
    return [
        {key: row[key] for key in ("path", "created_at", "response_status", "request_text")}
        for row in related_requests(root, application)
        if row["target"].get("kind") == TARGET_KIND and row["target"].get("document") == ref
    ]


def decide(
    root: Path, application_id: str, ref: str, request_path: str, key: str, choice: str
) -> dict[str, Any]:
    """Accept or reject one comment's suggestion. Accepting never changes the original document."""
    from .studio.review import save_decision

    read_request(root, request_path)
    current = review(root, application_id, ref, request_path=request_path)
    row = next((row for row in current["comments"] if row["key"] == key), None)
    if row is None:
        raise ApplicationError("that comment isn't in this review")
    if choice == "dismiss":
        save_decision(root, request_path, key, {"choice": "dismiss"})
    elif choice in ("use", "keep", "reject") and row.get("accept") == "choose":
        from .studio.review import apply_choice
        from .studio.store import Studio

        with Studio(root) as studio:
            apply_choice(
                studio,
                request_path,
                key,
                {**row, "in_version": True},
                choice,
                ref[len(STUDIO) :],
            )
    elif choice == "accept" and row.get("accept") == "revision":
        revision = _write_revision(root, application_id, ref, request_path, current, row)
        save_decision(
            root,
            request_path,
            key,
            {
                "choice": "accept",
                "revision": revision,
                "sha256": hashlib.sha256(
                    _revision_path(root, request_path, revision).read_bytes()
                ).hexdigest(),
            },
        )
    elif choice == "accept" and row.get("accept") == "copy":
        save_decision(root, request_path, key, {"choice": "copied"})
    else:
        raise ApplicationError("that choice isn't available for this comment")
    return review(root, application_id, ref, request_path=request_path)


def _write_revision(
    root: Path, application_id: str, ref: str, request_path: str, current: dict[str, Any], row: dict[str, Any]
) -> str:
    """Apply one suggestion to the latest text and save it as a new file in the request's revisions/."""
    folder = request_folder(root, request_path)
    if current.get("revision"):
        base = _revision_path(root, request_path, current["revision"])
    else:
        base = application_file(root, application_id, ref)
    text = _decode(base.read_bytes())
    quote = row["quote"]
    if text.count(quote) != 1:
        pattern = re.compile(r"\s+".join(re.escape(word) for word in quote.split()))
        matches = list(pattern.finditer(text))
        if len(matches) != 1:
            raise ApplicationError(
                "the quoted passage appears more than once or not exactly; edit it yourself"
            )
        start, end = matches[0].span()
    else:
        start = text.index(quote)
        end = start + len(quote)
    revised = text[:start] + row["suggestion"] + text[end:]
    if "\r\n" in text:
        revised = revised.replace("\r\n", "\n").replace("\n", "\r\n")
    stem, suffix = os.path.splitext(PurePosixPath(ref).name)
    stem = re.sub(r"[^A-Za-z0-9._-]", "-", stem).strip(".-") or "document"
    revisions = folder / "revisions"
    revisions.mkdir(exist_ok=True)
    # Written beside its final name, then linked into place, which fails rather than replace a file.
    temporary = revisions / f".{stem}.{os.getpid()}.partial"
    temporary.write_bytes(revised.encode("utf-8"))
    try:
        number = 1
        while True:
            path = revisions / f"{stem}-rev{number}{suffix}"
            try:
                os.link(temporary, path)
                return path.relative_to(root).as_posix()
            except FileExistsError:
                number += 1
    finally:
        temporary.unlink(missing_ok=True)


def _revision_path(root: Path, request_path: str, relative: str) -> Path:
    folder = request_folder(root, request_path)
    path = root.joinpath(*relative.split("/"))
    return secure_workspace_path(root, folder / "revisions", path, "revision")


def undo_run_revision(root: Path, request_path: str, key: str, decision: dict[str, Any]) -> None:
    from .studio.review import read_decisions, save_decision

    revision = decision["revision"]
    path = _revision_path(root, request_path, revision)
    if (
        _latest_revision(root, read_decisions(root, request_path)) != revision
        or path.stat().st_nlink != 1
        or hashlib.sha256(path.read_bytes()).hexdigest() != decision.get("sha256")
    ):
        raise ApplicationError("The accepted revision changed or has a later revision.")
    path.unlink()
    save_decision(root, request_path, key, None)
