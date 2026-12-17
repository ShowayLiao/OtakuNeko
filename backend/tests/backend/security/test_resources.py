from __future__ import annotations

import asyncio

import pytest

from otakuneko_infrastructure.auth import VerifiedExternalIdentity
from otakuneko_services.contracts import ServiceError
from otakuneko_services.identity import IdentityService
from otakuneko_services.library import LibraryService
from otakuneko_services.progress import CompletionProgress, ProgressService


def _run(awaitable):
    return asyncio.run(awaitable)


def test_resource_owner_is_derived_from_context_and_foreign_owner_is_hidden(
    owner_and_context, sqlite_repositories, fake_identity_verifier
):
    _, owner, _, context = owner_and_context
    library = LibraryService(sqlite_repositories)
    media = _run(
        library.create_local_media(
            context,
            title="Private Work",
            media_type="anime",
            entity_kind="work",
            request_key="media-1",
        )
    )
    _run(library.add(context, media.media_id, expected_revision=0, request_key="library-1"))

    identity = IdentityService(
        sqlite_repositories,
        trusted_issuers={"https://id.example"},
        allow_remote_registration=True,
        identity_verifier=fake_identity_verifier,
    )
    claim = VerifiedExternalIdentity("https://id.example", "attacker", "oidc")
    credential = "attacker-proof"
    fake_identity_verifier.add(credential, claim)
    attacker = identity.register_external_user(
        credential, tenant_id=context.tenant_id, display_name="Attacker"
    )
    forged = identity.context_from_session(identity.issue_session_for_identity(credential))
    forged = type(forged)(
        principal_id=forged.principal_id,
        principal_kind=forged.principal_kind,
        tenant_id=forged.tenant_id,
        scopes=forged.scopes,
        auth_method=forged.auth_method,
        session_ref=forged.session_ref,
        authorization_subject_ref=owner.user_id,
        request_id="forged-request",
    )
    with pytest.raises(ServiceError, match="permission_denied"):
        _run(library.get(forged, media.media_id))

    with pytest.raises(ServiceError, match="permission_denied"):
        _run(
            ProgressService(sqlite_repositories).put(
                forged,
                media.media_id,
                CompletionProgress(completed=True),
                unit_kind="",
                expected_revision=0,
                request_key="forged-progress",
            )
        )
    assert owner.user_id != attacker.user_id


def test_cross_tenant_resource_is_not_visible(
    owner_and_context, sqlite_repositories, fake_identity_verifier
):
    _, owner, _, context = owner_and_context
    media = _run(
        LibraryService(sqlite_repositories).create_local_media(
            context,
            title="Private Work",
            media_type="anime",
            entity_kind="work",
            request_key="media-1",
        )
    )
    identity = IdentityService(
        sqlite_repositories,
        trusted_issuers={"https://id.example"},
        allow_remote_registration=True,
        identity_verifier=fake_identity_verifier,
    )
    claim = VerifiedExternalIdentity("https://id.example", "other-tenant-user", "oidc")
    credential = "other-tenant-proof"
    fake_identity_verifier.add(credential, claim)
    identity.register_external_user(
        credential, tenant_id="tenant-other", display_name="Other Tenant"
    )
    other_tenant = identity.context_from_session(identity.issue_session_for_identity(credential))
    assert owner.tenant_id != other_tenant.tenant_id
    with pytest.raises(ServiceError, match="not_found"):
        _run(LibraryService(sqlite_repositories).get(other_tenant, media.media_id))
