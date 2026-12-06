"""Interpret the Codex patch envelope for text additions and revisions in memory."""

from __future__ import annotations

import re
from bisect import bisect_left
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from itertools import accumulate

from ..state import WorkspaceStateError

MAX_PATCH_BYTES = 128_000
MAX_PATCH_FILES = 20
_ADD = "*** Add File: "
_UPDATE = "*** Update File: "
_EOF = "*** End of File"
_LINE_ENDING = re.compile(r"\r\n|\n|\r")


@dataclass(frozen=True)
class Hunk:
    anchor: str
    changes: tuple[str, ...]
    at_end: bool


@dataclass(frozen=True)
class FilePatch:
    path: str
    addition: str | None = None
    hunks: tuple[Hunk, ...] = ()


def parse_patch(text: str) -> Iterator[FilePatch]:
    try:
        if len(text) > MAX_PATCH_BYTES or len(text.encode("utf-8")) > MAX_PATCH_BYTES:
            raise WorkspaceStateError("patch exceeds the byte limit")
    except UnicodeError as exc:
        raise WorkspaceStateError("patch contains invalid Unicode") from exc
    lines = _LINE_ENDING.split(text)
    if lines[-1] == "":
        lines.pop()
    if "\0" in text or len(lines) < 3 or lines[0] != "*** Begin Patch" or lines[-1] != "*** End Patch":
        raise WorkspaceStateError("expected a patch enclosed by *** Begin Patch and *** End Patch")

    cursor, end, count = 1, len(lines) - 1, 0
    while cursor < end:
        header = lines[cursor]
        cursor += 1
        count += 1
        if count > MAX_PATCH_FILES:
            raise WorkspaceStateError("patch contains too many files")
        if header.startswith(_ADD):
            start = cursor
            while cursor < end and lines[cursor].startswith("+"):
                cursor += 1
            if cursor == start:
                raise WorkspaceStateError("an added file requires at least one + line")
            yield FilePatch(header[len(_ADD) :], "".join(line[1:] + "\n" for line in lines[start:cursor]))
        elif header.startswith(_UPDATE):
            hunks: list[Hunk] = []
            while cursor < end and (lines[cursor] == "@@" or lines[cursor].startswith("@@ ")):
                anchor = lines[cursor][3:]
                cursor += 1
                start = cursor
                while cursor < end and lines[cursor].startswith((" ", "+", "-")):
                    cursor += 1
                changes = tuple(lines[start:cursor])
                if not any(line.startswith(("+", "-")) for line in changes):
                    raise WorkspaceStateError("each @@ hunk must include a + or - line")
                at_end = lines[cursor] == _EOF
                cursor += int(at_end)
                hunks.append(Hunk(anchor, changes, at_end))
                if at_end:
                    break
            if not hunks:
                raise WorkspaceStateError("an updated file requires at least one @@ hunk")
            yield FilePatch(header[len(_UPDATE) :], hunks=tuple(hunks))
        else:
            raise WorkspaceStateError("patch accepts only Add File and Update File sections")


def document_lines(text: str) -> list[tuple[str, str]]:
    """Split into (line text, line ending), retaining mixed line endings."""
    lines: list[tuple[str, str]] = []
    start = 0
    for ending in _LINE_ENDING.finditer(text):
        lines.append((text[start : ending.start()], ending[0]))
        start = ending.end()
    if start < len(text):
        lines.append((text[start:], ""))
    return lines


def _match(haystack: str, offsets: list[int], start: int, lines: list[str], *, at_end: bool = False) -> int:
    if at_end:
        position = len(offsets) - 1 - len(lines)
        if position >= start and haystack.startswith("\n".join(lines) + "\n", offsets[position]):
            return position
    else:
        # The leading and trailing separators constrain matches to whole lines.
        needle = "\n" + "\n".join(lines) + "\n"
        index = haystack.find(needle, offsets[start] - 1)
        if index >= 0:
            if haystack.find(needle, index + 1) >= 0:
                raise WorkspaceStateError("patch context is ambiguous; include more surrounding text")
            return bisect_left(offsets, index + 1)
    raise WorkspaceStateError("patch context does not match the current text")


def revise(text: str, hunks: tuple[Hunk, ...], clean_line: Callable[[str], str]) -> str:
    original = document_lines(text)
    newline = next((ending for _, ending in original if ending), "\n")
    # Match against the same view the model can read. Retained text still comes from the original.
    visible = [_LINE_ENDING.sub(" ", clean_line(line)) for line, _ in original]
    haystack = "\n" + "".join(line + "\n" for line in visible)
    offsets = list(accumulate((len(line) + 1 for line in visible), initial=1))
    output: list[tuple[str, str]] = []
    appended: list[tuple[str, str]] = []
    cursor = 0
    for hunk in hunks:
        start = _match(haystack, offsets, cursor, [hunk.anchor]) + 1 if hunk.anchor else cursor
        before = [line[1:] for line in hunk.changes if not line.startswith("+")]
        if not before:
            # A hunk with only additions appends, even when other hunks revise earlier lines.
            output.extend(original[cursor:start])
            cursor = start
            appended.extend((line[1:], newline) for line in hunk.changes)
            continue
        position = _match(haystack, offsets, start, before, at_end=hunk.at_end)
        output.extend(original[cursor:position])
        for line in hunk.changes:
            if line.startswith("+"):
                output.append((line[1:], newline))
            else:
                if line.startswith(" "):
                    output.append(original[position])
                position += 1
        cursor = position
    output.extend(original[cursor:])
    output.extend(appended)
    has_final_ending = not original or bool(original[-1][1])
    return "".join(
        line + ((ending or newline) if index < len(output) - 1 or has_final_ending else "")
        for index, (line, ending) in enumerate(output)
    )
