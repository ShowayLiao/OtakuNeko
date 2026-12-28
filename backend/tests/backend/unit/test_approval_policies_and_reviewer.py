"""Tests for HighRiskHumanApprovalPolicy and auto-approval reviewer JSON/context fixes."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import make_budget, make_context

from harness_adapters.model.approval_reviewer import ModelGatewayApprovalReviewer
from harness_core.contracts.approval_policy import (
    ApprovalPolicyDecision,
    ApprovalPolicyRequest,
)
from harness_core.contracts.context import (
    ContextMessage,
    MessageRole,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.execution import PermissionMode, RunStatus
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ModelRequest,
    ModelResponse,
    ProviderCapabilities,
    ToolProposal,
    UsageAvailability,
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
from harness_host.composition import build_approval_lifecycle
from otakuneko_backend.approval_policies import (
    HighRiskHumanApprovalPolicy,
    high_risk_approval_policies,
)


def _policy_request(
    *,
    capability_id: str,
    risk_class: str,
    effect_class: str = "write",
    permission_mode: str = "full_access",
) -> ApprovalPolicyRequest:
    return ApprovalPolicyRequest(
        run_id="run-policy-1",
        trace_id="trace-policy-1",
        invocation_id="inv-policy-1",
        run_kind="conversation",
        permission_mode=permission_mode,
        capability_id=capability_id,
        capability_version="1.0.0",
        action_id="write",
        arguments={"id": "item-1"},
        arguments_digest="sha256:" + "a" * 64,
        risk_class=risk_class,
        effect_class=effect_class,
        policy_version="v1",
        principal_kind="user",
        authorization_summary={"principal_kind": "user"},
    )


@pytest.mark.parametrize(
    "capability_id",
    [
        "otakuneko.library_remove",
        "otakuneko.progress_delete",
        "otakuneko.plan_delete",
        "otakuneko.calendar_cancel",
        "otakuneko.library_sync_apply",
        "otakuneko.personal_schedule_cancel",
    ],
)
def test_high_risk_policy_requires_human_approval_for_destructive_writes(
    capability_id: str,
) -> None:
    policy = HighRiskHumanApprovalPolicy()
    decision = asyncio.run(
        policy.decide(_policy_request(capability_id=capability_id, risk_class=RiskClass.HIGH.value))
    )
    assert decision is ApprovalPolicyDecision.REQUIRE_HUMAN_APPROVAL


def test_high_risk_policy_requires_human_approval_for_third_party_mcp() -> None:
    policy = HighRiskHumanApprovalPolicy()
    decision = asyncio.run(
        policy.decide(
            _policy_request(
                capability_id="mcp_demo_action",
                risk_class=RiskClass.MEDIUM.value,
                effect_class=EffectClass.EXTERNAL_SIDE_EFFECT.value,
            )
        )
    )
    assert decision is ApprovalPolicyDecision.REQUIRE_HUMAN_APPROVAL


@pytest.mark.parametrize(
    ("capability_id", "risk_class"),
    [
        ("otakuneko.library_add", RiskClass.MEDIUM.value),
        ("otakuneko.library_update", RiskClass.MEDIUM.value),
        ("otakuneko.progress_record", RiskClass.MEDIUM.value),
        ("web-retrieval", RiskClass.MEDIUM.value),
    ],
)
def test_high_risk_policy_abstains_for_medium_local_writes_and_web_retrieval(
    capability_id: str,
    risk_class: str,
) -> None:
    policy = HighRiskHumanApprovalPolicy()
    decision = asyncio.run(
        policy.decide(_policy_request(capability_id=capability_id, risk_class=risk_class))
    )
    assert decision is ApprovalPolicyDecision.ABSTAIN


class _RecordingToolPort:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def invoke(self, invocation: ToolInvocation, context) -> ToolResult:
        del context
        self.calls.append(invocation.capability_id)
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            output={"ok": True},
        )


def _write_def(capability_id: str, risk_class: RiskClass) -> CapabilityDefinition:
    return CapabilityDefinition(
        capability_id=capability_id,
        capability_version="1.0.0",
        action_id="write",
        description=f"Test capability {capability_id}",
        input_schema={
            "type": "object",
            "properties": {"id": {"type": "string"}},
            "required": ["id"],
            "additionalProperties": False,
        },
        output_schema={"type": "object", "properties": {"ok": {"type": "boolean"}}},
        effect_class=EffectClass.WRITE,
        risk_class=risk_class,
        permission_requirements=("library:write",),
        approval_policy_ref="test-write-v1",
        timeout_seconds=5.0,
        retry_class=RetryClass.NO_RETRY,
        idempotency_requirement=IdempotencyRequirement.REQUIRED,
        concurrency_class=ConcurrencyClass.SERIAL,
    )


class _StrictJsonObjectModel:
    """Rejects json_object requests unless the prompt explicitly mentions 'json'."""

    provider_id = "deepseek-like"
    capabilities = ProviderCapabilities(
        supports_tools=True,
        supports_stream=False,
        supports_structured_output=True,
        structured_output_mode="json_object",
        supports_parallel_tool_calls=False,
        usage_availability=UsageAvailability.AVAILABLE,
    )

    def __init__(self, target_capability_id: str) -> None:
        self._target_capability_id = target_capability_id
        self.calls: list[ModelRequest] = []
        self._main_turns = 0

    async def infer(self, request: ModelRequest) -> ModelResponse:
        self.calls.append(request)
        if not request.tool_definitions:
            # Reviewer call: enforce DeepSeek/OpenAI json_object rule.
            all_text = "\n".join(msg.content for msg in request.messages)
            assert "json" in all_text.lower(), "json_object mode requires 'json' in prompt"
            return ModelResponse(
                model_call_id=request.model_call_id,
                provider_id=self.provider_id,
                model_id="deepseek-chat",
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(
                        disposition=Disposition.ANSWERED,
                        content='{"decision":"approve","reason":"User asked to save item."}',
                    ),
                ),
                finish_reason=FinishReason.STOP,
            )
        self._main_turns += 1
        if self._main_turns == 1:
            return ModelResponse(
                model_call_id=request.model_call_id,
                provider_id=self.provider_id,
                model_id="deepseek-chat",
                decision=ModelDecision(
                    kind=DecisionKind.INVOKE,
                    proposals=(
                        ToolProposal(
                            proposal_id="call-1",
                            capability_id=self._target_capability_id,
                            capability_version="1.0.0",
                            action_id="write",
                            arguments={"id": "item-1"},
                        ),
                    ),
                ),
                finish_reason=FinishReason.TOOL_PROPOSALS,
            )
        return ModelResponse(
            model_call_id=request.model_call_id,
            provider_id=self.provider_id,
            model_id="deepseek-chat",
            decision=ModelDecision(
                kind=DecisionKind.FINAL,
                final=FinalAnswer(disposition=Disposition.ANSWERED, content="已完成。"),
            ),
            finish_reason=FinishReason.STOP,
        )

    def stream_control(self, request: ModelRequest):
        raise AssertionError("non-streaming fake model")

    def stream(self, request: ModelRequest):
        raise AssertionError("non-streaming fake model")


def test_full_access_runtime_bypasses_medium_write_but_gates_high_risk_and_mcp() -> None:
    async def run() -> None:
        medium_def = _write_def("otakuneko.library_update", RiskClass.MEDIUM)
        high_def = _write_def("otakuneko.library_remove", RiskClass.HIGH)
        mcp_def = _write_def("mcp_ext_remove", RiskClass.MEDIUM)

        # Medium write executes immediately in full_access.
        port_medium = _RecordingToolPort()
        model_medium = _StrictJsonObjectModel(medium_def.capability_id)
        harness_medium = make_runtime(
            model=model_medium,  # type: ignore[arg-type]
            definitions=(medium_def,),
            tool=port_medium,
            lifecycle=build_approval_lifecycle(
                ModelGatewayApprovalReviewer(model_medium),  # type: ignore[arg-type]
                policies=high_risk_approval_policies(),
            ),
            budget=make_budget(max_input_tokens=16384, max_output_tokens=4096),
            context_limit=16384,
        )
        ok = await harness_medium.runtime.run(
            replace(make_run_request(), permission_mode=PermissionMode.FULL_ACCESS),
            make_context(
                run_id="run-fa-medium",
                scopes=frozenset({"library:write"}),
                capability_allowlist=frozenset({medium_def.capability_id}),
            ),
        )
        assert ok.state.status is RunStatus.SUCCEEDED
        assert port_medium.calls == [medium_def.capability_id]

        # High-risk destructive write forces human approval even in full_access.
        for label, definition in (("high", high_def), ("mcp", mcp_def)):
            port = _RecordingToolPort()
            model = _StrictJsonObjectModel(definition.capability_id)
            harness = make_runtime(
                model=model,  # type: ignore[arg-type]
                definitions=(definition,),
                tool=port,
                lifecycle=build_approval_lifecycle(
                    ModelGatewayApprovalReviewer(model),  # type: ignore[arg-type]
                    policies=high_risk_approval_policies(),
                ),
                budget=make_budget(max_input_tokens=16384, max_output_tokens=4096),
                context_limit=16384,
            )
            waiting = await harness.runtime.run(
                replace(make_run_request(), permission_mode=PermissionMode.FULL_ACCESS),
                make_context(
                    run_id=f"run-fa-{label}",
                    scopes=frozenset({"library:write"}),
                    capability_allowlist=frozenset({definition.capability_id}),
                ),
            )
            assert waiting.state.status is RunStatus.WAITING_APPROVAL
            assert port.calls == []

    asyncio.run(run())


def test_auto_approval_reviewer_prompt_satisfies_json_object_and_includes_recent_history() -> None:
    async def run() -> None:
        medium_def = _write_def("otakuneko.library_update", RiskClass.MEDIUM)
        port = _RecordingToolPort()
        model = _StrictJsonObjectModel(medium_def.capability_id)
        harness = make_runtime(
            model=model,  # type: ignore[arg-type]
            definitions=(medium_def,),
            tool=port,
            lifecycle=build_approval_lifecycle(
                ModelGatewayApprovalReviewer(model),  # type: ignore[arg-type]
                policies=high_risk_approval_policies(),
            ),
            budget=make_budget(max_input_tokens=16384, max_output_tokens=4096),
            context_limit=16384,
        )
        history = (
            ContextMessage(
                role=MessageRole.USER,
                content="帮我找一下四月是你的谎言的标签",
                trust=TrustLabel.UNTRUSTED_DATA,
                source=SourceRef(kind=SourceKind.SESSION_HISTORY, ref_id="hist-1"),
            ),
            ContextMessage(
                role=MessageRole.ASSISTANT,
                content="我准备添加：恋爱、音乐、治愈、青春、催泪。",
                trust=TrustLabel.UNTRUSTED_DATA,
                source=SourceRef(kind=SourceKind.SESSION_HISTORY, ref_id="hist-2"),
            ),
        )
        completed = await harness.runtime.run(
            replace(make_run_request(), permission_mode=PermissionMode.AUTO),
            make_context(
                run_id="run-auto-json-ctx",
                scopes=frozenset({"library:write"}),
                capability_allowlist=frozenset({medium_def.capability_id}),
            ),
            history=history,
        )
        assert completed.state.status is RunStatus.SUCCEEDED
        assert port.calls == [medium_def.capability_id]
        review_calls = [call for call in model.calls if not call.tool_definitions]
        assert len(review_calls) == 1
        user_payload = json.loads(review_calls[0].messages[-1].content)
        assert len(user_payload["recent_conversation"]) == 2
        assert "四月是你的谎言" in user_payload["recent_conversation"][0]["content"]

    asyncio.run(run())
