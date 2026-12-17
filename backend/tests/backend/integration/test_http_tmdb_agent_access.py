"""Offline v2 tests for TMDB presence in the Agent's MCP catalog HTTP API."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from starlette.testclient import TestClient

from harness_adapters.business.discovery import McpServerSnapshot, McpToolSummary
from otakuneko_backend import http_api
from otakuneko_backend.config import BackendConfig
from otakuneko_backend.http_api import create_app

_SECRET = "test-only-mcp-internal-secret-with-32-bytes"
_TMDB_URL = "http://127.0.0.1:18003/mcp"
_MEDIA_URL = "http://127.0.0.1:18001/mcp"


def _config(database_path: Path, **overrides: Any) -> BackendConfig:
    values: dict[str, Any] = {
        "database_backend": "sqlite",
        "sqlite_path": database_path,
        "postgres_dsn": None,
        "local_setup_secret": "test-only-setup-secret",
        "trusted_issuers": frozenset(),
        "allow_remote_registration": False,
        "http_cursor_secret": "test-only-http-cursor-secret-with-32-bytes",
        "bangumi_enabled": False,
    }
    values.update(overrides)
    return BackendConfig(**values)


def _client(app: Any, *, base_url: str = "http://127.0.0.1") -> TestClient:
    parsed = urlsplit(base_url)
    return TestClient(
        app,
        client=("127.0.0.1", 43122),
        base_url=base_url,
        headers={"Origin": f"{parsed.scheme}://{parsed.netloc}"},
    )


def _setup_local_owner(client: TestClient) -> None:
    setup = client.post(
        "/api/v2/auth/setup",
        headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
        json={"display_name": "Local Owner"},
    )
    assert setup.status_code == 201


def _tmdb_snapshot() -> McpServerSnapshot:
    return McpServerSnapshot(
        server_id="otakuneko-tmdb",
        origin="builtin",
        status="connected",
        name="TMDB MCP",
        description="TMDB read-only catalog",
        version="0.1.0",
        icon="/icons/tmdb-mcp.svg",
        tools=(
            McpToolSummary(
                name="tmdb_search",
                title="Search TMDB",
                description=None,
                read_only=True,
            ),
        ),
        tool_count=1,
        sections=(
            {"id": "tools", "title": "Tools", "type": "mcp_tools"},
            {"id": "settings", "title": "Settings", "type": "connection_settings"},
        ),
        manifest_invalid=False,
        error_code=None,
        last_success_at=None,
    )


class _FakeCatalog:
    def __init__(self, snapshots: tuple[McpServerSnapshot, ...]) -> None:
        self._snapshots = snapshots

    async def snapshots(self) -> tuple[McpServerSnapshot, ...]:
        return self._snapshots


def _install_catalog(monkeypatch: Any) -> None:
    monkeypatch.setattr(
        http_api,
        "_build_mcp_catalog",
        lambda _config: _FakeCatalog((_tmdb_snapshot(),)),
    )


def _tmdb_config(tmp_path: Path) -> BackendConfig:
    return _config(
        tmp_path / "business.sqlite3",
        mcp_internal_secret=_SECRET,
        mcp_internal_url=_MEDIA_URL,
        mcp_tmdb_url=_TMDB_URL,
        tmdb_read_allowed=True,
        tmdb_agent_allowed=True,
    )


def test_mcp_directory_exposes_tmdb_agent_enablement_and_source_state(
    tmp_path: Path, monkeypatch: Any
) -> None:
    _install_catalog(monkeypatch)
    app = create_app(config=_tmdb_config(tmp_path))
    with _client(app) as client:
        _setup_local_owner(client)
        response = client.get("/api/v2/mcp/servers")

    assert response.status_code == 200
    body = response.json()
    core = body["core"]
    assert core["tmdb_mcp_configured"] is True
    assert core["tmdb_server_id"] == "otakuneko-tmdb"

    server = next(item for item in body["servers"] if item["server_id"] == "otakuneko-tmdb")
    # opt-in per owner: an existing settings row without the key keeps TMDB off
    assert server["agent_enabled"] is False
    dependencies = server["source_dependencies"]
    assert dependencies["provider_id"] == "tmdb"
    assert dependencies["provider_name"] == "TMDB"
    source = dependencies["sources"][0]
    assert source["source_id"] == "tmdb.api"
    assert source["detail_path"] == "/console/settings/data-sources/tmdb.api"
    assert source["enabled"] is False
    assert source["reason"] == "source_disabled"
    assert source["capabilities"] == ["media_lookup"]
    assert {tool["tool_name"] for tool in dependencies["tools"]} == {
        "tmdb_search",
        "tmdb_discover",
        "tmdb_get_work",
        "tmdb_get_season",
        "tmdb_get_episode",
    }
    assert all(tool["source_ids"] == ["tmdb.api"] for tool in dependencies["tools"])
    assert dependencies["attribution_text"].startswith("This product uses the TMDB API")


def test_owner_can_toggle_the_tmdb_agent_server(tmp_path: Path, monkeypatch: Any) -> None:
    _install_catalog(monkeypatch)
    app = create_app(config=_tmdb_config(tmp_path))
    with _client(app) as client:
        _setup_local_owner(client)
        enabled = client.patch(
            "/api/v2/mcp/servers/otakuneko-tmdb/agent",
            json={"enabled": True},
            headers={"idempotency-key": "tmdb-agent-enable-1"},
        )
        assert enabled.status_code == 200, enabled.text
        assert enabled.json()["agent_enabled"] is True

        listed = client.get("/api/v2/mcp/servers").json()
        server = next(item for item in listed["servers"] if item["server_id"] == "otakuneko-tmdb")
        assert server["agent_enabled"] is True

        disabled = client.patch(
            "/api/v2/mcp/servers/otakuneko-tmdb/agent",
            json={"enabled": False},
            headers={"idempotency-key": "tmdb-agent-disable-1"},
        )
        assert disabled.status_code == 200
        assert disabled.json()["agent_enabled"] is False


def test_unconfigured_deployment_keeps_tmdb_off_the_agent_surface(
    tmp_path: Path, monkeypatch: Any
) -> None:
    _install_catalog(monkeypatch)
    app = create_app(config=_config(tmp_path / "business.sqlite3"))
    with _client(app) as client:
        _setup_local_owner(client)
        response = client.get("/api/v2/mcp/servers")

    assert response.status_code == 200
    core = response.json()["core"]
    assert core["tmdb_mcp_configured"] is False
    assert core["tmdb_server_id"] is None
