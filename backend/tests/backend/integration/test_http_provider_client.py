from __future__ import annotations

from pathlib import Path

import httpx
from starlette.testclient import TestClient

import otakuneko_backend.http_api as http_api
from otakuneko_backend.config import BackendConfig


def _config(database_path: Path) -> BackendConfig:
    return BackendConfig(
        database_backend="sqlite",
        sqlite_path=database_path,
        postgres_dsn=None,
        local_setup_secret="test-only-setup-secret",
        trusted_issuers=frozenset(),
        allow_remote_registration=False,
        http_cursor_secret="test-only-http-cursor-secret-with-32-bytes",
    )


def test_app_injects_one_shared_provider_client_and_closes_it(tmp_path: Path, monkeypatch) -> None:
    created: list[httpx.AsyncClient] = []

    def fake_factory() -> httpx.AsyncClient:
        client = httpx.AsyncClient(
            transport=httpx.MockTransport(lambda request: httpx.Response(404))
        )
        created.append(client)
        return client

    captured: dict[str, object] = {}
    real_build_services = http_api.build_services

    def spy_build_services(config, **kwargs):
        captured.update(kwargs)
        return real_build_services(config, **kwargs)

    monkeypatch.setattr(http_api, "create_provider_http_client", fake_factory)
    monkeypatch.setattr(http_api, "build_services", spy_build_services)

    app = http_api.create_app(config=_config(tmp_path / "provider-client.sqlite3"))

    assert len(created) == 1
    assert captured.get("provider_http_client") is created[0]

    with TestClient(app):
        pass

    assert created[0].is_closed
