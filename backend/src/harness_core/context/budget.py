"""确定性的输入容量估算、预算评估与拒绝。"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from harness_core.contracts.codec import (
    require_int,
    require_non_empty_str,
    require_sequence,
    to_jsonable,
)
from harness_core.contracts.context import (
    ContextBudgetAssessment,
    ContextBudgetPressure,
    ContextFragment,
    ContextMessage,
    ContextRunBudgetNotice,
    ContextSourceManifest,
)

if TYPE_CHECKING:
    from harness_core.context.builder import ContextBuilder
    from harness_core.contracts.execution import ExecutionContext
    from harness_core.contracts.tools import ToolDefinitionProjection
    from harness_core.events.observations import Observation


class ContextBudgetExceeded(RuntimeError):
    """输入容量不足；不静默丢弃当前任务的关键输入。"""

    def __init__(self, *, estimated: int, reserved: int, limit: int) -> None:
        self.estimated = estimated
        self.reserved = reserved
        self.limit = limit
        super().__init__(
            f"context capacity exceeded: estimated input {estimated} + "
            f"reserved output {reserved} > limit {limit}"
        )


def estimate_text_tokens(text: str) -> int:
    """Legacy standalone estimate; ContextBuilder uses TokenEstimator accounting."""

    if not text:
        return 0
    return max(1, (len(text) + 1) // 2)


def estimate_json_tokens(value: Any) -> int:
    serialized = json.dumps(
        to_jsonable(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return estimate_text_tokens(serialized)


SUMMARY_TRIGGER_PERCENT = 80
"""Allowed input 容量达到该百分比时评估为「接近阈值」，提示可做前置压缩。"""


def _non_negative_int(value: object, label: str) -> int:
    return require_int(value, label, minimum=0)


def evaluate_budget_pressure(
    *,
    model_context_limit: int,
    reserved_output_tokens: int,
    required_input_tokens: int,
    untrimmed_input_tokens: int,
    projected_input_tokens: int,
    deterministic_actions: Sequence[str] = (),
    excluded_optional: bool = False,
    source_versions: ContextSourceManifest | None = None,
) -> ContextBudgetAssessment:
    """把 Plan 的成本事实折算成四态预算压力（纯函数、无副作用）。

    ``required_input_tokens`` 是不可约必需内容成本；``untrimmed_input_tokens``
    是未做任何裁剪的全量成本；``projected_input_tokens`` 是 build 实际会产出的
    成本（可能已确定性压缩/排除可选来源）。判定只看这些数值，不读 Run/Loop 状态。
    """

    require_int(model_context_limit, "model_context_limit", minimum=1)
    _non_negative_int(reserved_output_tokens, "reserved_output_tokens")
    if reserved_output_tokens >= model_context_limit:
        raise ValueError("reserved_output_tokens must leave input capacity")
    required = _non_negative_int(required_input_tokens, "required_input_tokens")
    untrimmed = _non_negative_int(untrimmed_input_tokens, "untrimmed_input_tokens")
    projected = _non_negative_int(projected_input_tokens, "projected_input_tokens")
    if not required <= projected <= untrimmed:
        raise ValueError("input estimates must satisfy required <= projected <= untrimmed")
    actions = tuple(
        require_non_empty_str(item, "deterministic_actions")
        for item in require_sequence(deterministic_actions, "deterministic_actions")
    )
    allowed = model_context_limit - reserved_output_tokens
    trigger = allowed * SUMMARY_TRIGGER_PERCENT // 100
    can_compact = projected <= allowed
    if required > allowed:
        pressure = ContextBudgetPressure.UNCONTAINABLE
        can_compact = False
    elif untrimmed > allowed and excluded_optional:
        pressure = ContextBudgetPressure.LLM_SUMMARY_REQUIRED
    elif untrimmed > allowed or untrimmed > trigger:
        pressure = ContextBudgetPressure.DETERMINISTIC_COMPACTION_AVAILABLE
    else:
        pressure = ContextBudgetPressure.OK
    return ContextBudgetAssessment(
        model_context_limit=model_context_limit,
        reserved_output_tokens=reserved_output_tokens,
        allowed_input_tokens=allowed,
        estimated_input_tokens=projected,
        required_input_tokens=required,
        untrimmed_input_tokens=untrimmed,
        optional_input_tokens=max(0, untrimmed - required),
        estimated_savings_tokens=max(0, untrimmed - projected),
        trigger_threshold_tokens=trigger,
        pressure=pressure,
        can_compact_deterministically=can_compact,
        needs_llm_summary=pressure == ContextBudgetPressure.LLM_SUMMARY_REQUIRED,
        required_uncontainable=pressure == ContextBudgetPressure.UNCONTAINABLE,
        deterministic_actions=actions,
        source_versions=source_versions,
    )


def evaluate_context_budget(
    *,
    builder: ContextBuilder,
    execution_context: ExecutionContext,
    model_call_id: str,
    user_text: str,
    user_ref: str,
    history: Sequence[ContextMessage] = (),
    observations: Sequence[Observation] = (),
    tool_definitions: Sequence[ToolDefinitionProjection] = (),
    memory_candidates: Sequence[ContextMessage] = (),
    fragments: Sequence[ContextFragment] = (),
    protocol_exchange: Sequence[ContextMessage] = (),
    continuation_tokens: Mapping[str, int] | None = None,
    run_budget_notice: ContextRunBudgetNotice | None = None,
    source_versions: ContextSourceManifest | None = None,
) -> ContextBudgetAssessment:
    """在 build 之前评估同一组输入；与 build 共享同一 Plan 与计量规则。"""

    return builder.evaluate(
        execution_context=execution_context,
        model_call_id=model_call_id,
        user_text=user_text,
        user_ref=user_ref,
        history=history,
        observations=observations,
        tool_definitions=tool_definitions,
        memory_candidates=memory_candidates,
        fragments=fragments,
        protocol_exchange=protocol_exchange,
        continuation_tokens=continuation_tokens,
        run_budget_notice=run_budget_notice,
        source_versions=source_versions,
    )


__all__ = [
    "SUMMARY_TRIGGER_PERCENT",
    "ContextBudgetExceeded",
    "estimate_json_tokens",
    "estimate_text_tokens",
    "evaluate_budget_pressure",
    "evaluate_context_budget",
]
