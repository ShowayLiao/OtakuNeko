"""Run Inspector P4：模型调用 Usage 详情（token 计数）的安全投影。

覆盖两层：
1. ``run_inspector_contract`` 的事件白名单与 provider_usage 投影（纯函数）；
2. ``RunInspectorService.snapshot`` 把 completed/failed model 事件的 usage、
   call_kind、attempt 装配进 TraceOperation.facts 与 TraceEvent.data。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from tests.harness.integration.test_run_inspector import (
    InspectorHarness,
    _event,
    _operations,
)

from harness_core.contracts.events import EventType
from harness_core.contracts.execution import RunStatus
from harness_host.run_inspector_contract import (
    PROVIDER_USAGE_KEYS,
    USAGE_KEYS,
    safe_event_data,
    safe_model_attempt,
    safe_model_call_kind,
    safe_provider_usage,
)

_SAFE_PROVIDER_USAGE = {
    "prompt_tokens": 100,
    "completion_tokens": 20,
    "total_tokens": 120,
    "prompt_tokens_details.cached_tokens": 40,
    "prompt_tokens_details.cache_write_tokens": 10,
    "prompt_cache_miss_tokens": 50,
    "completion_tokens_details.reasoning_tokens": 5,
}

_HOSTILE_PROVIDER_USAGE = {
    "prompt_tokens": 100,
    "completion_tokens": 20,
    "total_tokens": 120,
    "prompt_tokens_details": {
        "cached_tokens": 40,
        "audio_tokens": 9,
        "raw": "free text detail",
    },
    "prompt_tokens_details.cache_write_tokens": 10,
    "prompt_cache_miss_tokens": 50,
    "completion_tokens_details": {"reasoning_tokens": 5},
    "cost_usd_micros": 70,
    "headers": {"authorization": "Bearer secret"},
    "note": "provider said hello",
    "raw_response": "raw provider text",
}

# Envelope 构造受 ``assert_safe_public_payload`` 兜底：不能携带敏感键名
# （authorization/raw_response/provider_payload 等）。事件级测试用「非敏感但
# 不在白名单」的键验证丢弃行为；真正的密钥/错误体过滤由纯函数测试覆盖。
_EVENT_PROVIDER_USAGE = {
    "prompt_tokens": 100,
    "completion_tokens": 20,
    "total_tokens": 120,
    "prompt_tokens_details": {
        "cached_tokens": 40,
        "cache_write_tokens": 10,
        "audio_tokens": 9,
        "raw_text": "free text detail",
    },
    "prompt_cache_miss_tokens": 50,
    "completion_tokens_details": {"reasoning_tokens": 5},
    "prompt_cache_hit_tokens": -1,
    "cached_tokens": 7,
    "cost_usd_micros": 70,
    "note": "provider said hello",
}


def test_usage_and_provider_usage_allowlists_are_token_only() -> None:
    assert "total_tokens" in USAGE_KEYS
    assert set(_SAFE_PROVIDER_USAGE) <= PROVIDER_USAGE_KEYS
    assert len(PROVIDER_USAGE_KEYS) == 9
    assert not {"cost_usd_micros", "headers", "error_body", "raw_response"} & PROVIDER_USAGE_KEYS


def test_safe_provider_usage_flattens_nested_and_drops_non_token_values() -> None:
    assert safe_provider_usage(_HOSTILE_PROVIDER_USAGE) == _SAFE_PROVIDER_USAGE
    assert safe_provider_usage(
        {
            "prompt_tokens": 5,
            "total_tokens": -5,
            "completion_tokens": "7",
            "prompt_cache_hit_tokens": True,
            "prompt_tokens_details": {"cached_tokens": 3, "audio_tokens": 2},
            "cost_usd_micros": 9,
            "note": "free text",
            "usage_details": {"prompt_tokens": 2},
        }
    ) == {"prompt_tokens": 5, "prompt_tokens_details.cached_tokens": 3}
    assert safe_provider_usage("raw response text") is None
    assert safe_provider_usage({"note": "nothing publishable"}) is None
    assert safe_provider_usage(None) is None


def test_model_call_kind_and_attempt_are_bounded() -> None:
    assert safe_model_call_kind("conversation") == "conversation"
    assert safe_model_call_kind("summarization") == "summarization"
    assert safe_model_call_kind("free-text-kind") is None
    assert safe_model_call_kind(3) is None
    assert safe_model_attempt(1) == 1
    assert safe_model_attempt(1_000) == 1_000
    assert safe_model_attempt(0) is None
    assert safe_model_attempt(1_001) is None
    assert safe_model_attempt(True) is None
    assert safe_model_attempt("2") is None


def test_completed_event_exposes_token_usage_without_provider_text() -> None:
    envelope = _event(
        5,
        EventType.MODEL_COMPLETED,
        {
            "model_call_id": "mc-1",
            "call_kind": "conversation",
            "attempt": 2,
            "decision": "final",
            "finish_reason": "stop",
            "latency_ms": 12,
            "first_token_latency_ms": 4,
            "usage_source": "provider",
            "usage_complete": True,
            "usage": {
                "input_tokens": 100,
                "output_tokens": 20,
                "total_tokens": 120,
                "cache_read_tokens": 40,
                "cache_write_tokens": 10,
                "cache_miss_tokens": 50,
                "reasoning_tokens": 5,
                "provider_usage": _EVENT_PROVIDER_USAGE,
            },
            "prompt": "raw prompt text",
            "message": "free text message",
        },
    )
    data = safe_event_data(envelope)
    assert data["usage"] == {
        "input_tokens": 100,
        "output_tokens": 20,
        "total_tokens": 120,
        "cache_read_tokens": 40,
        "cache_write_tokens": 10,
        "cache_miss_tokens": 50,
        "reasoning_tokens": 5,
    }
    assert data["provider_usage"] == _SAFE_PROVIDER_USAGE
    assert data["call_kind"] == "conversation"
    assert data["attempt"] == 2
    assert data["decision_kind"] == "final"
    assert data["first_token_latency_ms"] == 4
    assert data["usage_complete"] is True
    assert "prompt" not in data
    assert "message" not in data
    assert "cached_tokens" not in data
    serialized = json.dumps(data)
    for forbidden in ("free text detail", "provider said hello", "audio_tokens"):
        assert forbidden not in serialized


def test_completed_event_rejects_out_of_range_attempt_and_unknown_call_kind() -> None:
    envelope = _event(
        5,
        EventType.MODEL_COMPLETED,
        {
            "model_call_id": "mc-1",
            "call_kind": "made-up-kind",
            "attempt": 0,
            "decision": {"kind": "final"},
            "usage": {"input_tokens": 10, "total_tokens": -10, "provider_usage": "raw"},
        },
    )
    data = safe_event_data(envelope)
    assert "call_kind" not in data
    assert "attempt" not in data
    assert data["decision_kind"] == "final"
    assert data["usage"] == {"input_tokens": 10}
    assert "provider_usage" not in data


def test_failed_event_exposes_safe_usage_and_never_error_body() -> None:
    envelope = _event(
        4,
        EventType.MODEL_FAILED,
        {
            "model_call_id": "mc-fail",
            "error_code": "provider_unavailable",
            "call_kind": "approval_review",
            "attempt": 1,
            "usage_source": "derived",
            "usage_complete": False,
            "context_snapshot_ref": "ctx-9",
            "usage": {
                "input_tokens": 50,
                "output_tokens": 0,
                "total_tokens": 50,
                "provider_usage": {
                    "prompt_tokens": 50,
                    "completion_tokens": 0,
                    "total_tokens": 50,
                    "error_body": "provider error body",
                },
            },
            "provider_response": "raw provider error",
            "frames": 12,
            "message": "free text",
        },
    )
    data = safe_event_data(envelope)
    assert data["error_code"] == "provider_unavailable"
    assert data["usage"] == {"input_tokens": 50, "output_tokens": 0, "total_tokens": 50}
    assert data["provider_usage"] == {
        "prompt_tokens": 50,
        "completion_tokens": 0,
        "total_tokens": 50,
    }
    assert data["usage_source"] == "derived"
    assert data["usage_complete"] is False
    assert data["context_snapshot_ref"] == "ctx-9"
    assert data["call_kind"] == "approval_review"
    assert data["attempt"] == 1
    assert "provider_response" not in data
    assert "frames" not in data
    assert "message" not in data
    serialized = json.dumps(data)
    assert "provider error body" not in serialized
    assert "raw provider error" not in serialized


def test_model_started_event_exposes_call_kind_and_attempt() -> None:
    envelope = _event(
        2,
        EventType.MODEL_STARTED,
        {
            "model_call_id": "mc-1",
            "call_kind": "subagent",
            "attempt": 3,
            "context_snapshot_ref": "ctx-1",
        },
    )
    data = safe_event_data(envelope)
    assert data["call_kind"] == "subagent"
    assert data["attempt"] == 3
    assert data["context_snapshot_ref"] == "ctx-1"


def test_snapshot_model_completed_facts_carry_usage_details(tmp_path: Path) -> None:
    async def scenario() -> None:
        harness = InspectorHarness(tmp_path)
        await harness.start_run()
        await harness.commit(
            "run-1",
            version=2,
            last_sequence=2,
            events=(
                _event(
                    2,
                    EventType.MODEL_STARTED,
                    {
                        "model_call_id": "mc-usage",
                        "call_kind": "summarization",
                        "attempt": 2,
                        "context_snapshot_ref": "ctx-usage",
                        "context_snapshot_hash": "hash-usage",
                        "compaction_count": 1,
                    },
                ),
            ),
        )
        await harness.commit(
            "run-1",
            version=3,
            last_sequence=3,
            events=(
                _event(
                    3,
                    EventType.MODEL_COMPLETED,
                    {
                        "model_call_id": "mc-usage",
                        "call_kind": "summarization",
                        "attempt": 2,
                        "decision": "final",
                        "finish_reason": "stop",
                        "latency_ms": 12,
                        "first_token_latency_ms": 4,
                        "usage_source": "provider",
                        "usage_complete": True,
                        "usage": {
                            "input_tokens": 100,
                            "output_tokens": 20,
                            "total_tokens": 120,
                            "cache_read_tokens": 40,
                            "cache_write_tokens": 10,
                            "cache_miss_tokens": 50,
                            "reasoning_tokens": 5,
                            "provider_usage": _EVENT_PROVIDER_USAGE,
                        },
                    },
                ),
            ),
        )
        await harness.commit(
            "run-1",
            version=4,
            last_sequence=4,
            status=RunStatus.SUCCEEDED,
            events=(_event(4, EventType.RUN_COMPLETED, {"status": "succeeded"}),),
        )
        snapshot = await harness.inspector.snapshot(
            harness.user,
            session_id=harness.session_id,
            run_id="run-1",
        )
        model = _operations(snapshot)["model:run-1:mc-usage"]
        assert model.execution_state == "completed"
        facts = model.facts
        assert facts is not None
        assert facts["usage"] == {
            "input_tokens": 100,
            "output_tokens": 20,
            "total_tokens": 120,
            "cache_read_tokens": 40,
            "cache_write_tokens": 10,
            "cache_miss_tokens": 50,
            "reasoning_tokens": 5,
        }
        assert facts["provider_usage"] == _SAFE_PROVIDER_USAGE
        assert facts["call_kind"] == "summarization"
        assert facts["attempt"] == 2
        assert facts["first_token_latency_ms"] == 4
        assert facts["decision_kind"] == "final"
        serialized = json.dumps(facts)
        assert "cost_usd_micros" not in serialized
        assert "free text detail" not in serialized
        assert "provider said hello" not in serialized

        completed = next(
            event
            for event in snapshot.events
            if event.event_type == EventType.MODEL_COMPLETED.value
        )
        assert completed.data["usage"] == facts["usage"]
        assert completed.data["provider_usage"] == _SAFE_PROVIDER_USAGE
        assert completed.data["call_kind"] == "summarization"
        assert completed.data["attempt"] == 2

    asyncio.run(scenario())


def test_snapshot_model_failed_facts_carry_safe_usage(tmp_path: Path) -> None:
    async def scenario() -> None:
        harness = InspectorHarness(tmp_path)
        await harness.start_run()
        await harness.commit(
            "run-1",
            version=2,
            last_sequence=2,
            events=(
                _event(
                    2,
                    EventType.MODEL_FAILED,
                    {
                        "model_call_id": "mc-fail",
                        "error_code": "provider_unavailable",
                        "call_kind": "approval_review",
                        "attempt": 3,
                        "usage_source": "derived",
                        "usage_complete": False,
                        "context_snapshot_ref": "ctx-fail",
                        "usage": {
                            "input_tokens": 30,
                            "output_tokens": 0,
                            "total_tokens": 30,
                            "provider_usage": {
                                "prompt_tokens": 30,
                                "completion_tokens": 0,
                                "total_tokens": 30,
                                "error_body": "provider error body",
                            },
                        },
                        "provider_response": "raw provider error",
                        "frames": 12,
                    },
                ),
            ),
        )
        await harness.commit(
            "run-1",
            version=3,
            last_sequence=3,
            status=RunStatus.FAILED,
            events=(
                _event(
                    3,
                    EventType.RUN_FAILED,
                    {"status": "failed", "error_code": "model_not_available"},
                ),
            ),
        )
        snapshot = await harness.inspector.snapshot(
            harness.user,
            session_id=harness.session_id,
            run_id="run-1",
        )
        model = _operations(snapshot)["model:run-1:mc-fail"]
        assert model.execution_state == "failed"
        assert model.safe_code == "provider_unavailable"
        facts = model.facts
        assert facts is not None
        assert facts["usage"] == {"input_tokens": 30, "output_tokens": 0, "total_tokens": 30}
        assert facts["provider_usage"] == {
            "prompt_tokens": 30,
            "completion_tokens": 0,
            "total_tokens": 30,
        }
        assert facts["usage_source"] == "derived"
        assert facts["usage_complete"] is False
        assert facts["context_snapshot_ref"] == "ctx-fail"
        assert facts["call_kind"] == "approval_review"
        assert facts["attempt"] == 3
        serialized = json.dumps(facts)
        assert "provider error body" not in serialized
        assert "raw provider error" not in serialized

    asyncio.run(scenario())
