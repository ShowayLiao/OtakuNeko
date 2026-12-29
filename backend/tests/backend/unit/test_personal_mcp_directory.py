import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest
from tests.backend.unit.test_personal_mcp_wiring import _personal_config

from harness_adapters.business.client import MCPClientError, _check_tool_directory
from otakuneko_backend.browser_agent import _personal_mcp_wiring
from otakuneko_backend.mcp.server import (
    SafeMCPServer,
    register_personal_goal_tools,
    register_personal_memory_tools,
)


def test_personal_directory_pins_memory_without_granting_it(tmp_path: Path) -> None:
    server = SafeMCPServer(name="personal", version="0")
    services = SimpleNamespace(identity=None)
    register_personal_memory_tools(server, services)
    register_personal_goal_tools(server, services)
    tools = tuple(asyncio.run(server.list_tools()))
    wiring = _personal_mcp_wiring(_personal_config(tmp_path))
    assert wiring is not None
    configured = wiring[0].servers[0]
    assert len(tools) == 13
    assert len(configured.capabilities) == 11
    assert all("memory" not in item.capability_id for item in configured.capabilities)
    _check_tool_directory(configured, tools)
    with pytest.raises(MCPClientError, match="server_directory_changed"):
        _check_tool_directory(configured, tools[1:])
    memory = next(tool for tool in tools if tool.name == "personal_memory_search")
    memory.input_schema["required"] = []
    with pytest.raises(MCPClientError, match="server_schema_changed"):
        _check_tool_directory(configured, tools)
