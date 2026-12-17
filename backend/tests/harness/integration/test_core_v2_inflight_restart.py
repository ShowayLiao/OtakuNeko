"""W5: a committed streamed write is never re-dispatched after a restart."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace

import pytest
from tests.harness.acceptance.test_batch06_approval import WRITE_CAPABILITY
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import make_context

from harness_adapters.fakes.models import fake_model_capabilities
from harness_adapters.fakes.tools import FAKE_SEARCH_CAPABILITY
from harness_adapters.state.inmemory import InMemoryRunJournal
from harness_core.contracts.approval import ApprovalDecision, SubmitApprovalCommand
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
    ModelStreamOpened,
    ModelToolCallBlockClosed,
    ModelToolCallChunk,
    ToolProposal,
    ToolProposalReady,
)
from harness_core.contracts.reconciliation import (
    ReconciliationObservation,
    ReconciliationOutcome,
)
from harness_core.contracts.session import CommandActor
from harness_core.contracts.tools import (
    CapabilityDefinition,
    ReconciliationMode,
    ToolErrorCategory,
    ToolResult,
    ToolStatus,
)
from harness_core.runtime.engine import RecoveryError
from harness_core.tools.scheduler import ToolScheduler


class _ReconciliationScheduler(ToolScheduler):
    def __init__(self) -> None:
        super().__init__()
        self.query_lease_requests = 0
        self.second_query_lease_requested = asyncio.Event()

    @asynccontextmanager
    async def lease(
        self,
        *,
        definition: CapabilityDefinition,
        context: ExecutionContext,
    ) -> AsyncIterator[None]:
        if definition.action_id == "save":
            self.query_lease_requests += 1
            if self.query_lease_requests == 2:
                self.second_query_lease_requested.set()
        async with super().lease(definition=definition, context=context):
            yield


class SimulatedProcessStop(BaseException):
    """The external write completed but its result was not journaled."""


class _ApprovedWriteStream:
    capabilities = fake_model_capabilities()

    def __init__(self) -> None:
        self.calls = 0
        self.proposal = ToolProposal(
            proposal_id="proposal-save",
            capability_id="anime",
            capability_version="1.0.0",
            action_id="save",
            arguments={"resource_id": "resource-7", "secret_note": "private"},
        )

    async def infer(self, request: ModelRequest) -> ModelResponse:
        raise AssertionError("stream-capable model must use stream_control")

    async def stream_control(self, request: ModelRequest) -> AsyncIterator[object]:
        self.calls += 1
        yield ModelStreamOpened(
            model_call_id=request.model_call_id,
            provider_id="scripted",
            ordered_offset=0,
        )
        if self.calls > 1:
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
                            content="saved after approval",
                        ),
                    ),
                    finish_reason=FinishReason.STOP,
                ),
                ordered_offset=1,
            )
            return
        yield ModelToolCallChunk(
            model_call_id=request.model_call_id,
            proposal_index=0,
            provider_tool_id=self.proposal.proposal_id,
            tool_name_delta="save",
            arguments_delta='{"resource_id":"resource-7","secret_note":"private"}',
            ordered_offset=1,
        )
        yield ModelToolCallBlockClosed(
            model_call_id=request.model_call_id,
            proposal_index=0,
            provider_tool_id=self.proposal.proposal_id,
            ordered_offset=2,
        )
        yield ToolProposalReady(
            model_call_id=request.model_call_id,
            proposal_index=0,
            proposal=self.proposal,
            provider_tool_id=self.proposal.proposal_id,
            ordered_offset=3,
        )
        yield ModelCompleted(
            model_call_id=request.model_call_id,
            response=ModelResponse(
                model_call_id=request.model_call_id,
                provider_id="scripted",
                model_id="scripted-v1",
                decision=ModelDecision(
                    kind=DecisionKind.INVOKE,
                    proposals=(self.proposal,),
                ),
                finish_reason=FinishReason.TOOL_PROPOSALS,
            ),
            ordered_offset=4,
        )


class _WriteThatStopsAfterEffect:
    def __init__(self) -> None:
        self.invocations = 0

    async def invoke(self, invocation, context) -> ToolResult:
        self.invocations += 1
        raise SimulatedProcessStop("write may have completed")


class _SuccessfulWrite:
    def __init__(self) -> None:
        self.invocations = 0

    async def invoke(self, invocation, context) -> ToolResult:
        self.invocations += 1
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            output={"saved": True},
        )


class _UnknownWriteWithDelayedQuery:
    def __init__(self) -> None:
        self.invocations: list[object] = []
        self.query_started = asyncio.Event()
        self.release_query = asyncio.Event()

    async def invoke(self, invocation, _context) -> ToolResult:
        self.invocations.append(invocation)
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.UNKNOWN_OUTCOME,
            attempt=invocation.attempt,
            error_category=ToolErrorCategory.UNKNOWN_OUTCOME,
            error_code="write_outcome_unknown",
        )

    async def query_outcome(self, invocation, _context) -> ReconciliationObservation:
        self.query_started.set()
        await self.release_query.wait()
        return ReconciliationObservation(
            invocation_id=invocation.invocation_id,
            outcome=ReconciliationOutcome.CONFIRMED_SUCCEEDED,
            output={"saved": True},
        )


def _approval_command(waiting, context, *, command_id: str) -> SubmitApprovalCommand:
    assert waiting.state.pending_approval_ref is not None
    return SubmitApprovalCommand(
        command_id=command_id,
        expected_state_version=waiting.state.state_version,
        actor=CommandActor(
            principal_id=context.principal_id,
            tenant_id=context.tenant_id,
            session_id=context.session_id,
        ),
        run_id=context.run_id,
        approval_id=waiting.state.pending_approval_ref,
        decision=ApprovalDecision.APPROVE,
    )


def test_approved_streamed_write_with_missing_result_waits_for_reconciliation() -> None:
    async def scenario() -> None:
        model = _ApprovedWriteStream()
        tool = _WriteThatStopsAfterEffect()
        journal = InMemoryRunJournal()
        request = make_run_request(client_request_id="w5-write-restart")
        context = make_context(
            run_id="run-w5-write-restart",
            scopes=frozenset({"anime:write"}),
        )
        runtime = make_runtime(
            model=model,
            definitions=(WRITE_CAPABILITY,),
            tool=tool,
            journal=journal,
        ).runtime

        waiting = await runtime.run(request, context)
        assert waiting.state.status is RunStatus.WAITING_APPROVAL
        assert waiting.state.pending_approval_ref is not None
        await runtime.submit_approval(
            _approval_command(waiting, context, command_id="w5-approve-write")
        )

        with pytest.raises(SimulatedProcessStop):
            await runtime.resume(request, context)
        assert tool.invocations == 1

        restarted = make_runtime(
            model=model,
            definitions=(WRITE_CAPABILITY,),
            tool=tool,
            journal=journal,
        ).runtime
        recovered = await restarted.resume(request, context)
        assert recovered.state.status is RunStatus.WAITING_RECONCILIATION
        assert tool.invocations == 1
        checkpoint = await journal.load_checkpoint(context.run_id)
        assert checkpoint is not None
        streamed = checkpoint.serialized_control_state["streamed_proposals"][0]
        assert streamed["status"] == "waiting_reconciliation"

    asyncio.run(scenario())


def test_approved_streamed_write_commits_result_before_next_model_call() -> None:
    async def scenario() -> None:
        model = _ApprovedWriteStream()
        tool = _SuccessfulWrite()
        journal = InMemoryRunJournal()
        request = make_run_request(client_request_id="w5-write-success")
        context = make_context(
            run_id="run-w5-write-success",
            scopes=frozenset({"anime:write"}),
        )
        runtime = make_runtime(
            model=model,
            definitions=(WRITE_CAPABILITY,),
            tool=tool,
            journal=journal,
        ).runtime

        waiting = await runtime.run(request, context)
        await runtime.submit_approval(
            _approval_command(waiting, context, command_id="w5-approve-success")
        )
        completed = await runtime.resume(request, context)

        assert completed.state.status is RunStatus.SUCCEEDED
        assert completed.final_answer is not None
        assert completed.final_answer.content == "saved after approval"
        assert tool.invocations == 1
        assert model.calls == 2
        facts = await journal.list_facts(context.run_id, after_sequence=0)
        assert any(
            fact.fact_type == "ToolResultCommitted"
            and fact.payload["proposal_index"] == 0
            and fact.payload["status"] == "succeeded"
            for fact in facts
        )

    asyncio.run(scenario())


def test_reconciliation_query_waits_for_the_same_scope_scheduler_lease() -> None:
    async def scenario() -> None:
        model = _ApprovedWriteStream()
        tool = _UnknownWriteWithDelayedQuery()
        scheduler = _ReconciliationScheduler()
        harness = make_runtime(
            model=model,
            definitions=(replace(WRITE_CAPABILITY, reconciliation_mode=ReconciliationMode.QUERY),),
            tool=tool,  # type: ignore[arg-type]
            reconciliation_port=tool,  # type: ignore[arg-type]
            tool_scheduler=scheduler,
        )
        context = make_context(
            run_id="run-scheduled-reconciliation-query",
            scopes=frozenset({"anime:write"}),
            scheduler_scope_key="workspace:same-scope",
        )
        request = make_run_request(client_request_id="scheduled-reconciliation-query")
        waiting = await harness.runtime.run(request, context)
        assert waiting.state.status is RunStatus.WAITING_APPROVAL
        await harness.runtime.submit_approval(
            _approval_command(waiting, context, command_id="approve-scheduled-reconciliation")
        )
        with pytest.raises(RecoveryError, match="requires reconciliation"):
            await harness.runtime.resume(request, context)
        checkpoint = await harness.journal.load_checkpoint(context.run_id)
        assert checkpoint is not None
        assert checkpoint.scheduler_scope_key == context.scheduler_scope_key
        unknown = await harness.journal.load_run(context.run_id)
        assert unknown is not None
        assert unknown.status is RunStatus.WAITING_RECONCILIATION

        release_reader = asyncio.Event()
        reader_started = asyncio.Event()

        async def hold_read_scope() -> None:
            async with scheduler.lease(
                definition=FAKE_SEARCH_CAPABILITY,
                context=make_context(
                    run_id="run-scheduled-reconciliation-reader",
                    tenant_id=context.tenant_id,
                    scheduler_scope_key=context.scheduler_scope_key,
                ),
            ):
                reader_started.set()
                await release_reader.wait()

        holder = asyncio.create_task(hold_read_scope())
        resume: asyncio.Task[object] | None = None
        try:
            await asyncio.wait_for(reader_started.wait(), timeout=1)
            changed_scope_context = replace(
                context,
                scheduler_scope_key="workspace:changed-scope",
            )
            resume = asyncio.create_task(harness.runtime.resume(request, changed_scope_context))
            await asyncio.wait_for(scheduler.second_query_lease_requested.wait(), timeout=1)
            await asyncio.sleep(0)
            assert not tool.query_started.is_set()

            release_reader.set()
            await asyncio.wait_for(tool.query_started.wait(), timeout=1)
            tool.release_query.set()
            completed = await asyncio.wait_for(resume, timeout=2)

            assert completed.state.status is RunStatus.SUCCEEDED
            assert model.calls == 2
            assert len(tool.invocations) == 1
        finally:
            release_reader.set()
            tool.release_query.set()
            if resume is not None and not resume.done():
                await asyncio.gather(resume, return_exceptions=True)
            if not holder.done():
                await asyncio.gather(holder, return_exceptions=True)

    asyncio.run(scenario())
