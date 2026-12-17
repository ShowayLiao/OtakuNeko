"""Deterministic context-budget assessment and provider context-window resolution."""

import json
from dataclasses import replace

import pytest
from tests.harness.batch08_support import history
from tests.harness.support import make_context

from harness_core.context.budget import (
    SUMMARY_TRIGGER_PERCENT,
    ContextBudgetExceeded,
    evaluate_context_budget,
)
from harness_core.context.builder import ContextBuilder
from harness_core.context.window import (
    ProviderContextSource,
    ProviderContextWindowUnavailableError,
    resolve_provider_context_window,
)
from harness_core.contracts.codec import to_jsonable
from harness_core.contracts.context import (
    BUDGET_EVALUATION_POLICY_VERSION,
    ContextBudgetAssessment,
    ContextBudgetPressure,
    ContextMessage,
    MessageRole,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.models import ProviderCapabilities, UsageAvailability
from harness_core.contracts.tools import ToolDefinitionProjection, ToolStatus
from harness_core.events.observations import Observation

CALL = {
    "execution_context": make_context(),
    "model_call_id": "model-1",
    "user_text": "Keep the current task verbatim.",
    "user_ref": "input",
}


def assess(builder: ContextBuilder, **kwargs) -> ContextBudgetAssessment:
    return builder.evaluate(**{**CALL, **kwargs})


def build(builder: ContextBuilder, **kwargs):
    return builder.build(**{**CALL, **kwargs})


def session_message(ref_id: str, role: MessageRole, content: str) -> ContextMessage:
    return ContextMessage(
        role=role,
        content=content,
        trust=TrustLabel.UNTRUSTED_DATA,
        source=SourceRef(kind=SourceKind.SESSION_HISTORY, ref_id=ref_id),
    )


def memory_message(ref_id: str, content: str) -> ContextMessage:
    return ContextMessage(
        role=MessageRole.USER,
        content=content,
        trust=TrustLabel.UNTRUSTED_DATA,
        source=SourceRef(kind=SourceKind.MEMORY, ref_id=ref_id),
    )


def tool_definition() -> ToolDefinitionProjection:
    return ToolDefinitionProjection(
        capability_id="anime-search",
        capability_version="1.2.0",
        action_id="search",
        description="Search for anime",
        input_schema={
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
            "additionalProperties": False,
        },
    )


def capabilities(*, max_context_tokens: int | None = None) -> ProviderCapabilities:
    return ProviderCapabilities(
        supports_tools=True,
        supports_stream=True,
        supports_structured_output=False,
        supports_parallel_tool_calls=False,
        usage_availability=UsageAvailability.UNKNOWN,
        max_context_tokens=max_context_tokens,
    )


def test_small_context_is_ok_and_does_not_trigger_summary():
    builder = ContextBuilder("Follow policy.", 20000, 1000)
    assessment = assess(builder, history=history(4))
    assert assessment.pressure is ContextBudgetPressure.OK
    assert assessment.can_compact_deterministically is True
    assert assessment.needs_llm_summary is False
    assert assessment.required_uncontainable is False
    assert assessment.trigger_threshold_tokens == (20000 - 1000) * SUMMARY_TRIGGER_PERCENT // 100
    assert assessment.trigger_threshold_tokens < assessment.model_context_limit
    assert assessment.untrimmed_input_tokens <= assessment.trigger_threshold_tokens
    assert assessment.estimated_input_tokens == assessment.untrimmed_input_tokens
    assert assessment.optional_input_tokens >= 0
    assert assessment.estimated_savings_tokens == 0
    assert assessment.deterministic_actions == ()
    snapshot = build(builder, history=history(4))
    assert snapshot.estimated_input_tokens == assessment.estimated_input_tokens
    assert snapshot.truncation_actions == ()
    assert snapshot.excluded_refs == ()


def test_near_threshold_reports_deterministic_compaction_available():
    inputs = history(4)
    untrimmed = assess(ContextBuilder("Follow policy.", 10_000_000, 256), history=inputs)
    limit = untrimmed.untrimmed_input_tokens + untrimmed.untrimmed_input_tokens // 8 + 256
    builder = ContextBuilder("Follow policy.", limit, 256)
    assessment = assess(builder, history=inputs)
    assert assessment.trigger_threshold_tokens < assessment.untrimmed_input_tokens
    assert assessment.untrimmed_input_tokens <= assessment.allowed_input_tokens
    assert assessment.pressure is ContextBudgetPressure.DETERMINISTIC_COMPACTION_AVAILABLE
    assert assessment.can_compact_deterministically is True
    assert assessment.needs_llm_summary is False
    assert assessment.required_uncontainable is False
    snapshot = build(builder, history=inputs)
    assert snapshot.estimated_input_tokens + snapshot.reserved_output_tokens <= limit
    assert snapshot.truncation_actions == ()


def test_optional_tool_output_is_trimmed_without_summary():
    observation = Observation(
        invocation_id="invocation-1",
        capability_id="anime",
        action_id="search",
        status=ToolStatus.SUCCEEDED,
        content="result " * 2000,
    )
    builder = ContextBuilder("Policy", 2200, 256)
    assessment = assess(builder, observations=(observation,))
    assert assessment.pressure is ContextBudgetPressure.DETERMINISTIC_COMPACTION_AVAILABLE
    assert assessment.can_compact_deterministically is True
    assert assessment.needs_llm_summary is False
    assert assessment.untrimmed_input_tokens > assessment.allowed_input_tokens
    assert assessment.estimated_savings_tokens > 0
    assert assessment.deterministic_actions
    snapshot = build(builder, observations=(observation,))
    assert snapshot.truncation_actions
    assert snapshot.excluded_refs == ()
    assert snapshot.estimated_input_tokens + snapshot.reserved_output_tokens <= 2200


def test_excluded_optional_sources_require_llm_summary():
    candidates = tuple(memory_message(f"memory:{i}", "memo " * 100) for i in range(8))
    builder = ContextBuilder("Policy", 2000, 256)
    assessment = assess(builder, memory_candidates=candidates)
    assert assessment.untrimmed_input_tokens > assessment.allowed_input_tokens
    assert assessment.pressure is ContextBudgetPressure.LLM_SUMMARY_REQUIRED
    assert assessment.can_compact_deterministically is True
    assert assessment.needs_llm_summary is True
    assert assessment.required_uncontainable is False
    snapshot = build(builder, memory_candidates=candidates)
    assert snapshot.excluded_refs
    assert snapshot.estimated_input_tokens + snapshot.reserved_output_tokens <= 2000


def test_required_content_over_limit_is_uncontainable():
    messages = history(2)
    required = replace(messages[0], content="x" * 3000)
    messages = (required, *messages[1:])
    builder = ContextBuilder("Policy", 600, 16, required_history_refs=(required.source.ref_id,))
    assessment = assess(builder, history=messages)
    assert assessment.pressure is ContextBudgetPressure.UNCONTAINABLE
    assert assessment.required_uncontainable is True
    assert assessment.can_compact_deterministically is False
    assert assessment.needs_llm_summary is False
    assert assessment.required_input_tokens > assessment.allowed_input_tokens
    assert assessment.estimated_input_tokens == assessment.required_input_tokens
    with pytest.raises(ContextBudgetExceeded):
        build(builder, history=messages)


def test_mixed_chinese_json_and_tool_definitions_are_estimated_deterministically():
    inputs = (
        session_message("history:0", MessageRole.USER, "请帮我找一部治愈系动画，不要恐怖内容。"),
        session_message(
            "history:1",
            MessageRole.ASSISTANT,
            json.dumps({"query": "治愈 动画", "excluded_genres": ["恐怖"]}),
        ),
        session_message("history:2", MessageRole.USER, "第二轮的补充要求：篇幅短一些。"),
        session_message("history:3", MessageRole.ASSISTANT, '{"status":"ok","count":2}'),
    )
    builder = ContextBuilder("你是一个遵循策略的助手。", 6000, 256)
    values = {
        **CALL,
        "history": inputs,
        "user_text": "请总结今天的任务",
        "tool_definitions": (tool_definition(),),
    }
    first = builder.evaluate(**values)
    second = builder.evaluate(**values)
    assert first == second
    assert first.policy_version == BUDGET_EVALUATION_POLICY_VERSION
    assert ContextBudgetAssessment.from_dict(first.to_dict()) == first
    snapshot = builder.build(**values)
    assert snapshot.build_metadata["tool_definition_tokens"] > 0
    assert snapshot.estimated_input_tokens == first.estimated_input_tokens
    assert to_jsonable(snapshot.build_metadata["budget_assessment"]) == first.to_dict()
    wrapped = evaluate_context_budget(builder=builder, **values)
    assert wrapped == first


def test_provider_window_prefers_configured_then_capabilities_then_fallback():
    configured = resolve_provider_context_window(
        capabilities(max_context_tokens=8192), configured_limit=4096
    )
    assert configured.max_context_tokens == 4096
    assert configured.source is ProviderContextSource.CONFIGURED
    assert configured.max_output_tokens is None

    declared = resolve_provider_context_window(capabilities(max_context_tokens=8192))
    assert declared.max_context_tokens == 8192
    assert declared.source is ProviderContextSource.CAPABILITIES

    fallback = resolve_provider_context_window(capabilities(), fallback_limit=32768)
    assert fallback.max_context_tokens == 32768
    assert fallback.source is ProviderContextSource.FALLBACK


def test_provider_window_applies_safety_margin_and_output_reserve():
    limit = resolve_provider_context_window(
        capabilities(max_context_tokens=8192),
        safety_margin_tokens=1024,
        configured_output_tokens=2048,
    )
    assert limit.max_context_tokens == 7168
    assert limit.safety_margin_tokens == 1024
    assert limit.max_output_tokens == 2048
    with pytest.raises(ValueError, match="leave input capacity"):
        resolve_provider_context_window(
            capabilities(max_context_tokens=8192),
            safety_margin_tokens=1024,
            configured_output_tokens=7168,
        )


def test_provider_window_is_fail_closed_when_undeclared():
    with pytest.raises(ProviderContextWindowUnavailableError):
        resolve_provider_context_window(capabilities())
    with pytest.raises(ValueError):
        resolve_provider_context_window(capabilities(), configured_limit=0)
