"""What the résumé assistant can change besides a bullet's wording: everything the editor can.

Two kinds of action, so a new one needs no undo code of its own:

* a **setting** has a value that can be read and written (an entry's fields, a section's title, the
  skills, the layout, the header, an item's place). It's applied while its value is still `after`,
  and undoing it writes `before` back;
* a **creation** makes a library entry or bullet from what the student said and puts it in the
  version. Undoing it takes it out, and deletes it from the library if nothing else uses it.

The model never sees a private value. Those the student types are read here, on this computer
(`stated`), written where the assistant pointed, and saved to Personal details or Profile.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from .. import personal_details, reusable_facts
from ..agent.privacy import _EMAIL, _PHONE
from ..state import WorkspaceStateError
from .store import ENTRY_KINDS, TEMPLATES, Studio, StudioError, _header, _skills, _text

EDITABLE = ("title", "subtitle", "location", "dates", "tech", "details", "url")
SETTING_OPS = {"edit_entry", "rename_section", "set_skills", "set_layout", "set_contact", "set_gpa", "move"}
CREATE_OPS = {"new_entry", "new_bullet"}
CONTACTS = {
    "email": "email",
    "phone": "phone",
    "linkedin": "LinkedIn",
    "github": "GitHub",
    "portfolio": "website",
    "city": "city",
}
_LINK_HOST = {"linkedin": "linkedin.com", "github": "github.com"}
_NUMBER = r"[0-5](?:\.\d+)?"
_GPA_STATED = re.compile(
    rf"(?i)\bgpa\b[^\d\r\n]{{0,24}}(?:{_NUMBER}[ \t]*(?:to|->|→)[ \t]*)?(?<![\d.])({_NUMBER})(?![\d.]*\d)"
    rf"|(?<![\d.])({_NUMBER})(?:[ \t]*/[ \t]*{_NUMBER})?[ \t]+(?:[a-z-]+[ \t]+){{0,2}}gpa\b"
)
_GPA_WRITTEN = re.compile(
    rf"(?i)(?<![\d.])(?P<before>{_NUMBER})(?=(?:[ \t]*/[ \t]*{_NUMBER})?[ \t]+(?:[a-z-]+[ \t]+){{0,2}}gpa\b)"
    rf"|(?<=gpa)(?P<label>[ \t]*[:=]?[ \t]*)(?P<after>{_NUMBER})(?![\d])"
)


def stated(messages: Iterable[str]) -> dict[str, str]:
    """Private values the student typed in this conversation, the latest of each."""
    found: dict[str, str] = {}
    for message in messages:
        for match in _GPA_STATED.finditer(message):
            found["gpa"] = match[1] or match[2]
        for key, pattern in (("email", _EMAIL), ("phone", _PHONE)):
            for match in pattern.finditer(message):
                found[key] = match.group().strip()
    return found


def saved(root: Path) -> dict[str, str]:
    """The GPA, email and phone the student saved and allows in applications."""
    details = personal_details.load(root)
    if details.unreadable:
        return {}
    return {key: value for key, value in details.authorized().items() if key in {"gpa", "email", "phone"}}


def remember(root: Path, key: str, value: str) -> str:
    """Save a detail the student stated, so every later form uses it. Returns what was done."""
    if key in {"gpa", "email", "phone"}:
        label = personal_details.FIELDS[key].label
        current = personal_details.load(root)
        item = current.values.get(key)
        if item and item["value"] == value:
            return ""
        personal_details.save(
            root,
            key,
            {
                "revision": current.revision,
                "value": value,
                "may_include": item["may_include"] if item else True,
            },
        )
        return f"Your new {label if key == 'gpa' else label.lower()} is saved in Personal details."
    fact = "current_city" if key == "city" else key
    result = reusable_facts.correct(root, fact, value)["result"]
    return f"Your {CONTACTS[key]} is saved in Profile." if result["changed"] else ""


def with_gpa(entry: dict[str, Any], value: str) -> dict[str, str]:
    """The education entry's field that holds the GPA with the new one, or the GPA added to its details."""
    for field in ("location", "details", "subtitle", "dates", "title"):
        text = str(entry.get(field) or "")
        changed, count = _GPA_WRITTEN.subn(
            lambda match: value if match["before"] else f"{match['label'] or ''}{value}", text, count=1
        )
        if count:
            return {field: changed}
    details = str(entry.get("details") or "")
    return {"details": f"{details} | GPA: {value}" if details else f"GPA: {value}"}


def with_contact(header: dict[str, Any], key: str, value: str) -> dict[str, Any]:
    """The header with this contact replaced, or added at the end."""

    def is_it(item: dict[str, Any]) -> bool:
        text, url = item["text"], item.get("url") or ""
        if key == "email":
            return bool(_EMAIL.search(text)) or url.startswith("mailto:")
        if key == "phone":
            return bool(_PHONE.search(text))
        if key in _LINK_HOST:
            return _LINK_HOST[key] in f"{text} {url}".lower()
        if key == "city":
            return not url and not _EMAIL.search(text) and not _PHONE.search(text)
        return bool(url) and not url.startswith("mailto:") and not any(h in url for h in _LINK_HOST.values())

    item: dict[str, str | None]
    if key == "email":
        item = {"text": value, "url": f"mailto:{value}"}
    elif key in {"phone", "city"}:
        item = {"text": value, "url": None}
    else:
        item = {"text": re.sub(r"^https?://(?:www\.)?", "", value).rstrip("/"), "url": value}
    contact = list(header.get("contact") or [])
    place = next((index for index, row in enumerate(contact) if is_it(row)), None)
    if place is None:
        contact.append(item)
    else:
        contact[place] = item
    return _header({"name": header.get("name"), "contact": contact})


# ---------- settings: read and write one value ----------


def _find(version: dict[str, Any], kind: str, target: str) -> tuple[list[dict[str, Any]], int] | None:
    """The item's siblings and its place among them."""
    groups = [version["sections"]] if kind == "section" else []
    for section in version["sections"]:
        if kind == "entry":
            groups.append(section["entries"])
        elif kind == "bullet":
            groups += [entry["bullets"] for entry in section["entries"]]
    for group in groups:
        for index, item in enumerate(group):
            if item["id"] == target:
                return group, index
    return None


def read(studio: Studio, version_id: str, change: dict[str, Any]) -> Any:
    """The setting's value now, in the shape of `after`; None when its target is gone."""
    version, op, target = studio.version(version_id), change["op"], change["target"]
    if op == "set_skills":
        return version["skills"]
    if op == "set_layout":
        now = {"template": version["template"], **version["settings"]}
        return {key: now[key] for key in change["after"]}
    if op == "set_contact":
        return version["header"]
    found = _find(version, change["kind"], target)
    if found is None:
        return None
    siblings, index = found
    if op == "move":
        return [item["id"] for item in siblings]
    if op == "rename_section":
        return siblings[index]["title"]
    return {key: siblings[index].get(key) or "" for key in change["after"]}


def write(studio: Studio, version_id: str, change: dict[str, Any], value: Any) -> None:
    op, target = change["op"], change["target"]
    if op == "set_skills":
        studio.set_skills(version_id, value)
    elif op == "set_layout":
        if "template" in value:
            studio.set_template(version_id, value["template"])
        studio.set_settings(version_id, {key: item for key, item in value.items() if key != "template"})
    elif op == "set_contact":
        studio.set_header(version_id, value)
    elif op == "move":
        for place, item in enumerate(value):
            studio.move(version_id, change["kind"], item, place)
    elif op == "rename_section":
        studio.rename_section(version_id, target, value)
    else:
        studio.set_entry_overrides(version_id, target, value)


# ---------- planning: what the assistant asked for, checked ----------


class Plan:
    """Turns one requested edit into a checked change, or a change that says why it can't be made."""

    def __init__(
        self,
        version: dict[str, Any],
        words: str,
        values: dict[str, str],
        wording: Callable[[Any, str], tuple[str | None, str]],
        restore: Callable[[str, str], str | None],
    ):
        self.version = version
        self.words = words  # everything the student said or wrote, for links
        self.values = values  # private values stated now or saved
        self.wording = wording  # checks new bullet text
        self.restore = restore  # puts hidden values back into edited text

    def _item(self, kind: str, target: str) -> dict[str, Any] | None:
        found = _find(self.version, kind, target)
        return found[0][found[1]] if found else None

    def _fields(self, raw: Any, before: dict[str, Any]) -> dict[str, str]:
        fields: dict[str, str] = {}
        for key in EDITABLE:
            value = (raw or {}).get(key) if isinstance(raw, dict) else None
            if not isinstance(value, str):
                continue
            old = str(before.get(key) or "")
            text = self.restore(old, " ".join(value.split()))
            if text is None:
                raise StudioError(
                    "It would have written a hidden private value, so it was left alone. "
                    "Say the value in your message, or edit it on the Edit tab."
                )
            if key == "url" and text and text != old and text not in self.words:
                raise StudioError("The link isn't one you gave, so it wasn't added.")
            if text != old:
                fields[key] = _text(text, key, allow_empty=key != "title", limit=300)
        return fields

    def change(self, change: dict[str, Any], item: dict[str, Any]) -> bool:
        """Fill in the change. False when it asks for what's already so."""
        op, target = change["op"], change["target"]
        if op == "new_bullet":
            entry = self._item("entry", target)
            if entry is None:
                raise StudioError("The assistant named an entry that isn't in this résumé.")
            text, reason = self.wording(item.get("text"), "")
            if text is None:
                raise StudioError(reason or "The new bullet was empty.")
            change.update(kind="bullet", entry=target, after=text, label=entry["title"], detail=text)
            return True
        if op == "new_entry":
            return self._new_entry(change, item)
        if op in {"edit_entry", "set_gpa"}:
            return self._edit_entry(change, item)
        if op == "rename_section":
            section = self._item("section", target)
            if section is None:
                raise StudioError("The assistant named a section that isn't in this résumé.")
            title = _text(item.get("text"), "section title", limit=80)
            change.update(kind="section", label=section["title"], before=section["title"], after=title)
            change["detail"] = f"{section['title']} → {title}"
            return bool(title != section["title"])
        if op == "set_skills":
            old = {row["label"]: row["value"] for row in self.version["skills"]}
            rows = []
            for row in _skills(item.get("skills")):
                value = self.restore(old.get(row["label"], ""), row["value"])
                if value is None:
                    raise StudioError("It would have written a hidden private value, so it was left alone.")
                rows.append({"label": row["label"], "value": value})
            change.update(label="Skills", before=self.version["skills"], after=rows)
            change["detail"] = "; ".join(f"{row['label']}: {row['value']}" for row in rows)
            return bool(rows != self.version["skills"])
        if op == "set_layout":
            asked = item.get("layout") if isinstance(item.get("layout"), dict) else {}
            now = {"template": self.version["template"], **self.version["settings"]}
            after = {k: v for k, v in (asked or {}).items() if v is not None and k in now and v != now[k]}
            if after.get("template", TEMPLATES[0]) not in TEMPLATES:
                raise StudioError(f"The template must be one of {', '.join(TEMPLATES)}.")
            change.update(label="Layout", before={key: now[key] for key in after}, after=after)
            change["detail"] = ", ".join(f"{k.replace('_', ' ')} {now[k]} → {v}" for k, v in after.items())
            return bool(after)
        if op == "set_contact":
            return self._contact(change, item)
        return self._move(change, item)

    def _new_entry(self, change: dict[str, Any], item: dict[str, Any]) -> bool:
        section = self._item("section", change["target"])
        raw = item.get("fields") if isinstance(item.get("fields"), dict) else {}
        kind = (raw or {}).get("kind") or (section or {}).get("kind")
        if kind not in ENTRY_KINDS:
            raise StudioError(f"The new entry's kind must be one of {', '.join(ENTRY_KINDS)}.")
        fields = self._fields(raw, {})
        title = fields.pop("title", "")
        if not title:
            raise StudioError("A new entry needs a title.")
        bullets = []
        for text in item.get("bullets") or []:
            checked, reason = self.wording(text, "")
            if checked is None:
                raise StudioError(reason or "A new bullet was empty.")
            bullets.append(checked)
        change.update(
            kind="entry",
            entry_kind=kind,
            section=section["id"] if section else None,
            section_title=(item.get("text") or "").strip()[:80] if isinstance(item.get("text"), str) else "",
            position=item.get("position") if isinstance(item.get("position"), int) else None,
            fields={"title": title, **fields},
            texts=bullets,
            label=title,
            after=len(bullets),
            detail=" · ".join([*(fields[key] for key in ("subtitle", "dates") if key in fields), *bullets]),
        )
        return True

    def _edit_entry(self, change: dict[str, Any], item: dict[str, Any]) -> bool:
        entry = self._item("entry", change["target"])
        if change["op"] == "set_gpa":
            value = self.values.get("gpa")
            if not value:
                raise StudioError("I don't have your GPA. Say it in your message, such as “my GPA is 3.5”.")
            schools = [
                row
                for section in self.version["sections"]
                for row in section["entries"]
                if row["kind"] == "education" and not (section["hidden"] or row["hidden"])
            ]
            if entry is None or entry["kind"] != "education":
                entry = schools[0] if schools else None
            if entry is None:
                raise StudioError("This résumé has no education entry to put the GPA in.")
            change["target"] = entry["id"]
            after = with_gpa(entry, value)
        else:
            if entry is None:
                raise StudioError("The assistant named an entry that isn't in this résumé.")
            after = self._fields(item.get("fields"), entry)
        before = {key: entry.get(key) or "" for key in after}
        change.update(kind="entry", label=entry["title"], before=before, after=after)
        change["detail"] = "; ".join(f"{before[key] or '(empty)'} → {after[key]}" for key in after)
        return before != after

    def _contact(self, change: dict[str, Any], item: dict[str, Any]) -> bool:
        key = change["target"]
        if key not in CONTACTS:
            raise StudioError(f"The contact must be one of {', '.join(CONTACTS)}.")
        if key in {"email", "phone"}:
            value = self.values.get(key)
            if not value:
                raise StudioError(f"I don't have that {key}. Say it in your message.")
        else:
            value = _text(item.get("text"), CONTACTS[key], limit=200)
            if value not in self.words:
                raise StudioError(f"That {CONTACTS[key]} isn't one you gave, so it wasn't added.")
            if key != "city" and not value.startswith(("http://", "https://")):
                value = "https://" + value
        after = with_contact(self.version["header"], key, value)
        change.update(label="Contact line", before=self.version["header"], after=after, value=value)
        change["detail"] = f"{CONTACTS[key]}: {value}"
        return bool(after != self.version["header"])

    def _move(self, change: dict[str, Any], item: dict[str, Any]) -> bool:
        position = item.get("position")
        for kind in ("section", "entry", "bullet"):
            found = _find(self.version, kind, change["target"])
            if found is None:
                continue
            siblings, index = found
            if not isinstance(position, int) or isinstance(position, bool):
                raise StudioError("The assistant didn't say where to move it.")
            place = max(0, min(position, len(siblings) - 1))
            row = siblings[index]
            change.update(kind=kind, label=str(row.get("title") or row.get("text") or "")[:80])
            change.update(place=place, detail=f"to place {place + 1} of {len(siblings)}")
            return index != place
        raise StudioError("The assistant named something that isn't in this résumé.")


# ---------- applying and undoing ----------


def apply(studio: Studio, version_id: str, change: dict[str, Any], sections: dict[str, str]) -> None:
    """Make a planned change. `sections` maps the planned version's section IDs to this version's,
    which differ when the edits go to a new working copy."""
    op = change["op"]
    if op in SETTING_OPS:
        if change.get("kind") == "section":
            change["target"] = sections.get(change["target"], change["target"])
        # Read again: an earlier edit of the same turn may have moved or changed it.
        change["before"] = read(studio, version_id, change)
        if op == "set_contact":
            change["after"] = with_contact(change["before"], change["target"], change["value"])
        elif op == "move":
            order = [item for item in change["before"] if item != change["target"]]
            order.insert(change["place"], change["target"])
            change["after"] = order
        write(studio, version_id, change, change["after"])
        change["after"] = read(studio, version_id, change)
        return
    if op == "new_bullet":
        change["target"] = studio.add_bullet(version_id, change["entry"], change["after"])
        return
    kind = change["entry_kind"]
    section = sections.get(change["section"], change["section"]) if change["section"] else None
    if section is None:
        title = change["section_title"]
        rows = studio.version(version_id)["sections"]
        section = next(
            (
                row["id"]
                for row in rows
                if not row["hidden"]
                and (row["title"].casefold() == title.casefold() if title else row["kind"] == kind)
            ),
            None,
        )
        if section is None:
            section = studio.add_section(version_id, title or kind.capitalize(), kind)
            change["section_created"] = section
    fields = dict(change["fields"])
    entry = studio.create_entry(kind, fields.pop("title"), **fields)
    studio.add_entry_to_section(section, entry, with_bullets=False)
    change["bullets"] = [studio.add_bullet(version_id, entry, text) for text in change["texts"]]
    change["target"] = entry
    if change["position"] is not None:
        studio.move(version_id, "entry", entry, change["position"])


def setting_status(studio: Studio, version_id: str, change: dict[str, Any]) -> str:
    now = read(studio, version_id, change)
    return "applied" if now == change["after"] else "changed"


def followed(change: dict[str, Any], later: list[dict[str, Any]]) -> bool:
    """Whether a later change of the same turn started from this one's value, so this one still holds."""
    return change["op"] in SETTING_OPS and any(
        row["op"] == change["op"] and row["before"] == change["after"]
        for row in later
        if row["status"] == "applied"
    )


def forget_unused(studio: Studio, change: dict[str, Any]) -> None:
    """Delete a library item this conversation made, once no version uses it."""
    if change["kind"] == "bullet":
        studio.delete_unused("bullet", change["target"])
    else:
        studio.delete_unused("entry", change["target"])


def remembered(root: Path, change: dict[str, Any], said: dict[str, str]) -> str:
    """Save the detail an applied change used, when the student stated it."""
    key = "gpa" if change["op"] == "set_gpa" else change["target"] if change["op"] == "set_contact" else None
    if key is None:
        return ""
    value = said.get(key) if key in {"gpa", "email", "phone"} else change.get("value")
    if not value:
        return ""
    try:
        return remember(root, key, value)
    except WorkspaceStateError as exc:
        return f"The résumé changed, but the detail wasn't saved for other applications. {exc}"
