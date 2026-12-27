"""How a typed search matches a role: every word, in any order, at the start of a word."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any


class TextSearch:
    """An empty search matches everything."""

    def __init__(self, text: str | None) -> None:
        self.words = [
            re.compile(rf"(?<![a-z0-9]){re.escape(word)}") for word in str(text or "").casefold().split()
        ]

    def __bool__(self) -> bool:
        return bool(self.words)

    def matches(self, values: Iterable[Any]) -> bool:
        body = " ".join(str(value or "") for value in values).casefold()
        return all(word.search(body) for word in self.words)

    def missing(self, title: Any) -> int:
        """How many of the words the title lacks, so a role named by the search comes first."""
        body = str(title or "").casefold()
        return sum(not word.search(body) for word in self.words)
