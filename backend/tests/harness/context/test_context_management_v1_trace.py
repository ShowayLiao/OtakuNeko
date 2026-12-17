"""Ctx-P6 tests: reference-level context trace rebuild and observation DTOs.

The rebuild is a pure function over committed Journal events; these tests pin the
eight change kinds (contract §15.3), usage attachment, recovery boundaries and
the bounded validation of the five observation anchors.
"""

from __future__ import annotations

import json

import pytest

from harness_core.context.trace import rebuild_context_trace
from harness_core.contracts.codec import ContractValidationError, InvalidJsonValueError
from harness_core.contracts.context_trace import (
    CONTEXT_OBSERVATION_POINTS,
    ContextCallTrace,
    ContextChange,
    ContextChangeType,
    ContextObservation,
    ContextRecovery,
    ContextTrace,
)
from harness_core.contracts.events import EventDurability, EventEnvelope, EventType

RUN_ID = "run-1"
NOW = "2026-12-02T00:00:00Z"


def _event(
    sequence: int,
    event_type: EventType | str,
    payload: dict[str, object] | None = None,
    *,
    run_id: str = RUN_ID,
    step_id: str | None = "step-1",
    model_call_id: str | None = None,
) -> EventEnvelope:
    return EventEnvelope(
        event_id=f"evt-{sequence}",
        run_id=run_id,
        occurred_at=NOW,
        event_type=str(event_type),
        payload_type="TestPayload",
        durability=EventDurability.DURABLE_FACT,
        payload=dict(payload or {}),
        sequence=sequence,
        step_id=step_id,
        model_call_id=model_call_id,
    )


def _manifest(**overrides: object) -> dict[str, object]:
    manifest: dict[str, object] = {
        "session_history_version": "hist-a",
        "session_order_version": "order-a",
        "journal_cursor": 1,
        "fragment_versions": {},
        "memory_scope_version": "memory-a",
        "instruction_fingerprint": "instr-a",
        "visible_tool_definitions_version": "tools-a",
        "policy_template_version": "policy-a",
        "compaction_policy_version": "compact-a",
        "lifecycle_registry_digest": "registry-a",
        "selection_policy_version": "select-a",
        "baseline_version": "baseline-a",
        "baseline_change_reason": None,
    }
    manifest.update(overrides)
    return manifest


def _started(
    sequence: int,
    *,
    manifest: dict[str, object],
    compaction_count: int = 0,
    model_call_id: str = "model-call-1",
) -> EventEnvelope:
    return _event(
        sequence,
        EventType.MODEL_STARTED,
        {
            "context_snapshot_ref": "snapshot-1",
            "context_snapshot_hash": "sha256:abc",
            "context_source_versions": manifest,
            "context_budget": {"input_tokens_limit": 4096},
            "compaction_count": compaction_count,
        },
        model_call_id=model_call_id,
    )


def test_empty_events_require_an_explicit_run_id() -> None:
    with pytest.raises(ValueError, match="run_id"):
        rebuild_context_trace([])

    trace = rebuild_context_trace([], run_id=RUN_ID)

    assert trace == ContextTrace(run_id=RUN_ID)
    assert trace.to_dict() == {
        "schema_version": "1.0",
        "run_id": RUN_ID,
        "calls": [],
        "changes": [],
        "recoveries": [],
    }


def test_rebuild_call_and_usage() -> None:
    events = [
        _started(1, manifest=_manifest(fragment_versions={"mem-1": "1"})),
        _event(
            2,
            EventType.MODEL_COMPLETED,
            {"usage": {"input_tokens": 100, "output_tokens": 20}},
            model_call_id="model-call-1",
        ),
    ]

    trace = rebuild_context_trace(events)

    assert len(trace.calls) == 1
    call = trace.calls[0]
    assert call.model_call_id == "model-call-1"
    assert call.event_id == "evt-1"
    assert call.snapshot_ref == "snapshot-1"
    assert call.snapshot_hash == "sha256:abc"
    assert call.step_id == "step-1"
    assert call.compaction_count == 0
    assert dict(call.source_manifest)["fragment_versions"] == {"mem-1": "1"}
    assert dict(call.context_budget or {}) == {"input_tokens_limit": 4096}
    assert dict(call.usage or {}) == {"input_tokens": 100, "output_tokens": 20}
    # The first manifest establishes state; no component delta is claimed.
    assert trace.changes == ()


def test_manifest_delta_covers_added_removed_modified_moved_superseded_unchanged() -> None:
    events = [
        _started(
            1,
            manifest=_manifest(
                fragment_versions={"mem-1": "1", "mem-2": "1", "mem-3": "1"},
            ),
        ),
        _started(
            2,
            manifest=_manifest(
                session_order_version="order-b",
                baseline_version="baseline-b",
                baseline_change_reason="instruction_baseline_changed",
                fragment_versions={"mem-1": "1", "mem-2": "2", "mem-4": "1"},
            ),
            model_call_id="model-call-2",
        ),
    ]

    trace = rebuild_context_trace(events)
    kinds = {change.change_type for change in trace.changes}

    assert {
        ContextChangeType.MOVED,
        ContextChangeType.SUPERSEDED,
        ContextChangeType.UNCHANGED,
        ContextChangeType.MODIFIED,
        ContextChangeType.REMOVED,
        ContextChangeType.ADDED,
    } <= kinds
    by_key = {change.key: change for change in trace.changes}
    assert by_key["session.order"].change_type is ContextChangeType.MOVED
    assert by_key["instruction.baseline"].change_type is ContextChangeType.SUPERSEDED
    assert by_key["instruction.baseline"].reason == "instruction_baseline_changed"
    assert by_key["fragment:mem-1"].change_type is ContextChangeType.UNCHANGED
    assert by_key["fragment:mem-2"].change_type is ContextChangeType.MODIFIED
    assert by_key["fragment:mem-3"].change_type is ContextChangeType.REMOVED
    assert by_key["fragment:mem-4"].change_type is ContextChangeType.ADDED


def test_compaction_and_recovery_boundaries() -> None:
    events = [
        _started(1, manifest=_manifest(fragment_versions={"mem-1": "1"})),
        _event(
            2,
            EventType.CONTEXT_COMPACTION_COMPLETED,
            {
                "operation_id": "compaction-1",
                "strategy": "extractive_summary",
                "entry_count": 3,
                "estimated_tokens_before": 900,
                "estimated_tokens_after": 400,
            },
        ),
        _event(3, EventType.RUN_RECOVERING, {"reason": "process_restart"}),
        _event(4, EventType.RUN_RESUMED, {}),
        _started(5, manifest=_manifest(fragment_versions={"mem-1": "1"}), compaction_count=3),
    ]

    trace = rebuild_context_trace(events)
    records = {change.change_type for change in trace.changes}

    assert ContextChangeType.COMPRESSED in records
    assert ContextChangeType.RESTORED in records
    compressed = next(
        change for change in trace.changes if change.change_type is ContextChangeType.COMPRESSED
    )
    assert compressed.key == "compaction-1"
    assert compressed.reason == "extractive_summary:3"
    assert compressed.before == "900"
    assert compressed.after == "400"
    assert trace.calls[-1].compaction_count == 3
    assert trace.recoveries == (
        ContextRecovery(
            run_id=RUN_ID,
            recovering_event_id="evt-3",
            sequence=3,
            resumed_event_id="evt-4",
        ),
    )


def test_rebuild_filters_foreign_runs_and_orders_by_sequence() -> None:
    events = [
        _event(9, EventType.RUN_RESUMED, {"reason": "run_resumed"}, run_id="other-run"),
        _event(2, EventType.RUN_RECOVERING, {}),
        _event(7, EventType.RUN_RESUMED, {}),
        _started(5, manifest=_manifest(), model_call_id="model-call-1"),
    ]

    trace = rebuild_context_trace(events)
    explicit = rebuild_context_trace(events, run_id=RUN_ID)

    assert explicit.run_id == RUN_ID
    assert [call.event_id for call in explicit.calls] == ["evt-5"]
    assert [recovery.recovering_event_id for recovery in explicit.recoveries] == ["evt-2"]
    assert [recovery.sequence for recovery in explicit.recoveries] == [2]
    assert trace == explicit


def test_trace_and_change_to_dict_are_json_safe() -> None:
    trace = rebuild_context_trace(
        [
            _started(1, manifest=_manifest()),
            _event(
                2,
                EventType.CONTEXT_COMPACTION_COMPLETED,
                {
                    "operation_id": "compaction-1",
                    "strategy": "extractive",
                    "entry_count": 1,
                },
            ),
        ]
    )

    encoded = json.dumps(trace.to_dict())
    decoded = json.loads(encoded)

    assert decoded["run_id"] == RUN_ID
    assert decoded["calls"][0]["snapshot_ref"] == "snapshot-1"
    assert decoded["changes"][0]["change_type"] == "compressed"
    assert (
        ContextChange(
            change_type=ContextChangeType.COMPRESSED,
            key="compaction-1",
            reason="extractive:1",
        ).to_dict()["change_type"]
        == "compressed"
    )
    assert (
        ContextCallTrace(
            model_call_id="model-call-1",
            event_id="evt-1",
            snapshot_ref="snapshot-1",
            snapshot_hash="sha256:abc",
            compaction_count=0,
        ).to_dict()["schema_version"]
        == "1.0"
    )


def test_observation_dto_validation() -> None:
    observation = ContextObservation(
        observation_id="context.build.before:model-call-1",
        point="context.build.before",
        run_id=RUN_ID,
        model_call_id="model-call-1",
        refs=("step-1",),
        estimated_tokens_before=120,
        entry_count=2,
        facts={"call_kind": "main", "history_messages": 2},
    )

    assert observation.point in CONTEXT_OBSERVATION_POINTS
    assert observation.to_dict()["refs"] == ["step-1"]
    assert observation.to_dict()["facts"] == {"call_kind": "main", "history_messages": 2}
    assert set(observation.to_dict()) == {
        "schema_version",
        "observation_id",
        "point",
        "run_id",
        "model_call_id",
        "operation_id",
        "reason",
        "refs",
        "estimated_tokens_before",
        "estimated_tokens_after",
        "entry_count",
        "facts",
    }

    with pytest.raises(ContractValidationError):
        ContextObservation(
            observation_id="context.unknown:model-call-1",
            point="context.unknown",
            run_id=RUN_ID,
        )
    with pytest.raises(ContractValidationError):
        ContextObservation(
            observation_id="context.build.before:1",
            point="context.build.before",
            run_id=RUN_ID,
            reason="contains spaces",
        )
    with pytest.raises(ContractValidationError):
        ContextObservation(
            observation_id="context.build.before:1",
            point="context.build.before",
            run_id=RUN_ID,
            entry_count=-1,
        )
    with pytest.raises(ContractValidationError):
        ContextObservation(
            observation_id="context.build.before:1",
            point="context.build.before",
            run_id=RUN_ID,
            refs=("",),
        )
    with pytest.raises(InvalidJsonValueError):
        ContextObservation(
            observation_id="context.build.before:1",
            point="context.build.before",
            run_id=RUN_ID,
            facts={"raw": object()},
        )


def test_change_kinds_match_contract_section_15_3() -> None:
    assert [kind.value for kind in ContextChangeType] == [
        "added",
        "removed",
        "modified",
        "moved",
        "unchanged",
        "compressed",
        "restored",
        "superseded",
    ]
    assert (
        frozenset(
            {
                "context.build.before",
                "context.projection.after",
                "context.snapshot.created",
                "context.compaction.before",
                "context.compaction.after",
            }
        )
        == CONTEXT_OBSERVATION_POINTS
    )
