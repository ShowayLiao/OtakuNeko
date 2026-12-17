"""W8 acceptance: bounded context recovery uses a new, budgeted model call."""

from __future__ import annotations

import asyncio

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import make_context

from harness_adapters.fakes.models import fake_model_capabilities
from harness_core.context.builder import ContextBuilder
from harness_core.contracts.execution import RunStatus
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelCompleted,
    ModelDecision,
    ModelRequest,
    ModelResponse,
    ModelStreamFailed,
    ModelStreamOpened,
)


class _ContextOverflowThenFinal:
    capabilities = fake_model_capabilities()

    def __init__(self) -> None:
        self.requests: list[ModelRequest] = []

    async def infer(self, request: ModelRequest) -> ModelResponse:
        raise AssertionError("stream-capable model must use stream_control")

    async def stream_control(self, request: ModelRequest):
        self.requests.append(request)
        yield ModelStreamOpened(
            model_call_id=request.model_call_id,
            provider_id="scripted",
            ordered_offset=0,
        )
        if len(self.requests) == 1:
            yield ModelStreamFailed(
                model_call_id=request.model_call_id,
                error_code="context_length_exceeded",
                ordered_offset=1,
            )
            return
        yield ModelCompleted(
            model_call_id=request.model_call_id,
            response=ModelResponse(
                model_call_id=request.model_call_id,
                provider_id="scripted",
                model_id="scripted-v1",
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(
                        disposition=Disposition.ANSWERED,
                        content="recovered with a smaller context",
                    ),
                ),
                finish_reason=FinishReason.STOP,
            ),
            ordered_offset=1,
        )


def test_context_overflow_recovers_once_with_reduced_context_and_budget() -> None:
    model = _ContextOverflowThenFinal()
    harness = make_runtime(model=model, context_limit=4096)
    outcome = asyncio.run(harness.runtime.run(make_run_request(), make_context()))

    assert outcome.state.status is RunStatus.SUCCEEDED
    assert len(model.requests) == len(outcome.snapshots) == 2
    assert model.requests[0].model_call_id != model.requests[1].model_call_id
    assert outcome.snapshots[0].build_metadata["model_context_limit"] == 4096
    assert outcome.snapshots[1].build_metadata["model_context_limit"] == 2176
    assert outcome.state.budget_snapshot.used_model_calls == 2
    assert outcome.state.budget_snapshot.reserved_model_calls == 0
    assert outcome.state.budget_snapshot.estimated_unknown_input_tokens > 0
    assert outcome.state.budget_snapshot.estimated_unknown_output_tokens > 0


def test_recovery_fails_when_required_context_cannot_fit_reduced_budget() -> None:
    model = _ContextOverflowThenFinal()
    harness = make_runtime(
        model=model,
        context_builder=ContextBuilder(
            system_instruction="x" * 2400,
            model_context_limit=4096,
            reserved_output_tokens=256,
        ),
    )
    outcome = asyncio.run(harness.runtime.run(make_run_request(), make_context()))

    assert outcome.state.status is RunStatus.FAILED
    assert outcome.state.terminal_error == "context_capacity_exceeded"
    assert len(model.requests) == 1
    assert outcome.state.budget_snapshot.used_model_calls == 1
    assert outcome.state.budget_snapshot.reserved_model_calls == 0
    assert outcome.state.budget_snapshot.estimated_unknown_input_tokens > 0
    assert outcome.state.budget_snapshot.estimated_unknown_output_tokens > 0


@pytest.mark.parametrize(
    "finish_reason",
    [FinishReason.LENGTH, FinishReason.CONTENT_FILTER, FinishReason.UNKNOWN],
)
def test_finish_reason_does_not_implicitly_continue(finish_reason: FinishReason) -> None:
    model = _SingleFinal(finish_reason)
    outcome = asyncio.run(make_runtime(model=model).runtime.run(make_run_request(), make_context()))

    assert outcome.state.status is RunStatus.SUCCEEDED
    assert len(model.requests) == 1
    assert outcome.state.budget_snapshot.used_model_calls == 1


class _SingleFinal:
    capabilities = fake_model_capabilities()

    def __init__(self, finish_reason: FinishReason) -> None:
        self.finish_reason = finish_reason
        self.requests: list[ModelRequest] = []

    async def infer(self, request: ModelRequest) -> ModelResponse:
        raise AssertionError("stream-capable model must use stream_control")

    async def stream_control(self, request: ModelRequest):
        self.requests.append(request)
        yield ModelStreamOpened(
            model_call_id=request.model_call_id,
            provider_id="scripted",
            ordered_offset=0,
        )
        yield ModelCompleted(
            model_call_id=request.model_call_id,
            response=ModelResponse(
                model_call_id=request.model_call_id,
                provider_id="scripted",
                model_id="scripted-v1",
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(
                        disposition=Disposition.ANSWERED,
                        content="normalized final decision",
                    ),
                ),
                finish_reason=self.finish_reason,
            ),
            ordered_offset=1,
        )
