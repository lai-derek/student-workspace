"""Which skills keep appearing in the roles a search found, and which the student wants to explore.

Counting is local and deterministic. The skill names come from the AI where it has read the
posting (`skill_names`, checked against the posting's own words), otherwise from a small fixed
list. The sample is
the distinct active roles of one search run. A role counts only when a source gave
its own requirements text; prospects without a posting, closed or stale roles,
duplicates and roles with no readable requirements are excluded and counted as such.
Each skill counts once per role, and a role that both requires and prefers it counts
as required. Negated wording ("no Python needed") never counts.

The result describes this search's roles only. It never describes the labor market
or every job at a company.

A skill named only in a role's description, outside its requirements, is a general mention:
counted apart and never as required or preferred. Whether the student's own records show a
skill is reported as demonstrated or not enough evidence; missing evidence never means the
student lacks it. For skills without evidence, `if_developed` lists the roles that ask for
it, as a hypothetical comparison that keeps every other blocker of each role visible.

Skills to explore are a private list in the student's workspace. Tracking a skill
records the roles that motivated it. It never counts as experience, never changes
ranking and never edits a résumé or profile.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from student_workspace.state import WorkspaceStateError, atomic_json, read_json, utc_now, workspace_lock

from . import finder
from .fit import requirements
from .urlnorm import normalize_url

# A small, documented set of unambiguous skills and the words that name them. Each pattern
# matches whole words only, so "C" never matches "C++" or "C#", and "PCB design" is never
# general electronics.
SKILLS: dict[str, tuple[str, ...]] = {
    "Python": (r"python",),
    # Case-sensitive: a capital C on its own, never C++, C#, or a letter grade written "a C".
    "C": (r"(?-i:C)",),
    "C++": (r"c\+\+", r"cpp"),
    "MATLAB": (r"matlab",),
    "Verilog": (r"verilog", r"systemverilog"),
    "VHDL": (r"vhdl",),
    "FPGA": (r"fpgas?",),
    "PCB design": (r"pcb (?:design|layout)", r"altium", r"kicad", r"eagle cad"),
    "SPICE simulation": (r"spice", r"ltspice", r"pspice", r"hspice"),
    "Soldering": (r"soldering", r"solder"),
    "Oscilloscopes and lab equipment": (r"oscilloscopes?", r"logic analyzers?", r"spectrum analyzers?"),
    "Analog circuit design": (r"analog (?:circuit |ic )?design", r"analog circuits?"),
    "Embedded firmware": (r"firmware", r"microcontrollers?", r"embedded (?:systems|software)"),
    "CAD (mechanical)": (r"solidworks", r"fusion 360", r"onshape"),
    "Linux": (r"linux",),
    "Git": (r"git",),
}
_COMPILED = {
    skill: [re.compile(rf"(?<![\w+#]){pattern}(?![\w+#])", re.I) for pattern in patterns]
    for skill, patterns in SKILLS.items()
}
_GRADE = re.compile(r"\b(?:grade|gpa|a|an)\s+$", re.I)
_NEGATION = re.compile(
    r"\b(?:no|not|without|never|don't|do not|doesn't|does not|isn't|is not)\b[^.;\n]{0,40}$", re.I
)
_NEGATED_AFTER = re.compile(
    r"^[^.;\n]{0,30}\b(?:not required|not needed|isn't required|is not required)\b", re.I
)
HYPOTHETICAL = (
    "If you developed a skill, these roles would still have the other blockers shown. "
    "Tracking a skill never changes your profile, ranking or résumé."
)
MIN_ROLES = 3
TOP = 3
FILE = "skills.json"


def skills_in(text: str) -> dict[str, dict[str, Any]]:
    """Skills a requirements text names, each with its strongest level and the line it came from."""
    found: dict[str, dict[str, Any]] = {}
    for line in requirements(text):
        body = line["text"]
        for skill, patterns in _COMPILED.items():
            for pattern in patterns:
                match = pattern.search(body)
                if not match:
                    continue
                before, after = body[: match.start()], body[match.end() :]
                if skill == "C" and _GRADE.search(before):
                    continue  # "a C or better" is a grade, not the language
                if _NEGATION.search(before) or _NEGATED_AFTER.search(after):
                    break  # negated wording stays unspecified
                level = "required" if line["mandatory"] else "preferred"
                current = found.get(skill)
                if current is None or (current["level"] == "preferred" and level == "required"):
                    found[skill] = {"level": level, "excerpt": body[:200]}
                break
    return found


def _mentions(text: str, already: set[str]) -> dict[str, str]:
    """Skills a description names outside the requirements, each with its sentence."""
    found: dict[str, str] = {}
    for sentence in re.split(r"(?<=[.!?])\s+|\n", text or ""):
        for skill, patterns in _COMPILED.items():
            if skill in already or skill in found:
                continue
            for pattern in patterns:
                match = pattern.search(sentence)
                if not match:
                    continue
                before, after = sentence[: match.start()], sentence[match.end() :]
                if (
                    (skill == "C" and _GRADE.search(before))
                    or _NEGATION.search(before)
                    or _NEGATED_AFTER.search(after)
                ):
                    break
                found[skill] = sentence.strip()[:200]
                break
    return found


def _names(skill: str, text: str) -> bool:
    if skill in _COMPILED:
        return any(pattern.search(text) for pattern in _COMPILED[skill])
    return skill.lower() in text.lower()


def _if_developed(
    skill: str, entry: dict[str, Any], by_id: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    """Roles that ask for a skill the student's records don't show, with everything else in the way.

    Hypothetical only: it says what would still stand between the student and each role, and
    it changes nothing about the student's profile, ranking or résumé.
    """
    rows = []
    for source in entry["sources"]:
        if source["level"] not in {"required", "preferred"}:
            continue
        fit = (by_id.get(source["role_id"]) or {}).get("fit") or {}
        items = fit.get("items") or []
        others = [
            item["requirement"]
            for item in items
            if item.get("status") == "missing-evidence"
            and item.get("mandatory")
            and not _names(skill, str(item.get("requirement") or ""))
        ]
        rows.append(
            {
                "role_id": source["role_id"],
                "title": source["title"],
                "level": source["level"],
                "blockers": list(fit.get("hard_conflicts") or []),
                "other_missing": others[:5],
                "other_missing_count": len(others),
                "unknown": list(fit.get("unknown") or [])[:5],
                "checked": bool(fit),
            }
        )
    return rows


def in_results(
    results: list[dict[str, Any]],
    profile_support: Any = None,
    extracted: dict[str, dict[str, dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Recurring skills across the distinct active roles of one search, with denominators.

    `extracted` holds what the AI read for a role (checked names, level and excerpt); a role
    without it uses the fixed list."""
    extracted = extracted or {}
    excluded = {"prospect": 0, "closed": 0, "stale": 0, "duplicate": 0, "no-requirements": 0}
    seen: set[str] = set()
    usable: list[tuple[dict[str, Any], dict[str, dict[str, Any]]]] = []
    roles = 0
    for result in results:
        if result.get("kind") != "role":
            excluded["prospect"] += 1
            continue
        roles += 1
        key = result.get("id") or ""
        url = normalize_url(result.get("official_url") or "") if result.get("official_url") else None
        if key in seen or (url and url in seen):
            excluded["duplicate"] += 1
            continue
        seen.add(key)
        if url:
            seen.add(url)
        if result.get("opening") == "closed":
            excluded["closed"] += 1
            continue
        if result.get("stale_since"):
            excluded["stale"] += 1
            continue
        text = result.get("requirements_text") or ""
        if not text.strip():
            excluded["no-requirements"] += 1
            continue
        usable.append((result, extracted[key] if key in extracted else skills_in(text)))
    counts: dict[str, dict[str, Any]] = {}
    by_id = {result["id"]: result for result, _found in usable}

    def entry_for(skill: str) -> dict[str, Any]:
        return counts.setdefault(
            skill,
            {"skill": skill, "roles": 0, "required": 0, "preferred": 0, "mentioned": 0, "sources": []},
        )

    for result, found in usable:
        description = ((result.get("evidence") or {}).get("work") or {}).get("value") or ""
        if description.strip() and description.strip() != (result.get("requirements_text") or "").strip():
            for skill, sentence in _mentions(description, set(found)).items():
                entry = entry_for(skill)
                entry["mentioned"] += 1
                entry["sources"].append(
                    {
                        "role_id": result["id"],
                        "title": result.get("title"),
                        "employer": result.get("employer"),
                        "url": result.get("official_url") or result.get("source_url"),
                        "observed_at": result.get("observed_at"),
                        "level": "mentioned",
                        "excerpt": sentence,
                    }
                )
        for skill, info in found.items():
            entry = entry_for(skill)
            entry["roles"] += 1
            entry[info["level"]] += 1
            entry["sources"].append(
                {
                    "role_id": result["id"],
                    "title": result.get("title"),
                    "employer": result.get("employer"),
                    "url": result.get("official_url") or result.get("source_url"),
                    "observed_at": result.get("observed_at"),
                    "level": info["level"],
                    "excerpt": info["excerpt"],
                }
            )
    ranked = sorted(counts.values(), key=lambda entry: (-entry["roles"], -entry["required"], entry["skill"]))
    recurring = [entry for entry in ranked if entry["roles"] >= 2]
    for entry in recurring:
        entry["profile_evidence"] = profile_support(entry["skill"]) if profile_support else None
        entry["evidence_status"] = "demonstrated" if entry["profile_evidence"] else "not-enough-evidence"
        entry["if_developed"] = (
            [] if entry["profile_evidence"] else _if_developed(entry["skill"], entry, by_id)
        )
    enough = len(usable) >= MIN_ROLES and bool(recurring)
    return {
        "roles": roles,
        "usable": len(usable),
        "read_by_ai": sum(1 for result, _found in usable if result.get("id") in extracted),
        "excluded": excluded,
        "skills": recurring[:TOP] if enough else [],
        "more": max(0, len(recurring) - TOP) if enough else 0,
        "note": None
        if enough
        else f"Only {len(usable)} of {roles} roles here state their requirements, too few to compare."
        if len(usable) < MIN_ROLES
        else "No skill appears in more than one of these roles.",
        "scope": "These roles from this search only.",
        "hypothetical_note": HYPOTHETICAL,
    }


def for_run(root: Path, run_id: str, round_index: int | None = None) -> dict[str, Any]:
    """The skills of a run's results, or of one earlier result of it (`round_index`)."""
    from .fit import _support, approved_projects
    from .skill_names import for_results

    run = finder.read_run(root, run_id)
    profile = _profile(root)
    projects = approved_projects(root)
    results = run.get("results") or []
    if round_index is not None:
        rounds = run.get("rounds") or []
        if not 0 <= round_index < len(rounds):
            raise WorkspaceStateError("That earlier result can't be found.")
        ids = rounds[round_index].get("result_ids")
        if ids is not None:
            by_id = {result["id"]: result for result in results}
            results = [by_id[identifier] for identifier in ids if identifier in by_id]
    return {
        "run_id": run_id,
        **in_results(
            results, lambda skill: _support(skill, profile, projects), extracted=for_results(root, results)
        ),
    }


def _profile(root: Path) -> dict[str, Any]:
    from .screening import load_profile, screening_profile_exists

    try:
        return load_profile(root) if screening_profile_exists(root) else {}
    except WorkspaceStateError:
        return {}


# ---------- skills to explore ----------


def _path(root: Path, *, create: bool = False) -> Path:
    return finder._file(root, FILE, create=create)


def tracked(root: Path) -> list[dict[str, Any]]:
    saved = read_json(_path(root), {"skills": {}}).get("skills") or {}
    return sorted(saved.values(), key=lambda item: item["added_at"])


def track(root: Path, skill: str, sources: list[dict[str, Any]]) -> dict[str, Any]:
    """Add a skill to explore, or add new source roles to one already tracked."""
    from .skill_names import key, known_names, stored

    if skill not in SKILLS and key(skill) not in known_names(stored(root)):
        raise WorkspaceStateError("Choose a skill from the results.")
    now = utc_now()
    with workspace_lock(root, "finder-skills"):
        path = _path(root, create=True)
        data = read_json(path, {"skills": {}})
        skills = data.setdefault("skills", {})
        item = skills.setdefault(skill, {"skill": skill, "added_at": now, "sources": []})
        known = {source["role_id"] for source in item["sources"]}
        for source in sources:
            role_id = source.get("role_id")
            if not isinstance(role_id, str) or role_id in known:
                continue
            if len(item["sources"]) >= 50:
                break
            item["sources"].append(
                {
                    key: str(source[key])[:300] if source.get(key) is not None else None
                    for key in ("role_id", "title", "employer", "url", "observed_at", "level")
                }
            )
            known.add(role_id)
        item["updated_at"] = now
        atomic_json(path, data)
    return item


def untrack(root: Path, skill: str) -> list[dict[str, Any]]:
    """Remove a skill from the list. The roles that motivated it are untouched."""
    with workspace_lock(root, "finder-skills"):
        path = _path(root, create=True)
        data = read_json(path, {"skills": {}})
        (data.setdefault("skills", {})).pop(skill, None)
        atomic_json(path, data)
    return tracked(root)
