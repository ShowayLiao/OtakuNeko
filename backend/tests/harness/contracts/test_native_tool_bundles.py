"""Contract tests for the shipped native/business tool bundles.

The unified registration model must be able to wrap the existing adapters
without any change to their business logic, and the wrapper must preserve the
security metadata Core relies on (effect class, approval policy, scopes).
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from harness_adapters.business.bundles import (
    BUSINESS_MCP_PROVIDER_PREFIX,
    business_provider_id,
    business_read_bundles,
)
from harness_adapters.business.client import BusinessMCPDirectory, BusinessMCPServer
from harness_adapters.business.definitions import (
    BUSINESS_READ_CAPABILITIES,
    BUSINESS_SYNC_CAPABILITIES,
    BUSINESS_WRITE_CAPABILITIES,
    BUSINESS_WRITE_CAPABILITY_IDS,
    MEDIA_MCP_CAPABILITIES,
)
from harness_adapters.business.identity_mapping import MCPIdentityBinding
from harness_adapters.personal_memory import (
    PERSONAL_MEMORY_PROPOSE_CAPABILITY_ID,
    PERSONAL_MEMORY_PROVIDER_ID,
    personal_memory_proposal_bundle,
)
from harness_core.contracts.tools import EffectClass, ReconciliationMode, RiskClass
from harness_core.policy.approval import requires_human_approval
from harness_host.tool_composition import compose_tools


class _StubTokenProvider:
    async def token_for(self, identity: MCPIdentityBinding) -> str:
        return "fixture-token"


class _StubSyncReconciler:
    async def query_outcome(self, invocation: Any, context: Any) -> Any:
        raise AssertionError("composition must not call the reconciler")


class _StubWriteReconciler:
    def __init__(self) -> None:
        self.capability_ids: list[str] = []

    async def query_outcome(self, invocation: Any, context: Any) -> Any:
        self.capability_ids.append(invocation.capability_id)
        return "queried"


class _StubPersonalMemoryService:
    async def propose(self, **_kwargs: Any) -> dict[str, Any]:  # pragma: no cover - not invoked
        raise AssertionError("composition must not call the service")


def _directory(*server_ids: str) -> BusinessMCPDirectory:
    return BusinessMCPDirectory(
        tuple(
            BusinessMCPServer(
                server_id,
                f"http://127.0.0.1:9{index}/mcp",
                BUSINESS_READ_CAPABILITIES,
            )
            for index, server_id in enumerate(server_ids)
        )
    )


def test_personal_memory_bundle_registers_through_composition() -> None:
    bundle = personal_memory_proposal_bundle(_StubPersonalMemoryService())  # type: ignore[arg-type]
    tools = compose_tools((bundle,))

    definition = tools.registry.get(
        PERSONAL_MEMORY_PROPOSE_CAPABILITY_ID,
        "1.0.0",
        "propose",
    )

    assert definition is not None
    assert definition.approval_policy_ref == "personal-memory-proposal-v1"
    assert requires_human_approval(definition) is True
    assert bundle.provider_id == PERSONAL_MEMORY_PROVIDER_ID
    assert tools.catalog.provider_bindings[
        f"{PERSONAL_MEMORY_PROPOSE_CAPABILITY_ID}@1.0.0/propose"
    ].startswith(f"{PERSONAL_MEMORY_PROVIDER_ID}:")


def test_business_directory_bundles_one_provider_per_server() -> None:
    bundles = business_read_bundles(_directory("alpha"), _StubTokenProvider())

    assert [bundle.provider_id for bundle in bundles] == [business_provider_id("alpha")]
    assert bundles[0].provider_id.startswith(f"{BUSINESS_MCP_PROVIDER_PREFIX}.")
    tools = compose_tools(bundles)
    assert {entry.capability_id for entry in tools.catalog.entries} == {
        definition.capability_id for definition in BUSINESS_READ_CAPABILITIES
    }


def test_two_servers_exposing_the_same_capability_do_not_compose() -> None:
    bundles = business_read_bundles(_directory("alpha", "beta"), _StubTokenProvider())

    with pytest.raises(ValueError, match="duplicate capability definition"):
        compose_tools(bundles)


def test_business_server_without_read_capability_is_rejected() -> None:
    directory = BusinessMCPDirectory((BusinessMCPServer("empty", "http://127.0.0.1:9/mcp", ()),))

    with pytest.raises(ValueError, match="exposes no capability"):
        business_read_bundles(directory, _StubTokenProvider())


def test_library_sync_preview_is_read_only_and_apply_requires_approval() -> None:
    definitions = {item.capability_id: item for item in BUSINESS_SYNC_CAPABILITIES}
    preview = definitions["otakuneko.library_sync_preview"]
    apply = definitions["otakuneko.library_sync_apply"]

    assert preview.effect_class is EffectClass.READ
    assert preview.risk_class is RiskClass.LOW
    assert preview.permission_requirements == ("library.sync.preview",)
    assert preview.approval_policy_ref is None
    assert requires_human_approval(preview) is False
    # The signed-in binding is resolved server-side; the model never supplies an ID.
    assert tuple(preview.input_schema["required"]) == ("request_key",)
    assert "binding_id" not in preview.input_schema["properties"]

    assert apply.effect_class is EffectClass.WRITE
    assert apply.risk_class is RiskClass.HIGH
    assert apply.permission_requirements == ("library.sync.apply",)
    assert apply.approval_policy_ref == "library-sync-apply-v1"
    assert apply.reconciliation_mode is ReconciliationMode.QUERY
    assert requires_human_approval(apply) is True


def test_media_server_bundles_include_the_library_sync_capabilities() -> None:
    directory = BusinessMCPDirectory(
        (BusinessMCPServer("otakuneko-media", "http://127.0.0.1:9/mcp", MEDIA_MCP_CAPABILITIES),)
    )

    sync_reconciler = _StubSyncReconciler()
    write_reconciler = _StubWriteReconciler()
    bundles = business_read_bundles(
        directory,
        _StubTokenProvider(),
        sync_reconciler=sync_reconciler,
        write_reconciler=write_reconciler,
    )
    tools = compose_tools(bundles)

    assert {entry.capability_id for entry in tools.catalog.entries} == {
        definition.capability_id for definition in MEDIA_MCP_CAPABILITIES
    }
    # The timed-out apply is resolved by querying the receipt under its request key;
    # an unresolved local write is resolved by its own receipt reconciler.
    assert bundles[0].reconciler is not None
    circular = SimpleNamespace(capability_id="otakuneko.calendar_create", invocation_id="inv-1")
    assert asyncio.run(bundles[0].reconciler.query_outcome(circular, None)) == "queried"  # type: ignore[union-attr]
    sync_apply = SimpleNamespace(
        capability_id="otakuneko.library_sync_apply", invocation_id="inv-2"
    )
    with pytest.raises(AssertionError):
        asyncio.run(bundles[0].reconciler.query_outcome(sync_apply, None))  # type: ignore[union-attr]


def test_media_server_requires_a_reconciler_for_its_writes() -> None:
    directory = BusinessMCPDirectory(
        (BusinessMCPServer("otakuneko-media", "http://127.0.0.1:9/mcp", MEDIA_MCP_CAPABILITIES),)
    )

    with pytest.raises(ValueError, match="needs a reconciler"):
        business_read_bundles(
            directory, _StubTokenProvider(), sync_reconciler=_StubSyncReconciler()
        )


def test_local_writes_declare_query_reconciliation() -> None:
    definitions = {item.capability_id: item for item in BUSINESS_WRITE_CAPABILITIES}

    assert set(definitions) == set(BUSINESS_WRITE_CAPABILITY_IDS)
    for definition in definitions.values():
        assert definition.effect_class is EffectClass.WRITE
        assert definition.reconciliation_mode is ReconciliationMode.QUERY
