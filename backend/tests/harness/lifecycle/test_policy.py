"""P3：approval.policy 内核的聚合、故障与隔离契约测试。"""

from __future__ import annotations

import asyncio

import pytest

from harness_core.contracts.approval_policy import (
    ApprovalPolicyDecision,
    ApprovalPolicyRequest,
)
from harness_core.lifecycle.kernel import (
    LifecycleCallOutcome,
    LifecycleKernel,
    LifecyclePolicyOutcome,
)
from harness_core.lifecycle.registry import (
    ExtensionMatch,
    ExtensionPoint,
    ExtensionRegistration,
    ExtensionRegistry,
    LifecycleRegistrationError,
)


class _Policy:
    """Records requests and returns a fixed verdict, delay or failure."""

    def __init__(
        self,
        decision: ApprovalPolicyDecision | object = ApprovalPolicyDecision.ABSTAIN,
        *,
        policy_id: str = "policy-1",
        version: str = "1.0",
        delay: float = 0.0,
        error: BaseException | None = None,
    ) -> None:
        self.policy_id = policy_id
        self.policy_version = version
        self._decision = decision
        self._delay = delay
        self._error = error
        self.requests: list[ApprovalPolicyRequest] = []

    async def decide(self, request: ApprovalPolicyRequest) -> object:
        self.requests.append(request)
        if self._delay:
            await asyncio.sleep(self._delay)
        if self._error is not None:
            raise self._error
        return self._decision


def _request(
    *,
    run_id: str = "run-1",
    invocation_id: str = "inv-1",
    capability_id: str = "anime.search",
    action_id: str = "search",
) -> ApprovalPolicyRequest:
    return ApprovalPolicyRequest(
        run_id=run_id,
        trace_id="trace-1",
        invocation_id=invocation_id,
        run_kind="task",
        permission_mode="auto",
        capability_id=capability_id,
        capability_version="1.0.0",
        action_id=action_id,
        arguments={"media_id": "m-1"},
        arguments_digest="approval-json-v1:sha256:" + "0" * 64,
        risk_class="medium",
        effect_class="write",
        policy_version="policy-1",
        principal_kind="user",
        authorization_summary={"scopes": ["once"], "capability_allowed": True},
    )


def _registration(
    policy: object,
    *,
    order: int = 0,
    timeout_ms: int = 5_000,
    match: ExtensionMatch | None = None,
    singleton: bool = False,
) -> ExtensionRegistration:
    return ExtensionRegistration(
        extension_id=policy.policy_id,  # type: ignore[attr-defined]
        version=policy.policy_version,  # type: ignore[attr-defined]
        point=ExtensionPoint.APPROVAL_POLICY,
        order=order,
        match=match or ExtensionMatch(),
        timeout_ms=timeout_ms,
        singleton=singleton,
        handler=policy,
    )


def _kernel(*registrations: ExtensionRegistration, diagnostics_limit: int = 256) -> LifecycleKernel:
    registry = ExtensionRegistry()
    for registration in registrations:
        registry.register(registration)
    return LifecycleKernel(registry.freeze(), diagnostics_limit=diagnostics_limit)


def _decide(kernel: LifecycleKernel, request: ApprovalPolicyRequest) -> LifecyclePolicyOutcome:
    return asyncio.run(kernel.decide_policy(request, run_kind="task"))


def test_policy_deny_outranks_human_approval() -> None:
    human = _Policy(ApprovalPolicyDecision.REQUIRE_HUMAN_APPROVAL, policy_id="human")
    deny = _Policy(ApprovalPolicyDecision.DENY, policy_id="deny")
    kernel = _kernel(_registration(human, order=0), _registration(deny, order=1))

    outcome = _decide(kernel, _request())

    assert outcome.decision is ApprovalPolicyDecision.DENY
    assert outcome.extension_id == "deny"
    assert outcome.extension_version == "1.0"
    assert [call.extension_id for call in kernel.diagnostics] == ["human", "deny"]


def test_policy_deny_short_circuits_remaining_policies() -> None:
    deny = _Policy(ApprovalPolicyDecision.DENY, policy_id="deny")
    later = _Policy(ApprovalPolicyDecision.ABSTAIN, policy_id="later")
    kernel = _kernel(_registration(deny, order=0), _registration(later, order=1))

    outcome = _decide(kernel, _request())

    assert outcome.decision is ApprovalPolicyDecision.DENY
    assert later.requests == []
    assert [call.extension_id for call in kernel.diagnostics] == ["deny"]


def test_policy_runs_in_registration_order_and_human_wins_over_abstain() -> None:
    later = _Policy(ApprovalPolicyDecision.REQUIRE_HUMAN_APPROVAL, policy_id="later")
    earlier = _Policy(ApprovalPolicyDecision.ABSTAIN, policy_id="earlier")
    kernel = _kernel(_registration(later, order=7), _registration(earlier, order=-3))

    outcome = _decide(kernel, _request())

    assert [call.extension_id for call in kernel.diagnostics] == ["earlier", "later"]
    assert outcome.decision is ApprovalPolicyDecision.REQUIRE_HUMAN_APPROVAL
    assert outcome.extension_id == "later"


def test_policy_all_abstain_keeps_legacy_routing() -> None:
    first = _Policy(ApprovalPolicyDecision.ABSTAIN, policy_id="first")
    second = _Policy(ApprovalPolicyDecision.ABSTAIN, policy_id="second")
    kernel = _kernel(_registration(first), _registration(second))

    outcome = _decide(kernel, _request())

    assert outcome.decision is ApprovalPolicyDecision.ABSTAIN
    assert outcome.outcome is LifecycleCallOutcome.RETURNED
    assert outcome.extension_id is None
    assert outcome.extension_version is None
    assert len(kernel.diagnostics) == 2


def test_policy_not_matched_abstains_without_calling_anything() -> None:
    policy = _Policy(
        ApprovalPolicyDecision.DENY,
        policy_id="scoped",
    )
    kernel = _kernel(
        _registration(
            policy,
            match=ExtensionMatch(action_ids=frozenset({"delete"})),
        )
    )

    outcome = _decide(kernel, _request(action_id="search"))

    assert outcome.decision is ApprovalPolicyDecision.ABSTAIN
    assert outcome.outcome is LifecycleCallOutcome.NOT_MATCHED
    assert policy.requests == []
    assert kernel.diagnostics[-1].outcome is LifecycleCallOutcome.NOT_MATCHED


def test_policy_timeout_denies() -> None:
    slow = _Policy(
        ApprovalPolicyDecision.ABSTAIN,
        policy_id="slow",
        delay=0.05,
    )
    kernel = _kernel(_registration(slow, timeout_ms=1))

    outcome = _decide(kernel, _request())

    assert outcome.decision is ApprovalPolicyDecision.DENY
    assert outcome.outcome is LifecycleCallOutcome.TIMED_OUT
    assert outcome.extension_id == "slow"


def test_policy_exception_denies() -> None:
    broken = _Policy(policy_id="broken", error=RuntimeError("boom"))
    kernel = _kernel(_registration(broken))

    outcome = _decide(kernel, _request())

    assert outcome.decision is ApprovalPolicyDecision.DENY
    assert outcome.outcome is LifecycleCallOutcome.FAILED
    assert outcome.extension_id == "broken"


def test_policy_invalid_result_denies() -> None:
    invalid = _Policy("approve", policy_id="invalid")
    kernel = _kernel(_registration(invalid))

    outcome = _decide(kernel, _request())

    assert outcome.decision is ApprovalPolicyDecision.DENY
    assert outcome.outcome is LifecycleCallOutcome.INVALID_RESULT


def test_policy_cancellation_propagates_and_clears_reentrancy() -> None:
    cancelled = _Policy(policy_id="cancelled", error=asyncio.CancelledError())
    kernel = _kernel(_registration(cancelled))

    with pytest.raises(asyncio.CancelledError):
        _decide(kernel, _request())

    assert kernel.diagnostics[-1].outcome is LifecycleCallOutcome.CANCELLED
    # The call is no longer marked active, so a later evaluation can run.
    healthy = _Policy(ApprovalPolicyDecision.ABSTAIN, policy_id="healthy")
    kernel_ok = _kernel(_registration(healthy))
    assert _decide(kernel_ok, _request()).decision is ApprovalPolicyDecision.ABSTAIN


def test_policy_reentrancy_is_denied() -> None:
    holder: dict[str, LifecycleKernel] = {}
    inner: list[LifecyclePolicyOutcome] = []

    class _Reentrant:
        policy_id = "reentrant"
        policy_version = "1.0"

        async def decide(self, request: ApprovalPolicyRequest) -> ApprovalPolicyDecision:
            inner.append(await holder["kernel"].decide_policy(request, run_kind="task"))
            return ApprovalPolicyDecision.ABSTAIN

    kernel = _kernel(_registration(_Reentrant()))
    holder["kernel"] = kernel

    outcome = asyncio.run(kernel.decide_policy(_request(), run_kind="task"))

    assert outcome.decision is ApprovalPolicyDecision.ABSTAIN
    # The nested call is rejected as reentrant and can only deny.
    assert len(inner) == 1
    assert inner[0].decision is ApprovalPolicyDecision.DENY
    assert inner[0].outcome is LifecycleCallOutcome.REENTRANT


def test_kernel_rejects_handler_that_is_not_a_policy() -> None:
    registry = ExtensionRegistry()
    registry.register(
        ExtensionRegistration(
            extension_id="not-a-policy",
            version="1.0",
            point=ExtensionPoint.APPROVAL_POLICY,
            timeout_ms=1_000,
            singleton=False,
            handler=object(),
        )
    )

    with pytest.raises(LifecycleRegistrationError):
        LifecycleKernel(registry.freeze())


def test_policies_require_explicit_multi_instance_registration() -> None:
    first = _Policy(ApprovalPolicyDecision.ABSTAIN, policy_id="first")
    second = _Policy(ApprovalPolicyDecision.ABSTAIN, policy_id="second")
    registry = ExtensionRegistry()
    registry.register(_registration(first, singleton=True))

    with pytest.raises(LifecycleRegistrationError):
        registry.register(_registration(second, singleton=True))

    registry.register(_registration(second, singleton=False))
    kernel = LifecycleKernel(registry.freeze())
    assert _decide(kernel, _request()).decision is ApprovalPolicyDecision.ABSTAIN
    assert len(kernel.diagnostics) == 2


def test_policy_diagnostics_are_bounded_and_carry_no_payload() -> None:
    first = _Policy(ApprovalPolicyDecision.ABSTAIN, policy_id="first")
    second = _Policy(ApprovalPolicyDecision.ABSTAIN, policy_id="second")
    kernel = _kernel(
        _registration(first),
        _registration(second),
        diagnostics_limit=1,
    )

    _decide(kernel, _request())

    assert len(kernel.diagnostics) == 1
    record = kernel.diagnostics[0]
    assert record.extension_id == "second"
    assert record.operation == "inv-1"
    assert not hasattr(record, "request")
    assert not hasattr(record, "decision")
