"""Cumulative token budget durability across a SQLite Runtime restart."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import make_budget, make_context

from harness_adapters.fakes.models import ScriptedModel, ScriptedTurn, fake_model_capabilities
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_core.context.builder import ContextBuilder
from harness_core.contracts.events import EventType
from harness_core.contracts.execution import ExecutionContext, RunStatus
from harness_core.contracts.journal import JournalCommit
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ModelRequest,
    ModelUsage,
    ToolProposal,
)
from harness_core.contracts.tools import ToolInvocation, ToolResult, ToolStatus
from harness_core.ports.journal import RunJournalPort
from harness_core.runtime.recovery import RecoveryPolicy


class _ProcessStop(BaseException):
    """Stops Runtime after a durable tool result, like a process crash."""


class _CrashAfterToolResult:
    def __init__(self, journal: RunJournalPort) -> None:
        self._journal = journal
        self._stopped = False

    def __getattr__(self, name: str) -> Any:
        return getattr(self._journal, name)

    async def commit(self, commit: JournalCommit) -> None:
        await self._journal.commit(commit)
        if not self._stopped and any(
            event.event_type in {EventType.TOOL_COMPLETED, EventType.TOOL_FAILED}
            for event in commit.events
        ):
            self._stopped = True
            raise _ProcessStop("stopped after durable tool result")


class _CountingTool:
    def __init__(self) -> None:
        self.calls: list[ToolInvocation] = []

    async def invoke(self, invocation: ToolInvocation, context: ExecutionContext) -> ToolResult:
        self.calls.append(invocation)
        return ToolResult(
            invocation_id=invocation.invocation_id,
            attempt=invocation.attempt,
            status=ToolStatus.SUCCEEDED,
            output={"count": len(self.calls)},
        )


def _first_model() -> ScriptedModel:
    return ScriptedModel(
        provider_id="budget-fake",
        model_id="budget-model",
        capabilities=fake_model_capabilities(),
        per_run=True,
        turns=(
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.INVOKE,
                    proposals=(
                        ToolProposal(
                            proposal_id="budget-search",
                            capability_id="anime",
                            capability_version="1.0.0",
                            action_id="search",
                            arguments={"query": "budget"},
                        ),
                    ),
                ),
                finish_reason=FinishReason.TOOL_PROPOSALS,
                usage=ModelUsage(input_tokens=11, output_tokens=5),
            ),
        ),
    )


def _second_model(*, usage: ModelUsage | None = None) -> ScriptedModel:
    return ScriptedModel(
        provider_id="budget-fake",
        model_id="budget-model",
        capabilities=fake_model_capabilities(),
        per_run=True,
        turns=(
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(
                        disposition=Disposition.ANSWERED,
                        content="budget persisted",
                    ),
                ),
                finish_reason=FinishReason.STOP,
                usage=(ModelUsage(input_tokens=None, output_tokens=9) if usage is None else usage),
            ),
        ),
    )


class _StopDuringModel(ScriptedModel):
    def __init__(self) -> None:
        super().__init__(
            provider_id="budget-stop",
            model_id="budget-model",
            capabilities=fake_model_capabilities(),
            per_run=True,
            turns=(
                ScriptedTurn(
                    decision=ModelDecision(
                        kind=DecisionKind.FINAL,
                        final=FinalAnswer(
                            disposition=Disposition.ANSWERED,
                            content="this response is never returned",
                        ),
                    ),
                    finish_reason=FinishReason.STOP,
                ),
            ),
        )
        self._capabilities = replace(self._capabilities, supports_stream=False)

    async def infer(self, request: ModelRequest):
        self._next_turn(request)
        raise _ProcessStop("stopped after model request started")


def test_two_model_calls_keep_cumulative_budget_across_sqlite_restart(tmp_path) -> None:
    async def scenario() -> None:
        path = tmp_path / "budget-restart.sqlite3"
        request = make_run_request(client_request_id="budget-restart")
        context = make_context(run_id="run-budget-restart")
        first_model = _first_model()
        tool = _CountingTool()
        budget = make_budget(
            max_model_calls=2,
            max_tool_calls=1,
            max_steps=3,
            max_input_tokens=8192,
            max_output_tokens=128,
        )

        with SQLiteRunJournal(path) as journal:
            first = make_runtime(
                model=first_model,
                tool=tool,
                budget=budget,
                context_builder=ContextBuilder(
                    system_instruction="Budget restart test",
                    model_context_limit=4096,
                    reserved_output_tokens=32,
                ),
                journal=_CrashAfterToolResult(journal),
            )
            with pytest.raises(_ProcessStop, match="durable tool result"):
                await first.runtime.run(request, context)

            state = await journal.load_run(context.run_id)
            assert state is not None
            assert state.budget_snapshot.used_model_calls == 1
            assert state.budget_snapshot.used_input_tokens == 11
            assert state.budget_snapshot.used_output_tokens == 5
            assert state.budget_snapshot.estimated_unknown_input_tokens == 0
            checkpoint = await journal.load_checkpoint(context.run_id)
            assert checkpoint is not None
            assert checkpoint.checkpoint_version == "2.6"

        second_model = _second_model()
        with SQLiteRunJournal(path) as journal:
            resumed = make_runtime(
                model=second_model,
                tool=_CountingTool(),
                budget=budget,
                context_builder=ContextBuilder(
                    system_instruction="Budget restart test",
                    model_context_limit=4096,
                    reserved_output_tokens=32,
                ),
                journal=journal,
            )
            outcome = await resumed.runtime.resume(request, context)
            checkpoint = await journal.load_checkpoint(context.run_id)

        assert outcome.state.status is RunStatus.SUCCEEDED
        assert len(first_model.requests) == len(second_model.requests) == 1
        assert outcome.state.budget_snapshot.used_model_calls == 2
        assert outcome.state.budget_snapshot.used_input_tokens == 11
        assert outcome.state.budget_snapshot.estimated_unknown_input_tokens > 0
        assert outcome.state.budget_snapshot.used_output_tokens == 14
        assert outcome.state.budget_snapshot.estimated_unknown_output_tokens == 0
        assert outcome.state.budget_snapshot.reserved_model_calls == 0
        assert outcome.state.budget_snapshot.reserved_input_tokens == 0
        assert outcome.state.budget_snapshot.reserved_output_tokens == 0
        assert outcome.state.budget_snapshot.token_estimator_version == "utf8-bytes-v1"
        assert outcome.state.budget_snapshot.reserved_token_estimator_version is None
        assert checkpoint is not None
        assert checkpoint.checkpoint_version == "2.6"
        assert checkpoint.budget_snapshot == outcome.state.budget_snapshot
        assert len(tool.calls) == 1

    asyncio.run(scenario())


def test_declared_provider_output_reserve_is_clamped_to_run_budget() -> None:
    async def scenario() -> None:
        model = _second_model()
        budget = make_budget(
            max_model_calls=2,
            max_tool_calls=0,
            max_steps=2,
            max_input_tokens=16_384,
            max_output_tokens=32_768,
        )
        builder = ContextBuilder(
            system_instruction="Clamp a declared provider output reserve",
            model_context_limit=1_000_000,
            reserved_output_tokens=384_000,
        )
        harness = make_runtime(model=model, budget=budget, context_builder=builder)

        outcome = await harness.runtime.run(
            make_run_request(client_request_id="clamped-output-reserve"),
            make_context(run_id="run-clamped-output-reserve"),
        )

        assert outcome.state.status is RunStatus.SUCCEEDED
        assert len(model.requests) == 1
        assert model.requests[0].output_reserve_tokens == 32_768

    asyncio.run(scenario())


def test_recovered_inflight_model_call_moves_reservation_to_unknown_estimate(tmp_path) -> None:
    async def scenario() -> None:
        path = tmp_path / "unknown-model-budget.sqlite3"
        request = make_run_request(client_request_id="unknown-model-budget")
        context = make_context(run_id="run-unknown-model-budget")
        stopped_model = _StopDuringModel()
        budget = make_budget(
            max_model_calls=2,
            max_tool_calls=0,
            max_steps=2,
            max_input_tokens=8192,
            max_output_tokens=128,
        )
        builder = ContextBuilder(
            system_instruction="Unknown model budget test",
            model_context_limit=4096,
            reserved_output_tokens=32,
        )

        with SQLiteRunJournal(path) as journal:
            first = make_runtime(
                model=stopped_model,
                budget=budget,
                context_builder=builder,
                journal=journal,
            )
            with pytest.raises(_ProcessStop, match="model request started"):
                await first.runtime.run(request, context)

            state = await journal.load_run(context.run_id)
            assert state is not None
            assert state.budget_snapshot.reserved_model_calls == 1
            assert state.budget_snapshot.reserved_input_tokens > 0
            assert state.budget_snapshot.reserved_output_tokens == 32
            reserved_input = state.budget_snapshot.reserved_input_tokens
            checkpoint = await journal.load_checkpoint(context.run_id)
            assert checkpoint is not None
            assert checkpoint.checkpoint_version == "2.6"
            assert checkpoint.budget_snapshot == state.budget_snapshot

        replacement = _second_model(usage=ModelUsage(input_tokens=13, output_tokens=4))
        with SQLiteRunJournal(path) as journal:
            resumed = make_runtime(
                model=replacement,
                budget=budget,
                context_builder=ContextBuilder(
                    system_instruction="Unknown model budget test",
                    model_context_limit=4096,
                    reserved_output_tokens=32,
                ),
                journal=journal,
            )
            outcome = await resumed.runtime.resume(
                request,
                context,
                policy=RecoveryPolicy(retry_unknown_model_call=True),
            )

        ledger = outcome.state.budget_snapshot
        assert outcome.state.status is RunStatus.SUCCEEDED
        assert len(stopped_model.requests) == len(replacement.requests) == 1
        assert stopped_model.requests[0].model_call_id != replacement.requests[0].model_call_id
        assert ledger.used_model_calls == 2
        assert ledger.estimated_unknown_input_tokens == reserved_input
        assert ledger.estimated_unknown_output_tokens == 32
        assert ledger.used_input_tokens == 13
        assert ledger.used_output_tokens == 4
        assert ledger.reserved_model_calls == 0
        assert ledger.reserved_input_tokens == 0
        assert ledger.reserved_output_tokens == 0

    asyncio.run(scenario())
