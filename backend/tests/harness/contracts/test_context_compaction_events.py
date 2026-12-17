"""C2: context compaction operation contract, projector output, and journal replay."""

from __future__ import annotations

import asyncio
import json

import pytest
from tests.harness.support import FIXED_NOW, make_run_state

from harness_adapters.state.inmemory import InMemoryRunJournal
from harness_core.contracts.codec import ContractValidationError
from harness_core.contracts.compaction import (
    COMPACTION_PAYLOAD_FIELDS,
    CompactionOperation,
    CompactionPhase,
    CompactionStrategy,
    compaction_completed_payload,
    compaction_failed_payload,
    compaction_operation_id,
    compaction_progress_payload,
    compaction_started_payload,
    validate_compaction_payload,
)
from harness_core.contracts.events import EventDurability, EventEnvelope, EventType
from harness_core.contracts.execution import RunStatus
from harness_core.contracts.journal import JournalCommit, JournalError
from harness_core.events.projector import EventProjector

RUN_ID = "run-1"
EXTRACTIVE_ID = compaction_operation_id(
    run_id=RUN_ID,
    strategy=CompactionStrategy.EXTRACTIVE,
    trigger_ref="model-1",
)
LLM_ID = compaction_operation_id(
    run_id=RUN_ID,
    strategy=CompactionStrategy.LLM_SUMMARY,
    trigger_ref="fact-7",
)


def _extractive() -> CompactionOperation:
    return CompactionOperation(
        operation_id=EXTRACTIVE_ID,
        run_id=RUN_ID,
        strategy=CompactionStrategy.EXTRACTIVE,
        ordinal=1,
        trigger_ref="model-1",
    )


def _llm_summary() -> CompactionOperation:
    return CompactionOperation(
        operation_id=LLM_ID,
        run_id=RUN_ID,
        strategy=CompactionStrategy.LLM_SUMMARY,
        ordinal=2,
        trigger_ref="fact-7",
        summary_version=3,
    )


def _state(*, state_version: int, last_durable_sequence: int) -> object:
    return make_run_state(
        run_id=RUN_ID,
        state_version=state_version,
        status=RunStatus.RUNNING,
        last_durable_sequence=last_durable_sequence,
    )


def _run_started() -> EventEnvelope:
    return EventEnvelope(
        event_id="run-started",
        run_id=RUN_ID,
        sequence=1,
        occurred_at=FIXED_NOW,
        event_type=EventType.RUN_STARTED.value,
        payload_type="RunStarted",
        durability=EventDurability.DURABLE_FACT,
        payload={"status": "running"},
    )


def test_operation_id_is_stable_and_scoped_by_run_strategy_trigger() -> None:
    same = compaction_operation_id(
        run_id=RUN_ID,
        strategy=CompactionStrategy.EXTRACTIVE,
        trigger_ref="model-1",
    )
    assert same == EXTRACTIVE_ID
    assert (
        compaction_operation_id(
            run_id="run-2",
            strategy=CompactionStrategy.EXTRACTIVE,
            trigger_ref="model-1",
        )
        != EXTRACTIVE_ID
    )
    assert (
        compaction_operation_id(
            run_id=RUN_ID,
            strategy=CompactionStrategy.LLM_SUMMARY,
            trigger_ref="model-1",
        )
        != EXTRACTIVE_ID
    )
    assert (
        compaction_operation_id(
            run_id=RUN_ID,
            strategy=CompactionStrategy.EXTRACTIVE,
            trigger_ref="model-2",
        )
        != EXTRACTIVE_ID
    )
    # ordinal 只用于排序，不属于身份。
    later_ordinal = CompactionOperation(
        operation_id=EXTRACTIVE_ID,
        run_id=RUN_ID,
        strategy=CompactionStrategy.EXTRACTIVE,
        ordinal=9,
        trigger_ref="model-1",
    )
    assert later_ordinal.operation_id == EXTRACTIVE_ID


def test_operation_round_trips_and_rejects_unknown_fields() -> None:
    operation = _llm_summary()
    assert CompactionOperation.from_dict(operation.to_dict()) == operation
    values = operation.to_dict()
    values["entry_refs"] = ["ref-1"]
    with pytest.raises(ContractValidationError, match="unknown fields"):
        CompactionOperation.from_dict(values)
    with pytest.raises(ContractValidationError, match="summary_version"):
        CompactionOperation(
            operation_id=LLM_ID,
            run_id=RUN_ID,
            strategy=CompactionStrategy.LLM_SUMMARY,
            ordinal=1,
            trigger_ref="fact-7",
        )


@pytest.mark.parametrize(
    "payload",
    [
        compaction_started_payload(_llm_summary(), estimated_tokens_before=128_000, entry_count=12),
        compaction_progress_payload(_llm_summary(), model_call_id="model-9"),
        compaction_completed_payload(
            _llm_summary(),
            estimated_tokens_before=128_000,
            estimated_tokens_after=47_000,
            duration_ms=812,
            entry_count=12,
            model_call_id="model-9",
        ),
        compaction_failed_payload(_llm_summary(), error_code="context_summary_failed"),
    ],
)
def test_payload_builders_only_emit_whitelisted_fields(payload: dict[str, object]) -> None:
    assert set(payload) <= COMPACTION_PAYLOAD_FIELDS
    event_type = (
        EventType.CONTEXT_COMPACTION_STARTED
        if "phase" in payload and payload["phase"] == CompactionPhase.PREPARING
        else EventType.CONTEXT_COMPACTION_COMPLETED
    )
    if "error_code" in payload:
        event_type = EventType.CONTEXT_COMPACTION_FAILED
    elif payload.get("phase") == CompactionPhase.SUMMARIZING:
        event_type = EventType.CONTEXT_COMPACTION_PROGRESS
    validate_compaction_payload(event_type, payload)
    assert "summary" not in payload
    assert "entry_refs" not in payload
    assert "source_refs" not in payload


def test_validate_rejects_content_bearing_and_unknown_fields() -> None:
    base = compaction_started_payload(_extractive())
    forbidden = {
        "summary": "摘要正文",
        "entry_refs": ["session-1:turn-1"],
        "source_refs": [{"kind": "user_input", "ref_id": "input-1"}],
        "tool_output": "raw tool output",
        "prompt": "raw prompt",
        "transcript": "raw transcript",
    }
    for name, value in forbidden.items():
        payload = dict(base)
        payload[name] = value
        with pytest.raises(ContractValidationError, match="unknown fields"):
            validate_compaction_payload(EventType.CONTEXT_COMPACTION_STARTED, payload)


def test_validate_rejects_invalid_shapes() -> None:
    started = compaction_started_payload(_extractive())
    with pytest.raises(ContractValidationError, match="missing compaction payload fields"):
        validate_compaction_payload(
            EventType.CONTEXT_COMPACTION_STARTED,
            {key: value for key, value in started.items() if key != "operation_id"},
        )
    with pytest.raises(ContractValidationError, match="missing compaction payload fields"):
        validate_compaction_payload(
            EventType.CONTEXT_COMPACTION_STARTED,
            {key: value for key, value in started.items() if key != "phase"},
        )
    bad_phase = dict(started)
    bad_phase["phase"] = CompactionPhase.SUMMARIZING.value
    with pytest.raises(ContractValidationError, match="requires phase preparing"):
        validate_compaction_payload(EventType.CONTEXT_COMPACTION_STARTED, bad_phase)
    bad_ordinal = dict(started)
    bad_ordinal["ordinal"] = 0
    with pytest.raises(ContractValidationError, match="ordinal"):
        validate_compaction_payload(EventType.CONTEXT_COMPACTION_STARTED, bad_ordinal)
    bad_tokens = compaction_completed_payload(_extractive(), estimated_tokens_after=47_000)
    bad_tokens["estimated_tokens_after"] = -1
    with pytest.raises(ContractValidationError, match="estimated_tokens_after"):
        validate_compaction_payload(EventType.CONTEXT_COMPACTION_COMPLETED, bad_tokens)
    with pytest.raises((ContractValidationError, ValueError), match="CompactionStrategy"):
        validate_compaction_payload(
            EventType.CONTEXT_COMPACTION_COMPLETED,
            {**compaction_completed_payload(_extractive()), "strategy": "vector-v9"},
        )
    with pytest.raises(ContractValidationError, match="missing compaction payload fields"):
        validate_compaction_payload(
            EventType.CONTEXT_COMPACTION_FAILED,
            {"operation_id": EXTRACTIVE_ID, "strategy": "extractive-v1", "ordinal": 1},
        )


def test_projector_maps_all_four_lifecycle_events() -> None:
    projector = EventProjector()
    operation = _llm_summary()
    started = projector.context_compaction_started(
        event_id="cmp-started",
        operation=operation,
        sequence=1,
        occurred_at=FIXED_NOW,
    )
    progress = projector.context_compaction_progress(
        event_id="cmp-progress",
        operation=operation,
        sequence=2,
        occurred_at=FIXED_NOW,
        model_call_id="model-9",
    )
    completed = projector.context_compaction_completed(
        event_id="cmp-completed",
        operation=operation,
        sequence=3,
        occurred_at=FIXED_NOW,
        estimated_tokens_before=128_000,
        estimated_tokens_after=47_000,
        duration_ms=812,
        entry_count=12,
        model_call_id="model-9",
    )
    failed = projector.context_compaction_failed(
        event_id="cmp-failed",
        operation=operation,
        sequence=4,
        occurred_at=FIXED_NOW,
        error_code="context_summary_failed",
        model_call_id="model-9",
    )
    assert [event.event_type for event in (started, progress, completed, failed)] == [
        EventType.CONTEXT_COMPACTION_STARTED.value,
        EventType.CONTEXT_COMPACTION_PROGRESS.value,
        EventType.CONTEXT_COMPACTION_COMPLETED.value,
        EventType.CONTEXT_COMPACTION_FAILED.value,
    ]
    assert [event.payload_type for event in (started, progress, completed, failed)] == [
        "ContextCompactionStarted",
        "ContextCompactionProgress",
        "ContextCompactionCompleted",
        "ContextCompactionFailed",
    ]
    assert all(
        event.durability is EventDurability.DURABLE_FACT
        for event in (started, progress, completed, failed)
    )
    assert all(event.run_id == RUN_ID for event in (started, progress, completed, failed))
    assert progress.payload["phase"] == CompactionPhase.SUMMARIZING.value
    assert progress.model_call_id == "model-9"
    assert completed.payload["estimated_tokens_before"] == 128_000
    assert completed.payload["estimated_tokens_after"] == 47_000
    assert completed.payload["duration_ms"] == 812
    assert failed.payload["error_code"] == "context_summary_failed"
    assert "entry_refs" not in started.payload
    assert "trigger_ref" not in started.payload


def test_journal_commits_and_replays_compaction_events_in_sequence() -> None:
    journal = InMemoryRunJournal()
    projector = EventProjector()
    operation = _llm_summary()

    async def scenario() -> None:
        await journal.commit(
            JournalCommit(
                run_id=RUN_ID,
                expected_state_version=0,
                new_state=_state(state_version=1, last_durable_sequence=1),
                events=(_run_started(),),
            )
        )
        lifecycle = (
            projector.context_compaction_started(
                event_id="cmp-started",
                operation=operation,
                sequence=2,
                occurred_at=FIXED_NOW,
                step_id="step-1",
                model_call_id="model-9",
            ),
            projector.context_compaction_progress(
                event_id="cmp-progress",
                operation=operation,
                sequence=3,
                occurred_at=FIXED_NOW,
                step_id="step-1",
                model_call_id="model-9",
            ),
            projector.context_compaction_completed(
                event_id="cmp-completed",
                operation=operation,
                sequence=4,
                occurred_at=FIXED_NOW,
                step_id="step-1",
                model_call_id="model-9",
                estimated_tokens_before=128_000,
                estimated_tokens_after=47_000,
                duration_ms=812,
                entry_count=12,
            ),
        )
        await journal.commit(
            JournalCommit(
                run_id=RUN_ID,
                expected_state_version=1,
                new_state=_state(state_version=2, last_durable_sequence=4),
                events=lifecycle,
            )
        )
        events = await journal.list_events(RUN_ID)
        assert [event.event_id for event in events] == [
            "run-started",
            "cmp-started",
            "cmp-progress",
            "cmp-completed",
        ]
        sequences = [event.sequence for event in events if event.sequence is not None]
        assert sequences == sorted(sequences)
        # 跨进程/SSE 只传 to_dict：往返后 event_id、payload 与白名单不变。
        round_tripped = tuple(
            EventEnvelope.from_dict(json.loads(json.dumps(event.to_dict()))) for event in events
        )
        assert round_tripped == events
        compaction_ids = [
            event.event_id
            for event in round_tripped
            if event.event_type.startswith("context.compaction.")
        ]
        assert compaction_ids == ["cmp-started", "cmp-progress", "cmp-completed"]
        # 重放同一批事件并用 event_id 去重不会产生重复行。
        replayed: dict[str, EventEnvelope] = {}
        for event in (*round_tripped, *round_tripped):
            replayed[event.event_id] = event
        assert tuple(replayed.values()) == events

    asyncio.run(scenario())

    # 同一 operation 的重复 durable 事件不在 Journal 中重复追加。
    async def duplicate_scenario() -> None:
        with pytest.raises(JournalError, match="duplicate event_id"):
            await journal.commit(
                JournalCommit(
                    run_id=RUN_ID,
                    expected_state_version=2,
                    new_state=_state(state_version=3, last_durable_sequence=5),
                    events=(
                        projector.context_compaction_failed(
                            event_id="cmp-completed",
                            operation=operation,
                            sequence=5,
                            occurred_at=FIXED_NOW,
                            error_code="context_summary_failed",
                        ),
                    ),
                )
            )
        assert len(await journal.list_events(RUN_ID)) == 4

    asyncio.run(duplicate_scenario())


def test_sse_reconnect_replays_only_missing_durable_events() -> None:
    """Fake event stream: page refresh / reconnect resumes from after_sequence."""

    journal = InMemoryRunJournal()
    projector = EventProjector()
    operation = _extractive()

    async def scenario() -> None:
        await journal.commit(
            JournalCommit(
                run_id=RUN_ID,
                expected_state_version=0,
                new_state=_state(state_version=1, last_durable_sequence=1),
                events=(_run_started(),),
            )
        )
        await journal.commit(
            JournalCommit(
                run_id=RUN_ID,
                expected_state_version=1,
                new_state=_state(state_version=2, last_durable_sequence=3),
                events=(
                    projector.context_compaction_started(
                        event_id="cmp-started",
                        operation=operation,
                        sequence=2,
                        occurred_at=FIXED_NOW,
                    ),
                    projector.context_compaction_completed(
                        event_id="cmp-completed",
                        operation=operation,
                        sequence=3,
                        occurred_at=FIXED_NOW,
                        estimated_tokens_after=47_000,
                        entry_count=3,
                    ),
                ),
            )
        )
        events = await journal.list_events(RUN_ID)
        stream = [
            json.loads(json.dumps(event.to_dict()))
            for event in events
            if event.event_type.startswith("context.compaction.")
        ]
        # 页面刷新：客户端从 after_sequence=0 全量重放 durable 事件。
        refreshed = [EventEnvelope.from_dict(item) for item in stream if item["sequence"] > 0]
        assert [event.sequence for event in refreshed] == [2, 3]
        # 断线在 after_sequence=2 之后重连：只补发缺失事件，不重复已见事件。
        resumed = [EventEnvelope.from_dict(item) for item in stream if item["sequence"] > 2]
        assert [event.event_id for event in resumed] == ["cmp-completed"]
        # 消费者按 event_id 合并两次投递：行集合唯一，最终为终态。
        merged: dict[str, EventEnvelope] = {}
        for event in (*refreshed, *resumed):
            merged[event.event_id] = event
        assert sorted(merged) == ["cmp-completed", "cmp-started"]
        assert merged["cmp-completed"].event_type == (EventType.CONTEXT_COMPACTION_COMPLETED.value)

    asyncio.run(scenario())


def test_journal_rejects_duplicate_event_id_within_one_commit() -> None:
    journal = InMemoryRunJournal()
    projector = EventProjector()
    operation = _extractive()
    event = projector.context_compaction_completed(
        event_id="cmp-completed",
        operation=operation,
        sequence=2,
        occurred_at=FIXED_NOW,
        estimated_tokens_after=47_000,
    )

    async def scenario() -> None:
        await journal.commit(
            JournalCommit(
                run_id=RUN_ID,
                expected_state_version=0,
                new_state=_state(state_version=1, last_durable_sequence=1),
                events=(_run_started(),),
            )
        )
        with pytest.raises(ContractValidationError, match="duplicate event_id in commit"):
            await journal.commit(
                JournalCommit(
                    run_id=RUN_ID,
                    expected_state_version=1,
                    new_state=_state(state_version=2, last_durable_sequence=2),
                    events=(event, event),
                )
            )

    asyncio.run(scenario())
