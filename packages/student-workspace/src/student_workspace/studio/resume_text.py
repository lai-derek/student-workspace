"""Read a résumé's plain text into `importer.parse_resume`'s structure, without AI.

It follows headings (Education, Experience, Projects, Skills...), bullet markers and dates. It
only ever splits the text: nothing is reworded or filled in.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .importer import _kind


def _words(text: str) -> frozenset[str]:
    return frozenset(text.split())


SECTION_TITLES = {
    "education": "Education",
    "experience": "Experience",
    "project": "Projects",
    "leadership": "Leadership",
    "other": "Other",
}
_KEYWORDS = _words(
    "education experience employment work project projects skill skills leadership activities "
    "involvement awards honors certifications certificates publications coursework summary objective "
    "profile interests volunteer volunteering extracurriculars extracurricular research"
)
_MODIFIERS = _words(
    "work professional relevant research technical personal selected academic additional other "
    "engineering leadership and volunteer community campus key core computer history highlights "
    "course teaching industry software design team career of"
)
_PROSE = frozenset({"summary", "objective", "profile", "interests"})  # sentences, not entries
_LISTS = frozenset({"awards", "honors", "certifications", "certificates", "publications", "coursework"})
_MAX = {"sections": 12, "entries": 60, "bullets": 150, "skills": 12, "contact": 8}

# PDFs often give a bullet as a private-use character or the replacement character.
_MARKER = re.compile(r"^\s*(?:[•‣◦▪●○■◆⋄➢➤✓\ue000-\uf8ff\ufffd]|[-–*·o](?=\s))\s*")
_MONTH = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|"
    r"Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\b\.?"
)
_PART = rf"(?:{_MONTH}|Spring|Summer|Fall|Autumn|Winter)"
_YEAR = r"(?:19|20)\d\d"
_POINT = rf"(?:(?:{_PART}\s+|\d{{1,2}}/)?{_YEAR}|Present|Current|Now)"
_TO = r"\s*(?:-|–|—|\bto\b)\s*"
_DATES = re.compile(
    rf"(?<![\w/])(?:(?:Expected|Anticipated)(?:\s+Graduation)?:?\s+)?"
    rf"(?:{_PART}{_TO}(?={_PART}\s+{_YEAR}))?{_POINT}(?:{_TO}{_POINT})?"
    # Only at the end of a line or of a part of it: "2048 Game" is a name, not a date.
    rf"(?=\s*\)?\s*(?:$|[|\t•·,;]|\s{{2}}|\s[–—]\s))",
    re.IGNORECASE,
)
_SPLIT = re.compile(r"\s*[|•·]\s*|\t+|\s{2,}|\s+[–—]\s+|\s+-\s+")
_PLACE = re.compile(r"(?:[A-Z][A-Za-z.' -]+,\s*(?:[A-Z]{2}|[A-Z][a-z]+(?: [A-Z][a-z]+)?)|Remote|Hybrid)$")
# "Acme Robotics Austin, TX": a place after a name, when the file's spacing didn't separate them.
_TRAILING_PLACE = re.compile(r"^(.+)\s+([A-Z][a-z]+(?: [A-Z][a-z]+)?,\s*[A-Z]{2})$")
_CITY_LEAD = _words(
    "Los San Santa New Las Fort Palo Mountain Salt Saint St El North South East West Long Baton Ann"
)
_NOTE = re.compile(r"^(?:(?:Relevant )?Coursework|GPA|Minor|Honors|Thesis|[A-Z][A-Za-z ]{2,30}:)", re.I)
_LINK = re.compile(r"\[([^\]]*)\]\(((?:https?://|mailto:)[^)\s]+)\)")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_HTTP = re.compile(r"https?://[^\s|<>()]+")
_DOMAIN = re.compile(r"(?:[\w-]+\.)+(?:com|org|net|io|dev|edu|me|app|ai|co)(?:/[^\s|]*)?", re.I)
_PHONE = re.compile(r"(?<!\w)\+?[\d()][\d() .-]{7,}\d(?!\w)")
# Details that don't belong in a résumé record at all.
_PRIVATE = re.compile(
    r"^\W*(?:date of birth|birth ?date|dob|passport|driver'?s licen[sc]e|social security|ssn|"
    r"national id|visa number|a-number|marital status|disability|medical|criminal)\b[^:]{0,20}:",
    re.I,
)


@dataclass
class Parsed:
    parsed: dict[str, Any]  # name, contact, sections, skills
    body: str  # everything but the name and contact lines, which is all an AI needs
    notes: list[str] = field(default_factory=list)
    header_notes: list[str] = field(default_factory=list)  # about the name and contact lines only


def strip_marker(line: str) -> str:
    return _MARKER.sub("", line).strip()


def _plain(line: str) -> str:
    """A heading or header line without Markdown's marks."""
    line = re.sub(r"^\s*#{1,6}\s+", "", line)
    line = re.sub(r"\*\*|__|`|^\*(?=\S)|(?<=\S)\*$", "", line)
    return line.strip()


def heading(line: str) -> str | None:
    """The section title this line is, or None."""
    markdown = re.match(r"\s*##\s+(.+)", line)
    if markdown:
        return _plain(markdown[1]).rstrip(":").strip()[:80] or None
    title = _plain(line).rstrip(":").strip()
    if not title or len(title) > 45 or _MARKER.match(line):
        return None
    words = re.findall(r"[A-Za-z]+", title.casefold())
    if (
        not words
        or re.sub(r"[A-Za-z\s&/,-]", "", title)
        or not _KEYWORDS.intersection(words)
        or not set(words) <= _KEYWORDS | _MODIFIERS
    ):
        return None
    return title


def _clean(value: str) -> str:
    value = "".join(ch for ch in value if ch >= " " or ch in "\t")
    return " ".join(value.split())


# ---------- the name and contact lines ----------


def _contact(piece: str) -> dict[str, Any] | None:
    """One contact item, or None when the piece isn't contact information."""
    link = _LINK.fullmatch(piece)
    if link:
        return {"text": link[1] or link[2], "url": link[2]}
    url: str | None = None
    if email := _EMAIL.search(piece):
        url = f"mailto:{email[0]}"
    elif found := _HTTP.search(piece):
        url = found[0]
    elif found := _DOMAIN.search(piece):
        url = f"https://{found[0]}"
    elif not (
        _PHONE.search(piece)
        or _PLACE.search(piece)
        or re.fullmatch(r"(?i)linkedin|github|portfolio|website", piece)
    ):
        return None
    return {"text": piece, "url": url}


def _header(lines: list[str], links: list[str]) -> tuple[str, list[dict[str, Any]], list[str], list[str]]:
    """The name and contact items above the first section, and the lines there that are neither."""
    name = ""
    contact: list[dict[str, Any]] = []
    notes: list[str] = []
    other: list[str] = []
    for line in lines:
        pieces = [
            p.strip() for p in re.split(r"\s*[|•·◇◆⋄]\s*|\t+|\s{2,}|\s[–—]\s", _plain(line)) if p.strip()
        ]
        used = False
        for piece in pieces:
            # A long piece is a sentence, even when it mentions an address.
            item = _contact(piece) if len(piece) <= 100 else None
            if _PRIVATE.match(piece):
                notes.append("Left out private details such as a date of birth.")
                used = True
            elif not name and item is None and len(piece) <= 60:
                name, used = _clean(piece), True
            elif item:
                used = True
                if len(contact) < _MAX["contact"]:
                    contact.append(item)
        if not used:
            other.append(line)
    for item in contact:
        word = item["text"].casefold()
        if word in {"linkedin", "github"}:
            item["url"] = next((u for u in links if f"{word}.com" in u.casefold()), item["url"])
        elif word in {"portfolio", "website"}:
            others = [u for u in links if u.startswith("http") and not re.search(r"linkedin|github\.com", u)]
            item["url"] = others[0] if others else item["url"]
        else:
            tail = word.removeprefix("https://").removeprefix("www.").rstrip("/")
            item["url"] = next((u for u in links if u.casefold().rstrip("/").endswith(tail)), item["url"])
        if item["url"] and (len(item["url"]) > 500 or any(ch.isspace() for ch in item["url"])):
            item["url"] = None
    return name, contact, notes, other


# ---------- entries ----------


@dataclass
class _Block:
    header: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    bullets: list[str] = field(default_factory=list)
    dated: bool = False


def _blocks(lines: list[str], wrapped: bool) -> list[_Block]:
    """A section's lines grouped into entries: heading lines, then bullets."""
    blocks: list[_Block] = []
    block: _Block | None = None
    last = ""  # the last physical bullet line, while lines can still continue it
    waiting = False  # a bullet mark on a line of its own
    for line in lines:
        marker = _MARKER.match(line)
        text = line[marker.end() :].strip() if marker else line.strip()
        if marker and not text:
            waiting = True
            continue
        if marker or waiting:
            block = block or _new(blocks)
            block.bullets.append(text)
            last, waiting = text, False
            continue
        dated = bool(_DATES.search(_plain(line)))
        if block and last and not dated and " | " not in text and not line.lstrip().startswith("#"):
            # A wrapped line: it starts mid-sentence, or the line above was full and unfinished.
            unfinished = wrapped and len(last) >= 60 and not last.rstrip().endswith((".", "!", "?"))
            if text[0].islower() or text[0] in "(&%" or unfinished:
                joiner = "" if block.bullets[-1].endswith("-") else " "
                block.bullets[-1] += joiner + text
                last = text
                continue
        last = ""
        note = bool(_NOTE.match(_plain(line)))
        if block is None or block.bullets or (dated and block.dated) or (len(block.header) >= 2 and not note):
            block = _new(blocks)
        if block.header and (note or len(block.header) >= 2):
            block.notes.append(line)
        else:
            block.header.append(line)
            block.dated = block.dated or dated
    return blocks


def _new(blocks: list[_Block]) -> _Block:
    blocks.append(_Block())
    return blocks[-1]


def _trailing_place(text: str) -> tuple[str, str] | None:
    found = _TRAILING_PLACE.match(text)
    if found is None:
        return None
    head, place = found[1], found[2]
    lead = head.rsplit(" ", 1)[-1].rstrip(".")
    if " " in head and lead in _CITY_LEAD and " " not in place.partition(",")[0]:
        head, place = head.rsplit(" ", 1)[0], f"{lead} {place}"
    return head, place


def _fields(block: _Block, kind: str) -> dict[str, Any]:
    entry: dict[str, Any] = dict.fromkeys(("title", "subtitle", "location", "dates", "tech", "details"), "")
    entry["url"] = None
    extra: list[str] = []
    for number, raw in enumerate(block.header):
        line = _plain(raw)
        link = _LINK.search(line)
        if link:
            entry["url"] = entry["url"] or link[2]
            line = _LINK.sub(r"\1", line)
        dates = list(_DATES.finditer(line))
        if dates and not entry["dates"]:
            found = dates[-1]
            entry["dates"] = found[0].strip()
            line = line[: found.start()] + "\t" + line[found.end() :]
        parts = [p for part in _SPLIT.split(line) if (p := part.strip(" ,;()"))]
        if len(parts) == 1 and (split := _trailing_place(parts[0])):
            parts = list(split)
        # A project's first line is its name and tools ("Notes | Python, Whisper"), not a place.
        names_tools = kind == "project" and number == 0
        if len(parts) > 1 and _PLACE.fullmatch(parts[-1]) and not entry["location"] and not names_tools:
            entry["location"] = parts.pop()
        for part in parts:
            if number == 0 and not entry["title"]:
                entry["title"] = part
            elif number > 0 and not entry["location"] and _PLACE.fullmatch(part) and entry["subtitle"]:
                entry["location"] = part
            elif kind == "project" and number == 0:
                entry["tech"] = " | ".join(filter(None, [entry["tech"], part]))
            elif not entry["subtitle"]:
                entry["subtitle"] = part
            else:
                extra.append(part)
    entry["details"] = " | ".join(extra)
    entry["note"] = "; ".join(_plain(n) for n in block.notes)
    return {key: (_clean(value) if isinstance(value, str) else value) for key, value in entry.items()}


def _entries(lines: list[str], title: str, wrapped: bool) -> list[dict[str, Any]]:
    kind = _kind(title)
    blocks = _blocks(lines, wrapped)
    words = set(re.findall(r"[a-z]+", title.casefold()))
    if words & _LISTS or all(not b.header for b in blocks):
        # Awards and the like, or a section of only bullets: one entry per line.
        items = [line for b in blocks for line in (*b.header, *b.notes, *b.bullets)]
        blocks = [_Block(header=[line]) for line in items]
    entries = []
    for block in blocks:
        entry = _fields(block, kind)
        if not entry["title"] or any(len(v) > 300 for v in entry.values() if isinstance(v, str)):
            continue  # reported with the other lines that weren't placed
        entry["bullets"] = [b for b in map(_clean, block.bullets) if 0 < len(b) <= 2000]
        entries.append(entry)
    return entries


def _skills(lines: list[str]) -> list[dict[str, str]]:
    skills: list[dict[str, str]] = []
    labelled = False
    for line in lines:
        text = _plain(strip_marker(line))
        label, colon, value = text.partition(":")
        if colon and 0 < len(label) <= 80 and value.strip():
            skills.append({"label": _clean(label), "value": _clean(value)})
            labelled = True
        elif text:
            if skills and (labelled and not _MARKER.match(line) or skills[-1]["label"] == "Skills"):
                separator = " " if skills[-1]["value"].endswith(",") else ", "
                skills[-1]["value"] += separator + _clean(text)
            else:
                skills.append({"label": "Skills", "value": _clean(text)})
                labelled = False
    return [s for s in skills if len(s["value"]) <= 2000]


def parse(text: str, links: list[str], *, wrapped: bool = True) -> Parsed:
    """`wrapped` says long lines may have been broken, as in a PDF or pasted text."""
    lines = [line.rstrip() for line in text.splitlines() if line.strip()]
    if not lines:
        return Parsed({"name": "", "contact": [], "sections": [], "skills": []}, "")
    start = next((i for i, line in enumerate(lines) if i and heading(line)), None)
    notes: list[str] = []
    if start is None:
        notes.append("No section headings were found, so everything is under Experience.")
        start = 1
        while (
            start < min(len(lines), 6)
            and not _MARKER.match(lines[start])
            and _contact(_plain(lines[start]).split("|")[0].strip())
        ):
            start += 1
        rest = ["## Experience", *lines[start:]]
    else:
        rest = lines[start:]
    name, contact, header_notes, other = _header(lines[:start], links)
    if not name:
        name = _clean(_plain(lines[0]))[:120]
        header_notes.append("No name line was found; check the header.")

    grouped: list[tuple[str, list[str]]] = []
    for line in rest:
        title = heading(line)
        if title:
            grouped.append((title, []))
        elif _PRIVATE.match(line):
            header_notes.append("Left out private details such as a date of birth.")
        else:
            grouped[-1][1].append(line)

    sections: list[dict[str, Any]] = []
    skills: list[dict[str, str]] = []
    count = bullets = 0
    for title, body in grouped:
        words = set(re.findall(r"[a-z]+", title.casefold()))
        if words & {"skill", "skills"}:
            skills += _skills(body)
            continue
        if words & _PROSE:
            continue
        entries = _entries(body, title, wrapped)[: max(_MAX["entries"] - count, 0)]
        for entry in entries:
            entry["bullets"] = entry["bullets"][: max(_MAX["bullets"] - bullets, 0)]
            bullets += len(entry["bullets"])
        count += len(entries)
        if entries and len(sections) < _MAX["sections"]:
            sections.append({"title": title, "kind": _kind(title), "entries": entries})
    header_notes = list(dict.fromkeys(header_notes))
    parsed = {"name": name, "contact": contact, "sections": sections, "skills": skills[: _MAX["skills"]]}
    # Text under an unrecognised heading above the first known one still reaches the AI.
    everything = "\n".join(line for line in (*other, *lines[start:]) if not _PRIVATE.match(line))
    return Parsed(parsed, everything, notes + header_notes, header_notes)
