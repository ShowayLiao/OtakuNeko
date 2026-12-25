"""Acceptance tests for the Bangumi public/account source split.

Covers the contract requirements in
``docs/plans/2026-11-25-bangumi-public-account-source-split-contract.md`` §10:

* the anonymous public source never reads or sends account credentials, even when
  the account source is disconnected, expired or disabled;
* the account connector keeps per-request ``Authorization`` headers (no shared
  mutable header) and separate state;
* credential verification failures never destroy a stored credential, account
  connection test timeouts keep the credential, and disconnect only revokes the
  binding;
* OAuth availability is reported from configuration instead of a fake flow;
* the legacy ``source_settings`` row is renamed to ``bangumi.public`` idempotently;
* list/detail endpoints never probe upstream, while ``test_connection`` persists
  its result per owner.
"""

from __future__ import annotations

import asyncio
import shutil
import sqlite3
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
from tests.backend.integration.test_http_media import _client, _config

from otakuneko_backend.composition import build_services
from otakuneko_backend.http_api import create_app
from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_infrastructure.providers.bangumi.account_connector import (
    BangumiAccountConnector,
)
from otakuneko_infrastructure.providers.bangumi.lookup import BangumiLookup
from otakuneko_infrastructure.repository_sets import SqliteRepositorySet
from otakuneko_services.provider_contracts import ProviderSearchRequest

PROVIDERS_PATH = "/api/v2/catalog/providers"
BINDINGS_PATH = "/api/v2/account-bindings"
PUBLIC_ID = "bangumi.public"
ACCOUNT_ID = "bangumi.account"

IDENTITY_PAYLOAD = {
    "id": 12345,
    "username": "alice",
    "nickname": "Alice",
    "avatar": {"large": "https://lain.bgm.tv/pic/user/l/000/00/00/1.jpg"},
}


class _Upstream:
    """Mock Bangumi upstream that records every request it receives."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.valid_tokens = {"valid-token"}
        self.identities: dict[str, dict[str, Any]] = {}
        self.me_timeout = False

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.MockTransport(self.handle),
            trust_env=False,
            timeout=5.0,
        )

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path.endswith("/v0/me"):
            if self.me_timeout:
                raise httpx.TimeoutException("upstream timed out")
            token = request.headers.get("authorization", "").removeprefix("Bearer ")
            if token in self.valid_tokens or token in self.identities:
                return httpx.Response(200, json=self.identities.get(token, IDENTITY_PAYLOAD))
            return httpx.Response(401, json={"message": "unauthorized"})
        if path.endswith("/v0/search/subjects"):
            return httpx.Response(200, json={"data": [], "total": 0})
        if path.endswith("/calendar"):
            return httpx.Response(200, json=[{"weekday": {"id": 1, "en": "Mon"}, "items": []}])
        return httpx.Response(200, json={"data": [], "total": 0})

    def requests_to(self, suffix: str) -> list[httpx.Request]:
        return [request for request in self.requests if request.url.path.endswith(suffix)]


def _setup_owner(client: Any) -> None:
    response = client.post(
        "/api/v2/auth/setup",
        headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
        json={"display_name": "Source Split Owner"},
    )
    assert response.status_code == 201, response.text


def _view(client: Any, source_id: str) -> dict[str, Any]:
    response = client.get(f"{PROVIDERS_PATH}/{source_id}")
    assert response.status_code == 200, response.text
    return response.json()


def _authenticate(client: Any, token: str) -> httpx.Response:
    return client.post(
        f"{PROVIDERS_PATH}/{ACCOUNT_ID}/actions/authenticate",
        headers={"x-provider-credential": token},
        json={},
    )


def _bindings(client: Any) -> list[dict[str, Any]]:
    response = client.get(BINDINGS_PATH)
    assert response.status_code == 200, response.text
    return response.json()


def _count_rows(database_path: Path, table: str) -> int:
    with sqlite3.connect(database_path) as connection:
        return int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])


def _owner_row(database_path: Path) -> tuple[str, str]:
    with sqlite3.connect(database_path) as connection:
        row = connection.execute("SELECT tenant_id,user_id FROM users").fetchone()
    assert row is not None
    return str(row[0]), str(row[1])


def _service_context(services: Any, user_id: str, tenant_id: str) -> Any:
    # Service-level checks re-read the auth session row, so a real persisted
    # session is required; the suite's helper context only carries a synthetic ref.
    token = services.identity._issue_session(user_id, "local_login")
    context = services.identity.context_from_session(token)
    assert context.tenant_id == tenant_id
    return context


def test_public_lookup_works_without_any_account_and_never_sends_credentials(
    tmp_path: Path,
) -> None:
    config = replace(_config(tmp_path / "public.sqlite3"), bangumi_enabled=True)
    upstream = _Upstream()
    services = build_services(config, provider_http_client=upstream.client())
    app = create_app(config=config, services=services)

    with _client(app) as client:
        _setup_owner(client)
        assert _bindings(client) == []

        response = client.get(
            "/api/v2/bangumi/search",
            params={"query": "Cowboy Bebop", "source_id": PUBLIC_ID, "limit": 5},
        )
        assert response.status_code == 200, response.text
        assert response.json()["source_id"] == PUBLIC_ID
        assert response.json()["status"] == "ok"

        probes = upstream.requests_to("/v0/search/subjects")
        assert probes, "the public source must perform a real anonymous lookup"
        assert all("authorization" not in request.headers for request in probes)


def test_bangumi_business_api_returns_external_candidate_and_detail(tmp_path: Path) -> None:
    config = replace(_config(tmp_path / "bangumi-business.sqlite3"), bangumi_enabled=True)
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/v0/search/subjects":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": 123,
                            "name": "Synthetic Bangumi Work",
                            "name_cn": "合成作品",
                            "type": 2,
                            "date": "2024-01-01",
                            "score": 8.4,
                            "images": {
                                "large": "https://img.test/123.jpg",
                                "grid": "https://img.test/123-grid.jpg",
                            },
                        }
                    ],
                    "total": 1,
                },
            )
        return httpx.Response(
            200,
            json={
                "id": 123,
                "name": "Synthetic Bangumi Work",
                "name_cn": "合成作品",
                "type": 2,
                "summary": "Synthetic public summary",
                "rating": {"score": 8.4, "total": 120},
            },
        )

    provider_client = httpx.AsyncClient(transport=httpx.MockTransport(handle), trust_env=False)
    services = build_services(config, provider_http_client=provider_client)
    app = create_app(config=config, services=services)
    try:
        with _client(app) as client:
            _setup_owner(client)
            states = client.get("/api/v2/bangumi/sources")
            assert states.status_code == 200, states.text
            public_state = next(item for item in states.json() if item["source_id"] == PUBLIC_ID)
            assert public_state["registered"] is True
            assert public_state["enabled"] is True
            assert public_state["available"] is True

            public_provider = _view(client, PUBLIC_ID)
            archive_provider = _view(client, "bangumi.archive")
            assert public_provider["provider_name"] == "Bangumi"
            assert public_provider["source_name"] == "公开 API"
            assert archive_provider["provider_name"] == "Bangumi"
            assert archive_provider["source_name"] == "Archive"

            search = client.get(
                "/api/v2/bangumi/search",
                params={"query": "Synthetic", "source_id": PUBLIC_ID},
            )
            assert search.status_code == 200, search.text
            candidate = search.json()["items"][0]
            assert candidate["provider_id"] == "bangumi"
            assert candidate["external_id"] == "123"
            assert candidate["source_id"] == PUBLIC_ID
            assert candidate["cover_url"] == "https://img.test/123.jpg"

            detail = client.get("/api/v2/bangumi/subjects/123", params={"source_id": PUBLIC_ID})
            assert detail.status_code == 200, detail.text
            assert detail.json()["external_id"] == "123"
            assert detail.json()["title"] == "Synthetic Bangumi Work"
            assert detail.json()["fields"]["summary"] == "Synthetic public summary"
        assert requests
        assert all("authorization" not in request.headers for request in requests)
        assert all("cookie" not in request.headers for request in requests)
    finally:
        asyncio.run(provider_client.aclose())
        asyncio.run(services.archive_datasets.aclose())


def test_account_connector_keeps_authorization_per_request() -> None:
    upstream = _Upstream()
    connector = BangumiAccountConnector(
        base_url="https://api.bgm.tv",
        user_agent="OtakuNeko-test",
        http_client=upstream.client(),
    )

    async def verify_both() -> list[Any]:
        return await asyncio.gather(
            connector.verify_credential("valid-token"),
            connector.verify_credential("other-token"),
            return_exceptions=True,
        )

    # The second token is rejected, but the first must still be checked with its own
    # Authorization header: no shared mutable header may leak between requests.
    results = asyncio.run(verify_both())
    assert results[0] == "12345"
    assert isinstance(results[1], Exception)

    headers = [request.headers.get("authorization") for request in upstream.requests]
    assert sorted(headers) == ["Bearer other-token", "Bearer valid-token"]


def test_public_test_connection_persists_and_detail_never_probes(tmp_path: Path) -> None:
    config = replace(_config(tmp_path / "probe.sqlite3"), bangumi_enabled=True)
    upstream = _Upstream()
    services = build_services(config, provider_http_client=upstream.client())
    app = create_app(config=config, services=services)

    with _client(app) as client:
        _setup_owner(client)
        before = len(upstream.requests)

        detail = _view(client, PUBLIC_ID)
        assert detail["last_test"] == {
            "state": "untested",
            "ok": None,
            "error_code": None,
            "message": None,
            "checked_at": None,
        }
        listed = client.get(PROVIDERS_PATH)
        assert listed.status_code == 200
        assert len(upstream.requests) == before, "list/detail must not trigger probes"

        response = client.post(f"{PROVIDERS_PATH}/{PUBLIC_ID}/actions/test_connection", json={})
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["ok"] is True
        assert payload["state"] == "success"
        assert payload["error_code"] is None
        assert payload["message"] is None
        assert payload["checked_at"]
        assert len(upstream.requests_to("/calendar")) == 1
        assert upstream.requests_to("/v0/search/subjects") == []

        probed = len(upstream.requests)
        persisted = _view(client, PUBLIC_ID)["last_test"]
        assert persisted["state"] == "success"
        assert persisted["ok"] is True
        assert persisted["checked_at"] == payload["checked_at"]
        assert len(upstream.requests) == probed, "detail must read the persisted record"


def test_authenticate_connects_account_and_disconnect_revokes_only_the_binding(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "account.sqlite3"
    config = replace(_config(database_path), bangumi_enabled=True)
    upstream = _Upstream()
    services = build_services(config, provider_http_client=upstream.client())
    app = create_app(config=config, services=services)

    with _client(app) as client:
        _setup_owner(client)

        disconnected = _view(client, ACCOUNT_ID)
        assert disconnected["auth"]["status"] == "disconnected"
        assert disconnected["auth"]["oauth_available"] is False
        assert disconnected["auth"]["oauth_hint"] == "尚未配置 OAuth 应用"
        assert disconnected["auth"]["binding_id"] is None

        response = _authenticate(client, "valid-token")
        assert response.status_code == 200, response.text
        connected = response.json()
        assert connected["id"] == ACCOUNT_ID
        assert connected["auth"]["status"] == "connected"
        assert connected["auth"]["method"] == "access_token"
        assert connected["auth"]["credential_status"] == "valid"
        assert connected["auth"]["identity"] == {
            "display_name": "Alice",
            "username": "alice",
            "avatar_url": "https://lain.bgm.tv/pic/user/l/000/00/00/1.jpg",
            "external_account_id": "12345",
        }
        binding_id = connected["auth"]["binding_id"]
        assert binding_id

        bindings = _bindings(client)
        assert [binding["binding_id"] for binding in bindings] == [binding_id]
        assert bindings[0]["status"] == "active"

        # A re-authentication keeps the same binding id (in-place update).
        again = _authenticate(client, "valid-token")
        assert again.status_code == 200, again.text
        assert again.json()["auth"]["binding_id"] == binding_id
        assert len(_bindings(client)) == 1

        local_users = _count_rows(database_path, "users")
        before_rows = {
            table: _count_rows(database_path, table)
            for table in ("users", "user_profiles", "media")
            if _table_exists(database_path, table)
        }

        response = client.post(f"{PROVIDERS_PATH}/{ACCOUNT_ID}/actions/disconnect", json={})
        assert response.status_code == 200, response.text
        after = response.json()
        assert after["id"] == ACCOUNT_ID
        assert after["auth"]["status"] == "disconnected"
        assert after["auth"]["binding_id"] is None
        assert after["auth"]["credential_status"] == "missing"
        bindings = _bindings(client)
        assert [binding["status"] for binding in bindings] == ["revoked"]
        assert _count_rows(database_path, "account_credentials") == 0

        for table, count in before_rows.items():
            assert _count_rows(database_path, table) == count
        assert _count_rows(database_path, "users") == local_users


def test_invalid_credential_writes_nothing(tmp_path: Path) -> None:
    database_path = tmp_path / "invalid.sqlite3"
    config = replace(_config(database_path), bangumi_enabled=True)
    upstream = _Upstream()
    services = build_services(config, provider_http_client=upstream.client())
    app = create_app(config=config, services=services)

    with _client(app) as client:
        _setup_owner(client)

        response = _authenticate(client, "bad-token")
        assert response.status_code == 400, response.text
        error = response.json()["error"]
        assert error["code"] == "invalid_credential"

        assert _bindings(client) == []
        assert _count_rows(database_path, "account_bindings") == 0
        assert _count_rows(database_path, "account_credentials") == 0
        assert _view(client, ACCOUNT_ID)["auth"]["status"] == "disconnected"


def test_account_test_connection_timeout_keeps_the_stored_credential(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "timeout.sqlite3"
    config = replace(_config(database_path), bangumi_enabled=True)
    upstream = _Upstream()
    services = build_services(config, provider_http_client=upstream.client())
    app = create_app(config=config, services=services)

    with _client(app) as client:
        _setup_owner(client)
        assert _authenticate(client, "valid-token").status_code == 200

        upstream.me_timeout = True
        response = client.post(f"{PROVIDERS_PATH}/{ACCOUNT_ID}/actions/test_connection", json={})
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["ok"] is False
        assert payload["state"] == "failed"
        assert payload["error_code"] == "timeout"

        # A timeout is a connectivity problem, not a credential problem: the stored
        # credential must survive and the binding must stay active.
        assert _count_rows(database_path, "account_credentials") == 1
        binding = _bindings(client)[0]
        assert binding["status"] == "active"
        assert binding["authorization_status"] == "authorized"

        upstream.me_timeout = False
        recovered = client.post(f"{PROVIDERS_PATH}/{ACCOUNT_ID}/actions/test_connection", json={})
        assert recovered.status_code == 200, recovered.text
        assert recovered.json()["state"] == "success"
        assert _view(client, ACCOUNT_ID)["auth"]["status"] == "connected"


def test_authenticate_upstream_timeout_maps_to_504_and_keeps_existing_credential(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "authenticate-timeout.sqlite3"
    config = replace(_config(database_path), bangumi_enabled=True)
    upstream = _Upstream()
    services = build_services(config, provider_http_client=upstream.client())
    app = create_app(config=config, services=services)

    with _client(app) as client:
        _setup_owner(client)
        assert _authenticate(client, "valid-token").status_code == 200
        binding_id = _view(client, ACCOUNT_ID)["auth"]["binding_id"]

        # Contract §6: a timeout is reported as 504, not a generic 400, and the
        # previously persisted credential must survive the failed attempt.
        tenant_id, owner_id = _owner_row(database_path)
        upstream.me_timeout = True
        response = _authenticate(client, "another-token")
        assert response.status_code == 504, response.text
        assert response.json()["error"]["code"] == "provider_timeout"

        account = _view(client, ACCOUNT_ID)
        assert account["auth"]["status"] == "connected"
        assert account["auth"]["binding_id"] == binding_id
        assert _count_rows(database_path, "account_credentials") == 1
        context = _service_context(services, owner_id, tenant_id)
        assert (
            asyncio.run(services.account_sync.access_token_for(context, provider="bangumi"))
            == "valid-token"
        )


def test_unauthorized_credentials_mark_the_binding_as_reauth_required(
    tmp_path: Path,
) -> None:
    config = replace(_config(tmp_path / "reauth.sqlite3"), bangumi_enabled=True)
    upstream = _Upstream()
    services = build_services(config, provider_http_client=upstream.client())
    app = create_app(config=config, services=services)

    with _client(app) as client:
        _setup_owner(client)
        assert _authenticate(client, "valid-token").status_code == 200

        # The upstream starts rejecting the stored token: the connection test must
        # record the failure and move the binding to reauth_required while keeping
        # the (now unusable) credential row so a re-authentication can replace it.
        upstream.valid_tokens = set()
        response = client.post(f"{PROVIDERS_PATH}/{ACCOUNT_ID}/actions/test_connection", json={})
        assert response.status_code == 200, response.text
        assert response.json()["error_code"] == "invalid_credential"

        binding = _bindings(client)[0]
        assert binding["status"] == "expired"
        assert binding["authorization_status"] == "reauth_required"
        assert _view(client, ACCOUNT_ID)["auth"]["status"] == "expired"


def test_authorize_returns_409_when_oauth_is_not_configured(tmp_path: Path) -> None:
    config = replace(_config(tmp_path / "oauth.sqlite3"), bangumi_enabled=True)
    services = build_services(config)
    app = create_app(config=config, services=services)

    with _client(app) as client:
        _setup_owner(client)
        response = client.post(f"{PROVIDERS_PATH}/{ACCOUNT_ID}/actions/authorize", json={})
        assert response.status_code == 409, response.text
        error = response.json()["error"]
        assert error["code"] == "action_unavailable"
        assert error["message"] == "尚未配置 OAuth 应用"


def test_account_source_works_while_public_source_is_disabled(tmp_path: Path) -> None:
    config = replace(_config(tmp_path / "account-only.sqlite3"), bangumi_enabled=False)
    upstream = _Upstream()
    services = build_services(config, provider_http_client=upstream.client())
    app = create_app(config=config, services=services)

    with _client(app) as client:
        _setup_owner(client)
        public = _view(client, PUBLIC_ID)
        account = _view(client, ACCOUNT_ID)
        assert public["enabled"] is False
        assert account["enabled"] is True

        response = _authenticate(client, "valid-token")
        assert response.status_code == 200, response.text
        assert response.json()["auth"]["status"] == "connected"
        assert _view(client, ACCOUNT_ID)["auth"]["status"] == "connected"

        search = client.get(
            "/api/v2/bangumi/search",
            params={"query": "Cowboy Bebop", "source_id": PUBLIC_ID, "limit": 5},
        )
        assert search.status_code == 200
        assert search.json()["source_id"] == PUBLIC_ID
        assert search.json()["status"] == "disabled"


def test_public_lookup_ignores_a_disconnected_or_expired_account(tmp_path: Path) -> None:
    config = replace(_config(tmp_path / "mixed.sqlite3"), bangumi_enabled=True)
    upstream = _Upstream()
    services = build_services(config, provider_http_client=upstream.client())
    app = create_app(config=config, services=services)

    with _client(app) as client:
        _setup_owner(client)
        assert _authenticate(client, "valid-token").status_code == 200
        upstream.valid_tokens = set()
        client.post(f"{PROVIDERS_PATH}/{ACCOUNT_ID}/actions/test_connection", json={})
        assert _view(client, ACCOUNT_ID)["auth"]["status"] == "expired"

        probes_before = len(upstream.requests_to("/v0/search/subjects"))
        response = client.get(
            "/api/v2/bangumi/search",
            params={"query": "Cowboy Bebop", "source_id": PUBLIC_ID, "limit": 5},
        )
        assert response.status_code == 200, response.text
        assert response.json()["source_id"] == PUBLIC_ID
        assert response.json()["status"] == "ok"
        probes = upstream.requests_to("/v0/search/subjects")[probes_before:]
        assert probes
        assert all("authorization" not in request.headers for request in probes)


def test_public_lookup_does_not_touch_account_state(tmp_path: Path) -> None:
    upstream = _Upstream()
    lookup = BangumiLookup(
        base_url="https://api.bgm.tv",
        user_agent="OtakuNeko-test",
        http_client=upstream.client(),
    )

    async def search() -> None:
        await lookup.search(
            ProviderSearchRequest(
                query="", media_types=frozenset(), entity_kinds=frozenset(), limit=1
            )
        )

    asyncio.run(search())
    assert len(upstream.requests) == 1
    request = upstream.requests[0]
    assert "authorization" not in request.headers
    assert "cookie" not in request.headers


def test_legacy_source_settings_row_is_renamed_by_the_migration(tmp_path: Path) -> None:
    database_path = tmp_path / "migrate.sqlite3"
    _migrate_up_to_0016(database_path)
    _insert_source_settings(database_path, "bangumi.api", enabled=0, revision=4)
    _insert_source_settings(database_path, "bangumi.archive", enabled=1, revision=2)

    _run_full_migration(database_path)

    rows = _source_settings_rows(database_path)
    assert rows["bangumi.api"] is None
    assert rows["bangumi.public"] == {"enabled": 0, "revision": 4}
    assert rows["bangumi.archive"] == {"enabled": 1, "revision": 2}

    # Re-running the migration is a no-op and keeps the renamed row intact.
    _run_full_migration(database_path)
    assert _source_settings_rows(database_path) == rows


def test_legacy_row_is_deleted_when_the_public_row_already_exists(tmp_path: Path) -> None:
    database_path = tmp_path / "both.sqlite3"
    _migrate_up_to_0016(database_path)
    _insert_source_settings(database_path, "bangumi.public", enabled=1, revision=7)
    _insert_source_settings(database_path, "bangumi.api", enabled=0, revision=1)

    _run_full_migration(database_path)

    rows = _source_settings_rows(database_path)
    assert rows["bangumi.api"] is None
    assert rows["bangumi.public"] == {"enabled": 1, "revision": 7}


def test_restart_restores_the_connection_from_persisted_state(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "restart.sqlite3"
    config = replace(_config(database_path), bangumi_enabled=True)
    upstream = _Upstream()
    services = build_services(config, provider_http_client=upstream.client())
    app = create_app(config=config, services=services)

    with _client(app) as client:
        _setup_owner(client)
        assert _authenticate(client, "valid-token").status_code == 200
        binding_id = _view(client, ACCOUNT_ID)["auth"]["binding_id"]

    tenant_id, owner_id = _owner_row(database_path)
    before = len(upstream.requests)

    # A fresh process rebuilds every service from the same database and key
    # material: the connection must be restored without asking upstream again,
    # because identity is persisted on the binding at authentication time.
    restarted = build_services(config, provider_http_client=upstream.client())
    context = _service_context(restarted, owner_id, tenant_id)
    binding = asyncio.run(restarted.account_sync.current_account(context, provider="bangumi"))
    assert binding is not None
    assert binding.binding_id == binding_id
    assert dict(binding.profile or {}) == {
        "display_name": "Alice",
        "username": "alice",
        "avatar_url": "https://lain.bgm.tv/pic/user/l/000/00/00/1.jpg",
        "external_account_id": "12345",
    }
    assert (
        asyncio.run(restarted.account_sync.access_token_for(context, provider="bangumi"))
        == "valid-token"
    )
    assert len(upstream.requests) == before


def test_account_state_and_credentials_are_owner_scoped(tmp_path: Path) -> None:
    database_path = tmp_path / "owners.sqlite3"
    config = replace(_config(database_path), bangumi_enabled=True)
    upstream = _Upstream()
    upstream.identities["second-token"] = {
        "id": 67890,
        "username": "bob",
        "nickname": "Bob",
        "avatar": None,
    }
    services = build_services(config, provider_http_client=upstream.client())
    app = create_app(config=config, services=services)

    with _client(app) as client:
        _setup_owner(client)
        assert _authenticate(client, "valid-token").status_code == 200

    tenant_id, owner_id = _owner_row(database_path)
    other_owner = "22222222-2222-4222-8222-222222222222"
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            "INSERT INTO users(user_id,tenant_id,display_name,status,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?)",
            (
                other_owner,
                tenant_id,
                "Other Owner",
                "active",
                "2026-01-01T00:00:00+00:00",
                "2026-01-01T00:00:00+00:00",
            ),
        )
        connection.commit()

    owner_context = _service_context(services, owner_id, tenant_id)
    other_context = _service_context(services, other_owner, tenant_id)
    other_binding = asyncio.run(
        services.account_sync.connect_account(
            other_context,
            provider="bangumi",
            request_key="other-owner-connect",
            access_token="second-token",
        )
    )
    assert other_binding.external_account_id == "67890"

    assert (
        asyncio.run(services.account_sync.access_token_for(owner_context, provider="bangumi"))
        == "valid-token"
    )
    assert (
        asyncio.run(services.account_sync.access_token_for(other_context, provider="bangumi"))
        == "second-token"
    )

    owner_view = services.provider_manager.get_provider(ACCOUNT_ID, owner=(tenant_id, owner_id))
    other_view = services.provider_manager.get_provider(ACCOUNT_ID, owner=(tenant_id, other_owner))
    assert owner_view["auth"]["identity"]["username"] == "alice"
    assert other_view["auth"]["identity"]["username"] == "bob"
    assert owner_view["auth"]["binding_id"] != other_view["auth"]["binding_id"]


def test_collection_write_is_reported_not_implemented_and_rejected(
    tmp_path: Path,
) -> None:
    config = replace(_config(tmp_path / "write.sqlite3"), bangumi_enabled=True)
    upstream = _Upstream()
    services = build_services(config, provider_http_client=upstream.client())
    app = create_app(config=config, services=services)

    with _client(app) as client:
        _setup_owner(client)
        account = _view(client, ACCOUNT_ID)
        capabilities = {
            capability["id"]: capability for capability in account["auth"]["capabilities"]
        }
        # No remote collection write is implemented: the capability must be
        # reported honestly instead of advertised as available.
        assert capabilities["collection.write"]["state"] == "not_implemented"
        assert capabilities["collection.write"]["note"] == "尚未实现"
        assert capabilities["collection.read"]["state"] == ("pending_authorization")

        response = client.post(f"{PROVIDERS_PATH}/{ACCOUNT_ID}/actions/collection.write", json={})
        assert response.status_code == 409, response.text
        assert response.json()["error"]["code"] == "action_unavailable"
        assert upstream.requests == [], "a rejected write must not reach upstream"


# ---------------------------------------------------------------------------
# Migration helpers
# ---------------------------------------------------------------------------


def _sqlite_migrations_root() -> Path:
    return Path(__file__).resolve().parents[3] / "migrations" / "sqlite"


def _migrate_up_to_0016(database_path: Path) -> None:
    legacy_root = database_path.parent / "migrations-up-to-0016"
    legacy_root.mkdir()
    for migration in _sqlite_migrations_root().glob("[0-9][0-9][0-9][0-9]_*.sql"):
        if int(migration.name[:4]) > 16:
            continue
        shutil.copy(migration, legacy_root / migration.name)
    repositories = SqliteRepositorySet(SqliteDatabase(database_path))
    repositories._migration_root = legacy_root  # type: ignore[attr-defined]
    repositories.migrate()


def _run_full_migration(database_path: Path) -> None:
    repositories = SqliteRepositorySet(SqliteDatabase(database_path))
    repositories.migrate()


def _insert_source_settings(
    database_path: Path,
    source_id: str,
    *,
    enabled: int,
    revision: int,
) -> None:
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            "INSERT INTO source_settings(source_id,enabled,configuration,revision,updated_at) "
            "VALUES(?,?,?,?,?)",
            (source_id, enabled, "{}", revision, "2026-01-01T00:00:00+00:00"),
        )
        connection.commit()


def _source_settings_rows(database_path: Path) -> dict[str, dict[str, int] | None]:
    with sqlite3.connect(database_path) as connection:
        rows = connection.execute(
            "SELECT source_id,enabled,revision FROM source_settings"
        ).fetchall()
    result: dict[str, dict[str, int] | None] = {
        source_id: {"enabled": int(enabled), "revision": int(revision)}
        for source_id, enabled, revision in rows
    }
    result.setdefault("bangumi.api", None)
    return result


def _legacy_row(database_path: Path) -> dict[str, int] | None:
    with sqlite3.connect(database_path) as connection:
        row = connection.execute(
            "SELECT enabled,revision FROM source_settings WHERE source_id='bangumi.api'"
        ).fetchone()
    if row is None:
        return None
    return {"enabled": int(row[0]), "revision": int(row[1])}


def _table_exists(database_path: Path, table: str) -> bool:
    with sqlite3.connect(database_path) as connection:
        row = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
    return row is not None
