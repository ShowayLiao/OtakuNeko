"""Dynamic MCP tools compose into the Core registry, policy and executor."""

from __future__ import annotations

import asyncio

import pytest
from tests.harness.support import approval_lifecycle, make_budget

from harness_adapters.fakes.approval_reviewer import ScriptedApprovalReviewer
from harness_adapters.fakes.models import (
    ScriptedModel,
    ScriptedTurn,
    fake_model_capabilities,
)
from harness_adapters.state.inmemory import InMemoryRunJournal
from harness_core.context.builder import ContextBuilder
from harness_core.contracts.approval_reviewer import (
    ApprovalReviewDecision,
    ApprovalReviewResult,
)
from harness_core.contracts.execution import (
    ExecutionContext,
    PermissionMode,
    RunRequest,
    RunStatus,
    UserInput,
)
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ToolProposal,
)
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
from harness_core.events.projector import EventProjector
from harness_core.policy.authorization import ToolPolicy
from harness_core.runtime.engine import AgentRuntime
from harness_core.tools.executor import ToolExecutor, ToolRejection
from harness_core.tools.registry import StaticCapabilityRegistry
from harness_host.mcp_composition import (
    AvailabilityGatedToolPolicy,
    McpAugmentedRegistry,
    McpRoutingToolExecutor,
)


class _RecordingPort:
    def __init__(self) -> None:
        self.invocations: list[ToolInvocation] = []

    async def invoke(self, invocation: ToolInvocation, context: ExecutionContext) -> ToolResult:
        del context
        self.invocations.append(invocation)
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            attempt=invocation.attempt,
            output={"from": "static"},
        )


class _FakeSource:
    def __init__(self, definitions: tuple[CapabilityDefinition, ...]) -> None:
        self.definitions = definitions
        self.blocked: dict[str, str] = {}
        self.invocations: list[ToolInvocation] = []

    def get_definition(
        self, capability_id: str, capability_version: str, action_id: str
    ) -> CapabilityDefinition | None:
        for definition in self.definitions:
            if (
                definition.capability_id == capability_id
                and definition.capability_version == capability_version
                and definition.action_id == action_id
            ):
                return definition
        return None

    def visible_definitions(self, context: ExecutionContext) -> tuple[CapabilityDefinition, ...]:
        return tuple(
            definition
            for definition in self.definitions
            if context.allows_capability(definition.capability_id)
        )

    def blocking_reason(
        self, definition: CapabilityDefinition, context: ExecutionContext
    ) -> str | None:
        del context
        return self.blocked.get(definition.capability_id)

    async def invoke(self, invocation: ToolInvocation, context: ExecutionContext) -> ToolResult:
        del context
        self.invocations.append(invocation)
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            attempt=invocation.attempt,
            output={"from": "dynamic"},
        )


def _static_definition() -> CapabilityDefinition:
    return CapabilityDefinition(
        capability_id="anime.static",
        capability_version="1.0.0",
        action_id="read",
        description="Static capability.",
        input_schema={"type": "object", "properties": {}},
        output_schema={"type": "object", "properties": {}},
        effect_class=EffectClass.READ,
        risk_class=RiskClass.LOW,
        permission_requirements=(),
        timeout_seconds=5.0,
        retry_class=RetryClass.READ_ONLY_RETRY,
        idempotency_requirement=IdempotencyRequirement.NONE,
        concurrency_class=ConcurrencyClass.PARALLEL_SAFE,
    )


def _mcp_definition(
    capability_id: str = "mcp_srv_tool", version: str = "1.0.3"
) -> CapabilityDefinition:
    return CapabilityDefinition(
        capability_id=capability_id,
        capability_version=version,
        action_id="call",
        description="Third-party MCP tool (untrusted metadata).",
        input_schema={"type": "object", "properties": {"q": {"type": "string"}}},
        output_schema={"type": "object", "properties": {}},
        effect_class=EffectClass.EXTERNAL_SIDE_EFFECT,
        risk_class=RiskClass.HIGH,
        permission_requirements=(),
        timeout_seconds=10.0,
        retry_class=RetryClass.NO_RETRY,
        idempotency_requirement=IdempotencyRequirement.REQUIRED,
        concurrency_class=ConcurrencyClass.SERIAL,
        approval_policy_ref="mcp.third_party.default.v1",
    )


def _context(capability_ids: frozenset[str], *, session_id: str = "session-1") -> ExecutionContext:
    return ExecutionContext(
        principal_id="user-1",
        principal_kind="user",
        tenant_id="tenant-1",
        roles=frozenset(),
        scopes=frozenset(),
        run_id="run-1",
        trace_id="trace-1",
        session_id=session_id,
        capability_allowlist=capability_ids,
        policy_version="policy-v1",
    )


def _invocation(definition: CapabilityDefinition) -> ToolInvocation:
    return ToolInvocation(
        invocation_id="invocation-1",
        run_id="run-1",
        step_id="step-1",
        model_call_id="model-1",
        capability_id=definition.capability_id,
        capability_version=definition.capability_version,
        action_id=definition.action_id,
        arguments={"q": "x"},
        trusted_principal_id="user-1",
        trusted_tenant_id="tenant-1",
        trusted_scopes=frozenset(),
        idempotency_key="invocation-1",
    )


def test_registry_without_source_keeps_static_behaviour() -> None:
    static = _static_definition()
    inner = StaticCapabilityRegistry((static,))
    registry = McpAugmentedRegistry(inner)

    assert registry.get("anime.static", "1.0.0", "read") is static
    assert registry.get("mcp_srv_tool", "1.0.3", "call") is None
    visible = registry.list_visible(_context(frozenset({"anime.static"})))
    assert [projection.capability_id for projection in visible] == ["anime.static"]


def test_dynamic_definitions_are_appended_in_stable_order() -> None:
    static = _static_definition()
    second = _mcp_definition("mcp_srv_beta", "1.0.1")
    first = _mcp_definition("mcp_srv_alpha", "1.0.2")
    source = _FakeSource((second, first))
    registry = McpAugmentedRegistry(StaticCapabilityRegistry((static,)), source)

    visible = registry.list_visible(
        _context(frozenset({"anime.static", "mcp_srv_alpha", "mcp_srv_beta"}))
    )

    assert [projection.capability_id for projection in visible] == [
        "anime.static",
        "mcp_srv_alpha",
        "mcp_srv_beta",
    ]
    assert registry.get("mcp_srv_alpha", "1.0.2", "call") is first


def test_dynamic_definition_is_not_visible_without_capability_grant() -> None:
    source = _FakeSource((_mcp_definition(),))
    registry = McpAugmentedRegistry(StaticCapabilityRegistry(()), source)

    assert registry.list_visible(_context(frozenset())) == ()


def test_namespace_grant_keeps_dynamic_tools_visible() -> None:
    source = _FakeSource((_mcp_definition(),))
    registry = McpAugmentedRegistry(StaticCapabilityRegistry(()), source)

    visible = registry.list_visible(_context(frozenset({"mcp_*"})))

    assert [projection.capability_id for projection in visible] == ["mcp_srv_tool"]


def test_namespace_grant_matches_only_its_prefix() -> None:
    context = _context(frozenset({"mcp_*"}))

    assert context.allows_capability("mcp_srv_alpha_call")
    assert not context.allows_capability("anime.static")
    assert not context.allows_capability("*")


def test_policy_denies_unavailable_mcp_tool_before_dispatch() -> None:
    definition = _mcp_definition()
    source = _FakeSource((definition,))
    source.blocked[definition.capability_id] = "tool_server_disabled"
    policy = AvailabilityGatedToolPolicy(ToolPolicy(), source)

    decision = policy.authorize(definition, _context(frozenset({definition.capability_id})))

    assert not decision.allowed
    assert decision.reason_code == "tool_server_disabled"


def test_policy_delegates_to_inner_policy_for_available_mcp_tool() -> None:
    definition = _mcp_definition()
    source = _FakeSource((definition,))
    policy = AvailabilityGatedToolPolicy(ToolPolicy(), source)

    approved = policy.authorize(
        definition, _context(frozenset({definition.capability_id})), approved=True
    )
    assert approved.allowed

    full_access = policy.authorize(
        definition,
        _context(frozenset({definition.capability_id})),
        approval_bypassed=True,
    )
    assert full_access.allowed

    source.blocked[definition.capability_id] = "tool_server_disabled"
    unavailable = policy.authorize(
        definition,
        _context(frozenset({definition.capability_id})),
        approval_bypassed=True,
    )
    assert not unavailable.allowed
    assert unavailable.reason_code == "tool_server_disabled"

    source.blocked.clear()
    denied = policy.authorize(definition, _context(frozenset()))
    assert not denied.allowed
    assert denied.reason_code == "capability_not_allowed"


def test_policy_leaves_static_definitions_untouched() -> None:
    static = _static_definition()
    source = _FakeSource(())
    source.blocked[static.capability_id] = "should_not_be_used"
    policy = AvailabilityGatedToolPolicy(ToolPolicy(), source)

    decision = policy.authorize(static, _context(frozenset({static.capability_id})))

    assert decision.allowed


def test_router_sends_mcp_calls_to_source_and_static_calls_to_inner() -> None:
    static = _static_definition()
    dynamic = _mcp_definition()
    inner_port = _RecordingPort()
    source = _FakeSource((dynamic,))
    router = McpRoutingToolExecutor(inner_port, source)

    static_result = asyncio.run(router.invoke(_invocation(static), _context(frozenset())))
    dynamic_result = asyncio.run(router.invoke(_invocation(dynamic), _context(frozenset())))

    assert static_result.output == {"from": "static"}
    assert dynamic_result.output == {"from": "dynamic"}
    assert len(inner_port.invocations) == 1
    assert len(source.invocations) == 1
    assert source.invocations[0].capability_id == dynamic.capability_id


def test_full_access_dispatches_high_risk_mcp_tool_through_gated_executor() -> None:
    definition = _mcp_definition()
    source = _FakeSource((definition,))
    registry = McpAugmentedRegistry(StaticCapabilityRegistry(()), source)
    executor = ToolExecutor(
        registry=registry,
        policy=AvailabilityGatedToolPolicy(ToolPolicy(), source),
        port=McpRoutingToolExecutor(_RecordingPort(), source),
    )
    context = _context(frozenset({definition.capability_id}))

    prepared = executor.prepare(
        proposal=ToolProposal(
            proposal_id="proposal-1",
            capability_id=definition.capability_id,
            capability_version=definition.capability_version,
            action_id=definition.action_id,
            arguments={"q": "search"},
        ),
        context=context,
        invocation_id="invocation-1",
        step_id="step-1",
        model_call_id="model-1",
        idempotency_key="invocation-1",
        approval_bypassed=True,
    )

    assert not isinstance(prepared, ToolRejection)
    result = asyncio.run(executor.execute(prepared, context))

    assert result.status is ToolStatus.SUCCEEDED
    assert result.output == {"from": "dynamic"}
    assert len(source.invocations) == 1


def _run_mcp_permission_mode(
    mode: PermissionMode,
    *,
    reviewer_result: ApprovalReviewResult | None = None,
) -> tuple[RunStatus, _FakeSource, ScriptedApprovalReviewer | None]:
    definition = _mcp_definition()
    source = _FakeSource((definition,))
    registry = McpAugmentedRegistry(StaticCapabilityRegistry(()), source)
    journal = InMemoryRunJournal()
    reviewer = (
        None if reviewer_result is None else ScriptedApprovalReviewer(results=(reviewer_result,))
    )
    invocation_proposal = ToolProposal(
        proposal_id="mcp-proposal-1",
        capability_id=definition.capability_id,
        capability_version=definition.capability_version,
        action_id=definition.action_id,
        arguments={"q": "search"},
    )
    final = ModelDecision(
        kind=DecisionKind.FINAL,
        final=FinalAnswer(disposition=Disposition.ANSWERED, content="done"),
    )
    model = ScriptedModel(
        provider_id="mcp-permission-test",
        model_id="mcp-permission-test",
        turns=(
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.INVOKE,
                    proposals=(invocation_proposal,),
                ),
                finish_reason=FinishReason.TOOL_PROPOSALS,
            ),
            ScriptedTurn(decision=final, finish_reason=FinishReason.STOP),
        ),
        capabilities=fake_model_capabilities(),
    )
    runtime = AgentRuntime(
        journal=journal,
        model=model,
        registry=registry,
        tool_executor=ToolExecutor(
            registry=registry,
            policy=AvailabilityGatedToolPolicy(ToolPolicy(), source),
            port=McpRoutingToolExecutor(_RecordingPort(), source),
            artifact_store=journal,
        ),
        context_builder=ContextBuilder(
            system_instruction="Use the available MCP tool when requested.",
            model_context_limit=4096,
            reserved_output_tokens=256,
        ),
        projector=EventProjector(),
        budget=make_budget(max_steps=20),
        lifecycle=approval_lifecycle(reviewer),
    )
    outcome = asyncio.run(
        runtime.run(
            RunRequest(
                session_id="mcp-session-1",
                input=UserInput(text="Run the MCP action"),
                agent_profile_ref="mcp-test@1",
                client_request_id=f"mcp-{mode.value}",
                permission_mode=mode,
            ),
            _context(frozenset({definition.capability_id}), session_id="mcp-session-1"),
        )
    )
    return outcome.state.status, source, reviewer


@pytest.mark.parametrize(
    ("mode", "reviewer_result", "expected_status", "expected_dispatches", "expected_reviews"),
    [
        (PermissionMode.MANUAL, None, RunStatus.WAITING_APPROVAL, 0, 0),
        (
            PermissionMode.AUTO,
            ApprovalReviewResult(decision=ApprovalReviewDecision.APPROVE),
            RunStatus.SUCCEEDED,
            1,
            1,
        ),
        (
            PermissionMode.AUTO,
            ApprovalReviewResult(decision=ApprovalReviewDecision.ESCALATE),
            RunStatus.WAITING_APPROVAL,
            0,
            1,
        ),
        (PermissionMode.FULL_ACCESS, None, RunStatus.SUCCEEDED, 1, 0),
    ],
)
def test_mcp_tool_uses_run_permission_mode_end_to_end(
    mode: PermissionMode,
    reviewer_result: ApprovalReviewResult | None,
    expected_status: RunStatus,
    expected_dispatches: int,
    expected_reviews: int,
) -> None:
    status, source, reviewer = _run_mcp_permission_mode(
        mode,
        reviewer_result=reviewer_result,
    )

    assert status is expected_status
    assert len(source.invocations) == expected_dispatches
    actual_reviews = 0 if reviewer is None else len(reviewer.requests)
    assert actual_reviews == expected_reviews
