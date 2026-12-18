from __future__ import annotations

import asyncio

import pytest

from otakuneko_backend.internal_api import internal_api_base_url_from_env
from otakuneko_backend.mcp import server as mcp_server
from otakuneko_backend.mcp.business_client import RemoteLibrarySync, RemoteMediaReads

INTERNAL_SECRET = "production-path-internal-secret-32bytes"
MCP_URL = "http://127.0.0.1:18000/mcp"


class _StopServing(Exception):
    """Raised by the patched app factory once the wiring under test is built."""


def test_production_media_mcp_uses_the_business_client_and_not_backend_services(
    monkeypatch,
) -> None:
    captured: dict[str, object] = {}

    def fake_create_mcp_app(
        services,
        settings,
        token_verifier,
        *,
        personal_dependencies=None,
        reads=None,
        sync=None,
        writes=None,
        calendar_writes=None,
    ):
        captured["services"] = services
        captured["reads"] = reads
        captured["sync"] = sync
        raise _StopServing

    def forbidden_build_services(*args, **kwargs):
        raise AssertionError("the Media MCP process must not compose business services")

    monkeypatch.setattr(mcp_server, "create_mcp_app", fake_create_mcp_app)
    monkeypatch.setattr(mcp_server, "build_services", forbidden_build_services)
    monkeypatch.setenv("OTAKUNEKO_DB_BACKEND", "sqlite")
    monkeypatch.setenv("OTAKUNEKO_MCP_INTERNAL_URL", MCP_URL)
    monkeypatch.setenv("OTAKUNEKO_MCP_INTERNAL_SECRET", INTERNAL_SECRET)
    monkeypatch.setenv("OTAKUNEKO_MCP_ISSUER_URL", "https://identity.example.test")
    monkeypatch.setenv("OTAKUNEKO_MCP_RESOURCE_URL", MCP_URL)

    with pytest.raises(_StopServing):
        asyncio.run(mcp_server._serve())

    assert captured["services"] is None
    assert isinstance(captured["reads"], RemoteMediaReads)
    assert isinstance(captured["sync"], RemoteLibrarySync)


def test_production_media_mcp_fails_closed_without_any_token_verifier(monkeypatch) -> None:
    monkeypatch.delenv("OTAKUNEKO_MCP_INTERNAL_SECRET", raising=False)
    monkeypatch.delenv("OTAKUNEKO_MCP_INTROSPECTION_URL", raising=False)
    monkeypatch.delenv("OTAKUNEKO_MCP_INTROSPECTION_CLIENT_ID", raising=False)
    monkeypatch.delenv("OTAKUNEKO_MCP_INTROSPECTION_CLIENT_SECRET", raising=False)
    monkeypatch.setenv("OTAKUNEKO_MCP_ISSUER_URL", "https://identity.example.test")
    monkeypatch.setenv("OTAKUNEKO_MCP_RESOURCE_URL", MCP_URL)

    with pytest.raises(ValueError, match="MCP requires OAuth introspection credentials"):
        asyncio.run(mcp_server._serve())


def test_internal_api_endpoint_is_derived_without_database_settings(monkeypatch) -> None:
    monkeypatch.setenv("OTAKUNEKO_HTTP_HOST", "0.0.0.0")
    monkeypatch.setenv("OTAKUNEKO_HTTP_PORT", "18000")
    assert internal_api_base_url_from_env() == "http://127.0.0.1:18000/internal/v1"

    monkeypatch.setenv("OTAKUNEKO_HTTP_HOST", "backend.example.test")
    with pytest.raises(ValueError, match="HTTPS"):
        internal_api_base_url_from_env()

    monkeypatch.setenv("OTAKUNEKO_HTTP_HOST", "backend.example.test")
    monkeypatch.setenv("OTAKUNEKO_HTTP_TLS_CERTFILE", "/etc/tls/cert.pem")
    assert internal_api_base_url_from_env() == "https://backend.example.test:18000/internal/v1"
