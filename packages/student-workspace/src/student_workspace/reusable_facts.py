"""Common facts a student enters once and reuses across applications (F2).

These are ordinary, reusable answers: given and family names, current city and country, and
the student's LinkedIn, GitHub and portfolio links. They are not the protected personal details
(``personal_details.py`` keeps those sealed to the Windows account) and not the opportunity
screening profile (Opportunity Discovery keeps that). Those boundaries stay as they are.

Rules:

- A fact comes from the student (``"student"``), the public links in the workspace profile
  (``"profile_links"``) or the contact line of their latest résumé (``"resume"``), in that order.
  Only the student's own entries are stored. One they clear stays empty.
- A name of more than two words is never split into given and family names; preferred
  destinations are never read as the current location.
- Every change keeps the previous value in ``history`` with its source, so Undo can restore it.
  Undo only restores while the fact still holds the value that save wrote, so later edits stay.
- School, degree and major are the student's current ones, in the words forms accepted before.
- Role-specific answers (dates, referrals, relocation, attestations) never become facts.
  Only the application keeps them.

Stored privately in ``.student-workspace/student-workspace/reusable-facts.json``.
"""

from __future__ import annotations

import re
import secrets
from pathlib import Path
from typing import Any, Literal

from .state import (
    WorkspaceStateError,
    atomic_json,
    read_json,
    require_workspace,
    state_path,
    typed_url,
    utc_now,
    valid_url,
    workspace_lock,
)

FILE = "reusable-facts.json"
LOCK = "reusable-facts"
HISTORY_LIMIT = 20

Scope = Literal["profile", "application"]

FACTS: dict[str, str] = {
    "given_name": "Given name",
    "family_name": "Family name",
    "current_city": "Current city",
    "current_country": "Current country",
    "linkedin": "LinkedIn",
    "github": "GitHub",
    "portfolio": "Portfolio",
    "school": "School",
    "degree": "Degree",
    "major": "Major",
}
URL_FACTS = {"linkedin", "github", "portfolio"}

# Equivalent question labels, matched locally. A label that also mentions a preference, a
# destination or another person is never a reusable fact.
_EXCLUDE = re.compile(
    r"\b(?:prefer\w*|desired|willing|relocat\w*|destination|target|would you|interested|"
    r"emergency|reference|referr\w*|parent|guardian|spouse|manager|recruiter|employer|school|"
    r"university|college|company|hiring|previous|former|birth|nationality|citizen\w*|"
    r"phonetic|pronunciation)\b",
    re.I,
)
_LABELS: list[tuple[str, re.Pattern[str]]] = [
    ("given_name", re.compile(r"^(?:legal\s+)?(?:first|given|fore)\s*name$", re.I)),
    ("family_name", re.compile(r"^(?:legal\s+)?(?:last|family|sur)\s*name$|^surname$", re.I)),
    (
        "current_city",
        re.compile(
            r"^(?:(?:current\s+)?(?:location\s+)?city(?:\s+of\s+residence)?|(?:current\s+)?(?:town|location))$",
            re.I,
        ),
    ),
    (
        "current_country",
        re.compile(r"^(?:current\s+)?country(?:\s+of\s+residence)?$|^country\s*/\s*region$", re.I),
    ),
    ("linkedin", re.compile(r"^linked\s*in(?:\s+(?:profile|url|link))?(?:\s+url)?$", re.I)),
    ("github", re.compile(r"^git\s*hub(?:\s+(?:profile|url|link|username))?(?:\s+url)?$", re.I)),
    (
        "portfolio",
        re.compile(r"^(?:portfolio|personal\s+(?:website|site)|website)(?:\s+(?:url|link))?$", re.I),
    ),
]
# These name a school or company word on purpose, so they're matched before `_EXCLUDE`.
_EDUCATION: list[tuple[str, re.Pattern[str]]] = [
    ("school", re.compile(r"^(?:current\s+)?(?:school|university|college)(?:\s+name)?$", re.I)),
    ("degree", re.compile(r"^degree(?:\s+type)?$", re.I)),
    ("major", re.compile(r"^(?:discipline|major|field\s+of\s+study)$", re.I)),
]
# Questions answered from more than one fact. They are filled, never saved as facts themselves.
_COMBINED: list[tuple[str, re.Pattern[str]]] = [
    (
        "full_name",
        re.compile(
            r"^(?:your\s+)?(?:full\s+|legal\s+|full\s+legal\s+|legal\s+full\s+|first\s+(?:and|&)\s+last\s+)?name$",
            re.I,
        ),
    ),
    (
        "portfolio_or_github",
        re.compile(
            r"^(?:portfolio|website)\s*(?:/|or|,)\s*git\s*hub(?:\s+(?:link|url|profile))?$"
            r"|^git\s*hub\s*(?:/|or|,)\s*(?:portfolio|website)(?:\s+(?:link|url))?$",
            re.I,
        ),
    ),
]
_NOISE = re.compile(r"[*:?()\[\]]|\brequired\b|\boptional\b", re.I)


def _path(root: Path) -> Path:
    return state_path(root, "student-workspace", FILE)


def _read(root: Path) -> dict[str, Any]:
    document = read_json(_path(root), {"schema_version": 1, "facts": {}})
    facts = document.get("facts")
    if not isinstance(facts, dict):
        document["facts"] = {}
    return document


def normalize_label(label: str) -> str:
    return re.sub(r"\s+", " ", _NOISE.sub(" ", label or "")).strip()


def match_label(label: str, kind: str = "text") -> str | None:
    """The reusable fact a question asks for, or None. Only plain, unambiguous labels match."""
    text = normalize_label(label)
    if not text or len(text) > 60 or kind in {"file", "checkbox", "date", "textarea_long"}:
        return None
    for key, pattern in _EDUCATION:
        if pattern.fullmatch(text):
            return key
    if _EXCLUDE.search(text):
        return None
    for key, pattern in [*_LABELS, *_COMBINED]:
        if pattern.fullmatch(text):
            return key
    return None


def match_option(value: str, options: list[dict[str, Any]]) -> str | None:
    """The one supported choice equal to a fact (case- and space-insensitive), or None."""
    wanted = re.sub(r"\s+", " ", value).strip().casefold()
    found = [
        str(item.get("label") or item.get("value"))
        for item in options
        if not item.get("disabled")
        and wanted
        in {
            re.sub(r"\s+", " ", str(item.get("label") or "")).strip().casefold(),
            re.sub(r"\s+", " ", str(item.get("value") or "")).strip().casefold(),
        }
    ]
    return found[0] if len(found) == 1 else None


def _clean(key: str, value: str) -> str:
    if key not in FACTS:
        raise WorkspaceStateError("That detail can't be saved to Profile.")
    value = re.sub(r"\s+", " ", value or "").strip()
    if key in URL_FACTS:
        value = typed_url(value)
    if not value or len(value) > 300:
        raise WorkspaceStateError(f"Enter a {FACTS[key].lower()} under 300 characters.")
    if key in URL_FACTS and not valid_url(value):
        raise WorkspaceStateError(f"Enter the full {FACTS[key]} address, starting with https://.")
    return value


def _profile_links(root: Path) -> dict[str, str]:
    from .scout import public_links

    return {key: value for key, value in public_links(root).items() if key in URL_FACTS}


def _resume_header(root: Path) -> dict[str, Any]:
    """The name and contact line of the student's latest résumé."""
    from .studio.db import DB_RELATIVE
    from .studio.store import Studio

    if not (root / DB_RELATIVE).is_file():
        return {}
    with Studio(root) as studio:
        for resume in studio.resumes():
            for version in resume["versions"][:1] if not resume["archived"] else []:
                header = studio.version(version["id"])["header"]
                if header.get("name") and header.get("contact"):
                    return header
    return {}


def _resume_facts(root: Path) -> dict[str, str]:
    """What the résumé's contact line says. The AI is never shown it, so it can't answer these."""
    header = _resume_header(root)
    found: dict[str, str] = {}
    name = " ".join(str(header.get("name") or "").split())
    if name:
        found["full_name"] = name
    if len(name.split()) == 2:
        found["given_name"], found["family_name"] = name.split()
    for item in header.get("contact") or []:
        text, url = str(item.get("text") or "").strip(), str(item.get("url") or "")
        if place := re.fullmatch(r"([^\d@,/]{2,60}), ?(?:[A-Z]{2}|[A-Z][a-z][A-Za-z ]+)(?: \d{5})?", text):
            found.setdefault("current_city", place[1])
        elif re.match(r"https?://(?:[\w-]+\.)?linkedin\.com/", url):
            found.setdefault("linkedin", url)
        elif re.match(r"https?://(?:www\.)?github\.com/", url):
            found.setdefault("github", url)
        elif valid_url(url):
            found.setdefault("portfolio", url)
    return found


def _derived(root: Path) -> dict[str, tuple[str, str]]:
    """Facts the student hasn't entered but the workspace states, each with where it's from."""
    resume = {key: (value, "resume") for key, value in _resume_facts(root).items()}
    return resume | {key: (value, "profile_links") for key, value in _profile_links(root).items()}


def view(root: Path) -> dict[str, Any]:
    """Each fact with its value, source and whether it can be undone."""
    root, _ = require_workspace(root)
    stored = _read(root)["facts"]
    derived = _derived(root)
    rows = []
    for key, label in FACTS.items():
        item = stored.get(key) if isinstance(stored.get(key), dict) else None
        if item and item.get("value"):
            rows.append(
                {
                    "key": key,
                    "label": label,
                    "value": item["value"],
                    "source": item.get("source", "student"),
                    "updated_at": item.get("updated_at"),
                    "history": item.get("history", [])[-5:],
                }
            )
        elif key in derived and item is None:
            rows.append({"key": key, "label": label, "value": derived[key][0], "source": derived[key][1]})
        else:
            rows.append({"key": key, "label": label, "value": "", "source": None})
    return {"facts": rows}


def lookup(root: Path) -> dict[str, str]:
    """Fact values for filling answers: the saved facts, then the profile's links and the résumé."""
    facts = {row["key"]: row["value"] for row in view(root)["facts"] if row["value"]}
    if facts.get("given_name") and facts.get("family_name"):
        given, family = facts["given_name"], facts["family_name"]
        # Some people keep their whole name in the first field.
        if given.casefold().endswith(" " + family.casefold()):
            given = facts["given_name"] = given[: -len(family)].strip()
        facts["full_name"] = f"{given} {family}"
    elif name := _derived(root).get("full_name"):
        facts["full_name"] = name[0]
    if link := facts.get("portfolio") or facts.get("github"):
        facts["portfolio_or_github"] = link
    return facts


def _set(root: Path, key: str, value: str, *, application_id: str | None = None) -> dict[str, Any]:
    """Write one fact under the lock. Returns {changed, previous, token}."""
    document = _read(root)
    facts = document["facts"]
    current = facts.get(key) if isinstance(facts.get(key), dict) else {}
    if current.get("value") == value:
        return {"changed": False, "previous": value, "token": None}
    token = "fact_" + secrets.token_hex(6)
    history = list(current.get("history", []))
    if current.get("value"):
        history.append(
            {"value": current["value"], "source": current.get("source"), "at": current.get("updated_at")}
        )
    facts[key] = {
        "value": value,
        "source": "student",
        "updated_at": utc_now(),
        "token": token,
        "application_id": application_id,
        "history": history[-HISTORY_LIMIT:],
    }
    atomic_json(_path(root), document)
    return {"changed": True, "previous": current.get("value"), "token": token}


def correct(root: Path, key: str, value: str) -> dict[str, Any]:
    """The student's explicit edit or correction in Profile, empty to clear it. It outranks imports."""
    root, _ = require_workspace(root)
    if key not in FACTS:
        raise WorkspaceStateError("Choose a supported detail.")
    value = _clean(key, value) if value.strip() else ""
    with workspace_lock(root, LOCK):
        result = _set(root, key, value)
    return {**view(root), "result": result}


def remember(
    root: Path,
    key: str,
    value: str,
    *,
    application_id: str,
    scope: Scope = "profile",
    replace: bool = False,
) -> dict[str, Any]:
    """After the student enters a reusable answer in an application.

    ``scope="application"`` keeps it in that application only (nothing changes here). With
    ``scope="profile"`` a new fact is saved; a different saved value is a conflict the student
    settles (``replace=True`` updates Profile). The reply says what happened so the page can
    show "Saved to Profile" with Undo, or the conflict question.
    """
    root, _ = require_workspace(root)
    value = _clean(key, value)
    if scope == "application":
        return {"status": "kept_local", "key": key}
    with workspace_lock(root, LOCK):
        current = _read(root)["facts"].get(key) or {}
        saved = current.get("value") if isinstance(current, dict) else None
        if not saved:
            saved = _derived(root).get(key, (None,))[0]
        if saved and saved != value and not replace:
            return {"status": "conflict", "key": key, "profile_value": saved, "application_value": value}
        result = _set(root, key, value, application_id=application_id)
    if not result["changed"]:
        return {"status": "unchanged", "key": key}
    return {"status": "saved", "key": key, "undo": result["token"], "previous": result["previous"]}


def undo(root: Path, key: str, token: str) -> dict[str, Any]:
    """Restore the value before the save `token` made, if that save is still the latest."""
    root, _ = require_workspace(root)
    with workspace_lock(root, LOCK):
        document = _read(root)
        current = document["facts"].get(key)
        if not isinstance(current, dict) or current.get("token") != token:
            raise WorkspaceStateError("This detail changed again in Profile since, so it wasn't undone.")
        history = list(current.get("history", []))
        if history:
            earlier = history.pop()
            document["facts"][key] = {
                "value": earlier["value"],
                "source": earlier.get("source") or "student",
                "updated_at": utc_now(),
                "token": None,
                "history": history,
            }
        else:
            del document["facts"][key]
        atomic_json(_path(root), document)
    return view(root)


def prefill(package: dict[str, Any], facts: dict[str, str]) -> list[str]:
    """Fill unanswered questions that plainly ask for a fact. Returns the filled field IDs.

    A field with an answer, a protected detail, an attestation or a student-only control is left
    alone. Choice questions are filled only when exactly one supported option equals the fact.
    """
    answers = package.setdefault("answers", {})
    filled: list[str] = []
    marks = package.setdefault("reusable", {})
    for field in package.get("fields", []):
        if (
            field.get("private")
            or field.get("attestation")
            or field.get("agreement")
            or field.get("student_only")
            or field.get("disabled")
            or field.get("hidden")
        ):
            continue
        key = match_label(str(field.get("label", "")), str(field.get("kind", "text")))
        if key is None or key not in facts:
            continue
        current = (answers.get(field["id"]) or "").strip()
        # Earlier versions put a whole name saved as the given name into First name; correct that.
        whole = key == "given_name" and current.casefold() == facts.get("full_name", "").casefold()
        if current and not whole:
            continue
        value = facts[key]
        if field.get("options"):
            choice = match_option(value, field["options"])
            if choice is None:
                continue
            value = choice
        answers[field["id"]] = value
        marks[field["id"]] = key
        filled.append(field["id"])
    return filled
