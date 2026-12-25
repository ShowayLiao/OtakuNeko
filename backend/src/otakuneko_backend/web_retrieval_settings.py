"""Business-owned web-retrieval settings and authorization policy.

This module deliberately has no runtime dependency on the Harness packages:
the standalone business wheel must import and serve these settings routes
without them. Harness types appear only in deferred annotations for typing;
Harness-backed runtime collaborators (for example verified citation
projection) are injected by the full composition entry.
"""

from __future__ import annotations

import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from otakuneko_backend.config import BackendConfig
from otakuneko_backend.web_retrieval_deployment import (
    MAX_RUN_EXTERNAL_CALLS,
    MAX_RUN_FETCH_URLS,
    MAX_SEARCH_RESULTS,
    WebRetrievalDeploymentService,
    WebRetrievalDeploymentSnapshot,
    WebRetrievalOwner,
    WebRetrievalParameters,
    default_web_retrieval_parameters,
    web_retrieval_owner,
    web_retrieval_parameter_limits,
)

if TYPE_CHECKING:
    from harness_application.identity import AuthenticatedIdentity
    from harness_core.contracts.execution import ExecutionContext

WEB_RETRIEVAL_API_KEY_ENV = "OTAKUNEKO_WEB_RETRIEVAL_API_KEY"
"""Legacy deployment key, read only when no deployment service is wired."""

# Stable error codes surfaced to the GUI. Each maps 1:1 to one trust failure.
WEB_RETRIEVAL_DISABLED_CODE = "web_retrieval_disabled"
WEB_RETRIEVAL_NOT_AUTHORIZED_CODE = "web_retrieval_not_authorized"
WEB_RETRIEVAL_UNCONFIGURED_CODE = "web_retrieval_unconfigured"
WEB_RETRIEVAL_PAUSED_CODE = "web_retrieval_paused"

WebRetrievalAuthorizer = Callable[[Any], str | None]
"""Return an error code when this principal may not use web retrieval."""


@dataclass(frozen=True, slots=True)
class WebRetrievalAgentDependencies:
    """Harness-backed runtime collaborators injected by the full composition entry."""

    citation_projector_factory: Callable[[Callable[[], Any]], Callable[[str], Awaitable[Any]]]


def web_retrieval_api_key() -> str | None:
    """Read the legacy deployment provider key; ``None`` fails closed."""

    value = os.environ.get(WEB_RETRIEVAL_API_KEY_ENV, "").strip()
    return value or None


def web_retrieval_owner_for_identity(
    identity: AuthenticatedIdentity,
) -> WebRetrievalOwner | None:
    """Derive the persisted deployment owner from a trusted identity."""

    return web_retrieval_owner(
        tenant_id=identity.tenant_id,
        principal_id=identity.principal_id,
        principal_kind=identity.principal_kind,
        authorization_subject_ref=identity.authorization_subject_ref,
        delegation_ref=identity.delegation_ref,
    )


def web_retrieval_owner_for_context(
    context: ExecutionContext,
) -> WebRetrievalOwner | None:
    """Derive the persisted deployment owner from a trusted Run context."""

    return web_retrieval_owner(
        tenant_id=context.tenant_id,
        principal_id=context.principal_id,
        principal_kind=context.principal_kind,
        authorization_subject_ref=context.authorization_subject_ref,
        delegation_ref=context.delegation_ref,
    )


def web_retrieval_principal_allowed(config: BackendConfig, principal_id: str) -> bool:
    allowed = config.web_retrieval_principals
    return not allowed or "*" in allowed or principal_id in allowed


def web_retrieval_snapshot(
    config: BackendConfig,
    *,
    owner: WebRetrievalOwner | None,
    service: WebRetrievalDeploymentService | None,
) -> WebRetrievalDeploymentSnapshot | None:
    """Load the current deployment row; failures fail closed to ``None``."""

    if not config.web_retrieval_allowed or service is None or owner is None:
        return None
    try:
        return service.state(owner, refresh=True)
    except Exception:  # pragma: no cover - defensive persistence boundary
        return None


def web_retrieval_unavailable_reason(
    config: BackendConfig,
    *,
    principal_id: str,
    tenant_id: str = "local",
    principal_kind: str = "user",
    authorization_subject_ref: str | None = None,
    delegation_ref: str | None = None,
    service: WebRetrievalDeploymentService | None = None,
) -> str | None:
    """Deployment verdict for one authenticated principal.

    The verdict is re-evaluated on every Run start and resume, so a paused or
    removed configuration, a changed principal, or a disabled feature stops
    granting the capability immediately. ``service is None`` keeps the legacy
    environment-key behavior used before WEB-R1, which fails closed without the
    deployment key.
    """

    if not config.web_retrieval_allowed:
        return WEB_RETRIEVAL_DISABLED_CODE
    if not web_retrieval_principal_allowed(config, principal_id):
        return WEB_RETRIEVAL_NOT_AUTHORIZED_CODE
    if service is None:
        return None if web_retrieval_api_key() is not None else WEB_RETRIEVAL_UNCONFIGURED_CODE
    owner = web_retrieval_owner(
        tenant_id=tenant_id,
        principal_id=principal_id,
        principal_kind=principal_kind,
        authorization_subject_ref=authorization_subject_ref,
        delegation_ref=delegation_ref,
    )
    snapshot = web_retrieval_snapshot(config, owner=owner, service=service)
    return _unavailable_reason_from_snapshot(config, principal_id=principal_id, snapshot=snapshot)


def _unavailable_reason_from_snapshot(
    config: BackendConfig,
    *,
    principal_id: str,
    snapshot: WebRetrievalDeploymentSnapshot | None,
) -> str | None:
    """Derive the deployment verdict from one already-loaded owner snapshot."""

    if not config.web_retrieval_allowed:
        return WEB_RETRIEVAL_DISABLED_CODE
    if not web_retrieval_principal_allowed(config, principal_id):
        return WEB_RETRIEVAL_NOT_AUTHORIZED_CODE
    if snapshot is None or not snapshot.credential_configured:
        return WEB_RETRIEVAL_UNCONFIGURED_CODE
    if not snapshot.enabled:
        return WEB_RETRIEVAL_PAUSED_CODE
    return None


def _effective_limits_from_snapshot(
    config: BackendConfig, snapshot: WebRetrievalDeploymentSnapshot | None
) -> tuple[int, int]:
    if snapshot is not None:
        parameters = snapshot.parameters
        return (
            min(max(parameters.max_calls_per_run, 1), MAX_RUN_EXTERNAL_CALLS),
            min(max(parameters.max_fetch_urls_per_run, 1), MAX_RUN_FETCH_URLS),
        )
    configured = config.web_retrieval_max_calls_per_run
    calls = configured if configured >= 1 else MAX_RUN_EXTERNAL_CALLS
    return min(calls, MAX_RUN_EXTERNAL_CALLS), MAX_RUN_FETCH_URLS


def make_web_retrieval_authorizer(
    config: BackendConfig,
    deployment_service: WebRetrievalDeploymentService | None = None,
) -> WebRetrievalAuthorizer:
    """Build the read-only check used by ``POST .../runs``."""

    def authorize(identity: Any) -> str | None:
        return web_retrieval_unavailable_reason(
            config,
            principal_id=identity.principal_id,
            tenant_id=identity.tenant_id,
            principal_kind=identity.principal_kind,
            authorization_subject_ref=identity.authorization_subject_ref,
            delegation_ref=identity.delegation_ref,
            service=deployment_service,
        )

    return authorize


def web_retrieval_effective_limits(
    config: BackendConfig,
    *,
    owner: WebRetrievalOwner | None = None,
    service: WebRetrievalDeploymentService | None = None,
) -> tuple[int, int]:
    """Effective ``(max_calls, max_fetch_urls)`` for one model call.

    The persisted parameters are the runtime source of truth; the deployment
    configuration stays as the fallback used before WEB-R1 and by tests that
    build a Host without a deployment service. Both values are capped by the
    frozen contract limits so a corrupted row can never widen them.
    """

    snapshot = web_retrieval_snapshot(config, owner=owner, service=service)
    return _effective_limits_from_snapshot(config, snapshot)


def web_retrieval_call_limit(
    config: BackendConfig,
    *,
    owner: WebRetrievalOwner | None = None,
    service: WebRetrievalDeploymentService | None = None,
) -> int:
    """Effective per-model-call external call cap."""

    return web_retrieval_effective_limits(config, owner=owner, service=service)[0]


def _parameters_view(parameters: WebRetrievalParameters) -> dict[str, Any]:
    return parameters.to_dict()


def web_retrieval_settings_view(
    config: BackendConfig,
    *,
    principal_id: str,
    tenant_id: str = "local",
    principal_kind: str = "user",
    authorization_subject_ref: str | None = None,
    delegation_ref: str | None = None,
    service: WebRetrievalDeploymentService | None = None,
) -> dict[str, Any]:
    """Deployment facts for the settings page and the chat composer (§WEB-R1).

    The response is a read-only projection: it never contains the provider key,
    the endpoints, another principal's configuration, or any decrypted payload.
    """

    owner = (
        web_retrieval_owner(
            tenant_id=tenant_id,
            principal_id=principal_id,
            principal_kind=principal_kind,
            authorization_subject_ref=authorization_subject_ref,
            delegation_ref=delegation_ref,
        )
        if service is not None
        else None
    )
    # One owner-scoped read feeds availability, parameters, attribution and
    # effective limits. This removes three separate state(owner) reads in one
    # response and makes every projected field come from the same revision.
    snapshot = (
        web_retrieval_snapshot(config, owner=owner, service=service)
        if service is not None
        and owner is not None
        and config.web_retrieval_allowed
        and web_retrieval_principal_allowed(config, principal_id)
        else None
    )
    if service is None:
        if not config.web_retrieval_allowed:
            reason: str | None = WEB_RETRIEVAL_DISABLED_CODE
        elif not web_retrieval_principal_allowed(config, principal_id):
            reason = WEB_RETRIEVAL_NOT_AUTHORIZED_CODE
        else:
            reason = (
                None if web_retrieval_api_key() is not None else WEB_RETRIEVAL_UNCONFIGURED_CODE
            )
    else:
        reason = _unavailable_reason_from_snapshot(
            config, principal_id=principal_id, snapshot=snapshot
        )
    parameters = snapshot.parameters if snapshot is not None else default_web_retrieval_parameters()
    effective_calls, effective_fetch = _effective_limits_from_snapshot(config, snapshot)
    configured = snapshot is not None and snapshot.credential_configured
    return {
        "schema_version": "2.0",
        "deployment": {
            "available": reason is None,
            "unavailable_reason": reason,
            "feature_enabled": config.web_retrieval_allowed,
            "owner_managed": owner is not None,
            "configured": configured,
            "key_configured": configured,
            "enabled": bool(snapshot.enabled) if snapshot is not None else False,
            "paused": configured and snapshot is not None and not snapshot.enabled,
            "revision": snapshot.revision if snapshot is not None else None,
            "updated_at": snapshot.updated_at if snapshot is not None else None,
            "parameters": _parameters_view(parameters),
            "parameter_limits": web_retrieval_parameter_limits(),
            "max_calls_per_run": effective_calls,
            "max_fetch_urls_per_run": effective_fetch,
            "max_search_results": MAX_SEARCH_RESULTS,
            "last_outcome": (
                dict(snapshot.last_outcome)
                if snapshot is not None and snapshot.last_outcome is not None
                else None
            ),
            "billed_principal": config.web_retrieval_billed_principal,
            "estimated_unit_price": config.web_retrieval_estimated_unit_price,
            "credential_storage": "encrypted_local",
        },
    }
