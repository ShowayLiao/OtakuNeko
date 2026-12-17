from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import httpx2
import pytest
from scripts.mcp_oauth_fixture import run_fixture

from harness_adapters.business.transport import open_mcp_client
from otakuneko_backend.mcp.credentials import (
    CREDENTIAL_KEY_BYTES,
    CredentialCipher,
    CredentialStore,
)
from otakuneko_backend.mcp.oauth_flow import McpOAuthService, utcnow
from otakuneko_backend.mcp.oauth_store import (
    OAUTH_REDIRECT_PATH,
    OAuthAuthorizationServer,
    OAuthAuthorizationStart,
    OAuthError,
    OAuthStore,
    oauth_client_secret_ref,
)
from otakuneko_backend.mcp.registration_store import McpServerRecord, RegistrationStore
from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_infrastructure.repository_sets import SqliteRepositorySet

KEY = bytes(range(CREDENTIAL_KEY_BYTES))
TS = "2026-11-23T00:00:00+00:00"
REDIRECT_URI = f"http://127.0.0.1{OAUTH_REDIRECT_PATH}"
SERVER_ID = "srv-1"
OWNER = "owner-1"


def _database(tmp_path) -> SqliteDatabase:
    repositories = SqliteRepositorySet(SqliteDatabase(tmp_path / "business.sqlite3"))
    repositories.migrate()
    return repositories.database


def _credentials(database: SqliteDatabase) -> CredentialStore:
    return CredentialStore(database, CredentialCipher(key=KEY))


def _seed_server(database: SqliteDatabase, endpoint: str) -> None:
    RegistrationStore(database).create_server(
        McpServerRecord(
            server_id=SERVER_ID,
            owner_id=OWNER,
            display_name="OAuth server",
            endpoint=endpoint,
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


def _service(database: SqliteDatabase, credentials: CredentialStore) -> McpOAuthService:
    return McpOAuthService(
        store=OAuthStore(database, credentials=credentials),
        credentials=credentials,
        redirect_uri=REDIRECT_URI,
        clock=utcnow,
        timeout_seconds=5.0,
    )


async def _complete(fixture, service: McpOAuthService) -> tuple[str, dict]:
    start = await service.begin_authorization(
        server_id=SERVER_ID, owner_id=OWNER, endpoint=fixture.resource_url
    )
    async with httpx2.AsyncClient(follow_redirects=False, timeout=5.0) as client:
        response = await client.get(start.authorization_url)
    assert response.status_code == 302
    code = parse_qs(urlparse(response.headers["location"]).query)["code"][0]
    result = await service.complete_authorization(state=start.state, code=code)
    return result.credential_ref, service.credentials.load(result.credential_ref)


def _s256(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _ciphertext(database: SqliteDatabase, credential_id: str) -> str:
    with database.transaction() as executor:
        row = executor.execute(
            "SELECT ciphertext FROM mcp_credentials WHERE credential_id = ?",
            (credential_id,),
        ).fetchone()
    return str(row["ciphertext"])


def test_oauth_tokens_are_encrypted_at_rest(tmp_path) -> None:
    async def scenario() -> None:
        database = _database(tmp_path)
        credentials = _credentials(database)
        async with run_fixture() as fixture:
            _seed_server(database, fixture.resource_url)
            service = _service(database, credentials)
            credential_ref, payload = await _complete(fixture, service)
            database_bytes = (tmp_path / "business.sqlite3").read_bytes()

            assert payload["access_token"].encode() not in database_bytes
            assert payload["refresh_token"].encode() not in database_bytes
            ciphertext = _ciphertext(database, credential_ref)
            assert ciphertext.startswith("v1.")
            assert payload["access_token"] not in ciphertext
            assert payload["refresh_token"] not in ciphertext

    asyncio.run(scenario())


def test_oauth_client_secret_is_encrypted_at_rest(tmp_path) -> None:
    async def scenario() -> None:
        database = _database(tmp_path)
        credentials = _credentials(database)
        async with run_fixture(auth_methods=("client_secret_post",)) as fixture:
            _seed_server(database, fixture.resource_url)
            service = _service(database, credentials)
            server = await service.discover_authorization_server(
                server_id=SERVER_ID, endpoint=fixture.resource_url
            )
            assert server.client_secret is not None
            database_bytes = (tmp_path / "business.sqlite3").read_bytes()
            with database.transaction() as executor:
                row = executor.execute(
                    "SELECT * FROM mcp_oauth_clients WHERE server_id = ?", (SERVER_ID,)
                ).fetchone()

            assert row is not None
            assert server.client_secret not in str(dict(row))
            assert server.client_secret.encode() not in database_bytes
            secret_payload = credentials.load(oauth_client_secret_ref(SERVER_ID))
            assert secret_payload["client_secret"] == server.client_secret

    asyncio.run(scenario())


def test_transaction_rows_store_only_the_client_secret_reference(tmp_path) -> None:
    async def scenario() -> None:
        database = _database(tmp_path)
        credentials = _credentials(database)
        async with run_fixture(auth_methods=("client_secret_post",)) as fixture:
            _seed_server(database, fixture.resource_url)
            service = _service(database, credentials)
            start = await service.begin_authorization(
                server_id=SERVER_ID, owner_id=OWNER, endpoint=fixture.resource_url
            )
            server = service.store.get_client(SERVER_ID)
            assert server is not None
            assert server.client_secret is not None
            with database.transaction() as executor:
                row = executor.execute(
                    "SELECT * FROM mcp_oauth_transactions WHERE state = ?",
                    (start.state,),
                ).fetchone()

            assert row is not None
            assert row["client_secret_ref"] == oauth_client_secret_ref(SERVER_ID)
            assert server.client_secret not in str(dict(row))

    asyncio.run(scenario())


def test_authorization_start_uses_pkce_s256_and_fixed_redirect(tmp_path) -> None:
    async def scenario() -> None:
        database = _database(tmp_path)
        credentials = _credentials(database)
        async with run_fixture() as fixture:
            _seed_server(database, fixture.resource_url)
            service = _service(database, credentials)
            start = await service.begin_authorization(
                server_id=SERVER_ID, owner_id=OWNER, endpoint=fixture.resource_url
            )
            transaction = service.store.get_transaction(start.state)
            assert transaction is not None
            verifier = transaction["code_verifier"]
            query = parse_qs(urlparse(start.authorization_url).query)

            assert len(verifier) >= 43
            assert query["response_type"] == ["code"]
            assert query["redirect_uri"] == [REDIRECT_URI]
            assert query["code_challenge_method"] == ["S256"]
            assert query["code_challenge"] == [_s256(verifier)]
            assert query["state"] == [start.state]
            assert query["resource"] == [fixture.resource_url]
            assert query["scope"] == ["mcp.read"]
            assert len(start.state) >= 43

    asyncio.run(scenario())


def test_authorization_state_is_single_use(tmp_path) -> None:
    async def scenario() -> None:
        database = _database(tmp_path)
        credentials = _credentials(database)
        async with run_fixture() as fixture:
            _seed_server(database, fixture.resource_url)
            service = _service(database, credentials)
            first = await service.begin_authorization(
                server_id=SERVER_ID, owner_id=OWNER, endpoint=fixture.resource_url
            )
            second = await service.begin_authorization(
                server_id=SERVER_ID, owner_id=OWNER, endpoint=fixture.resource_url
            )
            assert first.state != second.state

            with pytest.raises(OAuthError) as denied:
                await service.complete_authorization(
                    state=first.state, code="", error="access_denied"
                )
            assert denied.value.code == "oauth_authorization_denied"
            with pytest.raises(OAuthError) as replay:
                await service.complete_authorization(state=first.state, code="any-code")
            assert replay.value.code == "oauth_state_invalid"

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "redirect_uri",
    [
        "",
        "https://evil.example/callback",
        "http://127.0.0.1:8080/cb",
        "http://user:pass@127.0.0.1" + OAUTH_REDIRECT_PATH,
        "http://127.0.0.1" + OAUTH_REDIRECT_PATH + "?next=evil",
        "http://127.0.0.1" + OAUTH_REDIRECT_PATH + "#fragment",
        "ftp://127.0.0.1" + OAUTH_REDIRECT_PATH,
    ],
)
def test_redirect_uri_configuration_is_strict(tmp_path, redirect_uri: str) -> None:
    database = _database(tmp_path)
    credentials = _credentials(database)
    with pytest.raises(OAuthError) as failure:
        McpOAuthService(
            store=OAuthStore(database, credentials=credentials),
            credentials=credentials,
            redirect_uri=redirect_uri,
        )
    assert failure.value.code == "oauth_configuration_invalid"


def test_redirect_uri_with_custom_host_but_fixed_path_is_accepted(tmp_path) -> None:
    database = _database(tmp_path)
    credentials = _credentials(database)
    service = McpOAuthService(
        store=OAuthStore(database, credentials=credentials),
        credentials=credentials,
        redirect_uri="https://app.example.com" + OAUTH_REDIRECT_PATH,
    )
    assert service.redirect_uri.endswith(OAUTH_REDIRECT_PATH)


def test_oauth_dataclasses_hide_secrets_in_repr() -> None:
    server = OAuthAuthorizationServer(
        issuer="https://auth.example.com",
        authorization_endpoint="https://auth.example.com/authorize",
        token_endpoint="https://auth.example.com/token",
        registration_endpoint=None,
        scopes_supported=("mcp.read",),
        resource="https://example.com/mcp",
        client_id="client-1",
        client_secret="super-secret-client-value",
        token_endpoint_auth_method="client_secret_post",
    )
    start = OAuthAuthorizationStart(
        server_id=SERVER_ID,
        authorization_url="https://auth.example.com/authorize",
        state="super-secret-state",
        expires_at="2099-01-01T00:00:00+00:00",
    )

    assert "super-secret-client-value" not in repr(server)
    assert "super-secret-state" not in repr(start)


def test_failure_messages_do_not_leak_oauth_material(tmp_path) -> None:
    async def scenario() -> None:
        database = _database(tmp_path)
        credentials = _credentials(database)
        async with run_fixture() as fixture:
            _seed_server(database, fixture.resource_url)
            service = _service(database, credentials)

            start = await service.begin_authorization(
                server_id=SERVER_ID, owner_id=OWNER, endpoint=fixture.resource_url
            )
            transaction = service.store.get_transaction(start.state)
            assert transaction is not None
            verifier = transaction["code_verifier"]
            fixture.state.token_error_status = 500
            with pytest.raises(OAuthError) as exchange:
                await service.complete_authorization(
                    state=start.state, code="secret-authorization-code"
                )
            message = str(exchange.value)
            assert "secret-authorization-code" not in message
            assert verifier not in message
            assert "access_token" not in message

            fixture.state.token_error_status = None
            credential_ref, payload = await _complete(fixture, service)
            fixture.state.refresh_invalid_grant = True
            expired = dict(payload)
            expired["expires_at"] = (datetime.now(UTC) - timedelta(seconds=5)).isoformat(
                timespec="microseconds"
            )
            credentials.save(credential_ref, expired)
            with pytest.raises(OAuthError) as refresh:
                await service.refresh(SERVER_ID)
            refresh_message = str(refresh.value)
            assert payload["access_token"] not in refresh_message
            assert payload["refresh_token"] not in refresh_message
            assert verifier not in refresh_message

    asyncio.run(scenario())


def test_full_flow_does_not_log_tokens(tmp_path, caplog) -> None:
    async def scenario() -> None:
        database = _database(tmp_path)
        credentials = _credentials(database)
        async with run_fixture() as fixture:
            _seed_server(database, fixture.resource_url)
            service = _service(database, credentials)
            credential_ref, payload = await _complete(fixture, service)
            async with open_mcp_client(
                fixture.resource_url, payload["access_token"], mode="auto"
            ) as session:
                await session.list_tools()
            logging.getLogger("httpx").setLevel(logging.INFO)

            assert payload["access_token"] not in caplog.text
            assert payload["refresh_token"] not in caplog.text
            assert credentials.load(credential_ref)["access_token"] == payload["access_token"]

    with caplog.at_level(logging.INFO):
        asyncio.run(scenario())


def test_metadata_and_private_address_ssrf_is_rejected(tmp_path) -> None:
    async def scenario() -> None:
        database = _database(tmp_path)
        credentials = _credentials(database)
        async with run_fixture() as fixture:
            _seed_server(database, fixture.resource_url)
            service = _service(database, credentials)

            fixture.state.resource_metadata_override = "http://169.254.169.254/latest/meta-data"
            with pytest.raises(OAuthError) as metadata:
                await service.discover_authorization_server(
                    server_id=SERVER_ID, endpoint=fixture.resource_url
                )
            assert metadata.value.code == "oauth_metadata_unavailable"

            fixture.state.resource_metadata_override = None
            fixture.state.authorization_servers_override = ("https://10.0.0.1",)
            with pytest.raises(OAuthError) as issuer:
                await service.discover_authorization_server(
                    server_id=SERVER_ID, endpoint=fixture.resource_url
                )
            assert issuer.value.code == "oauth_metadata_unavailable"

            with pytest.raises(OAuthError) as endpoint:
                await service.discover_authorization_server(
                    server_id=SERVER_ID, endpoint="https://10.0.0.1/mcp"
                )
            assert endpoint.value.code == "oauth_configuration_invalid"

    asyncio.run(scenario())
