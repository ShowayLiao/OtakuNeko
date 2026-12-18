"""P6.1/P2 acceptance: source enablement is dynamic, persisted and shared.

The deployment owns one business runtime. Disabling a source takes effect for the
next query without a restart, survives a restart of the business process and never
removes already persisted media or library data.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path

import httpx
from tests.backend.integration.test_http_media import _client, _config

from otakuneko_backend.composition import build_services
from otakuneko_backend.http_api import create_app

PROVIDERS_PATH = "/api/v2/catalog/providers"


class _Recorder:
    """Records online provider calls so a disabled source can be proven silent."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []

    def exchange(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(200, json={"data": [], "total": 0})

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.MockTransport(self.exchange),
            trust_env=False,
            timeout=5.0,
        )


def _setup_owner(client) -> None:
    response = client.post(
        "/api/v2/auth/setup",
        headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
        json={"display_name": "Switch Owner"},
    )
    assert response.status_code == 201, response.text


def _views(client) -> dict[str, dict[str, object]]:
    response = client.get(PROVIDERS_PATH)
    assert response.status_code == 200, response.text
    return {item["id"]: item for item in response.json()["items"]}


def _search(client, query: str, source_id: str = "bangumi.public") -> dict[str, object]:
    response = client.get(
        "/api/v2/bangumi/search",
        params={"query": query, "source_id": source_id, "limit": 5},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _action(client, source_id: str, action: str, **body: object) -> dict[str, object]:
    revision = _views(client)[source_id]["revision"]
    response = client.post(
        f"{PROVIDERS_PATH}/{source_id}/actions/{action}",
        json={"expected_revision": revision, **body},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_disabling_a_source_takes_effect_without_restart_and_survives_reload(
    tmp_path: Path,
) -> None:
    config = replace(_config(tmp_path / "switch.sqlite3"), bangumi_enabled=True)
    online = _Recorder()
    provider_client = online.client()
    services = build_services(config, provider_http_client=provider_client)
    app = create_app(config=config, services=services)
    try:
        with _client(app) as client:
            _setup_owner(client)
            views = _views(client)
            assert {"bangumi.public", "bangumi.archive"} <= set(views), views.keys()
            assert views["bangumi.public"]["enabled"] is True
            assert views["bangumi.archive"]["enabled"] is True

            first = _search(client, "Switch Check")
            assert first["status"] == "ok"
            assert online.requests, "the enabled online source must be queried"

            _action(client, "bangumi.public", "disable")
            assert _views(client)["bangumi.public"]["enabled"] is False
            assert _views(client)["bangumi.public"]["availability"] == "disabled"

            calls_before = len(online.requests)
            second = _search(client, "Switch Check")
            assert len(online.requests) == calls_before, "disabled source must stay silent"
            assert second["status"] == "disabled"
            # Disabling the online source must not drop the independent Archive source.
            assert _views(client)["bangumi.archive"]["enabled"] is True
            archive = _search(client, "Switch Check", "bangumi.archive")
            assert archive["source_id"] == "bangumi.archive"
            assert archive["status"] == "not_ready"

            _action(client, "bangumi.archive", "disable")
            third = _search(client, "Switch Check", "bangumi.archive")
            assert third["status"] == "disabled"

        # A restart rebuilds the registry from persisted settings (P2.4/P2.5).
        restarted_online = _Recorder()
        restarted_provider_client = restarted_online.client()
        restarted_services = build_services(config, provider_http_client=restarted_provider_client)
        restarted_app = create_app(config=config, services=restarted_services)
        try:
            with _client(restarted_app) as client:
                session = client.post("/api/v2/auth/sessions/local")
                assert session.status_code == 200, session.text
                views = _views(client)
                assert views["bangumi.public"]["enabled"] is False
                assert views["bangumi.archive"]["enabled"] is False

                silent = _search(client, "Switch Check")
                assert restarted_online.requests == []
                assert silent["status"] == "disabled"

                _action(client, "bangumi.public", "enable")
                assert _views(client)["bangumi.public"]["enabled"] is True
                resumed = _search(client, "Switch Check")
                assert resumed["status"] == "ok"
                assert restarted_online.requests
        finally:
            asyncio.run(restarted_provider_client.aclose())
            asyncio.run(restarted_services.archive_datasets.aclose())
    finally:
        asyncio.run(provider_client.aclose())
        asyncio.run(services.archive_datasets.aclose())


def test_source_update_requires_the_current_revision(tmp_path: Path) -> None:
    config = replace(_config(tmp_path / "switch-conflict.sqlite3"), bangumi_enabled=True)
    app = create_app(config=config)
    with _client(app) as client:
        _setup_owner(client)
        stale = _views(client)["bangumi.public"]["revision"]
        _action(client, "bangumi.public", "disable")
        response = client.post(
            f"{PROVIDERS_PATH}/bangumi.public/actions/enable",
            json={"expected_revision": stale},
        )
        assert response.status_code == 409, response.text
        assert response.json()["error"]["code"] == "conflict"
        assert response.json()["error"]["current_revision"] == stale + 1
