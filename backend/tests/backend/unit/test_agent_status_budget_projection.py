"""Safe status projection of budget-exhausted Run termination."""

from types import SimpleNamespace

from harness_core.contracts.execution import PermissionMode, RunBudget, RunStatus
from otakuneko_backend.agent_http_api import _budget_exhausted_dimension, _view_status


def _state(
    *,
    budget: RunBudget,
    status: RunStatus = RunStatus.FAILED,
    terminal_error: str | None = "budget_exhausted",
) -> SimpleNamespace:
    return SimpleNamespace(
        run_id="run-1",
        status=status,
        terminal_error=terminal_error,
        state_version=4,
        last_durable_sequence=9,
        budget_snapshot=budget,
        permission_mode=PermissionMode.MANUAL,
        pending_approval_ref=None,
        pending_invocation_ref=None,
    )


def _status(state: SimpleNamespace) -> dict[str, object]:
    return _view_status(SimpleNamespace(state=state))


def test_exhausted_steps_keep_safe_code_and_project_the_dimension():
    budget = RunBudget(
        max_model_calls=12,
        max_tool_calls=20,
        max_steps=24,
        used_model_calls=4,
        used_tool_calls=20,
        used_steps=24,
    )

    body = _status(_state(budget=budget))

    assert body["safe_error_code"] == "budget_exhausted"
    assert body["budget_dimension"] == "steps"


def test_exhausted_tool_calls_project_the_tool_dimension():
    budget = RunBudget(
        max_model_calls=12,
        max_tool_calls=2,
        max_steps=8,
        used_model_calls=1,
        used_tool_calls=2,
        used_steps=3,
    )

    assert _budget_exhausted_dimension(_state(budget=budget)) == "tool_calls"
    assert _status(_state(budget=budget))["budget_dimension"] == "tool_calls"


def test_exhausted_model_calls_take_precedence_when_shared_steps_remain():
    budget = RunBudget(
        max_model_calls=1,
        max_tool_calls=4,
        max_steps=8,
        used_model_calls=1,
        used_steps=1,
    )

    assert _status(_state(budget=budget))["budget_dimension"] == "model_calls"


def test_provider_404_maps_to_model_unavailable_without_exposing_arbitrary_errors():
    budget = RunBudget(max_model_calls=2, max_tool_calls=2, max_steps=4)
    body = _status(_state(budget=budget, terminal_error="provider_http_404"))
    assert body["safe_error_code"] == "model_not_available"
    unknown = _status(_state(budget=budget, terminal_error="provider_http_404: private"))
    assert unknown["safe_error_code"] == "run_failed"


def test_non_budget_terminal_error_stays_generic_and_has_no_dimension():
    budget = RunBudget(max_model_calls=2, max_tool_calls=2, max_steps=4)

    body = _status(_state(budget=budget, terminal_error="internal_failure"))

    assert body["safe_error_code"] == "run_failed"
    assert "budget_dimension" not in body
