from __future__ import annotations

import math
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import httpx
from mcp.server.auth.provider import AccessToken, TokenVerifier

from otakuneko_services.contracts import (
    CALENDAR_EVENT_WRITE_SCOPE as CALENDAR_EVENT_WRITE_SCOPE,
)
from otakuneko_services.contracts import (
    LIBRARY_COLLECT_SCOPE as LIBRARY_COLLECT_SCOPE,
)
from otakuneko_services.contracts import (
    LIBRARY_ITEM_WRITE_SCOPE as LIBRARY_ITEM_WRITE_SCOPE,
)
from otakuneko_services.contracts import (
    PLAN_WRITE_SCOPE as PLAN_WRITE_SCOPE,
)
from otakuneko_services.contracts import (
    PROGRESS_RECORD_WRITE_SCOPE as PROGRESS_RECORD_WRITE_SCOPE,
)
from otakuneko_services.contracts import (
    SYNC_APPLY_SCOPE as SYNC_APPLY_SCOPE,
)
from otakuneko_services.contracts import (
    SYNC_PREVIEW_SCOPE as SYNC_PREVIEW_SCOPE,
)
from otakuneko_services.contracts import (
    USER_SCOPES,
    ServiceError,
    ServiceRequestContext,
)
from otakuneko_services.identity import IdentityService

MCP_ACCESS_SCOPE = "otakuneko:access"
READ_SCOPES = frozenset(
    {
        "catalog.read",
        "library.read",
        "progress.read",
        "personal.goal.read",
        "personal.schedule.read",
    }
)
PERSONAL_READ_SCOPES = frozenset({"personal.memory.read", "personal.memory.search"})
# Personal Goal/Schedule writes stay behind both the delegated grant and an explicit
# MCP token scope: the model never gains write authority from the local owner account.
PERSONAL_WRITE_SCOPES = frozenset({"personal.goal.write", "personal.schedule.write"})
# Session transcript reads are owner-scoped: they are never inferred from the local
# user account or auto-granted to MCP tokens. Only an OAuth token that explicitly
# carries the grant may keep the capability.
EXPLICIT_READ_SCOPES = frozenset({"session:read"})
# Library sync is a delegated write path, so each MCP tool carries its own explicit
# grant. The mapper turns one such grant into the narrow Business Service scopes the
# tool needs: preview only stages a local merge preview, apply commits it.
SYNC_SCOPE_GRANTS: Mapping[str, frozenset[str]] = {
    SYNC_PREVIEW_SCOPE: frozenset({"sync.read"}),
    SYNC_APPLY_SCOPE: frozenset({"sync.read", "sync.write", "library.write", "progress.write"}),
}
# Local write tools follow the same pattern as sync: one MCP tool carries one explicit
# tool scope, and the mapper turns it into the read/write Service scopes the tool needs
# (the read scope is required because the tool resolves the current revision first).
WRITE_SCOPE_GRANTS: Mapping[str, frozenset[str]] = {
    LIBRARY_COLLECT_SCOPE: frozenset({"library.read", "library.write"}),
    LIBRARY_ITEM_WRITE_SCOPE: frozenset({"library.read", "library.write"}),
    PROGRESS_RECORD_WRITE_SCOPE: frozenset({"progress.read", "progress.write"}),
    PLAN_WRITE_SCOPE: frozenset({"calendar.read", "calendar.write"}),
    CALENDAR_EVENT_WRITE_SCOPE: frozenset({"calendar.read", "calendar.write"}),
}


@dataclass(slots=True)
class _VerifiedExternalIdentity:
    issuer: str
    stable_subject: str
    auth_method: str = "mcp_oauth2"


class OAuthIntrospectionConfig:
    def __init__(
        self,
        *,
        issuer_url: str,
        introspection_url: str,
        resource_server_url: str,
        client_id: str,
        client_secret: str,
    ) -> None:
        self.issuer_url = issuer_url
        self.introspection_url = introspection_url
        self.resource_server_url = resource_server_url
        self.client_id = client_id
        self._client_secret = client_secret
        for name, value in (
            ("issuer_url", issuer_url),
            ("introspection_url", introspection_url),
            ("resource_server_url", resource_server_url),
            ("client_id", client_id),
            ("client_secret", client_secret),
        ):
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} is required")


class OAuthIntrospectionTokenVerifier(TokenVerifier):
    """Validate OAuth bearer tokens against a configured RFC 7662 endpoint."""

    def __init__(self, config: OAuthIntrospectionConfig, client: httpx.AsyncClient) -> None:
        self._config = config
        self._client = client

    async def verify_token(self, token: str) -> AccessToken | None:
        if not isinstance(token, str) or not 1 <= len(token) <= 8192:
            return None
        try:
            response = await self._client.post(
                self._config.introspection_url,
                data={"token": token, "token_type_hint": "access_token"},
                auth=(self._config.client_id, self._config._client_secret),
            )
            if response.status_code != 200 or len(response.content) > 16 * 1024:
                return None
            payload = response.json()
        except (httpx.HTTPError, ValueError):
            return None
        if not isinstance(payload, Mapping) or payload.get("active") is not True:
            return None

        issuer = payload.get("iss")
        subject = payload.get("sub")
        client_id = payload.get("client_id")
        expires_at = payload.get("exp")
        audiences = payload.get("aud")
        scope_value = payload.get("scope")
        if (
            issuer != self._config.issuer_url
            or not isinstance(subject, str)
            or not subject
            or not isinstance(client_id, str)
            or not client_id
            or isinstance(expires_at, bool)
            or not isinstance(expires_at, int | float)
            or not math.isfinite(expires_at)
            or expires_at <= time.time()
        ):
            return None
        if isinstance(audiences, str):
            audience_set = {audiences}
        elif isinstance(audiences, list) and all(isinstance(item, str) for item in audiences):
            audience_set = set(audiences)
        else:
            return None
        if self._config.resource_server_url not in audience_set:
            return None
        if not isinstance(scope_value, str):
            return None

        scopes = [scope for scope in scope_value.split() if scope]
        claims: dict[str, Any] = {"iss": issuer}
        for name in ("principal_kind", "principal_id", "tenant_id", "delegation_ref"):
            value = payload.get(name)
            if isinstance(value, str):
                claims[name] = value
        return AccessToken(
            token=token,
            client_id=client_id,
            scopes=scopes,
            expires_at=int(expires_at),
            resource=self._config.resource_server_url,
            subject=subject,
            claims=claims,
        )


class MCPIdentityMapper:
    """Map an SDK-verified bearer identity into the shared Business Service context."""

    def __init__(self, identity: IdentityService) -> None:
        self._identity = identity

    def context_for(
        self,
        token: AccessToken,
        *,
        scope_grants: Mapping[str, frozenset[str]] | None = None,
    ) -> ServiceRequestContext:
        claims = token.claims or {}
        principal_kind = claims.get("principal_kind", "user")
        auth_method = claims.get("auth_method", "mcp_oauth2")
        if principal_kind == "system":
            principal_id = _claim(claims, "principal_id")
            tenant_id = _claim(claims, "tenant_id")
            delegation_ref = _claim(claims, "delegation_ref")
            context = self._identity.create_system_context(principal_id, tenant_id, delegation_ref)
        elif principal_kind == "internal_user":
            if auth_method != "internal_harness":
                raise ServiceError("authentication_required")
            principal_id = _claim(claims, "principal_id")
            tenant_id = _claim(claims, "tenant_id")
            internal_delegation_ref = _optional_claim(claims, "delegation_ref")
            context = self._identity.context_for_internal_principal(
                principal_id,
                tenant_id,
                delegation_ref=internal_delegation_ref,
            )
            if token.subject != context.authorization_subject_ref:
                raise ServiceError("authentication_required")
        elif principal_kind == "user":
            issuer = claims.get("iss")
            if not isinstance(issuer, str) or not token.subject:
                raise ServiceError("authentication_required")
            user = self._identity.resolve_verified_external_identity(
                _VerifiedExternalIdentity(issuer=issuer, stable_subject=token.subject)
            )
            if user is None or user.status != "active":
                raise ServiceError("authentication_required")
            context = ServiceRequestContext(
                principal_id=user.user_id,
                principal_kind="user",
                tenant_id=user.tenant_id,
                scopes=USER_SCOPES,
                auth_method="mcp_oauth2",
                session_ref=None,
                authorization_subject_ref=user.user_id,
                request_id=f"mcp-{uuid4()}",
            )
        else:
            raise ServiceError("authentication_required")

        if MCP_ACCESS_SCOPE not in token.scopes:
            raise ServiceError("permission_denied")
        token_scopes = frozenset(token.scopes)
        granted_scopes: set[str] = set()
        for tool_scope, service_scopes in (scope_grants or {}).items():
            if tool_scope in token_scopes:
                granted_scopes.update(context.scopes & service_scopes)
                if principal_kind == "internal_user":
                    granted_scopes.add(tool_scope)
        effective_scopes = (
            (context.scopes & READ_SCOPES)
            | (context.scopes & PERSONAL_READ_SCOPES & token_scopes)
            | (context.scopes & PERSONAL_WRITE_SCOPES & token_scopes)
            | (token_scopes & EXPLICIT_READ_SCOPES)
            | frozenset(granted_scopes)
        )
        if not effective_scopes:
            raise ServiceError("permission_denied")
        return ServiceRequestContext(
            principal_id=context.principal_id,
            principal_kind=context.principal_kind,
            tenant_id=context.tenant_id,
            scopes=effective_scopes,
            auth_method=context.auth_method if principal_kind == "internal_user" else "mcp_oauth2",
            session_ref=context.session_ref,
            authorization_subject_ref=context.authorization_subject_ref,
            delegation_ref=context.delegation_ref,
            request_id=context.request_id,
        )


def _claim(claims: Mapping[str, Any], name: str) -> str:
    value = claims.get(name)
    if not isinstance(value, str) or not value:
        raise ServiceError("authentication_required")
    return value


def _optional_claim(claims: Mapping[str, Any], name: str) -> str | None:
    value = claims.get(name)
    if value is None:
        return None
    if not isinstance(value, str) or not value:
        raise ServiceError("authentication_required")
    return value
