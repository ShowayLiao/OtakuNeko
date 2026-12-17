"""Encrypted persistence for user-supplied data-source credentials.

Reuses the AES-256-GCM machinery from
:mod:`otakuneko_infrastructure.credential_cipher` and the
``source_credentials`` table added by migration 0022 (SQLite) / 0021
(PostgreSQL).  A source credential is a token typed by the local owner on the
data-source settings page (for example the TMDB API Read Access Token); it is
never persisted in the settings table, never returned by an API and never
logged.  The encryption key is loaded lazily and lives outside the database.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

from otakuneko_infrastructure.credential_cipher import (
    CREDENTIAL_ID_MAX_LENGTH,
    CredentialCipher,
    CredentialError,
    CredentialStoreDatabase,
    EncryptedCredentialStore,
    decode_env_key,
    load_key,
)
from otakuneko_services.contracts import ServiceError

SOURCE_CREDENTIAL_KEY_ENV = "OTAKUNEKO_SOURCE_CREDENTIAL_KEY"
SOURCE_CREDENTIAL_KEY_FILE_NAME = "source-credential.key"
SOURCE_CREDENTIAL_ID_PREFIX = "srccred_"
SOURCE_CREDENTIAL_TABLE = "source_credentials"
_SOURCE_CREDENTIAL_PAYLOAD_KEY = "token"


def source_credential_key_configured() -> bool:
    """Whether a source credential encryption key is provided by the environment."""

    value = os.environ.get(SOURCE_CREDENTIAL_KEY_ENV)
    return bool(value and value.strip())


def source_credential_key_path(data_dir: Path) -> Path:
    return Path(data_dir) / "credentials" / SOURCE_CREDENTIAL_KEY_FILE_NAME


def load_source_cipher(data_dir: Path | None) -> CredentialCipher:
    """Load (or create) the key used for source credential encryption.

    File-based material is used when a data directory is available; a
    deployment without one must provide ``OTAKUNEKO_SOURCE_CREDENTIAL_KEY``
    instead.
    """

    if data_dir is not None:
        return CredentialCipher(
            key=load_key(
                env_names=(SOURCE_CREDENTIAL_KEY_ENV,),
                key_path=source_credential_key_path(data_dir),
            )
        )
    value = os.environ.get(SOURCE_CREDENTIAL_KEY_ENV)
    if not value or not value.strip():
        raise CredentialError(
            "credential_key_missing",
            "set OTAKUNEKO_SOURCE_CREDENTIAL_KEY when no data directory is configured",
        )
    return CredentialCipher(key=decode_env_key(value, env_name=SOURCE_CREDENTIAL_KEY_ENV))


class SourceCredentialStore:
    """Persist per-source tokens as authenticated ciphertext."""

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
                table=SOURCE_CREDENTIAL_TABLE,
                id_prefix=SOURCE_CREDENTIAL_ID_PREFIX,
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
                table=SOURCE_CREDENTIAL_TABLE,
                id_prefix=SOURCE_CREDENTIAL_ID_PREFIX,
            )
        return self._store

    @staticmethod
    def _credential_id(source_id: str) -> str:
        if not isinstance(source_id, str) or not source_id:
            raise ValueError("source id is invalid")
        credential_id = f"{SOURCE_CREDENTIAL_ID_PREFIX}{source_id}"
        if len(credential_id) > CREDENTIAL_ID_MAX_LENGTH:
            raise ValueError("source id is too long for a credential id")
        return credential_id

    def save(self, source_id: str, token: str) -> str:
        """Encrypt and upsert the token for one source, returning its credential id."""

        try:
            return self._credential_store().save(
                self._credential_id(source_id),
                {_SOURCE_CREDENTIAL_PAYLOAD_KEY: token},
            )
        except CredentialError as error:
            raise ServiceError("credential_unavailable") from error

    def token(self, source_id: str) -> str | None:
        """Return the decrypted token, or ``None`` when absent or unreadable."""

        try:
            credential_id = self._credential_id(source_id)
        except ValueError:
            return None
        try:
            payload = self._credential_store().load(credential_id)
        except (CredentialError, ServiceError):
            return None
        value = payload.get(_SOURCE_CREDENTIAL_PAYLOAD_KEY)
        if not isinstance(value, str) or not value.strip():
            return None
        return value

    def configured(self, source_id: str) -> bool:
        return self.token(source_id) is not None

    def delete(self, source_id: str) -> None:
        try:
            self._credential_store().delete(self._credential_id(source_id))
        except CredentialError as error:
            raise ServiceError("credential_unavailable") from error


__all__ = [
    "SOURCE_CREDENTIAL_ID_PREFIX",
    "SOURCE_CREDENTIAL_KEY_ENV",
    "SOURCE_CREDENTIAL_KEY_FILE_NAME",
    "SOURCE_CREDENTIAL_TABLE",
    "SourceCredentialStore",
    "load_source_cipher",
    "source_credential_key_configured",
    "source_credential_key_path",
]
