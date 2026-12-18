from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import Any

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import make_context

from harness_adapters.fakes.models import fake_model_capabilities
from harness_adapters.fakes.tools import FAKE_SEARCH_CAPABILITY, FakeReadOnlySearchTool
from harness_core.contracts.context import SourceKind
from harness_core.contracts.execution import ExecutionContext, RunStatus
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelCompleted,
    ModelDecision,
    ModelRequest,
    ModelResponse,
    ModelStreamFact,
    ModelStreamOpened,
    ModelToolCallBlockClosed,
    ToolProposal,
    ToolProposalReady,
)
from harness_core.contracts.reconciliation import (
    ReconcileInvocationCommand,
    ReconciliationOutcome,
)
from harness_core.contracts.session import CommandActor
from harness_core.contracts.tools import (
    CapabilityDefinition,
    ConcurrencyClass,
    ToolErrorCategory,
    ToolInvocation,
    ToolResult,
    ToolStatus,
)
from harness_core.runtime.cancellation import CancellationToken
from harness_core.runtime.engine import RecoveryError
from harness_core.tools.scheduler import ToolScheduler


class _TwoReadStreamModel:
    capabilities = fake_model_capabilities()

    def __init__(self, *, hold_completion: bool = False) -> None:
        self.calls = 0
        self.allow_completion = asyncio.Event()
        if not hold_completion:
            self.allow_completion.set()

    async def infer(self, _request: ModelRequest) -> ModelResponse:
        raise AssertionError("stream-capable test model must use stream_control")

    async def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
        self.calls += 1
        if self.calls > 1:
            response = ModelResponse(
                model_call_id=request.model_call_id,
                provider_id="scripted",
                model_id="scripted-v1",
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(disposition=Disposition.ANSWERED, content="done"),
                ),
                finish_reason=FinishReason.STOP,
            )
            yield ModelStreamOpened(
                model_call_id=request.model_call_id,
                provider_id="scripted",
                ordered_offset=0,
            )
            yield ModelCompleted(
                model_call_id=request.model_call_id,
                response=response,
                ordered_offset=1,
            )
            return

        proposals = tuple(
            ToolProposal(
                proposal_id=f"proposal-{index}",
                capability_id="anime",
                capability_version="1.0.0",
                action_id="search",
                arguments={"query": f"query-{index}"},
            )
            for index in range(2)
        )
        yield ModelStreamOpened(
            model_call_id=request.model_call_id,
            provider_id="scripted",
            ordered_offset=0,
        )
        offset = 1
        for index, proposal in enumerate(proposals):
            yield ModelToolCallBlockClosed(
                model_call_id=request.model_call_id,
                proposal_index=index,
                provider_tool_id=proposal.proposal_id,
                ordered_offset=offset,
            )
            offset += 1
            yield ToolProposalReady(
                model_call_id=request.model_call_id,
                proposal_index=index,
                proposal=proposal,
                provider_tool_id=proposal.proposal_id,
                ordered_offset=offset,
            )
            offset += 1
        await self.allow_completion.wait()
        response = ModelResponse(
            model_call_id=request.model_call_id,
            provider_id="scripted",
            model_id="scripted-v1",
            decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=proposals),
            finish_reason=FinishReason.TOOL_PROPOSALS,
        )
        yield ModelCompleted(
            model_call_id=request.model_call_id,
            response=response,
            ordered_offset=offset,
        )


class _OutOfOrderReadTool(FakeReadOnlySearchTool):
    def __init__(self) -> None:
        super().__init__()
        self.started = 0
        self.both_started = asyncio.Event()
        self.release_first = asyncio.Event()
        self.release_second = asyncio.Event()
        self.fail_query_0 = False
        self.unknown_queries: set[str] = set()

    async def invoke(self, invocation: ToolInvocation, context) -> ToolResult:
        self.started += 1
        if self.started == 2:
            self.both_started.set()
        query = invocation.arguments["query"]
        await (self.release_first if query == "query-0" else self.release_second).wait()
        if query in self.unknown_queries:
            return ToolResult(
                invocation_id=invocation.invocation_id,
                status=ToolStatus.UNKNOWN_OUTCOME,
                attempt=invocation.attempt,
                error_category=ToolErrorCategory.UNKNOWN_OUTCOME,
                error_code="ambiguous_read_result",
            )
        if self.fail_query_0 and query == "query-0":
            return ToolResult(
                invocation_id=invocation.invocation_id,
                status=ToolStatus.FAILED,
                attempt=invocation.attempt,
                error_category=ToolErrorCategory.PROVIDER_ERROR,
                error_code="known_read_failure",
            )
        return await super().invoke(invocation, context)


class _SimulatedReadProcessStop(BaseException):
    pass


class _StopAfterParallelReadsStart(FakeReadOnlySearchTool):
    def __init__(self) -> None:
        super().__init__()
        self.started = 0
        self.both_started = asyncio.Event()
        self.release = asyncio.Event()
        self.crash_once = True
        self.queries: list[str] = []
        self.journal = None

    async def invoke(self, invocation: ToolInvocation, context) -> ToolResult:
        self.started += 1
        query = invocation.arguments["query"]
        self.queries.append(query)
        if self.started == 2:
            self.both_started.set()
        if self.crash_once and query == "query-0":
            await self.both_started.wait()
            assert self.journal is not None
            while not any(
                event.event_type == "model.completed"
                for event in await self.journal.list_events(context.run_id)
            ):
                await asyncio.sleep(0)
            self.crash_once = False
            raise _SimulatedReadProcessStop
        await self.release.wait()
        return await FakeReadOnlySearchTool.invoke(self, invocation, context)


class _OneReadPerRunStreamModel:
    capabilities = fake_model_capabilities()

    def __init__(self) -> None:
        self.calls: dict[str, int] = {}
        self.ready_runs: set[str] = set()
        self.all_proposals_ready = asyncio.Event()

    async def infer(self, _request: ModelRequest) -> ModelResponse:
        raise AssertionError("stream-capable test model must use stream_control")

    async def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
        call_number = self.calls.get(request.run_id, 0) + 1
        self.calls[request.run_id] = call_number
        yield ModelStreamOpened(
            model_call_id=request.model_call_id,
            provider_id="scripted",
            ordered_offset=0,
        )
        if call_number == 1:
            proposal = ToolProposal(
                proposal_id=f"proposal-{request.run_id}",
                capability_id="anime",
                capability_version="1.0.0",
                action_id="search",
                arguments={"query": request.run_id},
            )
            yield ModelToolCallBlockClosed(
                model_call_id=request.model_call_id,
                proposal_index=0,
                provider_tool_id=proposal.proposal_id,
                ordered_offset=1,
            )
            yield ToolProposalReady(
                model_call_id=request.model_call_id,
                proposal_index=0,
                proposal=proposal,
                provider_tool_id=proposal.proposal_id,
                ordered_offset=2,
            )
            self.ready_runs.add(request.run_id)
            if len(self.ready_runs) == 2:
                self.all_proposals_ready.set()
            response = ModelResponse(
                model_call_id=request.model_call_id,
                provider_id="scripted",
                model_id="scripted-v1",
                decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(proposal,)),
                finish_reason=FinishReason.TOOL_PROPOSALS,
            )
        else:
            response = ModelResponse(
                model_call_id=request.model_call_id,
                provider_id="scripted",
                model_id="scripted-v1",
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(disposition=Disposition.ANSWERED, content="done"),
                ),
                finish_reason=FinishReason.STOP,
            )
        yield ModelCompleted(
            model_call_id=request.model_call_id,
            response=response,
            ordered_offset=3,
        )


class _TrackingScheduler(ToolScheduler):
    def __init__(self) -> None:
        super().__init__()
        self.lease_requests = 0
        self.second_lease_requested = asyncio.Event()

    @asynccontextmanager
    async def lease(
        self,
        *,
        definition: CapabilityDefinition,
        context: ExecutionContext,
    ) -> AsyncIterator[None]:
        self.lease_requests += 1
        if self.lease_requests == 2:
            self.second_lease_requested.set()
        async with super().lease(definition=definition, context=context):
            yield


class _SerialGateTool:
    def __init__(self) -> None:
        self.started: asyncio.Queue[ToolInvocation] = asyncio.Queue()
        self.release = asyncio.Event()
        self.invocations: list[ToolInvocation] = []

    async def invoke(self, invocation: ToolInvocation, _context) -> ToolResult:
        self.invocations.append(invocation)
        self.started.put_nowait(invocation)
        await self.release.wait()
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            output={"query": invocation.arguments["query"]},
        )


def _paired_contexts() -> tuple[ExecutionContext, ExecutionContext]:
    return (
        replace(
            make_context(run_id="run-scheduler-a", session_id="session-a"),
            scheduler_scope_key="workspace:shared",
        ),
        replace(
            make_context(run_id="run-scheduler-b", session_id="session-b"),
            scheduler_scope_key="workspace:shared",
        ),
    )


def test_one_runtime_shares_scheduler_across_runs_and_sessions() -> None:
    async def scenario() -> None:
        model = _OneReadPerRunStreamModel()
        tool = _SerialGateTool()
        scheduler = _TrackingScheduler()
        definition = replace(FAKE_SEARCH_CAPABILITY, concurrency_class=ConcurrencyClass.SERIAL)
        harness = make_runtime(
            model=model,  # type: ignore[arg-type]
            definitions=(definition,),
            tool=tool,  # type: ignore[arg-type]
            tool_scheduler=scheduler,
        )
        context_a, context_b = _paired_contexts()
        request_a = make_run_request(session_id=context_a.session_id)
        request_b = make_run_request(session_id=context_b.session_id)
        run_a = asyncio.create_task(harness.runtime.run(request_a, context_a))
        run_b = asyncio.create_task(harness.runtime.run(request_b, context_b))
        try:
            await asyncio.wait_for(tool.started.get(), timeout=1)
            await asyncio.wait_for(model.all_proposals_ready.wait(), timeout=1)
            await asyncio.wait_for(scheduler.second_lease_requested.wait(), timeout=1)
            await asyncio.sleep(0)
            assert tool.started.empty()
            tool.release.set()
            outcomes = await asyncio.wait_for(asyncio.gather(run_a, run_b), timeout=2)
            assert all(item.state.status is RunStatus.SUCCEEDED for item in outcomes)
            assert len(tool.invocations) == 2
        finally:
            tool.release.set()
            for task in (run_a, run_b):
                if not task.done():
                    await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())


class _FirstCallBlocksTool:
    def __init__(self) -> None:
        self.started: asyncio.Queue[ToolInvocation] = asyncio.Queue()
        self.release = asyncio.Event()
        self.invocations: list[ToolInvocation] = []

    async def invoke(self, invocation: ToolInvocation, _context) -> ToolResult:
        index = len(self.invocations)
        self.invocations.append(invocation)
        self.started.put_nowait(invocation)
        if index == 0:
            await self.release.wait()
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            output={"query": invocation.arguments["query"], "items": []},
        )


def test_capability_timeout_does_not_consume_scheduler_queue_wait() -> None:
    async def scenario() -> None:
        model = _TwoReadStreamModel()
        tool = _FirstCallBlocksTool()
        definition = replace(
            FAKE_SEARCH_CAPABILITY,
            concurrency_class=ConcurrencyClass.SERIAL,
            timeout_seconds=0.1,
        )
        harness = make_runtime(
            model=model,  # type: ignore[arg-type]
            definitions=(definition,),
            tool=tool,  # type: ignore[arg-type]
            tool_scheduler=ToolScheduler(),
        )
        context = make_context(run_id="run-queue-budget", session_id="session-queue-budget")
        running = asyncio.create_task(
            harness.runtime.run(make_run_request(session_id=context.session_id), context)
        )
        try:
            first = await asyncio.wait_for(tool.started.get(), timeout=1)
            # The lease holder burns its whole capability budget while the second
            # invocation is still queued behind it.
            await asyncio.sleep(0.3)
            second = await asyncio.wait_for(tool.started.get(), timeout=1)
            tool.release.set()
            outcome = await asyncio.wait_for(running, timeout=2)
        finally:
            tool.release.set()
            if not running.done():
                await asyncio.gather(running, return_exceptions=True)

        first_result = await harness.journal.load_result(first.invocation_id)
        second_result = await harness.journal.load_result(second.invocation_id)
        assert first_result is not None
        assert first_result.status is ToolStatus.TIMED_OUT
        assert second_result is not None
        assert second_result.status is ToolStatus.SUCCEEDED
        assert outcome.state.status is RunStatus.SUCCEEDED

    asyncio.run(scenario())


def test_parallel_read_unknown_results_are_reconciled_in_proposal_order() -> None:
    async def scenario() -> None:
        tool = _OutOfOrderReadTool()
        tool.unknown_queries = {"query-0", "query-1"}
        harness = make_runtime(model=_TwoReadStreamModel(), tool=tool)  # type: ignore[arg-type]
        context = replace(
            make_context(run_id="run-scheduler-unknown-reads"),
            scheduler_scope_key="workspace:trusted",
        )
        request = make_run_request(session_id=context.session_id)
        run = asyncio.create_task(harness.runtime.run(request, context))
        try:
            await asyncio.wait_for(tool.both_started.wait(), timeout=1)
            tool.release_second.set()
            tool.release_first.set()
            with pytest.raises(RecoveryError, match="requires reconciliation"):
                await asyncio.wait_for(run, timeout=2)

            checkpoint = await harness.journal.load_checkpoint(context.run_id)
            assert checkpoint is not None
            proposals = checkpoint.serialized_control_state["streamed_proposals"]
            invocation_ids = [str(item["invocation_id"]) for item in proposals]
            state = await harness.journal.load_run(context.run_id)
            assert state is not None
            assert state.status is RunStatus.WAITING_RECONCILIATION
            assert state.pending_invocation_ref == invocation_ids[0]
            for invocation_id in invocation_ids:
                result = await harness.journal.load_result(invocation_id)
                assert result is not None and result.status is ToolStatus.UNKNOWN_OUTCOME

            for index, invocation_id in enumerate(invocation_ids):
                current_state = state
                assert current_state.pending_invocation_ref == invocation_id
                reconciliation = ReconcileInvocationCommand(
                    command_id=f"resolve-parallel-read-{index}",
                    expected_state_version=current_state.state_version,
                    actor=CommandActor(
                        principal_id=context.principal_id,
                        principal_kind=context.principal_kind,
                        authorization_subject_ref=context.authorization_subject_ref,
                        delegation_ref=context.delegation_ref,
                        tenant_id=context.tenant_id,
                        session_id=context.session_id,
                    ),
                    run_id=context.run_id,
                    invocation_id=invocation_id,
                    outcome=ReconciliationOutcome.CONFIRMED_SUCCEEDED,
                    output={"query": f"query-{index}", "items": []},
                )
                outcome = await harness.runtime.resume(
                    request,
                    context,
                    reconciliation=reconciliation,
                )
                state = outcome.state
                if index == 0:
                    assert state.status is RunStatus.WAITING_RECONCILIATION
                    assert state.pending_invocation_ref == invocation_ids[1]

            assert outcome.state.status is RunStatus.SUCCEEDED
            assert [
                json.loads(item.content)["output"]["query"] for item in outcome.observations
            ] == [
                "query-0",
                "query-1",
            ]
        finally:
            tool.release_first.set()
            tool.release_second.set()
            if not run.done():
                await asyncio.gather(run, return_exceptions=True)

    asyncio.run(scenario())


def test_unknown_read_pointer_survives_a_later_success_commit_and_restart() -> None:
    async def scenario() -> None:
        tool = _OutOfOrderReadTool()
        tool.unknown_queries = {"query-0"}
        harness = make_runtime(
            model=_TwoReadStreamModel(hold_completion=True),
            tool=tool,  # type: ignore[arg-type]
        )
        context = replace(
            make_context(run_id="run-scheduler-mixed-recovery"),
            scheduler_scope_key="workspace:trusted",
        )
        request = make_run_request(session_id=context.session_id)
        original_complete = harness.runtime._complete_streamed_tool

        async def wait_for_unknown_model_failure() -> None:
            for _ in range(1_000):
                events = await harness.journal.list_events(context.run_id)
                if any(
                    event.event_type == "model.failed"
                    and event.payload.get("error_code") == "tool_outcome_unknown"
                    for event in events
                ):
                    return
                await asyncio.sleep(0.001)
            raise AssertionError("unknown streamed result was not made durable")

        async def stop_after_success(*args: Any, **kwargs: Any) -> None:
            await original_complete(*args, **kwargs)
            active = args[1]
            result = args[2]
            if active.proposal_index == 1 and result.status is ToolStatus.SUCCEEDED:
                raise _SimulatedReadProcessStop

        harness.runtime._complete_streamed_tool = stop_after_success  # type: ignore[method-assign]
        run = asyncio.create_task(harness.runtime.run(request, context))
        try:
            await asyncio.wait_for(tool.both_started.wait(), timeout=1)
            tool.release_first.set()
            await asyncio.wait_for(wait_for_unknown_model_failure(), timeout=1.5)
            tool.release_second.set()
            with pytest.raises(_SimulatedReadProcessStop):
                await asyncio.wait_for(run, timeout=2)

            checkpoint = await harness.journal.load_checkpoint(context.run_id)
            state = await harness.journal.load_run(context.run_id)
            assert checkpoint is not None and state is not None
            proposals = checkpoint.serialized_control_state["streamed_proposals"]
            first_invocation_id = str(proposals[0]["invocation_id"])
            first_invocation = await harness.journal.load_invocation(first_invocation_id)
            assert first_invocation is not None
            assert state.pending_invocation_ref == first_invocation_id
            assert state.current_step_id == first_invocation.step_id
            assert state.budget_snapshot.reserved_tool_calls == 1

            restarted = make_runtime(
                model=_TwoReadStreamModel(),
                tool=tool,  # type: ignore[arg-type]
                journal=harness.journal,
            ).runtime
            with pytest.raises(RecoveryError, match="unknown and requires reconciliation"):
                await asyncio.wait_for(restarted.resume(request, context), timeout=2)
            recovered_state = await harness.journal.load_run(context.run_id)
            assert recovered_state is not None
            assert recovered_state.status is RunStatus.WAITING_RECONCILIATION
            assert recovered_state.pending_invocation_ref == first_invocation_id
        finally:
            tool.release_first.set()
            tool.release_second.set()
            if not run.done():
                await asyncio.gather(run, return_exceptions=True)

    asyncio.run(scenario())


def test_multiple_unknown_result_crash_keeps_earliest_reconciliation_pointer() -> None:
    async def scenario() -> None:
        tool = _OutOfOrderReadTool()
        tool.unknown_queries = {"query-0", "query-1"}
        harness = make_runtime(
            model=_TwoReadStreamModel(hold_completion=True),
            tool=tool,  # type: ignore[arg-type]
        )
        context = replace(
            make_context(run_id="run-scheduler-multi-unknown-crash"),
            scheduler_scope_key="workspace:trusted",
        )
        request = make_run_request(session_id=context.session_id)
        original_complete = harness.runtime._complete_streamed_tool

        async def wait_for_unknown_model_failure() -> None:
            for _ in range(1_000):
                events = await harness.journal.list_events(context.run_id)
                if any(
                    event.event_type == "model.failed"
                    and event.payload.get("error_code") == "tool_outcome_unknown"
                    for event in events
                ):
                    return
                await asyncio.sleep(0.001)
            raise AssertionError("unknown streamed result was not made durable")

        async def stop_after_later_unknown(*args: Any, **kwargs: Any) -> None:
            await original_complete(*args, **kwargs)
            active = args[1]
            result = args[2]
            if active.proposal_index == 1 and result.status is ToolStatus.UNKNOWN_OUTCOME:
                raise _SimulatedReadProcessStop

        harness.runtime._complete_streamed_tool = stop_after_later_unknown  # type: ignore[method-assign]
        run = asyncio.create_task(harness.runtime.run(request, context))
        try:
            await asyncio.wait_for(tool.both_started.wait(), timeout=1)
            tool.release_first.set()
            await asyncio.wait_for(wait_for_unknown_model_failure(), timeout=1.5)
            tool.release_second.set()
            with pytest.raises(_SimulatedReadProcessStop):
                await asyncio.wait_for(run, timeout=2)

            checkpoint = await harness.journal.load_checkpoint(context.run_id)
            state = await harness.journal.load_run(context.run_id)
            assert checkpoint is not None and state is not None
            proposals = checkpoint.serialized_control_state["streamed_proposals"]
            invocation_ids = [str(item["invocation_id"]) for item in proposals]
            assert proposals[0]["status"] == "waiting_reconciliation"
            assert proposals[1]["status"] == "waiting_reconciliation"
            assert state.status is RunStatus.WAITING_RECONCILIATION
            assert state.pending_invocation_ref == invocation_ids[0]
            first_result = await harness.journal.load_result(invocation_ids[0])
            assert first_result is not None
            assert first_result.status is ToolStatus.UNKNOWN_OUTCOME
            later_result = await harness.journal.load_result(invocation_ids[1])
            assert later_result is not None
            assert later_result.status is ToolStatus.UNKNOWN_OUTCOME
        finally:
            tool.release_first.set()
            tool.release_second.set()
            if not run.done():
                await asyncio.gather(run, return_exceptions=True)

    asyncio.run(scenario())


def test_restart_recovers_each_inflight_parallel_read_in_order() -> None:
    async def scenario() -> None:
        model = _TwoReadStreamModel()
        tool = _StopAfterParallelReadsStart()
        harness = make_runtime(model=model, tool=tool)  # type: ignore[arg-type]
        tool.journal = harness.journal
        context = replace(
            make_context(run_id="run-scheduler-parallel-recovery"),
            scheduler_scope_key="workspace:trusted",
        )
        request = make_run_request(session_id=context.session_id)
        run = asyncio.create_task(harness.runtime.run(request, context))

        try:
            with pytest.raises(_SimulatedReadProcessStop):
                await asyncio.wait_for(run, timeout=2)
            checkpoint = await harness.journal.load_checkpoint(context.run_id)
            assert checkpoint is not None
            assert [
                item["status"] for item in checkpoint.serialized_control_state["streamed_proposals"]
            ] == ["in_flight", "in_flight"]
            assert (
                sum(
                    item.status.value == "started"
                    for item in await harness.journal.list_steps(context.run_id)
                )
                == 2
            )

            tool.release.set()
            restarted = make_runtime(
                model=model,
                tool=tool,  # type: ignore[arg-type]
                journal=harness.journal,
            ).runtime
            recovered = await asyncio.wait_for(
                restarted.resume(request, context),
                timeout=2,
            )

            assert recovered.state.status is RunStatus.SUCCEEDED
            assert model.calls == 2
            assert tool.queries.count("query-0") == 2
            assert tool.queries.count("query-1") == 2
            assert [
                json.loads(item.content)["output"]["query"] for item in recovered.observations
            ] == ["query-0", "query-1"]
        finally:
            tool.release.set()
            if not run.done():
                await asyncio.gather(run, return_exceptions=True)

    asyncio.run(scenario())


def test_cancelling_a_queued_runtime_tool_never_calls_its_adapter() -> None:
    async def scenario() -> None:
        model = _OneReadPerRunStreamModel()
        tool = _SerialGateTool()
        scheduler = _TrackingScheduler()
        definition = replace(FAKE_SEARCH_CAPABILITY, concurrency_class=ConcurrencyClass.SERIAL)
        harness = make_runtime(
            model=model,  # type: ignore[arg-type]
            definitions=(definition,),
            tool=tool,  # type: ignore[arg-type]
            tool_scheduler=scheduler,
        )
        context_a, context_b = _paired_contexts()
        token_a, token_b = CancellationToken(), CancellationToken()
        run_a = asyncio.create_task(
            harness.runtime.run(
                make_run_request(session_id=context_a.session_id),
                context_a,
                cancellation=token_a,
            )
        )
        run_b = asyncio.create_task(
            harness.runtime.run(
                make_run_request(session_id=context_b.session_id),
                context_b,
                cancellation=token_b,
            )
        )
        try:
            first_invocation = await asyncio.wait_for(tool.started.get(), timeout=1)
            await asyncio.wait_for(model.all_proposals_ready.wait(), timeout=1)
            await asyncio.wait_for(scheduler.second_lease_requested.wait(), timeout=1)
            waiting_token = token_b if first_invocation.run_id == context_a.run_id else token_a
            waiting_task = run_b if waiting_token is token_b else run_a
            waiting_token.cancel()
            cancelled = await asyncio.wait_for(waiting_task, timeout=1)
            assert cancelled.state.status is RunStatus.CANCELLED
            assert cancelled.state.budget_snapshot.used_tool_calls == 0
            assert cancelled.state.budget_snapshot.reserved_tool_calls == 0
            assert len(tool.invocations) == 1
            tool.release.set()
            completed = await asyncio.wait_for(
                run_a if waiting_task is run_b else run_b,
                timeout=2,
            )
            assert completed.state.status is RunStatus.SUCCEEDED
            assert len(tool.invocations) == 1
        finally:
            tool.release.set()
            for task in (run_a, run_b):
                if not task.done():
                    await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())


def test_streamed_parallel_reads_are_serialized_into_proposal_order() -> None:
    async def scenario() -> None:
        tool = _OutOfOrderReadTool()
        tool.fail_query_0 = True
        harness = make_runtime(model=_TwoReadStreamModel(), tool=tool)  # type: ignore[arg-type]
        context = replace(
            make_context(run_id="run-scheduler-runtime"),
            scheduler_scope_key="workspace:trusted",
        )
        request = make_run_request(session_id=context.session_id)
        run = asyncio.create_task(harness.runtime.run(request, context))
        try:
            await asyncio.wait_for(tool.both_started.wait(), timeout=1)
            assert not run.done()
            tool.release_second.set()
            await asyncio.sleep(0)
            assert not run.done()
            tool.release_first.set()
            outcome = await asyncio.wait_for(run, timeout=2)

            assert outcome.state.status is RunStatus.SUCCEEDED
            assert [item.status for item in outcome.observations] == [
                ToolStatus.FAILED,
                ToolStatus.SUCCEEDED,
            ]
            assert outcome.observations[0].error_code == "known_read_failure"
            assert json.loads(outcome.observations[1].content)["output"]["query"] == "query-1"
            assert len(outcome.snapshots) == 2
            tool_messages = [
                message.content
                for message in outcome.model_requests[1].messages
                if message.source.kind is SourceKind.TOOL_RESULT
            ]
            assert json.loads(tool_messages[0])["error_code"] == "known_read_failure"
            assert (
                json.loads(json.loads(tool_messages[1])["result"])["output"]["query"] == "query-1"
            )
            checkpoint = await harness.journal.load_checkpoint(context.run_id)
            assert checkpoint is not None
            assert [item.invocation_id for item in outcome.observations] == list(
                checkpoint.serialized_control_state["observation_refs"]
            )
        finally:
            tool.release_first.set()
            tool.release_second.set()
            if not run.done():
                await asyncio.gather(run, return_exceptions=True)

    asyncio.run(scenario())
