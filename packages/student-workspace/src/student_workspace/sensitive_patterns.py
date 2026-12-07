"""Recognize never-held identifier patterns in locally imported text."""

from __future__ import annotations

import re
from collections import Counter

_IDENTIFIER = re.compile(r"(?<![\w])[0-9](?:[ -]?[0-9]){8,18}(?![ -]?[0-9]|[\w])")
_SSN = re.compile(r"[0-9]{3}[- ][0-9]{2}[- ][0-9]{4}")
LABELS = {
    "national_id": "Social Security number pattern",
    "routing_number": "Bank routing number pattern",
    "card_number": "Payment card number pattern",
}


def _kind(token: str) -> str | None:
    if _SSN.fullmatch(token):
        return "national_id"
    digits = [int(char) for char in token if char.isdigit()]
    if len(digits) == 9 and token.isascii() and token.isdigit() and any(digits):
        prefix = int(token[:2])
        valid_prefix = prefix <= 12 or 21 <= prefix <= 32 or 61 <= prefix <= 72 or prefix == 80
        if valid_prefix and sum(digit * (3, 7, 1)[i % 3] for i, digit in enumerate(digits)) % 10 == 0:
            return "routing_number"
    if 13 <= len(digits) <= 19 and len(set(digits)) > 1:
        checksum = sum(
            digit if i % 2 == 0 else sum(divmod(2 * digit, 10)) for i, digit in enumerate(reversed(digits))
        )
        if checksum % 10 == 0:
            return "card_number"
    return None


def warnings(text: str) -> list[dict[str, str | int]]:
    """Describe matches without retaining or returning the matched values."""
    seen = Counter(kind for match in _IDENTIFIER.finditer(text) if (kind := _kind(match.group())))
    return [{"kind": key, "label": LABELS[key], "count": count} for key, count in seen.items()]


def redact(text: str) -> str:
    def replace(match: re.Match[str]) -> str:
        kind = _kind(match.group())
        return "{{" + kind + "}}" if kind else match.group()

    return _IDENTIFIER.sub(replace, text)
