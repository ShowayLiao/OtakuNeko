"""Discovery and execution against a real MCP server, without per-tool definitions.

The fixture server already used by the Business MCP tests advertises its tools
over ``tools/list``. This test proves the generic provider finds them, maps them
to stable capability ids, and executes them through the same Bundle path as any
native tool - the only per-server input is the trusted Host authorization.
"""

from __future__ import annotations

import asyncio
import contextlib
import socket
import time
from pathlib import Path

from scripts.mcp_client_fixture import build_fixture
from starlette.applications import Starlette
from uvicorn import Config as UvicornConfig
from uvicorn import Server as UvicornServer

from harness_adapters.mcp.provider import (
    MCPProvider,
    MCPServerConfig,
    MCPToolPolicy,
    StreamableHttpMCPSession,
    capability_id_for,
)
from harness_core.contracts.tools import (
    ConcurrencyClass,
    EffectClass,
    IdempotencyRequirement,
    RetryClass,
    RiskClass,
    ToolInvocation,
    ToolStatus,
    digest_json,
)
from harness_host.tool_composition import compose_tools


def _free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


async def _start_server(app: Starlette, port: int) -> tuple[UvicornServer, asyncio.Task[None]]:
    server = UvicornServer(
        UvicornConfig(app, host="127.0.0.1", port=port, log_config=None, access_log=False)
    )
    task = asyncio.create_task(server.serve())
    deadline = time.monotonic() + 10
    while not server.started and time.monotonic() < deadline:
        if task.done():
            await task
        await asyncio.sleep(0.02)
    assert server.started, "synthetic MCP server failed to start"
    return server, task


def test_generic_provider_discovers_and_calls_a_real_mcp_server(
    tmp_path: Path, allow_loopback_connections: None
) -> None:
    async def scenario() -> None:
        port = _free_port()
        fixture = await build_fixture(tmp_path / "generic.sqlite3", port)
        server, serve_task = await _start_server(fixture.app, port)
        config = MCPServerConfig(server_id="fixture", url=f"http://127.0.0.1:{port}/mcp")
        policy = MCPToolPolicy(
            {
                "fixture": {
                    "media_search": _read_authorization("catalog.read"),
                }
            }
        )

        async def factory(server_config: MCPServerConfig) -> StreamableHttpMCPSession:
            session = StreamableHttpMCPSession(server_config, fixture.token)
            await session.__aenter__()
            return session

        provider = MCPProvider((config,), policy, factory)
        try:
            discoveries = await provider.discover()
            bundles = provider.bundles()
            tools = compose_tools(bundles)

            assert discoveries[0].fingerprint
            actions = {definition.action_id for definition in discoveries[0].definitions}
            assert actions == {"media_search"}
            assert "library_list" in discoveries[0].rejected
            assert capability_id_for("fixture") == "mcp.fixture"
            assert tools.registry.get("mcp.fixture", "1.0.0", "media_search")

            arguments = {"query": "Batch12 Synthetic Book", "limit": 5}
            invocation = ToolInvocation(
                invocation_id="inv-1",
                run_id="run-1",
                step_id="step-1",
                model_call_id="call-1",
                capability_id="mcp.fixture",
                capability_version="1.0.0",
                action_id="media_search",
                arguments=arguments,
                trusted_principal_id=fixture.principal_id,
                trusted_tenant_id=fixture.tenant_id,
                trusted_scopes=frozenset({"catalog.read"}),
                idempotency_key="idem-1",
                arguments_digest=digest_json(arguments),
            )
            result = await tools.executor.invoke(invocation, _context(fixture))
            assert result.status is ToolStatus.SUCCEEDED, result
            assert "Batch12 Synthetic Book" in repr(result.output)
        finally:
            await provider.aclose()
            server.should_exit = True
            with contextlib.suppress(Exception):
                await asyncio.wait_for(serve_task, timeout=10)

    asyncio.run(scenario())


def _read_authorization(scope: str):
    from harness_adapters.mcp.provider import MCPToolAuthorization

    return MCPToolAuthorization(
        effect_class=EffectClass.READ,
        risk_class=RiskClass.LOW,
        permission_requirements=(scope,),
        retry_class=RetryClass.READ_ONLY_RETRY,
        idempotency_requirement=IdempotencyRequirement.NONE,
        concurrency_class=ConcurrencyClass.PARALLEL_SAFE,
    )


def _context(fixture):
    from harness_core.contracts.execution import ExecutionContext

    return ExecutionContext(
        principal_id=fixture.principal_id,
        principal_kind="user",
        tenant_id=fixture.tenant_id,
        roles=frozenset({"operator"}),
        scopes=frozenset({"catalog.read"}),
        run_id="run-1",
        trace_id="trace-1",
        session_id="session-1",
        capability_allowlist=frozenset({"mcp.fixture"}),
        policy_version="local-v1",
    )
