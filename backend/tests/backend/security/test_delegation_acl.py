from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from otakuneko_infrastructure.auth import VerifiedExternalIdentity
from otakuneko_services.contracts import ServiceError
from otakuneko_services.identity import IdentityService
from otakuneko_services.library import LibraryService


def _run(awaitable):
    return asyncio.run(awaitable)


def _users(identity, fake_identity_verifier):
    owner_claim = VerifiedExternalIdentity("https://id.example", "owner-1", "oidc")
    delegate_claim = VerifiedExternalIdentity("https://id.example", "delegate-1", "oidc")
    owner_credential = "owner-proof"
    delegate_credential = "delegate-proof"
    fake_identity_verifier.add(owner_credential, owner_claim)
    fake_identity_verifier.add(delegate_credential, delegate_claim)
    owner = identity.register_external_user(
        owner_credential, tenant_id="tenant-test", display_name="Owner"
    )
    delegate = identity.register_external_user(
        delegate_credential, tenant_id="tenant-test", display_name="Delegate"
    )
    owner_context = identity.context_from_session(
        identity.issue_session_for_identity(owner_credential)
    )
    delegate_token = identity.issue_session_for_identity(delegate_credential)
    return owner, delegate, owner_context, delegate_token


def test_delegated_context_is_bound_to_actor_subject_scope_and_live_grant(
    sqlite_repositories, fake_identity_verifier
):
    identity = IdentityService(
        sqlite_repositories,
        trusted_issuers={"https://id.example"},
        allow_remote_registration=True,
        identity_verifier=fake_identity_verifier,
    )
    owner, delegate, owner_context, delegate_token = _users(identity, fake_identity_verifier)
    grant = identity.grant_delegation(
        owner_context,
        delegate_principal_id=delegate.user_id,
        scopes={"library.read", "library.write"},
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    assert grant.authorization_source == "oidc"
    assert grant.audit_id
    with sqlite_repositories.transaction() as tx:
        saved_grant = tx.get_delegation(grant.delegation_id)
    assert saved_grant["authorization_source"] == "oidc"
    assert saved_grant["audit_id"] == grant.audit_id
    delegated = identity.context_from_session(delegate_token, delegation_ref=grant.delegation_id)
    library = LibraryService(sqlite_repositories)
    media = _run(
        library.create_local_media(
            owner_context,
            title="Shared by grant",
            media_type="anime",
            entity_kind="work",
            request_key="media-1",
        )
    )
    item = _run(
        library.add(delegated, media.media_id, expected_revision=0, request_key="library-1")
    )

    identity.revoke_delegation(owner_context, grant.delegation_id)
    with pytest.raises(ServiceError, match="permission_denied"):
        _run(
            library.update_item(
                delegated,
                item.library_item_id,
                {"status": "completed"},
                expected_revision=1,
                request_key="library-2",
            )
        )


def test_forged_subject_without_delegation_is_denied(sqlite_repositories, fake_identity_verifier):
    identity = IdentityService(
        sqlite_repositories,
        trusted_issuers={"https://id.example"},
        allow_remote_registration=True,
        identity_verifier=fake_identity_verifier,
    )
    owner, _, owner_context, delegate_token = _users(identity, fake_identity_verifier)
    media = _run(
        LibraryService(sqlite_repositories).create_local_media(
            owner_context,
            title="Private Work",
            media_type="anime",
            entity_kind="work",
            request_key="media-1",
        )
    )
    authenticated = identity.context_from_session(delegate_token)
    forged = type(authenticated)(
        principal_id=authenticated.principal_id,
        principal_kind=authenticated.principal_kind,
        tenant_id=authenticated.tenant_id,
        scopes=authenticated.scopes | {"library.write"},
        auth_method=authenticated.auth_method,
        session_ref=authenticated.session_ref,
        authorization_subject_ref=owner.user_id,
        delegation_ref="missing-grant",
        request_id=authenticated.request_id,
    )
    with pytest.raises(ServiceError, match="permission_denied"):
        _run(
            LibraryService(sqlite_repositories).add(
                forged, media.media_id, expected_revision=0, request_key="forged-key"
            )
        )
