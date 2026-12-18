"""Encrypted persistence for external account credentials.

Reuses the AES-256-GCM machinery from
:mod:`otakuneko_infrastructure.credential_cipher` and the
``account_credentials`` table added by migration 0016 (SQLite) / 0015
(PostgreSQL).  The encryption key is never stored in the database and is loaded
lazily, so starting the backend does not create key material until an external
account actually stores a credential.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

from otakuneko_infrastructure.credential_cipher import (
    CredentialCipher,
    CredentialError,
    CredentialStoreDatabase,
    EncryptedCredentialStore,
    decode_env_key,
    load_key,
)
from otakuneko_services.account_credentials import AccountCredential
from otakuneko_services.contracts import ServiceError

ACCOUNT_CREDENTIAL_KEY_ENV = "OTAKUNEKO_ACCOUNT_CREDENTIAL_KEY"
ACCOUNT_CREDENTIAL_KEY_FILE_NAME = "account-credential.key"
ACCOUNT_CREDENTIAL_ID_PREFIX = "acctcred_"
ACCOUNT_CREDENTIAL_TABLE = "account_credentials"


def account_credential_key_configured() -> bool:
    """Whether a credential encryption key is provided by the environment."""

    value = os.environ.get(ACCOUNT_CREDENTIAL_KEY_ENV)
    return bool(value and value.strip())


def account_credential_key_path(data_dir: Path) -> Path:
    return Path(data_dir) / "credentials" / ACCOUNT_CREDENTIAL_KEY_FILE_NAME


def load_account_cipher(data_dir: Path | None) -> CredentialCipher:
    """Load (or create) the key used for account credential encryption.

    File-based material is used when a data directory is available; a
    deployment without one (for example PostgreSQL with ``OTAKUNEKO_AGENT_DATA_DIR``
    unset) must provide ``OTAKUNEKO_ACCOUNT_CREDENTIAL_KEY`` instead.
    """

    if data_dir is not None:
        return CredentialCipher(
            key=load_key(
                env_names=(ACCOUNT_CREDENTIAL_KEY_ENV,),
                key_path=account_credential_key_path(data_dir),
            )
        )
    value = os.environ.get(ACCOUNT_CREDENTIAL_KEY_ENV)
    if not value or not value.strip():
        raise CredentialError(
            "credential_key_missing",
            "set OTAKUNEKO_ACCOUNT_CREDENTIAL_KEY when no data directory is configured",
        )
    return CredentialCipher(key=decode_env_key(value, env_name=ACCOUNT_CREDENTIAL_KEY_ENV))


class AccountCredentialStore:
    """Persist :class:`AccountCredential` payloads as authenticated ciphertext."""

    def __init__(
        self,
        database: CredentialStoreDatabase,
        cipher: CredentialCipher | Callable[[], CredentialCipher],
    ) -> None:
        self._database = database
        self._cipher = cipher if isinstance(cipher, CredentialCipher) else None
        self._cipher_factory = None if self._cipher is not None else cipher
        self._store: EncryptedCredentialStore | None = None
        if self._cipher is not None:
            self._store = EncryptedCredentialStore(
                self._database,
                self._cipher,
                table=ACCOUNT_CREDENTIAL_TABLE,
                id_prefix=ACCOUNT_CREDENTIAL_ID_PREFIX,
            )

    def _credential_store(self) -> EncryptedCredentialStore:
        if self._store is None:
            cipher = self._cipher if self._cipher is not None else self._cipher_factory
            assert cipher is not None
            resolved = cipher() if callable(cipher) else cipher
            self._cipher = resolved
            self._store = EncryptedCredentialStore(
                self._database,
                resolved,
                table=ACCOUNT_CREDENTIAL_TABLE,
                id_prefix=ACCOUNT_CREDENTIAL_ID_PREFIX,
            )
        return self._store

    def save(
        self,
        credential_id: str | None,
        credential: AccountCredential,
        *,
        executor: object | None = None,
    ) -> str:
        try:
            return self._credential_store().save(
                credential_id,
                credential.to_payload(),
                executor=executor,
            )
        except CredentialError as error:
            raise ServiceError("credential_unavailable") from error

    def load(self, credential_id: str, *, executor: object | None = None) -> AccountCredential:
        try:
            payload = self._credential_store().load(credential_id, executor=executor)
        except CredentialError as error:
            raise ServiceError("credential_unavailable") from error
        return AccountCredential.from_payload(payload)

    def delete(self, credential_id: str, *, executor: object | None = None) -> None:
        try:
            self._credential_store().delete(credential_id, executor=executor)
        except CredentialError as error:
            raise ServiceError("credential_unavailable") from error


__all__ = [
    "ACCOUNT_CREDENTIAL_ID_PREFIX",
    "ACCOUNT_CREDENTIAL_KEY_ENV",
    "ACCOUNT_CREDENTIAL_KEY_FILE_NAME",
    "ACCOUNT_CREDENTIAL_TABLE",
    "AccountCredentialStore",
    "account_credential_key_path",
    "load_account_cipher",
]
