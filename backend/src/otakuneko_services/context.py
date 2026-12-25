from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from otakuneko_services.contracts import (
    ServiceError,
    ServiceRequestContext,
    request_digest,
    result_json,
)


def require_scope(context: ServiceRequestContext, scope: str) -> None:
    if scope not in context.scopes:
        raise ServiceError("permission_denied")


def check_context_access(
    repositories: Any,
    context: ServiceRequestContext,
    *,
    tenant_id: str,
    owner_id: str,
    scope: str,
) -> None:
    if context.tenant_id != tenant_id:
        raise ServiceError("not_found")
    require_scope(context, scope)
    if context.principal_kind == "user":
        if context.session_ref:
            session = repositories.get_auth_session(context.session_ref)
            if (
                session is None
                or session["user_id"] != context.principal_id
                or session["tenant_id"] != context.tenant_id
                or session["revoked_at"] is not None
                or session["user_status"] != "active"
            ):
                raise ServiceError("authentication_required")
            expires = session["expires_at"]
            if isinstance(expires, str):
                expires = datetime.fromisoformat(expires.replace("Z", "+00:00"))
            if expires.astimezone(UTC) <= datetime.now(UTC):
                raise ServiceError("authentication_required")
        elif context.auth_method in {"mcp_oauth2", "internal_harness"}:
            # Both auth paths are server-verified non-session identities: the MCP
            # server re-reads the local account status instead of trusting a session.
            user = repositories.get_user(context.tenant_id, context.principal_id)
            if user is None or user["status"] != "active":
                raise ServiceError("authentication_required")
        else:
            raise ServiceError("authentication_required")
        if (
            context.authorization_subject_ref == context.principal_id
            and context.delegation_ref is None
        ):
            if owner_id != context.principal_id:
                raise ServiceError("not_found")
            return
    elif context.principal_kind != "system" or context.session_ref is not None:
        raise ServiceError("permission_denied")
    if not context.authorization_subject_ref or not context.delegation_ref:
        raise ServiceError("permission_denied")
    grant = repositories.get_delegation(context.delegation_ref)
    if (
        grant is None
        or grant["tenant_id"] != tenant_id
        or grant["owner_id"] != owner_id
        or grant["delegate_principal_id"] != context.principal_id
        or grant["revoked_at"] is not None
        or grant["expired"]
        or scope not in grant["scopes"]
        or context.authorization_subject_ref != owner_id
    ):
        raise ServiceError("permission_denied")


def _stable_idempotency_arguments(arguments: Any, internal_scope: str | None) -> Any:
    """Return the arguments that identify one logical write.

    Internal Harness tools derive ``expected_revision`` from a fresh read before
    every call, so a retried call would otherwise look like a different request
    and lose the idempotent replay. The revision is an internal read-modify-write
    detail, not part of the caller's logical request, so it is excluded from the
    digest for trusted internal writes only.
    """

    if internal_scope is None or not isinstance(arguments, dict):
        return arguments
    return {key: value for key, value in arguments.items() if key != "expected_revision"}


def begin_idempotent_write(
    repositories: Any,
    context: ServiceRequestContext,
    *,
    action: str,
    request_key: str,
    arguments: Any,
    internal_scope: str | None = None,
) -> dict[str, Any] | None:
    """Claim a new write intent or return an already completed result.

    A fresh intent is recorded as ``in_progress`` before any business write.
    Callers that must consult the ledger before an external read-only
    preflight use :func:`completed_idempotent_write` first, then still call
    this function inside their local write transaction to claim the intent.
    """

    digest = _validated_idempotency_digest(
        context,
        request_key=request_key,
        arguments=arguments,
        internal_scope=internal_scope,
    )
    claimed = repositories.claim_idempotency(
        context.tenant_id,
        context.principal_id,
        context.authorization_subject_ref,
        context.delegation_ref,
        action,
        request_key,
        digest,
    )
    if claimed:
        return None
    return _replay_existing_idempotency(
        repositories,
        context,
        action=action,
        request_key=request_key,
        digest=digest,
    )


def completed_idempotent_write(
    repositories: Any,
    context: ServiceRequestContext,
    *,
    action: str,
    request_key: str,
    arguments: Any,
    internal_scope: str | None = None,
) -> dict[str, Any] | None:
    """Read-only ledger check usable before an external preflight.

    Returns the recorded result only for an already completed, identical
    intent. Same-key different intent still conflicts; an existing
    ``in_progress`` record still reports ``request_in_progress``. A missing
    record returns ``None`` without claiming anything, so failed external
    validation never strands an idempotency key.
    """

    digest = _validated_idempotency_digest(
        context,
        request_key=request_key,
        arguments=arguments,
        internal_scope=internal_scope,
    )
    prior = repositories.get_idempotency(
        context.tenant_id,
        context.principal_id,
        context.authorization_subject_ref,
        context.delegation_ref,
        action,
        request_key,
    )
    if prior is None:
        return None
    return _validate_replay(prior, digest)


def existing_idempotent_write(
    repositories: Any,
    context: ServiceRequestContext,
    *,
    action: str,
    request_key: str,
) -> dict[str, Any] | None:
    """Return a completed result for an operation whose intent depends on state.

    Used when the original request target cannot be reconstructed from the
    current state (for example disconnecting when no binding is current after
    the first attempt already revoked one). Authorization and key shape are
    still revalidated; an in-progress record is never treated as completed.
    """

    _validate_idempotency_context(context, request_key, internal_scope=None)
    prior = repositories.get_idempotency(
        context.tenant_id,
        context.principal_id,
        context.authorization_subject_ref,
        context.delegation_ref,
        action,
        request_key,
    )
    if prior is None:
        return None
    return _completed_replay_result(prior)


def _validated_idempotency_digest(
    context: ServiceRequestContext,
    *,
    request_key: str,
    arguments: Any,
    internal_scope: str | None,
) -> str:
    _validate_idempotency_context(context, request_key, internal_scope=internal_scope)
    return request_digest(_stable_idempotency_arguments(arguments, internal_scope))


def _validate_idempotency_context(
    context: ServiceRequestContext,
    request_key: str,
    *,
    internal_scope: str | None,
) -> None:
    if not isinstance(request_key, str) or not 1 <= len(request_key) <= 128:
        raise ServiceError("invalid_request_key")
    if (
        context.principal_kind == "user"
        and not context.session_ref
        and (
            context.auth_method != "internal_harness"
            or internal_scope is None
            or internal_scope not in context.scopes
        )
    ):
        raise ServiceError("authentication_required")
    if context.principal_kind == "system" and not context.delegation_ref:
        raise ServiceError("permission_denied")


def _replay_existing_idempotency(
    repositories: Any,
    context: ServiceRequestContext,
    *,
    action: str,
    request_key: str,
    digest: str,
) -> dict[str, Any]:
    prior = repositories.get_idempotency(
        context.tenant_id,
        context.principal_id,
        context.authorization_subject_ref,
        context.delegation_ref,
        action,
        request_key,
    )
    if prior is None:
        raise ServiceError("request_in_progress")
    return _validate_replay(prior, digest)


def _validate_replay(prior: dict[str, Any], digest: str) -> dict[str, Any]:
    if prior["request_digest"] != digest:
        raise ServiceError("request_key_reused")
    return _completed_replay_result(prior)


def _completed_replay_result(prior: dict[str, Any]) -> dict[str, Any]:
    if prior["status"] != "completed" or prior["result_json"] is None:
        raise ServiceError("request_in_progress")
    raw_result = prior["result_json"]
    result = json.loads(raw_result) if isinstance(raw_result, str) else raw_result
    if not isinstance(result, dict):
        raise ServiceError("invalid_idempotency_result")
    return result


def finish_idempotent_write(
    repositories: Any,
    context: ServiceRequestContext,
    *,
    action: str,
    request_key: str,
    arguments: Any,
    result: Any,
    internal_scope: str | None = None,
) -> None:
    updated = repositories.complete_idempotency(
        context.tenant_id,
        context.principal_id,
        context.authorization_subject_ref,
        context.delegation_ref,
        action,
        request_key,
        request_digest(_stable_idempotency_arguments(arguments, internal_scope)),
        result_json(result),
    )
    if updated != 1:
        raise RuntimeError("idempotency reservation was not completed")
