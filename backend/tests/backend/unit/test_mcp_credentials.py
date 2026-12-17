from __future__ import annotations

import base64
import hashlib

import pytest

from otakuneko_backend.config import BackendConfig
from otakuneko_backend.mcp.credentials import (
    CREDENTIAL_KEY_BYTES,
    CREDENTIAL_KEY_ENV,
    CREDENTIAL_KEY_FILE_NAME,
    CredentialCipher,
    CredentialError,
    CredentialStore,
    credential_key_path,
)
from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_infrastructure.repository_sets import SqliteRepositorySet

KEY = bytes(range(CREDENTIAL_KEY_BYTES))
OTHER_KEY = bytes(reversed(range(CREDENTIAL_KEY_BYTES)))
BEARER = {"kind": "bearer", "token": "super-secret-bearer-token"}
HEADERS = {"kind": "headers", "headers": [["X-Api-Key", "super-secret-header-value"]]}


_UNSET = object()


def _config(
    tmp_path,
    *,
    agent_data_dir=None,
    sqlite_path=_UNSET,
) -> BackendConfig:
    if sqlite_path is _UNSET:
        sqlite_path = tmp_path / "data" / "business.sqlite3"
    return BackendConfig(
        database_backend="sqlite",
        sqlite_path=sqlite_path,
        postgres_dsn=None,
        local_setup_secret="test-only-setup-secret",
        trusted_issuers=frozenset(),
        allow_remote_registration=False,
        agent_data_dir=agent_data_dir,
    )


def _database(tmp_path) -> SqliteDatabase:
    repositories = SqliteRepositorySet(SqliteDatabase(tmp_path / "business.sqlite3"))
    repositories.migrate()
    return repositories.database


def test_cipher_roundtrip_and_token_shape() -> None:
    cipher = CredentialCipher(key=KEY)
    token = cipher.encrypt(BEARER)
    assert token.startswith(f"v1.{cipher.key_version}.")
    assert cipher.decrypt(token) == BEARER
    assert len(cipher.key_version) == 8


def test_cipher_uses_fresh_nonce_per_encryption() -> None:
    cipher = CredentialCipher(key=KEY)
    assert cipher.encrypt(BEARER) != cipher.encrypt(BEARER)


def test_key_version_is_derived_from_key() -> None:
    cipher = CredentialCipher(key=KEY)
    assert cipher.key_version == hashlib.sha256(KEY).hexdigest()[:8]
    with pytest.raises(ValueError):
        CredentialCipher(key=KEY, key_version="deadbeef")


def test_cipher_rejects_wrong_key_length() -> None:
    with pytest.raises(ValueError):
        CredentialCipher(key=b"short")


def test_wrong_key_cannot_decrypt() -> None:
    token = CredentialCipher(key=KEY).encrypt(BEARER)
    other = CredentialCipher(key=OTHER_KEY)
    with pytest.raises(CredentialError) as error:
        other.decrypt(token)
    assert error.value.code == "credential_decrypt_failed"
    assert BEARER["token"] not in str(error.value)


@pytest.mark.parametrize(
    "token",
    [
        "",
        "not-a-token",
        "v2.00000000.abcd",
        "v1.00000000",
        "v1.00000000.@@@@",
        "v1.00000000.abc",
    ],
)
def test_malformed_tokens_are_rejected(token: str) -> None:
    cipher = CredentialCipher(key=KEY)
    with pytest.raises(CredentialError) as error:
        cipher.decrypt(token)
    assert error.value.code == "credential_decrypt_failed"


def test_tampered_ciphertext_is_rejected() -> None:
    cipher = CredentialCipher(key=KEY)
    token = cipher.encrypt(BEARER)
    prefix, blob = token.rsplit(".", 1)
    flipped = blob[:5] + ("A" if blob[5] != "A" else "B") + blob[6:]
    with pytest.raises(CredentialError) as error:
        cipher.decrypt(f"{prefix}.{flipped}")
    assert error.value.code == "credential_decrypt_failed"


def test_cipher_repr_and_errors_never_contain_key_material() -> None:
    cipher = CredentialCipher(key=KEY)
    assert KEY.hex() not in repr(cipher)
    error = CredentialError("credential_decrypt_failed", "MCP credential could not be read")
    assert "super-secret" not in repr(error)
    assert "super-secret" not in str(error)


def test_load_prefers_environment_key(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv(CREDENTIAL_KEY_ENV, base64.urlsafe_b64encode(KEY).decode())
    cipher = CredentialCipher.load(_config(tmp_path))
    assert cipher.key == KEY
    assert not credential_key_path(_config(tmp_path)).exists()


def test_load_accepts_unpadded_environment_key(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv(CREDENTIAL_KEY_ENV, base64.urlsafe_b64encode(KEY).decode().rstrip("="))
    assert CredentialCipher.load(_config(tmp_path)).key == KEY


@pytest.mark.parametrize(
    "value",
    ["", "not base64!!", base64.urlsafe_b64encode(b"x" * 16).decode()],
)
def test_invalid_environment_key_is_rejected(tmp_path, monkeypatch, value: str) -> None:
    monkeypatch.setenv(CREDENTIAL_KEY_ENV, value)
    with pytest.raises(CredentialError) as error:
        CredentialCipher.load(_config(tmp_path))
    assert error.value.code == "credential_key_missing"


def test_key_file_is_created_once_and_reused(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv(CREDENTIAL_KEY_ENV, raising=False)
    config = _config(tmp_path)
    expected = credential_key_path(config)
    first = CredentialCipher.load(config)
    assert expected.is_file()
    assert len(expected.read_bytes()) == CREDENTIAL_KEY_BYTES
    second = CredentialCipher.load(config)
    assert second.key == first.key
    assert second.key_version == first.key_version


def test_key_file_uses_explicit_agent_data_dir(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv(CREDENTIAL_KEY_ENV, raising=False)
    data_dir = tmp_path / "agent-data"
    config = _config(tmp_path, agent_data_dir=data_dir)
    assert credential_key_path(config) == data_dir / CREDENTIAL_KEY_FILE_NAME
    CredentialCipher.load(config)
    assert (data_dir / CREDENTIAL_KEY_FILE_NAME).is_file()


def test_corrupt_key_file_is_rejected(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv(CREDENTIAL_KEY_ENV, raising=False)
    config = _config(tmp_path)
    path = credential_key_path(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"too-short")
    with pytest.raises(CredentialError) as error:
        CredentialCipher.load(config)
    assert error.value.code == "credential_corrupt"


def test_missing_key_source_is_an_error(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv(CREDENTIAL_KEY_ENV, raising=False)
    config = _config(tmp_path, agent_data_dir=None, sqlite_path=None)
    with pytest.raises(CredentialError) as error:
        CredentialCipher.load(config)
    assert error.value.code == "credential_key_missing"


def test_store_roundtrips_encrypted_payload(tmp_path) -> None:
    database = _database(tmp_path)
    store = CredentialStore(database, CredentialCipher(key=KEY))
    credential_id = store.save(None, BEARER)
    assert credential_id.startswith("mcpcred_")
    assert store.load(credential_id) == BEARER
    with database.transaction() as executor:
        ciphertext = executor.execute(
            "SELECT ciphertext FROM mcp_credentials WHERE credential_id = ?",
            (credential_id,),
        ).fetchone()["ciphertext"]
    assert BEARER["token"] not in str(ciphertext)
    assert str(ciphertext).startswith("v1.")


def test_store_upserts_existing_credential_id(tmp_path) -> None:
    database = _database(tmp_path)
    store = CredentialStore(database, CredentialCipher(key=KEY))
    credential_id = store.save(None, BEARER)
    same_id = store.save(credential_id, HEADERS)
    assert same_id == credential_id
    assert store.load(credential_id) == HEADERS
    with database.transaction() as executor:
        count_row = executor.execute("SELECT COUNT(*) AS total FROM mcp_credentials").fetchone()
    assert int(count_row["total"]) == 1


def test_store_rejects_missing_or_deleted_credential(tmp_path) -> None:
    database = _database(tmp_path)
    store = CredentialStore(database, CredentialCipher(key=KEY))
    with pytest.raises(CredentialError) as error:
        store.load("mcpcred_missing")
    assert error.value.code == "credential_corrupt"
    credential_id = store.save(None, BEARER)
    store.delete(credential_id)
    with pytest.raises(CredentialError):
        store.load(credential_id)


def test_store_save_joins_caller_transaction(tmp_path) -> None:
    database = _database(tmp_path)
    store = CredentialStore(database, CredentialCipher(key=KEY))
    credential_id = "mcpcred_rollback"
    with pytest.raises(RuntimeError), database.transaction() as executor:
        store.save(credential_id, BEARER, executor=executor)
        raise RuntimeError("rollback")
    with pytest.raises(CredentialError):
        store.load(credential_id)


def test_store_ciphertext_is_bound_to_key_version(tmp_path) -> None:
    database = _database(tmp_path)
    store = CredentialStore(database, CredentialCipher(key=KEY))
    credential_id = store.save(None, BEARER)
    other = CredentialStore(database, CredentialCipher(key=OTHER_KEY))
    with pytest.raises(CredentialError) as error:
        other.load(credential_id)
    assert error.value.code == "credential_decrypt_failed"
