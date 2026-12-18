"""W5 / Batch207: only complete proposals enter the trusted execution path."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import FIXED_NOW

from harness_adapters.fakes.models import fake_model_capabilities
from harness_adapters.fakes.tools import FakeReadOnlySearchTool
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import SessionService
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
    ModelStreamOpened,
    ModelToolCallBlockClosed,
    ModelToolCallChunk,
    ToolProposal,
    ToolProposalReady,
)

_SECRET_ARGUMENT = "private-argument-must-not-leak"
_PROPOSAL = ToolProposal(
    proposal_id="untrusted-provider-id",
    capability_id="missing-capability",
    capability_version="1.0.0",
    action_id="delete",
    arguments={"query": _SECRET_ARGUMENT},
)


class _InvalidProposalModel:
    capabilities = fake_model_capabilities()

    def __init__(self) -> None:
        self.requests: list[ModelRequest] = []

    async def infer(self, request: ModelRequest) -> ModelResponse:
        raise AssertionError("stream-capable test model must use stream_control")

    async def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
        self.requests.append(request)
        if len(self.requests) > 1:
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

        yield ModelStreamOpened(
            model_call_id=request.model_call_id,
            provider_id="scripted",
            ordered_offset=0,
        )
        yield ModelToolCallChunk(
            model_call_id=request.model_call_id,
            proposal_index=0,
            provider_tool_id=_PROPOSAL.proposal_id,
            tool_name_delta="delete",
            arguments_delta=f'{{"query":"{_SECRET_ARGUMENT}"}}',
            ordered_offset=1,
        )
        yield ModelToolCallBlockClosed(
            model_call_id=request.model_call_id,
            proposal_index=0,
            provider_tool_id=_PROPOSAL.proposal_id,
            ordered_offset=2,
        )
        yield ToolProposalReady(
            model_call_id=request.model_call_id,
            proposal_index=0,
            proposal=_PROPOSAL,
            provider_tool_id=_PROPOSAL.proposal_id,
            ordered_offset=3,
        )
        response = ModelResponse(
            model_call_id=request.model_call_id,
            provider_id="scripted",
            model_id="scripted-v1",
            decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(_PROPOSAL,)),
            finish_reason=FinishReason.TOOL_PROPOSALS,
        )
        yield ModelCompleted(
            model_call_id=request.model_call_id,
            response=response,
            ordered_offset=4,
        )


def test_untrusted_complete_proposal_is_checked_and_private_before_dispatch() -> None:
    async def scenario() -> None:
        model = _InvalidProposalModel()
        tool = FakeReadOnlySearchTool()
        harness = make_runtime(model=model, tool=tool)
        ids = iter(range(1, 1000))
        service = SessionService(
            runtime=harness.runtime,
            journal=harness.journal,
            id_factory=lambda prefix: f"{prefix}-{next(ids)}",
            clock=lambda: FIXED_NOW,
        )
        identity = AuthenticatedIdentity(
            principal_id="user-1",
            principal_kind="user",
            tenant_id="tenant-1",
            roles=frozenset({"user"}),
            scopes=frozenset({"anime:read"}),
            capability_allowlist=frozenset({"anime"}),
            policy_version="policy-1",
        )
        session = service.create_session(identity)
        outcome = await service.run(
            identity,
            make_run_request(session_id=session.session_id, text="test"),
        )

        assert outcome.state.status is RunStatus.SUCCEEDED
        assert tool.invocations == ()
        public = repr([event.to_dict() for event in outcome.events])
        assert _SECRET_ARGUMENT not in public
        facts = await harness.journal.list_facts(outcome.state.run_id)
        assert any(_SECRET_ARGUMENT in repr(fact.payload) for fact in facts)

    asyncio.run(scenario())
