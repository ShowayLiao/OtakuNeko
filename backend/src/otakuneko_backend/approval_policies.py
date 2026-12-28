"""Host-owned approval policies enforcing the browser Agent safety floor."""

from __future__ import annotations

from harness_core.contracts.approval_policy import (
    ApprovalPolicyDecision,
    ApprovalPolicyRequest,
)
from harness_core.contracts.tools import RiskClass
from harness_core.ports.approval_policy import ApprovalPolicy
from otakuneko_backend.mcp.ids import MCP_CAPABILITY_PREFIX


class HighRiskHumanApprovalPolicy(ApprovalPolicy):
    """Require explicit human approval for high-risk destructive writes and external MCP tools.

    Applies across ``manual``, ``auto``, and ``full_access`` so high-risk
    destructive local operations (e.g. ``library_remove``, ``progress_delete``,
    ``plan_delete``, ``calendar_cancel``, ``library_sync_apply``,
    ``personal_schedule_cancel``) and third-party MCP tools (``mcp_*``) can
    never silently execute without a human decision. Medium/low local writes
    and user-toggled ``web-retrieval`` abstain so ``full_access`` and ``auto``
    preserve their configured routing.
    """

    policy_id = "otakuneko.high_risk_human_approval"
    policy_version = "1.0.0"

    async def decide(self, request: ApprovalPolicyRequest) -> ApprovalPolicyDecision:
        if request.risk_class == RiskClass.HIGH.value or request.capability_id.startswith(
            MCP_CAPABILITY_PREFIX
        ):
            return ApprovalPolicyDecision.REQUIRE_HUMAN_APPROVAL
        return ApprovalPolicyDecision.ABSTAIN


def high_risk_approval_policies() -> tuple[ApprovalPolicy, ...]:
    """Return Host approval policies enforcing the high-risk human confirmation floor."""

    return (HighRiskHumanApprovalPolicy(),)


__all__ = ["HighRiskHumanApprovalPolicy", "high_risk_approval_policies"]
