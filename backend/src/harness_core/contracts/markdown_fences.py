"""Shared CommonMark-style fence scanner for GenUI v1/v2 protocol parsing."""

from __future__ import annotations

import re
from collections.abc import Iterator

_FENCE_OPEN_PATTERN = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_FENCE_CLOSE_PATTERN = re.compile(r"^ {0,3}(`{3,}|~{3,})\s*$")


def fence_opener(line: str) -> tuple[str, int] | None:
    """Return ``(marker, length)`` for a CommonMark-style opening fence."""

    match = _FENCE_OPEN_PATTERN.match(line)
    if match is None:
        return None
    marker = match.group(1)
    return marker[0], len(marker)


def closes_fence(line: str, fence: tuple[str, int]) -> bool:
    """A closing fence uses the same marker, is at least as long, and has no info text."""

    match = _FENCE_CLOSE_PATTERN.match(line)
    if match is None:
        return False
    marker = match.group(1)
    return marker[0] == fence[0] and len(marker) >= fence[1]


def iter_markdown_lines(content: str) -> Iterator[tuple[int, str, bool]]:
    """Yield ``(line_number, body_without_cr, inside_fence)`` without altering content.

    An opening fence is up to three spaces followed by three or more backticks or
    tildes; a closing fence needs the same marker, at least the opening length,
    and only whitespace after it. Four-space/tab indented or quoted markers are
    ordinary text, so a column-0 protocol line after them is still parsed.
    """

    fence: tuple[str, int] | None = None
    for line_number, raw in enumerate(content.split("\n"), start=1):
        body = raw[:-1] if raw.endswith("\r") else raw
        if fence is not None:
            yield line_number, body, True
            if closes_fence(body, fence):
                fence = None
            continue
        opener = fence_opener(body)
        if opener is not None:
            fence = opener
        yield line_number, body, False
