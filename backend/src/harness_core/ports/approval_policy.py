"""Port for a trusted static ``approval.policy`` extension.

Policies are Host-registered Native code. The Kernel validates the handler
type at assembly and enforces the shared execution contract (timeout,
cancellation, failure isolation, reentrancy) around every call.

Contract: ``docs/contracts/harness-lifecycle-extensions-v1.md`` §1–§2.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from harness_core.contracts.approval_policy import (
    ApprovalPolicyDecision,
    ApprovalPolicyRequest,
)


@runtime_checkable
class ApprovalPolicy(Protocol):
    """A deterministic, side-effect-free approval policy."""

    policy_id: str
    policy_version: str

    async def decide(self, request: ApprovalPolicyRequest) -> ApprovalPolicyDecision: ...


__all__ = ["ApprovalPolicy"]
