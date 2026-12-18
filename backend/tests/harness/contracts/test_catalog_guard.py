from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

import pytest

from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.reconciliation import ReconciliationObservation, ReconciliationOutcome
from harness_core.contracts.tools import (
    CapabilityDefinition,
    ConcurrencyClass,
    EffectClass,
    IdempotencyRequirement,
    RetryClass,
    RiskClass,
    ToolErrorCategory,
    ToolInvocation,
    ToolStatus,
)
from harness_host.catalog_guard import (
    CatalogBoundToolExecutor,
    RunCatalogStore,
    ToolCatalogDriftError,
    verify_catalog_against_hashes,
)
from harness_host.tool_composition import ToolBundle, compose_tools

SCOPE = "catalog:read"


def _definition(
    capability_id: str,
    *,
    version: str = "1.0.0",
    output_schema: dict[str, object] | None = None,
) -> CapabilityDefinition:
    return CapabilityDefinition(
        capability_id=capability_id,
        capability_version=version,
        action_id="read",
        description=f"read {capability_id}",
        input_schema={"type": "object", "properties": {}, "additionalProperties": False},
        output_schema=output_schema
        or {"type": "object", "properties": {}, "additionalProperties": False},
        effect_class=EffectClass.READ,
        risk_class=RiskClass.LOW,
        permission_requirements=(SCOPE,),
        timeout_seconds=5.0,
        retry_class=RetryClass.READ_ONLY_RETRY,
        idempotency_requirement=IdempotencyRequirement.NONE,
        concurrency_class=ConcurrencyClass.PARALLEL_SAFE,
    )


class _RecordingExecutor:
    def __init__(self) -> None:
        self.invocations: list[ToolInvocation] = []
        self.queried: list[ToolInvocation] = []

    async def invoke(self, invocation: ToolInvocation, context: ExecutionContext):
        del context
        self.invocations.append(invocation)
        return _succeeded(invocation)

    async def query_outcome(self, invocation: ToolInvocation, context: ExecutionContext):
        del context
        self.queried.append(invocation)
        return ReconciliationObservation(
            invocation_id=invocation.invocation_id,
            outcome=ReconciliationOutcome.CONFIRMED_SUCCEEDED,
            output={"state": "applied"},
        )


def _succeeded(invocation: ToolInvocation):
    from harness_core.contracts.tools import ToolResult

    return ToolResult(
        invocation_id=invocation.invocation_id,
        status=ToolStatus.SUCCEEDED,
        attempt=invocation.attempt,
        output={},
        output_projection_version="observation-projection-v2",
    )


def _catalog(*capability_ids: str, output_schema: dict[str, object] | None = None):
    definitions = tuple(
        _definition(capability_id, output_schema=output_schema) for capability_id in capability_ids
    )
    return compose_tools(
        (
            ToolBundle(
                provider_id="test.provider",
                definitions=definitions,
                executor=_RecordingExecutor(),
            ),
        )
    ).catalog


def _context(run_id: str = "run-1") -> ExecutionContext:
    return ExecutionContext(
        principal_id="local-operator",
        principal_kind="user",
        tenant_id="local",
        roles=frozenset({"operator"}),
        scopes=frozenset({SCOPE}),
        run_id=run_id,
        trace_id="trace-1",
        session_id="session-1",
        capability_allowlist=frozenset({"catalog.read"}),
        policy_version="local-v1",
    )


def _invocation(capability_id: str = "catalog.read") -> ToolInvocation:
    from harness_core.contracts.tools import digest_json

    arguments: dict[str, object] = {}
    return ToolInvocation(
        invocation_id="inv-1",
        run_id="run-1",
        step_id="step-1",
        model_call_id="call-1",
        capability_id=capability_id,
        capability_version="1.0.0",
        action_id="read",
        arguments=arguments,
        trusted_principal_id="local-operator",
        trusted_tenant_id="local",
        trusted_scopes=frozenset({SCOPE}),
        idempotency_key="idem-1",
        attempt=1,
        arguments_digest=digest_json(arguments),
    )


def test_store_binds_a_run_once_and_is_idempotent(tmp_path: Path) -> None:
    store = RunCatalogStore(tmp_path / "catalog.sqlite3")
    store.open()
    store.bind("run-1", "snapshot-a")
    store.bind("run-1", "snapshot-a")
    assert store.snapshot_for("run-1") == "snapshot-a"
    assert store.snapshot_for("run-2") is None


def test_store_rejects_a_second_snapshot_for_the_same_run(tmp_path: Path) -> None:
    store = RunCatalogStore(tmp_path / "catalog.sqlite3")
    store.open()
    store.bind("run-1", "snapshot-a")
    with pytest.raises(ToolCatalogDriftError):
        store.bind("run-1", "snapshot-b")
    assert store.snapshot_for("run-1") == "snapshot-a"


def test_store_persists_only_identity_data(tmp_path: Path) -> None:
    path = tmp_path / "catalog.sqlite3"
    store = RunCatalogStore(path)
    store.open()
    store.bind("run-1", "snapshot-a")
    columns = [
        str(row[1]) for row in sqlite3.connect(path).execute("PRAGMA table_info(tool_catalog_runs)")
    ]
    assert columns == ["run_id", "snapshot_id", "recorded_at"]


def test_executor_records_the_catalog_on_first_call(tmp_path: Path) -> None:
    store = RunCatalogStore(tmp_path / "catalog.sqlite3")
    store.open()
    inner = _RecordingExecutor()
    catalog = _catalog("catalog.read")
    guard = CatalogBoundToolExecutor(inner, catalog, store)

    result = asyncio.run(guard.invoke(_invocation(), _context()))

    assert result.status is ToolStatus.SUCCEEDED
    assert store.snapshot_for("run-1") == catalog.snapshot_id
    assert len(inner.invocations) == 1


def test_restarted_host_with_a_changed_catalog_fails_closed(tmp_path: Path) -> None:
    path = tmp_path / "catalog.sqlite3"
    store = RunCatalogStore(path)
    store.open()
    inner = _RecordingExecutor()
    guard = CatalogBoundToolExecutor(inner, _catalog("catalog.read"), store)
    assert asyncio.run(guard.invoke(_invocation(), _context())).status is ToolStatus.SUCCEEDED

    restarted = RunCatalogStore(path)
    restarted.open()
    drifted = CatalogBoundToolExecutor(inner, _catalog("catalog.read", "catalog.extra"), restarted)
    result = asyncio.run(drifted.invoke(_invocation(), _context()))

    assert result.status is ToolStatus.REJECTED
    assert result.error_category is ToolErrorCategory.PROVIDER_ERROR
    assert result.error_code == "tool_catalog_drift"
    assert len(inner.invocations) == 1


def test_drifted_reconciliation_never_reports_a_fabricated_outcome(tmp_path: Path) -> None:
    path = tmp_path / "catalog.sqlite3"
    store = RunCatalogStore(path)
    store.open()
    store.bind("run-1", "snapshot-a")
    inner = _RecordingExecutor()
    guard = CatalogBoundToolExecutor(
        inner,
        _catalog("catalog.read"),
        store,
        reconciler=inner,
    )

    observation = asyncio.run(guard.query_outcome(_invocation(), _context()))

    assert observation.outcome is ReconciliationOutcome.UNKNOWN
    assert inner.queried == []


def test_missing_reconciler_reports_unknown(tmp_path: Path) -> None:
    store = RunCatalogStore(tmp_path / "catalog.sqlite3")
    store.open()
    guard = CatalogBoundToolExecutor(_RecordingExecutor(), _catalog("catalog.read"), store)

    observation = asyncio.run(guard.query_outcome(_invocation(), _context()))

    assert observation.outcome is ReconciliationOutcome.UNKNOWN


def test_verify_catalog_detects_missing_changed_and_added_definitions() -> None:
    catalog = _catalog("catalog.one", "catalog.two")
    stored = {
        "catalog.gone@1.0.0/read": "digest-of-a-removed-definition",
        "catalog.two@1.0.0/read": "digest-of-an-older-schema",
    }

    drift = verify_catalog_against_hashes(catalog, stored)

    assert drift.missing == ("catalog.gone@1.0.0/read",)
    assert drift.changed == ("catalog.two@1.0.0/read",)
    assert drift.added == ("catalog.one@1.0.0/read",)


def test_verify_catalog_reports_no_drift_for_an_identical_catalog() -> None:
    catalog = _catalog("catalog.one")

    drift = verify_catalog_against_hashes(catalog, dict(catalog.fingerprints))

    assert drift.blocking == ()


def test_schema_change_invalidates_the_snapshot() -> None:
    before = _catalog("catalog.read")
    after = _catalog(
        "catalog.read",
        output_schema={
            "type": "object",
            "properties": {"answer": {"type": "string"}},
            "required": ["answer"],
            "additionalProperties": False,
        },
    )
    assert before.snapshot_id != after.snapshot_id

    drift = verify_catalog_against_hashes(after, dict(before.fingerprints))

    assert drift.changed == ("catalog.read@1.0.0/read",)
