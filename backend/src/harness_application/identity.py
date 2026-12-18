"""可信身份由认证适配器提供；调用者请求不得自行构造这些权限字段。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from harness_core.contracts.codec import (
    ContractValidationError,
    require_non_empty_str,
    require_sequence,
)
from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.identity import normalize_identity_binding
from harness_core.contracts.session import CommandActor


def _frozen_strings(value: Any, label: str) -> frozenset[str]:
    items = value if isinstance(value, (set, frozenset)) else require_sequence(value, label)
    result: set[str] = set()
    for item in items:
        if not isinstance(item, str) or not item.strip():
            raise ContractValidationError(f"{label} entries must be non-empty strings")
        result.add(item)
    return frozenset(result)


@dataclass(frozen=True, slots=True, kw_only=True)
class AuthenticatedIdentity:
    """Authentication boundary output, not an HTTP/request payload type."""

    principal_id: str
    principal_kind: Literal["user", "system"]
    tenant_id: str
    roles: frozenset[str]
    scopes: frozenset[str]
    capability_allowlist: frozenset[str]
    policy_version: str
    authorization_subject_ref: str | None = None
    delegation_ref: str | None = None

    def __post_init__(self) -> None:
        for name in ("principal_id", "tenant_id", "policy_version"):
            require_non_empty_str(getattr(self, name), name)
        subject_ref = normalize_identity_binding(
            principal_id=self.principal_id,
            principal_kind=self.principal_kind,
            authorization_subject_ref=self.authorization_subject_ref,
            delegation_ref=self.delegation_ref,
        )
        object.__setattr__(self, "authorization_subject_ref", subject_ref)
        object.__setattr__(self, "roles", _frozen_strings(self.roles, "roles"))
        object.__setattr__(self, "scopes", _frozen_strings(self.scopes, "scopes"))
        object.__setattr__(
            self,
            "capability_allowlist",
            _frozen_strings(self.capability_allowlist, "capability_allowlist"),
        )

    def actor(self, *, session_id: str) -> CommandActor:
        return CommandActor(
            principal_id=self.principal_id,
            principal_kind=self.principal_kind,
            authorization_subject_ref=self.authorization_subject_ref,
            delegation_ref=self.delegation_ref,
            tenant_id=self.tenant_id,
            session_id=session_id,
        )

    @property
    def owner_ref(self) -> str:
        """Session owner is the authorized subject, or the system principal."""

        return self.authorization_subject_ref or self.principal_id

    def execution_context(
        self,
        *,
        run_id: str,
        trace_id: str,
        session_id: str,
    ) -> ExecutionContext:
        return ExecutionContext(
            principal_id=self.principal_id,
            principal_kind=self.principal_kind,
            authorization_subject_ref=self.authorization_subject_ref,
            delegation_ref=self.delegation_ref,
            tenant_id=self.tenant_id,
            roles=self.roles,
            scopes=self.scopes,
            run_id=run_id,
            trace_id=trace_id,
            session_id=session_id,
            capability_allowlist=self.capability_allowlist,
            policy_version=self.policy_version,
            # Personal resources (library, progress, memory) belong to the
            # authorized subject, so every Run of that subject shares one
            # scheduling scope: exclusive tools serialize across its Sessions
            # while trusted PARALLEL_SAFE reads may share a lease.
            scheduler_scope_key=f"workspace:{self.owner_ref}",
        )


__all__ = ["AuthenticatedIdentity"]
