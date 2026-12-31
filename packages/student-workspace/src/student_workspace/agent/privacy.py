"""Keep structured personal fields and recognizable sensitive text out of AI requests."""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any, Self

from .. import personal_details, sensitive_patterns
from ..state import WorkspaceStateError

# A label and its value on one line, however the notes are written: plain, in a Markdown list,
# quote or heading, with a bold, italic or code label, or as a table row.
_PERSONAL_LINES = re.compile(
    r"(?im)^((?:[ \t]|[>|]|[-+*](?=[ \t])|\d{1,3}[.)](?=[ \t])|#{1,6}(?=[ \t])|\[[ x]\](?=[ \t]))*[*_`]*"
    r"(?:home address|street address|mailing address|address|phone(?: number)?|personal email|"
    r"date of birth|dob|birthday|student id(?: number)?|gpa|citizenship|nationality|"
    r"work authorization|sponsorship status|visa status|immigration status|"
    r"passport|driver['’]s license|immigration document|ssn|itin|national id|health|disability|medical|"
    r"criminal history|background check|tax document|bank account|routing number|card number|"
    r"password|security answer|2fa code)[*_`]*(?:[ \t]*\([^()\r\n]{0,40}\))?[*_`]*[ \t]*[:=|][*_`]*)"
    r"(?=[^\r\n]*\w)[^\r\n]+"
)
_EMAIL = re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b")
# A phone number stands apart from letters and underscores, so record IDs such as
# sec_1135237978b3 keep their digits, as in sensitive_patterns.
_PHONE = re.compile(r"(?<!\w)(?:\+?1[ .-])?(?:\(\d{3}\)|\d{3})[ .-]?\d{3}[ .-]?\d{4}(?!\w)")
# Web links keep their digits: a 10-digit job ID such as Greenhouse's gh_jid looks like a phone number.
_WEB_LINK = re.compile(r"(?i)\bhttps?://[^\s<>\"'`]+")
# OpenAI's and Claude's keys, then Google's older and newer ones.
_API_KEY = re.compile(
    r"\bsk-[A-Za-z0-9_-]{12,}(?![\w-])|\bAIza[A-Za-z0-9_-]{35}(?![\w-])|\bAQ\.[A-Za-z0-9_-]{20,}(?![\w-])"
)
_GPA = re.compile(
    r"(?i)\b(?:GPA[*_`]*(?:[ \t]*\([^()\r\n]{0,40}\))?[\s*_`:=|]*(?:(?:of|is|was|to|at|from)[\s*_`]+)?"
    r"[0-5](?:\.\d+)?(?:[ \t]*(?:to|->|→)[ \t]*[0-5](?:\.\d+)?)?"
    r"|GPA[ \t]+(?:[a-z]+[ \t]+){1,3}[0-5]\.\d+(?:[ \t]*(?:to|->|→)[ \t]*[0-5](?:\.\d+)?)?"
    r"|[0-5]\.\d+(?:[ \t]*/[ \t]*[0-5](?:\.\d+)?)?[\s*_`]*(?:[a-z-]+[ \t]+){0,2}GPA)\b"
)


class LocalIdentifier(str):
    """An opaque identifier produced by workspace code, never by a model argument."""

    def __new__(cls, value: str) -> Self:
        if not re.fullmatch(r"(?:opp_[0-9a-f]{32}|airun_[0-9a-f]{16}|[0-9a-f]{64})", value):
            raise ValueError("Invalid workspace identifier")
        return super().__new__(cls, value)


def decode_document(data: bytes) -> str:
    encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    return data.decode(encoding)


def _phones(value: str) -> str:
    parts, start = [], 0
    for link in _WEB_LINK.finditer(value):
        parts += [_PHONE.sub("{{phone}}", value[start : link.start()]), link.group()]
        start = link.end()
    return "".join([*parts, _PHONE.sub("{{phone}}", value[start:])])


def clean_text(value: str) -> str:
    value = _PERSONAL_LINES.sub(r"\1 {{private_value}}", value)
    value = _EMAIL.sub("{{email}}", value)
    value = _phones(value)
    value = sensitive_patterns.redact(value)
    value = _GPA.sub("{{gpa}}", value)
    return _API_KEY.sub("{{api_key}}", value)


def clean(value: Any, text: Callable[[str], str] = clean_text) -> Any:
    if isinstance(value, LocalIdentifier):
        return str(value)
    if isinstance(value, str):
        return text(value)
    if isinstance(value, dict):
        return {key: clean(item, text) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean(item, text) for item in value]
    return value


class Redactor:
    """A run sees only this filter. It never receives the private field values or transcripts."""

    def __init__(self, root: Path, *, fail_closed: bool = False):
        details = personal_details.load(root)
        if fail_closed and details.unreadable:
            raise WorkspaceStateError(personal_details.REENTER)
        values = details.values
        matches = [
            (key, item["value"])
            for key, item in values.items()
            if key != "transcript" and item["value"].strip()
        ]
        parts = []
        for key, value in sorted(matches, key=lambda item: len(item[1]), reverse=True):
            # Line-based file tools may return one fragment of a multiline address at a time.
            fragments = dict.fromkeys([value, *(line.strip() for line in value.splitlines() if line.strip())])
            literal = "|".join(re.escape(fragment) for fragment in fragments)
            parts.append(f"(?P<{key}>{literal})")
        # Kinds of value replaced that weren't the student's saved one, such as a recruiter's email.
        self.others: set[str] = set()
        self._known = re.compile(r"(?<![\w{])(?:" + "|".join(parts) + r")(?![\w}])", re.I) if parts else None

    def known(self, value: str) -> str:
        """Only the student's saved details replaced; a referee's email, say, stays as written."""
        if self._known is None:
            return value
        return self._known.sub(lambda match: "{{" + str(match.lastgroup) + "}}", value)

    def text(self, value: str) -> str:
        value = self.known(value)
        for kind, pattern in (("email", _EMAIL), ("phone", _PHONE), ("gpa", _GPA)):
            if kind not in self.others and pattern.search(value):
                self.others.add(kind)
        return clean_text(value)

    def data(self, value: Any) -> Any:
        return clean(value, self.text)
