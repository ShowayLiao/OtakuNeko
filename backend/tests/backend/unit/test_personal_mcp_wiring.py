"""Offline wiring tests for the browser Agent's first-party Personal MCP."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from tests.backend.integration.test_http_media import _config

from harness_adapters.personal_definitions import PERSONAL_MCP_CAPABILITIES
from otakuneko_backend.browser_agent import (
    PERSONAL_MCP_SERVER_ID,
    browser_agent_tool_grants,
    personal_mcp_configured,
    personal_mcp_descriptor,
)
from otakuneko_backend.config import BackendConfig
from otakuneko_backend.http_api import _build_mcp_catalog

_PERSONAL_SECRET = "synthetic-personal-mcp-secret-with-32-bytes"
_PERSONAL_URL = "http://127.0.0.1:8124/mcp"


def _personal_config(tmp_path: Path) -> BackendConfig:
    return replace(
        _config(tmp_path / "business.sqlite3"),
        mcp_internal_secret=_PERSONAL_SECRET,
        mcp_personal_url=_PERSONAL_URL,
    )


def _personal_capability_ids() -> frozenset[str]:
    return frozenset(definition.capability_id for definition in PERSONAL_MCP_CAPABILITIES)


def _personal_scopes() -> frozenset[str]:
    return frozenset(
        requirement
        for definition in PERSONAL_MCP_CAPABILITIES
        for requirement in definition.permission_requirements
    )


def test_personal_mcp_grants_and_descriptor_are_wired_only_when_configured(
    tmp_path: Path,
) -> None:
    plain = _config(tmp_path / "business.sqlite3")

    assert personal_mcp_configured(plain) is False
    assert personal_mcp_descriptor(plain) is None
    capabilities, scopes = browser_agent_tool_grants(plain)
    assert _personal_capability_ids().isdisjoint(capabilities)
    assert _personal_scopes().isdisjoint(scopes)

    configured = _personal_config(tmp_path)

    assert personal_mcp_configured(configured) is True
    descriptor = personal_mcp_descriptor(configured)
    assert descriptor is not None
    assert descriptor.server_id == PERSONAL_MCP_SERVER_ID
    assert descriptor.url == _PERSONAL_URL
    assert descriptor.origin == "builtin"

    capabilities, scopes = browser_agent_tool_grants(configured)
    assert _personal_capability_ids() <= capabilities
    assert _personal_scopes() <= scopes


def test_personal_mcp_catalog_registers_the_builtin_descriptor(tmp_path: Path) -> None:
    catalog = _build_mcp_catalog(_personal_config(tmp_path))

    assert catalog is not None
    assert PERSONAL_MCP_SERVER_ID in catalog.server_ids
    descriptor = catalog.descriptor(PERSONAL_MCP_SERVER_ID)
    assert descriptor.url == _PERSONAL_URL
    assert descriptor.origin == "builtin"


def test_unrelated_servers_do_not_require_the_personal_url(tmp_path: Path) -> None:
    media_only = replace(
        _config(tmp_path / "business.sqlite3"),
        mcp_internal_secret=_PERSONAL_SECRET,
        mcp_internal_url="http://127.0.0.1:8125/mcp",
    )

    catalog = _build_mcp_catalog(media_only)

    assert catalog is not None
    assert PERSONAL_MCP_SERVER_ID not in catalog.server_ids
