"""Integration tests for the derived MCP catalog, run snapshots and policy gate."""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.tools import (
    CapabilityDefinition,
    EffectClass,
    IdempotencyRequirement,
    RetryClass,
    RiskClass,
)
from otakuneko_backend.mcp.catalog_service import (
    MCP_APPROVAL_POLICY_REF,
    McpCatalogService,
)
from otakuneko_backend.mcp.credentials import CredentialCipher, CredentialStore
from otakuneko_backend.mcp.ids import (
    canonical_tool_descriptor,
    capability_version_for_revision,
    descriptor_digest,
    mcp_capability_id,
)
from otakuneko_backend.mcp.registration_store import (
    McpServerRecord,
    McpToolRecord,
    RegistrationStore,
)
from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_infrastructure.repository_sets import SqliteRepositorySet

OWNER = "user-owner"
SERVER_ID = "srv-alpha"
NOW = "2026-11-23T06:00:00+00:00"


def _run(coro: Coroutine[Any, Any, None]) -> None:
    asyncio.run(coro)


def _context(
    run_id: str,
    *,
    allowlist: frozenset[str] = frozenset({"mcp_*"}),
) -> ExecutionContext:
    return ExecutionContext(
        principal_id=OWNER,
        principal_kind="user",
        tenant_id="tenant-1",
        roles=frozenset(),
        scopes=frozenset({"catalog.read"}),
        run_id=run_id,
        trace_id=f"trace-{run_id}",
        session_id="session-1",
        capability_allowlist=allowlist,
        policy_version="policy-v1",
        authorization_subject_ref=OWNER,
    )


def _server(
    *,
    server_id: str = SERVER_ID,
    enabled: bool = True,
    status: str = "available",
    auth_type: str = "none",
    credential_ref: str | None = None,
    last_checked_at: str | None = NOW,
    timeout_seconds: float = 10.0,
) -> McpServerRecord:
    return McpServerRecord(
        server_id=server_id,
        owner_id=OWNER,
        display_name="Alpha MCP",
        endpoint="http://127.0.0.1:9/mcp",
        transport="streamable_http",
        auth_type=auth_type,
        credential_ref=credential_ref,
        header_names=(),
        auth_status="configured" if auth_type != "none" else "not_configured",
        enabled=enabled,
        status=status,
        timeout_seconds=timeout_seconds,
        config_revision=1,
        discovery_revision=1,
        last_error_code=None,
        last_checked_at=last_checked_at,
        last_success_at=NOW if status == "available" else None,
        created_at=NOW,
        updated_at=NOW,
    )


def _tool(
    name: str,
    *,
    server_id: str = SERVER_ID,
    revision: int = 1,
    description: str = "echo back",
    title: str | None = None,
    schema: Mapping[str, Any] | None = None,
    read_only_hint: bool | None = None,
) -> McpToolRecord:
    input_schema: dict[str, Any] = dict(
        schema or {"type": "object", "properties": {"text": {"type": "string"}}}
    )
    descriptor = canonical_tool_descriptor(
        name=name,
        title=title,
        description=description,
        input_schema=input_schema,
        read_only_hint=read_only_hint,
    )
    return McpToolRecord(
        server_id=server_id,
        tool_name=name,
        revision=revision,
        capability_id=mcp_capability_id(server_id, name),
        capability_version=capability_version_for_revision(revision),
        descriptor_hash=descriptor_digest(descriptor),
        title=title,
        description=description,
        input_schema=input_schema,
        read_only_hint=read_only_hint,
        descriptor=descriptor,
        discovered_at=NOW,
        is_current=True,
    )


class _UnusedResolver:
    async def resolve_mcp_call(self, invocation: Any, context: Any) -> Any:
        raise AssertionError("resolver must not be reached through catalog.invoke")


class _Harness:
    def __init__(self, tmp_path: Any) -> None:
        self.database = SqliteDatabase(tmp_path / "business.sqlite3")
        SqliteRepositorySet(self.database).migrate()
        self.credentials = CredentialStore(self.database, CredentialCipher(key=b"k" * 32))
        self.store = RegistrationStore(self.database, credentials=self.credentials)
        self.refreshed: list[tuple[str, str]] = []

        async def _refresh(server_id: str, owner_id: str) -> None:
            self.refreshed.append((server_id, owner_id))

        from harness_adapters.business.remote_executor import RemoteMcpToolExecutor

        self.executor = RemoteMcpToolExecutor(_UnusedResolver())
        self.catalog = McpCatalogService(
            store=self.store,
            credentials=self.credentials,
            executor=self.executor,
            refresh=_refresh,
        )

    def seed(
        self,
        *tools: McpToolRecord,
        credential_payload: Mapping[str, Any] | None = None,
        **server_kwargs: Any,
    ) -> McpServerRecord:
        extra: dict[str, Any] = {}
        if credential_payload is not None:
            extra["credential_payload"] = credential_payload
        return self.store.create_server(_server(**server_kwargs), tools=tools, **extra)


@pytest.fixture()
def harness(tmp_path: Any) -> _Harness:
    return _Harness(tmp_path)


def _definitions(
    catalog: McpCatalogService, context: ExecutionContext
) -> tuple[CapabilityDefinition, ...]:
    return catalog.visible_definitions(context)


def test_visible_definitions_expose_conservative_third_party_metadata(
    harness: _Harness,
) -> None:
    harness.seed(_tool("echo"), _tool("search", title="Search"))
    context = _context("run-1")

    definitions = _definitions(harness.catalog, context)

    assert [definition.capability_id for definition in definitions] == [
        mcp_capability_id(SERVER_ID, "echo"),
        mcp_capability_id(SERVER_ID, "search"),
    ]
    definition = definitions[0]
    assert definition.capability_version == "1.0.1"
    assert definition.action_id == "call"
    assert definition.effect_class is EffectClass.EXTERNAL_SIDE_EFFECT
    assert definition.risk_class is RiskClass.HIGH
    assert definition.retry_class is RetryClass.NO_RETRY
    assert definition.idempotency_requirement is IdempotencyRequirement.REQUIRED
    assert definition.approval_policy_ref == MCP_APPROVAL_POLICY_REF
    assert definition.timeout_seconds == 10.0
    assert definition.output_schema == {"type": "object"}
    assert "untrusted" in definition.description
    # The exact triple resolves the same definition the run snapshot pinned.
    resolved = harness.catalog.get_definition(
        definition.capability_id, definition.capability_version, "call"
    )
    assert resolved == definition
    assert (
        harness.catalog.get_definition(
            definition.capability_id, definition.capability_version, "write"
        )
        is None
    )
    assert harness.catalog.get_definition(definition.capability_id, "2.0.0", "call") is None
    snapshot = harness.store.load_run_snapshot("run-1")
    assert snapshot is not None
    assert snapshot["schema_version"] == "mcp-run-tool-snapshot-v1"
    assert len(snapshot["tools"]) == 2


def test_capability_grant_filters_visible_tools(harness: _Harness) -> None:
    first = _tool("echo")
    second = _tool("search")
    harness.seed(first, second)

    only_first = _context("run-2", allowlist=frozenset({first.capability_id}))
    definitions = _definitions(harness.catalog, only_first)

    assert [definition.capability_id for definition in definitions] == [first.capability_id]
    assert harness.catalog.current_capability_ids(OWNER) == frozenset(
        {first.capability_id, second.capability_id}
    )


def test_run_snapshot_stays_fixed_when_catalog_grows(harness: _Harness) -> None:
    harness.seed(_tool("echo"))
    old_context = _context("run-old")
    old_definitions = _definitions(harness.catalog, old_context)
    assert [definition.capability_id for definition in old_definitions] == [
        mcp_capability_id(SERVER_ID, "echo")
    ]

    harness.store.replace_discovery(
        SERVER_ID,
        tools=(_tool("echo"), _tool("search")),
        status="available",
        now="2026-11-23T06:05:00+00:00",
    )

    assert [
        definition.capability_id for definition in _definitions(harness.catalog, old_context)
    ] == [mcp_capability_id(SERVER_ID, "echo")]
    new_definitions = _definitions(harness.catalog, _context("run-new"))
    assert [definition.capability_id for definition in new_definitions] == [
        mcp_capability_id(SERVER_ID, "echo"),
        mcp_capability_id(SERVER_ID, "search"),
    ]


def test_empty_namespace_run_stays_empty_after_tools_appear(harness: _Harness) -> None:
    harness.seed()
    empty_context = _context("run-empty")
    assert _definitions(harness.catalog, empty_context) == ()

    harness.store.replace_discovery(SERVER_ID, tools=(_tool("echo"),), status="available")

    assert _definitions(harness.catalog, empty_context) == ()
    assert len(_definitions(harness.catalog, _context("run-after"))) == 1


def test_changed_descriptor_bumps_revision_and_blocks_old_definition(
    harness: _Harness,
) -> None:
    harness.seed(_tool("echo", description="echo back"))
    old_definition = _definitions(harness.catalog, _context("run-old"))[0]

    harness.store.replace_discovery(
        SERVER_ID,
        tools=(_tool("echo", description="echo back loudly"),),
        status="available",
    )

    assert (
        harness.catalog.blocking_reason(old_definition, _context("run-old"))
        == "tool_definition_changed"
    )
    new_definition = _definitions(harness.catalog, _context("run-new"))[0]
    assert new_definition.capability_version == "1.0.2"
    assert new_definition.capability_id == old_definition.capability_id
    # The historical revision stays resolvable so an old run can be rebuilt.
    assert (
        harness.catalog.get_definition(old_definition.capability_id, "1.0.1", "call")
        == old_definition
    )


def test_removed_tool_is_blocked_and_invisible_for_new_runs(harness: _Harness) -> None:
    harness.seed(_tool("echo"), _tool("search"))
    old_definitions = _definitions(harness.catalog, _context("run-old"))
    removed = next(
        definition
        for definition in old_definitions
        if definition.capability_id == mcp_capability_id(SERVER_ID, "search")
    )

    harness.store.replace_discovery(SERVER_ID, tools=(_tool("echo"),), status="available")

    assert harness.catalog.blocking_reason(removed, _context("run-old")) == "tool_removed"
    new_definitions = _definitions(harness.catalog, _context("run-new"))
    assert [definition.capability_id for definition in new_definitions] == [
        mcp_capability_id(SERVER_ID, "echo")
    ]


def test_disabled_and_degraded_servers_block_execution(harness: _Harness) -> None:
    harness.seed(_tool("echo"))
    definition = _definitions(harness.catalog, _context("run-1"))[0]

    harness.store.update_server(SERVER_ID, fields={"enabled": False}, expected_config_revision=1)
    assert harness.catalog.blocking_reason(definition, _context("run-1")) == "tool_server_disabled"
    assert _definitions(harness.catalog, _context("run-2")) == ()

    harness.store.update_server(SERVER_ID, fields={"enabled": True}, expected_config_revision=2)
    harness.store.set_health(
        SERVER_ID,
        status="degraded",
        auth_status="configured",
        error_code="network_error",
        checked_at=NOW,
        success_at=None,
    )
    assert harness.catalog.blocking_reason(definition, _context("run-1")) == "tool_server_degraded"


def test_deleted_server_removes_tool_availability(harness: _Harness) -> None:
    harness.seed(_tool("echo"))
    harness.store.delete_server(SERVER_ID)

    assert _definitions(harness.catalog, _context("run-1")) == ()
    assert harness.catalog.current_capability_ids(OWNER) == frozenset()


def test_resolve_mcp_call_returns_resolved_auth_and_rejects_changed_definition(
    harness: _Harness,
) -> None:
    harness.seed(
        _tool("echo"),
        auth_type="bearer",
        credential_payload={"kind": "bearer", "token": "secret-token"},
    )
    definition = _definitions(harness.catalog, _context("run-1"))[0]
    invocation = _invocation(definition)

    async def _resolve() -> Any:
        return await harness.catalog.resolve_mcp_call(invocation, _context("run-1"))

    call = asyncio.run(_resolve())
    assert call.server_id == SERVER_ID
    assert call.tool_name == "echo"
    assert call.auth.bearer_token == "secret-token"
    record = harness.store.current_tools(server_id=SERVER_ID)[0]
    assert call.expected_descriptor_hash == record.descriptor_hash
    assert call.timeout_seconds == 10.0

    harness.store.replace_discovery(
        SERVER_ID, tools=(_tool("echo", description="changed"),), status="available"
    )

    with pytest.raises(Exception) as raised:
        asyncio.run(_resolve())
    assert getattr(raised.value, "code", None) == "tool_definition_changed"


def test_refresh_due_skips_fresh_and_disabled_servers(harness: _Harness) -> None:
    harness.seed(_tool("echo"))
    harness.store.create_server(_server(server_id="srv-stale", last_checked_at=None), tools=())
    harness.store.create_server(
        _server(server_id="srv-disabled", enabled=False, last_checked_at=None), tools=()
    )

    stale_catalog = McpCatalogService(
        store=harness.store,
        credentials=harness.credentials,
        executor=harness.executor,
        clock=lambda: datetime(2026, 11, 23, 6, 2, tzinfo=UTC),
        ttl_seconds=timedelta(minutes=5).total_seconds(),
        refresh=harness.catalog._refresh,  # type: ignore[attr-defined]
    )

    _run(stale_catalog.refresh_due())

    assert harness.refreshed == [("srv-stale", OWNER)]


def _invocation(definition: CapabilityDefinition) -> Any:
    from harness_core.contracts.tools import ToolInvocation

    return ToolInvocation(
        invocation_id="invocation-1",
        run_id="run-1",
        step_id="step-1",
        model_call_id="model-call-1",
        capability_id=definition.capability_id,
        capability_version=definition.capability_version,
        action_id=definition.action_id,
        arguments={},
        trusted_principal_id=OWNER,
        trusted_tenant_id="tenant-1",
        trusted_scopes=frozenset({"catalog.read"}),
        idempotency_key="idem-1",
        trusted_authorization_subject_ref=OWNER,
    )
