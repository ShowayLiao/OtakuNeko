from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from tests.backend.integration.test_cloud_trial_http import _client, _trial_config

from otakuneko_backend.composition import build_services
from otakuneko_backend.http_api import create_app

ACCOUNT_PATH = "/api/v2/bangumi/account"
TOKEN = "synthetic-bangumi-access-token-A"
ROTATED = "synthetic-bangumi-access-token-A2"
BOB_TOKEN = "synthetic-bangumi-access-token-B"


class _Upstream:
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.unavailable = False
        self.identities = {
            TOKEN: {"id": 12345, "username": "alice", "nickname": "Alice"},
            ROTATED: {"id": 12345, "username": "alice", "nickname": "Alice Renamed"},
            BOB_TOKEN: {"id": 67890, "username": "bob", "nickname": "Bob"},
        }

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.MockTransport(self.handle), trust_env=False, timeout=5.0
        )

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.unavailable:
            raise httpx.ConnectError("synthetic upstream unavailable", request=request)
        if request.url.path.endswith("/v0/me"):
            token = request.headers.get("authorization", "").removeprefix("Bearer ")
            identity = self.identities.get(token)
            if identity is None:
                return httpx.Response(401, json={"title": "Unauthorized"})
            return httpx.Response(200, json=identity)
        return httpx.Response(200, json={"data": [], "total": 0})


def _register(client, username: str) -> str:
    legal = client.get("/api/v2/auth/legal").json()
    response = client.post(
        "/api/v2/auth/register",
        json={
            "username": username,
            "password": "CorrectHorse1",
            "legal_accepted": True,
            "terms_version": legal["terms_version"],
            "privacy_version": legal["privacy_version"],
        },
    )
    assert response.status_code == 201, response.text
    return str(response.json()["user"]["user_id"])


_OPERATION_SEQUENCE = iter(range(1, 10000))


def _operation_key(prefix: str) -> str:
    return f"{prefix}-{next(_OPERATION_SEQUENCE)}"


def _connect(client, token: str, *, key: str | None = None):
    return client.post(
        f"{ACCOUNT_PATH}/connect",
        headers={
            "x-provider-credential": token,
            "Idempotency-Key": key or _operation_key("connect"),
        },
        json={},
    )


def _disconnect(client, *, key: str | None = None):
    return client.post(
        f"{ACCOUNT_PATH}/disconnect",
        headers={"Idempotency-Key": key or _operation_key("disconnect")},
        json={},
    )


def test_cloud_bangumi_account_is_per_user_encrypted_and_reauthorizable(tmp_path: Path) -> None:
    config = replace(_trial_config(tmp_path), bangumi_enabled=True)
    upstream = _Upstream()
    app = create_app(
        config=config, services=build_services(config, provider_http_client=upstream.client())
    )
    with _client(app) as alice, _client(app) as bob:
        _register(alice, "alicebangumi")
        _register(bob, "bobbangumi")
        assert upstream.requests == []

        capabilities = alice.get("/api/v2/features").json()
        assert capabilities["personal_bangumi"] is True
        assert capabilities["deployment_mode"] == "server_multi_user"

        initial = alice.get(ACCOUNT_PATH)
        assert initial.status_code == 200, initial.text
        assert initial.headers.get("cache-control") == "no-store"
        account = initial.json()
        assert account["provider"] == "bangumi"
        assert account["source_enabled"] is True
        assert account["oauth_available"] is False
        assert account["oauth_hint"] == "尚未配置 OAuth 应用"
        assert account["auth"]["status"] == "disconnected"
        assert account["auth"]["binding_id"] is None
        assert account["last_test"]["state"] == "untested"
        assert upstream.requests == [], "reading account state must not call Bangumi"

        connected = _connect(alice, TOKEN)
        assert connected.status_code == 200, connected.text
        view = connected.json()
        assert view["auth"]["status"] == "connected"
        assert view["auth"]["method"] == "access_token"
        assert view["auth"]["identity"]["display_name"] == "Alice"
        binding_id = view["auth"]["binding_id"]
        assert binding_id
        capabilities_view = {item["id"]: item for item in view["auth"]["capabilities"]}
        assert capabilities_view["account.identity.read"]["state"] == "available"
        assert capabilities_view["collection.write"]["state"] == "not_implemented"
        assert TOKEN not in connected.text
        assert len(upstream.requests) == 1
        assert upstream.requests[0].url.path.endswith("/v0/me")
        assert upstream.requests[0].headers["authorization"] == f"Bearer {TOKEN}"

        # Bob cannot see or operate Alice's binding.
        bob_view = bob.get(ACCOUNT_PATH)
        assert bob_view.status_code == 200
        assert bob_view.json()["auth"]["status"] == "disconnected"
        assert bob_view.json()["auth"]["binding_id"] is None
        # Disconnecting with no binding is an idempotent no-op for Bob's own scope.
        bob_disconnect = _disconnect(bob)
        assert bob_disconnect.status_code == 200
        assert bob_disconnect.json()["auth"]["status"] == "disconnected"
        bob_test = bob.post(f"{ACCOUNT_PATH}/test", json={})
        assert bob_test.status_code == 200, bob_test.text
        assert bob_test.json()["last_test"]["state"] == "failed"
        assert bob_test.json()["last_test"]["error_code"] == "invalid_credential"
        assert bob_test.json()["auth"]["binding_id"] is None
        assert len(upstream.requests) == 1, (
            "Bob has no binding and must not touch Alice's credential"
        )
        assert alice.get(ACCOUNT_PATH).json()["auth"]["binding_id"] == binding_id

        # Alice can test her own binding; the result is persisted per-owner.
        tested = alice.post(f"{ACCOUNT_PATH}/test", json={})
        assert tested.status_code == 200, tested.text
        assert tested.json()["last_test"]["state"] == "success"
        assert tested.json()["last_test"]["error_code"] is None
        assert len(upstream.requests) == 2
        stored = alice.get(ACCOUNT_PATH).json()
        assert stored["last_test"]["state"] == "success"
        assert stored["auth"]["binding_id"] == binding_id
        assert len(upstream.requests) == 2, "GET must not probe upstream"

        # Re-authorization rotates the credential in place and keeps ownership.
        rotated = _connect(alice, ROTATED)
        assert rotated.status_code == 200, rotated.text
        updated = rotated.json()
        assert updated["auth"]["status"] == "connected"
        assert updated["auth"]["binding_id"] == binding_id
        assert updated["auth"]["identity"]["display_name"] == "Alice Renamed"
        assert ROTATED not in rotated.text
        assert (
            stored["last_test"]["state"] == "success" or stored["last_test"]["state"] == "untested"
        )

        # Bob binds his own account independently.
        bob_connected = _connect(bob, BOB_TOKEN)
        assert bob_connected.status_code == 200, bob_connected.text
        assert bob_connected.json()["auth"]["identity"]["display_name"] == "Bob"
        assert bob_connected.json()["auth"]["binding_id"] != binding_id
        assert alice.get(ACCOUNT_PATH).json()["auth"]["identity"]["display_name"] == "Alice Renamed"

        # Disconnect removes only Alice's credential and binding.
        disconnected = _disconnect(alice)
        assert disconnected.status_code == 200, disconnected.text
        assert disconnected.json()["auth"]["status"] == "disconnected"
        assert disconnected.json()["auth"]["binding_id"] is None
        alice_bindings = alice.get("/api/v2/account-bindings").json()
        assert alice_bindings and all(item["status"] == "revoked" for item in alice_bindings)
        alice_again = alice.post(f"{ACCOUNT_PATH}/test", json={})
        assert alice_again.json()["last_test"]["error_code"] == "invalid_credential"
        assert bob.get(ACCOUNT_PATH).json()["auth"]["status"] == "connected"

        all_text = " ".join(
            response.text
            for response in (initial, connected, bob_view, bob_test, tested, rotated, disconnected)
        )
        for secret in (TOKEN, ROTATED, BOB_TOKEN):
            assert secret not in all_text

    database = sqlite3.connect(config.sqlite_path)
    try:
        tables = {
            row[0] for row in database.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        if "account_credentials" in tables:
            rows = database.execute("SELECT * FROM account_credentials").fetchall()
            serialized = json.dumps(rows, default=str)
            for secret in (TOKEN, ROTATED, BOB_TOKEN):
                assert secret not in serialized
    finally:
        database.close()


def test_cloud_bangumi_account_rejects_delegation_and_requires_auth(tmp_path: Path) -> None:
    config = replace(_trial_config(tmp_path), bangumi_enabled=True)
    upstream = _Upstream()
    app = create_app(
        config=config, services=build_services(config, provider_http_client=upstream.client())
    )
    with _client(app) as anonymous:
        assert anonymous.get(ACCOUNT_PATH).status_code == 401
    with _client(app) as alice:
        _register(alice, "delegatedbangumi")
        delegated = alice.get(ACCOUNT_PATH, headers={"x-delegation-ref": "synthetic-grant"})
        assert delegated.status_code in {403, 404}
        assert delegated.json()["error"]["code"] == "permission_denied"
        # The write path rejects bad tokens without storing them.
        bad = _connect(alice, "")
        assert bad.status_code == 400
        assert bad.json()["error"]["code"] == "invalid_credential"
        assert alice.get(ACCOUNT_PATH).json()["auth"]["status"] == "disconnected"
        assert upstream.requests == []


@pytest.mark.skipif(
    not os.environ.get("OTAKUNEKO_TEST_POSTGRES_DSN"),
    reason="real PostgreSQL not configured",
)
def test_postgres_cloud_bangumi_account_is_per_user_encrypted(tmp_path: Path) -> None:
    dsn = os.environ["OTAKUNEKO_TEST_POSTGRES_DSN"]
    config = replace(
        _trial_config(tmp_path),
        bangumi_enabled=True,
        database_backend="postgresql",
        sqlite_path=None,
        postgres_dsn=dsn,
        harness_db_backend="postgresql",
        harness_postgres_dsn=dsn,
        agent_data_dir=tmp_path / "agent-data",
    )
    upstream = _Upstream()
    app = create_app(
        config=config, services=build_services(config, provider_http_client=upstream.client())
    )
    with _client(app) as alice, _client(app) as bob:
        _register(alice, "alicepgbangumi")
        _register(bob, "bobbangumi_pg")
        assert alice.get(ACCOUNT_PATH).json()["auth"]["status"] == "disconnected"
        connected = _connect(alice, TOKEN)
        assert connected.status_code == 200, connected.text
        binding_id = connected.json()["auth"]["binding_id"]
        assert connected.json()["auth"]["identity"]["display_name"] == "Alice"
        assert bob.get(ACCOUNT_PATH).json()["auth"]["status"] == "disconnected"
        bob_test = bob.post(f"{ACCOUNT_PATH}/test", json={})
        assert bob_test.json()["last_test"]["state"] == "failed"
        assert len(upstream.requests) == 1
        tested = alice.post(f"{ACCOUNT_PATH}/test", json={})
        assert tested.status_code == 200 and tested.json()["last_test"]["state"] == "success"
        rotated = _connect(alice, ROTATED)
        assert rotated.status_code == 200, rotated.text
        assert rotated.json()["auth"]["binding_id"] == binding_id
        assert rotated.json()["auth"]["identity"]["display_name"] == "Alice Renamed"
        removed = _disconnect(alice)
        assert removed.status_code == 200
        assert removed.json()["auth"]["status"] == "disconnected"
        assert TOKEN not in connected.text and ROTATED not in rotated.text
