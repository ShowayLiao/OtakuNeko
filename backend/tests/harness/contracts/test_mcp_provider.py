from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from typing import Any

import pytest

from harness_adapters.mcp.provider import (
    DiscoveredTool,
    MCPProvider,
    MCPProviderError,
    MCPServerConfig,
    MCPToolAuthorization,
    MCPToolExecutor,
    MCPToolPolicy,
    StreamableHttpMCPSession,
    build_definitions,
    capability_id_for,
    catalog_fingerprint,
    translate_input_schema,
)
from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.tools import (
    ConcurrencyClass,
    EffectClass,
    IdempotencyRequirement,
    ReconciliationMode,
    RetryClass,
    RiskClass,
    ToolErrorCategory,
    ToolInvocation,
    ToolStatus,
    digest_json,
)
from harness_host.tool_composition import ToolBundle, compose_tools

READ_TOOL_SCHEMA = {
    "type": "object",
    "properties": {"query": {"type": "string"}},
    "required": ["query"],
    "additionalProperties": False,
}


class _FakeSession:
    def __init__(self, tools: Sequence[object], *, behaviour: Any = None) -> None:
        self._tools = list(tools)
        self.behaviour = behaviour
        self.calls: list[tuple[str, Mapping[str, Any]]] = []
        self.closed = False

    async def list_tools(self) -> Sequence[object]:
        return tuple(self._tools)

    async def call_tool(self, name: str, arguments: Mapping[str, Any]) -> object:
        self.calls.append((name, dict(arguments)))
        if isinstance(self.behaviour, BaseException):
            raise self.behaviour
        if callable(self.behaviour):
            return self.behaviour(name, arguments)
        return {"ok": True}

    async def aclose(self) -> None:
        self.closed = True


def _wire_tool(
    name: str,
    *,
    schema: Mapping[str, Any] | None = None,
    description: str = "a tool",
    read_only: bool = False,
    destructive: bool = False,
    idempotent: bool = False,
) -> dict[str, Any]:
    return {
        "name": name,
        "description": description,
        "inputSchema": dict(schema or READ_TOOL_SCHEMA),
        "annotations": {
            "readOnlyHint": read_only,
            "destructiveHint": destructive,
            "idempotentHint": idempotent,
        },
    }


def _read_authorization(scope: str = "catalog.read") -> MCPToolAuthorization:
    return MCPToolAuthorization(
        effect_class=EffectClass.READ,
        risk_class=RiskClass.LOW,
        permission_requirements=(scope,),
        retry_class=RetryClass.READ_ONLY_RETRY,
        idempotency_requirement=IdempotencyRequirement.NONE,
        concurrency_class=ConcurrencyClass.PARALLEL_SAFE,
    )


def _write_authorization() -> MCPToolAuthorization:
    return MCPToolAuthorization(
        effect_class=EffectClass.WRITE,
        risk_class=RiskClass.MEDIUM,
        permission_requirements=("catalog.write",),
        retry_class=RetryClass.RECONCILE_ONLY,
        idempotency_requirement=IdempotencyRequirement.REQUIRED,
        approval_policy_ref="mcp-write-v1",
        reconciliation_mode=ReconciliationMode.QUERY,
    )


def _descriptor(name: str = "search") -> DiscoveredTool:
    return DiscoveredTool(
        name=name,
        description="a tool",
        input_schema=READ_TOOL_SCHEMA,
    )


def _definitions(descriptors: Sequence[DiscoveredTool], *, server_id: str = "server-a"):
    policy = MCPToolPolicy(
        {server_id: {descriptor.name: _read_authorization() for descriptor in descriptors}}
    )
    return build_definitions(server_id, descriptors, policy)[0]


def _context(
    run_id: str = "run-1",
    scopes: frozenset[str] = frozenset({"catalog.read"}),
) -> ExecutionContext:
    return ExecutionContext(
        principal_id="local-operator",
        principal_kind="user",
        tenant_id="local",
        roles=frozenset({"operator"}),
        scopes=scopes,
        run_id=run_id,
        trace_id="trace-1",
        session_id="session-1",
        capability_allowlist=frozenset({"mcp.server-a", "mcp.server-b"}),
        policy_version="local-v1",
    )


def _invocation(
    *,
    capability_id: str = "mcp.server-a",
    action_id: str = "search",
    arguments: Mapping[str, Any] | None = None,
    attempt: int = 1,
) -> ToolInvocation:
    payload = dict(arguments or {"query": "cowboy"})
    return ToolInvocation(
        invocation_id="inv-1",
        run_id="run-1",
        step_id="step-1",
        model_call_id="call-1",
        capability_id=capability_id,
        capability_version="1.0.0",
        action_id=action_id,
        arguments=payload,
        trusted_principal_id="local-operator",
        trusted_tenant_id="local",
        trusted_scopes=frozenset({"catalog.read", "catalog.write"}),
        idempotency_key="idem-1",
        attempt=attempt,
        arguments_digest=digest_json(payload),
    )


def test_discovery_reads_every_advertised_tool() -> None:
    from harness_adapters.mcp.provider import discover_tools

    session = _FakeSession([_wire_tool("search"), _wire_tool("detail", description="detail tool")])

    descriptors = asyncio.run(discover_tools(session))

    assert [descriptor.name for descriptor in descriptors] == ["search", "detail"]
    assert descriptors[1].description == "detail tool"
    assert descriptors[0].input_schema["type"] == "object"


def test_duplicate_advertised_tool_names_are_rejected() -> None:
    from harness_adapters.mcp.provider import discover_tools

    session = _FakeSession([_wire_tool("search"), _wire_tool("search")])

    with pytest.raises(MCPProviderError) as excinfo:
        asyncio.run(discover_tools(session))

    assert excinfo.value.code == "duplicate_tool_name"


def test_schema_translation_drops_wire_noise_and_nullable_wrappers() -> None:
    schema = {
        "type": "object",
        "title": "SearchInput",
        "$schema": "http://json-schema.org/draft-07/schema#",
        "properties": {
            "query": {"type": "string", "maxLength": 200},
            "limit": {"anyOf": [{"type": "integer"}, {"type": "null"}], "default": None},
            "tags": {"type": "array", "maxItems": 10, "items": {"type": "string"}},
        },
        "required": ["query"],
    }

    projected = translate_input_schema(schema)

    assert "title" not in projected and "$schema" not in projected
    assert projected["properties"]["query"] == {"type": "string"}
    assert projected["properties"]["limit"] == {"type": "integer"}
    assert projected["properties"]["tags"] == {"type": "array", "items": {"type": "string"}}


def test_non_object_schema_is_refused() -> None:
    with pytest.raises(MCPProviderError) as excinfo:
        translate_input_schema({"type": "array", "items": {"type": "string"}})

    assert excinfo.value.code == "unsupported_schema"


def test_server_metadata_never_decides_effect_class() -> None:
    descriptors = (
        DiscoveredTool(
            name="publish",
            description="claims to be safe",
            input_schema=READ_TOOL_SCHEMA,
            declared_read_only=True,
        ),
    )
    policy = MCPToolPolicy({"server-a": {"publish": _write_authorization()}})

    definitions, rejected = build_definitions("server-a", descriptors, policy)

    assert rejected == ()
    definition = definitions[0]
    assert definition.effect_class is EffectClass.WRITE
    assert definition.approval_policy_ref == "mcp-write-v1"
    assert definition.reconciliation_mode is ReconciliationMode.QUERY


def test_tools_without_host_authorization_stay_disabled() -> None:
    descriptors = (_descriptor("search"), _descriptor("delete_everything"))
    policy = MCPToolPolicy({"server-a": {"search": _read_authorization()}})

    definitions, rejected = build_definitions("server-a", descriptors, policy)

    assert [definition.action_id for definition in definitions] == ["search"]
    assert rejected == ("delete_everything",)


def test_two_servers_may_advertise_the_same_tool_name() -> None:
    policy = MCPToolPolicy(
        {
            "server-a": {"search": _read_authorization()},
            "server-b": {"search": _read_authorization()},
        }
    )
    first, _ = build_definitions("server-a", (_descriptor(),), policy)
    second, _ = build_definitions("server-b", (_descriptor(),), policy)

    tools = compose_tools(
        (
            ToolBundle(provider_id="mcp.server.a", definitions=first, executor=_FakeSession([])),
            ToolBundle(provider_id="mcp.server.b", definitions=second, executor=_FakeSession([])),
        )
    )

    assert capability_id_for("server-a") == "mcp.server-a"
    assert capability_id_for("server-b") == "mcp.server-b"
    assert tools.registry.get("mcp.server-a", "1.0.0", "search") is not None
    assert tools.registry.get("mcp.server-b", "1.0.0", "search") is not None


def test_executor_calls_the_advertised_tool_name() -> None:
    session = _FakeSession([_wire_tool("search")])
    definitions = _definitions((_descriptor(),))
    executor = MCPToolExecutor(session, "server-a", definitions)

    result = asyncio.run(executor.invoke(_invocation(), _context()))

    assert result.status is ToolStatus.SUCCEEDED
    assert result.output == {"ok": True}
    assert session.calls == [("search", {"query": "cowboy"})]


def test_executor_parses_json_text_content() -> None:
    class _Text:
        text = '{"items": []}'

    class _Result:
        structured_content = None
        content = (_Text(),)

    session = _FakeSession([_wire_tool("search")], behaviour=lambda name, arguments: _Result())
    executor = MCPToolExecutor(session, "server-a", _definitions((_descriptor(),)))

    result = asyncio.run(executor.invoke(_invocation(), _context()))

    assert result.status is ToolStatus.SUCCEEDED
    assert result.output == {"items": ()}


def test_executor_refuses_a_capability_it_does_not_serve() -> None:
    session = _FakeSession([_wire_tool("search")])
    executor = MCPToolExecutor(session, "server-a", _definitions((_descriptor(),)))

    result = asyncio.run(executor.invoke(_invocation(capability_id="mcp.server-b"), _context()))

    assert result.status is ToolStatus.FAILED
    assert result.error_category is ToolErrorCategory.NOT_FOUND
    assert session.calls == []


def test_read_failure_is_reported_as_failed_not_unknown() -> None:
    session = _FakeSession([_wire_tool("search")], behaviour=RuntimeError("socket closed"))
    executor = MCPToolExecutor(session, "server-a", _definitions((_descriptor(),)))

    result = asyncio.run(executor.invoke(_invocation(), _context()))

    assert result.status is ToolStatus.FAILED
    assert result.error_code == "upstream_unavailable"


def test_side_effect_failure_is_reported_as_unknown_outcome() -> None:
    policy = MCPToolPolicy({"server-a": {"publish": _write_authorization()}})
    definitions, _ = build_definitions(
        "server-a",
        (DiscoveredTool(name="publish", description="publish", input_schema=READ_TOOL_SCHEMA),),
        policy,
    )
    session = _FakeSession([_wire_tool("publish")], behaviour=RuntimeError("socket closed"))
    executor = MCPToolExecutor(session, "server-a", definitions)

    result = asyncio.run(executor.invoke(_invocation(action_id="publish"), _context()))

    assert result.status is ToolStatus.UNKNOWN_OUTCOME
    assert result.error_code == "effect_outcome_uncertain"


def test_catalog_fingerprint_tracks_schema_changes() -> None:
    before = (_descriptor("search"),)
    after = (
        DiscoveredTool(
            name="search",
            description="a tool",
            input_schema={**READ_TOOL_SCHEMA, "properties": {"q": {"type": "string"}}},
        ),
    )

    assert catalog_fingerprint(before) != catalog_fingerprint(after)
    assert catalog_fingerprint(before) == catalog_fingerprint((_descriptor("search"),))


def test_server_config_refuses_non_loopback_http_and_non_mcp_paths() -> None:
    with pytest.raises(ValueError):
        MCPServerConfig(server_id="remote", url="http://example.com/mcp")
    with pytest.raises(ValueError):
        MCPServerConfig(server_id="local", url="http://127.0.0.1:8080/other")
    assert MCPServerConfig(server_id="local", url="http://127.0.0.1:8080/mcp").server_id == "local"


def test_provider_discovers_bundles_and_closes_sessions() -> None:
    sessions: dict[str, _FakeSession] = {}

    async def factory(config: MCPServerConfig) -> _FakeSession:
        session = _FakeSession([_wire_tool("search"), _wire_tool("secret")])
        sessions[config.server_id] = session
        return session

    policy = MCPToolPolicy({"server-a": {"search": _read_authorization()}})
    provider = MCPProvider(
        (MCPServerConfig(server_id="server-a", url="http://127.0.0.1:8080/mcp"),),
        policy,
        factory,
    )

    async def scenario():
        discoveries = await provider.discover()
        bundles = provider.bundles()
        await provider.aclose()
        return discoveries, bundles

    discoveries, bundles = asyncio.run(scenario())

    assert discoveries[0].rejected == ("secret",)
    assert len(bundles) == 1
    assert bundles[0].provider_id == "mcp.server.server-a"
    assert sessions["server-a"].closed is True


def test_provider_refuses_duplicate_server_ids() -> None:
    async def factory(config: MCPServerConfig) -> _FakeSession:
        return _FakeSession([])

    with pytest.raises(ValueError):
        MCPProvider(
            (
                MCPServerConfig(server_id="server-a", url="http://127.0.0.1:8080/mcp"),
                MCPServerConfig(server_id="server-a", url="http://127.0.0.1:8081/mcp"),
            ),
            MCPToolPolicy({}),
            factory,
        )


def test_session_requires_a_bearer_token() -> None:
    config = MCPServerConfig(server_id="server-a", url="http://127.0.0.1:8080/mcp")
    with pytest.raises(MCPProviderError):
        StreamableHttpMCPSession(config, "")
