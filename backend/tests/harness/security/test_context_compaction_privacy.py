"""C2 privacy: compaction events expose only opaque lifecycle metadata."""

from __future__ import annotations

import json
from typing import Any

import pytest
from tests.harness.support import FIXED_NOW, make_context

from harness_core.context.builder import ContextBuilder
from harness_core.contracts.codec import MAX_EVENT_PAYLOAD_BYTES, payload_size
from harness_core.contracts.compaction import (
    COMPACTION_PAYLOAD_FIELDS,
    CompactionOperation,
    CompactionStrategy,
    compaction_completed_payload,
    compaction_failed_payload,
    compaction_operation_id,
    compaction_progress_payload,
    compaction_started_payload,
    validate_compaction_payload,
)
from harness_core.contracts.context import (
    ContextMessage,
    MessageRole,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.events import (
    EventDurability,
    EventEnvelope,
    EventType,
    SensitivePayloadError,
)
from harness_core.events.projector import EventProjector

RUN_ID = "run-privacy-1"
CANARY_SUMMARY = "CANARY-SUMMARY-BODY-MUST-NOT-LEAK"
CANARY_TRANSCRIPT = "CANARY-TRANSCRIPT-MUST-NOT-LEAK"
CANARY_REF = "session-privacy-1:turn-7"


def _operation() -> CompactionOperation:
    return CompactionOperation(
        operation_id=compaction_operation_id(
            run_id=RUN_ID,
            strategy=CompactionStrategy.LLM_SUMMARY,
            trigger_ref="fact-privacy-7",
        ),
        run_id=RUN_ID,
        strategy=CompactionStrategy.LLM_SUMMARY,
        ordinal=1,
        trigger_ref="fact-privacy-7",
        summary_version=2,
    )


def _events() -> tuple[EventEnvelope, ...]:
    projector = EventProjector()
    operation = _operation()
    return (
        projector.context_compaction_started(
            event_id="compaction-started",
            operation=operation,
            sequence=1,
            occurred_at=FIXED_NOW,
            estimated_tokens_before=128_000,
            entry_count=12,
        ),
        projector.context_compaction_progress(
            event_id="compaction-progress",
            operation=operation,
            sequence=2,
            occurred_at=FIXED_NOW,
            model_call_id="model-privacy-9",
        ),
        projector.context_compaction_completed(
            event_id="compaction-completed",
            operation=operation,
            sequence=3,
            occurred_at=FIXED_NOW,
            estimated_tokens_before=128_000,
            estimated_tokens_after=47_000,
            duration_ms=812,
            entry_count=12,
            model_call_id="model-privacy-9",
        ),
        projector.context_compaction_failed(
            event_id="compaction-failed",
            operation=operation,
            sequence=4,
            occurred_at=FIXED_NOW,
            error_code="context_summary_failed",
        ),
    )


def test_payload_whitelist_rejects_content_bearing_fields() -> None:
    base = compaction_started_payload(_operation())
    content_fields = {
        "summary": CANARY_SUMMARY,
        "summary_text": CANARY_SUMMARY,
        "transcript": CANARY_TRANSCRIPT,
        "entry_refs": [CANARY_REF],
        "source_refs": [{"kind": "user_input", "ref_id": CANARY_REF}],
        "prompt": "system prompt with " + CANARY_SUMMARY,
        "reasoning": CANARY_SUMMARY,
        "provider_payload": {"raw": CANARY_TRANSCRIPT},
    }
    for name, value in content_fields.items():
        payload = dict(base)
        payload[name] = value
        with pytest.raises(Exception) as caught:
            validate_compaction_payload(EventType.CONTEXT_COMPACTION_STARTED, payload)
        assert name in str(caught.value) or "unknown fields" in str(caught.value)


def test_projected_events_serialize_without_canaries_or_raw_payloads() -> None:
    events = _events()
    wire = json.dumps([event.to_dict() for event in events], ensure_ascii=False)
    assert "CANARY" not in wire
    assert CANARY_SUMMARY not in wire
    assert CANARY_TRANSCRIPT not in wire
    assert CANARY_REF not in wire
    assert "entry_refs" not in wire
    assert "source_refs" not in wire
    assert "summary_text" not in wire
    for event in events:
        assert event.durability is EventDurability.DURABLE_FACT
        assert set(event.payload) <= COMPACTION_PAYLOAD_FIELDS
        assert payload_size(event.payload) <= MAX_EVENT_PAYLOAD_BYTES
        for value in event.payload.values():
            assert isinstance(value, (str, int, bool)) or value is None


def test_event_envelope_remains_a_sensitive_key_firewall() -> None:
    operation = _operation()
    for key in ("reasoning", "reasoning_content", "api_key", "authorization", "provider_payload"):
        with pytest.raises(SensitivePayloadError):
            EventEnvelope(
                event_id="compaction-with-secret",
                run_id=RUN_ID,
                sequence=1,
                occurred_at=FIXED_NOW,
                event_type=EventType.CONTEXT_COMPACTION_STARTED.value,
                payload_type="ContextCompactionStarted",
                durability=EventDurability.DURABLE_FACT,
                payload={"operation_id": operation.operation_id, key: CANARY_SUMMARY},
            )


def test_trigger_ref_must_be_an_opaque_identifier_not_content() -> None:
    # operation_id 是公开投影，只允许嵌入已提交事实/调用的 id；本测试固定这一约定。
    assert "fact-privacy-7" in _operation().operation_id
    for payload in (
        compaction_started_payload(_operation()),
        compaction_progress_payload(_operation(), model_call_id="model-privacy-9"),
        compaction_completed_payload(
            _operation(),
            estimated_tokens_before=128_000,
            estimated_tokens_after=47_000,
        ),
        compaction_failed_payload(_operation(), error_code="context_summary_failed"),
    ):
        assert "trigger_ref" not in payload
        assert "run_id" not in payload
        assert "summary_version" in payload or payload.get("error_code") is None


# ---- Ctx-P5：确定性压缩元数据只暴露不可见原文的验证引用（L1 Snip / L3 Collapse）。----

P5_CANARY = "CANARY-P5-ORIGINAL-BODY-MUST-NOT-LEAK"


class _NoopCompactor:
    policy_version = "noop-v1"

    def compact(self, content: str) -> str:
        return content


def _p5_builder(limit: int) -> ContextBuilder:
    return ContextBuilder("Policy", limit, 256, compactor=_NoopCompactor())


def _p5_memory() -> tuple[Any, ...]:
    return (
        ContextMessage(
            role=MessageRole.USER,
            content=f"memory 0 {P5_CANARY} " + "m" * 600,
            trust=TrustLabel.UNTRUSTED_DATA,
            source=SourceRef(kind=SourceKind.MEMORY, ref_id="memory:0"),
        ),
    )


def _p5_build(limit: int, **kwargs: Any) -> Any:
    return _p5_builder(limit).build(
        execution_context=make_context(),
        model_call_id="model-privacy-5",
        user_text="继续当前任务",
        user_ref="user-input",
        **kwargs,
    )


def test_compaction_metadata_carries_only_opaque_references() -> None:
    snapshot = _p5_build(1500, memory_candidates=_p5_memory())
    assert snapshot.truncation_actions == ("snip-v1:memory:0",)
    compaction = snapshot.to_dict()["build_metadata"]["compaction"]
    wire = json.dumps(compaction, ensure_ascii=False, sort_keys=True)
    assert P5_CANARY not in wire
    assert "m" * 100 not in wire
    assert payload_size(compaction) <= MAX_EVENT_PAYLOAD_BYTES

    (entry,) = compaction["original_index"]["entries"]
    assert set(entry) == {
        "schema_version",
        "compressed_ref",
        "original_refs",
        "scope",
        "content_type",
        "strategy",
        "strategy_version",
        "chain_depth",
        "coverage",
        "original_char_count",
    }
    assert entry["original_refs"] == ["memory:0"]
    assert entry["chain_depth"] == 0
    assert len(json.dumps(entry, ensure_ascii=False)) <= 512


def test_destructive_fallback_emits_no_index_and_no_original_text() -> None:
    history = tuple(
        ContextMessage(
            role=MessageRole.USER if index % 2 == 0 else MessageRole.ASSISTANT,
            content=f"turn {index} {P5_CANARY} " + "t" * 4000,
            trust=TrustLabel.UNTRUSTED_DATA,
            source=SourceRef(kind=SourceKind.SESSION_HISTORY, ref_id=f"history:{index}"),
        )
        for index in range(24)
    )
    snapshot = _p5_build(900, history=history)
    wire = json.dumps(snapshot.to_dict()["build_metadata"], ensure_ascii=False, sort_keys=True)
    assert P5_CANARY not in wire
    assert "compaction" not in snapshot.build_metadata
    # 破坏性回退只保留被排除来源的标识符，不保留不可验证的"已索引"声明。
    assert len(snapshot.excluded_refs) == 24
    assert all(isinstance(ref, str) for ref in snapshot.excluded_refs)
    assert all(P5_CANARY not in ref for ref in snapshot.excluded_refs)
