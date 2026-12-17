from __future__ import annotations

import json
from pathlib import Path

import pytest

from otakuneko_backend.mcp.registry import (
    MAX_BEARER_TOKEN_LENGTH,
    MAX_REGISTERED_SERVERS,
    McpServerRegistryError,
    load_registered_mcp_servers,
)

_TOKEN_ENV = "OTAKUNEKO_TEST_THIRD_PARTY_MCP_TOKEN"


def _write(tmp_path: Path, payload: object) -> Path:
    path = tmp_path / "mcp_servers.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _servers_payload(*servers: dict[str, object]) -> dict[str, object]:
    return {"servers": list(servers)}


def _server(**overrides: object) -> dict[str, object]:
    values: dict[str, object] = {"id": "demo", "url": "http://127.0.0.1:9000/mcp"}
    values.update(overrides)
    return values


def test_loads_unauthenticated_and_bearer_servers(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        _servers_payload(
            {"id": "local-media", "url": "http://127.0.0.1:9123/mcp"},
            {
                "id": "remote-catalog",
                "url": "https://mcp.example.com/mcp",
                "auth": "bearer",
                "token_env": _TOKEN_ENV,
            },
        ),
    )

    servers = load_registered_mcp_servers(path, environ={_TOKEN_ENV: "operator-token"})

    assert [(server.server_id, server.url, server.bearer_token) for server in servers] == [
        ("local-media", "http://127.0.0.1:9123/mcp", None),
        ("remote-catalog", "https://mcp.example.com/mcp", "operator-token"),
    ]


def test_empty_registry_is_valid(tmp_path: Path) -> None:
    assert load_registered_mcp_servers(_write(tmp_path, _servers_payload())) == ()


def test_missing_file_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(McpServerRegistryError, match="cannot read"):
        load_registered_mcp_servers(tmp_path / "missing.json", environ={})


def test_invalid_json_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "mcp_servers.json"
    path.write_text("{not json", encoding="utf-8")

    with pytest.raises(McpServerRegistryError, match="valid JSON"):
        load_registered_mcp_servers(path, environ={})


def test_oversized_registry_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "mcp_servers.json"
    path.write_text(" " * (64 * 1024 + 1), encoding="utf-8")

    with pytest.raises(McpServerRegistryError, match="too large"):
        load_registered_mcp_servers(path, environ={})


def test_missing_bearer_token_environment_variable_is_rejected(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        _servers_payload(
            {
                "id": "remote-catalog",
                "url": "https://mcp.example.com/mcp",
                "auth": "bearer",
                "token_env": _TOKEN_ENV,
            }
        ),
    )

    with pytest.raises(McpServerRegistryError, match=_TOKEN_ENV):
        load_registered_mcp_servers(path, environ={})


@pytest.mark.parametrize(
    "token",
    [" padded-token", "token ", "tök en", "x" * (MAX_BEARER_TOKEN_LENGTH + 1)],
)
def test_invalid_bearer_tokens_are_rejected(tmp_path: Path, token: str) -> None:
    path = _write(
        tmp_path,
        _servers_payload(
            {
                "id": "remote-catalog",
                "url": "https://mcp.example.com/mcp",
                "auth": "bearer",
                "token_env": _TOKEN_ENV,
            }
        ),
    )

    with pytest.raises(McpServerRegistryError, match="unpadded ASCII"):
        load_registered_mcp_servers(path, environ={_TOKEN_ENV: token})


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param({}, id="missing-servers"),
        pytest.param([], id="not-an-object"),
        pytest.param(_servers_payload(_server(id="UPPER")), id="id"),
        pytest.param(_servers_payload(_server(extra=1)), id="unknown-field"),
        pytest.param(_servers_payload(_server(url="http://127.0.0.1:9000/other")), id="path"),
        pytest.param(_servers_payload(_server(url="http://127.0.0.1:9000/mcp?x=1")), id="query"),
        pytest.param(
            _servers_payload(_server(url="https://mcp.example.com/mcp#frag")),
            id="fragment",
        ),
        pytest.param(_servers_payload(_server(url="http://mcp.example.com/mcp")), id="http"),
        pytest.param(_servers_payload(_server(url="javascript:alert(1)")), id="scheme"),
        pytest.param(_servers_payload(_server(url="")), id="empty-url"),
        pytest.param(_servers_payload(_server(auth="bearer")), id="bearer-without-token-env"),
        pytest.param(
            _servers_payload(_server(auth="none", token_env=_TOKEN_ENV)),
            id="token-env-without-bearer",
        ),
        pytest.param(
            _servers_payload(
                _server(),
                _server(url="http://127.0.0.1:9001/mcp"),
            ),
            id="duplicate-id",
        ),
        pytest.param(
            _servers_payload(
                _server(id="one"),
                _server(id="two"),
            ),
            id="duplicate-url",
        ),
        pytest.param(
            _servers_payload(
                *(
                    _server(id=f"demo-{index}", url=f"http://127.0.0.1:{9000 + index}/mcp")
                    for index in range(MAX_REGISTERED_SERVERS + 1)
                )
            ),
            id="too-many-servers",
        ),
    ],
)
def test_invalid_registry_is_rejected(tmp_path: Path, payload: object) -> None:
    with pytest.raises(McpServerRegistryError):
        load_registered_mcp_servers(_write(tmp_path, payload), environ={})
