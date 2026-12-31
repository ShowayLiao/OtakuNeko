"""Pure stdlib sanitizer for leaked model protocol fragments outside code fences.

Handles:
- Provider DSML tags/blocks (fullwidth ``｜`` and ASCII ``|`` pipes), e.g.
  ``<｜DSML｜function_calls>...</｜DSML｜function_calls>``,
  ``</｜DSML｜function_calls>``, ``<|DSML|invoke ...>``, and truncated trailing tags.
- Standalone dangling colon lines (``:::`` or ``::::`` with optional whitespace),
  while preserving container markers like ``:::note``.
- Unspaced incomplete rich-protocol marker lines (e.g. ``:::otaku-ui-v3`` or
  ``:::otaku-ui-v3{...``) when callers opt in via ``strip_incomplete_rich_prefixes``.

Zero external dependencies: safe to import from ``harness_core.contracts``.
"""

from __future__ import annotations

import re

from .markdown_fences import iter_markdown_lines

# Match fullwidth ｜ or ASCII | DSML tags: opening, closing, or self-closing.
_DSML_PIPE = r"[｜|]"
_DSML_TAG_RE = re.compile(rf"<\/?{_DSML_PIPE}\s*DSML\s*{_DSML_PIPE}[^>]*>", re.IGNORECASE)
_DSML_PARTIAL_TAIL_RE = re.compile(rf"<\/?{_DSML_PIPE}\s*DSML\s*{_DSML_PIPE}[^\n]*$", re.IGNORECASE)
_DSML_BLOCK_OPEN_RE = re.compile(
    rf"<{_DSML_PIPE}\s*DSML\s*{_DSML_PIPE}\s*(function_calls|invoke)\b[^>]*>",
    re.IGNORECASE,
)
_DSML_BLOCK_CLOSE_RE = re.compile(
    rf"<\/{_DSML_PIPE}\s*DSML\s*{_DSML_PIPE}\s*(function_calls|invoke)\s*>",
    re.IGNORECASE,
)
_DANGLING_COLONS_RE = re.compile(r"^:{3,}[ \t]*$")
_INDENTED_CODE_RE = re.compile(r"^(?: {4}|\t)")

_KNOWN_SUMMARY_NODE_PATTERN = (
    r"(?:MediaCollection|MediaDetail|ComparisonTable|DataTable|Chart|Timeline|"
    r"ProcessSteps|PersonProfile|KnowledgeCard|Stats|ChoiceGroup|DatePicker|"
    r"Button|Navigate|ScheduleTimeline|AreaChart|RadarChart|CalendarHeatmap|"
    r"WatchProgressBar|RatingDistribution|ScatterChart|TagCloud|PeriodicReport|"
    r"Stack|Row|Grid|Carousel|SplitView|Heading|Text|Image|Divider)"
)
_ECHOED_RICH_SUMMARY_RE = re.compile(
    rf"^\[富内容：(?:无效块|另有 \d+ 个块因摘要预算省略"
    rf"|{_KNOWN_SUMMARY_NODE_PATTERN}(?:《|[：(]|\]|$))[^\n]*\]$"
)

EMPTY_SANITIZED_ASSISTANT_PLACEHOLDER = "（回复内容已省略：仅包含无效协议标记）"


def is_dangling_rich_marker(line: str) -> bool:
    """Return True for bare colon-only lines (``:::``), excluding ``:::note``."""

    return _DANGLING_COLONS_RE.match(line) is not None


def is_incomplete_rich_marker(line: str, prefixes: tuple[str, ...]) -> bool:
    """Return True for unspaced/incomplete rich-protocol marker lines."""

    for prefix in prefixes:
        if line == prefix:
            return True
        if line.startswith(prefix) and not line.startswith(f"{prefix} "):
            return True
    return False


def is_echoed_rich_summary_line(line: str) -> bool:
    """Return True if a standalone line matches a system-generated rich summary."""

    return _ECHOED_RICH_SUMMARY_RE.match(line.strip()) is not None


def _strip_dsml_inline(line: str, *, active_block: str | None) -> tuple[str, str | None, bool]:
    """Strip DSML tags/blocks from one non-fenced, non-indented line.

    Returns ``(cleaned_line, next_active_block, consumed_whole_line)``.
    """

    remaining = line
    block = active_block
    touched = False
    out_parts: list[str] = []

    while remaining:
        if block is not None:
            close_match = _DSML_BLOCK_CLOSE_RE.search(remaining)
            if close_match is None:
                return "", block, True
            if close_match.group(1).casefold() == block:
                block = None
            remaining = remaining[close_match.end() :]
            touched = True
            continue

        open_match = _DSML_BLOCK_OPEN_RE.search(remaining)
        tag_match = _DSML_TAG_RE.search(remaining)
        next_match = None
        is_block_open = False
        if open_match is not None and (
            tag_match is None or open_match.start() <= tag_match.start()
        ):
            next_match = open_match
            is_block_open = True
        elif tag_match is not None:
            next_match = tag_match

        if next_match is None:
            partial = _DSML_PARTIAL_TAIL_RE.search(remaining)
            if partial is not None:
                out_parts.append(remaining[: partial.start()])
                touched = True
            else:
                out_parts.append(remaining)
            break

        out_parts.append(remaining[: next_match.start()])
        remaining = remaining[next_match.end() :]
        touched = True
        if is_block_open and not next_match.group(0).rstrip().endswith("/>"):
            block = next_match.group(1).casefold()

    cleaned = "".join(out_parts)
    consumed_whole = touched and not cleaned.strip()
    return cleaned, block, consumed_whole


def strip_leaked_protocol_fragments(
    content: str,
    *,
    strip_incomplete_rich_prefixes: tuple[str, ...] = (),
) -> str:
    """Remove leaked DSML markup, dangling ``:::`` lines, and optional incomplete markers.

    CommonMark fenced code blocks (`` ``` `` / `` ~~~ ``) and 4-space/tab indented
    code lines are preserved verbatim.
    """

    if not content:
        return content
    fast_check = "DSML" in content or "dsml" in content.lower() or ":::" in content
    if not fast_check:
        return content

    output: list[str] = []
    active_block: str | None = None
    for _line_number, body, inside_fence in iter_markdown_lines(content):
        if inside_fence or _INDENTED_CODE_RE.match(body):
            output.append(body)
            continue
        if active_block is None:
            if is_dangling_rich_marker(body):
                continue
            if strip_incomplete_rich_prefixes and is_incomplete_rich_marker(
                body, strip_incomplete_rich_prefixes
            ):
                continue
        cleaned, active_block, consumed_whole = _strip_dsml_inline(body, active_block=active_block)
        if consumed_whole:
            continue
        output.append(cleaned)
    return "\n".join(output)


__all__ = [
    "EMPTY_SANITIZED_ASSISTANT_PLACEHOLDER",
    "is_dangling_rich_marker",
    "is_echoed_rich_summary_line",
    "is_incomplete_rich_marker",
    "strip_leaked_protocol_fragments",
]
