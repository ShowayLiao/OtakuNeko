"""测试共用的确定性契约构造器；时间与 ID 全部显式，避免读时钟。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from harness_core.contracts.execution import ExecutionContext, RunBudget, RunState, RunStatus
from harness_core.contracts.tools import ToolInvocation
from harness_core.lifecycle.kernel import LifecycleKernel
from harness_core.lifecycle.registry import (
    CONTEXT_OBSERVATION_EXTENSION_POINTS,
    ExtensionPoint,
    ExtensionRegistration,
    ExtensionRegistry,
)
from harness_core.ports.approval_policy import ApprovalPolicy
from harness_core.ports.approval_reviewer import ApprovalReviewer
from harness_core.ports.completion_hook import CompletionHook
from harness_core.ports.context_contributor import ContextContributor
from harness_core.ports.context_observer import ContextObservationObserver
from harness_core.ports.pause_hook import PauseHook
from harness_core.ports.trace_observer import TraceObserver

FIXED_NOW = "2026-10-28T00:00:00Z"


def approval_lifecycle(
    reviewer: ApprovalReviewer | None,
    policies: Sequence[ApprovalPolicy] = (),
    contributors: Sequence[ContextContributor] = (),
    pause_hooks: Sequence[PauseHook] = (),
    completion_hooks: Sequence[CompletionHook] = (),
    observers: Sequence[TraceObserver] = (),
    context_observers: Sequence[ContextObservationObserver] = (),
    required_contributors: Sequence[ContextContributor] = (),
) -> LifecycleKernel | None:
    """Assemble test lifecycle extensions the same way the real Host does."""

    if (
        reviewer is None
        and not policies
        and not contributors
        and not required_contributors
        and not pause_hooks
        and not completion_hooks
        and not observers
        and not context_observers
    ):
        return None
    registry = ExtensionRegistry()
    if reviewer is not None:
        registry.register(
            ExtensionRegistration(
                extension_id=reviewer.reviewer_id,
                version=reviewer.reviewer_version,
                point=ExtensionPoint.APPROVAL_REVIEW,
                timeout_ms=10_000,
                handler=reviewer,
            )
        )
    for order, policy in enumerate(policies):
        registry.register(
            ExtensionRegistration(
                extension_id=policy.policy_id,
                version=policy.policy_version,
                point=ExtensionPoint.APPROVAL_POLICY,
                order=order,
                timeout_ms=10_000,
                singleton=False,
                handler=policy,
            )
        )
    for order, contributor in enumerate((*required_contributors, *contributors)):
        registry.register(
            ExtensionRegistration(
                extension_id=contributor.contributor_id,
                version=contributor.contributor_version,
                point=ExtensionPoint.CONTEXT_CONTRIBUTE,
                order=order,
                timeout_ms=10_000,
                singleton=False,
                required=order < len(required_contributors),
                handler=contributor,
            )
        )
    for order, hook in enumerate(pause_hooks):
        registry.register(
            ExtensionRegistration(
                extension_id=hook.hook_id,
                version=hook.hook_version,
                point=ExtensionPoint.RUN_PAUSE,
                order=order,
                timeout_ms=10_000,
                singleton=False,
                handler=hook,
            )
        )
    for order, hook in enumerate(completion_hooks):
        registry.register(
            ExtensionRegistration(
                extension_id=hook.hook_id,
                version=hook.hook_version,
                point=ExtensionPoint.RUN_BEFORE_COMPLETE,
                order=order,
                timeout_ms=10_000,
                singleton=False,
                handler=hook,
            )
        )
    for order, observer in enumerate(observers):
        registry.register(
            ExtensionRegistration(
                extension_id=observer.observer_id,
                version=observer.observer_version,
                point=ExtensionPoint.EVENT_COMMITTED,
                order=order,
                timeout_ms=10_000,
                singleton=False,
                handler=observer,
            )
        )
    for point in sorted(CONTEXT_OBSERVATION_EXTENSION_POINTS, key=lambda item: item.value):
        for order, context_observer in enumerate(context_observers):
            registry.register(
                ExtensionRegistration(
                    extension_id=f"{context_observer.observer_id}:{point.value}",
                    version=context_observer.observer_version,
                    point=point,
                    order=order,
                    timeout_ms=10_000,
                    singleton=False,
                    handler=context_observer,
                )
            )
    return LifecycleKernel(registry.freeze())


class NetworkAccessBlocked(RuntimeError):
    """离线测试中尝试访问网络。"""


def make_budget(**overrides: Any) -> RunBudget:
    values: dict[str, Any] = {
        "max_model_calls": 4,
        "max_tool_calls": 4,
        "max_steps": 8,
        "max_input_tokens": 4096,
        "max_output_tokens": 1024,
    }
    values.update(overrides)
    return RunBudget(**values)


def make_context(
    *,
    principal_id: str = "user-1",
    tenant_id: str = "tenant-1",
    capability_allowlist: tuple[str, ...] = ("anime",),
    run_id: str = "run-1",
    **overrides: Any,
) -> ExecutionContext:
    values: dict[str, Any] = {
        "principal_id": principal_id,
        "principal_kind": "user",
        "authorization_subject_ref": principal_id,
        "delegation_ref": None,
        "tenant_id": tenant_id,
        "roles": frozenset({"user"}),
        "scopes": frozenset({"anime:read"}),
        "run_id": run_id,
        "trace_id": "trace-1",
        "session_id": "session-1",
        "capability_allowlist": frozenset(capability_allowlist),
        "policy_version": "policy-1",
        "deadline": None,
    }
    values.update(overrides)
    if "authorization_subject_ref" not in overrides:
        values["authorization_subject_ref"] = (
            principal_id if values["principal_kind"] == "user" else None
        )
    return ExecutionContext(**values)


def make_run_state(
    *,
    run_id: str = "run-1",
    state_version: int = 1,
    status: RunStatus = RunStatus.QUEUED,
    last_durable_sequence: int = 0,
    **overrides: Any,
) -> RunState:
    values: dict[str, Any] = {
        "run_id": run_id,
        "state_version": state_version,
        "status": status,
        "budget_snapshot": make_budget(),
        "last_durable_sequence": last_durable_sequence,
        "created_at": FIXED_NOW,
        "updated_at": FIXED_NOW,
        "current_step_id": None,
        "pending_invocation_ref": None,
        "pending_approval_ref": None,
        "terminal_error": None,
    }
    values.update(overrides)
    return RunState(**values)


def make_invocation(
    *,
    invocation_id: str = "inv-1",
    run_id: str = "run-1",
    arguments: Mapping[str, Any] | None = None,
    principal_id: str = "user-1",
    tenant_id: str = "tenant-1",
    capability_id: str = "anime",
    **overrides: Any,
) -> ToolInvocation:
    values: dict[str, Any] = {
        "invocation_id": invocation_id,
        "run_id": run_id,
        "step_id": "step-1",
        "model_call_id": "model-call-1",
        "capability_id": capability_id,
        "capability_version": "1.0.0",
        "action_id": "search",
        "arguments": {"query": "科幻"} if arguments is None else arguments,
        "trusted_principal_id": principal_id,
        "trusted_tenant_id": tenant_id,
        "trusted_scopes": frozenset({"anime:read"}),
        "idempotency_key": f"idem-{invocation_id}",
        "attempt": 1,
        "deadline": None,
        "approval_ref": None,
    }
    values.update(overrides)
    return ToolInvocation(**values)


__all__ = [
    "FIXED_NOW",
    "NetworkAccessBlocked",
    "make_budget",
    "make_context",
    "make_invocation",
    "make_run_state",
]
