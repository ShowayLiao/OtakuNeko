"""P4 contracts: encrypted credentials, refresh-on-demand, revoke cleanup."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

import pytest
from tests.backend.support.fake_account_sync import FakeConnector, setup_account_sync

from otakuneko_infrastructure.account_credential_store import AccountCredentialStore
from otakuneko_infrastructure.credential_cipher import CredentialCipher
from otakuneko_services.account_credentials import AccountCredential
from otakuneko_services.contracts import ServiceError


def _run(awaitable):
    return asyncio.run(awaitable)


def _vault(repositories: Any) -> AccountCredentialStore:
    cipher = CredentialCipher(key=b"\x07" * 32)
    return AccountCredentialStore(repositories.database, cipher)


def _expired_credential() -> AccountCredential:
    return AccountCredential(
        provider="fake",
        access_token="expired-access-token",
        refresh_token="stored-refresh-token",
        obtained_at="2026-01-01T00:00:00+00:00",
        expires_at="2026-01-01T01:00:00+00:00",
    )


@dataclass(frozen=True, slots=True)
class _RefreshedToken:
    access_token: str
    expires_in: int
    refresh_token: str | None = None


class _Refresher:
    def __init__(
        self,
        *,
        access_token: str = "refreshed-access-token",
        refresh_token: str | None = None,
        failure: ServiceError | None = None,
    ) -> None:
        self.access_token = access_token
        self.refresh_token = refresh_token
        self.failure = failure
        self.seen: list[str] = []

    async def refresh(self, refresh_token: str) -> _RefreshedToken:
        self.seen.append(refresh_token)
        if self.failure is not None:
            raise self.failure
        return _RefreshedToken(
            access_token=self.access_token,
            expires_in=3600,
            refresh_token=self.refresh_token,
        )


def test_registered_binding_keeps_only_encrypted_credentials(
    owner_and_context, sqlite_repositories
) -> None:
    _, _, _, context = owner_and_context
    connector = FakeConnector()
    vault = _vault(sqlite_repositories)
    service, _ = setup_account_sync(sqlite_repositories, connector, credentials=vault)

    binding = _run(
        service.register_binding(
            context,
            provider="fake",
            credential="volatile-access-token",
            request_key="binding-register",
        )
    )

    assert binding.status == "active"
    assert binding.authorization_status == "authorized"
    assert binding.credential_expires_at is None
    assert connector.credential_checks == ["volatile-access-token"]
    with sqlite_repositories.transaction() as tx:
        binding_row = tx.execute(
            "SELECT credential_ref FROM account_bindings WHERE binding_id = ?",
            (binding.binding_id,),
        ).fetchone()
        credential_rows = tx.execute("SELECT ciphertext FROM account_credentials").fetchall()
    credential_ref = binding_row[0]
    assert isinstance(credential_ref, str)
    assert credential_ref.startswith("acctcred_")
    assert len(credential_rows) == 1
    ciphertext = credential_rows[0][0]
    assert "volatile-access-token" not in ciphertext
    assert vault.load(credential_ref).access_token == "volatile-access-token"

    views = _run(service.list_bindings(context))
    assert [view.authorization_status for view in views] == ["authorized"]


def test_snapshot_resolves_the_stored_credential_without_a_manual_token(
    owner_and_context, sqlite_repositories
) -> None:
    _, _, _, context = owner_and_context
    connector = FakeConnector()
    vault = _vault(sqlite_repositories)
    service, _ = setup_account_sync(sqlite_repositories, connector, credentials=vault)
    binding = _run(
        service.register_binding(
            context,
            provider="fake",
            credential="volatile-access-token",
            request_key="binding-register",
        )
    )

    snapshot = _run(
        service.create_remote_snapshot(
            context, binding_id=binding.binding_id, request_key="snapshot-1"
        )
    )

    assert snapshot.entry_count == 0
    assert [request.credential for request in connector.read_requests] == ["volatile-access-token"]


def test_expired_credential_is_refreshed_before_reading_the_collection(
    owner_and_context, sqlite_repositories
) -> None:
    _, _, _, context = owner_and_context
    connector = FakeConnector()
    vault = _vault(sqlite_repositories)
    refresher = _Refresher()
    service, _ = setup_account_sync(
        sqlite_repositories, connector, credentials=vault, refresher=refresher
    )
    binding = _run(
        service.register_binding(
            context,
            provider="fake",
            authorization=_expired_credential(),
            request_key="binding-register",
        )
    )
    assert binding.authorization_status == "reauth_required"

    _run(
        service.create_remote_snapshot(
            context, binding_id=binding.binding_id, request_key="snapshot-refresh"
        )
    )

    assert refresher.seen == ["stored-refresh-token"]
    assert [request.credential for request in connector.read_requests] == ["refreshed-access-token"]
    with sqlite_repositories.transaction() as tx:
        credential_ref = tx.execute(
            "SELECT credential_ref FROM account_bindings WHERE binding_id = ?",
            (binding.binding_id,),
        ).fetchone()[0]
    stored = vault.load(credential_ref)
    assert stored.access_token == "refreshed-access-token"
    # A provider that does not rotate refresh tokens keeps the original one.
    assert stored.refresh_token == "stored-refresh-token"
    views = _run(service.list_bindings(context))
    assert [view.authorization_status for view in views] == ["authorized"]


def test_expired_credential_without_refresh_support_requires_reauthorization(
    owner_and_context, sqlite_repositories
) -> None:
    _, _, _, context = owner_and_context
    connector = FakeConnector()
    vault = _vault(sqlite_repositories)
    service, _ = setup_account_sync(sqlite_repositories, connector, credentials=vault)
    binding = _run(
        service.register_binding(
            context,
            provider="fake",
            authorization=_expired_credential(),
            request_key="binding-register",
        )
    )

    with pytest.raises(ServiceError) as error:
        _run(
            service.create_remote_snapshot(
                context, binding_id=binding.binding_id, request_key="snapshot-stale"
            )
        )
    assert error.value.code == "reauth_required"
    assert connector.read_requests == []


def test_failed_refresh_requires_reauthorization(owner_and_context, sqlite_repositories) -> None:
    _, _, _, context = owner_and_context
    connector = FakeConnector()
    vault = _vault(sqlite_repositories)
    refresher = _Refresher(failure=ServiceError("oauth_refresh_failed"))
    service, _ = setup_account_sync(
        sqlite_repositories, connector, credentials=vault, refresher=refresher
    )
    binding = _run(
        service.register_binding(
            context,
            provider="fake",
            authorization=_expired_credential(),
            request_key="binding-register",
        )
    )

    with pytest.raises(ServiceError) as error:
        _run(
            service.create_remote_snapshot(
                context, binding_id=binding.binding_id, request_key="snapshot-refresh"
            )
        )
    assert error.value.code == "reauth_required"
    assert refresher.seen == ["stored-refresh-token"]


def test_revoked_binding_deletes_its_stored_credential(
    owner_and_context, sqlite_repositories
) -> None:
    _, _, _, context = owner_and_context
    connector = FakeConnector()
    vault = _vault(sqlite_repositories)
    service, _ = setup_account_sync(sqlite_repositories, connector, credentials=vault)
    binding = _run(
        service.register_binding(
            context,
            provider="fake",
            credential="volatile-access-token",
            request_key="binding-register",
        )
    )

    revoked = _run(
        service.revoke_binding(context, binding.binding_id, request_key="binding-revoke")
    )

    assert revoked.status == "revoked"
    assert revoked.authorization_status == "revoked"
    assert revoked.credential_expires_at is None
    with sqlite_repositories.transaction() as tx:
        assert tx.execute("SELECT COUNT(*) FROM account_credentials").fetchone()[0] == 0
        assert (
            tx.execute(
                "SELECT credential_ref FROM account_bindings WHERE binding_id = ?",
                (binding.binding_id,),
            ).fetchone()[0]
            is None
        )


def test_unreadable_stored_credential_is_reported_and_not_silently_ignored(
    owner_and_context, sqlite_repositories
) -> None:
    _, _, _, context = owner_and_context
    connector = FakeConnector()
    vault = _vault(sqlite_repositories)
    service, _ = setup_account_sync(sqlite_repositories, connector, credentials=vault)
    binding = _run(
        service.register_binding(
            context,
            provider="fake",
            credential="volatile-access-token",
            request_key="binding-register",
        )
    )
    with sqlite_repositories.transaction() as tx:
        tx.execute(
            "DELETE FROM account_credentials WHERE credential_id IN "
            "(SELECT credential_ref FROM account_bindings WHERE binding_id = ?)",
            (binding.binding_id,),
        )

    views = _run(service.list_bindings(context))
    assert [view.authorization_status for view in views] == ["credential_unavailable"]
    with pytest.raises(ServiceError) as error:
        _run(
            service.create_remote_snapshot(
                context, binding_id=binding.binding_id, request_key="snapshot-lost"
            )
        )
    assert error.value.code == "reauth_required"


def test_stored_credential_is_reusable_after_a_service_restart(
    owner_and_context, sqlite_repositories
) -> None:
    """The vault is the source of truth, so a fresh process keeps working (P4.5)."""

    _, _, _, context = owner_and_context
    connector = FakeConnector()
    service, _ = setup_account_sync(
        sqlite_repositories, connector, credentials=_vault(sqlite_repositories)
    )
    binding = _run(
        service.register_binding(
            context,
            provider="fake",
            credential="volatile-access-token",
            request_key="binding-register",
        )
    )

    restarted_connector = FakeConnector()
    restarted, _ = setup_account_sync(
        sqlite_repositories, restarted_connector, credentials=_vault(sqlite_repositories)
    )
    views = _run(restarted.list_bindings(context))
    assert [(view.binding_id, view.authorization_status) for view in views] == [
        (binding.binding_id, "authorized")
    ]

    _run(
        restarted.create_remote_snapshot(
            context, binding_id=binding.binding_id, request_key="snapshot-after-restart"
        )
    )
    assert [request.credential for request in restarted_connector.read_requests] == [
        "volatile-access-token"
    ]
