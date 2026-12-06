"""Keep structured personal fields and recognizable sensitive text out of AI requests."""

from __future__ import annotations

import re
from typing import Any

_PERSONAL_LINES = re.compile(
    r"(?im)^([ \t]*(?:home address|street address|address|phone|personal email|"
    r"date of birth|birthday|student id|gpa|citizenship|nationality|work authorization|sponsorship status|"
    r"passport|driver's license|immigration document|ssn|itin|national id|health|disability|medical|"
    r"criminal history|background check|tax document|bank account|routing number|card number|"
    r"password|security answer|2fa code)[ \t]*[:=])[^\r\n]+"
)
_EMAIL = re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b")
_PHONE = re.compile(r"(?<!\d)(?:\+?1[ .-])?(?:\(\d{3}\)|\d{3})[ .-]?\d{3}[ .-]?\d{4}(?!\d)")
_SSN = re.compile(r"(?<!\d)\d{3}[- ]\d{2}[- ]\d{4}(?!\d)")
_NUMBER = re.compile(r"(?<!\d)\d(?:[ -]?\d){8,18}(?!\d)")
_API_KEY = re.compile(r"\bsk-(?:[A-Za-z0-9_-]{12,})\b")
_GPA = re.compile(r"(?i)\b(?:GPA\s*[:=]?\s*[0-4](?:\.\d+)?|[0-4]\.\d+\s*GPA)\b")


def decode_document(data: bytes) -> str:
    encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    return data.decode(encoding)


def _number(match: re.Match[str]) -> str:
    original = match.group()
    digits = [int(char) for char in original if char.isascii() and char.isdigit()]
    if len(digits) == 9 and sum(value * (3, 7, 1)[index % 3] for index, value in enumerate(digits)) % 10 == 0:
        return "{{routing_number}}"
    if (
        13 <= len(digits) <= 19
        and sum(
            value if index % 2 == 0 else sum(divmod(value * 2, 10))
            for index, value in enumerate(reversed(digits))
        )
        % 10
        == 0
    ):
        return "{{card_number}}"
    return original


def clean_text(value: str) -> str:
    value = _PERSONAL_LINES.sub(r"\1 {{private_value}}", value)
    value = _EMAIL.sub("{{email}}", value)
    value = _PHONE.sub("{{phone}}", value)
    value = _SSN.sub("{{national_id}}", value)
    value = _NUMBER.sub(_number, value)
    value = _GPA.sub("{{gpa}}", value)
    return _API_KEY.sub("{{api_key}}", value)


def clean(value: Any) -> Any:
    if isinstance(value, str):
        return clean_text(value)
    if isinstance(value, dict):
        return {key: clean(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean(item) for item in value]
    return value
