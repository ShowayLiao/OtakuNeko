"""Unified tool registration: one declaration binds definition and executor."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import replace

import pytest

from harness_adapters.business.definitions import BUSINESS_READ_CAPABILITIES
from harness_adapters.fakes.side_effects import SQLiteSideEffectTool
from harness_adapters.fakes.tools import FAKE_SEARCH_CAPABILITY, FakeReadOnlySearchTool
from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.reconciliation import (
    ReconciliationObservation,
    ReconciliationOutcome,
)
from harness_core.contracts.tools import (
    CapabilityDefinition,
    ConcurrencyClass,
    EffectClass,
    IdempotencyRequirement,
    ReconciliationMode,
    RetryClass,
    RiskClass,
    ToolInvocation,
    ToolResult,
    ToolStatus,
)
from harness_core.tools.ask_user import (
    ASK_USER_CAPABILITY_ID,
    ASK_USER_CAPABILITY_VERSION,
    ask_user_definition,
)
from harness_host.tool_composition import (
    ComposedTools,
    DeferredToolExecutor,
    ToolBundle,
    ToolCatalogSnapshot,
    ToolCompositionError,
    compose_tools,
    definition_fingerprint,
)


class _RecordingExecutor:
    def __init__(self) -> None:
        self.invocations: list[ToolInvocation] = []

    async def invoke(
        self,
        invocation: ToolInvocation,
        context: ExecutionContext,
    ) -> ToolResult:
        del context
        self.invocations.append(invocation)
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            attempt=invocation.attempt,
            output={"count": len(self.invocations)},
        )


class _RecordingReconciler:
    def __init__(self) -> None:
        self.queried: list[str] = []

    async def query_outcome(
        self,
        invocation: ToolInvocation,
        context: ExecutionContext,
    ) -> ReconciliationObservation:
        del context
        self.queried.append(invocation.invocation_id)
        return ReconciliationObservation(
            invocation_id=invocation.invocation_id,
            outcome=ReconciliationOutcome.CONFIRMED_SUCCEEDED,
            output={"count": 1},
        )


def _definition(
    capability_id: str,
    *,
    action_id: str = "read",
    version: str = "1.0.0",
    effect_class: EffectClass = EffectClass.READ,
    retry_class: RetryClass | None = None,
    reconciliation_mode: ReconciliationMode = ReconciliationMode.MANUAL,
) -> CapabilityDefinition:
    effective_retry = retry_class or (
        RetryClass.READ_ONLY_RETRY if effect_class is EffectClass.READ else RetryClass.NO_RETRY
    )
    return CapabilityDefinition(
        capability_id=capability_id,
        capability_version=version,
        action_id=action_id,
        description=f"Test capability {capability_id}.",
        input_schema={"type": "object", "properties": {}, "additionalProperties": False},
        output_schema={"type": "object", "properties": {"count": {"type": "integer"}}},
        effect_class=effect_class,
        risk_class=RiskClass.LOW,
        permission_requirements=(),
        timeout_seconds=5.0,
        retry_class=effective_retry,
        idempotency_requirement=(
            IdempotencyRequirement.NONE
            if effect_class is EffectClass.READ
            else IdempotencyRequirement.REQUIRED
        ),
        concurrency_class=ConcurrencyClass.PARALLEL_SAFE,
        reconciliation_mode=reconciliation_mode,
    )


def _context(capability_ids: frozenset[str]) -> ExecutionContext:
    return ExecutionContext(
        principal_id="system:harness",
        principal_kind="system",
        tenant_id="tenant-1",
        roles=frozenset(),
        scopes=frozenset(),
        run_id="run-1",
        trace_id="trace-1",
        session_id="session-1",
        capability_allowlist=capability_ids,
        policy_version="policy-v1",
    )


def _invocation(definition: CapabilityDefinition) -> ToolInvocation:
    return ToolInvocation(
        invocation_id="invocation-1",
        run_id="run-1",
        step_id="step-1",
        model_call_id="model-1",
        capability_id=definition.capability_id,
        capability_version=definition.capability_version,
        action_id=definition.action_id,
        arguments={},
        trusted_principal_id="system:harness",
        trusted_tenant_id="tenant-1",
        trusted_scopes=frozenset(),
        idempotency_key="invocation-1",
    )


def _invoke(tools: ComposedTools, definition: CapabilityDefinition) -> ToolResult:
    return asyncio.run(tools.executor.invoke(_invocation(definition), _context(frozenset())))


def test_single_bundle_registers_definition_and_executor_atomically() -> None:
    executor = _RecordingExecutor()
    definition = _definition("anime.test")
    tools = compose_tools(
        (ToolBundle(provider_id="native.test", definitions=(definition,), executor=executor),)
    )

    assert tools.registry.get("anime.test", "1.0.0", "read") is definition
    assert tools.registry.list_visible(_context(frozenset({"anime.test"})))[0].capability_id == (
        "anime.test"
    )
    result = _invoke(tools, definition)
    assert result.status is ToolStatus.SUCCEEDED
    assert len(executor.invocations) == 1
    assert tools.catalog.entries[0].provider_id == "native.test"
    assert tools.catalog.fingerprints["anime.test@1.0.0/read"] == definition_fingerprint(definition)


def test_registry_and_router_come_from_the_same_composition() -> None:
    first = _RecordingExecutor()
    second = _RecordingExecutor()
    first_definition = _definition("anime.first")
    second_definition = _definition("anime.second")
    tools = compose_tools(
        (
            ToolBundle(provider_id="native.first", definitions=(first_definition,), executor=first),
            ToolBundle(
                provider_id="native.second", definitions=(second_definition,), executor=second
            ),
        )
    )

    _invoke(tools, first_definition)
    _invoke(tools, second_definition)
    assert len(first.invocations) == 1
    assert len(second.invocations) == 1
    assert {entry.capability_id for entry in tools.catalog.entries} == {
        "anime.first",
        "anime.second",
    }


def test_native_and_mcp_bundles_share_one_composition() -> None:
    native_executor = _RecordingExecutor()
    mcp_executor = _RecordingExecutor()
    native = _definition("anime.search", action_id="search")
    mcp = BUSINESS_READ_CAPABILITIES[0]
    tools = compose_tools(
        (
            ToolBundle(provider_id="native.fake", definitions=(native,), executor=native_executor),
            ToolBundle(
                provider_id="mcp.business",
                definitions=(mcp,),
                executor=mcp_executor,
            ),
        )
    )

    _invoke(tools, native)
    _invoke(tools, mcp)
    assert len(native_executor.invocations) == 1
    assert len(mcp_executor.invocations) == 1
    visible = {
        item.capability_id
        for item in tools.registry.list_visible(_context(frozenset({mcp.capability_id})))
    }
    assert visible == {mcp.capability_id}


def test_multiple_mcp_providers_coexist_with_stable_provider_bindings() -> None:
    library = next(
        item
        for item in BUSINESS_READ_CAPABILITIES
        if item.capability_id == "otakuneko.library_list"
    )
    progress = next(
        item
        for item in BUSINESS_READ_CAPABILITIES
        if item.capability_id == "otakuneko.progress_get"
    )
    tools = compose_tools(
        (
            ToolBundle(
                provider_id="mcp.business-a",
                definitions=(library,),
                executor=_RecordingExecutor(),
            ),
            ToolBundle(
                provider_id="mcp.business-b",
                definitions=(progress,),
                executor=_RecordingExecutor(),
            ),
        )
    )

    bindings = tools.catalog.provider_bindings
    assert bindings["otakuneko.library_list@1.0.0/read"].startswith("mcp.business-a:")
    assert bindings["otakuneko.progress_get@1.0.0/read"].startswith("mcp.business-b:")


def test_duplicate_provider_id_is_rejected() -> None:
    with pytest.raises(ToolCompositionError, match="duplicate tool provider"):
        compose_tools(
            (
                ToolBundle(
                    provider_id="native.same",
                    definitions=(_definition("anime.one"),),
                    executor=_RecordingExecutor(),
                ),
                ToolBundle(
                    provider_id="native.same",
                    definitions=(_definition("anime.two"),),
                    executor=_RecordingExecutor(),
                ),
            )
        )


def test_duplicate_capability_definition_is_rejected() -> None:
    definition = _definition("anime.same")
    with pytest.raises(ToolCompositionError, match="duplicate capability definition"):
        compose_tools(
            (
                ToolBundle(
                    provider_id="native.one",
                    definitions=(definition,),
                    executor=_RecordingExecutor(),
                ),
                ToolBundle(
                    provider_id="native.two",
                    definitions=(definition,),
                    executor=_RecordingExecutor(),
                ),
            )
        )


def test_two_versions_of_one_visible_action_are_rejected() -> None:
    with pytest.raises(ToolCompositionError, match="is defined in both"):
        compose_tools(
            (
                ToolBundle(
                    provider_id="native.v1",
                    definitions=(_definition("anime.search", action_id="search"),),
                    executor=_RecordingExecutor(),
                ),
                ToolBundle(
                    provider_id="native.v2",
                    definitions=(_definition("anime.search", action_id="search", version="2.0.0"),),
                    executor=_RecordingExecutor(),
                ),
            )
        )


def test_missing_executor_is_rejected() -> None:
    with pytest.raises(ToolCompositionError, match="has no executor"):
        ToolBundle(provider_id="native.none", definitions=(_definition("anime.none"),))


def test_bundle_must_declare_at_least_one_capability() -> None:
    with pytest.raises(ToolCompositionError, match="at least one capability"):
        ToolBundle(provider_id="native.empty", definitions=())


def test_write_capability_cannot_declare_read_only_retry() -> None:
    with pytest.raises(ToolCompositionError, match="must not declare read-only retry"):
        ToolBundle(
            provider_id="native.write",
            definitions=(
                _definition(
                    "anime.write",
                    effect_class=EffectClass.WRITE,
                    retry_class=RetryClass.READ_ONLY_RETRY,
                ),
            ),
            executor=_RecordingExecutor(),
        )


def test_read_capability_cannot_declare_reconciliation() -> None:
    with pytest.raises(ToolCompositionError, match="cannot declare reconciliation"):
        ToolBundle(
            provider_id="native.read",
            definitions=(
                _definition(
                    "anime.read",
                    retry_class=RetryClass.RECONCILE_ONLY,
                ),
            ),
            executor=_RecordingExecutor(),
        )


def test_query_reconciliation_requires_a_reconciler() -> None:
    with pytest.raises(ToolCompositionError, match="no reconciler"):
        ToolBundle(
            provider_id="native.effect",
            definitions=(
                _definition(
                    "anime.effect",
                    effect_class=EffectClass.EXTERNAL_SIDE_EFFECT,
                    retry_class=RetryClass.RECONCILE_ONLY,
                    reconciliation_mode=ReconciliationMode.QUERY,
                ),
            ),
            executor=_RecordingExecutor(),
        )


def test_query_reconciliation_routes_query_outcome_to_the_bundle_reconciler() -> None:
    reconciler = _RecordingReconciler()
    definition = _definition(
        "anime.effect",
        effect_class=EffectClass.WRITE,
        retry_class=RetryClass.RECONCILE_ONLY,
        reconciliation_mode=ReconciliationMode.QUERY,
    )
    tools = compose_tools(
        (
            ToolBundle(
                provider_id="native.effect",
                definitions=(definition,),
                executor=_RecordingExecutor(),
                reconciler=reconciler,
            ),
        )
    )
    assert tools.reconciliation_port is not None
    observation = asyncio.run(
        tools.reconciliation_port.query_outcome(_invocation(definition), _context(frozenset()))
    )
    assert observation.outcome is ReconciliationOutcome.CONFIRMED_SUCCEEDED
    assert reconciler.queried == ["invocation-1"]


def test_unknown_side_effect_without_reconciler_stays_unknown() -> None:
    definition = _definition(
        "anime.effect",
        effect_class=EffectClass.WRITE,
    )
    tools = compose_tools(
        (
            ToolBundle(
                provider_id="native.effect",
                definitions=(definition,),
                executor=_RecordingExecutor(),
            ),
        )
    )
    assert tools.reconciliation_port is None


def test_interaction_namespace_is_reserved_for_the_builtin_ask_user() -> None:
    with pytest.raises(ToolCompositionError, match="only the built-in ask_user"):
        ToolBundle(
            provider_id="native.interaction",
            definitions=(
                _definition(
                    "anime.ask",
                    effect_class=EffectClass.INTERACTION,
                    retry_class=RetryClass.NO_RETRY,
                ),
            ),
        )


def test_builtin_interaction_registers_without_an_executor_and_is_never_routed() -> None:
    tools = compose_tools(
        (
            ToolBundle(
                provider_id="harness.runtime.interaction", definitions=(ask_user_definition(),)
            ),
        )
    )
    definition = ask_user_definition()
    assert (
        tools.registry.get(ASK_USER_CAPABILITY_ID, ASK_USER_CAPABILITY_VERSION, "ask_user")
        is not None
    )
    result = _invoke(tools, definition)
    assert result.status is ToolStatus.REJECTED
    assert result.error_code == "tool_adapter_unavailable"
    assert tools.catalog.entries[0].executor_kind == "runtime.builtin.interaction"


def test_unknown_capability_is_not_routed() -> None:
    tools = compose_tools(
        (
            ToolBundle(
                provider_id="native.read",
                definitions=(_definition("anime.read"),),
                executor=_RecordingExecutor(),
            ),
        )
    )
    assert tools.registry.get("anime.missing", "1.0.0", "read") is None
    result = _invoke(tools, _definition("anime.missing"))
    assert result.status is ToolStatus.REJECTED
    assert result.error_code == "tool_adapter_unavailable"


def test_composed_catalog_is_deterministic_and_tamper_evident() -> None:
    definition = _definition("anime.read")
    first = compose_tools(
        (
            ToolBundle(
                provider_id="native.read",
                definitions=(definition,),
                executor=_RecordingExecutor(),
            ),
        )
    )
    second = compose_tools(
        (
            ToolBundle(
                provider_id="native.read",
                definitions=(definition,),
                executor=_RecordingExecutor(),
            ),
        )
    )
    assert first.catalog.snapshot_id == second.catalog.snapshot_id
    assert isinstance(first.catalog, ToolCatalogSnapshot)
    with pytest.raises(ToolCompositionError, match="does not match its entries"):
        replace(first.catalog, snapshot_id="0" * 64)


def test_deferred_executor_fails_closed_until_bound() -> None:
    definition = _definition("anime.read")
    deferred = DeferredToolExecutor()
    tools = compose_tools(
        (ToolBundle(provider_id="native.deferred", definitions=(definition,), executor=deferred),)
    )
    rejected = _invoke(tools, definition)
    assert rejected.status is ToolStatus.REJECTED
    assert rejected.error_code == "tool_adapter_unavailable"

    target = _RecordingExecutor()
    deferred.bind(target)
    assert deferred.bound
    succeeded = _invoke(tools, definition)
    assert succeeded.status is ToolStatus.SUCCEEDED
    assert len(target.invocations) == 1
    with pytest.raises(ToolCompositionError, match="already bound"):
        deferred.bind(_RecordingExecutor())


def test_host_composes_fake_tools_from_bundles(tmp_path) -> None:
    from harness_host.composition import HostConfig, build_host

    host = build_host(
        HostConfig(
            data_dir=tmp_path / "host",
            control_token="t" * 40,
        )
    )
    try:
        definitions = {
            item.capability_id: item
            for item in (
                FAKE_SEARCH_CAPABILITY,
                host.tools.registry.get("synthetic", "1.0.0", "write"),
            )
            if item is not None
        }
        assert definitions["anime"].action_id == "search"
        assert definitions["synthetic"].effect_class is EffectClass.WRITE
        bindings = host.tools.catalog.provider_bindings
        assert bindings["anime@1.0.0/search"] == (
            "harness.fake-read:"
            f"{type(FakeReadOnlySearchTool()).__module__}."
            f"{type(FakeReadOnlySearchTool()).__qualname__}"
        )
        assert bindings["synthetic@1.0.0/write"].startswith("harness.fake-side-effect:")
    finally:
        host.close()


def test_host_side_effect_bundle_routes_reconciliation_to_its_ledger(tmp_path) -> None:
    from harness_host.composition import HostConfig, build_host

    config = HostConfig(data_dir=tmp_path / "host", control_token="t" * 40)
    host = build_host(config)
    try:
        assert isinstance(host.write_tool, SQLiteSideEffectTool)
        assert host.tools.reconciliation_port is not None
        assert host.tools.catalog.provider_bindings["synthetic@1.0.0/write"].startswith(
            "harness.fake-side-effect:"
        )
    finally:
        host.close()


def test_invalid_tool_bundle_leaves_no_host(tmp_path) -> None:
    from harness_host.composition import HostConfig, build_host

    config = HostConfig(data_dir=tmp_path / "host", control_token="t" * 40)
    with pytest.raises(ValueError, match="has no executor"):
        build_host(
            config,
            tool_bundles=(
                ToolBundle(provider_id="native.none", definitions=(_definition("anime.none"),)),
            ),
        )
    assert not (config.data_dir / "run-journal.sqlite3").exists()


def _unused(value: Mapping[str, object]) -> None:  # pragma: no cover - typing helper
    del value
