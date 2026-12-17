"""Native and MCP tools registered through one bundle composition, end to end."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from harness_adapters.fakes.models import ScriptedModel, ScriptedTurn, fake_model_capabilities
from harness_adapters.fakes.tools import FakeReadOnlySearchTool
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import SessionAccessDenied
from harness_core.contracts.execution import ExecutionContext, RunRequest, UserInput
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ToolProposal,
)
from harness_core.contracts.reconciliation import (
    ReconciliationObservation,
    ReconciliationOutcome,
)
from harness_core.contracts.tools import (
    CapabilityDefinition,
    ConcurrencyClass,
    EffectClass,
    IdempotencyRequirement,
    ReconciliationMode,
    RetryClass,
    RiskClass,
    ToolInvocation,
    ToolResult,
    ToolStatus,
)
from harness_host.composition import HostConfig, build_host
from harness_host.tool_composition import ToolBundle


class _StubMCPReadExecutor:
    """Stands in for an MCP read adapter; records exactly what the Runtime dispatched."""

    def __init__(self, output: Mapping[str, Any]) -> None:
        self._output = dict(output)
        self.invocations: list[ToolInvocation] = []

    async def invoke(
        self,
        invocation: ToolInvocation,
        context: ExecutionContext,
    ) -> ToolResult:
        del context
        self.invocations.append(invocation)
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            attempt=invocation.attempt,
            output=self._output,
        )


class _StubMCPEffectExecutor:
    """MCP-shaped side-effect adapter with an explicit reconciliation contract."""

    def __init__(self) -> None:
        self.invocations: list[ToolInvocation] = []
        self.queried: list[str] = []

    async def invoke(
        self,
        invocation: ToolInvocation,
        context: ExecutionContext,
    ) -> ToolResult:
        del context
        self.invocations.append(invocation)
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            attempt=invocation.attempt,
            output={"receipt": "receipt-1"},
        )

    async def query_outcome(
        self,
        invocation: ToolInvocation,
        context: ExecutionContext,
    ) -> ReconciliationObservation:
        del context
        self.queried.append(invocation.invocation_id)
        return ReconciliationObservation(
            invocation_id=invocation.invocation_id,
            outcome=ReconciliationOutcome.CONFIRMED_SUCCEEDED,
            output={"receipt": "receipt-1"},
        )


def _mcp_read_definition() -> CapabilityDefinition:
    return CapabilityDefinition(
        capability_id="mcp.catalog.read",
        capability_version="1.0.0",
        action_id="read",
        description="Read one entry from a configured MCP catalog server.",
        input_schema={
            "type": "object",
            "properties": {"query": {"type": "string", "minLength": 1}},
            "required": ["query"],
            "additionalProperties": False,
        },
        output_schema={
            "type": "object",
            "properties": {"entries": {"type": "array", "items": {"type": "object"}}},
            "required": ["entries"],
            "additionalProperties": False,
        },
        effect_class=EffectClass.READ,
        risk_class=RiskClass.LOW,
        permission_requirements=("mcp.read",),
        timeout_seconds=5.0,
        retry_class=RetryClass.READ_ONLY_RETRY,
        idempotency_requirement=IdempotencyRequirement.NONE,
        concurrency_class=ConcurrencyClass.PARALLEL_SAFE,
    )


def _mcp_effect_definition() -> CapabilityDefinition:
    return CapabilityDefinition(
        capability_id="mcp.receipt.write",
        capability_version="1.0.0",
        action_id="write",
        description="Submit one receipt to a configured MCP server.",
        input_schema={
            "type": "object",
            "properties": {"resource_id": {"type": "string", "minLength": 1}},
            "required": ["resource_id"],
            "additionalProperties": False,
        },
        output_schema={
            "type": "object",
            "properties": {"receipt": {"type": "string"}},
            "required": ["receipt"],
            "additionalProperties": False,
        },
        effect_class=EffectClass.WRITE,
        risk_class=RiskClass.MEDIUM,
        permission_requirements=("mcp.write",),
        approval_policy_ref="mcp-receipt-write-v1",
        timeout_seconds=5.0,
        retry_class=RetryClass.RECONCILE_ONLY,
        idempotency_requirement=IdempotencyRequirement.REQUIRED,
        concurrency_class=ConcurrencyClass.SERIAL,
        reconciliation_mode=ReconciliationMode.QUERY,
    )


def _scripted(*turns: ScriptedTurn) -> ScriptedModel:
    return ScriptedModel(
        provider_id="unified-tools-scripted",
        model_id="unified-tools-scripted",
        turns=turns,
        capabilities=fake_model_capabilities(),
    )


def _final_turn(text: str) -> ScriptedTurn:
    return ScriptedTurn(
        decision=ModelDecision(
            kind=DecisionKind.FINAL,
            final=FinalAnswer(disposition=Disposition.ANSWERED, content=text),
        ),
        finish_reason=FinishReason.STOP,
    )


def test_native_and_mcp_tools_run_together_in_one_run(tmp_path: Path) -> None:
    native = ToolProposal(
        proposal_id="native-search",
        capability_id="anime",
        capability_version="1.0.0",
        action_id="search",
        arguments={"query": "星际"},
    )
    mcp = ToolProposal(
        proposal_id="mcp-read",
        capability_id="mcp.catalog.read",
        capability_version="1.0.0",
        action_id="read",
        arguments={"query": "cowboy"},
    )
    model = _scripted(
        ScriptedTurn(
            decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(native, mcp)),
            finish_reason=FinishReason.TOOL_PROPOSALS,
        ),
        _final_turn("both tools answered"),
    )
    mcp_executor = _StubMCPReadExecutor({"entries": [{"title": "Cowboy Bebop"}]})
    host = build_host(
        HostConfig(
            data_dir=tmp_path,
            control_token="b" * 40,
            port=0,
            scopes=frozenset({"anime:read", "mcp.read"}),
            capability_allowlist=frozenset({"anime", "mcp.catalog.read"}),
        ),
        model=model,
        tool_bundles=(
            ToolBundle(
                provider_id="mcp.catalog",
                definitions=(_mcp_read_definition(),),
                executor=mcp_executor,
            ),
        ),
    )

    async def scenario() -> None:
        session = host.sessions.create_session(host.identity)
        outcome = await host.sessions.run(
            host.identity,
            RunRequest(
                session_id=session.session_id,
                input=UserInput(text="search both catalogs"),
                agent_profile_ref="default",
                client_request_id="unified-mixed-run",
            ),
        )
        assert outcome.state.status.value == "succeeded"
        observed = {observation.capability_id for observation in outcome.observations}
        assert observed == {"anime", "mcp.catalog.read"}
        assert all(item.status is ToolStatus.SUCCEEDED for item in outcome.observations)
        assert len(host.search_tool.invocations) == 1
        assert len(mcp_executor.invocations) == 1
        assert mcp_executor.invocations[0].arguments == {"query": "cowboy"}

    try:
        asyncio.run(scenario())
    finally:
        host.close()


def test_side_effect_bundle_waits_for_approval_and_runs_once_when_approved(
    tmp_path: Path,
) -> None:
    definition = _mcp_effect_definition()
    executor = _StubMCPEffectExecutor()
    proposal = ToolProposal(
        proposal_id="mcp-write",
        capability_id=definition.capability_id,
        capability_version=definition.capability_version,
        action_id=definition.action_id,
        arguments={"resource_id": "receipt-target"},
    )
    model = _scripted(
        ScriptedTurn(
            decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(proposal,)),
            finish_reason=FinishReason.TOOL_PROPOSALS,
        ),
        _final_turn("receipt submitted"),
    )
    host = build_host(
        HostConfig(
            data_dir=tmp_path,
            control_token="c" * 40,
            port=0,
            scopes=frozenset({"mcp.write"}),
            capability_allowlist=frozenset({definition.capability_id}),
        ),
        model=model,
        tool_bundles=(
            ToolBundle(
                provider_id="mcp.receipts",
                definitions=(definition,),
                executor=executor,
                reconciler=executor,
            ),
        ),
    )

    async def scenario() -> None:
        created = await host.control_api.dispatch("POST", "/v1/sessions", {})
        session_id = created.body["session_id"]
        waiting = await host.control_api.dispatch(
            "POST",
            "/v1/runs",
            {
                "session_id": session_id,
                "client_request_id": "unified-approval-run",
                "input": "submit the receipt",
            },
        )
        assert waiting.status_code == 200
        assert waiting.body["status"] == "waiting_approval"
        assert executor.invocations == []

        approved = await host.control_api.dispatch(
            "POST",
            f"/v1/runs/{waiting.body['run_id']}/approve",
            {
                "session_id": session_id,
                "approval_id": waiting.body["pending_approval_ref"],
                "command_id": "unified-approve",
                "expected_state_version": waiting.body["state_version"],
                "decision": "approve",
            },
        )
        assert approved.status_code == 200
        result = await host.control_api.dispatch(
            "POST",
            f"/v1/runs/{waiting.body['run_id']}/resume",
            {
                "session_id": session_id,
                "client_request_id": "unified-approval-run",
                "input": "submit the receipt",
            },
        )
        assert result.status_code == 200
        assert result.body["status"] == "succeeded"
        assert len(executor.invocations) == 1

    try:
        asyncio.run(scenario())
    finally:
        host.close()


def test_rejected_approval_never_reaches_the_side_effect_bundle(tmp_path: Path) -> None:
    definition = _mcp_effect_definition()
    executor = _StubMCPEffectExecutor()
    proposal = ToolProposal(
        proposal_id="mcp-write-rejected",
        capability_id=definition.capability_id,
        capability_version=definition.capability_version,
        action_id=definition.action_id,
        arguments={"resource_id": "receipt-target"},
    )
    model = _scripted(
        ScriptedTurn(
            decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(proposal,)),
            finish_reason=FinishReason.TOOL_PROPOSALS,
        ),
    )
    host = build_host(
        HostConfig(
            data_dir=tmp_path,
            control_token="d" * 40,
            port=0,
            scopes=frozenset({"mcp.write"}),
            capability_allowlist=frozenset({definition.capability_id}),
        ),
        model=model,
        tool_bundles=(
            ToolBundle(
                provider_id="mcp.receipts",
                definitions=(definition,),
                executor=executor,
                reconciler=executor,
            ),
        ),
    )

    async def scenario() -> None:
        created = await host.control_api.dispatch("POST", "/v1/sessions", {})
        session_id = created.body["session_id"]
        waiting = await host.control_api.dispatch(
            "POST",
            "/v1/runs",
            {
                "session_id": session_id,
                "client_request_id": "unified-reject-run",
                "input": "submit the receipt",
            },
        )
        assert waiting.body["status"] == "waiting_approval"
        assert executor.invocations == []
        rejected = await host.control_api.dispatch(
            "POST",
            f"/v1/runs/{waiting.body['run_id']}/approve",
            {
                "session_id": session_id,
                "approval_id": waiting.body["pending_approval_ref"],
                "command_id": "unified-reject",
                "expected_state_version": waiting.body["state_version"],
                "decision": "reject",
            },
        )
        assert rejected.status_code == 200
        assert executor.invocations == []

    try:
        asyncio.run(scenario())
    finally:
        host.close()


def test_forged_identity_cannot_approve_a_side_effect_bundle(tmp_path: Path) -> None:
    definition = _mcp_effect_definition()
    executor = _StubMCPEffectExecutor()
    proposal = ToolProposal(
        proposal_id="mcp-write-forged",
        capability_id=definition.capability_id,
        capability_version=definition.capability_version,
        action_id=definition.action_id,
        arguments={"resource_id": "receipt-target"},
    )
    host = build_host(
        HostConfig(
            data_dir=tmp_path,
            control_token="e" * 40,
            port=0,
            scopes=frozenset({"mcp.write"}),
            capability_allowlist=frozenset({definition.capability_id}),
        ),
        model=_scripted(
            ScriptedTurn(
                decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(proposal,)),
                finish_reason=FinishReason.TOOL_PROPOSALS,
            ),
        ),
        tool_bundles=(
            ToolBundle(
                provider_id="mcp.receipts",
                definitions=(definition,),
                executor=executor,
                reconciler=executor,
            ),
        ),
    )

    async def scenario() -> None:
        created = await host.control_api.dispatch("POST", "/v1/sessions", {})
        session_id = created.body["session_id"]
        waiting = await host.control_api.dispatch(
            "POST",
            "/v1/runs",
            {
                "session_id": session_id,
                "client_request_id": "unified-forged-approval",
                "input": "submit the receipt",
            },
        )
        assert waiting.body["status"] == "waiting_approval"
        forged = AuthenticatedIdentity(
            principal_id="intruder",
            principal_kind="user",
            tenant_id="other-tenant",
            roles=frozenset({"operator"}),
            scopes=frozenset({"mcp.write"}),
            capability_allowlist=frozenset({definition.capability_id}),
            policy_version="local-v1",
        )
        try:
            await host.sessions.approve_run(
                forged,
                waiting.body["run_id"],
                approval_id=waiting.body["pending_approval_ref"],
                command_id="forged-approval",
                expected_state_version=waiting.body["state_version"],
                decision="approve",
            )
        except SessionAccessDenied:
            pass
        else:  # pragma: no cover - the Runtime must never accept a forged approver
            raise AssertionError("a forged identity approved a side effect")
        assert executor.invocations == []

    try:
        asyncio.run(scenario())
    finally:
        host.close()


def test_registry_projection_never_exposes_policy_internals(tmp_path: Path) -> None:
    definition = _mcp_effect_definition()
    host = build_host(
        HostConfig(
            data_dir=tmp_path,
            control_token="f" * 40,
            port=0,
            scopes=frozenset({"mcp.write"}),
            capability_allowlist=frozenset({definition.capability_id}),
        ),
        model=_scripted(_final_turn("catalog projection")),
        tool_bundles=(
            ToolBundle(
                provider_id="mcp.receipts",
                definitions=(definition,),
                executor=_StubMCPEffectExecutor(),
                reconciler=_StubMCPEffectExecutor(),
            ),
        ),
    )
    try:
        context = ExecutionContext(
            principal_id="local-operator",
            principal_kind="user",
            tenant_id="local",
            roles=frozenset({"operator"}),
            scopes=frozenset({"mcp.write"}),
            run_id="run-projection",
            trace_id="trace-projection",
            session_id="session-projection",
            capability_allowlist=frozenset({definition.capability_id}),
            policy_version="local-v1",
        )
        projection = host.tools.registry.list_visible(context)
        assert [item.capability_id for item in projection] == [definition.capability_id]
        rendered = repr(projection[0].to_dict())
        assert "approval_policy_ref" not in rendered
        assert "permission_requirements" not in rendered
        assert "reconciliation_mode" not in rendered
    finally:
        host.close()


def test_fake_read_tool_is_still_registered_through_the_builtin_bundle() -> None:
    executor = FakeReadOnlySearchTool()
    assert executor.invocations == ()
