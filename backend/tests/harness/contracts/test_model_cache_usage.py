from __future__ import annotations

from types import SimpleNamespace

import pytest

from harness_adapters.model.chat_completions import ChatCompletionsModelGateway
from harness_adapters.model.errors import ProviderProtocolError
from harness_core.contracts.codec import ContractValidationError
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelCompleted,
    ModelDecision,
    ModelResponse,
    ModelStreamEvent,
    ModelUsage,
)
from harness_core.observability.metrics import project_run_metrics


def _event(event_type: str, payload: dict[str, object] | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        event_type=event_type,
        payload={} if payload is None else payload,
        occurred_at="2026-11-18T00:00:00Z",
    )


def _outcome(*events: SimpleNamespace) -> SimpleNamespace:
    return SimpleNamespace(
        state=SimpleNamespace(run_id="run-1", status=SimpleNamespace(value="completed")),
        steps=(),
        events=events,
    )


def test_model_usage_cache_breakdown_and_cost_round_trip() -> None:
    usage = ModelUsage(
        input_tokens=100,
        output_tokens=12,
        cache_read_tokens=20,
        cache_write_tokens=5,
        cache_miss_tokens=75,
        cost_usd_micros=321,
    )

    assert usage.to_dict() == {
        "input_tokens": 100,
        "output_tokens": 12,
        "cache_read_tokens": 20,
        "cache_write_tokens": 5,
        "cache_miss_tokens": 75,
        "reasoning_tokens": None,
        "cost_usd_micros": 321,
    }
    assert ModelUsage.from_dict(usage.to_dict()) == usage
    assert ModelUsage.from_dict({"input_tokens": 9, "output_tokens": 1}).cache_read_tokens is None


@pytest.mark.parametrize(
    "field",
    [
        "cache_read_tokens",
        "cache_write_tokens",
        "cache_miss_tokens",
        "reasoning_tokens",
        "cost_usd_micros",
    ],
)
def test_model_usage_rejects_negative_optional_counts(field: str) -> None:
    with pytest.raises(ContractValidationError):
        ModelUsage(**{field: -1})


@pytest.mark.parametrize(
    "usage_fields",
    [
        {"input_tokens": 80, "cache_read_tokens": 81},
        {"input_tokens": 80, "cache_write_tokens": 81},
        {"input_tokens": 80, "cache_miss_tokens": 81},
        {
            "input_tokens": 80,
            "cache_read_tokens": 40,
            "cache_write_tokens": 25,
            "cache_miss_tokens": 16,
        },
    ],
)
def test_model_usage_rejects_cache_breakdown_larger_than_input(
    usage_fields: dict[str, int],
) -> None:
    with pytest.raises(ContractValidationError):
        ModelUsage(**usage_fields)


def test_model_response_round_trips_first_token_latency() -> None:
    response = ModelResponse(
        model_call_id="model-call-1",
        provider_id="provider-1",
        model_id="model-1",
        decision=ModelDecision(
            kind=DecisionKind.FINAL,
            final=FinalAnswer(disposition=Disposition.ANSWERED, content="ok"),
        ),
        finish_reason=FinishReason.STOP,
        usage=ModelUsage(input_tokens=100, output_tokens=2),
        latency_ms=42,
        first_token_latency_ms=11,
    )

    assert ModelResponse.from_dict(response.to_dict()) == response


def test_run_metrics_sum_breakdowns_without_double_counting_cache_writes() -> None:
    usage = ModelUsage(
        input_tokens=100,
        output_tokens=12,
        cache_read_tokens=20,
        cache_write_tokens=5,
        cache_miss_tokens=75,
        cost_usd_micros=321,
    )
    metrics = project_run_metrics(
        _outcome(
            _event("model.started", {"compaction_count": 2}),
            _event(
                "model.completed",
                {
                    "usage": usage.to_dict(),
                    "latency_ms": 42,
                    "first_token_latency_ms": 11,
                },
            ),
        )
    )

    assert metrics.model_calls == 1
    assert metrics.input_tokens == 100
    assert metrics.cache_read_tokens == 20
    assert metrics.cache_write_tokens == 5
    assert metrics.cache_miss_tokens == 75
    assert metrics.model_latency_ms_total == 42
    assert metrics.first_token_latency_ms_total == 11
    assert metrics.compaction_count == 2
    assert metrics.cost_usd_micros == 321


def test_run_metrics_keep_unknown_values_null_across_model_calls() -> None:
    complete_usage = ModelUsage(
        input_tokens=100,
        output_tokens=12,
        cache_read_tokens=20,
        cache_write_tokens=5,
        cache_miss_tokens=75,
        cost_usd_micros=321,
    )
    partial_usage = ModelUsage(input_tokens=50, output_tokens=6)
    metrics = project_run_metrics(
        _outcome(
            _event("model.started", {"compaction_count": 1}),
            _event("model.started", {"compaction_count": 0}),
            _event(
                "model.completed",
                {
                    "usage": complete_usage.to_dict(),
                    "latency_ms": 42,
                    "first_token_latency_ms": 11,
                },
            ),
            _event(
                "model.completed",
                {
                    "usage": partial_usage.to_dict(),
                    "latency_ms": None,
                    "first_token_latency_ms": None,
                },
            ),
        )
    )

    assert metrics.model_calls == 2
    assert metrics.input_tokens == 150
    assert metrics.output_tokens == 18
    assert metrics.cache_read_tokens is None
    assert metrics.cache_write_tokens is None
    assert metrics.cache_miss_tokens is None
    assert metrics.model_latency_ms_total is None
    assert metrics.first_token_latency_ms_total is None
    assert metrics.compaction_count == 1
    assert metrics.cost_usd_micros is None


def test_uncompleted_model_call_keeps_run_totals_unknown() -> None:
    completed_usage = ModelUsage(input_tokens=100, output_tokens=12)
    metrics = project_run_metrics(
        _outcome(
            _event("model.started", {"compaction_count": 1}),
            _event("model.started", {"compaction_count": 0}),
            _event("model.completed", {"usage": completed_usage.to_dict(), "latency_ms": 42}),
        )
    )

    assert metrics.model_calls == 2
    assert metrics.input_tokens is None
    assert metrics.output_tokens is None
    assert metrics.model_latency_ms_total is None
    assert metrics.cost_usd_micros is None
    assert metrics.compaction_count == 1


def _decode_usage(raw_usage: object) -> ModelUsage | None:
    return ChatCompletionsModelGateway._decode_usage(raw_usage)


def test_adapter_usage_decoder_normalizes_reported_fields() -> None:
    usage = _decode_usage(
        {
            "prompt_tokens": 100,
            "completion_tokens": 20,
            "total_tokens": 120,
            "prompt_tokens_details": {"cached_tokens": 64},
            "prompt_cache_hit_tokens": 64,
            "prompt_cache_miss_tokens": 36,
            "completion_tokens_details": {"reasoning_tokens": 5},
        }
    )

    assert usage is not None
    assert usage.input_tokens == 100
    assert usage.output_tokens == 20
    assert usage.total_tokens == 120
    assert usage.cache_read_tokens == 64
    assert usage.cache_miss_tokens == 36
    assert usage.cache_write_tokens is None
    assert usage.reasoning_tokens == 5
    assert usage.derived_fields == ()
    assert usage.provider_usage == {
        "prompt_tokens": 100,
        "completion_tokens": 20,
        "total_tokens": 120,
        "prompt_tokens_details.cached_tokens": 64,
        "prompt_cache_hit_tokens": 64,
        "prompt_cache_miss_tokens": 36,
        "completion_tokens_details.reasoning_tokens": 5,
    }


def test_adapter_usage_decoder_keeps_missing_usage_unknown() -> None:
    assert _decode_usage(None) is None
    empty = _decode_usage({})
    assert empty is not None
    assert empty.input_tokens is None
    assert empty.total_tokens is None
    assert empty.provider_usage == {}


def test_adapter_usage_decoder_keeps_reported_zero_cache_read() -> None:
    usage = _decode_usage(
        {
            "prompt_tokens": 10,
            "completion_tokens": 2,
            "total_tokens": 12,
            "prompt_tokens_details": {"cached_tokens": 0},
        }
    )

    assert usage is not None
    assert usage.cache_read_tokens == 0
    assert usage.cache_miss_tokens is None
    assert usage.total_tokens == 12
    assert usage.derived_fields == ()
    assert usage.provider_usage["prompt_tokens_details.cached_tokens"] == 0


def test_adapter_usage_decoder_derives_total_only_from_reported_counts() -> None:
    usage = _decode_usage({"prompt_tokens": 100, "completion_tokens": 20})

    assert usage is not None
    assert usage.total_tokens == 120
    assert usage.derived_fields == ("total_tokens",)
    assert "total_tokens" not in usage.provider_usage

    partial = _decode_usage({"prompt_tokens": 100})
    assert partial is not None
    assert partial.total_tokens is None
    assert partial.derived_fields == ()


def test_adapter_usage_decoder_maps_deepseek_top_level_cache_fields() -> None:
    usage = _decode_usage(
        {
            "prompt_tokens": 100,
            "completion_tokens": 5,
            "prompt_cache_hit_tokens": 64,
            "prompt_cache_miss_tokens": 36,
        }
    )

    assert usage is not None
    assert usage.cache_read_tokens == 64
    assert usage.cache_miss_tokens == 36
    assert usage.total_tokens == 105
    assert usage.derived_fields == ("total_tokens",)
    assert usage.provider_usage["prompt_cache_hit_tokens"] == 64
    assert usage.provider_usage["prompt_cache_miss_tokens"] == 36


def test_adapter_usage_decoder_prefers_nested_cache_fields_without_double_counting() -> None:
    usage = _decode_usage(
        {
            "prompt_tokens": 100,
            "completion_tokens": 5,
            "prompt_tokens_details": {"cached_tokens": 10, "cache_write_tokens": 5},
            "prompt_cache_hit_tokens": 90,
            "prompt_cache_miss_tokens": 20,
        }
    )

    assert usage is not None
    assert usage.cache_read_tokens == 10
    assert usage.cache_write_tokens == 5
    assert usage.cache_miss_tokens == 20


def test_adapter_usage_decoder_rejects_malformed_usage() -> None:
    with pytest.raises(ProviderProtocolError):
        _decode_usage("not-an-object")
    with pytest.raises(ProviderProtocolError):
        _decode_usage({"prompt_tokens": "100"})
    with pytest.raises(ProviderProtocolError):
        _decode_usage({"prompt_tokens_details": "cached"})


def test_public_stream_projection_exposes_only_count_fields() -> None:
    usage = ModelUsage(
        input_tokens=7,
        output_tokens=2,
        total_tokens=9,
        cache_read_tokens=3,
        cache_write_tokens=1,
        cache_miss_tokens=3,
        reasoning_tokens=5,
        cost_usd_micros=77,
        provider_usage={"prompt_cache_hit_tokens": 3},
    )
    response = ModelResponse(
        model_call_id="model-call-1",
        provider_id="provider",
        model_id="model",
        decision=ModelDecision(
            kind=DecisionKind.FINAL,
            final=FinalAnswer(disposition=Disposition.ANSWERED, content="ok"),
        ),
        finish_reason=FinishReason.STOP,
        usage=usage,
        latency_ms=42,
        first_token_latency_ms=11,
    )

    event = ModelStreamEvent.project(
        ModelCompleted(model_call_id="model-call-1", response=response, ordered_offset=3),
        ordered_offset=3,
    )

    assert event is not None
    assert event.safe_payload["usage"] == {
        "input_tokens": 7,
        "output_tokens": 2,
        "total_tokens": 9,
        "cache_read_tokens": 3,
        "cache_write_tokens": 1,
        "cache_miss_tokens": 3,
    }
    assert "cost_usd_micros" not in event.safe_payload["usage"]
    assert "reasoning_tokens" not in event.safe_payload["usage"]
    assert "provider_usage" not in event.safe_payload["usage"]
