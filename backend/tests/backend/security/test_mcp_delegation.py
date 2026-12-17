from __future__ import annotations

import asyncio
import time
from urllib.parse import parse_qs

import httpx
import pytest
from mcp.server.auth.provider import AccessToken

from otakuneko_backend.mcp.identity import (
    MCPIdentityMapper,
    OAuthIntrospectionConfig,
    OAuthIntrospectionTokenVerifier,
)
from otakuneko_services.contracts import ServiceError

ISSUER = "https://identity.example.test"
RESOURCE = "https://media.example.test/mcp"


def test_oauth_introspection_rejects_inactive_expired_and_wrong_audience() -> None:
    async def exercise() -> None:
        responses = {
            "inactive": {"active": False},
            "expired": {
                "active": True,
                "iss": ISSUER,
                "sub": "subject-1",
                "client_id": "mcp-client",
                "exp": int(time.time()) - 1,
                "aud": RESOURCE,
                "scope": "otakuneko:access library.read",
            },
            "wrong-audience": {
                "active": True,
                "iss": ISSUER,
                "sub": "subject-1",
                "client_id": "mcp-client",
                "exp": int(time.time()) + 60,
                "aud": "https://other.example.test/mcp",
                "scope": "otakuneko:access library.read",
            },
        }

        async def handler(request: httpx.Request) -> httpx.Response:
            assert request.url == "https://identity.example.test/introspect"
            credential = parse_qs(request.content.decode())["token"][0]
            return httpx.Response(200, json=responses[credential])

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            verifier = OAuthIntrospectionTokenVerifier(
                OAuthIntrospectionConfig(
                    issuer_url=ISSUER,
                    introspection_url=f"{ISSUER}/introspect",
                    resource_server_url=RESOURCE,
                    client_id="resource-server",
                    client_secret="test-only-secret",
                ),
                client,
            )
            for credential in responses:
                assert await verifier.verify_token(credential) is None

    asyncio.run(exercise())


def test_oauth_introspection_returns_only_allowlisted_identity_claims() -> None:
    async def exercise() -> None:
        async def handler(request: httpx.Request) -> httpx.Response:
            assert request.headers["authorization"] == "Basic cmVzb3VyY2Utc2VydmVyOnRlc3Qtc2VjcmV0"
            return httpx.Response(
                200,
                json={
                    "active": True,
                    "iss": ISSUER,
                    "sub": "subject-1",
                    "client_id": "mcp-client",
                    "exp": int(time.time()) + 60,
                    "aud": [RESOURCE],
                    "scope": "otakuneko:access library.read library.write",
                    "principal_kind": "system",
                    "principal_id": "system:harness",
                    "tenant_id": "tenant-1",
                    "delegation_ref": "grant-1",
                    "access_token": "must-not-leak",
                    "email": "private@example.test",
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            verifier = OAuthIntrospectionTokenVerifier(
                OAuthIntrospectionConfig(
                    issuer_url=ISSUER,
                    introspection_url=f"{ISSUER}/introspect",
                    resource_server_url=RESOURCE,
                    client_id="resource-server",
                    client_secret="test-secret",
                ),
                client,
            )
            token = await verifier.verify_token("opaque-token")
        assert isinstance(token, AccessToken)
        assert token.subject == "subject-1"
        assert token.scopes == ["otakuneko:access", "library.read", "library.write"]
        assert token.claims == {
            "iss": ISSUER,
            "principal_kind": "system",
            "principal_id": "system:harness",
            "tenant_id": "tenant-1",
            "delegation_ref": "grant-1",
        }

    asyncio.run(exercise())


def test_mcp_system_identity_rechecks_revoked_delegation(
    sqlite_repositories,
) -> None:
    from datetime import UTC, datetime, timedelta

    from otakuneko_services.identity import IdentityService

    identity = IdentityService(
        sqlite_repositories,
        local_setup_secret="delegation-setup-secret",
        trusted_system_principals={"system:harness"},
    )
    owner = identity.initialize_local_owner(
        "delegation-setup-secret", display_name="Delegation Owner"
    )
    owner_context = identity.context_from_session(identity.issue_local_session())
    grant = identity.grant_delegation(
        owner_context,
        delegate_principal_id="system:harness",
        scopes={"library.read", "progress.read"},
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    mapper = MCPIdentityMapper(identity)
    token = AccessToken(
        token="verified-system-token",
        client_id="harness",
        scopes=["otakuneko:access", "library.read"],
        resource=RESOURCE,
        claims={
            "iss": ISSUER,
            "principal_kind": "system",
            "principal_id": "system:harness",
            "tenant_id": owner.tenant_id,
            "delegation_ref": grant.delegation_id,
        },
    )
    assert mapper.context_for(token).authorization_subject_ref == owner.user_id
    identity.revoke_delegation(owner_context, grant.delegation_id)
    with pytest.raises(ServiceError, match="permission_denied"):
        mapper.context_for(token)
