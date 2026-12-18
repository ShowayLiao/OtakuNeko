from __future__ import annotations

import asyncio
import json
import socket
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from typing import Annotated

import pytest
from mcp.server import MCPServer
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import Field
from uvicorn import Config as UvicornConfig
from uvicorn import Server as UvicornServer

from harness_adapters.business.client import (
    BusinessMCPDirectory,
    BusinessMCPServer,
)
from harness_adapters.business.definitions import BUSINESS_READ_CAPABILITIES
from harness_adapters.business.executor import BusinessMCPExecutor
from harness_adapters.business.identity_mapping import MCPIdentityBinding
from harness_adapters.fakes.models import ScriptedModel, ScriptedTurn, fake_model_capabilities
from harness_adapters.fakes.tools import FakeReadOnlySearchTool
from harness_core.contracts.execution import ExecutionContext, RunRequest, UserInput
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ToolProposal,
)
from harness_core.contracts.tools import ToolInvocation, ToolStatus
from harness_host.composition import build_host
from harness_host.config import HostConfig

ISSUER = "https://identity.example.test"


class _TokenVerifier(TokenVerifier):
    def __init__(self, resource_url: str) -> None:
        self.resource_url = resource_url

    async def verify_token(self, token: str) -> AccessToken | None:
        if token != "harness-mcp-token":
            return None
        return AccessToken(
            token=token,
            client_id="harness-test-client",
            scopes=["otakuneko:access", "catalog.read", "library.read", "progress.read"],
            expires_at=int(time.time()) + 600,
            resource=self.resource_url,
            subject="harness-subject",
            claims={"iss": ISSUER},
        )


class _StrictTestMCPServer(MCPServer):
    async def list_tools(self):
        tools = await super().list_tools()
        for tool in tools:
            tool.input_schema = {**tool.input_schema, "additionalProperties": False}
        return tools


class _TokenProvider:
    def __init__(self) -> None:
        self.bindings: list[MCPIdentityBinding] = []

    async def token_for(self, identity: MCPIdentityBinding) -> str:
        self.bindings.append(identity)
        return "harness-mcp-token"


def _free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def _result(payload: dict[str, object]) -> CallToolResult:
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(payload, separators=(",", ":")))],
        structured_content=payload,
        is_error=False,
    )


def _server(
    resource_url: str,
    *,
    schema_drift: bool = False,
    extra_tool: bool = False,
    result_canary: bool = False,
) -> MCPServer:
    server = _StrictTestMCPServer(
        "Batch12 fake Business service",
        token_verifier=_TokenVerifier(resource_url),
        auth=AuthSettings(
            issuer_url=ISSUER,
            resource_server_url=resource_url,
            required_scopes=["otakuneko:access"],
            validate_token_resource=True,
        ),
    )
    annotations = ToolAnnotations(
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    )

    @server.tool(
        name="media_search",
        annotations=annotations,
        structured_output=False,
    )
    async def media_search(
        query: Annotated[str, Field(min_length=1, max_length=200)],
        media_types: Annotated[
            list[Annotated[str, Field(max_length=32)]] | None,
            Field(max_length=5),
        ] = None,
        limit: Annotated[int, Field(ge=1, le=20)] = 20,
        cursor: Annotated[str | None, Field(max_length=512)] = None,
    ) -> CallToolResult:
        return _result(
            {
                "ok": True,
                "data": {
                    "query": query,
                    "media_types": media_types,
                    "limit": limit,
                    "cursor": cursor,
                },
                "error": None,
            }
        )

    @server.tool(name="media_get_detail", annotations=annotations, structured_output=False)
    async def media_get_detail(
        media_id: Annotated[str, Field(min_length=1, max_length=128)],
    ) -> CallToolResult:
        return _result({"ok": True, "data": {"media_id": media_id}, "error": None})

    def library_result(
        status: str | None, query: str | None, limit: int, after: str | None
    ) -> CallToolResult:
        return _result(
            {
                "ok": True,
                "data": {
                    "items": (
                        [
                            {
                                "title": "batch12-safe-result-canary",
                                "api_key": "batch12-sensitive-result-canary",
                            }
                        ]
                        if result_canary
                        else []
                    ),
                    "status": status,
                    "query": query,
                    "limit": limit,
                    "after": after,
                },
                "error": None,
            }
        )

    if schema_drift:

        @server.tool(name="library_list", annotations=annotations, structured_output=False)
        async def library_list(
            status: Annotated[str | None, Field(max_length=64)] = None,
            query: Annotated[str | None, Field(max_length=200)] = None,
            limit: Annotated[int, Field(ge=1, le=20)] = 20,
            after: Annotated[str | None, Field(max_length=512)] = None,
        ) -> CallToolResult:
            return library_result(status, query, limit, after)

    else:

        @server.tool(name="library_list", annotations=annotations, structured_output=False)
        async def library_list(
            status: Annotated[str | None, Field(max_length=32)] = None,
            query: Annotated[str | None, Field(max_length=200)] = None,
            limit: Annotated[int, Field(ge=1, le=20)] = 20,
            after: Annotated[str | None, Field(max_length=512)] = None,
        ) -> CallToolResult:
            return library_result(status, query, limit, after)

    @server.tool(name="library_query", annotations=annotations, structured_output=False)
    async def library_query(
        statuses: Annotated[
            list[Annotated[str, Field(max_length=32)]] | None, Field(max_length=5)
        ] = None,
        tags: Annotated[
            list[Annotated[str, Field(max_length=64)]] | None, Field(max_length=32)
        ] = None,
        min_rating: Annotated[int | None, Field(ge=0, le=10)] = None,
        max_rating: Annotated[int | None, Field(ge=0, le=10)] = None,
        media_types: Annotated[
            list[Annotated[str, Field(max_length=32)]] | None, Field(max_length=8)
        ] = None,
        created_from: Annotated[str | None, Field(max_length=64)] = None,
        created_to: Annotated[str | None, Field(max_length=64)] = None,
        updated_from: Annotated[str | None, Field(max_length=64)] = None,
        updated_to: Annotated[str | None, Field(max_length=64)] = None,
        limit: Annotated[int, Field(ge=1, le=100)] = 50,
        after: Annotated[str | None, Field(max_length=512)] = None,
    ) -> CallToolResult:
        del statuses, tags, min_rating, max_rating, media_types
        del created_from, created_to, updated_from, updated_to, limit, after
        return _result({"ok": True, "data": {"items": []}, "error": None})

    @server.tool(name="library_stats", annotations=annotations, structured_output=False)
    async def library_stats() -> CallToolResult:
        return _result({"ok": True, "data": {}, "error": None})

    @server.tool(name="library_history", annotations=annotations, structured_output=False)
    async def library_history(
        media_id: Annotated[str | None, Field(max_length=128)] = None,
        after_sequence: Annotated[int, Field(ge=0)] = 0,
        limit: Annotated[int, Field(ge=1, le=100)] = 50,
        event_types: Annotated[
            list[Annotated[str, Field(max_length=64)]] | None, Field(max_length=16)
        ] = None,
    ) -> CallToolResult:
        del media_id, after_sequence, limit, event_types
        return _result({"ok": True, "data": {"events": []}, "error": None})

    @server.tool(name="media_batch_get", annotations=annotations, structured_output=False)
    async def media_batch_get(
        media_ids: Annotated[
            list[Annotated[str, Field(min_length=1, max_length=64)]],
            Field(min_length=1, max_length=50),
        ],
    ) -> CallToolResult:
        return _result({"ok": True, "data": {"items": media_ids}, "error": None})

    @server.tool(name="progress_get", annotations=annotations, structured_output=False)
    async def progress_get(
        media_id: Annotated[str, Field(min_length=1, max_length=128)],
    ) -> CallToolResult:
        return _result({"ok": True, "data": {"media_id": media_id, "records": []}, "error": None})

    @server.tool(name="media_get_relations", annotations=annotations, structured_output=False)
    async def media_get_relations(
        media_id: Annotated[str, Field(min_length=1, max_length=128)],
    ) -> CallToolResult:
        return _result({"ok": True, "data": {"media_id": media_id, "relations": []}, "error": None})

    @server.tool(name="media_get_broadcasts", annotations=annotations, structured_output=False)
    async def media_get_broadcasts(
        media_id: Annotated[str, Field(min_length=1, max_length=128)],
    ) -> CallToolResult:
        return _result(
            {"ok": True, "data": {"media_id": media_id, "broadcasts": []}, "error": None}
        )

    if extra_tool:

        @server.tool(name="library_update", annotations=annotations, structured_output=False)
        async def library_update(item_id: str) -> CallToolResult:
            return _result({"ok": True, "data": {"item_id": item_id}, "error": None})

    return server


@asynccontextmanager
async def _serve(
    *, schema_drift: bool = False, extra_tool: bool = False, result_canary: bool = False
) -> AsyncIterator[str]:
    port = _free_port()
    url = f"http://127.0.0.1:{port}/mcp"
    app = _server(
        url,
        schema_drift=schema_drift,
        extra_tool=extra_tool,
        result_canary=result_canary,
    ).streamable_http_app(
        streamable_http_path="/mcp",
        json_response=True,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[f"127.0.0.1:{port}"],
            allowed_origins=[f"http://127.0.0.1:{port}"],
        ),
        host="127.0.0.1",
    )
    uvicorn = UvicornServer(
        UvicornConfig(
            app,
            host="127.0.0.1",
            port=port,
            log_config=None,
            access_log=False,
        )
    )
    task = asyncio.create_task(uvicorn.serve())
    deadline = time.monotonic() + 10
    try:
        while not uvicorn.started and time.monotonic() < deadline:
            if task.done():
                await task
            await asyncio.sleep(0.02)
        assert uvicorn.started, "MCP test server failed to start"
        yield url
    finally:
        uvicorn.should_exit = True
        await asyncio.wait_for(task, timeout=10)


def test_business_mcp_result_flows_through_host_observation_and_safe_events(
    tmp_path: Path,
    allow_loopback_connections: None,
) -> None:
    async def exercise() -> None:
        proposal = ToolProposal(
            proposal_id="batch12-library-read",
            capability_id="otakuneko.library_list",
            capability_version="1.0.0",
            action_id="read",
            arguments={"limit": 1},
        )
        model = ScriptedModel(
            provider_id="batch12-scripted",
            model_id="batch12-scripted",
            turns=(
                ScriptedTurn(
                    decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(proposal,)),
                    finish_reason=FinishReason.TOOL_PROPOSALS,
                ),
                ScriptedTurn(
                    decision=ModelDecision(
                        kind=DecisionKind.FINAL,
                        final=FinalAnswer(
                            disposition=Disposition.ANSWERED,
                            content="Synthetic library result received.",
                        ),
                    ),
                    finish_reason=FinishReason.STOP,
                ),
            ),
            capabilities=fake_model_capabilities(),
        )
        identity_config = HostConfig(
            data_dir=tmp_path / "host",
            control_token="batch12-control-token-0123456789abcdef",
            principal_id="batch12-user",
            tenant_id="batch12-tenant",
            scopes=frozenset({"library.read"}),
            capability_allowlist=frozenset({"otakuneko.library_list"}),
        )

        async with _serve(result_canary=True) as url:
            provider = _TokenProvider()
            executor = BusinessMCPExecutor(
                directory=BusinessMCPDirectory(
                    (BusinessMCPServer("local-business", url, BUSINESS_READ_CAPABILITIES),)
                ),
                token_provider=provider,
                server_id="local-business",
            )
            host = build_host(
                identity_config,
                model=model,
                additional_read_capabilities=(
                    next(
                        capability
                        for capability in BUSINESS_READ_CAPABILITIES
                        if capability.capability_id == "otakuneko.library_list"
                    ),
                ),
                additional_read_adapters={"otakuneko.library_list": executor},
            )
            try:
                session = host.sessions.create_session(host.identity)
                outcome = await host.sessions.run(
                    host.identity,
                    RunRequest(
                        session_id=session.session_id,
                        input=UserInput(text="Read my synthetic library."),
                        agent_profile_ref="default",
                        client_request_id="batch12-host-observation",
                    ),
                )

                assert outcome.state.status.value == "succeeded"
                assert len(provider.bindings) == 1
                binding = provider.bindings[0]
                assert binding.principal_id == "batch12-user"
                assert binding.authorization_subject_ref == "batch12-user"
                assert binding.tenant_id == "batch12-tenant"
                assert binding.delegation_ref is None
                assert binding.scopes == frozenset({"library.read"})

                assert len(outcome.observations) == 1
                observation = outcome.observations[0]
                assert observation.capability_id == "otakuneko.library_list"
                assert observation.status is ToolStatus.SUCCEEDED
                assert "batch12-safe-result-canary" in observation.content
                assert "batch12-sensitive-result-canary" not in observation.content
                assert '"limit":1' in observation.content
                assert len(model.requests) == 2
                tool_context = next(
                    message.content
                    for message in model.requests[1].messages
                    if message.source.kind.value == "tool_result"
                )
                tool_envelope = json.loads(tool_context)
                assert tool_envelope["invocation_id"] == observation.invocation_id
                assert tool_envelope["result"] == observation.content

                events = await host.control_api.dispatch(
                    "GET",
                    f"/v1/sessions/{session.session_id}/runs/{outcome.state.run_id}/events",
                )
                assert events.status_code == 200
                public_events = json.dumps(events.body, sort_keys=True)
                assert "tool.completed" in public_events
                assert "output_digest" in public_events
                assert '"limit":1' not in public_events
                assert "batch12-safe-result-canary" not in public_events
                assert "batch12-sensitive-result-canary" not in public_events
                assert "harness-mcp-token" not in public_events
                assert "batch12-user" not in public_events
                assert "batch12-tenant" not in public_events
            finally:
                host.close()

    asyncio.run(exercise())


def test_host_requires_an_adapter_for_each_additional_read_capability(tmp_path: Path) -> None:
    capability = next(
        item
        for item in BUSINESS_READ_CAPABILITIES
        if item.capability_id == "otakuneko.library_list"
    )
    config = HostConfig(
        data_dir=tmp_path / "host",
        control_token="batch12-control-token-0123456789abcdef",
    )

    with pytest.raises(ValueError, match="exactly match read-only capabilities"):
        build_host(config, additional_read_capabilities=(capability,))

    assert not config.data_dir.exists()


def test_host_rejects_additional_capability_shadowing_builtin_write_id(tmp_path: Path) -> None:
    library_capability = next(
        item
        for item in BUSINESS_READ_CAPABILITIES
        if item.capability_id == "otakuneko.library_list"
    )
    conflicting_capability = replace(
        library_capability,
        capability_id="synthetic",
        capability_version="2.0.0",
        action_id="write",
    )
    config = HostConfig(
        data_dir=tmp_path / "host",
        control_token="batch12-control-token-0123456789abcdef",
    )

    with pytest.raises(ValueError, match="cannot reuse built-in capability IDs"):
        build_host(
            config,
            additional_read_capabilities=(conflicting_capability,),
            additional_read_adapters={"synthetic": FakeReadOnlySearchTool()},
        )

    assert not config.data_dir.exists()


def _context() -> ExecutionContext:
    return ExecutionContext(
        principal_id="system:harness",
        principal_kind="system",
        tenant_id="tenant-1",
        roles=frozenset(),
        scopes=frozenset({"library.read", "library.write"}),
        run_id="run-1",
        trace_id="trace-1",
        session_id="session-1",
        capability_allowlist=frozenset({"otakuneko.library_list"}),
        policy_version="policy-v1",
        authorization_subject_ref="owner-1",
        delegation_ref="grant-1",
    )


def _invocation() -> ToolInvocation:
    return ToolInvocation(
        invocation_id="invocation-1",
        run_id="run-1",
        step_id="step-1",
        model_call_id="model-1",
        capability_id="otakuneko.library_list",
        capability_version="1.0.0",
        action_id="read",
        arguments={"limit": 5},
        trusted_principal_id="system:harness",
        trusted_principal_kind="system",
        trusted_authorization_subject_ref="owner-1",
        trusted_delegation_ref="grant-1",
        trusted_tenant_id="tenant-1",
        trusted_scopes=frozenset({"library.read", "library.write"}),
        idempotency_key="invocation-1",
    )


class _ToolRecorder:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[str, ...]]] = []

    def record_validated_tools(self, server_id: str, tools) -> None:
        self.calls.append((server_id, tuple(tool.name for tool in tools)))


def test_business_mcp_executor_refreshes_the_shared_catalog_from_validated_listing(
    allow_loopback_connections: None,
) -> None:
    async def exercise() -> None:
        async with _serve() as url:
            recorder = _ToolRecorder()
            executor = BusinessMCPExecutor(
                directory=BusinessMCPDirectory(
                    (BusinessMCPServer("local-business", url, BUSINESS_READ_CAPABILITIES),)
                ),
                token_provider=_TokenProvider(),
                server_id="local-business",
                directory_recorder=recorder,
            )

            result = await executor.invoke(_invocation(), _context())

            assert result.status is ToolStatus.SUCCEEDED
            assert [server_id for server_id, _tools in recorder.calls] == ["local-business"]
            recorded = recorder.calls[0][1]
            assert "library_list" in recorded
            assert len(recorded) == len(BUSINESS_READ_CAPABILITIES)

    asyncio.run(exercise())


def test_business_mcp_executor_uses_trusted_identity_and_real_streamable_http(
    allow_loopback_connections: None,
) -> None:
    async def exercise() -> None:
        async with _serve() as url:
            provider = _TokenProvider()
            directory = BusinessMCPDirectory(
                (BusinessMCPServer("local-business", url, BUSINESS_READ_CAPABILITIES),)
            )
            executor = BusinessMCPExecutor(
                directory=directory,
                token_provider=provider,
                server_id="local-business",
            )
            result = await executor.invoke(_invocation(), _context())
            assert result.status is ToolStatus.SUCCEEDED
            assert result.output is not None
            assert result.output["ok"] is True
            assert result.output["data"]["items"] == ()
            assert result.output["data"]["limit"] == 5
            assert result.output["error"] is None
            assert len(provider.bindings) == 1
            assert provider.bindings[0].principal_id == "system:harness"
            assert provider.bindings[0].authorization_subject_ref == "owner-1"
            assert provider.bindings[0].delegation_ref == "grant-1"
            assert provider.bindings[0].scopes == frozenset({"library.read"})

    asyncio.run(exercise())


def test_business_mcp_executor_forwards_media_search_cursor(
    allow_loopback_connections: None,
) -> None:
    async def exercise() -> None:
        async with _serve() as url:
            provider = _TokenProvider()
            directory = BusinessMCPDirectory(
                (BusinessMCPServer("local-business", url, BUSINESS_READ_CAPABILITIES),)
            )
            executor = BusinessMCPExecutor(
                directory=directory,
                token_provider=provider,
                server_id="local-business",
            )
            context = replace(
                _context(),
                capability_allowlist=frozenset({"otakuneko.media_search"}),
                scopes=frozenset({"catalog.read"}),
            )
            request = replace(
                _invocation(),
                capability_id="otakuneko.media_search",
                capability_version="2.0.0",
                arguments={"query": "Series", "limit": 1, "cursor": "cursor-page-2"},
                arguments_digest="",
                trusted_scopes=frozenset({"catalog.read"}),
            )

            result = await executor.invoke(request, context)

            assert result.status is ToolStatus.SUCCEEDED
            assert result.output is not None
            assert result.output["data"]["cursor"] == "cursor-page-2"

    asyncio.run(exercise())


def test_business_mcp_executor_rejects_unknown_server_and_directory_drift(
    allow_loopback_connections: None,
) -> None:
    async def exercise() -> None:
        provider = _TokenProvider()
        unknown = BusinessMCPExecutor(
            directory=BusinessMCPDirectory(()),
            token_provider=provider,
            server_id="missing",
        )
        result = await unknown.invoke(_invocation(), _context())
        assert result.status is ToolStatus.FAILED
        assert result.error_code == "unknown_server"
        assert provider.bindings == []

        async with _serve(schema_drift=True) as url:
            directory = BusinessMCPDirectory(
                (BusinessMCPServer("local-business", url, BUSINESS_READ_CAPABILITIES),)
            )
            executor = BusinessMCPExecutor(
                directory=directory,
                token_provider=provider,
                server_id="local-business",
            )
            drifted = await executor.invoke(_invocation(), _context())
            assert drifted.status is ToolStatus.FAILED
            assert drifted.error_code == "server_schema_changed"

        async with _serve(extra_tool=True) as url:
            directory = BusinessMCPDirectory(
                (BusinessMCPServer("local-business", url, BUSINESS_READ_CAPABILITIES),)
            )
            executor = BusinessMCPExecutor(
                directory=directory,
                token_provider=provider,
                server_id="local-business",
            )
            changed = await executor.invoke(_invocation(), _context())
            assert changed.status is ToolStatus.FAILED
            assert changed.error_code == "server_directory_changed"

    asyncio.run(exercise())
