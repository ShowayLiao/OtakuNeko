"""P9：真实 Host 同时装配 Approval Policy、Contributor、Completion Hook 与 Observer。"""

from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest
from tests.harness.batch02_support import make_run_request
from tests.harness.support import make_context

from harness_adapters.fakes.approval_reviewer import ScriptedApprovalReviewer
from harness_adapters.fakes.models import (
    ScriptedModel,
    ScriptedTurn,
    fake_model_capabilities,
)
from harness_core.contracts.approval_policy import (
    ApprovalPolicyDecision,
    ApprovalPolicyRequest,
)
from harness_core.contracts.approval_reviewer import (
    ApprovalReviewDecision,
    ApprovalReviewResult,
)
from harness_core.contracts.completion import (
    CompletionDecision,
    CompletionRequest,
    CompletionSuggestion,
)
from harness_core.contracts.context import (
    ContextFragment,
    ContextProviderRequest,
    ContextProviderResult,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.execution import ExecutionContext, PermissionMode
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ToolProposal,
)
from harness_core.contracts.pause import (
    PauseHookRequest,
    PauseSuggestion,
    PauseSuggestionDecision,
)
from harness_host.composition import HostConfig, build_host
from harness_host.standard_trace import StandardTraceObserver

_PROPOSAL = ToolProposal(
    proposal_id="save-1",
    capability_id="synthetic",
    capability_version="1.0.0",
    action_id="write",
    arguments={"resource_id": "item-1"},
)


def _model() -> ScriptedModel:
    def final(content: str) -> ScriptedTurn:
        return ScriptedTurn(
            decision=ModelDecision(
                kind=DecisionKind.FINAL,
                final=FinalAnswer(disposition=Disposition.ANSWERED, content=content),
            ),
            finish_reason=FinishReason.STOP,
        )

    return ScriptedModel(
        provider_id="fake",
        model_id="fake-a",
        turns=(
            ScriptedTurn(
                decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(_PROPOSAL,)),
                finish_reason=FinishReason.TOOL_PROPOSALS,
            ),
            final("第一版答复"),
            final("第二版答复，含补充说明。"),
        ),
        capabilities=replace(fake_model_capabilities(), supports_stream=False),
    )


class _Policy:
    policy_id = "recording-policy"
    policy_version = "1.0"

    def __init__(self, decision: ApprovalPolicyDecision = ApprovalPolicyDecision.ABSTAIN) -> None:
        self._decision = decision
        self.requests: list[ApprovalPolicyRequest] = []

    async def decide(self, request: ApprovalPolicyRequest) -> ApprovalPolicyDecision:
        self.requests.append(request)
        return self._decision


class _Contributor:
    contributor_id = "project-background"
    contributor_version = "1.0"

    def __init__(self) -> None:
        self.requests: list[ContextProviderRequest] = []

    async def contribute(
        self, request: ContextProviderRequest, _context: ExecutionContext
    ) -> ContextProviderResult:
        self.requests.append(request)
        return ContextProviderResult(
            fragments=(
                ContextFragment(
                    source=SourceRef(kind=SourceKind.CONTEXT_PROVIDER, ref_id="provider:project"),
                    trust=TrustLabel.UNTRUSTED_DATA,
                    content="项目背景：偏好科幻动画。",
                    source_version="v1",
                ),
            ),
        )


class _CompletionHook:
    hook_id = "completion-hook"
    hook_version = "1.0"

    def __init__(self) -> None:
        self.requests: list[CompletionRequest] = []

    async def review(self, request: CompletionRequest) -> CompletionSuggestion:
        self.requests.append(request)
        if len(self.requests) == 1:
            return CompletionSuggestion(
                decision=CompletionDecision.CONTINUE,
                instruction="补充一句推荐理由。",
                reason_code="needs_more_detail",
            )
        return CompletionSuggestion(decision=CompletionDecision.ACCEPT)


class _PauseHook:
    hook_id = "pause-policy"
    hook_version = "1.0"

    def __init__(self) -> None:
        self.requests: list[PauseHookRequest] = []

    async def suggest(self, request: PauseHookRequest) -> PauseSuggestion:
        self.requests.append(request)
        return PauseSuggestion(decision=PauseSuggestionDecision.ABSTAIN)


def _context(run_id: str):
    return make_context(
        run_id=run_id,
        scopes=frozenset({"synthetic:write"}),
        capability_allowlist=("synthetic",),
        source_allowlist=frozenset({"context_provider"}),
    )


def test_host_runs_all_extension_points_through_one_kernel(tmp_path) -> None:
    async def scenario():
        model = _model()
        policy = _Policy()
        contributor = _Contributor()
        completion = _CompletionHook()
        pause_hook = _PauseHook()
        observer = StandardTraceObserver()
        reviewer = ScriptedApprovalReviewer(
            results=(ApprovalReviewResult(decision=ApprovalReviewDecision.APPROVE),)
        )
        host = build_host(
            HostConfig(data_dir=tmp_path / "host", control_token="e" * 40),
            model=model,
            approval_reviewer=reviewer,
            approval_policies=(policy,),
            context_contributors=(contributor,),
            completion_hooks=(completion,),
            pause_hooks=(pause_hook,),
            trace_observers=(observer,),
        )
        context = _context("run-p9")
        request = replace(
            make_run_request(session_id=context.session_id, client_request_id="p9-request"),
            permission_mode=PermissionMode.AUTO,
        )
        outcome = await host.runtime.run(request, context)
        return outcome, model, policy, contributor, completion, pause_hook, observer, reviewer

    outcome, model, policy, contributor, completion, pause_hook, observer, reviewer = asyncio.run(
        scenario()
    )

    assert outcome.state.status.value == "succeeded"
    assert outcome.final_answer is not None
    assert outcome.final_answer.content == "第二版答复，含补充说明。"
    assert len(policy.requests) == 1
    assert len(reviewer.requests) == 1
    assert len(contributor.requests) == len(model.requests) == 3
    assert len(completion.requests) == 2
    assert pause_hook.requests

    event_types = [event.event_type for event in outcome.events]
    assert event_types.count("tool.completed") == 1
    assert "approval.review.started" in event_types
    assert "approval.review.applied" in event_types
    assert event_types.count("run.continued") == 1
    assert event_types[-1] == "run.completed"

    entries = observer.entries
    assert entries
    assert observer.duplicates == 0
    assert "run.continued" in observer.event_types()
    assert observer.causality_gaps() == ()

    continuation = next(event for event in outcome.events if event.event_type == "run.continued")
    assert continuation.payload["continuation_index"] == 1
    assert continuation.payload["extension_id"] == "completion-hook"
    assert "instruction" not in continuation.payload

    second_request = model.requests[2]
    instruction_blocks = [
        message.content
        for message in second_request.messages
        if "补充一句推荐理由。" in message.content
    ]
    assert instruction_blocks


def test_hosts_isolate_extension_configuration(tmp_path) -> None:
    async def scenario():
        model = ScriptedModel(
            provider_id="fake",
            model_id="fake-a",
            turns=(
                ScriptedTurn(
                    decision=ModelDecision(
                        kind=DecisionKind.FINAL,
                        final=FinalAnswer(disposition=Disposition.ANSWERED, content="完成"),
                    ),
                    finish_reason=FinishReason.STOP,
                ),
            ),
            capabilities=replace(fake_model_capabilities(), supports_stream=False),
        )
        plain_host = build_host(
            HostConfig(data_dir=tmp_path / "plain", control_token="p" * 40),
            model=model,
        )
        context = _context("run-plain")
        outcome = await plain_host.runtime.run(
            replace(
                make_run_request(session_id=context.session_id, client_request_id="plain-request"),
                permission_mode=PermissionMode.AUTO,
            ),
            context,
        )
        return outcome, model

    outcome, model = asyncio.run(scenario())

    assert outcome.state.status.value == "succeeded"
    assert all(event.event_type != "run.continued" for event in outcome.events)
    assert len(model.requests) == 1


def test_invalid_extension_registration_is_rejected_before_storage(tmp_path) -> None:
    class _BadPolicy:
        policy_id = "bad"
        policy_version = "1.0"

    class _BadContributor:
        contributor_id = "bad"
        contributor_version = "1.0"

    class _BadCompletion:
        hook_id = "bad"
        hook_version = "1.0"

    class _BadObserver:
        observer_id = "bad"
        observer_version = "1.0"

    class _BadPauseHook:
        hook_id = "bad"
        hook_version = "1.0"

    for kwargs in (
        {"approval_policies": (_BadPolicy(),)},
        {"context_contributors": (_BadContributor(),)},
        {"completion_hooks": (_BadCompletion(),)},
        {"trace_observers": (_BadObserver(),)},
        {"pause_hooks": (_BadPauseHook(),)},
    ):
        data_dir = tmp_path / "invalid"
        with pytest.raises(ValueError, match="invalid lifecycle extension"):
            build_host(
                HostConfig(data_dir=data_dir, control_token="i" * 40),
                model=_model(),
                **kwargs,
            )
        assert not data_dir.exists()
