"""W8 continuation state and budget survive a Runtime restart."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import make_context

from harness_adapters.fakes.models import fake_model_capabilities
from harness_adapters.state.inmemory import InMemoryRunJournal
from harness_core.contracts.execution import RunStatus
from harness_core.contracts.journal import JournalCommit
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
from harness_core.ports.journal import RunJournalPort


class SimulatedProcessStop(BaseException):
    pass


class _CrashAfterRecoveryQueued:
    def __init__(self, journal: RunJournalPort) -> None:
        self._journal = journal
        self._stopped = False

    def __getattr__(self, name: str) -> Any:
        return getattr(self._journal, name)

    async def commit(self, commit: JournalCommit) -> None:
        await self._journal.commit(commit)
        checkpoint = commit.checkpoint
        if (
            not self._stopped
            and checkpoint is not None
            and checkpoint.serialized_control_state.get("context_recovery_pending") is True
        ):
            self._stopped = True
            raise SimulatedProcessStop("stop after recovery state is durable")


class _FailAfterContextOverflow:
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
        yield ModelStreamFailed(
            model_call_id=request.model_call_id,
            error_code="context_length_exceeded",
            ordered_offset=1,
        )


class _FinalAfterRestart:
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
                        content="resumed within the Run budget",
                    ),
                ),
                finish_reason=FinishReason.STOP,
            ),
            ordered_offset=1,
        )


def test_context_recovery_count_and_budget_survive_restart() -> None:
    async def scenario():
        journal = InMemoryRunJournal()
        request = make_run_request(client_request_id="w8-context-restart")
        context = make_context(run_id="run-w8-context-restart")
        first_model = _FailAfterContextOverflow()
        runtime = make_runtime(
            model=first_model,
            context_limit=4096,
            journal=_CrashAfterRecoveryQueued(journal),
        ).runtime

        with pytest.raises(SimulatedProcessStop):
            await runtime.run(request, context)

        checkpoint = await journal.load_checkpoint(context.run_id)
        assert checkpoint is not None
        assert checkpoint.checkpoint_version == "2.6"
        assert checkpoint.serialized_control_state["context_recovery_count"] == 1
        assert checkpoint.serialized_control_state["context_recovery_pending"] is True

        second_model = _FinalAfterRestart()
        restarted = make_runtime(
            model=second_model,
            context_limit=4096,
            journal=journal,
        ).runtime
        outcome = await restarted.resume(request, context)
        final_checkpoint = await journal.load_checkpoint(context.run_id)
        return first_model, second_model, outcome, final_checkpoint

    first_model, second_model, outcome, checkpoint = asyncio.run(scenario())

    assert outcome.state.status is RunStatus.SUCCEEDED
    assert len(first_model.requests) == len(second_model.requests) == 1
    assert first_model.requests[0].model_call_id != second_model.requests[0].model_call_id
    assert outcome.snapshots[0].build_metadata["model_context_limit"] == 2176
    assert outcome.state.budget_snapshot.used_model_calls == 2
    assert outcome.state.budget_snapshot.reserved_model_calls == 0
    assert checkpoint is not None
    assert checkpoint.serialized_control_state["context_recovery_count"] == 1
    assert checkpoint.serialized_control_state["context_recovery_pending"] is False
    assert outcome.state.budget_snapshot.estimated_unknown_input_tokens > 0
    assert outcome.state.budget_snapshot.estimated_unknown_output_tokens > 0
    assert outcome.state.budget_snapshot.reserved_input_tokens == 0
    assert outcome.state.budget_snapshot.reserved_output_tokens == 0
