from __future__ import annotations

import asyncio
import signal
from pathlib import Path

import uvicorn
from starlette.applications import Starlette
from starlette.testclient import TestClient

from otakuneko_backend.cloud_runtime import DrainAwareServer, DrainGate
from otakuneko_backend.config import BackendConfig
from otakuneko_backend.http_api import create_app


def _config(tmp_path: Path) -> BackendConfig:
    return BackendConfig(
        database_backend="sqlite",
        sqlite_path=tmp_path / "business.sqlite3",
        postgres_dsn=None,
        local_setup_secret="test-only-setup-secret",
        trusted_issuers=frozenset(),
        allow_remote_registration=False,
        http_cursor_secret="test-only-cursor-secret-with-32-bytes",
        attachment_data_dir=tmp_path / "attachments",
    )


def test_drain_gate_is_idempotent_and_resettable():
    gate = DrainGate()
    assert gate.draining is False
    assert gate.begin() is True
    assert gate.begin() is False
    assert gate.draining is True
    assert gate.started_at is not None
    gate.reset()
    assert gate.draining is False and gate.started_at is None


def test_drain_aware_server_holds_exit_until_window_then_requests_shutdown():
    async def scenario() -> tuple[DrainGate, DrainAwareServer]:
        gate = DrainGate()
        server = DrainAwareServer(
            uvicorn.Config(Starlette(), host="127.0.0.1", port=18000, log_config=None),
            drain_gate=gate,
            drain_seconds=0.05,
        )
        server.handle_exit(signal.SIGTERM, None)
        assert gate.draining is True
        assert server.should_exit is False
        await asyncio.sleep(0.07)
        assert server.should_exit is True
        return gate, server

    gate, server = asyncio.run(scenario())
    assert gate.draining is True
    assert server.force_exit is False


def test_second_signal_escalates_drain_grace_period():
    async def scenario() -> DrainAwareServer:
        gate = DrainGate()
        server = DrainAwareServer(
            uvicorn.Config(Starlette(), host="127.0.0.1", port=18000, log_config=None),
            drain_gate=gate,
            drain_seconds=30.0,
        )
        server.handle_exit(signal.SIGTERM, None)
        assert server.should_exit is False
        server.handle_exit(signal.SIGINT, None)
        assert server.should_exit is True and server.force_exit is True
        if server._drain_timer is not None:
            server._drain_timer.cancel()
        return server

    assert asyncio.run(scenario()).force_exit is True


def test_draining_http_rejects_new_runs_and_readiness_but_keeps_liveness(tmp_path: Path):
    gate = DrainGate()
    app = create_app(config=_config(tmp_path), drain_gate=gate)
    with TestClient(
        app,
        client=("127.0.0.1", 43120),
        base_url="http://127.0.0.1",
        headers={"Origin": "http://127.0.0.1"},
    ) as client:
        assert client.get("/readyz").status_code == 200
        gate.begin()
        ready = client.get("/readyz")
        assert ready.status_code == 503
        assert ready.json()["error"]["code"] == "service_draining"
        assert ready.headers["retry-after"] == "20"
        assert client.get("/healthz").status_code == 200
        for path in (
            "/api/v2/agent/sessions/s1/runs",
            "/api/v2/agent/sessions/s1/runs/r1/resume",
            "/api/v2/agent/sessions/s1/runs/r1/questions/q1/answer",
            "/api/v2/agent/infer",
            "/api/v2/agent/tasks",
        ):
            response = client.post(path, json={})
            assert response.status_code == 503, path
            assert response.json()["error"]["code"] == "service_draining"
            assert response.headers["cache-control"] == "no-store"
        assert client.get("/api/v2/me").status_code == 401
        assert client.post("/api/v2/auth/setup", json={}).status_code != 503


def test_cloud_internal_http_flag_is_explicit_and_scoped_to_server_mode(monkeypatch):
    from otakuneko_backend.internal_api import internal_api_base_url_from_env
    from otakuneko_backend.mcp.server import MCPHTTPSettings

    environment = {
        "OTAKUNEKO_DEPLOYMENT_MODE": "server_multi_user",
        "OTAKUNEKO_ALLOW_INTERNAL_MCP_HTTP": "true",
        "OTAKUNEKO_MCP_ISSUER_URL": "https://app.example.com",
        "OTAKUNEKO_MCP_RESOURCE_URL": "http://mcp-media:8001/mcp",
        "OTAKUNEKO_MCP_HOST": "0.0.0.0",
        "OTAKUNEKO_MCP_PORT": "8001",
        "OTAKUNEKO_MCP_CATALOG": "business",
        "OTAKUNEKO_MCP_INTERNAL_SECRET": "m" * 40,
        "OTAKUNEKO_HTTP_HOST": "backend",
        "OTAKUNEKO_HTTP_PORT": "8000",
    }
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    settings = MCPHTTPSettings.from_env()
    assert settings.allow_internal_http is True
    security = settings.transport_security()
    assert security.enable_dns_rebinding_protection is True
    assert security.allowed_hosts == ["mcp-media:8001"]
    assert settings.resource_server_url == "http://mcp-media:8001/mcp"
    assert settings.host == "0.0.0.0"
    assert internal_api_base_url_from_env() == "http://backend:8000/internal/v1"

    monkeypatch.delenv("OTAKUNEKO_ALLOW_INTERNAL_MCP_HTTP")
    try:
        MCPHTTPSettings.from_env()
        raise AssertionError("internal MCP HTTP must require the explicit flag")
    except ValueError as error:
        assert "non-loopback MCP endpoints require HTTPS" in str(error)
    try:
        internal_api_base_url_from_env()
        raise AssertionError("internal API HTTP must require the explicit flag")
    except ValueError as error:
        assert "internal business API must use HTTPS" in str(error)

    monkeypatch.setenv("OTAKUNEKO_DEPLOYMENT_MODE", "local_single_user")
    monkeypatch.setenv("OTAKUNEKO_ALLOW_INTERNAL_MCP_HTTP", "true")
    try:
        MCPHTTPSettings.from_env()
        raise AssertionError("local mode must not allow non-loopback HTTP MCP")
    except ValueError as error:
        assert "non-loopback MCP endpoints require HTTPS" in str(error)
    try:
        internal_api_base_url_from_env()
        raise AssertionError("local mode must not allow non-loopback internal HTTP")
    except ValueError as error:
        assert "internal business API must use HTTPS" in str(error)
