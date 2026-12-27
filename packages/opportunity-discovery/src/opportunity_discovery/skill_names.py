"""Skill names the AI reads from posting requirements, merged, and counted across recent searches.

With AI connected, a Find asks the AI once (in the same Find, which counts once toward the daily
limit) which skills the requirements of the roles it chose name. The app keeps a name only when the
words the AI quotes are in that posting's requirements, and not negated ("no Python needed"),
and takes required or preferred from the posting's own line. Names are merged: one the app's
fixed list knows ("cpp" is C++) takes that list's name, and two that differ only in case or
punctuation are one skill under the first name seen. What was read is kept per role in the
private workspace (`role-skills.json`), so a posting is read once while its text is unchanged.

Counting across recent searches (`recent`) takes the distinct roles of the Find runs of the last
`RECENT_DAYS` days, each role once however many searches found it. A role the AI hasn't read
uses the fixed list. Every count keeps the roles behind it.

No skill name ever counts as the student's experience, and missing evidence never means the
student lacks a skill.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from student_workspace.state import (
    WorkspaceStateError,
    atomic_json,
    read_json,
    state_path,
    utc_now,
    workspace_lock,
)

from . import finder
from .fit import requirements

FILE = "role-skills.json"
RECENT_DAYS = 30
PER_CALL = 8  # forty postings take the AI longer than any call may run
KEPT_ROLES = 2000
MAX_SKILLS = 15
_NEGATION = re.compile(
    r"\b(?:no|not|without|never|don't|do not|doesn't|does not|isn't|is not)\b[^.;\n]{0,40}$", re.I
)
_NEGATED_AFTER = re.compile(
    r"^[^.;\n]{0,30}\b(?:not required|not needed|isn't required|is not required)\b", re.I
)


def _path(root: Path, *, create: bool = False) -> Path:
    return finder._file(root, FILE, create=create)


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def key(name: str) -> str:
    """Two names with the same key are one skill: case, spacing and punctuation don't matter,
    except + and #, which tell C++ and C# from C."""
    return re.sub(r"[^a-z0-9+#]", "", name.lower())


def canonical(name: str, known: dict[str, str]) -> str | None:
    """The name a skill is counted under: the fixed list's, then the first name seen."""
    from .skills import _COMPILED

    name = " ".join(name.split())[:60]
    if not name or not key(name):
        return None
    for skill, patterns in _COMPILED.items():
        if any(pattern.fullmatch(name) for pattern in patterns) or key(skill) == key(name):
            return skill
    return known.get(key(name), name)


def _flat(text: str) -> str:
    return " ".join(text.lower().split())


def located(as_written: str, text: str) -> dict[str, Any] | None:
    """The requirement line that holds the quoted words, unless the line negates them."""
    quote = _flat(as_written)
    if len(quote) < 1:
        return None
    for line in requirements(text):
        body = line["text"]
        flat = _flat(body)
        at = flat.find(quote)
        if at < 0:
            continue
        if _NEGATION.search(flat[:at]) or _NEGATED_AFTER.search(flat[at + len(quote) :]):
            return None
        return {"level": "required" if line["mandatory"] else "preferred", "excerpt": body[:200]}
    return None


def stored(root: Path) -> dict[str, Any]:
    return read_json(_path(root), {"roles": {}, "names": {}})


def known_names(data: dict[str, Any]) -> dict[str, str]:
    return dict(data.get("names") or {})


def for_results(root: Path, results: list[dict[str, Any]]) -> dict[str, dict[str, dict[str, Any]]]:
    """What the AI read for each of these roles, while the posting's text is unchanged."""
    data = stored(root)
    found = {}
    for result in results:
        entry = (data.get("roles") or {}).get(result.get("id") or "")
        text = result.get("requirements_text") or ""
        if entry and text and entry.get("hash") == _hash(text):
            found[result["id"]] = entry.get("skills") or {}
    return found


def unread(root: Path, results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    done = for_results(root, results)
    return [
        result
        for result in results
        if result.get("kind") == "role"
        and result.get("opening") != "closed"
        and (result.get("requirements_text") or "").strip()
        and result["id"] not in done
    ]


def extract(
    root: Path,
    results: list[dict[str, Any]],
    call: Callable[[dict[str, Any]], tuple[dict[str, Any], dict[str, Any]]],
) -> dict[str, Any]:
    """Ask the AI once for the skills of up to `PER_CALL` postings not read yet, and keep what
    checks out. Returns the call's facts; raises when the call fails (the caller goes on)."""
    todo = unread(root, results)[:PER_CALL]
    if not todo:
        return {"calls": 0, "roles": 0, "kept": 0, "refused": 0}
    data = stored(root)
    names = known_names(data)
    answer, meta = call(
        {
            "known_names": sorted(set(names.values()))[:200],
            "roles": [
                {"role_id": result["id"], "requirements": str(result["requirements_text"])[:2000]}
                for result in todo
            ],
        }
    )
    by_id = {result["id"]: result for result in todo}
    read: dict[str, dict[str, dict[str, Any]]] = {result["id"]: {} for result in todo}
    kept = refused = 0
    for row in answer.get("roles") or []:
        if not isinstance(row, dict) or row.get("role_id") not in by_id:
            continue
        result = by_id[row["role_id"]]
        found = read[result["id"]]
        for skill in (row.get("skills") or [])[:40]:
            if not isinstance(skill, dict) or not isinstance(skill.get("as_written"), str):
                continue
            place = located(skill["as_written"], result["requirements_text"])
            name = canonical(str(skill.get("name") or ""), names)
            if place is None or name is None:
                refused += 1
                continue
            names.setdefault(key(name), name)
            current = found.get(name)
            if current is None or (current["level"] == "preferred" and place["level"] == "required"):
                found[name] = place
                kept += current is None
            if len(found) >= MAX_SKILLS:
                break
    with workspace_lock(root, "finder-role-skills"):
        path = _path(root, create=True)
        data = read_json(path, {"roles": {}, "names": {}})
        roles = data.setdefault("roles", {})
        for identifier, found in read.items():
            roles[identifier] = {
                "hash": _hash(by_id[identifier]["requirements_text"]),
                "skills": found,
                "at": utc_now(),
            }
        if len(roles) > KEPT_ROLES:
            for old in sorted(roles, key=lambda item: roles[item].get("at") or "")[: len(roles) - KEPT_ROLES]:
                roles.pop(old)
        data["names"] = {**names, **(data.get("names") or {})}
        atomic_json(path, data)
    return {
        "calls": 1,
        "roles": len(todo),
        "kept": kept,
        "refused": refused,
        "model": meta.get("model"),
        "input_tokens": meta.get("input_tokens"),
        "output_tokens": meta.get("output_tokens"),
    }


def recent_runs(root: Path, days: int = RECENT_DAYS) -> list[dict[str, Any]]:
    """Find runs of the last `days` days, newest first."""
    folder = state_path(root, *f"{finder.FOLDER}/runs".split("/"))
    if not folder.is_dir():
        return []
    since = (datetime.now(UTC) - timedelta(days=days)).isoformat()
    runs = []
    for path in folder.glob("find_*.json"):
        if not finder.RUN_ID.fullmatch(path.stem):
            continue
        try:
            run = finder.read_run(root, path.stem)
        except WorkspaceStateError:
            continue
        if str(run.get("created_at") or "") >= since:
            runs.append(run)
    return sorted(runs, key=lambda run: str(run.get("created_at")), reverse=True)


def recent(root: Path, days: int = RECENT_DAYS) -> dict[str, Any]:
    """Recurring skills across the distinct roles of recent searches, each role once."""
    from .fit import _support, approved_projects
    from .skills import _profile, in_results

    runs = recent_runs(root, days)
    results: list[dict[str, Any]] = []
    seen: set[str] = set()
    for run in runs:
        for result in run.get("results") or []:
            if result.get("id") in seen:
                continue  # found by more than one search: counted once
            seen.add(result.get("id") or "")
            results.append(result)
    profile = _profile(root)
    projects = approved_projects(root)
    counted = in_results(
        results,
        lambda skill: _support(skill, profile, projects),
        extracted=for_results(root, results),
    )
    counted["scope"] = (
        f"Roles from your searches in the last {days} days ({len(runs)} search"
        f"{'' if len(runs) == 1 else 'es'}), each role once."
    )
    counted["searches"] = len(runs)
    return counted
