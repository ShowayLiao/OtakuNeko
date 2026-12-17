"""Lossy deterministic extraction; never calls a model or modifies sources."""

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

_TEXT_WINDOW = 160
_STRUCTURED_ITEM_LIMIT = 25
_STRUCTURED_STRING_LIMIT = 120
_STRUCTURED_DEPTH_LIMIT = 8
READBACK_CAPABILITY_IDS = frozenset(
    {
        "session.conversation.search",
        "session.conversation.expand",
        "tool_result.read",
    }
)


def _render(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _parse_json(text: str) -> Any | None:
    stripped = text.lstrip()
    if not stripped or stripped[0] not in "[{":
        return None
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return None


def _truncate_text(text: str) -> str:
    if len(text) <= _TEXT_WINDOW:
        return text
    return text[:96] + "\n[...lossy extract...]\n" + text[-64:]


def _compact_value(value: Any, depth: int = 0) -> Any:
    """Keep JSON structure and identifiers; drop bulk from lists and long strings."""
    if depth > _STRUCTURED_DEPTH_LIMIT:
        return value
    if isinstance(value, str):
        if len(value) <= _STRUCTURED_STRING_LIMIT:
            return value
        nested = _parse_json(value)
        if isinstance(nested, dict | list):
            compacted = _compact_value(nested, depth + 1)
            if isinstance(compacted, dict | list):
                rendered = _render(compacted)
                if len(rendered) < len(value):
                    return rendered
        return _truncate_text(value)
    if isinstance(value, dict):
        return {str(key): _compact_value(item, depth + 1) for key, item in value.items()}
    if isinstance(value, list):
        head = [_compact_value(item, depth + 1) for item in value[:_STRUCTURED_ITEM_LIMIT]]
        if len(value) > _STRUCTURED_ITEM_LIMIT:
            head.append(f"... {len(value) - _STRUCTURED_ITEM_LIMIT} more items omitted ...")
        return head
    return value


def structured_summary(text: str) -> str | None:
    """Field-preserving extraction for JSON payloads; ``None`` when not applicable."""
    if len(text) <= _TEXT_WINDOW:
        return None
    parsed = _parse_json(text)
    if not isinstance(parsed, dict | list):
        return None
    compacted = _compact_value(parsed)
    if not isinstance(compacted, dict | list):
        return None
    rendered = _render(compacted)
    if len(rendered.encode("utf-8")) >= len(text.encode("utf-8")):
        return None
    return rendered


_READBACK_PROVENANCE_FIELDS = ("source_version", "content_digest")


def compact_readback_provenance(text: str) -> str:
    """Drop duplicate readback provenance fields only when they are non-essential.

    The readback adapter exposes source/content digests in its JSON body while
    the observation envelope already carries original/output digests and the
    Consumer keeps the authoritative output in the Journal. When a readback
    result otherwise barely exceeds the context window, removing these duplicate
    fields preserves the retrieved text and entry reference without changing the
    observation identity or the stored result.
    """

    parsed = _parse_json(text)
    if not isinstance(parsed, dict):
        return text
    output = parsed.get("output")
    has_fields = any(field in parsed for field in _READBACK_PROVENANCE_FIELDS) or (
        isinstance(output, dict) and any(field in output for field in _READBACK_PROVENANCE_FIELDS)
    )
    if not has_fields:
        return text
    compacted = {
        key: value for key, value in parsed.items() if key not in _READBACK_PROVENANCE_FIELDS
    }
    if isinstance(compacted.get("output"), dict):
        compacted["output"] = {
            key: value
            for key, value in compacted["output"].items()
            if key not in _READBACK_PROVENANCE_FIELDS
        }
    rendered = _render(compacted)
    if len(rendered.encode("utf-8")) >= len(text.encode("utf-8")):
        return text
    return rendered


def extractive_summary(text: str) -> str:
    if len(text) <= _TEXT_WINDOW:
        return text
    structured = structured_summary(text)
    if structured is not None:
        return structured
    return _truncate_text(text)


@dataclass(frozen=True, slots=True)
class DeterministicCompactor:
    policy_version: str = "extractive-v1"
    summarizer: Callable[[str], str] = extractive_summary

    def compact(self, text: str) -> str:
        summary = self.summarizer(text)
        if not isinstance(summary, str) or not summary.strip():
            raise ValueError("compactor must return non-empty data")
        return summary if len(summary.encode("utf-8")) < len(text.encode("utf-8")) else text
