from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx2
import pytest
from scripts.mcp_oauth_fixture import McpOAuthFixture, run_fixture

from harness_adapters.business.transport import open_mcp_client
from otakuneko_backend.mcp.credentials import (
    CREDENTIAL_KEY_BYTES,
    CredentialCipher,
    CredentialError,
    CredentialStore,
)
from otakuneko_backend.mcp.oauth_flow import McpOAuthService, utcnow
from otakuneko_backend.mcp.oauth_store import (
    OAUTH_REDIRECT_PATH,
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


async def _authorize(fixture: McpOAuthFixture, service: McpOAuthService) -> tuple[str, str]:
    start = await service.begin_authorization(
        server_id=SERVER_ID, owner_id=OWNER, endpoint=fixture.resource_url
    )
    async with httpx2.AsyncClient(follow_redirects=False, timeout=5.0) as client:
        response = await client.get(start.authorization_url)
    assert response.status_code == 302
    location = response.headers["location"]
    query = parse_qs(urlparse(location).query)
    assert query["state"] == [start.state]
    return start.state, query["code"][0]


async def _complete(fixture: McpOAuthFixture, service: McpOAuthService) -> dict[str, Any]:
    state, code = await _authorize(fixture, service)
    result = await service.complete_authorization(state=state, code=code)
    payload = service.credentials.load(result.credential_ref)
    return {"result": result, "payload": payload}


def _expire(credentials: CredentialStore, credential_ref: str, payload: dict[str, Any]) -> None:
    expired = dict(payload)
    expired["expires_at"] = (datetime.now(UTC) - timedelta(seconds=5)).isoformat(
        timespec="microseconds"
    )
    credentials.save(credential_ref, expired)


def test_full_authorization_unlocks_mcp_and_persists_encrypted_credential(tmp_path) -> None:
    async def scenario() -> None:
        database = _database(tmp_path)
        credentials = _credentials(database)
        async with run_fixture() as fixture:
            _seed_server(database, fixture.resource_url)
            service = _service(database, credentials)
            completed = await _complete(fixture, service)
            result = completed["result"]
            payload = completed["payload"]

            assert result.server_id == SERVER_ID
            assert result.owner_id == OWNER
            assert result.credential_ref == oauth_credential_id(SERVER_ID)
            assert payload["kind"] == "oauth"
            assert payload["server_id"] == SERVER_ID
            assert payload["token_type"] == "Bearer"
            assert payload["scope"] == "mcp.read"
            assert payload["issuer"] == fixture.issuer
            assert payload["authorization_endpoint"] == f"{fixture.issuer}/authorize"
            assert payload["token_endpoint"] == f"{fixture.issuer}/token"
            assert payload["registration_endpoint"] == f"{fixture.issuer}/register"
            assert payload["resource"] == fixture.resource_url
            assert payload["token_endpoint_auth_method"] == "none"
            assert payload["client_secret"] is None
            assert payload["access_token"].startswith("at-")
            assert payload["refresh_token"].startswith("rt-")
            assert payload["expires_at"].endswith("+00:00")
            assert fixture.state.counters["authorization_code_requests"] == 1

            async with open_mcp_client(
                fixture.resource_url, payload["access_token"], mode="auto"
            ) as session:
                tools = await session.list_tools()
            assert [tool.name for tool in tools.tools] == ["ping"]

            # A brand new service instance recovers the same encrypted credential.
            restarted = _service(database, _credentials(database))
            cached = await restarted.credential_payload(SERVER_ID)
            assert cached["access_token"] == payload["access_token"]

    asyncio.run(scenario())


def test_begin_authorization_reuses_registered_client(tmp_path) -> None:
    async def scenario() -> None:
        database = _database(tmp_path)
        credentials = _credentials(database)
        async with run_fixture() as fixture:
            _seed_server(database, fixture.resource_url)
            service = _service(database, credentials)
            await _complete(fixture, service)
            assert fixture.state.counters["registration_requests"] == 1
            assert len(fixture.state.clients) == 1

            second = await service.begin_authorization(
                server_id=SERVER_ID, owner_id=OWNER, endpoint=fixture.resource_url
            )
            assert fixture.state.counters["registration_requests"] == 1
            assert len(fixture.state.clients) == 1
            assert second.authorization_url.startswith(f"{fixture.issuer}/authorize?")

    asyncio.run(scenario())


def test_refresh_rotates_tokens_and_updates_stored_credential(tmp_path) -> None:
    async def scenario() -> None:
        database = _database(tmp_path)
        credentials = _credentials(database)
        async with run_fixture() as fixture:
            _seed_server(database, fixture.resource_url)
            service = _service(database, credentials)
            completed = await _complete(fixture, service)
            payload = completed["payload"]
            credential_ref = completed["result"].credential_ref
            _expire(credentials, credential_ref, payload)
            fixture.state.counters["refresh_requests"] = 0

            refreshed = await service.credential_payload(SERVER_ID)

            assert refreshed["access_token"] != payload["access_token"]
            assert refreshed["refresh_token"] != payload["refresh_token"]
            assert fixture.state.counters["refresh_requests"] == 1
            latest = fixture.state.token_requests[-1]
            assert latest["grant_type"] == "refresh_token"
            assert latest["has_refresh_token"] is True
            stored = credentials.load(credential_ref)
            assert stored["access_token"] == refreshed["access_token"]
            async with open_mcp_client(
                fixture.resource_url, refreshed["access_token"], mode="auto"
            ) as session:
                tools = await session.list_tools()
            assert [tool.name for tool in tools.tools] == ["ping"]

    asyncio.run(scenario())


def test_concurrent_credential_payload_refreshes_only_once(tmp_path) -> None:
    async def scenario() -> None:
        database = _database(tmp_path)
        credentials = _credentials(database)
        async with run_fixture() as fixture:
            _seed_server(database, fixture.resource_url)
            service = _service(database, credentials)
            completed = await _complete(fixture, service)
            _expire(credentials, completed["result"].credential_ref, completed["payload"])
            fixture.state.counters["refresh_requests"] = 0

            results = await asyncio.gather(
                *(service.credential_payload(SERVER_ID) for _ in range(3))
            )

            assert fixture.state.counters["refresh_requests"] == 1
            tokens = {result["access_token"] for result in results}
            assert len(tokens) == 1

    asyncio.run(scenario())


def test_complete_authorization_rejects_unknown_expired_and_replayed_state(tmp_path) -> None:
    async def scenario() -> None:
        database = _database(tmp_path)
        credentials = _credentials(database)
        async with run_fixture() as fixture:
            _seed_server(database, fixture.resource_url)
            service = _service(database, credentials)

            with pytest.raises(OAuthError) as unknown:
                await service.complete_authorization(state="unknown-" + "z" * 32, code="code")
            assert unknown.value.code == "oauth_state_invalid"

            state, code = await _authorize(fixture, service)
            with database.transaction() as executor:
                executor.execute(
                    "UPDATE mcp_oauth_transactions SET expires_at = ? WHERE state = ?",
                    ("2020-01-01T00:00:00.000000+00:00", state),
                )
            with pytest.raises(OAuthError) as expired:
                await service.complete_authorization(state=state, code=code)
            assert expired.value.code == "oauth_transaction_expired"

            fresh_state, fresh_code = await _authorize(fixture, service)
            await service.complete_authorization(state=fresh_state, code=fresh_code)
            with pytest.raises(OAuthError) as replayed:
                await service.complete_authorization(state=fresh_state, code=fresh_code)
            assert replayed.value.code == "oauth_state_invalid"

    asyncio.run(scenario())


def test_authorization_denied_and_missing_code_are_reported(tmp_path) -> None:
    async def scenario() -> None:
        database = _database(tmp_path)
        credentials = _credentials(database)
        async with run_fixture() as fixture:
            _seed_server(database, fixture.resource_url)
            service = _service(database, credentials)

            start = await service.begin_authorization(
                server_id=SERVER_ID, owner_id=OWNER, endpoint=fixture.resource_url
            )
            with pytest.raises(OAuthError) as denied:
                await service.complete_authorization(
                    state=start.state, code="", error="access_denied"
                )
            assert denied.value.code == "oauth_authorization_denied"

            second = await service.begin_authorization(
                server_id=SERVER_ID, owner_id=OWNER, endpoint=fixture.resource_url
            )
            with pytest.raises(OAuthError) as missing:
                await service.complete_authorization(state=second.state, code="")
            assert missing.value.code == "oauth_authorization_denied"

    asyncio.run(scenario())


def test_token_exchange_failure_is_sanitized_and_stores_no_credential(tmp_path) -> None:
    async def scenario() -> None:
        database = _database(tmp_path)
        credentials = _credentials(database)
        async with run_fixture() as fixture:
            _seed_server(database, fixture.resource_url)
            service = _service(database, credentials)
            state, code = await _authorize(fixture, service)
            fixture.state.token_error_status = 500

            with pytest.raises(OAuthError) as failure:
                await service.complete_authorization(state=state, code=code)

            assert failure.value.code == "oauth_token_exchange_failed"
            assert "500" in str(failure.value)
            with pytest.raises(CredentialError):
                credentials.load(oauth_credential_id(SERVER_ID))

            invalid_state, invalid_code = await _authorize(fixture, service)
            with pytest.raises(OAuthError) as invalid:
                await service.complete_authorization(state=invalid_state, code="wrong-code")
            assert invalid.value.code == "oauth_token_exchange_failed"

    asyncio.run(scenario())


def test_discovery_maps_metadata_failures(tmp_path) -> None:
    async def scenario() -> None:
        database = _database(tmp_path)
        credentials = _credentials(database)
        async with run_fixture() as fixture:
            _seed_server(database, fixture.resource_url)
            service = _service(database, credentials)

            with pytest.raises(OAuthError) as not_supported:
                await service.discover_authorization_server(
                    server_id=SERVER_ID,
                    endpoint=f"{fixture.issuer}/.well-known/oauth-protected-resource",
                )
            assert not_supported.value.code == "oauth_not_supported"

            with pytest.raises(OAuthError) as insecure_endpoint:
                await service.discover_authorization_server(
                    server_id=SERVER_ID, endpoint="ftp://example.com/mcp"
                )
            assert insecure_endpoint.value.code == "oauth_configuration_invalid"

            fixture.state.prm_status = 500
            with pytest.raises(OAuthError) as prm_failure:
                await service.discover_authorization_server(
                    server_id=SERVER_ID, endpoint=fixture.resource_url
                )
            assert prm_failure.value.code == "oauth_metadata_unavailable"

            fixture.state.prm_status = 200
            fixture.state.authorization_server_status = 500
            fixture.state.openid_configuration_status = 500
            with pytest.raises(OAuthError) as metadata_failure:
                await service.discover_authorization_server(
                    server_id=SERVER_ID, endpoint=fixture.resource_url
                )
            assert metadata_failure.value.code == "oauth_metadata_unavailable"

    asyncio.run(scenario())


def test_discovery_falls_back_to_openid_configuration(tmp_path) -> None:
    async def scenario() -> None:
        database = _database(tmp_path)
        credentials = _credentials(database)
        async with run_fixture() as fixture:
            _seed_server(database, fixture.resource_url)
            service = _service(database, credentials)
            fixture.state.authorization_server_status = 404

            server = await service.discover_authorization_server(
                server_id=SERVER_ID, endpoint=fixture.resource_url
            )

            assert server.client_id
            assert fixture.state.counters["registration_requests"] == 1

    asyncio.run(scenario())


def test_dynamic_registration_is_required(tmp_path) -> None:
    async def scenario() -> None:
        database = _database(tmp_path)
        credentials = _credentials(database)
        async with run_fixture(registration_enabled=False) as fixture:
            _seed_server(database, fixture.resource_url)
            service = _service(database, credentials)

            with pytest.raises(OAuthError) as failure:
                await service.discover_authorization_server(
                    server_id=SERVER_ID, endpoint=fixture.resource_url
                )

            assert failure.value.code == "oauth_registration_failed"

    asyncio.run(scenario())


def test_ssrf_prone_metadata_is_rejected(tmp_path) -> None:
    async def scenario() -> None:
        database = _database(tmp_path)
        credentials = _credentials(database)
        async with run_fixture() as fixture:
            _seed_server(database, fixture.resource_url)
            service = _service(database, credentials)

            fixture.state.resource_metadata_override = "http://169.254.169.254/latest/meta-data"
            with pytest.raises(OAuthError) as metadata_ssrf:
                await service.discover_authorization_server(
                    server_id=SERVER_ID, endpoint=fixture.resource_url
                )
            assert metadata_ssrf.value.code == "oauth_metadata_unavailable"

            fixture.state.resource_metadata_override = None
            fixture.state.authorization_servers_override = ("https://10.0.0.1",)
            with pytest.raises(OAuthError) as issuer_ssrf:
                await service.discover_authorization_server(
                    server_id=SERVER_ID, endpoint=fixture.resource_url
                )
            assert issuer_ssrf.value.code == "oauth_metadata_unavailable"

    asyncio.run(scenario())


def test_refresh_failures_require_reauthorization(tmp_path) -> None:
    async def scenario() -> None:
        database = _database(tmp_path)
        credentials = _credentials(database)
        async with run_fixture() as fixture:
            _seed_server(database, fixture.resource_url)
            service = _service(database, credentials)
            completed = await _complete(fixture, service)
            credential_ref = completed["result"].credential_ref

            _expire(credentials, credential_ref, completed["payload"])
            fixture.state.refresh_error_status = 503
            with pytest.raises(OAuthError) as forced:
                await service.refresh(SERVER_ID)
            assert forced.value.code == "oauth_refresh_failed"
            with pytest.raises(OAuthError) as wrapped:
                await service.credential_payload(SERVER_ID)
            assert wrapped.value.code == "oauth_reauth_required"

            fixture.state.refresh_error_status = None
            fixture.state.refresh_invalid_grant = True
            with pytest.raises(OAuthError) as invalid:
                await service.refresh(SERVER_ID)
            assert invalid.value.code == "oauth_reauth_required"
            with pytest.raises(OAuthError) as payload_invalid:
                await service.credential_payload(SERVER_ID)
            assert payload_invalid.value.code == "oauth_reauth_required"

    asyncio.run(scenario())


def test_credential_without_refresh_token_requires_reauthorization(tmp_path) -> None:
    async def scenario() -> None:
        database = _database(tmp_path)
        credentials = _credentials(database)
        async with run_fixture() as fixture:
            _seed_server(database, fixture.resource_url)
            service = _service(database, credentials)
            completed = await _complete(fixture, service)
            payload = dict(completed["payload"])
            payload.pop("refresh_token", None)
            _expire(credentials, completed["result"].credential_ref, payload)

            with pytest.raises(OAuthError) as failure:
                await service.credential_payload(SERVER_ID)
            assert failure.value.code == "oauth_reauth_required"

    asyncio.run(scenario())


def test_revoke_removes_only_the_local_credential(tmp_path) -> None:
    async def scenario() -> None:
        database = _database(tmp_path)
        credentials = _credentials(database)
        async with run_fixture() as fixture:
            _seed_server(database, fixture.resource_url)
            service = _service(database, credentials)
            await _complete(fixture, service)

            await service.revoke(SERVER_ID)

            with pytest.raises(OAuthError) as failure:
                await service.credential_payload(SERVER_ID)
            assert failure.value.code == "oauth_reauth_required"
            assert service.store.get_client(SERVER_ID) is not None

    asyncio.run(scenario())


def test_client_secret_post_mode_encrypts_secret_and_uses_it(tmp_path) -> None:
    async def scenario() -> None:
        database = _database(tmp_path)
        credentials = _credentials(database)
        async with run_fixture(auth_methods=("client_secret_post",)) as fixture:
            _seed_server(database, fixture.resource_url)
            service = _service(database, credentials)

            server = await service.discover_authorization_server(
                server_id=SERVER_ID, endpoint=fixture.resource_url
            )
            assert server.token_endpoint_auth_method == "client_secret_post"
            assert server.client_secret is not None
            assert server.client_secret.startswith("fixture-secret-")
            row = service.store.get_client(SERVER_ID)
            assert row is not None
            secret_payload = credentials.load(oauth_client_secret_ref(SERVER_ID))
            assert secret_payload["client_secret"] == server.client_secret

            completed = await _complete(fixture, service)
            first_request = fixture.state.token_requests[0]
            assert first_request["has_client_secret"] is True
            assert first_request["has_code_verifier"] is True
            _expire(credentials, completed["result"].credential_ref, completed["payload"])
            refreshed = await service.credential_payload(SERVER_ID)
            assert refreshed["access_token"] != completed["payload"]["access_token"]
            assert fixture.state.token_requests[-1]["has_client_secret"] is True

    asyncio.run(scenario())
