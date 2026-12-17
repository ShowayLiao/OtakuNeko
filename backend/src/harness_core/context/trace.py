"""Pure reference-level reconstruction of a Run's context trace (Ctx-P6).

The rebuild consumes only committed :class:`~harness_core.contracts.events.EventEnvelope`
facts: ``model.started`` snapshot references/manifest/budget/compaction counters,
``context.compaction.*`` operations and ``run.recovering``/``run.resumed``
boundaries. It never reads prompts, tool payloads or summaries, and it performs
no I/O.

Contract: ``docs/contracts/context-management-v1.md`` §14/§15; ADR-0038
decisions 14–15.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from hashlib import sha256
from typing import Any

from harness_core.contracts.context_trace import (
    ContextCallTrace,
    ContextChange,
    ContextChangeType,
    ContextRecovery,
    ContextTrace,
)
from harness_core.contracts.events import EventEnvelope, EventType

#: Manifest fields that describe assembled context (not raw execution noise).
_TRACKED_MANIFEST_FIELDS: tuple[str, ...] = (
    "session_history_version",
    "session_order_version",
    "memory_scope_version",
    "visible_tool_definitions_version",
    "policy_template_version",
    "compaction_policy_version",
    "lifecycle_registry_digest",
    "selection_policy_version",
    "baseline_version",
    "baseline_change_reason",
)

#: Volatile facts excluded on purpose: the journal cursor advances on every
#: committed event and the run-budget digest changes on every model call, so
#: neither is a context *component* change. They stay visible in the call view.
_VOLATILE_MANIFEST_FIELDS: frozenset[str] = frozenset({"journal_cursor", "run_budget_version"})

#: ``ContextChange.key`` / ``reason`` are bounded identifiers (contract §15).
_MAX_KEY_CHARS = 256

#: History-projection scalar fields surfaced as structured trace changes.
#: ``(field, key, reason_prefix, superseded)``.
_HISTORY_PROJECTION_SCALAR_FIELDS: tuple[tuple[str, str, str, bool], ...] = (
    (
        "baseline_version",
        "history_projection.baseline_version",
        "history_projection_baseline",
        True,
    ),
    (
        "projection_version",
        "history_projection.projection_version",
        "history_projection_version",
        True,
    ),
    (
        "policy_version",
        "history_projection.policy_version",
        "history_projection_policy",
        False,
    ),
    (
        "journal_cursor",
        "history_projection.journal_cursor",
        "history_projection_journal_cursor",
        False,
    ),
    (
        "change_reason",
        "history_projection.change_reason",
        "history_projection_change_reason",
        False,
    ),
)

#: Summary binding fields: absent means "no summary", present values are replaced.
_HISTORY_PROJECTION_SUMMARY_FIELDS: tuple[str, ...] = (
    "summary_version",
    "summary_ref",
    "summary_digest",
)

#: Reference-list fields. Journal-compact projections deliberately omit them.
_HISTORY_PROJECTION_REF_FIELDS: tuple[str, ...] = (
    "served_refs",
    "retained_refs",
    "excluded_refs",
)

_FactIdentity = tuple[str, str, str]
_FactMap = dict[_FactIdentity, dict[str, str]]


def _manifest(payload: dict[str, Any]) -> dict[str, Any]:
    raw = payload.get("context_source_versions")
    if not isinstance(raw, Mapping):
        return {}
    manifest: dict[str, Any] = {}
    for key, value in raw.items():
        if key in _VOLATILE_MANIFEST_FIELDS:
            continue
        manifest[str(key)] = value
    return manifest


def _fragment_versions(manifest: dict[str, Any]) -> dict[str, str]:
    raw = manifest.get("fragment_versions")
    if not isinstance(raw, Mapping):
        return {}
    return {str(key): str(value) for key, value in raw.items()}


def _manifest_changes(
    before: dict[str, Any],
    after: dict[str, Any],
) -> list[ContextChange]:
    if not before:
        return []
    changes: list[ContextChange] = []
    for field in _TRACKED_MANIFEST_FIELDS:
        if field in ("baseline_version", "baseline_change_reason"):
            continue
        old = str(before.get(field, ""))
        new = str(after.get(field, ""))
        if old == new:
            continue
        if field == "session_order_version":
            changes.append(
                ContextChange(
                    change_type=ContextChangeType.MOVED,
                    key="session.order",
                    reason="history_reordered",
                    before=old or None,
                    after=new or None,
                )
            )
        else:
            changes.append(
                ContextChange(
                    change_type=ContextChangeType.MODIFIED,
                    key=field,
                    reason="manifest_field_changed",
                    before=old or None,
                    after=new or None,
                )
            )
    old_baseline = str(before.get("baseline_version", ""))
    new_baseline = str(after.get("baseline_version", ""))
    if old_baseline != new_baseline:
        reason = str(after.get("baseline_change_reason") or "").strip()
        if reason:
            change_type = ContextChangeType.SUPERSEDED
        elif not old_baseline:
            change_type = ContextChangeType.MODIFIED
            reason = "baseline_established"
        else:
            change_type = ContextChangeType.MODIFIED
            reason = "baseline_changed"
        changes.append(
            ContextChange(
                change_type=change_type,
                key="instruction.baseline",
                reason=reason,
                before=old_baseline or None,
                after=new_baseline or None,
            )
        )
    before_fragments = _fragment_versions(before)
    after_fragments = _fragment_versions(after)
    for ref in sorted(set(before_fragments) | set(after_fragments)):
        old_version = before_fragments.get(ref)
        new_version = after_fragments.get(ref)
        if old_version is None and new_version is not None:
            changes.append(
                ContextChange(
                    change_type=ContextChangeType.ADDED,
                    key=f"fragment:{ref}",
                    reason="fragment_admitted",
                    after=new_version,
                )
            )
        elif new_version is None and old_version is not None:
            changes.append(
                ContextChange(
                    change_type=ContextChangeType.REMOVED,
                    key=f"fragment:{ref}",
                    reason="fragment_released",
                    before=old_version,
                )
            )
        elif old_version != new_version:
            changes.append(
                ContextChange(
                    change_type=ContextChangeType.MODIFIED,
                    key=f"fragment:{ref}",
                    reason="fragment_version_changed",
                    before=old_version,
                    after=new_version,
                )
            )
        else:
            changes.append(
                ContextChange(
                    change_type=ContextChangeType.UNCHANGED,
                    key=f"fragment:{ref}",
                    reason="fragment_unchanged",
                    before=old_version,
                    after=new_version,
                )
            )
    return changes


def _bounded_key(prefix: str, *parts: str) -> str:
    """Stable reference key; long identities collapse to a digest suffix."""

    key = ":".join((prefix, *parts))
    if len(key) <= _MAX_KEY_CHARS:
        return key
    digest = sha256("\x1f".join((prefix, *parts)).encode("utf-8")).hexdigest()
    return f"{prefix}:{digest}"


def _safe_reason_token(value: Any, default: str) -> str:
    """Bound an event-supplied code to the safe reason alphabet."""

    raw = value.strip() if isinstance(value, str) else ""
    token = "".join(
        character if character.isalnum() or character in "._:-" else "_" for character in raw
    )
    return token[:200] or default


def _fact_from_mapping(raw: Any) -> tuple[_FactIdentity, dict[str, str]] | None:
    if not isinstance(raw, Mapping):
        return None
    kind = raw.get("source_kind")
    ref = raw.get("source_ref")
    fact_id = raw.get("fact_id")
    if not all(isinstance(value, str) and value for value in (kind, ref, fact_id)):
        return None
    version = raw.get("content_version")
    digest = raw.get("content_sha256")
    fact = {
        "source_kind": str(kind),
        "source_ref": str(ref),
        "fact_id": str(fact_id),
        "content_version": version if isinstance(version, str) else "",
        "content_sha256": digest if isinstance(digest, str) else "",
    }
    return (str(kind), str(ref), str(fact_id)), fact


def _parse_fact_list(raw: Any) -> _FactMap | None:
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return None
    facts: _FactMap = {}
    for item in raw:
        parsed = _fact_from_mapping(item)
        if parsed is None:
            return None
        identity, fact = parsed
        facts[identity] = fact
    return facts


def _resolve_facts(
    previous: _FactMap | None,
    raw_versions: Mapping[str, Any],
    payload: Mapping[str, Any],
) -> _FactMap | None:
    """Read the accepted timeline in full, append-delta or revision-compact form."""

    if "accepted_facts" in raw_versions:
        return _parse_fact_list(raw_versions.get("accepted_facts"))
    if "accepted_fact_delta" in raw_versions:
        delta = _parse_fact_list(raw_versions.get("accepted_fact_delta"))
        if delta is None:
            return None
        merged = dict(previous or {})
        merged.update(delta)
        return merged
    revision = payload.get("context_timeline_revision")
    if not isinstance(revision, Mapping):
        revision = raw_versions.get("context_timeline_revision")
    if not isinstance(revision, Mapping):
        return None
    current = dict(previous or {})
    removed = revision.get("removed")
    if isinstance(removed, Sequence) and not isinstance(removed, (str, bytes)):
        for item in removed:
            if not isinstance(item, Mapping):
                continue
            kind = item.get("source_kind")
            ref = item.get("source_ref")
            if isinstance(kind, str) and isinstance(ref, str):
                for identity in [
                    identity for identity in current if identity[0] == kind and identity[1] == ref
                ]:
                    del current[identity]
    updated = _parse_fact_list(revision.get("updated") or [])
    if updated is not None:
        current.update(updated)
    return current


def _fact_marker(fact: Mapping[str, str]) -> str | None:
    return fact.get("content_version") or fact.get("content_sha256") or None


def _accepted_fact_changes(before: _FactMap, after: _FactMap) -> list[ContextChange]:
    changes: list[ContextChange] = []
    for identity in sorted(set(before) | set(after)):
        kind, ref, fact_id = identity
        key = _bounded_key("accepted_fact", kind, ref, fact_id)
        old = before.get(identity)
        new = after.get(identity)
        if old is None and new is not None:
            changes.append(
                ContextChange(
                    change_type=ContextChangeType.ADDED,
                    key=key,
                    reason="accepted_fact_added",
                    after=_fact_marker(new),
                )
            )
        elif old is not None and new is None:
            changes.append(
                ContextChange(
                    change_type=ContextChangeType.REMOVED,
                    key=key,
                    reason="accepted_fact_removed",
                    before=_fact_marker(old),
                )
            )
        elif old is not None and new is not None:
            old_version = old.get("content_version") or ""
            new_version = new.get("content_version") or ""
            old_digest = old.get("content_sha256") or ""
            new_digest = new.get("content_sha256") or ""
            if old_version == new_version and old_digest == new_digest:
                continue
            if old_version != new_version:
                old_marker = old_version or old_digest or None
                new_marker = new_version or new_digest or None
            else:
                old_marker = old_digest or None
                new_marker = new_digest or None
            changes.append(
                ContextChange(
                    change_type=ContextChangeType.MODIFIED,
                    key=key,
                    reason="accepted_fact_updated",
                    before=old_marker,
                    after=new_marker,
                )
            )
    return changes


def _timeline_policy(manifest: Mapping[str, Any]) -> str | None:
    """Effective timeline policy; ``None`` when a compact journal omits it."""

    if "timeline_policy_version" in manifest:
        value = manifest.get("timeline_policy_version")
        return "" if value is None else str(value)
    if manifest.get("context_versions_format") == "revision-v1":
        return None
    return ""


def _timeline_revision_state(payload: Mapping[str, Any]) -> tuple[int, str] | None:
    """Extract ``(sequence, safe change_reason token)`` from a started event."""

    raw_versions = payload.get("context_source_versions")
    revision = payload.get("context_timeline_revision")
    count = payload.get("context_timeline_revision_count")
    if isinstance(raw_versions, Mapping):
        if revision is None:
            revision = raw_versions.get("context_timeline_revision")
        if count is None:
            count = raw_versions.get("context_timeline_revision_count")
    sequence: int | None = None
    raw_reason: Any = None
    if isinstance(revision, Mapping):
        raw_sequence = revision.get("sequence")
        if (
            isinstance(raw_sequence, int)
            and not isinstance(raw_sequence, bool)
            and raw_sequence >= 1
        ):
            sequence = raw_sequence
        raw_reason = revision.get("change_reason")
    if sequence is None and isinstance(count, int) and not isinstance(count, bool) and count >= 1:
        sequence = count
    if sequence is None:
        return None
    return sequence, _safe_reason_token(raw_reason, "revision")


def _projection_scalar(projection: Mapping[str, Any], field: str) -> str | None:
    value = projection.get(field)
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (str, int)):
        text = str(value)
        return text or None
    return None


def _projection_marker(projection: Mapping[str, Any]) -> str | None:
    version = _projection_scalar(projection, "projection_version")
    if version is not None:
        return version
    return _projection_scalar(projection, "baseline_version")


def _projection_refs(projection: Mapping[str, Any], field: str) -> tuple[str, ...] | None:
    raw = projection.get(field)
    if raw is None:
        # A journal-compact projection carries no entry-level refs at all; absence
        # there is unavailable evidence, not an empty served window.
        if projection.get("journal_compact") is True:
            return None
        return ()
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return None
    return tuple(str(item) for item in raw if isinstance(item, str))


def _history_projection_changes(
    before: Mapping[str, Any] | None,
    after: Mapping[str, Any] | None,
) -> list[ContextChange]:
    if before is None and after is None:
        return []
    if before is None and after is not None:
        return [
            ContextChange(
                change_type=ContextChangeType.ADDED,
                key="history_projection",
                reason="history_projection_added",
                after=_projection_marker(after),
            )
        ]
    if before is not None and after is None:
        return [
            ContextChange(
                change_type=ContextChangeType.REMOVED,
                key="history_projection",
                reason="history_projection_removed",
                before=_projection_marker(before),
            )
        ]
    assert before is not None and after is not None
    changes: list[ContextChange] = []
    for field, key, prefix, superseded in _HISTORY_PROJECTION_SCALAR_FIELDS:
        old = _projection_scalar(before, field)
        new = _projection_scalar(after, field)
        if old == new:
            continue
        if old is None:
            change_type = ContextChangeType.ADDED
            reason = f"{prefix}_added"
        elif new is None:
            change_type = ContextChangeType.REMOVED
            reason = f"{prefix}_removed"
        elif superseded:
            change_type = ContextChangeType.SUPERSEDED
            reason = f"{prefix}_superseded"
        else:
            change_type = ContextChangeType.MODIFIED
            reason = f"{prefix}_changed"
        changes.append(
            ContextChange(
                change_type=change_type,
                key=key,
                reason=reason,
                before=old,
                after=new,
            )
        )
    for field in _HISTORY_PROJECTION_SUMMARY_FIELDS:
        old = _projection_scalar(before, field)
        new = _projection_scalar(after, field)
        if old == new:
            continue
        prefix = f"history_projection_{field}"
        if old is None:
            change_type = ContextChangeType.ADDED
            reason = f"{prefix}_added"
        elif new is None:
            change_type = ContextChangeType.REMOVED
            reason = f"{prefix}_removed"
        else:
            change_type = ContextChangeType.SUPERSEDED
            reason = f"{prefix}_superseded"
        changes.append(
            ContextChange(
                change_type=change_type,
                key=f"history_projection.{field}",
                reason=reason,
                before=old,
                after=new,
            )
        )
    for field in _HISTORY_PROJECTION_REF_FIELDS:
        old_refs = _projection_refs(before, field)
        new_refs = _projection_refs(after, field)
        if old_refs is None or new_refs is None or old_refs == new_refs:
            continue
        singular = field[:-1]
        old_set = set(old_refs)
        new_set = set(new_refs)
        for ref in sorted(new_set - old_set):
            changes.append(
                ContextChange(
                    change_type=ContextChangeType.ADDED,
                    key=_bounded_key(f"history_projection.{singular}", ref),
                    reason=f"history_projection_{singular}_added",
                    after=ref,
                )
            )
        for ref in sorted(old_set - new_set):
            changes.append(
                ContextChange(
                    change_type=ContextChangeType.REMOVED,
                    key=_bounded_key(f"history_projection.{singular}", ref),
                    reason=f"history_projection_{singular}_removed",
                    before=ref,
                )
            )
        common_old = [ref for ref in old_refs if ref in new_set]
        common_new = [ref for ref in new_refs if ref in old_set]
        if common_old != common_new:
            changes.append(
                ContextChange(
                    change_type=ContextChangeType.MODIFIED,
                    key=f"history_projection.{field}",
                    reason=f"history_projection_{field}_reordered",
                    before=",".join(old_refs),
                    after=",".join(new_refs),
                )
            )
    return changes


def _call_trace(event: EventEnvelope) -> ContextCallTrace | None:
    payload = dict(event.payload)
    snapshot_ref = payload.get("context_snapshot_ref")
    snapshot_hash = payload.get("context_snapshot_hash")
    model_call_id = payload.get("model_call_id") or event.model_call_id
    if not isinstance(snapshot_ref, str) or not isinstance(snapshot_hash, str):
        return None
    if not isinstance(model_call_id, str):
        return None
    compaction_count = payload.get("compaction_count", 0)
    if isinstance(compaction_count, bool) or not isinstance(compaction_count, int):
        compaction_count = 0
    budget = payload.get("context_budget")
    return ContextCallTrace(
        model_call_id=model_call_id,
        event_id=event.event_id,
        snapshot_ref=snapshot_ref,
        snapshot_hash=snapshot_hash,
        compaction_count=compaction_count,
        step_id=event.step_id,
        source_manifest=_manifest(payload),
        context_budget=(
            {str(key): value for key, value in budget.items()}
            if isinstance(budget, Mapping)
            else None
        ),
    )


def _compaction_change(event: EventEnvelope) -> ContextChange | None:
    payload = dict(event.payload)
    if event.event_type != EventType.CONTEXT_COMPACTION_COMPLETED.value:
        return None
    operation_id = payload.get("operation_id")
    strategy = payload.get("strategy")
    if not isinstance(operation_id, str) or not isinstance(strategy, str):
        return None
    entry_count = payload.get("entry_count")
    tokens_before = payload.get("estimated_tokens_before")
    tokens_after = payload.get("estimated_tokens_after")
    reason = strategy
    if isinstance(entry_count, int) and not isinstance(entry_count, bool):
        reason = f"{strategy}:{entry_count}"
    return ContextChange(
        change_type=ContextChangeType.COMPRESSED,
        key=operation_id,
        reason=reason,
        before=None if tokens_before is None else str(tokens_before),
        after=None if tokens_after is None else str(tokens_after),
    )


def _ordered(events: Sequence[EventEnvelope]) -> list[EventEnvelope]:
    def key(item: tuple[int, EventEnvelope]) -> tuple[int, str]:
        index, event = item
        return (event.sequence if event.sequence is not None else 0, event.event_id or str(index))

    return [event for _index, event in sorted(enumerate(events), key=key)]


def rebuild_context_trace(
    events: Sequence[EventEnvelope],
    *,
    run_id: str | None = None,
) -> ContextTrace:
    """Rebuild one Run's reference-level context trace from committed events."""

    ordered = _ordered(events)
    if run_id is None:
        if not ordered:
            raise ValueError("run_id is required when no events are supplied")
        run_id = ordered[0].run_id
    calls: list[ContextCallTrace] = []
    changes: list[ContextChange] = []
    recoveries: list[ContextRecovery] = []
    previous_manifest: dict[str, Any] = {}
    previous_facts: _FactMap | None = None
    previous_projection: Mapping[str, Any] | None = None
    previous_timeline_policy: str | None = None
    previous_timeline_sequence: int | None = None
    previous_timeline_reason: str | None = None
    for index, event in enumerate(ordered):
        if event.run_id != run_id:
            continue
        if event.event_type == EventType.MODEL_STARTED.value:
            call = _call_trace(event)
            if call is None:
                continue
            payload = dict(event.payload)
            if payload.get("call_kind") == "summarization":
                # Internal summary model calls use a deliberately smaller
                # manifest (no history_projection, no accepted facts/tools).
                # They are visible as calls, but they are not a main context
                # boundary: diffing them would falsely report the adopted
                # history projection as removed and then added again.
                calls.append(call)
                continue
            raw_versions = payload.get("context_source_versions")
            versions: Mapping[str, Any] = raw_versions if isinstance(raw_versions, Mapping) else {}
            current_manifest = dict(call.source_manifest)
            had_previous = bool(previous_manifest)
            batch: list[ContextChange] = []
            if had_previous:
                batch.extend(_manifest_changes(previous_manifest, current_manifest))
            policy = _timeline_policy(current_manifest)
            if not had_previous:
                if policy is not None:
                    previous_timeline_policy = policy
            elif policy is not None:
                old_policy = previous_timeline_policy
                if old_policy is not None and old_policy != policy:
                    batch.append(
                        ContextChange(
                            change_type=ContextChangeType.MODIFIED,
                            key="context.timeline_policy",
                            reason="timeline_policy_changed",
                            before=old_policy or None,
                            after=policy or None,
                        )
                    )
                previous_timeline_policy = policy
            current_facts = _resolve_facts(previous_facts, versions, payload)
            if current_facts is not None:
                if had_previous:
                    batch.extend(_accepted_fact_changes(previous_facts or {}, current_facts))
                previous_facts = current_facts
            raw_projection = versions.get("history_projection")
            current_projection: Mapping[str, Any] | None = (
                raw_projection if isinstance(raw_projection, Mapping) else None
            )
            if had_previous:
                batch.extend(_history_projection_changes(previous_projection, current_projection))
            previous_projection = current_projection
            revision = _timeline_revision_state(payload)
            if revision is not None:
                sequence, reason_token = revision
                if (
                    sequence != previous_timeline_sequence
                    or reason_token != previous_timeline_reason
                ):
                    batch.append(
                        ContextChange(
                            change_type=ContextChangeType.MODIFIED,
                            key="context.timeline",
                            reason=f"timeline_{reason_token}",
                            before=(
                                None
                                if previous_timeline_sequence is None
                                else str(previous_timeline_sequence)
                            ),
                            after=str(sequence),
                        )
                    )
                previous_timeline_sequence = sequence
                previous_timeline_reason = reason_token
            if not batch and had_previous and previous_manifest == current_manifest:
                batch.append(
                    ContextChange(
                        change_type=ContextChangeType.UNCHANGED,
                        key="context.state",
                        reason="context_unchanged",
                    )
                )
            changes.extend(batch)
            previous_manifest = current_manifest
            calls.append(call)
        elif event.event_type == EventType.MODEL_COMPLETED.value:
            payload = dict(event.payload)
            usage = payload.get("usage")
            model_call_id = payload.get("model_call_id") or event.model_call_id
            if isinstance(usage, Mapping) and calls and isinstance(model_call_id, str):
                for position in range(len(calls) - 1, -1, -1):
                    if calls[position].model_call_id == model_call_id:
                        calls[position] = replace(calls[position], usage=dict(usage))
                        break
        elif event.event_type == EventType.CONTEXT_COMPACTION_COMPLETED.value:
            change = _compaction_change(event)
            if change is not None:
                changes.append(change)
        elif event.event_type == EventType.RUN_RECOVERING.value:
            recoveries.append(
                ContextRecovery(
                    run_id=run_id,
                    recovering_event_id=event.event_id,
                    sequence=event.sequence or index + 1,
                )
            )
        elif event.event_type == EventType.RUN_RESUMED.value:
            if recoveries:
                recoveries[-1] = replace(recoveries[-1], resumed_event_id=event.event_id)
            changes.append(
                ContextChange(
                    change_type=ContextChangeType.RESTORED,
                    key="run.resumed",
                    reason="run_resumed",
                    after=event.event_id,
                )
            )
    return ContextTrace(
        run_id=run_id,
        calls=tuple(calls),
        changes=tuple(changes),
        recoveries=tuple(recoveries),
    )


__all__ = ["rebuild_context_trace"]
