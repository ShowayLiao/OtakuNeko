from __future__ import annotations

import asyncio

import pytest

from harness_adapters.business.transport import MCPTransportError, open_mcp_client


def test_unauthenticated_server_opens_without_a_bearer_token() -> None:
    async def probe() -> None:
        async with open_mcp_client("http://127.0.0.1:1/mcp", None):
            pass

    # Nothing is listening on port 1, so the only acceptable outcome is an
    # unavailable server: no auth header was required and no credential error fired.
    with pytest.raises(MCPTransportError) as error:
        asyncio.run(probe())

    assert error.value.code == "upstream_unavailable"


def test_empty_bearer_token_is_rejected_before_connecting() -> None:
    async def probe() -> None:
        async with open_mcp_client("http://127.0.0.1:1/mcp", ""):
            pass

    with pytest.raises(MCPTransportError) as error:
        asyncio.run(probe())

    assert error.value.code == "authentication_required"
