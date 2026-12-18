"""Typed contract for the ``approval.policy`` lifecycle trigger point.

Trusted Host-supplied policies receive the normalized and already-validated
invocation facts and may only deny the call, demand human approval, or abstain.
They cannot grant scope, lift a hard rejection, or approve a call themselves.

Contract: ``docs/contracts/harness-lifecycle-extensions-v1.md`` §1–§2.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from .codec import require_non_empty_str


class ApprovalPolicyDecision(StrEnum):
    """One policy verdict; ``DENY`` always outranks human approval."""

    ABSTAIN = "abstain"
    DENY = "deny"
    REQUIRE_HUMAN_APPROVAL = "require_human_approval"


@dataclass(frozen=True, slots=True, kw_only=True)
class ApprovalPolicyRequest:
    """Immutable, trusted facts of one validated invocation.

    ``arguments`` carries the same bounded display projection used by the
    approval UI, never the raw provider payload. Nothing here is mutable or
    writable by the extension.
    """

    run_id: str
    trace_id: str
    invocation_id: str
    run_kind: str
    permission_mode: str
    capability_id: str
    capability_version: str
    action_id: str
    arguments: Mapping[str, Any]
    arguments_digest: str
    risk_class: str
    effect_class: str
    policy_version: str
    principal_kind: str
    authorization_summary: Mapping[str, Any]

    def __post_init__(self) -> None:
        for name in (
            "run_id",
            "trace_id",
            "invocation_id",
            "run_kind",
            "permission_mode",
            "capability_id",
            "capability_version",
            "action_id",
            "arguments_digest",
            "risk_class",
            "effect_class",
            "policy_version",
            "principal_kind",
        ):
            require_non_empty_str(getattr(self, name), name)
        object.__setattr__(self, "arguments", MappingProxyType(dict(self.arguments)))
        object.__setattr__(
            self,
            "authorization_summary",
            MappingProxyType(dict(self.authorization_summary)),
        )


__all__ = ["ApprovalPolicyDecision", "ApprovalPolicyRequest"]
