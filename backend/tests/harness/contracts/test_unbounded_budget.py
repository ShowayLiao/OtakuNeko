"""Unbounded RunBudget 契约与准入测试。

Unbounded 只移除累计 Run 调用次数/Step 上限；used/reserved 仍必须逐次记账，
有限 Token 上限与有限预算行为保持不变。旧 v1/v2 快照仍按有限语义恢复。
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from tests.harness.support import make_budget, make_run_state

from harness_core.contracts.codec import ContractValidationError
from harness_core.contracts.execution import RunBudget, RunStatus
from harness_core.contracts.journal import JournalError
from harness_core.contracts.models import ModelUsage
from harness_core.runtime.budget import BudgetExhausted, RunBudgetTracker
from harness_core.state.commit import validate_budget_continuity


def _unbounded(**overrides: Any) -> RunBudget:
    values: dict[str, Any] = {
        "max_model_calls": None,
        "max_tool_calls": None,
        "max_steps": None,
        "schema_version": "3.0",
    }
    values.update(overrides)
    return RunBudget(**values)


def test_unbounded_budget_round_trips_with_null_limits() -> None:
    budget = _unbounded(max_input_tokens=None, max_output_tokens=None)

    assert budget.remaining_model_calls is None
    assert budget.remaining_tool_calls is None
    assert budget.remaining_steps is None
    assert budget.remaining_input_tokens is None
    assert budget.remaining_output_tokens is None

    payload = budget.to_dict()
    assert payload["schema_version"] == "3.0"
    assert payload["max_model_calls"] is None
    assert payload["max_tool_calls"] is None
    assert payload["max_steps"] is None
    assert RunBudget.from_dict(payload) == budget


def test_unbounded_counts_require_schema_major_three() -> None:
    with pytest.raises(ContractValidationError, match="unbounded RunBudget counts"):
        RunBudget(max_model_calls=None, max_tool_calls=2, max_steps=2)
    with pytest.raises(ContractValidationError, match="unbounded RunBudget counts"):
        RunBudget(max_model_calls=1, max_tool_calls=None, max_steps=2)
    with pytest.raises(ContractValidationError, match="unbounded RunBudget counts"):
        RunBudget(max_model_calls=1, max_tool_calls=2, max_steps=None)


def test_v3_finite_counts_keep_legacy_admission_semantics() -> None:
    tracker = RunBudgetTracker(_unbounded(max_model_calls=1, max_tool_calls=1, max_steps=2))
    tracker.start_model(
        input_tokens=1,
        output_tokens=1,
        estimator_version="utf8-bytes-v1",
    )
    tracker.finish_model(usage=None)
    with pytest.raises(BudgetExhausted) as error:
        tracker.start_model(
            input_tokens=1,
            output_tokens=1,
            estimator_version="utf8-bytes-v1",
        )
    assert error.value.resource == "model_calls"

    tracker.start_tool()
    tracker.finish_tool()
    with pytest.raises(BudgetExhausted) as tool_error:
        tracker.start_tool()
    assert tool_error.value.resource == "tool_calls"


def test_unbounded_model_calls_keep_counting_past_old_limits() -> None:
    tracker = RunBudgetTracker(_unbounded())
    usage = ModelUsage(input_tokens=10, output_tokens=5)

    for _ in range(40):
        tracker.start_model(
            input_tokens=10,
            output_tokens=5,
            estimator_version="utf8-bytes-v1",
        )
        tracker.finish_model(usage=usage)

    budget = tracker.budget
    assert budget.used_model_calls == 40
    assert budget.used_steps == 40
    assert budget.used_input_tokens == 400
    assert budget.used_output_tokens == 200
    assert budget.reserved_model_calls == 0
    assert budget.reserved_input_tokens == 0


def test_unbounded_tool_calls_and_approvals_keep_counting() -> None:
    tracker = RunBudgetTracker(_unbounded())

    for _ in range(30):
        tracker.start_tool()
        tracker.finish_tool()
    for _ in range(5):
        tracker.start_approval()

    budget = tracker.budget
    assert budget.used_tool_calls == 30
    assert budget.used_steps == 35
    assert budget.reserved_tool_calls == 0


def test_unbounded_counts_still_enforce_finite_token_limits() -> None:
    tracker = RunBudgetTracker(_unbounded(max_input_tokens=100, max_output_tokens=30))
    tracker.start_model(
        input_tokens=60,
        output_tokens=10,
        estimator_version="utf8-bytes-v1",
    )
    tracker.finish_model(usage=ModelUsage(input_tokens=40, output_tokens=5))

    with pytest.raises(BudgetExhausted) as error:
        tracker.start_model(
            input_tokens=70,
            output_tokens=5,
            estimator_version="utf8-bytes-v1",
        )
    assert error.value.resource == "tokens"


def test_unbounded_unknown_usage_is_recorded_as_unknown() -> None:
    tracker = RunBudgetTracker(_unbounded())
    tracker.start_model(input_tokens=50, output_tokens=20, estimator_version="utf8-bytes-v1")
    tracker.finish_model(usage=None)

    budget = tracker.budget
    assert budget.used_model_calls == 1
    assert budget.used_input_tokens == 0
    assert budget.estimated_unknown_input_tokens == 50
    assert budget.estimated_unknown_output_tokens == 20


def test_budget_continuity_rejects_raising_existing_limits() -> None:
    current = make_run_state(
        state_version=1,
        status=RunStatus.RUNNING,
        budget_snapshot=make_budget(max_model_calls=8, max_tool_calls=16, max_steps=16),
    )
    raised = replace(
        current,
        state_version=2,
        budget_snapshot=make_budget(max_model_calls=9, max_tool_calls=16, max_steps=16),
    )
    with pytest.raises(JournalError, match="cannot raise max_model_calls"):
        validate_budget_continuity(current, raised)

    unbounded = replace(
        current,
        state_version=2,
        budget_snapshot=_unbounded(),
    )
    with pytest.raises(JournalError, match="cannot raise max_model_calls to unbounded"):
        validate_budget_continuity(current, unbounded)

    tightened = replace(
        current,
        state_version=2,
        budget_snapshot=make_budget(max_model_calls=4, max_tool_calls=16, max_steps=16),
    )
    validate_budget_continuity(current, tightened)


def test_budget_continuity_allows_counters_to_move() -> None:
    current = make_run_state(
        state_version=1,
        status=RunStatus.RUNNING,
        budget_snapshot=make_budget(max_model_calls=8, max_tool_calls=16, max_steps=16),
    )
    advanced = replace(
        current,
        state_version=2,
        budget_snapshot=make_budget(
            max_model_calls=8,
            max_tool_calls=16,
            max_steps=16,
            used_model_calls=3,
            used_steps=5,
            reserved_model_calls=1,
            reserved_input_tokens=64,
            reserved_output_tokens=16,
            token_estimator_version="utf8-bytes-v1",
            reserved_token_estimator_version="utf8-bytes-v1",
        ),
    )
    validate_budget_continuity(current, advanced)


def test_legacy_v2_snapshot_stays_finite_after_round_trip() -> None:
    legacy = RunBudget(
        max_model_calls=8,
        max_tool_calls=16,
        max_steps=16,
        schema_version="2.0",
    )
    restored = RunBudget.from_dict(legacy.to_dict())
    assert restored.schema_version == "2.0"
    assert restored.max_model_calls == 8
    assert restored.remaining_model_calls == 8
