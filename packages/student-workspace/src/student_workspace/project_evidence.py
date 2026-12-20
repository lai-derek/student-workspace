"""Public GitHub documentation as evidence for a project in the résumé library (W4G, SRC-03).

A student picks one of their projects, names a public repository and chooses a few
Markdown files. The files are fetched once, without signing in, from fixed GitHub
endpoints, pinned to a commit and kept as immutable snapshots in the source registry.
Observations (a measured result, a simulation, a target, an experiment) are found in
them deterministically, each with its line permalink and whatever the text states
about workload, units, hardware, baseline, sample size, method, caveats and scope.
Everything a document doesn't say is `unknown`.

Repository text is untrusted data. It is never treated as an instruction, never sent
to a model here, and never sent anywhere else. Nothing about the student, their
profile or a posting is ever sent to GitHub.

A repository can't show who did the work. So each observation starts as a proposed
claim, and only the student's approval or correction makes it eligible for
tailoring. Private ownership notes record what the student decided, built, shared
with collaborators or did with AI help, how they'd explain it and what they must not
claim. Those notes and the claims never leave the workspace and never go into an
export.

Refresh is explicit. It compares pinned snapshots: an unchanged file changes nothing,
a changed or deleted one withholds the claims that rest on it until the student
reconciles them, and a failed refresh keeps the last snapshot and its date.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote, urlsplit

from .sources import import_bytes
from .state import (
    WorkspaceStateError,
    atomic_json,
    read_json,
    require_workspace,
    state_path,
    utc_now,
    workspace_lock,
)

API = "https://api.github.com"
TIMEOUT = 20.0
MAX_FILES = 8
MAX_FILE_BYTES = 200_000
MAX_TREE_ENTRIES = 5000
MAX_OBSERVATIONS = 40
LOCK = "project-evidence"
_NAME = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
_REPO = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
_REF = re.compile(r"^[A-Za-z0-9._/-]{1,200}$")
_SHA = re.compile(r"^[0-9a-f]{40}$")
_SUGGEST = re.compile(
    r"(?:^|/)(readme|architecture|design|benchmarks?|results?|evaluation|decisions?|adr[-_\w]*|"
    r"limitations?|performance|testing|tests?)(?:[-_.\w]*)\.(?:md|markdown)$",
    re.I,
)
_MARKDOWN = (".md", ".markdown")
KINDS = ("measured", "simulated", "targeted", "experimental")
_TARGET = re.compile(r"\b(?:target(?:s|ed)?|goal|aim(?:s|ed)?|plan(?:s|ned)?|want|hope|will|should)\b", re.I)
_SIMULATED = re.compile(r"\b(?:simulat(?:ed|ion|or)|spice|model(?:ed|led)? (?:result|output))\b", re.I)
_EXPERIMENTAL = re.compile(
    r"\b(?:experimental|prototype|proof of concept|poc|not shipped|behind a flag)\b", re.I
)
_NUMBER_UNIT = re.compile(
    r"(?P<value>[<>~≈]?\s*\d+(?:[.,]\d+)?\s*(?:[kKmMgG]\b)?)\s*"
    r"(?P<unit>%|x\b|×|ms\b|µs\b|us\b|ns\b|s\b|sec(?:onds)?\b|min(?:utes)?\b|fps\b|hz\b|khz\b|mhz\b|ghz\b|"
    r"db\b|dbfs\b|mv\b|v\b|ma\b|a\b|mw\b|w\b|kb\b|mb\b|gb\b|tokens?\b|requests?/s|req/s|rps\b|ops/s|"
    r"rows\b|items\b|postings\b|files\b|tests\b)",
    re.I,
)
_SAMPLE = re.compile(r"\b(?:n\s*=\s*(\d+)|(\d+)\s+(?:runs|trials|repetitions|samples|iterations))\b", re.I)
# A clause runs to the end of a sentence; a decimal point ("9.8") doesn't end it.
_CLAUSE = r"(?:[^.;\n]|\.\d){0,80}"
_BASELINE = re.compile(rf"\b(?:vs\.?|versus|compared (?:to|with)|baseline|from\s+\S+\s+to)\b{_CLAUSE}", re.I)
_HARDWARE = re.compile(
    r"\b(?:on (?:an? )?[^.;\n]{0,40}\b(?:laptop|desktop|cpu|gpu|core|ryzen|intel|m[1-4]|raspberry pi|stm32|"
    r"esp32|arduino|fpga|windows|linux)[^.;\n]{0,30})",
    re.I,
)
_METHOD = re.compile(rf"\b(?:measured|timed|benchmarked|profiled|using|with)\b{_CLAUSE}", re.I)
_CAVEAT = re.compile(
    r"\b(?:only|limitation|caveat|not (?:yet|measured|tested)|excludes?|approximate|"
    r"may|unverified|cold|warm)\b",
    re.I,
)
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$")
NOTE_FIELDS = ("decisions", "implementation", "collaboration", "ai_assistance", "interview", "do_not_claim")
CLAIM_STATES = ("proposed", "approved", "corrected", "rejected", "needs-reconcile")

Transport = Callable[[str], tuple[int, dict[str, str], bytes]]


class GitHubUnavailable(WorkspaceStateError):
    """GitHub couldn't be read. The message says what the student can do."""


# ---------- the safe HTTP boundary ----------


def http_transport(url: str) -> tuple[int, dict[str, str], bytes]:
    """One unauthenticated GET to the fixed GitHub API host. Redirects are never followed."""
    import httpx

    if urlsplit(url).hostname != "api.github.com" or urlsplit(url).scheme != "https":
        raise GitHubUnavailable("Only GitHub's own API is read.")
    try:
        response = httpx.get(
            url,
            headers={"accept": "application/vnd.github+json", "user-agent": "student-workspace"},
            timeout=TIMEOUT,
            follow_redirects=False,
        )
    except httpx.HTTPError:
        raise GitHubUnavailable("GitHub couldn't be reached. Try again later.") from None
    return (
        response.status_code,
        {k.lower(): v for k, v in response.headers.items()},
        response.content[: MAX_FILE_BYTES * 2],
    )


def _default() -> Transport:
    return http_transport


def _get(transport: Transport, path: str) -> Any:
    url = API + path
    status, headers, body = transport(url)
    if status in {301, 302, 303, 307, 308}:
        raise GitHubUnavailable("GitHub answered with a redirect, so nothing was read.")
    if status in {403, 429} and (headers.get("x-ratelimit-remaining") == "0" or status == 429):
        reset = headers.get("x-ratelimit-reset")
        when = f" GitHub says the limit resets at Unix time {reset}." if reset and reset.isdigit() else ""
        raise GitHubUnavailable("GitHub's limit for unsigned-in reads was reached." + when)
    if status == 404:
        raise GitHubUnavailable("That repository, ref or file isn't public or doesn't exist.")
    if status != 200:
        raise GitHubUnavailable(f"GitHub answered with status {status}, so nothing was read.")
    try:
        return json.loads(body)
    except ValueError:
        raise GitHubUnavailable("GitHub's answer couldn't be read.") from None


def parse_repository(value: str) -> tuple[str, str]:
    """`owner/repo` or a github.com link to the repository itself."""
    text = value.strip().removesuffix("/").removesuffix(".git")
    if text.startswith(("https://", "http://")):
        parts = urlsplit(text)
        if parts.hostname not in {"github.com", "www.github.com"} or parts.username or parts.query:
            raise WorkspaceStateError("Enter a public github.com repository, like owner/name.")
        text = parts.path.strip("/")
    pieces = text.split("/")
    if len(pieces) != 2 or not _NAME.fullmatch(pieces[0]) or not _REPO.fullmatch(pieces[1]):
        raise WorkspaceStateError("Enter a public github.com repository, like owner/name.")
    if pieces[1] in {".", ".."}:
        raise WorkspaceStateError("Enter a public github.com repository, like owner/name.")
    return pieces[0], pieces[1]


def _safe_path(path: str) -> str:
    pure = PurePosixPath(path)
    if (
        not path
        or path.startswith("/")
        or "\\" in path
        or any(part in {"", ".", ".."} for part in pure.parts)
        or not path.lower().endswith(_MARKDOWN)
        or len(path) > 300
    ):
        raise WorkspaceStateError(f"{path!r} isn't a Markdown file in the repository.")
    return path


# ---------- preview ----------


def preview(owner_repo: str, ref: str = "HEAD", *, transport: Transport | None = None) -> dict[str, Any]:
    """Resolve the ref to a commit and list the Markdown files a student might choose."""
    transport = transport or _default()
    owner, repo = parse_repository(owner_repo)
    ref = ref.strip() or "HEAD"
    if not _REF.fullmatch(ref) or ".." in ref:
        raise WorkspaceStateError("Choose a branch, tag or commit.")
    commit = _get(transport, f"/repos/{owner}/{repo}/commits/{quote(ref, safe='')}")
    sha = commit.get("sha") if isinstance(commit, dict) else None
    if not isinstance(sha, str) or not _SHA.fullmatch(sha):
        raise GitHubUnavailable("GitHub didn't name a commit for that ref.")
    tree = _get(transport, f"/repos/{owner}/{repo}/git/trees/{sha}?recursive=1")
    entries = (tree.get("tree") or [])[:MAX_TREE_ENTRIES] if isinstance(tree, dict) else []
    files: list[dict[str, Any]] = []
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("type") != "blob":
            continue
        path = str(entry.get("path") or "")
        # Symlinks (mode 120000) and submodules are never read.
        if entry.get("mode") != "100644" or not path.lower().endswith(_MARKDOWN):
            continue
        size = entry.get("size") if isinstance(entry.get("size"), int) else None
        try:
            _safe_path(path)
        except WorkspaceStateError:
            continue
        files.append(
            {
                "path": path,
                "size": size,
                "suggested": bool(_SUGGEST.search(path)) and (size or 0) <= MAX_FILE_BYTES,
                "too_large": (size or 0) > MAX_FILE_BYTES,
            }
        )
    files.sort(key=lambda row: (not row["suggested"], str(row["path"]).count("/"), str(row["path"])))
    return {
        "repository": f"{owner}/{repo}",
        "ref": ref,
        "commit": sha,
        "files": files[:200],
        "truncated": bool(isinstance(tree, dict) and tree.get("truncated"))
        or len(entries) >= MAX_TREE_ENTRIES,
        "limits": {"files": MAX_FILES, "bytes_per_file": MAX_FILE_BYTES},
    }


def _fetch_file(transport: Transport, owner: str, repo: str, sha: str, path: str) -> bytes:
    answer = _get(transport, f"/repos/{owner}/{repo}/contents/{quote(path)}?ref={sha}")
    if not isinstance(answer, dict) or answer.get("type") != "file" or answer.get("encoding") != "base64":
        raise GitHubUnavailable(f"{path} isn't a plain file, so it wasn't read.")
    size = answer.get("size")
    if not isinstance(size, int) or size > MAX_FILE_BYTES:
        raise GitHubUnavailable(f"{path} is larger than {MAX_FILE_BYTES // 1000} KB, so it wasn't read.")
    try:
        content = base64.b64decode(str(answer.get("content") or ""), validate=False)
    except ValueError:
        raise GitHubUnavailable(f"{path} couldn't be decoded.") from None
    if len(content) > MAX_FILE_BYTES or b"\x00" in content:
        raise GitHubUnavailable(f"{path} isn't a text file, so it wasn't read.")
    try:
        content.decode("utf-8")
    except UnicodeDecodeError:
        raise GitHubUnavailable(f"{path} isn't UTF-8 text, so it wasn't read.") from None
    return content


# ---------- observations ----------


def _kind(line: str) -> str:
    if _EXPERIMENTAL.search(line):
        return "experimental"
    if _SIMULATED.search(line):
        return "simulated"
    if _TARGET.search(line):
        return "targeted"
    return "measured"


def _field(pattern: re.Pattern[str], line: str) -> str:
    match = pattern.search(line)
    return match.group(0).strip() if match else "unknown"


def observations(text: str, *, repository: str, commit: str, path: str) -> list[dict[str, Any]]:
    """Lines that state a number with a unit, each with its section, line permalink and stated context."""
    found: list[dict[str, Any]] = []
    section = ""
    in_code = False
    lines = text.splitlines()
    for number, line in enumerate(lines, start=1):
        if line.strip().startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        heading = _HEADING.match(line)
        if heading:
            section = heading.group(1)[:120]
            continue
        match = _NUMBER_UNIT.search(line)
        if not match:
            continue
        sample = _SAMPLE.search(line)
        nearby = " ".join(lines[number - 1 : number + 1])
        found.append(
            {
                "id": hashlib.sha256(f"{repository}|{path}|{line.strip()}".encode()).hexdigest()[:16],
                "text": line.strip()[:400],
                "section": section or "unknown",
                "line": number,
                "permalink": f"https://github.com/{repository}/blob/{commit}/{quote(path)}#L{number}",
                "kind": _kind(line),
                "result": f"{match.group('value').strip()} {match.group('unit')}",
                "units": match.group("unit"),
                "workload": section or "unknown",
                "hardware": _field(_HARDWARE, line),
                "baseline": _field(_BASELINE, line),
                "sample_size": next((group for group in sample.groups() if group), "unknown")
                if sample
                else "unknown",
                "method": _field(_METHOD, line),
                "caveats": _field(_CAVEAT, nearby),
                "scope": section or "unknown",
            }
        )
        if len(found) >= MAX_OBSERVATIONS:
            break
    return found


# ---------- storage ----------


def _path(root: Path) -> Path:
    return state_path(root, "student-workspace", "project-evidence.json")


def _load(root: Path) -> dict[str, Any]:
    return read_json(_path(root), {"schema_version": "1.0", "projects": {}})


def _save(root: Path, data: dict[str, Any]) -> None:
    path = _path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_json(path, data)


def _project_titles(root: Path) -> dict[str, str]:
    from .studio.store import Studio

    with Studio(root) as studio:
        return {
            entry["id"]: entry.get("title") or "Untitled project"
            for entry in studio.library()
            if entry.get("kind") == "project"
        }


def _require_project(root: Path, project_id: str) -> str:
    titles = _project_titles(root)
    if project_id not in titles:
        raise WorkspaceStateError("Choose a project from your résumé library.")
    return titles[project_id]


def view(root: Path, project_id: str) -> dict[str, Any]:
    """The project's evidence, claims and private notes, for the student only."""
    root, _metadata = require_workspace(root)
    project = _load(root)["projects"].get(project_id)
    return project or {
        "project_id": project_id,
        "repository": None,
        "snapshots": [],
        "claims": {},
        "notes": {},
    }


def capture(
    root: Path,
    project_id: str,
    owner_repo: str,
    commit: str,
    paths: list[str],
    *,
    transport: Transport | None = None,
) -> dict[str, Any]:
    """Snapshot the chosen files at one commit and propose a claim for each observation."""
    transport = transport or _default()
    root, _metadata = require_workspace(root)
    title = _require_project(root, project_id)
    owner, repo = parse_repository(owner_repo)
    if not _SHA.fullmatch(commit):
        raise WorkspaceStateError("Preview the repository first, so its commit is known.")
    chosen = list(dict.fromkeys(_safe_path(path) for path in paths))
    if not chosen or len(chosen) > MAX_FILES:
        raise WorkspaceStateError(f"Choose between 1 and {MAX_FILES} Markdown files.")
    repository = f"{owner}/{repo}"
    fetched = {path: _fetch_file(transport, owner, repo, commit, path) for path in chosen}
    now = utc_now()
    snapshots = []
    for path, content in fetched.items():
        stored = import_bytes(
            root,
            PurePosixPath(path).name,
            content,
            folder="github",
            custom={"repository": repository, "commit": commit, "path": path, "project_id": project_id},
        )
        text = content.decode("utf-8")
        snapshots.append(
            {
                "path": path,
                "commit": commit,
                "sha256": hashlib.sha256(content).hexdigest(),
                "stored_path": stored["stored_path"],
                "retrieved_at": now,
                "observations": observations(text, repository=repository, commit=commit, path=path),
            }
        )
    with workspace_lock(root, LOCK):
        data = _load(root)
        project = data["projects"].setdefault(
            project_id,
            {
                "project_id": project_id,
                "title": title,
                "snapshots": [],
                "claims": {},
                "notes": {},
                "history": [],
            },
        )
        if project.get("repository") not in (None, repository):
            raise WorkspaceStateError("This project already uses another repository. Disconnect it first.")
        project["repository"] = repository
        project["ref_commit"] = commit
        known = {(row["path"], row["sha256"]) for row in project["snapshots"]}
        for snapshot in snapshots:
            if (snapshot["path"], snapshot["sha256"]) in known:
                continue  # the same file at the same content: nothing changes
            project["snapshots"] = [row for row in project["snapshots"] if row["path"] != snapshot["path"]]
            project["snapshots"].append(snapshot)
            for observation in snapshot["observations"]:
                project["claims"].setdefault(
                    observation["id"],
                    {
                        "id": observation["id"],
                        "status": "proposed",
                        "text": observation["text"],
                        "path": snapshot["path"],
                        "observation": observation,
                        "updated_at": now,
                    },
                )
        project["captured_at"] = now
        _save(root, data)
    return view(root, project_id)


def decide(
    root: Path, project_id: str, claim_id: str, decision: str, *, text: str | None = None
) -> dict[str, Any]:
    """The student approves, corrects or rejects a proposed claim. Each change can be undone."""
    if decision not in {"approved", "corrected", "rejected", "proposed"}:
        raise WorkspaceStateError("Approve, correct or reject the claim.")
    with workspace_lock(root, LOCK):
        data = _load(root)
        project = data["projects"].get(project_id)
        claim = (project or {}).get("claims", {}).get(claim_id)
        if claim is None:
            raise WorkspaceStateError("That claim isn't in this project's evidence.")
        if claim["status"] == "needs-reconcile" and decision != "rejected" and text is None:
            raise WorkspaceStateError("The document changed. Read it again and correct the claim.")
        token = secrets.token_hex(8)
        project.setdefault("history", []).append(
            {"token": token, "claim_id": claim_id, "previous": {k: claim.get(k) for k in ("status", "text")}}
        )
        project["history"] = project["history"][-50:]
        if decision == "corrected":
            if not text or not text.strip() or len(text) > 400:
                raise WorkspaceStateError("Write the corrected claim in at most 400 characters.")
            claim["text"] = text.strip()
        claim["status"] = decision
        claim["updated_at"] = utc_now()
        claim["undo"] = token
        _save(root, data)
    return claim


def undo(root: Path, project_id: str, token: str) -> dict[str, Any]:
    with workspace_lock(root, LOCK):
        data = _load(root)
        project = data["projects"].get(project_id) or {}
        entry = next((row for row in project.get("history", []) if row["token"] == token), None)
        if entry is None:
            raise WorkspaceStateError("There's nothing to undo for that change.")
        claim = project["claims"].get(entry["claim_id"])
        if claim is None or claim.get("undo") != token:
            raise WorkspaceStateError("The claim changed again since, so that change can't be undone.")
        claim.update(entry["previous"])
        claim.pop("undo", None)
        claim["updated_at"] = utc_now()
        project["history"] = [row for row in project["history"] if row["token"] != token]
        _save(root, data)
    return claim


def set_notes(root: Path, project_id: str, notes: dict[str, str]) -> dict[str, Any]:
    """Private ownership notes. They never leave the workspace or reach an export."""
    if set(notes) - set(NOTE_FIELDS):
        raise WorkspaceStateError("Unknown note fields.")
    if any(not isinstance(value, str) or len(value) > 2000 for value in notes.values()):
        raise WorkspaceStateError("Each note can be at most 2,000 characters.")
    with workspace_lock(root, LOCK):
        data = _load(root)
        project = data["projects"].get(project_id)
        if project is None:
            raise WorkspaceStateError("Add the repository's evidence first.")
        project["notes"] = {**project.get("notes", {}), **{k: v.strip() for k, v in notes.items()}}
        _save(root, data)
    return project["notes"]


def refresh(
    root: Path, project_id: str, ref: str = "HEAD", *, transport: Transport | None = None
) -> dict[str, Any]:
    """Compare the pinned snapshots with the ref's current commit. Failure keeps the last snapshot."""
    transport = transport or _default()
    root, _metadata = require_workspace(root)
    project = _load(root)["projects"].get(project_id)
    if not project or not project.get("repository"):
        raise WorkspaceStateError("Add the repository's evidence first.")
    owner, repo = parse_repository(project["repository"])
    try:
        current = preview(project["repository"], ref, transport=transport)
        fresh: dict[str, bytes | None] = {}
        listed = {row["path"] for row in current["files"]}
        for snapshot in project["snapshots"]:
            path = snapshot["path"]
            fresh[path] = (
                _fetch_file(transport, owner, repo, current["commit"], path) if path in listed else None
            )
    except GitHubUnavailable as exc:
        with workspace_lock(root, LOCK):
            data = _load(root)
            data["projects"][project_id]["refresh"] = {
                "status": "failed",
                "detail": str(exc),
                "at": utc_now(),
            }
            _save(root, data)
        return {
            "status": "failed",
            "detail": str(exc),
            "kept": [
                {"path": row["path"], "retrieved_at": row["retrieved_at"]} for row in project["snapshots"]
            ],
        }
    changed: list[str] = []
    deleted: list[str] = []
    with workspace_lock(root, LOCK):
        data = _load(root)
        project = data["projects"][project_id]
        for snapshot in project["snapshots"]:
            content = fresh[snapshot["path"]]
            if content is None:
                deleted.append(snapshot["path"])
            elif hashlib.sha256(content).hexdigest() != snapshot["sha256"]:
                changed.append(snapshot["path"])
        affected = set(changed) | set(deleted)
        for claim in project["claims"].values():
            if claim["path"] in affected and claim["status"] != "rejected":
                claim["status"] = "needs-reconcile"
                claim["updated_at"] = utc_now()
        project["refresh"] = {
            "status": "changed" if affected else "unchanged",
            "commit": current["commit"],
            "changed": changed,
            "deleted": deleted,
            "at": utc_now(),
        }
        _save(root, data)
    return project["refresh"]


def disconnect(root: Path, project_id: str) -> dict[str, Any]:
    """Remove the repository link, its claims and notes. Snapshots stay in the source registry."""
    with workspace_lock(root, LOCK):
        data = _load(root)
        removed = data["projects"].pop(project_id, None)
        _save(root, data)
    return {"removed": bool(removed)}


# ---------- tailoring ----------


def eligible(root: Path) -> list[dict[str, Any]]:
    """Approved or corrected claims, with the caveats and source that go with them."""
    rows = []
    for project in _load(root)["projects"].values():
        for claim in project.get("claims", {}).values():
            if claim["status"] not in {"approved", "corrected"}:
                continue
            observation = claim["observation"]
            rows.append(
                {
                    "project_id": project["project_id"],
                    "project": project.get("title"),
                    "claim_id": claim["id"],
                    "text": claim["text"],
                    "kind": observation["kind"],
                    "caveats": observation["caveats"],
                    "scope": observation["scope"],
                    "evidence": observation["permalink"],
                    "commit": project.get("ref_commit"),
                }
            )
    return rows


def _fts_query(text: str) -> str:
    words = [word for word in re.findall(r"[A-Za-z][A-Za-z0-9+#]{2,}", text.lower()) if len(word) >= 3]
    return " OR ".join(f'"{word}"' for word in dict.fromkeys(words))[:2000]


def for_posting(root: Path, posting_text: str, limit: int = 3) -> list[dict[str, Any]]:
    """The few approved claims most relevant to one posting, by local BM25 search. Nothing is sent."""
    rows = eligible(root)
    query = _fts_query(posting_text)
    if not rows or not query:
        return []
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE VIRTUAL TABLE claims USING fts5(body, tokenize='unicode61')")
        db.executemany(
            "INSERT INTO claims(rowid, body) VALUES (?, ?)",
            [(index, f"{row['project']} {row['text']} {row['scope']}") for index, row in enumerate(rows)],
        )
        hits = db.execute(
            "SELECT rowid, bm25(claims) FROM claims WHERE claims MATCH ? ORDER BY bm25(claims) LIMIT ?",
            (query, limit),
        ).fetchall()
    return [rows[rowid] for rowid, _score in hits]
