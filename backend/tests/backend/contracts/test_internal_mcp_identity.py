from __future__ import annotations

import asyncio
import time
from dataclasses import replace
from unittest.mock import Mock

import pytest
from mcp.server.auth.provider import AccessToken, TokenVerifier

from harness_adapters.business.identity_mapping import MCPIdentityBinding
from otakuneko_backend.mcp.identity import (
    MCP_ACCESS_SCOPE,
    SYNC_APPLY_SCOPE,
    SYNC_PREVIEW_SCOPE,
    SYNC_SCOPE_GRANTS,
    MCPIdentityMapper,
)
from otakuneko_backend.mcp.internal_identity import (
    INTERNAL_TOKEN_ISSUER,
    INTERNAL_TOKEN_PREFIX,
    CompositeTokenVerifier,
    InternalHarnessTokenProvider,
    InternalHarnessTokenVerifier,
    mint_internal_token,
    require_internal_secret,
)
from otakuneko_services.context import begin_idempotent_write
from otakuneko_services.contracts import ServiceError

SECRET = "internal-media-secret-with-at-least-32-bytes"
AUDIENCE = "http://127.0.0.1:18081/mcp"


def _mint(**overrides: object) -> str:
    values: dict[str, object] = {
        "secret": SECRET,
        "audience": AUDIENCE,
        "principal_id": "user-1",
        "principal_kind": "internal_user",
        "tenant_id": "tenant-1",
        "authorization_subject_ref": "user-1",
        "delegation_ref": None,
        "run_id": "run-1",
        "scopes": {"catalog.read", MCP_ACCESS_SCOPE},
        "ttl_seconds": 60,
    }
    values.update(overrides)
    return mint_internal_token(**values)  # type: ignore[arg-type]


def _verify(
    token: str | None,
    *,
    secret: str = SECRET,
    audience: str = AUDIENCE,
) -> AccessToken | None:
    verifier = InternalHarnessTokenVerifier(secret=secret, audience=audience)
    return asyncio.run(verifier.verify_token(token))  # type: ignore[arg-type]


def test_internal_token_round_trip_binds_run_principal_and_audience() -> None:
    token = _mint()
    assert token.startswith(INTERNAL_TOKEN_PREFIX)

    verified = _verify(token)

    assert verified is not None
    assert verified.client_id == INTERNAL_TOKEN_ISSUER
    assert verified.resource == AUDIENCE
    assert verified.subject == "user-1"
    assert verified.claims["auth_method"] == "internal_harness"
    assert verified.claims["principal_kind"] == "internal_user"
    assert verified.claims["principal_id"] == "user-1"
    assert verified.claims["tenant_id"] == "tenant-1"
    assert verified.claims["run_id"] == "run-1"
    assert verified.claims["delegation_ref"] is None
    assert set(verified.scopes) == {"catalog.read", MCP_ACCESS_SCOPE}


def test_internal_token_rejects_wrong_audience_secret_or_signature() -> None:
    token = _mint()

    assert _verify(token, audience="http://127.0.0.1:18082/mcp") is None
    assert _verify(token, secret="another-internal-secret-with-32-bytes") is None
    assert _verify("opaque-oauth-token") is None
    assert _verify(token[:-1] + ("A" if token[-1] != "A" else "B")) is None
    assert _verify(None) is None


def test_internal_token_rejects_expired_or_overlong_lifetime() -> None:
    expired = _mint(issued_at=int(time.time()) - 120, ttl_seconds=60)
    assert _verify(expired) is None

    with pytest.raises(ValueError, match="lifetime is out of range"):
        _mint(ttl_seconds=301)
    with pytest.raises(ValueError, match="lifetime is out of range"):
        _mint(ttl_seconds=0)


def test_internal_token_requires_system_delegation_and_valid_secret() -> None:
    with pytest.raises(ValueError, match="require a delegation"):
        _mint(principal_kind="system")
    with pytest.raises(ValueError, match="at least 32 bytes"):
        require_internal_secret("short-secret")
    with pytest.raises(ValueError, match="without padding"):
        require_internal_secret(f" {SECRET}")
    with pytest.raises(ValueError, match="unsupported internal principal kind"):
        _mint(principal_kind="user")


class _RejectingVerifier(TokenVerifier):
    async def verify_token(self, token: str) -> AccessToken | None:
        return None


class _FixedVerifier(TokenVerifier):
    async def verify_token(self, token: str) -> AccessToken | None:
        return AccessToken(
            token=token,
            client_id="fixed",
            scopes=[MCP_ACCESS_SCOPE],
            expires_at=int(time.time()) + 60,
            resource=AUDIENCE,
            subject="subject",
        )


def test_composite_verifier_falls_through_to_the_next_verifier() -> None:
    token = _mint()
    composite = CompositeTokenVerifier(
        (_RejectingVerifier(), InternalHarnessTokenVerifier(secret=SECRET, audience=AUDIENCE))
    )

    verified = asyncio.run(composite.verify_token(token))

    assert verified is not None
    assert verified.client_id == INTERNAL_TOKEN_ISSUER


def test_composite_verifier_accepts_a_fixed_external_style_verifier() -> None:
    composite = CompositeTokenVerifier(
        (InternalHarnessTokenVerifier(secret=SECRET, audience=AUDIENCE), _FixedVerifier())
    )

    verified = asyncio.run(composite.verify_token("opaque-oauth-token"))

    assert verified is not None
    assert verified.client_id == "fixed"


def _binding(**overrides: object) -> MCPIdentityBinding:
    values: dict[str, object] = {
        "principal_id": "user-1",
        "principal_kind": "user",
        "authorization_subject_ref": "user-1",
        "tenant_id": "tenant-1",
        "delegation_ref": None,
        "scopes": frozenset({"catalog.read"}),
        "run_id": "run-1",
    }
    values.update(overrides)
    return MCPIdentityBinding(**values)  # type: ignore[arg-type]


def test_token_provider_maps_binding_into_a_verifiable_internal_token() -> None:
    provider = InternalHarnessTokenProvider(secret=SECRET, audience=AUDIENCE)

    token = asyncio.run(provider.token_for(_binding()))
    verified = _verify(token)

    assert verified is not None
    assert verified.claims["principal_kind"] == "internal_user"
    assert verified.claims["principal_id"] == "user-1"
    assert verified.claims["run_id"] == "run-1"
    assert MCP_ACCESS_SCOPE in set(verified.scopes)


def test_token_provider_keeps_system_kind_and_delegation() -> None:
    provider = InternalHarnessTokenProvider(secret=SECRET, audience=AUDIENCE)
    binding = _binding(
        principal_kind="system",
        principal_id="system:harness",
        authorization_subject_ref="owner-1",
        delegation_ref="grant-1",
    )

    verified = _verify(asyncio.run(provider.token_for(binding)))

    assert verified is not None
    assert verified.claims["principal_kind"] == "system"
    assert verified.claims["principal_id"] == "system:harness"
    assert verified.claims["delegation_ref"] == "grant-1"
    assert verified.subject == "owner-1"


def test_sync_scope_grants_map_preview_and_apply_independently(
    owner_and_context,
) -> None:
    identity, _owner, _token, context = owner_and_context
    mapper = MCPIdentityMapper(identity)
    claims = {
        "principal_id": context.principal_id,
        "tenant_id": context.tenant_id,
        "authorization_subject_ref": context.principal_id,
    }

    preview = _verify(_mint(scopes={SYNC_PREVIEW_SCOPE, MCP_ACCESS_SCOPE}, **claims))
    apply = _verify(_mint(scopes={SYNC_APPLY_SCOPE, MCP_ACCESS_SCOPE}, **claims))
    assert preview is not None
    assert apply is not None

    preview_context = mapper.context_for(preview, scope_grants=SYNC_SCOPE_GRANTS)
    assert {"sync.read", SYNC_PREVIEW_SCOPE} <= preview_context.scopes
    assert "sync.write" not in preview_context.scopes
    assert SYNC_APPLY_SCOPE not in preview_context.scopes
    assert "library.write" not in preview_context.scopes
    assert "progress.write" not in preview_context.scopes

    apply_context = mapper.context_for(apply, scope_grants=SYNC_SCOPE_GRANTS)
    assert {"sync.read", "sync.write", "library.write", "progress.write", SYNC_APPLY_SCOPE} <= (
        apply_context.scopes
    )
    assert SYNC_PREVIEW_SCOPE not in apply_context.scopes

    # The explicit token grant is honored only on routes selecting that grant.
    ungranted = mapper.context_for(
        preview, scope_grants={SYNC_APPLY_SCOPE: SYNC_SCOPE_GRANTS[SYNC_APPLY_SCOPE]}
    )
    assert "sync.read" not in ungranted.scopes
    assert "sync.write" not in ungranted.scopes
    assert SYNC_PREVIEW_SCOPE not in ungranted.scopes


@pytest.mark.parametrize(
    ("auth_method", "action", "required_scope"),
    [
        ("internal_harness", "merge.selection", SYNC_APPLY_SCOPE),
        ("mcp_oauth2", "merge.preview.create", SYNC_PREVIEW_SCOPE),
        ("internal_harness", "catalog.local_media.create", None),
    ],
)
def test_sessionless_preview_grant_does_not_authorize_other_writes(
    owner_and_context, auth_method: str, action: str, required_scope: str | None
) -> None:
    _, _, _, context = owner_and_context
    sessionless = replace(
        context,
        auth_method=auth_method,
        session_ref=None,
        scopes=frozenset({SYNC_PREVIEW_SCOPE}),
    )
    repositories = Mock()
    with pytest.raises(ServiceError, match="authentication_required"):
        begin_idempotent_write(
            repositories,
            sessionless,
            action=action,
            request_key="test-key",
            arguments={},
            internal_scope=required_scope,
        )
    repositories.claim_idempotency.assert_not_called()
