"""AES-256-GCM at-rest encryption for stored credential material.

Credentials (MCP server tokens, external account OAuth tokens) never live in
plaintext: they are stored as an authenticated ciphertext and the API layer only
sees an opaque ``credential_ref``.

The encryption key comes from one of three places, in order:

1. an environment variable holding the urlsafe base64 of exactly 32 random
   bytes (per credential family, e.g. ``OTAKUNEKO_MCP_CREDENTIAL_KEY``);
2. an existing key file (legacy locations are honored so upgrades keep working);
3. a new key file created with ``0o600`` on first use.

A missing or malformed key is a hard error. Credentials are never silently
stored in plaintext.

This module intentionally knows nothing about a specific database schema other
than the two credential tables it is allowed to write (``mcp_credentials`` and
``account_credentials``), so business services can store credentials without
depending on the third-party MCP registration module.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import hashlib
import json
import os
import secrets
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from otakuneko_infrastructure.database import PostgresDatabase, SqlExecutor, SqliteDatabase

CredentialStoreDatabase = SqliteDatabase | PostgresDatabase


def _sql_executor(executor: object) -> SqlExecutor:
    """Resolve a transaction executor from a :class:`SqlExecutor` or a repository.

    Business services pass their transaction-scoped repository so the credential
    write joins the same transaction as the row referencing it. Repositories wrap
    an executor, which is what the SQL dialect adapters need for date/json values.
    """

    inner = getattr(executor, "executor", None)
    if isinstance(inner, SqlExecutor):
        return inner
    if isinstance(executor, SqlExecutor):
        return executor
    raise TypeError("credential store requires a SQL transaction or repository executor")


CREDENTIAL_KEY_BYTES = 32
CREDENTIAL_NONCE_BYTES = 12
CREDENTIAL_TOKEN_VERSION = "v1"
CREDENTIAL_CIPHERTEXT_MAX_BYTES = 65536
CREDENTIAL_ID_MAX_LENGTH = 64

# Only these physical tables may hold encrypted credentials. The table name is
# interpolated into SQL by :class:`EncryptedCredentialStore`, so it must come
# from this closed allowlist rather than from a caller.
ALLOWED_CREDENTIAL_TABLES = frozenset(
    {
        "mcp_credentials",
        "account_credentials",
        "source_credentials",
        "web_retrieval_credentials",
    }
)

CredentialErrorCode = Literal[
    "credential_key_missing",
    "credential_decrypt_failed",
    "credential_corrupt",
]


class CredentialError(RuntimeError):
    """Credential material is unavailable or unreadable.

    Messages never contain the key, the token or any decrypted payload; callers
    may log ``code`` freely.
    """

    def __init__(self, code: CredentialErrorCode, message: str | None = None) -> None:
        super().__init__(message or code)
        self.code: CredentialErrorCode = code


def new_credential_id(prefix: str) -> str:
    """Return a fresh opaque credential identifier."""

    return f"{prefix}{uuid4().hex}"


def canonical_payload(payload: Mapping[str, Any]) -> bytes:
    try:
        text = json.dumps(
            dict(payload),
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError):
        raise CredentialError(
            "credential_corrupt", "credential payload is not JSON serializable"
        ) from None
    return text.encode("utf-8")


def decode_env_key(value: str, *, env_name: str) -> bytes:
    cleaned = value.strip()
    try:
        key = base64.urlsafe_b64decode(cleaned + "=" * (-len(cleaned) % 4))
    except (binascii.Error, ValueError):
        raise CredentialError(
            "credential_key_missing",
            f"{env_name} is not valid urlsafe base64",
        ) from None
    if len(key) != CREDENTIAL_KEY_BYTES:
        raise CredentialError(
            "credential_key_missing",
            f"{env_name} must decode to exactly {CREDENTIAL_KEY_BYTES} bytes",
        )
    return key


def _restrict_key_file(path: Path) -> None:
    # POSIX honors 0o600 exactly; on Windows chmod only toggles the read-only
    # bit, so the owning user's ACL from the parent directory governs access.
    with contextlib.suppress(OSError):
        os.chmod(path, 0o600)


def read_key_file(path: Path) -> bytes:
    try:
        data = path.read_bytes()
    except OSError:
        raise CredentialError(
            "credential_key_missing", "credential key file is not readable"
        ) from None
    if len(data) != CREDENTIAL_KEY_BYTES:
        raise CredentialError(
            "credential_corrupt",
            f"credential key file must contain exactly {CREDENTIAL_KEY_BYTES} bytes",
        )
    return data


def create_key_file(path: Path) -> bytes:
    key = secrets.token_bytes(CREDENTIAL_KEY_BYTES)
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    flags |= getattr(os, "O_BINARY", 0)
    try:
        descriptor = os.open(path, flags, 0o600)
    except FileExistsError:
        # Another process/thread won the creation race. Wait briefly for it to
        # flush the key: the winner creates the file before writing the bytes,
        # so an immediate read can observe a zero-length placeholder.
        deadline = time.monotonic() + 1.0
        while True:
            try:
                data = path.read_bytes()
            except OSError:
                data = b""
            if len(data) == CREDENTIAL_KEY_BYTES:
                _restrict_key_file(path)
                return data
            if time.monotonic() >= deadline:
                raise CredentialError(
                    "credential_corrupt",
                    f"credential key file must contain exactly {CREDENTIAL_KEY_BYTES} bytes",
                ) from None
            time.sleep(0.005)
    except OSError:
        raise CredentialError(
            "credential_key_missing", "credential key file cannot be created"
        ) from None
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(key)
    except OSError:
        raise CredentialError(
            "credential_key_missing", "credential key file cannot be written"
        ) from None
    _restrict_key_file(path)
    return key


def load_key(
    *,
    env_names: Sequence[str],
    key_path: Path,
    legacy_paths: Sequence[Path] = (),
) -> bytes:
    """Resolve the credential key without ever putting it in a database row."""

    for name in env_names:
        value = os.environ.get(name)
        if value is not None:
            return decode_env_key(value, env_name=name)
    if key_path.is_file():
        data = read_key_file(key_path)
        _restrict_key_file(key_path)
        return data
    for legacy in legacy_paths:
        if legacy.is_file():
            data = read_key_file(legacy)
            _restrict_key_file(legacy)
            return data
    return create_key_file(key_path)


@dataclass(frozen=True, slots=True)
class CredentialCipher:
    """AES-256-GCM cipher bound to one key version."""

    key: bytes = field(repr=False)
    key_version: str = ""

    def __post_init__(self) -> None:
        key = bytes(self.key)
        if len(key) != CREDENTIAL_KEY_BYTES:
            raise ValueError(f"credential key must be exactly {CREDENTIAL_KEY_BYTES} bytes")
        object.__setattr__(self, "key", key)
        computed = hashlib.sha256(key).hexdigest()[:8]
        if self.key_version and self.key_version != computed:
            raise ValueError("credential key_version does not match key")
        object.__setattr__(self, "key_version", computed)

    def encrypt(self, payload: Mapping[str, Any]) -> str:
        plaintext = canonical_payload(payload)
        nonce = os.urandom(CREDENTIAL_NONCE_BYTES)
        sealed = AESGCM(self.key).encrypt(nonce, plaintext, None)
        blob = base64.urlsafe_b64encode(nonce + sealed).decode("ascii").rstrip("=")
        return f"{CREDENTIAL_TOKEN_VERSION}.{self.key_version}.{blob}"

    def decrypt(self, token: str) -> dict[str, Any]:
        if not isinstance(token, str):
            raise CredentialError("credential_decrypt_failed", "credential token is malformed")
        parts = token.split(".")
        if len(parts) != 3 or parts[0] != CREDENTIAL_TOKEN_VERSION or parts[1] != self.key_version:
            raise CredentialError("credential_decrypt_failed", "credential token is malformed")
        blob = parts[2]
        try:
            raw = base64.urlsafe_b64decode(blob + "=" * (-len(blob) % 4))
        except (binascii.Error, ValueError):
            raise CredentialError(
                "credential_decrypt_failed", "credential token is malformed"
            ) from None
        if len(raw) <= CREDENTIAL_NONCE_BYTES:
            raise CredentialError("credential_decrypt_failed", "credential token is malformed")
        try:
            nonce = raw[:CREDENTIAL_NONCE_BYTES]
            plaintext = AESGCM(self.key).decrypt(nonce, raw[CREDENTIAL_NONCE_BYTES:], None)
        except (InvalidTag, ValueError):
            raise CredentialError(
                "credential_decrypt_failed",
                "credential cannot be decrypted with the configured key",
            ) from None
        try:
            value = json.loads(plaintext)
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise CredentialError(
                "credential_corrupt", "credential payload is unreadable"
            ) from None
        if not isinstance(value, dict):
            raise CredentialError("credential_corrupt", "credential payload is unreadable")
        return value


class EncryptedCredentialStore:
    """Encrypt/decrypt credential payloads and persist them in one allowlisted table."""

    def __init__(
        self,
        database: CredentialStoreDatabase,
        cipher: CredentialCipher,
        *,
        table: str,
        id_prefix: str,
    ) -> None:
        if table not in ALLOWED_CREDENTIAL_TABLES:
            raise ValueError("credential table is not supported")
        self.database = database
        self.cipher = cipher
        self._table = table
        self._id_prefix = id_prefix

    def save(
        self,
        credential_id: str | None,
        payload: Mapping[str, Any],
        *,
        executor: object | None = None,
    ) -> str:
        """Encrypt and upsert a payload, returning the credential identifier.

        Passing ``executor`` joins the caller's transaction so a credential can
        be written in the same transaction as the row that references it.
        """

        if executor is not None:
            return self._save(_sql_executor(executor), credential_id, payload)
        with self.database.transaction() as transaction:
            return self._save(transaction, credential_id, payload)

    def _save(
        self,
        executor: SqlExecutor,
        credential_id: str | None,
        payload: Mapping[str, Any],
    ) -> str:
        if credential_id is None:
            resolved_id = new_credential_id(self._id_prefix)
        else:
            resolved_id = credential_id
            if (
                not isinstance(resolved_id, str)
                or not 1 <= len(resolved_id) <= CREDENTIAL_ID_MAX_LENGTH
            ):
                raise ValueError("credential id is invalid")
        ciphertext = self.cipher.encrypt(payload)
        if len(ciphertext.encode("utf-8")) > CREDENTIAL_CIPHERTEXT_MAX_BYTES:
            raise ValueError("credential payload is too large")
        now = datetime.now(UTC).isoformat()
        executor.execute(
            f"INSERT INTO {self._table} "
            "(credential_id, ciphertext, key_version, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT (credential_id) DO UPDATE SET "
            "ciphertext = excluded.ciphertext, key_version = excluded.key_version, "
            "updated_at = excluded.updated_at",
            (
                resolved_id,
                ciphertext,
                self.cipher.key_version,
                executor.date_value(now),
                executor.date_value(now),
            ),
        )
        return resolved_id

    def load(self, credential_id: str, *, executor: object | None = None) -> dict[str, Any]:
        if executor is not None:
            return self._load(_sql_executor(executor), credential_id)
        with self.database.transaction() as transaction:
            return self._load(transaction, credential_id)

    def _load(self, executor: SqlExecutor, credential_id: str) -> dict[str, Any]:
        row = executor.execute(
            f"SELECT ciphertext FROM {self._table} WHERE credential_id = ?",
            (credential_id,),
        ).fetchone()
        if row is None:
            raise CredentialError("credential_corrupt", "credential is not available")
        return self.cipher.decrypt(str(row["ciphertext"]))

    def delete(self, credential_id: str, *, executor: object | None = None) -> None:
        if executor is not None:
            _sql_executor(executor).execute(
                f"DELETE FROM {self._table} WHERE credential_id = ?",
                (credential_id,),
            )
            return
        with self.database.transaction() as transaction:
            transaction.execute(
                f"DELETE FROM {self._table} WHERE credential_id = ?",
                (credential_id,),
            )
