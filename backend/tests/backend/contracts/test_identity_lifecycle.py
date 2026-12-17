from __future__ import annotations

import pytest

from otakuneko_backend.composition import build_services
from otakuneko_backend.config import BackendConfig
from otakuneko_infrastructure.auth import VerifiedExternalIdentity
from otakuneko_services.contracts import ServiceError
from otakuneko_services.identity import IdentityService


def test_local_owner_is_stable_across_service_restart(sqlite_repositories):
    identity = IdentityService(sqlite_repositories, local_setup_secret="one-time-setup-secret")
    first = identity.initialize_local_owner("one-time-setup-secret", display_name="Local Owner")
    second = IdentityService(sqlite_repositories).get_local_owner()

    assert second.user_id == first.user_id
    with pytest.raises(ServiceError, match="setup_already_completed"):
        identity.initialize_local_owner("one-time-setup-secret", display_name="Another Owner")


def test_username_is_never_a_remote_authentication_credential(sqlite_repositories):
    identity = IdentityService(sqlite_repositories)

    with pytest.raises(ServiceError, match="authentication_required"):
        identity.login_with_username("someone", "anything")


def test_external_identity_is_unique_and_does_not_store_provider_connection(
    sqlite_repositories, fake_identity_verifier
):
    identity = IdentityService(
        sqlite_repositories,
        trusted_issuers={"https://id.example"},
        local_setup_secret="one-time-setup-secret",
        identity_verifier=fake_identity_verifier,
    )
    owner = identity.initialize_local_owner("one-time-setup-secret", display_name="Owner")
    token = identity.issue_local_session()
    context = identity.context_from_session(token)
    claim = VerifiedExternalIdentity("https://id.example", "subject-7", "oidc")
    credential = "subject-7-proof"
    fake_identity_verifier.add(credential, claim)

    identity.link_external_identity(context, credential)
    assert identity.resolve_external_identity(credential).user_id == owner.user_id

    with pytest.raises(ServiceError, match="external_identity_in_use"):
        identity.link_external_identity(context, credential)

    with sqlite_repositories.transaction() as repositories:
        tables = {
            row["name"]
            for row in repositories.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
    assert "external_identities" in tables
    assert "provider_connections" not in tables


def test_unverified_identity_cannot_register_link_or_issue_session(
    sqlite_repositories, fake_identity_verifier
):
    identity = IdentityService(
        sqlite_repositories,
        trusted_issuers={"https://id.example"},
        local_setup_secret="one-time-setup-secret",
        allow_remote_registration=True,
        identity_verifier=fake_identity_verifier,
    )
    identity.initialize_local_owner("one-time-setup-secret", display_name="Owner")
    context = identity.context_from_session(identity.issue_local_session())
    forged_claim = VerifiedExternalIdentity("https://id.example", "forged-subject", "oidc")

    with pytest.raises(ServiceError, match="authentication_required"):
        identity.register_external_user(
            forged_claim, tenant_id=context.tenant_id, display_name="Forged"
        )
    with pytest.raises(ServiceError, match="authentication_required"):
        identity.issue_session_for_identity(forged_claim)
    with pytest.raises(ServiceError, match="authentication_required"):
        identity.link_external_identity(context, forged_claim)


def test_session_persists_only_digest_and_revocation_blocks_context(sqlite_repositories):
    identity = IdentityService(sqlite_repositories, local_setup_secret="one-time-setup-secret")
    owner = identity.initialize_local_owner("one-time-setup-secret", display_name="Owner")
    token = identity.issue_local_session()

    assert identity.context_from_session(token).principal_id == owner.user_id
    with sqlite_repositories.transaction() as repositories:
        rows = repositories.execute("SELECT token_digest FROM auth_sessions").fetchall()
    assert token not in rows[0]["token_digest"]

    identity.revoke_session(identity.context_from_session(token))
    with pytest.raises(ServiceError, match="authentication_required"):
        identity.context_from_session(token)


def test_authenticated_principal_is_built_from_a_valid_server_session(sqlite_repositories):
    identity = IdentityService(sqlite_repositories, local_setup_secret="one-time-setup-secret")
    owner = identity.initialize_local_owner("one-time-setup-secret", display_name="Owner")
    token = identity.issue_local_session()

    principal = identity.principal_from_session(token)

    assert principal.principal_id == owner.user_id
    assert principal.principal_kind == "user"
    assert principal.authorization_subject_ref == owner.user_id
    assert principal.session_ref
    assert token not in principal.session_ref


def test_composition_passes_configured_system_principals(tmp_path):
    config = BackendConfig(
        "sqlite",
        tmp_path / "business.sqlite3",
        None,
        None,
        frozenset(),
        False,
        frozenset({"system:calendar-worker"}),
    )

    # Composition now publishes persisted source settings on startup, so it needs a
    # migrated schema even when only identity wiring is under test.
    services = build_services(config)

    assert services.identity.trusted_system_principals == frozenset({"system:calendar-worker"})
    assert services.media_merge is not None


def test_config_reads_trusted_system_principals_from_environment(monkeypatch):
    monkeypatch.setenv("OTAKUNEKO_DB_BACKEND", "sqlite")
    monkeypatch.setenv("OTAKUNEKO_SQLITE_PATH", "business.sqlite3")
    monkeypatch.setenv("OTAKUNEKO_TRUSTED_SYSTEM_PRINCIPALS", "system:worker, system:calendar")
    monkeypatch.setenv("OTAKUNEKO_HTTP_CURSOR_SECRET", "stable-http-cursor-secret-32-bytes")

    config = BackendConfig.from_env()

    assert config.trusted_system_principals == frozenset({"system:worker", "system:calendar"})
    assert config.http_cursor_secret == "stable-http-cursor-secret-32-bytes"


def test_config_rejects_short_http_cursor_secret(monkeypatch):
    monkeypatch.setenv("OTAKUNEKO_DB_BACKEND", "sqlite")
    monkeypatch.setenv("OTAKUNEKO_SQLITE_PATH", "business.sqlite3")
    monkeypatch.setenv("OTAKUNEKO_HTTP_CURSOR_SECRET", "too-short")

    with pytest.raises(ValueError, match="HTTP cursor secret"):
        BackendConfig.from_env()
