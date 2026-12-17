from __future__ import annotations

from dataclasses import dataclass

import pytest
from mcp.server.auth.provider import AccessToken

from otakuneko_backend.mcp.identity import MCP_ACCESS_SCOPE, MCPIdentityMapper
from otakuneko_services.contracts import (
    ExternalIdentityAssertion,
    ServiceError,
    ServiceRequestContext,
    User,
)

ISSUER = "https://identity.example.test"


@dataclass
class FakeIdentityService:
    user: User | None = User("user-1", "tenant-1", "Alice")

    def resolve_verified_external_identity(
        self, assertion: ExternalIdentityAssertion
    ) -> User | None:
        assert assertion.issuer == ISSUER
        assert assertion.stable_subject == "subject-1"
        return self.user

    def create_system_context(
        self, principal_id: str, tenant_id: str, delegation_ref: str
    ) -> ServiceRequestContext:
        return ServiceRequestContext(
            principal_id=principal_id,
            principal_kind="system",
            tenant_id=tenant_id,
            scopes=frozenset({"library.read", "library.write"}),
            auth_method="system_identity",
            session_ref=None,
            authorization_subject_ref="owner-1",
            delegation_ref=delegation_ref,
            request_id="service-request",
        )


def access_token(*, scopes: list[str], claims: dict[str, object] | None = None) -> AccessToken:
    return AccessToken(
        token="opaque-access-token",
        client_id="mcp-client",
        scopes=scopes,
        subject="subject-1",
        resource="https://media.example.test/mcp",
        claims={"iss": ISSUER, **(claims or {})},
    )


def test_user_context_comes_from_identity_service_and_contains_read_scopes_only() -> None:
    mapper = MCPIdentityMapper(FakeIdentityService())

    context = mapper.context_for(
        access_token(scopes=[MCP_ACCESS_SCOPE, "catalog.read", "library.read", "library.write"])
    )

    assert context.principal_id == "user-1"
    assert context.principal_kind == "user"
    assert context.tenant_id == "tenant-1"
    assert context.authorization_subject_ref == "user-1"
    assert context.session_ref is None
    assert context.scopes == frozenset(
        {
            "catalog.read",
            "library.read",
            "progress.read",
            "personal.goal.read",
            "personal.schedule.read",
        }
    )


def test_resource_scope_uses_service_granted_read_scopes() -> None:
    mapper = MCPIdentityMapper(FakeIdentityService())

    context = mapper.context_for(access_token(scopes=[MCP_ACCESS_SCOPE]))

    assert context.scopes == frozenset(
        {
            "catalog.read",
            "library.read",
            "progress.read",
            "personal.goal.read",
            "personal.schedule.read",
        }
    )


def test_business_scopes_without_mcp_resource_scope_are_denied() -> None:
    mapper = MCPIdentityMapper(FakeIdentityService())

    with pytest.raises(ServiceError, match="permission_denied"):
        mapper.context_for(access_token(scopes=["library.read"]))


def test_system_context_revalidates_signed_delegation_and_clamps_scopes() -> None:
    identity = FakeIdentityService()
    mapper = MCPIdentityMapper(identity)
    token = access_token(
        scopes=[MCP_ACCESS_SCOPE, "library.read", "library.write"],
        claims={
            "principal_kind": "system",
            "principal_id": "system:harness",
            "tenant_id": "tenant-1",
            "delegation_ref": "grant-1",
        },
    )

    context = mapper.context_for(token)

    assert context.principal_id == "system:harness"
    assert context.authorization_subject_ref == "owner-1"
    assert context.delegation_ref == "grant-1"
    assert context.scopes == frozenset({"library.read"})


@pytest.mark.parametrize(
    "claims",
    [
        {"principal_kind": "administrator"},
        {"principal_kind": "system", "principal_id": "system:harness"},
    ],
)
def test_malformed_or_unknown_principal_claims_fail_closed(claims: dict[str, object]) -> None:
    mapper = MCPIdentityMapper(FakeIdentityService())

    with pytest.raises(ServiceError):
        mapper.context_for(access_token(scopes=[MCP_ACCESS_SCOPE], claims=claims))


def test_unmapped_external_identity_is_denied() -> None:
    mapper = MCPIdentityMapper(FakeIdentityService(user=None))

    with pytest.raises(ServiceError):
        mapper.context_for(access_token(scopes=[MCP_ACCESS_SCOPE]))
