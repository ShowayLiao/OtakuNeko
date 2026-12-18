"""W8 security: continuation never replays visible output or other failures."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import make_context

from harness_adapters.fakes.models import fake_model_capabilities
from harness_core.contracts.execution import RunStatus
from harness_core.contracts.models import (
    ModelRequest,
    ModelResponse,
    ModelStreamFact,
    ModelStreamFailed,
    ModelStreamOpened,
    ModelTextDelta,
)


class _PartialOutputThenContextOverflow:
    capabilities = fake_model_capabilities()

    def __init__(self, error_code: str) -> None:
        self.error_code = error_code
        self.requests: list[ModelRequest] = []

    async def infer(self, request: ModelRequest) -> ModelResponse:
        raise AssertionError("stream-capable model must use stream_control")

    async def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
        self.requests.append(request)
        yield ModelStreamOpened(
            model_call_id=request.model_call_id,
            provider_id="scripted",
            ordered_offset=0,
        )
        if self.error_code == "context_length_exceeded":
            yield ModelTextDelta(
                model_call_id=request.model_call_id,
                text="partial public answer",
                ordered_offset=1,
            )
        yield ModelStreamFailed(
            model_call_id=request.model_call_id,
            error_code=self.error_code,
            ordered_offset=2,
        )


@pytest.mark.parametrize("error_code", ["context_length_exceeded", "provider_error"])
def test_ineligible_or_generic_stream_failure_does_not_retry(error_code: str) -> None:
    model = _PartialOutputThenContextOverflow(error_code)
    runtime = make_runtime(model=model).runtime
    outcome = asyncio.run(runtime.run(make_run_request(), make_context()))

    assert outcome.state.status is RunStatus.FAILED
    assert len(model.requests) == 1
    assert outcome.state.budget_snapshot.used_model_calls == 1
    assert outcome.state.budget_snapshot.reserved_model_calls == 0
