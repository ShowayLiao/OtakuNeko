"""Structured context diff for the context-engineering benchmark.

The P2 contract requires Context Diff to talk about *stable context
components*, not raw text, and to preserve both facts when a component moved
and changed at the same time:

* Added / Removed / Modified / Moved / Unchanged;
* the first suspicious divergence position and the local stable prefix;
* provider-reported cache hits (reported separately by the runner, never
  fabricated here).

Components come from :mod:`benchmark.reporting.call_records`; each carries a
stable ``component_id`` derived from its source kind/ref plus an occurrence
index, an ``index`` inside the ordered request and a ``content_sha256``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from benchmark.datasets import canonical_digest

ADDED = "added"
REMOVED = "removed"
MODIFIED = "modified"
MOVED = "moved"
UNCHANGED = "unchanged"


@dataclass(frozen=True, slots=True)
class ContextDiffEntry:
    """One component position in a context diff."""

    component_id: str
    status: str
    previous_index: int | None
    current_index: int | None
    previous_sha256: str | None
    current_sha256: str | None
    moved: bool = False
    modified: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "component_id": self.component_id,
            "status": self.status,
            "previous_index": self.previous_index,
            "current_index": self.current_index,
            "previous_sha256": self.previous_sha256,
            "current_sha256": self.current_sha256,
            "moved": self.moved,
            "modified": self.modified,
        }


@dataclass(frozen=True, slots=True)
class ContextDiff:
    entries: tuple[ContextDiffEntry, ...]
    added: int
    removed: int
    modified: int
    moved: int
    unchanged: int
    first_divergence_index: int | None
    stable_prefix_length: int
    previous_digest: str | None = None
    current_digest: str | None = None

    @property
    def identical(self) -> bool:
        return self.added == self.removed == self.modified == self.moved == 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "entries": [entry.to_dict() for entry in self.entries],
            "counts": {
                "added": self.added,
                "removed": self.removed,
                "modified": self.modified,
                "moved": self.moved,
                "unchanged": self.unchanged,
            },
            "identical": self.identical,
            "first_divergence_index": self.first_divergence_index,
            "stable_prefix_length": self.stable_prefix_length,
            "previous_digest": self.previous_digest,
            "current_digest": self.current_digest,
        }


def _index_components(components: Sequence[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    indexed: dict[str, Mapping[str, Any]] = {}
    for component in components:
        component_id = component.get("component_id")
        if isinstance(component_id, str):
            indexed[component_id] = component
    return indexed


def diff_components(
    previous: Sequence[Mapping[str, Any]],
    current: Sequence[Mapping[str, Any]],
) -> ContextDiff:
    """Diff two ordered component lists keyed by stable component identity.

    A component that both changed content and position is reported twice in the
    counters: ``modified`` and ``moved`` are both incremented and its entry
    carries ``modified=True, moved=True``.  The ``status`` field then reflects
    the content relationship (``modified`` wins over ``moved``).
    """

    previous_index = _index_components(previous)
    current_index = _index_components(current)
    entries: list[ContextDiffEntry] = []
    added = removed = modified = moved = unchanged = 0

    # Walk the union preserving the current order first, then removals.
    ordered_ids: list[str] = [str(item["component_id"]) for item in current]
    for component_id in previous_index:
        if component_id not in current_index:
            ordered_ids.append(component_id)

    for component_id in ordered_ids:
        before = previous_index.get(component_id)
        after = current_index.get(component_id)
        if before is None:
            added += 1
            entries.append(
                ContextDiffEntry(
                    component_id=component_id,
                    status=ADDED,
                    previous_index=None,
                    current_index=int(after["index"]) if after else None,
                    previous_sha256=None,
                    current_sha256=str(after["content_sha256"]) if after else None,
                )
            )
            continue
        if after is None:
            removed += 1
            entries.append(
                ContextDiffEntry(
                    component_id=component_id,
                    status=REMOVED,
                    previous_index=int(before["index"]),
                    current_index=None,
                    previous_sha256=str(before["content_sha256"]),
                    current_sha256=None,
                )
            )
            continue
        before_hash = str(before["content_sha256"])
        after_hash = str(after["content_sha256"])
        changed = before_hash != after_hash
        shifted = int(before["index"]) != int(after["index"])
        if changed:
            modified += 1
        if shifted:
            moved += 1
        if changed or shifted:
            status = MODIFIED if changed else MOVED
        else:
            unchanged += 1
            status = UNCHANGED
        entries.append(
            ContextDiffEntry(
                component_id=component_id,
                status=status,
                previous_index=int(before["index"]),
                current_index=int(after["index"]),
                previous_sha256=before_hash,
                current_sha256=after_hash,
                moved=shifted,
                modified=changed,
            )
        )

    first_divergence: int | None = None
    for position, component in enumerate(current):
        previous_component = previous[position] if position < len(previous) else None
        if previous_component is None:
            first_divergence = position
            break
        if previous_component.get("component_id") != component.get(
            "component_id"
        ) or previous_component.get("content_sha256") != component.get("content_sha256"):
            first_divergence = position
            break
    if first_divergence is None and len(current) < len(previous):
        first_divergence = len(current)

    return ContextDiff(
        entries=tuple(entries),
        added=added,
        removed=removed,
        modified=modified,
        moved=moved,
        unchanged=unchanged,
        first_divergence_index=first_divergence,
        stable_prefix_length=first_divergence if first_divergence is not None else len(current),
        previous_digest=canonical_digest(list(previous)),
        current_digest=canonical_digest(list(current)),
    )


def diff_call_components(
    previous: Any,
    current: Any,
) -> dict[str, Any]:
    """Diff two ``CallRecord`` objects and annotate their request hashes."""

    diff = diff_components(previous.components, current.components)
    payload = diff.to_dict()
    payload["previous"] = {
        "turn_index": getattr(previous, "turn_index", None),
        "call_index": getattr(previous, "call_index", None),
        "request_sha256": getattr(previous, "request_sha256", None),
    }
    payload["current"] = {
        "turn_index": getattr(current, "turn_index", None),
        "call_index": getattr(current, "call_index", None),
        "request_sha256": getattr(current, "request_sha256", None),
    }
    return payload


def diff_summary_text(diff: ContextDiff) -> str:
    counts = (
        f"added={diff.added} removed={diff.removed} modified={diff.modified} "
        f"moved={diff.moved} unchanged={diff.unchanged}"
    )
    if diff.first_divergence_index is None:
        return f"context identical ({counts})"
    return (
        f"first divergence at component index {diff.first_divergence_index} "
        f"(stable prefix {diff.stable_prefix_length}); {counts}"
    )


__all__ = [
    "ADDED",
    "MODIFIED",
    "MOVED",
    "REMOVED",
    "UNCHANGED",
    "ContextDiff",
    "ContextDiffEntry",
    "diff_call_components",
    "diff_components",
    "diff_summary_text",
]
