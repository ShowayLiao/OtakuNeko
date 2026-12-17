from __future__ import annotations

import asyncio
import json
import socket
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from scripts.mcp_client_fixture import build_fixture
from starlette.testclient import TestClient
from uvicorn import Config as UvicornConfig
from uvicorn import Server as UvicornServer

from harness_adapters.business.discovery import (
    McpServerSnapshot,
    McpToolSummary,
)
from harness_adapters.business.transport import MCPTransportError
from otakuneko_backend.config import BackendConfig
from otakuneko_backend.http_api import create_app

_INTERNAL_SECRET = "test-only-mcp-internal-secret-with-32-bytes"
_PROVIDERS_URI = "otakuneko://media/providers"


def _config(database_path: Path, **overrides: object) -> BackendConfig:
    values: dict[str, object] = {
        "database_backend": "sqlite",
        "sqlite_path": database_path,
        "postgres_dsn": None,
        "local_setup_secret": "test-only-setup-secret",
        "trusted_issuers": frozenset(),
        "allow_remote_registration": False,
        "http_cursor_secret": "test-only-http-cursor-secret-with-32-bytes",
        "bangumi_enabled": True,
    }
    values.update(overrides)
    return BackendConfig(**values)  # type: ignore[arg-type]


def _client(app, *, base_url: str = "http://127.0.0.1") -> TestClient:
    parsed = urlsplit(base_url)
    return TestClient(
        app,
        client=("127.0.0.1", 43121),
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
    assert client.get("/api/v2/me").status_code == 200


def _snapshot(**overrides: object) -> McpServerSnapshot:
    values: dict[str, object] = {
        "server_id": "otakuneko-media",
        "origin": "builtin",
        "status": "connected",
        "name": "Media MCP",
        "description": "OtakuNeko 的媒体数据 MCP。",
        "version": "0.1.0",
        "icon": "/icons/media-mcp.svg",
        "tools": (
            McpToolSummary(
                name="library_list",
                title="读取媒体",
                description=None,
                read_only=True,
            ),
        ),
        "tool_count": 1,
        "sections": (
            {"id": "tools", "title": "工具", "type": "mcp_tools"},
            {"id": "settings", "title": "设置", "type": "connection_settings"},
        ),
        "manifest_invalid": False,
        "error_code": None,
        "last_success_at": "2026-01-01T00:00:00+00:00",
    }
    values.update(overrides)
    return McpServerSnapshot(**values)  # type: ignore[arg-type]


class _FakeCatalog:
    def __init__(self, snapshot: McpServerSnapshot, *, resource: dict[str, object] | None = None):
        self._snapshot = snapshot
        self._resource = resource
        self.server_ids = (snapshot.server_id,)
        self.reads: list[tuple[str, str]] = []

    async def snapshots(self) -> tuple[McpServerSnapshot, ...]:
        return (self._snapshot,)

    async def read_declared_resource(self, server_id: str, uri: str) -> dict[str, object]:
        self.reads.append((server_id, uri))
        if self._resource is None:
            raise MCPTransportError("resource_not_declared")
        return self._resource


def test_mcp_directory_requires_a_session(tmp_path: Path) -> None:
    app = create_app(config=_config(tmp_path / "business.sqlite3"))
    with _client(app) as client:
        response = client.get("/api/v2/mcp/servers")
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "authentication_required"


def test_unconfigured_deployment_has_no_media_server(tmp_path: Path) -> None:
    app = create_app(config=_config(tmp_path / "business.sqlite3"))
    with _client(app) as client:
        _setup_local_owner(client)
        response = client.get("/api/v2/mcp/servers")

    assert response.status_code == 200
    body = response.json()
    assert body["core"]["available"] is True
    assert body["core"]["business_mcp_configured"] is False
    assert body["core"]["server_id"] is None
    assert body["servers"] == []

    providers = {provider["provider"]: provider for provider in body["providers"]}
    assert "bangumi" in providers
    source_ids = {source["source_id"] for source in providers["bangumi"]["sources"]}
    assert {"bangumi.public", "bangumi.archive"} <= source_ids


def test_configured_but_unreachable_server_reports_unknown_tools(tmp_path: Path) -> None:
    app = create_app(
        config=_config(
            tmp_path / "business.sqlite3",
            mcp_internal_url="http://127.0.0.1:43199/mcp",
            mcp_internal_secret=_INTERNAL_SECRET,
        )
    )
    with _client(app) as client:
        _setup_local_owner(client)
        response = client.get("/api/v2/mcp/servers")

    assert response.status_code == 200
    body = response.json()
    assert body["core"]["business_mcp_configured"] is True
    assert body["core"]["server_id"] == "otakuneko-media"

    assert len(body["servers"]) == 1
    server = body["servers"][0]
    assert server["server_id"] == "otakuneko-media"
    assert server["origin"] == "builtin"
    assert server["status"] in {"disconnected", "error"}
    assert server["tools"] is None
    assert server["tool_count"] is None
    assert server["sections"] is None
    assert server["error_code"] is not None
    assert _INTERNAL_SECRET not in response.text
    assert "127.0.0.1:43199" not in response.text


def test_directory_reports_live_discovery_results(tmp_path: Path, monkeypatch) -> None:
    catalog = _FakeCatalog(_snapshot())

    from otakuneko_backend import http_api

    monkeypatch.setattr(http_api, "_build_mcp_catalog", lambda _config: catalog)
    app = create_app(
        config=_config(
            tmp_path / "business.sqlite3",
            mcp_internal_url="http://127.0.0.1:43199/mcp",
            mcp_internal_secret=_INTERNAL_SECRET,
        )
    )
    with _client(app) as client:
        _setup_local_owner(client)
        response = client.get("/api/v2/mcp/servers")

    assert response.status_code == 200
    server = response.json()["servers"][0]
    assert server["status"] == "connected"
    assert server["name"] == "Media MCP"
    assert server["description"] == "OtakuNeko 的媒体数据 MCP。"
    assert server["version"] == "0.1.0"
    assert server["icon"] == "/icons/media-mcp.svg"
    assert server["tool_count"] == 1
    assert [tool["name"] for tool in server["tools"]] == ["library_list"]
    assert [section["id"] for section in server["sections"]] == ["tools", "settings"]


def test_directory_reports_empty_tool_list_as_zero_not_unknown(tmp_path: Path, monkeypatch) -> None:
    catalog = _FakeCatalog(_snapshot(tools=(), tool_count=0))

    from otakuneko_backend import http_api

    monkeypatch.setattr(http_api, "_build_mcp_catalog", lambda _config: catalog)
    app = create_app(
        config=_config(
            tmp_path / "business.sqlite3",
            mcp_internal_url="http://127.0.0.1:43199/mcp",
            mcp_internal_secret=_INTERNAL_SECRET,
        )
    )
    with _client(app) as client:
        _setup_local_owner(client)
        response = client.get("/api/v2/mcp/servers")

    server = response.json()["servers"][0]
    assert server["tools"] == []
    assert server["tool_count"] == 0


def test_declared_resource_proxy_serves_manifest_resources(tmp_path: Path, monkeypatch) -> None:
    resource = {
        "schema_version": 1,
        "items": [
            {
                "id": "bangumi",
                "title": "Bangumi",
                "status": "enabled",
                "href": "/console/integrations/mcp/media/providers/bangumi",
                "details": [],
            }
        ],
    }
    catalog = _FakeCatalog(_snapshot(), resource=resource)

    from otakuneko_backend import http_api

    monkeypatch.setattr(http_api, "_build_mcp_catalog", lambda _config: catalog)
    app = create_app(
        config=_config(
            tmp_path / "business.sqlite3",
            mcp_internal_url="http://127.0.0.1:43199/mcp",
            mcp_internal_secret=_INTERNAL_SECRET,
        )
    )
    with _client(app) as client:
        _setup_local_owner(client)
        response = client.get(
            "/api/v2/mcp/servers/otakuneko-media/resources",
            params={"uri": _PROVIDERS_URI},
        )

    assert response.status_code == 200
    body = response.json()
    assert body["server_id"] == "otakuneko-media"
    assert body["uri"] == _PROVIDERS_URI
    assert body["resource"]["items"][0]["id"] == "bangumi"
    assert catalog.reads == [("otakuneko-media", _PROVIDERS_URI)]


def test_undeclared_resource_is_rejected(tmp_path: Path, monkeypatch) -> None:
    catalog = _FakeCatalog(_snapshot())

    from otakuneko_backend import http_api

    monkeypatch.setattr(http_api, "_build_mcp_catalog", lambda _config: catalog)
    app = create_app(
        config=_config(
            tmp_path / "business.sqlite3",
            mcp_internal_url="http://127.0.0.1:43199/mcp",
            mcp_internal_secret=_INTERNAL_SECRET,
        )
    )
    with _client(app) as client:
        _setup_local_owner(client)
        response = client.get(
            "/api/v2/mcp/servers/otakuneko-media/resources",
            params={"uri": "otakuneko://media/undeclared"},
        )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "resource_not_declared"


def test_resource_proxy_requires_a_configured_catalog(tmp_path: Path) -> None:
    app = create_app(config=_config(tmp_path / "business.sqlite3"))
    with _client(app) as client:
        _setup_local_owner(client)
        response = client.get(
            "/api/v2/mcp/servers/otakuneko-media/resources",
            params={"uri": _PROVIDERS_URI},
        )

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "catalog_unavailable"


def test_connecting_snapshot_reports_unknown_tools(tmp_path: Path, monkeypatch) -> None:
    catalog = _FakeCatalog(
        _snapshot(status="connecting", tools=None, tool_count=None, sections=None)
    )

    from otakuneko_backend import http_api

    monkeypatch.setattr(http_api, "_build_mcp_catalog", lambda _config: catalog)
    app = create_app(
        config=_config(
            tmp_path / "business.sqlite3",
            mcp_internal_url="http://127.0.0.1:43199/mcp",
            mcp_internal_secret=_INTERNAL_SECRET,
        )
    )
    with _client(app) as client:
        _setup_local_owner(client)
        response = client.get("/api/v2/mcp/servers")

    server = response.json()["servers"][0]
    assert server["status"] == "connecting"
    assert server["tools"] is None
    assert server["tool_count"] is None


# --- Real Media MCP end-to-end: the same discovery serves the Agent and the page ---

_EXPECTED_TOOL_NAMES = {
    "media_search",
    "media_get_detail",
    "media_get_relations",
    "media_get_broadcasts",
    "library_list",
    "library_query",
    "library_stats",
    "media_batch_get",
    "library_history",
    "progress_get",
}


def _free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def _start_fixture_server(app, port: int) -> tuple[threading.Thread, dict[str, object]]:
    state: dict[str, object] = {}

    def run() -> None:
        async def serve() -> None:
            server = UvicornServer(
                UvicornConfig(app, host="127.0.0.1", port=port, log_config=None, access_log=False)
            )
            state["server"] = server
            task = asyncio.create_task(server.serve())
            deadline = time.monotonic() + 10
            while not server.started and time.monotonic() < deadline:
                if task.done():
                    await task
                await asyncio.sleep(0.02)
            state["started"] = server.started
            await task

        asyncio.run(serve())

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while "started" not in state and time.monotonic() < deadline:
        time.sleep(0.02)
    assert state.get("started") is True
    return thread, state


def _stop_fixture_server(thread: threading.Thread, state: dict[str, object]) -> None:
    server = state.get("server")
    if server is not None:
        server.should_exit = True
    thread.join(timeout=10)


def test_directory_reports_real_discovery_from_a_running_media_mcp(tmp_path: Path) -> None:
    port = _free_port()
    fixture = asyncio.run(
        build_fixture(tmp_path / "fixture.sqlite3", port, internal_secret=_INTERNAL_SECRET)
    )
    thread, state = _start_fixture_server(fixture.app, port)
    try:
        app = create_app(
            config=_config(
                tmp_path / "business.sqlite3",
                mcp_internal_url=fixture.resource_url,
                mcp_internal_secret=_INTERNAL_SECRET,
            )
        )
        with _client(app) as client:
            _setup_local_owner(client)
            response = client.get("/api/v2/mcp/servers")
            resource = client.get(
                "/api/v2/mcp/servers/otakuneko-media/resources",
                params={"uri": _PROVIDERS_URI},
            )

        assert response.status_code == 200
        body = response.json()
        assert body["core"] == {
            "available": True,
            "business_mcp_configured": True,
            "server_id": "otakuneko-media",
            "bangumi_mcp_configured": False,
            "bangumi_server_id": None,
            "personal_mcp_configured": False,
            "personal_server_id": None,
            "tmdb_mcp_configured": False,
            "tmdb_server_id": None,
        }
        [server] = body["servers"]
        assert server["origin"] == "builtin"
        assert server["status"] == "connected"
        assert server["name"] == "Media MCP"
        assert server["description"]
        assert server["version"] == "0.2.0"
        assert server["icon"] == "/icons/media-mcp.svg"
        assert server["tool_count"] == 10
        assert {tool["name"] for tool in server["tools"]} == _EXPECTED_TOOL_NAMES
        assert all(tool["read_only"] for tool in server["tools"])
        assert [section["id"] for section in server["sections"]] == ["tools", "settings"]
        assert server["manifest_invalid"] is False
        assert server["error_code"] is None
        assert _INTERNAL_SECRET not in response.text
        assert fixture.resource_url not in response.text

        # Data source management lives in the console settings now, so the Media MCP
        # page no longer declares a resource panel. Agents still read the
        # ``otakuneko://media/providers`` resource through the MCP itself (see
        # tests/backend/integration/test_mcp_catalog.py), not through this directory API.
        assert resource.status_code == 404
        assert resource.json() == {"error": {"code": "resource_not_declared"}}
    finally:
        _stop_fixture_server(thread, state)


def test_registered_third_party_server_is_discovered_without_frontend_changes(
    tmp_path: Path, monkeypatch
) -> None:
    token_env = "OTAKUNEKO_TEST_THIRD_PARTY_MCP_TOKEN"
    port = _free_port()
    fixture = asyncio.run(build_fixture(tmp_path / "fixture.sqlite3", port))
    registry = tmp_path / "mcp_servers.json"
    registry.write_text(
        json.dumps(
            {
                "servers": [
                    {
                        "id": "fixture-third-party",
                        "url": fixture.resource_url,
                        "auth": "bearer",
                        "token_env": token_env,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv(token_env, fixture.token)
    thread, state = _start_fixture_server(fixture.app, port)
    try:
        # Only third-party registration is configured; the built-in Media MCP is not.
        app = create_app(config=_config(tmp_path / "business.sqlite3", mcp_servers_file=registry))
        with _client(app) as client:
            _setup_local_owner(client)
            response = client.get("/api/v2/mcp/servers")
            resource = client.get(
                "/api/v2/mcp/servers/fixture-third-party/resources",
                params={"uri": _PROVIDERS_URI},
            )

        assert response.status_code == 200
        body = response.json()
        assert body["core"] == {
            "available": True,
            "business_mcp_configured": False,
            "server_id": None,
            "bangumi_mcp_configured": False,
            "bangumi_server_id": None,
            "personal_mcp_configured": False,
            "personal_server_id": None,
            "tmdb_mcp_configured": False,
            "tmdb_server_id": None,
        }
        [server] = body["servers"]
        assert server["server_id"] == "fixture-third-party"
        assert server["origin"] == "third_party"
        assert server["status"] == "connected"
        # Name, description, tools and the page manifest all come from the MCP itself.
        assert server["name"] == "Media MCP"
        assert server["tool_count"] == 10
        assert {tool["name"] for tool in server["tools"]} == _EXPECTED_TOOL_NAMES
        assert [section["id"] for section in server["sections"]] == ["tools", "settings"]
        assert fixture.token not in response.text
        assert fixture.resource_url not in response.text

        # The Media MCP no longer declares a data source resource panel, so the
        # third-party page renders no resource list either.
        assert resource.status_code == 404
        assert resource.json() == {"error": {"code": "resource_not_declared"}}
    finally:
        _stop_fixture_server(thread, state)
