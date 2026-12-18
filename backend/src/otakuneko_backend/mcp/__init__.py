"""Business-owned MCP server adapters; this package is optional to Harness Core.

The MCP SDK is an optional extra (``otakuneko-backend[mcp]``). Importing a
lightweight submodule such as ``otakuneko_backend.mcp.descriptor`` must not
eagerly pull in the server/SDK, so the convenience exports are loaded lazily.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from otakuneko_backend.mcp.server import MCPHTTPSettings, create_mcp_app


def __getattr__(name: str) -> Any:
    if name in {"MCPHTTPSettings", "create_mcp_app"}:
        from otakuneko_backend.mcp import server

        return getattr(server, name)
    raise AttributeError(name)


__all__ = ["MCPHTTPSettings", "create_mcp_app"]
