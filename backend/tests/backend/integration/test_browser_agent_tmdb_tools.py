"""Offline v2 tests for the browser Agent's TMDB read tool wiring."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path
from typing import Any

from tests.backend.integration.test_http_media import _config

from harness_adapters.business import (
    TMDB_MCP_CAPABILITIES,
    TMDB_TOOL_NAME_BY_CAPABILITY,
    TMDB_WIRE_INPUT_SCHEMAS_BY_CAPABILITY,
)
from harness_adapters.business.client import _schema_projection
from harness_adapters.business.definitions import MEDIA_MCP_CAPABILITIES
from harness_core.policy.authorization import PolicyDecision
from harness_core.tools.validation import ToolArgumentException, validate_arguments
from otakuneko_backend.browser_agent import (
    BROWSER_AGENT_CAPABILITIES,
    BROWSER_AGENT_SCOPES,
    TMDB_MCP_SERVER_ID,
    FirstPartyMCPAvailabilityPolicy,
    _tmdb_mcp_wiring,
    browser_agent_tool_grants,
    tmdb_mcp_configured,
    tmdb_mcp_descriptor,
)
from otakuneko_backend.config import BackendConfig
from otakuneko_backend.mcp.server import SafeMCPServer
from otakuneko_backend.mcp.tmdb_tools import register_tmdb_tools

_SECRET = "synthetic-tmdb-mcp-secret-with-32-bytes"
_TMDB_URL = "http://127.0.0.1:18003/mcp"
_MEDIA_URL = "http://127.0.0.1:18001/mcp"


def _tmdb_config(tmp_path: Path, **overrides: Any) -> BackendConfig:
    base = replace(
        _config(tmp_path / "business.sqlite3"),
        mcp_internal_secret=_SECRET,
        mcp_internal_url=_MEDIA_URL,
        mcp_tmdb_url=_TMDB_URL,
        tmdb_read_allowed=True,
        tmdb_agent_allowed=True,
        agent_data_dir=tmp_path / "agent",
    )
    return replace(base, **overrides)


def test_tmdb_sidecar_is_only_wired_when_agent_reads_are_allowed(tmp_path: Path) -> None:
    allowed = _tmdb_config(tmp_path)
    assert tmdb_mcp_configured(allowed) is True
    descriptor = tmdb_mcp_descriptor(allowed)
    assert descriptor is not None
    assert descriptor.server_id == TMDB_MCP_SERVER_ID
    assert descriptor.url == _TMDB_URL
    assert descriptor.origin == "builtin"

    disabled = _tmdb_config(tmp_path, tmdb_agent_allowed=False)
    assert tmdb_mcp_configured(disabled) is False
    assert tmdb_mcp_descriptor(disabled) is None
    assert _tmdb_mcp_wiring(disabled) is None

    unwired = _tmdb_config(tmp_path, mcp_tmdb_url=None)
    assert tmdb_mcp_configured(unwired) is False
    assert tmdb_mcp_descriptor(unwired) is None
    assert _tmdb_mcp_wiring(unwired) is None


def test_tmdb_wiring_declares_the_read_capabilities_and_wire_names(tmp_path: Path) -> None:
    wiring = _tmdb_mcp_wiring(_tmdb_config(tmp_path))
    assert wiring is not None
    directory, token_provider = wiring
    assert tuple(server.server_id for server in directory.servers) == (TMDB_MCP_SERVER_ID,)
    server = directory.servers[0]
    assert server.server_id == TMDB_MCP_SERVER_ID
    assert server.url == _TMDB_URL
    assert {definition.capability_id for definition in server.capabilities} == {
        definition.capability_id for definition in TMDB_MCP_CAPABILITIES
    }
    assert dict(server.wire_tool_names) == dict(TMDB_TOOL_NAME_BY_CAPABILITY)
    assert dict(server.wire_input_schemas) == dict(TMDB_WIRE_INPUT_SCHEMAS_BY_CAPABILITY)
    # TMDB capability outputs are the shared MCP envelope (``_OUTPUT_SCHEMA``),
    # so the executor must keep the envelope instead of unwrapping ``data``.
    assert server.unwrap_result_data is False
    assert set(dict(server.wire_tool_names).values()) == {
        "tmdb_search",
        "tmdb_discover",
        "tmdb_get_work",
        "tmdb_get_season",
        "tmdb_get_episode",
    }
    assert token_provider is not None


def test_tmdb_capability_grants_follow_the_deployment_opt_in(tmp_path: Path) -> None:
    capabilities, scopes = browser_agent_tool_grants(_tmdb_config(tmp_path))
    assert set(BROWSER_AGENT_CAPABILITIES) <= capabilities
    assert {definition.capability_id for definition in TMDB_MCP_CAPABILITIES} <= capabilities
    assert "catalog.read" in scopes
    assert set(BROWSER_AGENT_SCOPES) <= scopes

    disabled_capabilities, _ = browser_agent_tool_grants(
        _tmdb_config(tmp_path, tmdb_agent_allowed=False)
    )
    assert not {definition.capability_id for definition in TMDB_MCP_CAPABILITIES} & (
        disabled_capabilities
    )


class _AllowAll:
    def authorize(self, definition: Any, context: Any, **_: Any) -> PolicyDecision:
        return PolicyDecision.allow()


def test_tmdb_wire_input_pins_match_the_served_mcp_directory(tmp_path: Path) -> None:
    """The pinned wire schemas must equal what the sidecar actually advertises.

    ``harness_adapters.business.client._check_tool_directory`` rejects a server with
    ``server_schema_changed`` when these drift, so pin the live SDK projection here.
    """

    server = SafeMCPServer(name="tmdb-schema-check", version="0")
    register_tmdb_tools(server, object())  # registration never calls the reads adapter
    served = {tool.name: tool for tool in asyncio.run(server.list_tools())}

    wiring = _tmdb_mcp_wiring(_tmdb_config(tmp_path))
    assert wiring is not None
    directory, _token_provider = wiring
    configured = directory.servers[0]
    assert set(served) == set(dict(configured.wire_tool_names).values())
    for definition in configured.capabilities:
        tool_name = configured.wire_tool_names[definition.capability_id]
        expected = configured.wire_input_schemas[definition.capability_id]
        assert _schema_projection(served[tool_name].input_schema) == _schema_projection(expected), (
            f"{tool_name} wire schema drifted from the pinned MCP SDK projection"
        )


def test_first_party_policy_gates_tmdb_capabilities_on_the_owner_switch() -> None:
    context = object()
    denied = FirstPartyMCPAvailabilityPolicy(_AllowAll(), lambda _context, _server: False)
    for definition in TMDB_MCP_CAPABILITIES:
        decision = denied.authorize(definition, context)
        assert decision.allowed is False
        assert decision.reason_code == "tool_server_disabled"

    allowed = FirstPartyMCPAvailabilityPolicy(_AllowAll(), lambda _context, server_id: True)
    for definition in TMDB_MCP_CAPABILITIES:
        assert allowed.authorize(definition, context).allowed is True

    unknown = FirstPartyMCPAvailabilityPolicy(
        _AllowAll(), lambda _context, _server: (_ for _ in ()).throw(RuntimeError("boom"))
    )
    decision = unknown.authorize(TMDB_MCP_CAPABILITIES[0], context)
    assert decision.allowed is False
    assert decision.reason_code == "tool_server_availability_unknown"

    # Non-TMDB capabilities keep delegating to the wrapped policy.
    assert allowed.authorize(MEDIA_MCP_CAPABILITIES[0], context).allowed is True


def test_tmdb_capability_output_contract_accepts_the_mcp_envelope() -> None:
    """The executor validates tool output against the capability output schema."""

    envelope = {"ok": True, "data": {"items": []}, "error": None}
    for definition in TMDB_MCP_CAPABILITIES:
        validate_arguments(definition.output_schema, envelope)

        # Unwrapping to ``data`` would fail validation and surface the live
        # ``invalid_tool_result`` regression this contract test pins down.
        try:
            validate_arguments(definition.output_schema, envelope["data"])
        except ToolArgumentException:
            continue
        raise AssertionError(f"{definition.capability_id} output schema accepted unwrapped data")
