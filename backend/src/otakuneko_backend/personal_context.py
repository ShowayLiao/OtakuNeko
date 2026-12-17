from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from uuid import NAMESPACE_URL, uuid5

from otakuneko_personal.contracts import TrustedPersonalContext
from otakuneko_personal.errors import PersonalAccessDenied
from otakuneko_services.context import check_context_access
from otakuneko_services.contracts import ServiceError, ServiceRequestContext

if TYPE_CHECKING:
    from harness_core.contracts.execution import ExecutionContext

PERSONAL_SCOPE_PREFIX = "personal."
_PERSONAL_BOOTSTRAP_NAMESPACE = "urn:otakuneko:personal-type-bootstrap:v1"


def personal_context(
    context: ServiceRequestContext, *, request_id: str | None = None
) -> TrustedPersonalContext:
    """Derive the trusted Personal domain context from an authenticated request.

    The business host is the only place allowed to build this value: the actor,
    tenant, subject and authorization reference all come from the server-side
    identity layer, never from request input, model output or tool results.
    """

    subject_ref = context.authorization_subject_ref or context.principal_id
    delegation_ref = context.delegation_ref
    authorization_ref = delegation_ref or f"session:{context.session_ref or context.request_id}"
    scopes = frozenset(
        scope
        for scope in context.scopes
        if scope.startswith(PERSONAL_SCOPE_PREFIX) or scope == "session:read"
    )
    return TrustedPersonalContext(
        actor_ref=context.principal_id,
        tenant_id=context.tenant_id,
        subject_ref=subject_ref,
        authorization_ref=authorization_ref,
        authorization_version=1,
        scopes=scopes,
        audit_ref=f"request:{request_id or context.request_id}",
        received_at=_utc_now(),
        delegation_ref=delegation_ref,
    )


def personal_context_from_execution(context: ExecutionContext) -> TrustedPersonalContext:
    """Derive Personal identity only from Runtime's immutable server context."""

    subject_ref = context.authorization_subject_ref or context.principal_id
    return TrustedPersonalContext(
        actor_ref=context.principal_id,
        tenant_id=context.tenant_id,
        subject_ref=subject_ref,
        authorization_ref=context.delegation_ref or f"run:{context.run_id}",
        authorization_version=1,
        scopes=frozenset(
            scope
            for scope in context.scopes
            if scope.startswith(PERSONAL_SCOPE_PREFIX) or scope == "session:read"
        ),
        audit_ref=f"run:{context.run_id}",
        received_at=_utc_now(),
        delegation_ref=context.delegation_ref,
    )


def personal_builtin_type_bootstrap_context() -> TrustedPersonalContext:
    """Build the app-owned identity used only to persist immutable built-in types."""

    def bootstrap_id(name: str) -> str:
        return str(uuid5(NAMESPACE_URL, f"{_PERSONAL_BOOTSTRAP_NAMESPACE}:{name}"))

    return TrustedPersonalContext(
        actor_ref=bootstrap_id("actor"),
        tenant_id=bootstrap_id("tenant"),
        subject_ref=bootstrap_id("subject"),
        authorization_ref=bootstrap_id("authorization"),
        authorization_version=1,
        scopes=frozenset({"personal.types.manage"}),
        audit_ref=bootstrap_id("audit"),
        received_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
    )


class ServicePersonalAccessAuthority:
    """Revalidate a Personal read against the current Business identity store."""

    def __init__(self, repositories: Any, request_context: ServiceRequestContext) -> None:
        self._repositories = repositories
        self._request_context = request_context

    def ensure_current(self, context: TrustedPersonalContext, scope: str) -> None:
        request = self._request_context
        if (
            context.actor_ref != request.principal_id
            or context.tenant_id != request.tenant_id
            or context.subject_ref != (request.authorization_subject_ref or request.principal_id)
            or context.delegation_ref != request.delegation_ref
        ):
            raise PersonalAccessDenied(
                "Personal context no longer matches the authenticated request"
            )
        try:
            with self._repositories.transaction() as tx:
                check_context_access(
                    tx,
                    request,
                    tenant_id=context.tenant_id,
                    owner_id=context.subject_ref,
                    scope=scope,
                )
        except ServiceError as error:
            raise PersonalAccessDenied("current Personal authorization was denied") from error


class RuntimePersonalAccessAuthority:
    """Revalidate a trusted Run's Personal scope against the live identity store."""

    def __init__(self, repositories: Any) -> None:
        self._repositories = repositories

    def ensure_current(self, context: TrustedPersonalContext, scope: str) -> None:
        request = ServiceRequestContext(
            principal_id=context.actor_ref,
            principal_kind="user",
            tenant_id=context.tenant_id,
            scopes=context.scopes,
            auth_method="internal_harness",
            session_ref=None,
            authorization_subject_ref=context.subject_ref,
            request_id=context.audit_ref,
            delegation_ref=context.delegation_ref,
        )
        try:
            with self._repositories.transaction() as tx:
                check_context_access(
                    tx,
                    request,
                    tenant_id=context.tenant_id,
                    owner_id=context.subject_ref,
                    scope=scope,
                )
        except ServiceError as error:
            raise PersonalAccessDenied("current Personal authorization was denied") from error


def _utc_now() -> str:
    from datetime import UTC, datetime

    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


__all__ = [
    "PERSONAL_SCOPE_PREFIX",
    "RuntimePersonalAccessAuthority",
    "ServicePersonalAccessAuthority",
    "personal_builtin_type_bootstrap_context",
    "personal_context",
    "personal_context_from_execution",
]
