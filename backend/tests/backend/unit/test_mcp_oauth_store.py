from __future__ import annotations

import pytest

from otakuneko_backend.mcp.credentials import (
    CREDENTIAL_KEY_BYTES,
    CredentialCipher,
    CredentialError,
    CredentialStore,
)
from otakuneko_backend.mcp.oauth_store import (
    OAUTH_CLIENT_SECRET_KIND,
    OAUTH_REDIRECT_PATH,
    OAuthAuthorizationServer,
    OAuthError,
    OAuthStore,
    oauth_client_secret_ref,
    oauth_credential_id,
)
from otakuneko_backend.mcp.registration_store import McpServerRecord, RegistrationStore
from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_infrastructure.repository_sets import SqliteRepositorySet

KEY = bytes(range(CREDENTIAL_KEY_BYTES))
TS = "2026-11-23T00:00:00+00:00"
REDIRECT_URI = f"http://127.0.0.1{OAUTH_REDIRECT_PATH}"
OWNER = "owner-1"
SERVER_ID = "srv-1"
CLIENT_SECRET = "oauth-client-secret-value"


def _database(tmp_path) -> SqliteDatabase:
    repositories = SqliteRepositorySet(SqliteDatabase(tmp_path / "business.sqlite3"))
    repositories.migrate()
    return repositories.database


def _credentials(database: SqliteDatabase) -> CredentialStore:
    return CredentialStore(database, CredentialCipher(key=KEY))


def _seed_server(database: SqliteDatabase) -> None:
    RegistrationStore(database).create_server(
        McpServerRecord(
            server_id=SERVER_ID,
            owner_id=OWNER,
            display_name="OAuth server",
            endpoint="https://example.com/mcp",
            transport="streamable_http",
            auth_type="oauth",
            credential_ref=None,
            header_names=(),
            auth_status="not_configured",
            enabled=True,
            status="available",
            timeout_seconds=10.0,
            config_revision=1,
            discovery_revision=0,
            last_error_code=None,
            last_checked_at=None,
            last_success_at=None,
            created_at=TS,
            updated_at=TS,
        )
    )


def _client(
    *,
    method: str = "none",
    secret: str | None = CLIENT_SECRET,
    client_id: str = "client-1",
    issuer: str = "https://auth.example.com",
) -> OAuthAuthorizationServer:
    return OAuthAuthorizationServer(
        issuer=issuer,
        authorization_endpoint=f"{issuer}/authorize",
        token_endpoint=f"{issuer}/token",
        registration_endpoint=f"{issuer}/register",
        scopes_supported=("mcp.read", "mcp.write"),
        resource="https://example.com/mcp",
        client_id=client_id,
        client_secret=secret,
        token_endpoint_auth_method=method,
    )


def _client_row(database: SqliteDatabase):
    with database.transaction() as executor:
        return executor.execute(
            "SELECT * FROM mcp_oauth_clients WHERE server_id = ?", (SERVER_ID,)
        ).fetchone()


def _ciphertext(database: SqliteDatabase, credential_id: str) -> str:
    with database.transaction() as executor:
        row = executor.execute(
            "SELECT ciphertext FROM mcp_credentials WHERE credential_id = ?",
            (credential_id,),
        ).fetchone()
    return str(row["ciphertext"])


def test_save_and_get_client_roundtrips_encrypted_secret(tmp_path) -> None:
    database = _database(tmp_path)
    credentials = _credentials(database)
    _seed_server(database)
    store = OAuthStore(database, credentials=credentials)
    client = _client(method="client_secret_post")

    store.save_client(server_id=SERVER_ID, record=client)

    loaded = store.get_client(SERVER_ID)
    assert loaded == client
    assert CLIENT_SECRET not in repr(loaded)
    row = _client_row(database)
    assert row is not None
    assert row["client_secret_ref"] == oauth_client_secret_ref(SERVER_ID)
    assert CLIENT_SECRET not in str(dict(row))
    secret_payload = credentials.load(oauth_client_secret_ref(SERVER_ID))
    assert secret_payload["kind"] == OAUTH_CLIENT_SECRET_KIND
    assert secret_payload["client_secret"] == CLIENT_SECRET
    ciphertext = _ciphertext(database, oauth_client_secret_ref(SERVER_ID))
    assert ciphertext.startswith("v1.")
    assert CLIENT_SECRET not in ciphertext


def test_client_without_secret_needs_no_credential_store(tmp_path) -> None:
    database = _database(tmp_path)
    _seed_server(database)
    store = OAuthStore(database)

    store.save_client(server_id=SERVER_ID, record=_client(secret=None))

    loaded = store.get_client(SERVER_ID)
    assert loaded is not None
    assert loaded.client_secret is None
    row = _client_row(database)
    assert row is not None
    assert row["client_secret_ref"] is None


def test_client_secret_requires_credential_store(tmp_path) -> None:
    database = _database(tmp_path)
    _seed_server(database)
    store = OAuthStore(database)

    with pytest.raises(OAuthError) as info:
        store.save_client(server_id=SERVER_ID, record=_client())

    assert info.value.code == "oauth_configuration_invalid"


def test_unsupported_token_endpoint_auth_method_is_rejected(tmp_path) -> None:
    database = _database(tmp_path)
    credentials = _credentials(database)
    _seed_server(database)
    store = OAuthStore(database, credentials=credentials)

    with pytest.raises(OAuthError) as info:
        store.save_client(server_id=SERVER_ID, record=_client(method="private_key_jwt"))

    assert info.value.code == "oauth_configuration_invalid"


def test_save_client_replaces_secret_and_removes_it_when_absent(tmp_path) -> None:
    database = _database(tmp_path)
    credentials = _credentials(database)
    _seed_server(database)
    store = OAuthStore(database, credentials=credentials)
    secret_ref = oauth_client_secret_ref(SERVER_ID)

    store.save_client(server_id=SERVER_ID, record=_client(secret="first-secret"))
    assert credentials.load(secret_ref)["client_secret"] == "first-secret"

    store.save_client(server_id=SERVER_ID, record=_client(secret="second-secret"))
    assert credentials.load(secret_ref)["client_secret"] == "second-secret"

    store.save_client(server_id=SERVER_ID, record=_client(secret=None))
    loaded = store.get_client(SERVER_ID)
    assert loaded is not None
    assert loaded.client_secret is None
    with pytest.raises(CredentialError):
        credentials.load(secret_ref)


def test_get_client_missing_returns_none(tmp_path) -> None:
    database = _database(tmp_path)
    store = OAuthStore(database, credentials=_credentials(database))

    assert store.get_client("missing-server") is None


def test_delete_client_removes_row_and_secret(tmp_path) -> None:
    database = _database(tmp_path)
    credentials = _credentials(database)
    _seed_server(database)
    store = OAuthStore(database, credentials=credentials)
    store.save_client(server_id=SERVER_ID, record=_client(method="client_secret_post"))

    store.delete_client(SERVER_ID)

    assert store.get_client(SERVER_ID) is None
    assert _client_row(database) is None
    with pytest.raises(CredentialError):
        credentials.load(oauth_client_secret_ref(SERVER_ID))


def test_transaction_roundtrip_and_single_use_consumption(tmp_path) -> None:
    database = _database(tmp_path)
    credentials = _credentials(database)
    _seed_server(database)
    store = OAuthStore(database, credentials=credentials)
    client = _client(method="client_secret_post")
    state = "state-" + "a" * 40
    verifier = "v" * 64

    store.create_transaction(
        state=state,
        server_id=SERVER_ID,
        owner_id=OWNER,
        code_verifier=verifier,
        redirect_uri=REDIRECT_URI,
        client=client,
        expires_at="2099-01-01T00:00:00+00:00",
    )

    transaction = store.get_transaction(state)
    assert transaction is not None
    assert transaction["server_id"] == SERVER_ID
    assert transaction["owner_id"] == OWNER
    assert transaction["code_verifier"] == verifier
    assert transaction["redirect_uri"] == REDIRECT_URI
    assert transaction["client_id"] == "client-1"
    assert transaction["client_secret_ref"] == oauth_client_secret_ref(SERVER_ID)
    assert transaction["scopes"] == ("mcp.read", "mcp.write")
    assert transaction["consumed_at"] is None
    assert transaction["expires_at"] == "2099-01-01T00:00:00.000000+00:00"
    assert transaction["created_at"].endswith("+00:00")

    assert store.consume_transaction(state, now="2026-11-23T00:01:00+00:00") is True
    assert store.consume_transaction(state, now="2026-11-23T00:01:00+00:00") is False
    consumed = store.get_transaction(state)
    assert consumed is not None
    assert consumed["consumed_at"] is not None


def test_consume_expired_or_unknown_transaction_fails(tmp_path) -> None:
    database = _database(tmp_path)
    credentials = _credentials(database)
    _seed_server(database)
    store = OAuthStore(database, credentials=credentials)
    state = "state-" + "b" * 40

    store.create_transaction(
        state=state,
        server_id=SERVER_ID,
        owner_id=OWNER,
        code_verifier="w" * 64,
        redirect_uri=REDIRECT_URI,
        client=_client(secret=None),
        expires_at="2026-11-23T00:00:01+00:00",
    )

    assert store.consume_transaction(state, now="2026-11-23T00:05:00+00:00") is False
    transaction = store.get_transaction(state)
    assert transaction is not None
    assert transaction["consumed_at"] is None
    assert store.consume_transaction("unknown-" + "c" * 20, now="2026-11-23T00:00:00+00:00") is (
        False
    )


def test_purge_expired_removes_old_and_consumed_transactions(tmp_path) -> None:
    database = _database(tmp_path)
    credentials = _credentials(database)
    _seed_server(database)
    store = OAuthStore(database, credentials=credentials)
    client = _client(secret=None)

    def create(state: str, expires_at: str) -> None:
        store.create_transaction(
            state=state,
            server_id=SERVER_ID,
            owner_id=OWNER,
            code_verifier="x" * 64,
            redirect_uri=REDIRECT_URI,
            client=client,
            expires_at=expires_at,
        )

    expired_state = "state-" + "d" * 40
    active_state = "state-" + "e" * 40
    consumed_state = "state-" + "f" * 40
    create(expired_state, "2020-01-01T00:00:00+00:00")
    create(active_state, "2099-01-02T00:00:00+00:00")
    create(consumed_state, "2099-01-03T00:00:00+00:00")
    assert store.consume_transaction(consumed_state, now="2026-11-23T00:00:00+00:00") is True

    removed = store.purge_expired(before="2099-01-01T00:00:00+00:00")

    assert removed == 2
    assert store.get_transaction(expired_state) is None
    assert store.get_transaction(consumed_state) is None
    assert store.get_transaction(active_state) is not None


def test_oauth_credential_identifiers_are_deterministic() -> None:
    secret_ref = oauth_client_secret_ref(SERVER_ID)
    credential_ref = oauth_credential_id(SERVER_ID)

    assert secret_ref.startswith("mcpoauthsec_")
    assert credential_ref.startswith("mcpoauthcred_")
    assert secret_ref != credential_ref
    assert len(secret_ref) <= 64
    assert len(credential_ref) <= 64
    assert secret_ref == oauth_client_secret_ref(SERVER_ID)
    assert oauth_credential_id("srv-2") != credential_ref
    with pytest.raises(ValueError):
        oauth_credential_id("")
