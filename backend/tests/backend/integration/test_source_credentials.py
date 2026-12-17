"""Encrypted per-source credential storage for the data-source settings page."""

from __future__ import annotations

from typing import Any

from otakuneko_infrastructure.credential_cipher import CredentialCipher
from otakuneko_infrastructure.source_credential_store import (
    SOURCE_CREDENTIAL_TABLE,
    SourceCredentialStore,
)

_TOKEN = "tmdb-read-access-token-canary"


def _vault(repositories: Any) -> SourceCredentialStore:
    return SourceCredentialStore(repositories.database, CredentialCipher(key=b"\x07" * 32))


def test_source_token_is_stored_encrypted_and_never_plaintext(
    sqlite_repositories: Any,
) -> None:
    vault = _vault(sqlite_repositories)
    assert vault.configured("tmdb.api") is False

    credential_id = vault.save("tmdb.api", _TOKEN)

    assert credential_id.startswith("srccred_")
    assert vault.token("tmdb.api") == _TOKEN
    assert vault.configured("tmdb.api") is True
    with sqlite_repositories.transaction() as tx:
        rows = tx.execute(
            f"SELECT credential_id, ciphertext FROM {SOURCE_CREDENTIAL_TABLE}"
        ).fetchall()
    assert len(rows) == 1
    assert rows[0][0] == credential_id
    assert _TOKEN not in rows[0][1]


def test_replacing_a_source_token_keeps_one_encrypted_row(
    sqlite_repositories: Any,
) -> None:
    vault = _vault(sqlite_repositories)
    vault.save("tmdb.api", "first-token")
    vault.save("tmdb.api", "second-token")

    assert vault.token("tmdb.api") == "second-token"
    with sqlite_repositories.transaction() as tx:
        count = tx.execute(f"SELECT COUNT(*) FROM {SOURCE_CREDENTIAL_TABLE}").fetchone()[0]
    assert count == 1


def test_deleted_source_token_is_reported_as_missing(sqlite_repositories: Any) -> None:
    vault = _vault(sqlite_repositories)
    vault.save("tmdb.api", _TOKEN)

    vault.delete("tmdb.api")
    vault.delete("tmdb.api")  # idempotent

    assert vault.token("tmdb.api") is None
    assert vault.configured("tmdb.api") is False


def test_unreadable_ciphertext_is_reported_not_silently_ignored(
    sqlite_repositories: Any,
) -> None:
    vault = _vault(sqlite_repositories)
    vault.save("tmdb.api", _TOKEN)
    with sqlite_repositories.transaction() as tx:
        tx.execute(f"UPDATE {SOURCE_CREDENTIAL_TABLE} SET ciphertext = ?", ("not-a-token",))

    assert vault.token("tmdb.api") is None
    assert vault.configured("tmdb.api") is False


def test_tokens_survive_a_service_restart(sqlite_repositories: Any) -> None:
    _vault(sqlite_repositories).save("tmdb.api", _TOKEN)

    restarted = _vault(sqlite_repositories)

    assert restarted.token("tmdb.api") == _TOKEN
