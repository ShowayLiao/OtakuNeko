"""W5：完整工具提案必须在模型流关闭前进入受控执行。"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import FIXED_NOW, make_context

from harness_adapters.fakes.models import fake_model_capabilities
from harness_adapters.fakes.tools import FakeReadOnlySearchTool
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import SessionService
from harness_core.contracts.approval import (
    ApprovalDecision,
    ApprovalStatus,
    SubmitApprovalCommand,
)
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
    ModelStreamFact,
    ModelStreamFailed,
    ModelStreamOpened,
    ModelToolCallBlockClosed,
    ModelToolCallChunk,
    ToolProposal,
    ToolProposalReady,
)
from harness_core.contracts.session import CommandActor
from harness_core.contracts.tools import (
    CapabilityDefinition,
    ConcurrencyClass,
    EffectClass,
    IdempotencyRequirement,
    RetryClass,
    RiskClass,
    ToolInvocation,
    ToolResult,
    ToolStatus,
)

_PROPOSAL = ToolProposal(
    proposal_id="proposal-1",
    capability_id="anime",
    capability_version="1.0.0",
    action_id="search",
    arguments={"query": "科幻"},
)


class _GatedStreamModel:
    capabilities = fake_model_capabilities()

    def __init__(self) -> None:
        self.requests: list[ModelRequest] = []
        self.partial_emitted = asyncio.Event()
        self.close_proposal = asyncio.Event()
        self.proposal_ready = asyncio.Event()
        self.complete_model = asyncio.Event()
        self.model_completed = asyncio.Event()
        self.second_request = asyncio.Event()

    async def infer(self, request: ModelRequest) -> ModelResponse:
        raise AssertionError("stream-capable test model must use stream_control")

    async def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
        self.requests.append(request)
        if len(self.requests) > 1:
            self.second_request.set()
            response = ModelResponse(
                model_call_id=request.model_call_id,
                provider_id="scripted",
                model_id="scripted-v1",
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(disposition=Disposition.ANSWERED, content="完成"),
                ),
                finish_reason=FinishReason.STOP,
            )
            yield ModelStreamOpened(
                model_call_id=request.model_call_id,
                provider_id="scripted",
                ordered_offset=0,
            )
            self.model_completed.set()
            yield ModelCompleted(
                model_call_id=request.model_call_id,
                response=response,
                ordered_offset=1,
            )
            return

        proposal = _PROPOSAL
        yield ModelStreamOpened(
            model_call_id=request.model_call_id,
            provider_id="scripted",
            ordered_offset=0,
        )
        yield ModelToolCallChunk(
            model_call_id=request.model_call_id,
            proposal_index=0,
            provider_tool_id=proposal.proposal_id,
            tool_name_delta="search",
            arguments_delta='{"query":',
            ordered_offset=1,
        )
        self.partial_emitted.set()
        await self.close_proposal.wait()
        yield ModelToolCallChunk(
            model_call_id=request.model_call_id,
            proposal_index=0,
            provider_tool_id=proposal.proposal_id,
            arguments_delta='"科幻"}',
            ordered_offset=2,
        )
        yield ModelToolCallBlockClosed(
            model_call_id=request.model_call_id,
            proposal_index=0,
            provider_tool_id=proposal.proposal_id,
            ordered_offset=3,
        )
        yield ToolProposalReady(
            model_call_id=request.model_call_id,
            proposal_index=0,
            proposal=proposal,
            provider_tool_id=proposal.proposal_id,
            ordered_offset=4,
        )
        self.proposal_ready.set()
        await self.complete_model.wait()
        response = ModelResponse(
            model_call_id=request.model_call_id,
            provider_id="scripted",
            model_id="scripted-v1",
            decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(proposal,)),
            finish_reason=FinishReason.TOOL_PROPOSALS,
        )
        self.model_completed.set()
        yield ModelCompleted(
            model_call_id=request.model_call_id,
            response=response,
            ordered_offset=5,
        )


class _GatedReadTool(FakeReadOnlySearchTool):
    def __init__(self) -> None:
        super().__init__()
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.finished = asyncio.Event()

    async def invoke(self, invocation, context) -> ToolResult:
        self.started.set()
        await self.release.wait()
        try:
            return await super().invoke(invocation, context)
        finally:
            self.finished.set()


def _identity() -> AuthenticatedIdentity:
    return AuthenticatedIdentity(
        principal_id="user-1",
        principal_kind="user",
        tenant_id="tenant-1",
        roles=frozenset({"user"}),
        scopes=frozenset({"anime:read"}),
        capability_allowlist=frozenset({"anime"}),
        policy_version="policy-1",
    )


def _service(
    model: _GatedStreamModel,
    tool: _GatedReadTool,
    *,
    context_limit: int = 4096,
    budget: Any = None,
) -> SessionService:
    service, _ = _service_with_journal(model, tool, context_limit=context_limit, budget=budget)
    return service


def _service_with_journal(model, tool, *, context_limit: int = 4096, budget: Any = None):
    harness = make_runtime(model=model, tool=tool, context_limit=context_limit, budget=budget)
    ids = iter(range(1, 1000))
    return (
        SessionService(
            runtime=harness.runtime,
            journal=harness.journal,
            id_factory=lambda prefix: f"{prefix}-{next(ids)}",
            clock=lambda: FIXED_NOW,
        ),
        harness.journal,
    )


@pytest.mark.parametrize("model_finishes_first", [True, False])
def test_complete_tool_block_overlaps_model_stream_and_waits_for_both_sides(
    model_finishes_first: bool,
) -> None:
    async def scenario() -> None:
        model = _GatedStreamModel()
        tool = _GatedReadTool()
        service = _service(model, tool)
        identity = _identity()
        session = service.create_session(identity)
        run = asyncio.create_task(
            service.run(
                identity,
                make_run_request(session_id=session.session_id, text="查找科幻动画"),
            )
        )
        try:
            await asyncio.wait_for(model.partial_emitted.wait(), timeout=1)
            await asyncio.sleep(0)
            assert not tool.started.is_set()

            model.close_proposal.set()
            await asyncio.wait_for(model.proposal_ready.wait(), timeout=1)
            await asyncio.sleep(0)
            assert not run.done(), None if not run.done() else repr(run.exception())
            await asyncio.wait_for(tool.started.wait(), timeout=1)

            if model_finishes_first:
                model.complete_model.set()
                await asyncio.wait_for(model.model_completed.wait(), timeout=1)
                assert not tool.finished.is_set()
                assert len(model.requests) == 1
                tool.release.set()
            else:
                tool.release.set()
                await asyncio.wait_for(tool.finished.wait(), timeout=1)
                await asyncio.sleep(0.02)
                assert not model.second_request.is_set()
                model.complete_model.set()

            outcome = await asyncio.wait_for(run, timeout=2)
            assert outcome.state.status is RunStatus.SUCCEEDED, [
                (event.event_type, event.payload) for event in outcome.events
            ]
            assert outcome.final_answer is not None
            assert outcome.final_answer.content == "完成"
            assert len(tool.invocations) == 1
            assert model.second_request.is_set()
        finally:
            model.close_proposal.set()
            model.complete_model.set()
            tool.release.set()
            if not run.done():
                await asyncio.gather(run, return_exceptions=True)

    asyncio.run(scenario())


class _FailureAfterTwoReadyProposalsModel:
    capabilities = fake_model_capabilities()

    def __init__(self) -> None:
        self.failure_emitted = asyncio.Event()

    async def infer(self, request: ModelRequest) -> ModelResponse:
        raise AssertionError("stream-capable test model must use stream_control")

    async def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
        yield ModelStreamOpened(
            model_call_id=request.model_call_id,
            provider_id="scripted",
            ordered_offset=0,
        )
        proposals = (
            _PROPOSAL,
            ToolProposal(
                proposal_id="proposal-2",
                capability_id="anime",
                capability_version="1.0.0",
                action_id="search",
                arguments={"query": "robots"},
            ),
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
        self.failure_emitted.set()
        yield ModelStreamFailed(
            model_call_id=request.model_call_id,
            error_code="provider_transport_error",
            ordered_offset=offset,
        )


class _RaisingStreamModel:
    capabilities = fake_model_capabilities()

    async def infer(self, request: ModelRequest) -> ModelResponse:
        raise AssertionError("stream-capable test model must use stream_control")

    async def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
        yield ModelStreamOpened(
            model_call_id=request.model_call_id,
            provider_id="scripted",
            ordered_offset=0,
        )
        raise RuntimeError("private provider response detail")


def test_plain_model_stream_exception_commits_safe_failed_run() -> None:
    async def scenario() -> None:
        service = _service(_RaisingStreamModel(), _GatedReadTool())  # type: ignore[arg-type]
        identity = _identity()
        session = service.create_session(identity)

        outcome = await service.run(
            identity,
            make_run_request(session_id=session.session_id, text="test provider failure"),
        )

        assert outcome.state.status is RunStatus.FAILED
        assert outcome.result is not None
        assert outcome.result.safe_error_code == "model_error"

    asyncio.run(scenario())


def test_model_stream_failure_settles_already_dispatched_ready_proposals() -> None:
    async def scenario() -> None:
        model = _FailureAfterTwoReadyProposalsModel()
        tool = _GatedReadTool()
        service, journal = _service_with_journal(model, tool)
        identity = _identity()
        session = service.create_session(identity)
        run = asyncio.create_task(
            service.run(
                identity,
                make_run_request(session_id=session.session_id, text="run two tools"),
            )
        )
        try:
            await asyncio.wait_for(tool.started.wait(), timeout=1)
            await asyncio.wait_for(model.failure_emitted.wait(), timeout=1)

            async def wait_until_failure_committed() -> None:
                while True:
                    events = await journal.list_events("run-2")
                    if any(event.event_type == "model.failed" for event in events):
                        return
                    await asyncio.sleep(0)

            await asyncio.wait_for(wait_until_failure_committed(), timeout=1)
            tool.release.set()
            outcome = await asyncio.wait_for(run, timeout=2)

            assert outcome.state.status is RunStatus.FAILED
            assert len(tool.invocations) == 2
            assert [observation.status for observation in outcome.observations] == [
                ToolStatus.SUCCEEDED,
                ToolStatus.SUCCEEDED,
            ]
        finally:
            tool.release.set()
            if not run.done():
                await asyncio.gather(run, return_exceptions=True)

    asyncio.run(scenario())


_APPROVAL_REQUIRED_CAPABILITY = CapabilityDefinition(
    capability_id="anime",
    capability_version="1.0.0",
    action_id="save",
    description="Save an item after approval.",
    input_schema={
        "type": "object",
        "properties": {"resource_id": {"type": "string"}},
        "required": ["resource_id"],
        "additionalProperties": False,
    },
    output_schema={"type": "object", "properties": {"saved": {"type": "boolean"}}},
    effect_class=EffectClass.WRITE,
    risk_class=RiskClass.MEDIUM,
    permission_requirements=("anime:write",),
    approval_policy_ref="test-write-v1",
    timeout_seconds=5.0,
    retry_class=RetryClass.NO_RETRY,
    idempotency_requirement=IdempotencyRequirement.REQUIRED,
    concurrency_class=ConcurrencyClass.SERIAL,
)


class _ApprovalStreamFailureModel:
    capabilities = fake_model_capabilities()

    async def infer(self, request: ModelRequest) -> ModelResponse:
        raise AssertionError("stream-capable test model must use stream_control")

    async def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
        proposal = ToolProposal(
            proposal_id="save-1",
            capability_id="anime",
            capability_version="1.0.0",
            action_id="save",
            arguments={"resource_id": "item-1"},
        )
        yield ModelStreamOpened(
            model_call_id=request.model_call_id,
            provider_id="scripted",
            ordered_offset=0,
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
        yield ModelStreamFailed(
            model_call_id=request.model_call_id,
            error_code="provider_transport_error",
            ordered_offset=3,
        )


class _WriteTool:
    def __init__(self) -> None:
        self.invocations: list[ToolInvocation] = []

    async def invoke(self, invocation: ToolInvocation, _context) -> ToolResult:
        self.invocations.append(invocation)
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            output={"saved": True},
        )


def test_approved_streamed_proposal_is_revoked_after_model_stream_failure() -> None:
    async def scenario() -> None:
        tool = _WriteTool()
        harness = make_runtime(
            model=_ApprovalStreamFailureModel(),  # type: ignore[arg-type]
            definitions=(_APPROVAL_REQUIRED_CAPABILITY,),
            tool=tool,  # type: ignore[arg-type]
        )
        context = make_context(
            run_id="run-stream-approval",
            scopes=frozenset({"anime:write"}),
        )
        request = make_run_request(session_id=context.session_id)
        waiting = await harness.runtime.run(request, context)

        assert waiting.state.status is RunStatus.WAITING_APPROVAL
        approval_id = waiting.state.pending_approval_ref
        assert approval_id is not None
        await harness.runtime.submit_approval(
            SubmitApprovalCommand(
                command_id="approve-streamed-write",
                expected_state_version=waiting.state.state_version,
                actor=CommandActor(
                    principal_id="user-1",
                    tenant_id="tenant-1",
                    session_id=context.session_id,
                ),
                run_id=context.run_id,
                approval_id=approval_id,
                decision=ApprovalDecision.APPROVE,
            )
        )

        outcome = await harness.runtime.resume(request, context)
        persisted_approval = await harness.journal.load_approval(approval_id)

        assert outcome.state.status is RunStatus.FAILED
        assert outcome.result is not None
        assert outcome.result.safe_error_code == "model_stream_failed"
        assert persisted_approval is not None
        assert persisted_approval.status is ApprovalStatus.REVOKED
        assert tool.invocations == []

    asyncio.run(scenario())
