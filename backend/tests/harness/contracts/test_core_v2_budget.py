"""W3 cumulative model-token budget contract tests."""

from __future__ import annotations

import pytest
from tests.harness.support import make_budget

from harness_core.contracts.execution import RunBudget
from harness_core.contracts.models import ModelUsage
from harness_core.runtime.budget import BudgetExhausted, RunBudgetTracker
from harness_core.state.recovery import settle_unknown_model_call


def test_model_usage_settles_into_known_and_unknown_cumulative_ledger() -> None:
    tracker = RunBudgetTracker(
        make_budget(max_model_calls=3, max_input_tokens=100, max_output_tokens=30)
    )

    tracker.start_model(
        input_tokens=30,
        output_tokens=20,
        estimator_version="utf8-bytes-v1",
    )
    tracker.finish_model(usage=ModelUsage(input_tokens=8, output_tokens=6))

    tracker.start_model(
        input_tokens=10,
        output_tokens=5,
        estimator_version="utf8-bytes-v1",
    )
    tracker.finish_model(usage=ModelUsage(input_tokens=None, output_tokens=9))

    budget = tracker.budget
    assert budget.used_model_calls == 2
    assert budget.used_input_tokens == 8
    assert budget.estimated_unknown_input_tokens == 10
    assert budget.used_output_tokens == 15
    assert budget.estimated_unknown_output_tokens == 0
    assert budget.reserved_input_tokens == 0
    assert budget.reserved_output_tokens == 0
    assert budget.token_estimator_version == "utf8-bytes-v1"
    assert budget.reserved_token_estimator_version is None


def test_reported_usage_over_reservation_is_recorded_and_blocks_later_calls() -> None:
    tracker = RunBudgetTracker(make_budget(max_input_tokens=10, max_output_tokens=20))
    tracker.start_model(
        input_tokens=5,
        output_tokens=10,
        estimator_version="utf8-bytes-v1",
    )
    tracker.finish_model(usage=ModelUsage(input_tokens=12, output_tokens=4))

    assert tracker.budget.used_input_tokens == 12
    with pytest.raises(BudgetExhausted, match="tokens"):
        tracker.start_model(
            input_tokens=1,
            output_tokens=1,
            estimator_version="utf8-bytes-v1",
        )


def test_unknown_inflight_model_settlement_keeps_estimate_and_version() -> None:
    tracker = RunBudgetTracker(make_budget(max_input_tokens=20, max_output_tokens=30))
    tracker.start_model(
        input_tokens=12,
        output_tokens=18,
        estimator_version="utf8-bytes-v1",
    )

    recovered = settle_unknown_model_call(tracker.budget)

    assert recovered.used_model_calls == 1
    assert recovered.reserved_model_calls == 0
    assert recovered.reserved_input_tokens == 0
    assert recovered.reserved_output_tokens == 0
    assert recovered.estimated_unknown_input_tokens == 12
    assert recovered.estimated_unknown_output_tokens == 18
    assert recovered.token_estimator_version == "utf8-bytes-v1"
    assert recovered.reserved_token_estimator_version is None

    resumed = RunBudgetTracker(recovered)
    with pytest.raises(BudgetExhausted, match="tokens"):
        resumed.start_model(
            input_tokens=9,
            output_tokens=1,
            estimator_version="utf8-bytes-v1",
        )


def test_token_estimator_version_stays_fixed_for_the_run() -> None:
    tracker = RunBudgetTracker(make_budget())
    tracker.start_model(
        input_tokens=10,
        output_tokens=5,
        estimator_version="utf8-bytes-v1",
    )
    tracker.finish_model(usage=ModelUsage(input_tokens=8, output_tokens=3))

    with pytest.raises(BudgetExhausted) as excinfo:
        tracker.start_model(
            input_tokens=10,
            output_tokens=5,
            estimator_version="other-estimator-v1",
        )
    assert excinfo.value.resource == "token_estimator_version"


def test_legacy_budget_payload_keeps_v1_serialization_and_settlement() -> None:
    legacy_payload = {
        "max_model_calls": 2,
        "max_tool_calls": 1,
        "max_steps": 3,
        "max_input_tokens": 100,
        "max_output_tokens": 40,
        "used_model_calls": 0,
        "used_tool_calls": 0,
        "used_steps": 0,
        "reserved_model_calls": 0,
        "reserved_tool_calls": 0,
        "reserved_input_tokens": 0,
        "reserved_output_tokens": 0,
    }
    budget = RunBudget.from_dict(legacy_payload)
    assert budget.schema_version == "1.0"
    assert budget.to_dict() == legacy_payload

    tracker = RunBudgetTracker(budget)
    tracker.start_model(
        input_tokens=10,
        output_tokens=20,
        estimator_version="utf8-bytes-v1",
    )
    tracker.finish_model(usage=ModelUsage(input_tokens=None, output_tokens=None))

    assert tracker.budget.estimated_unknown_input_tokens == 0
    assert tracker.budget.estimated_unknown_output_tokens == 0
    assert tracker.budget.reserved_input_tokens == 0
    assert tracker.budget.reserved_output_tokens == 0
