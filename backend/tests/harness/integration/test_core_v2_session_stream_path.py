"""W5: SessionService consumes a provider stream through the Runtime path."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

from tests.harness.batch02_support import make_run_request
from tests.harness.integration.test_core_v2_early_dispatch import (
    _GatedReadTool,
    _identity,
    _service,
)

from harness_adapters.fakes.models import fake_model_capabilities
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
    ModelStreamOpened,
)


class _SessionStreamModel:
    capabilities = fake_model_capabilities()

    def __init__(self) -> None:
        self.stream_calls = 0
        self.infer_calls = 0

    async def infer(self, request: ModelRequest) -> ModelResponse:
        self.infer_calls += 1
        raise AssertionError("SessionService must preserve model streaming")

    async def stream_control(self, request: ModelRequest) -> AsyncIterator[object]:
        self.stream_calls += 1
        yield ModelStreamOpened(
            model_call_id=request.model_call_id,
            provider_id="session-stream-fake",
            ordered_offset=0,
        )
        yield ModelCompleted(
            model_call_id=request.model_call_id,
            response=ModelResponse(
                model_call_id=request.model_call_id,
                provider_id="session-stream-fake",
                model_id="session-stream-v1",
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(
                        disposition=Disposition.ANSWERED,
                        content="session stream complete",
                    ),
                ),
                finish_reason=FinishReason.STOP,
            ),
            ordered_offset=1,
        )


def test_session_service_keeps_runtime_streaming_enabled() -> None:
    async def scenario() -> None:
        model = _SessionStreamModel()
        service = _service(model, _GatedReadTool())
        identity = _identity()
        session = service.create_session(identity)

        outcome = await service.run(
            identity,
            make_run_request(
                session_id=session.session_id,
                client_request_id="w5-session-stream",
                text="respond from scripted stream",
            ),
        )

        assert outcome.state.status is RunStatus.SUCCEEDED
        assert outcome.final_answer is not None
        assert outcome.final_answer.content == "session stream complete"
        assert model.stream_calls == 1
        assert model.infer_calls == 0

    asyncio.run(scenario())
