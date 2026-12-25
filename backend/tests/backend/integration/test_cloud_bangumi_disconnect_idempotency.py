"""R02: Bangumi disconnect/idempotency across state changes and concurrent requests."""

from __future__ import annotations

import asyncio
import os
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pytest
from tests.backend.integration.test_cloud_bangumi_account_http import (
    ACCOUNT_PATH,
    BOB_TOKEN,
    ROTATED,
    TOKEN,
    _client,
    _connect,
    _disconnect,
    _register,
)
from tests.backend.integration.test_cloud_trial_http import ORIGIN, PROXY_SECRET, _trial_config

from otakuneko_backend.composition import build_services
from otakuneko_backend.http_api import create_app


def _config(tmp_path: Path, backend: str):
    config = replace(_trial_config(tmp_path), bangumi_enabled=True)
    if backend == "sqlite":
        return config
    dsn = os.environ.get("OTAKUNEKO_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("OTAKUNEKO_TEST_POSTGRES_DSN is not configured")
    return replace(
        config,
        database_backend="postgresql",
        sqlite_path=None,
        postgres_dsn=dsn,
        harness_db_backend="postgresql",
        harness_postgres_dsn=dsn,
        agent_data_dir=tmp_path / "agent-data",
    )


def _username(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


class _GatedUpstream:
    """Synthetic Bangumi upstream with per-token async gates and call accounting."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.identities: dict[str, dict[str, Any] | None] = {
            TOKEN: {"id": 12345, "username": "alice", "nickname": "Alice"},
            ROTATED: {"id": 12345, "username": "alice", "nickname": "Alice Renamed"},
            BOB_TOKEN: {"id": 67890, "username": "bob", "nickname": "Bob"},
        }
        self.gates: dict[str, asyncio.Event] = {}
        self.entered: dict[str, asyncio.Event] = {}

    def gate(self, token: str) -> asyncio.Event:
        self.gates[token] = asyncio.Event()
        self.entered[token] = asyncio.Event()
        return self.gates[token]

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.MockTransport(self.handle),
            trust_env=False,
            timeout=5.0,
        )

    async def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        token = request.headers.get("authorization", "").removeprefix("Bearer ")
        entered = self.entered.get(token)
        if entered is not None:
            entered.set()
        gate = self.gates.get(token)
        if gate is not None:
            await gate.wait()
        if request.url.path.endswith("/v0/me"):
            identity = self.identities.get(token)
            if identity is None:
                return httpx.Response(401, json={"title": "Unauthorized"})
            return httpx.Response(200, json=identity)
        return httpx.Response(200, json={"data": [], "total": 0})


def _async_client(app: Any, cookie: str | None = None) -> httpx.AsyncClient:
    cookies = {"otakuneko_session": cookie} if cookie else None
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url=ORIGIN,
        headers={"Origin": ORIGIN, "X-Otakuneko-Proxy-Secret": PROXY_SECRET},
        cookies=cookies,
        trust_env=False,
        timeout=10.0,
    )


async def _async_connect(client: httpx.AsyncClient, token: str, key: str) -> httpx.Response:
    return await client.post(
        f"{ACCOUNT_PATH}/connect",
        headers={"x-provider-credential": token, "Idempotency-Key": key},
        json={},
    )


async def _async_disconnect(client: httpx.AsyncClient, key: str) -> httpx.Response:
    return await client.post(
        f"{ACCOUNT_PATH}/disconnect",
        headers={"Idempotency-Key": key},
        json={},
    )


@pytest.mark.parametrize("backend", ["sqlite", "postgresql"])
def test_empty_disconnect_key_cannot_revoke_a_later_binding(tmp_path: Path, backend: str) -> None:
    config = _config(tmp_path, backend)
    upstream = _GatedUpstream()
    services = build_services(config, provider_http_client=upstream.client())
    app = create_app(config=config, services=services)
    key = "synthetic-empty-disconnect-key"
    with _client(app) as alice:
        _register(alice, _username("empty_disconnect"))

        # No binding is current: the disconnect succeeds and enters the ledger.
        first = _disconnect(alice, key=key)
        assert first.status_code == 200, first.text
        assert first.json()["auth"]["status"] == "disconnected"
        assert _disconnect(alice, key=key).status_code == 200

        # A later explicit bind intent creates a healthy binding.
        connected = _connect(alice, TOKEN, key="synthetic-new-bind-intent")
        assert connected.status_code == 200, connected.text
        binding_id = connected.json()["auth"]["binding_id"]

        # A delayed retry of the earlier empty disconnect must not revoke it.
        delayed = _disconnect(alice, key=key)
        assert delayed.status_code == 200, delayed.text
        current = alice.get(ACCOUNT_PATH).json()
        assert current["auth"]["status"] == "connected"
        assert current["auth"]["binding_id"] == binding_id
        bindings = alice.get("/api/v2/account-bindings").json()
        assert len(bindings) == 1 and bindings[0]["status"] == "active"

        # A non-empty disconnect is also stable after disconnect and blocks key
        # reuse after reconnecting the same external account.
        revoke_key = "synthetic-revoke-old-binding-key"
        off = _disconnect(alice, key=revoke_key)
        assert off.status_code == 200 and off.json()["auth"]["status"] == "disconnected"
        replay = _disconnect(alice, key=revoke_key)
        assert replay.status_code == 200 and replay.json()["auth"]["status"] == "disconnected"
        rebound = _connect(alice, ROTATED, key="synthetic-rebind-new-intent")
        assert rebound.status_code == 200, rebound.text
        new_binding = rebound.json()["auth"]["binding_id"]
        assert rebound.json()["auth"]["identity"]["display_name"] == "Alice Renamed"
        stale = _disconnect(alice, key=revoke_key)
        assert stale.status_code == 409, stale.text
        assert stale.json()["error"]["code"] == "request_key_reused"
        still = alice.get(ACCOUNT_PATH).json()
        assert still["auth"]["status"] == "connected"
        assert still["auth"]["binding_id"] == new_binding
        assert len(upstream.requests) == 2


@pytest.mark.parametrize("backend", ["sqlite", "postgresql"])
def test_old_connection_probe_result_cannot_expire_a_reauthorized_binding(
    tmp_path: Path, backend: str
) -> None:
    config = _config(tmp_path, backend)
    upstream = _GatedUpstream()
    services = build_services(config, provider_http_client=upstream.client())
    app = create_app(config=config, services=services)

    async def scenario() -> None:
        async with _async_client(app) as alice:
            legal = (await alice.get("/api/v2/auth/legal")).json()
            registered = await alice.post(
                "/api/v2/auth/register",
                json={
                    "username": _username("stale_probe"),
                    "password": "CorrectHorse1",
                    "legal_accepted": True,
                    "terms_version": legal["terms_version"],
                    "privacy_version": legal["privacy_version"],
                },
            )
            assert registered.status_code == 201, registered.text
            connected = await _async_connect(alice, TOKEN, "initial-probe-binding")
            assert connected.status_code == 200, connected.text
            binding_id = connected.json()["auth"]["binding_id"]

            # Start a connection test with the old token, then reauthorize.
            old_probe_gate = upstream.gate(TOKEN)
            old_probe = asyncio.create_task(alice.post(f"{ACCOUNT_PATH}/test", json={}))
            await asyncio.wait_for(upstream.entered[TOKEN].wait(), timeout=2)
            reauth = await _async_connect(alice, ROTATED, "newer-reauth")
            assert reauth.status_code == 200, reauth.text
            assert reauth.json()["auth"]["status"] == "connected"
            assert reauth.json()["auth"]["binding_id"] == binding_id
            assert reauth.json()["auth"]["identity"]["display_name"] == "Alice Renamed"

            # The old probe now receives an obsolete unauthorized response.
            upstream.identities[TOKEN] = None
            old_probe_gate.set()
            probe_response = await asyncio.wait_for(old_probe, timeout=3)
            assert probe_response.status_code == 200, probe_response.text
            current = (await alice.get(ACCOUNT_PATH)).json()
            assert current["auth"]["status"] == "connected"
            assert current["auth"]["binding_id"] == binding_id
            assert current["auth"]["identity"]["display_name"] == "Alice Renamed"
            assert current["last_test"]["state"] == "untested"

            # A late success from a probe of a since-disconnected credential
            # must not be recorded either.
            newer_gate = upstream.gate(ROTATED)
            new_probe = asyncio.create_task(alice.post(f"{ACCOUNT_PATH}/test", json={}))
            await asyncio.wait_for(upstream.entered[ROTATED].wait(), timeout=2)
            off = await _async_disconnect(alice, "disconnect-during-probe")
            assert off.status_code == 200 and off.json()["auth"]["status"] == "disconnected"
            newer_gate.set()
            probe = await asyncio.wait_for(new_probe, timeout=3)
            assert probe.status_code == 200, probe.text
            after = (await alice.get(ACCOUNT_PATH)).json()
            assert after["auth"]["status"] == "disconnected"
            assert after["last_test"]["state"] == "untested"

    try:
        asyncio.run(scenario())
    finally:
        close = getattr(services.repositories.database, "close", None)
        if callable(close):
            close()


@pytest.mark.parametrize("backend", ["sqlite", "postgresql"])
def test_concurrent_tabs_connect_disconnect_and_empty_retry_are_serialized(
    tmp_path: Path, backend: str
) -> None:
    """Real concurrent HTTP on two tabs sharing one session cookie.

    With PostgreSQL this runs across real connections and pool transactions;
    with SQLite it proves the same observable contract on the local backend.
    """

    config = _config(tmp_path, backend)
    upstream = _GatedUpstream()
    services = build_services(config, provider_http_client=upstream.client())
    app = create_app(config=config, services=services)

    async def scenario() -> None:
        async with _async_client(app) as tab_one:
            legal = (await tab_one.get("/api/v2/auth/legal")).json()
            registered = await tab_one.post(
                "/api/v2/auth/register",
                json={
                    "username": _username("concurrent_tabs"),
                    "password": "CorrectHorse1",
                    "legal_accepted": True,
                    "terms_version": legal["terms_version"],
                    "privacy_version": legal["privacy_version"],
                },
            )
            assert registered.status_code == 201, registered.text
            session_cookie = tab_one.cookies.get("otakuneko_session")
            assert session_cookie
            async with _async_client(app, session_cookie) as tab_two:
                initial = await _async_connect(tab_one, TOKEN, "tab-initial-bind")
                assert initial.status_code == 200, initial.text
                old_binding = initial.json()["auth"]["binding_id"]
                assert len(upstream.requests) == 1

                # Tab one's reauthorization is still waiting on upstream; it
                # holds no database transaction or lock. Tab two disconnects
                # concurrently and completes immediately.
                reauth_gate = upstream.gate(ROTATED)
                reauth_task = asyncio.create_task(
                    _async_connect(tab_one, ROTATED, "tab-one-reauth")
                )
                await asyncio.wait_for(upstream.entered[ROTATED].wait(), timeout=2)
                off = await asyncio.wait_for(
                    _async_disconnect(tab_two, "tab-two-disconnect"), timeout=2
                )
                assert off.status_code == 200, off.text
                assert off.json()["auth"]["status"] == "disconnected"
                assert len(upstream.requests) == 2

                reauth_gate.set()
                reauth = await asyncio.wait_for(reauth_task, timeout=5)
                assert reauth.status_code == 200, reauth.text
                assert reauth.json()["auth"]["status"] == "connected"
                new_binding = reauth.json()["auth"]["binding_id"]
                assert new_binding != old_binding
                assert reauth.json()["auth"]["identity"]["display_name"] == "Alice Renamed"

                # Delayed old disconnect key must not revoke the newer binding.
                stale = await _async_disconnect(tab_one, "tab-two-disconnect")
                assert stale.status_code == 409, stale.text
                after_stale = (await tab_two.get(ACCOUNT_PATH)).json()
                assert after_stale["auth"]["status"] == "connected"
                assert after_stale["auth"]["binding_id"] == new_binding

                # Two tabs binding the same external account concurrently must
                # converge on one active binding rather than duplicate rows.
                tab_three = _async_client(app, session_cookie)
                async with tab_three:
                    first, second = await asyncio.gather(
                        _async_connect(tab_one, BOB_TOKEN, "same-account-tab-a"),
                        _async_connect(tab_three, BOB_TOKEN, "same-account-tab-b"),
                    )
                    assert first.status_code == 200, first.text
                    assert second.status_code == 200, second.text
                    assert first.json()["auth"]["binding_id"] == new_binding
                    assert second.json()["auth"]["binding_id"] == new_binding
                    assert first.json()["auth"]["identity"]["display_name"] == "Bob"
                    bindings = (await tab_two.get("/api/v2/account-bindings")).json()
                    active = [row for row in bindings if row["status"] == "active"]
                    assert len(active) == 1
                    assert active[0]["binding_id"] == new_binding

                # Concurrent disconnect intents with different keys converge on
                # disconnected; one revokes, the other records an empty no-op.
                left, right = await asyncio.gather(
                    _async_disconnect(tab_one, "tab-a-disconnect"),
                    _async_disconnect(tab_two, "tab-b-disconnect"),
                )
                assert left.status_code == 200, left.text
                assert right.status_code == 200, right.text
                assert left.json()["auth"]["status"] == "disconnected"
                assert right.json()["auth"]["status"] == "disconnected"

                # A fresh bind wins; retrying either old disconnect key (empty
                # no-op or revoked original) leaves it intact.
                rebind = await _async_connect(tab_two, TOKEN, "fresh-after-concurrent")
                assert rebind.status_code == 200, rebind.text
                assert rebind.json()["auth"]["status"] == "connected"
                final_binding = rebind.json()["auth"]["binding_id"]
                assert final_binding not in {old_binding, new_binding}
                for old_key in ("tab-a-disconnect", "tab-b-disconnect"):
                    retry = await _async_disconnect(tab_one, old_key)
                    assert retry.status_code in {200, 409}, retry.text
                    current = (await tab_two.get(ACCOUNT_PATH)).json()
                    assert current["auth"]["status"] == "connected"
                    assert current["auth"]["binding_id"] == final_binding

    try:
        asyncio.run(scenario())
    finally:
        close = getattr(services.repositories.database, "close", None)
        if callable(close):
            close()
