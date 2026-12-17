from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import make_context

from harness_adapters.fakes.models import ScriptedModel, ScriptedTurn, fake_model_capabilities
from harness_adapters.fakes.side_effects import SQLiteSideEffectTool
from harness_adapters.fakes.tools import (
    FAKE_SEARCH_CAPABILITY,
    FAKE_SYNTHETIC_WRITE_CAPABILITY,
)
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_core.contracts.approval import ApprovalDecision, SubmitApprovalCommand
from harness_core.contracts.execution import ExecutionContext, RunStatus
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ToolProposal,
)
from harness_core.contracts.reconciliation import ReconciliationObservation
from harness_core.contracts.session import CommandActor
from harness_core.contracts.tools import (
    CapabilityDefinition,
    ReconciliationMode,
    ToolInvocation,
    ToolResult,
    ToolStatus,
)
from harness_core.ports.journal import RunJournalPort
from harness_core.runtime.engine import RecoveryError


def _model_for(proposal: ToolProposal) -> ScriptedModel:
    return ScriptedModel(
        provider_id="batch209-fake",
        model_id="batch209-script",
        turns=(
            ScriptedTurn(
                decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(proposal,)),
                finish_reason=FinishReason.TOOL_PROPOSALS,
            ),
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(disposition=Disposition.ANSWERED, content="done"),
                ),
                finish_reason=FinishReason.STOP,
            ),
        ),
        capabilities=fake_model_capabilities(),
    )


class _JournalAwareReadPort:
    def __init__(self, journal: RunJournalPort) -> None:
        self.journal = journal
        self.calls: list[tuple[ToolInvocation, ExecutionContext]] = []

    async def invoke(
        self,
        invocation: ToolInvocation,
        context: ExecutionContext,
    ) -> ToolResult:
        self.calls.append((invocation, context))
        assert await self.journal.load_invocation(invocation.invocation_id) == invocation
        assert context.principal_id == invocation.trusted_principal_id
        assert context.tenant_id == invocation.trusted_tenant_id
        assert set(invocation.arguments) == {"query"}
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            attempt=invocation.attempt,
            output={"query": invocation.arguments["query"], "items": []},
        )


class _JournalAwareSideEffectTool(SQLiteSideEffectTool):
    def __init__(self, path: Path, journal: RunJournalPort) -> None:
        super().__init__(path, lose_response=True)
        self.journal = journal
        self.invocations: list[tuple[ToolInvocation, ExecutionContext]] = []
        self.queries: list[tuple[ToolInvocation, ExecutionContext]] = []

    async def invoke(
        self,
        invocation: ToolInvocation,
        context: ExecutionContext,
    ) -> ToolResult:
        assert await self.journal.load_invocation(invocation.invocation_id) == invocation
        assert context.principal_id == invocation.trusted_principal_id
        assert context.tenant_id == invocation.trusted_tenant_id
        assert "tenant_id" not in invocation.arguments
        self.invocations.append((invocation, context))
        return await super().invoke(invocation, context)

    async def query_outcome(
        self,
        invocation: ToolInvocation,
        context: ExecutionContext,
    ) -> ReconciliationObservation:
        self.queries.append((invocation, context))
        return await super().query_outcome(invocation, context)


def test_runtime_projects_and_executes_only_the_pinned_capability_after_intent_commit(
    tmp_path,
) -> None:
    async def scenario() -> None:
        journal = SQLiteRunJournal(tmp_path / "read-journal.sqlite3")
        proposal = ToolProposal(
            proposal_id="proposal-search",
            capability_id=FAKE_SEARCH_CAPABILITY.capability_id,
            capability_version=FAKE_SEARCH_CAPABILITY.capability_version,
            action_id=FAKE_SEARCH_CAPABILITY.action_id,
            arguments={"query": "space"},
        )
        model = _model_for(proposal)
        port = _JournalAwareReadPort(journal)
        context = make_context(
            run_id="run-w7-read",
            capability_allowlist=("anime",),
            scopes=frozenset({"anime:read"}),
        )
        harness = make_runtime(
            model=model,
            definitions=(FAKE_SEARCH_CAPABILITY,),
            tool=port,
            journal=journal,
        )
        try:
            outcome = await harness.runtime.run(
                make_run_request(client_request_id="batch209-read"),
                context,
            )

            assert outcome.state.status is RunStatus.SUCCEEDED
            assert len(port.calls) == 1
            invocation, received_context = port.calls[0]
            assert received_context == context
            assert invocation.capability_version == "1.0.0"
            assert model.requests[0].tool_definitions == harness.registry.list_visible(context)
            assert "permission_requirements" not in model.requests[0].tool_definitions[0].to_dict()
        finally:
            journal.close()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("proposal_capability", "definitions", "allowlist"),
    [
        ("missing", (), ("missing",)),
        ("anime", (FAKE_SEARCH_CAPABILITY,), ()),
    ],
    ids=("unknown", "disabled-by-allowlist"),
)
def test_runtime_never_projects_or_dispatches_unknown_or_disallowed_capabilities(
    proposal_capability: str,
    definitions: tuple[CapabilityDefinition, ...],
    allowlist: tuple[str, ...],
) -> None:
    async def scenario() -> None:
        proposal = ToolProposal(
            proposal_id="proposal-hidden",
            capability_id=proposal_capability,
            capability_version="1.0.0",
            action_id="search",
            arguments={"query": "not allowed"},
        )
        model = _model_for(proposal)
        port = _RecordingReadPort()
        harness = make_runtime(model=model, definitions=definitions, tool=port)
        context = make_context(capability_allowlist=allowlist)

        outcome = await harness.runtime.run(
            make_run_request(client_request_id=f"batch209-{proposal_capability}"),
            context,
        )

        assert outcome.state.status is RunStatus.SUCCEEDED
        assert model.requests[0].tool_definitions == ()
        assert port.calls == []

    asyncio.run(scenario())


def test_approved_write_with_lost_receipt_reconciles_original_invocation_once(tmp_path) -> None:
    async def scenario() -> None:
        journal = SQLiteRunJournal(tmp_path / "write-journal.sqlite3")
        capability = replace(
            FAKE_SYNTHETIC_WRITE_CAPABILITY,
            reconciliation_mode=ReconciliationMode.QUERY,
        )
        proposal = ToolProposal(
            proposal_id="proposal-write",
            capability_id=capability.capability_id,
            capability_version=capability.capability_version,
            action_id=capability.action_id,
            arguments={"resource_id": "resource-1"},
        )
        model = _model_for(proposal)
        tool = _JournalAwareSideEffectTool(tmp_path / "effects.sqlite3", journal)
        context = make_context(
            run_id="run-w7-write",
            capability_allowlist=(capability.capability_id,),
            scopes=frozenset(capability.permission_requirements),
        )
        request = make_run_request(client_request_id="batch209-write")
        harness = make_runtime(
            model=model,
            definitions=(capability,),
            tool=tool,
            reconciliation_port=tool,
            journal=journal,
        )
        try:
            waiting = await harness.runtime.run(request, context)
            assert waiting.state.status is RunStatus.WAITING_APPROVAL
            assert tool.invocations == []
            assert waiting.state.pending_approval_ref is not None
            await harness.runtime.submit_approval(
                SubmitApprovalCommand(
                    command_id="approve-batch209-write",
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
            )

            with pytest.raises(RecoveryError, match="requires reconciliation"):
                await harness.runtime.resume(request, context)

            uncertain = await journal.load_run(context.run_id)
            assert uncertain is not None
            assert uncertain.status is RunStatus.WAITING_RECONCILIATION
            assert uncertain.pending_invocation_ref is not None
            original = await journal.load_invocation(uncertain.pending_invocation_ref)
            assert original is not None
            unknown = await journal.load_result(original.invocation_id)
            assert unknown is not None and unknown.status is ToolStatus.UNKNOWN_OUTCOME
            assert tool.ledger.effect_count == 1
            assert len(tool.invocations) == 1
            assert tool.invocations[0][0].idempotency_key == original.idempotency_key

            outcome = await harness.runtime.resume(request, context)

            assert outcome.state.status is RunStatus.SUCCEEDED
            assert tool.ledger.effect_count == 1
            assert len(tool.invocations) == 1
            assert len(tool.queries) == 1
            queried, query_context = tool.queries[0]
            assert queried.invocation_id == original.invocation_id
            assert queried.idempotency_key == original.idempotency_key
            assert query_context == context
            settled = await journal.load_result(original.invocation_id)
            assert settled is not None and settled.status is ToolStatus.SUCCEEDED
        finally:
            journal.close()

    asyncio.run(scenario())


class _RecordingReadPort:
    def __init__(self) -> None:
        self.calls: list[tuple[ToolInvocation, ExecutionContext]] = []

    async def invoke(
        self,
        invocation: ToolInvocation,
        context: ExecutionContext,
    ) -> ToolResult:
        self.calls.append((invocation, context))
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            attempt=invocation.attempt,
            output={"query": invocation.arguments["query"], "items": []},
        )
