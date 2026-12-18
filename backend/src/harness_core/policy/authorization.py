"""默认拒绝的工具授权策略（P1 仅允许只读、低风险、无审批的 Fake 能力）。"""

from __future__ import annotations

from dataclasses import dataclass

from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.tools import CapabilityDefinition
from harness_core.policy.approval import requires_human_approval


@dataclass(frozen=True, slots=True, kw_only=True)
class PolicyDecision:
    allowed: bool
    reason_code: str | None = None
    approval_required: bool = False

    def __post_init__(self) -> None:
        if self.allowed and self.reason_code is not None:
            raise ValueError("allowed decision must not carry a reason code")
        if not self.allowed and not self.reason_code:
            raise ValueError("denied decision must carry a reason code")
        if self.allowed and self.approval_required:
            raise ValueError("allowed decision cannot require approval")

    @classmethod
    def allow(cls) -> PolicyDecision:
        return cls(allowed=True)

    @classmethod
    def deny(cls, reason_code: str) -> PolicyDecision:
        return cls(allowed=False, reason_code=reason_code)

    @classmethod
    def require_approval(cls) -> PolicyDecision:
        return cls(allowed=False, reason_code="approval_required", approval_required=True)


class ToolPolicy:
    """Scope-first policy; writes require an explicit approval policy and decision."""

    def authorize(
        self,
        definition: CapabilityDefinition,
        context: ExecutionContext,
        *,
        approved: bool = False,
        approval_bypassed: bool = False,
    ) -> PolicyDecision:
        if not context.allows_capability(definition.capability_id):
            return PolicyDecision.deny("capability_not_allowed")
        missing = set(definition.permission_requirements) - set(context.scopes)
        if missing:
            return PolicyDecision.deny("missing_scope")
        requires_approval = requires_human_approval(definition)
        if requires_approval and definition.approval_policy_ref is None and not approval_bypassed:
            return PolicyDecision.deny("approval_policy_missing")
        if requires_approval and not approved and not approval_bypassed:
            return PolicyDecision.require_approval()
        if approved and definition.approval_policy_ref is None:
            return PolicyDecision.deny("approval_not_applicable")
        return PolicyDecision.allow()


__all__ = ["PolicyDecision", "ToolPolicy"]
