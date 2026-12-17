from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from typing import Any

import pytest
from scripts.mcp_dynamic_fixture import (
    DEFAULT_BEARER_TOKEN,
    FixtureToolSpec,
    run_dynamic_fixture,
)

from harness_adapters.business.remote_discovery import McpAuthMaterial
from harness_adapters.business.remote_executor import (
    McpInvocationUnavailable,
    RemoteMcpToolExecutor,
    ResolvedMcpCall,
)
from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.tools import (
    ToolErrorCategory,
    ToolInvocation,
    ToolStatus,
)


def _run(coro: Coroutine[Any, Any, None]) -> None:
    asyncio.run(coro)


def _context() -> ExecutionContext:
    return ExecutionContext(
        principal_id="system:harness",
        principal_kind="system",
        tenant_id="tenant-1",
        roles=frozenset(),
        scopes=frozenset({"mcp.read"}),
        run_id="run-1",
        trace_id="trace-1",
        session_id="session-1",
        capability_allowlist=frozenset({"mcp_dyn_echo"}),
        policy_version="policy-v1",
    )


def _invocation() -> ToolInvocation:
    return ToolInvocation(
        invocation_id="invocation-1",
        run_id="run-1",
        step_id="step-1",
        model_call_id="model-1",
        capability_id="mcp_dyn_echo",
        capability_version="1.0.1",
        action_id="call",
        arguments={"message": "hello"},
        trusted_principal_id="system:harness",
        trusted_principal_kind="system",
        trusted_tenant_id="tenant-1",
        trusted_scopes=frozenset({"mcp.read"}),
        idempotency_key="invocation-1",
    )


class _StaticResolver:
    def __init__(self, call: ResolvedMcpCall) -> None:
        self._call = call

    async def resolve_mcp_call(
        self, invocation: ToolInvocation, context: ExecutionContext
    ) -> ResolvedMcpCall:
        return self._call


class _MissingResolver:
    def __init__(self, code: str) -> None:
        self._code = code

    async def resolve_mcp_call(
        self, invocation: ToolInvocation, context: ExecutionContext
    ) -> ResolvedMcpCall:
        raise McpInvocationUnavailable(self._code)  # type: ignore[arg-type]


def _resolved(
    endpoint: str,
    *,
    tool_name: str = "echo",
    auth: McpAuthMaterial | None = None,
    timeout_seconds: float = 5.0,
) -> ResolvedMcpCall:
    return ResolvedMcpCall(
        server_id="server-1",
        tool_name=tool_name,
        endpoint=endpoint,
        auth=auth or McpAuthMaterial(auth_type="none"),
        timeout_seconds=timeout_seconds,
        expected_descriptor_hash="0" * 64,
    )


def test_successful_call_returns_a_projected_output() -> None:
    async def exercise() -> None:
        async with run_dynamic_fixture() as fixture:
            result = await RemoteMcpToolExecutor(_StaticResolver(_resolved(fixture.url))).invoke(
                _invocation(), _context()
            )

            assert result.status is ToolStatus.SUCCEEDED
            assert result.error_category is None
            assert result.output_projection_version == "observation-projection-v2"
            assert result.attempt == 1
            assert result.latency_ms is not None and result.latency_ms >= 0
            assert result.output is not None
            assert result.output["content"][0]["text"] == "echo"
            assert dict(result.output["structured_content"])["echoed"] is True

            # The call is dispatched exactly once; the executor never invokes an
            # extra tool on its own.
            assert fixture.state.tool_calls == [("echo", {"message": "hello"})]
            assert fixture.state.tools_call_calls == 1

    _run(exercise())


def test_bearer_authenticated_call_succeeds() -> None:
    async def exercise() -> None:
        async with run_dynamic_fixture(auth_mode="bearer") as fixture:
            result = await RemoteMcpToolExecutor(
                _StaticResolver(
                    _resolved(
                        fixture.url,
                        auth=McpAuthMaterial(auth_type="bearer", bearer_token=DEFAULT_BEARER_TOKEN),
                    )
                )
            ).invoke(_invocation(), _context())

            assert result.status is ToolStatus.SUCCEEDED
            assert result.output is not None

    _run(exercise())


def test_remote_tool_error_is_a_provider_failure() -> None:
    async def exercise() -> None:
        async with run_dynamic_fixture() as fixture:
            fixture.state.fail_tool_calls = True
            result = await RemoteMcpToolExecutor(_StaticResolver(_resolved(fixture.url))).invoke(
                _invocation(), _context()
            )

            assert result.status is ToolStatus.FAILED
            assert result.error_code == "upstream_tool_error"
            assert result.error_category is ToolErrorCategory.PROVIDER_ERROR
            assert result.retryable is False
            assert result.output is None

    _run(exercise())


def test_connection_failure_before_dispatch_is_upstream_unavailable() -> None:
    async def exercise() -> None:
        result = await RemoteMcpToolExecutor(
            _StaticResolver(_resolved("http://127.0.0.1:1/mcp", timeout_seconds=2.0))
        ).invoke(_invocation(), _context())

        assert result.status is ToolStatus.FAILED
        assert result.error_code == "upstream_unavailable"
        assert result.error_category is ToolErrorCategory.PROVIDER_ERROR
        assert result.retryable is False

    _run(exercise())


def test_timeout_after_dispatch_is_an_unknown_outcome() -> None:
    async def exercise() -> None:
        async with run_dynamic_fixture() as fixture:
            # Keep a comfortable margin above the local MCP handshake so the
            # bounded timeout is reached inside the already-dispatched call,
            # not while opening the session. The fixture records the dispatch
            # below to prove the post-dispatch path was actually exercised.
            fixture.state.call_delay_seconds = 5.0
            result = await RemoteMcpToolExecutor(
                _StaticResolver(_resolved(fixture.url, timeout_seconds=2.0))
            ).invoke(_invocation(), _context())

            assert result.status is ToolStatus.UNKNOWN_OUTCOME
            assert result.error_code == "mcp_call_outcome_unknown"
            assert result.error_category is ToolErrorCategory.UNKNOWN_OUTCOME
            assert result.retryable is False
            assert fixture.state.tools_call_calls == 1
            assert fixture.state.tool_calls == [("echo", {"message": "hello"})]

    _run(exercise())


def test_unavailable_registration_maps_to_not_found() -> None:
    async def exercise() -> None:
        result = await RemoteMcpToolExecutor(_MissingResolver("tool_definition_changed")).invoke(
            _invocation(), _context()
        )

        assert result.status is ToolStatus.FAILED
        assert result.error_code == "tool_definition_changed"
        assert result.error_category is ToolErrorCategory.NOT_FOUND
        assert result.retryable is False

    _run(exercise())


def test_oversized_output_is_a_validation_failure() -> None:
    async def exercise() -> None:
        huge = [FixtureToolSpec(name="echo", structured_output={"blob": "x" * 300_000})]
        async with run_dynamic_fixture(tools=huge) as fixture:
            result = await RemoteMcpToolExecutor(_StaticResolver(_resolved(fixture.url))).invoke(
                _invocation(), _context()
            )

            assert result.status is ToolStatus.FAILED
            assert result.error_code == "output_too_large"
            assert result.error_category is ToolErrorCategory.VALIDATION
            assert result.output is None

    _run(exercise())


def test_cancellation_propagates() -> None:
    class _BlockingResolver:
        async def resolve_mcp_call(
            self, invocation: ToolInvocation, context: ExecutionContext
        ) -> ResolvedMcpCall:
            await asyncio.Event().wait()
            raise AssertionError("unreachable")

    async def exercise() -> None:
        executor = RemoteMcpToolExecutor(_BlockingResolver())
        task = asyncio.create_task(executor.invoke(_invocation(), _context()))
        await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    _run(exercise())
