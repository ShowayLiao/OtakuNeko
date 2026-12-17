from __future__ import annotations

import sqlite3

import pytest
from tests.harness.support import make_invocation

import harness_adapters.fakes.side_effects as side_effects
from harness_core.contracts.codec import ContractValidationError
from harness_core.contracts.reconciliation import (
    ReconciliationObservation,
    ReconciliationOutcome,
)
from harness_core.contracts.tools import (
    CapabilityDefinition,
    ConcurrencyClass,
    EffectClass,
    IdempotencyRequirement,
    RetryClass,
    RiskClass,
    ToolErrorCategory,
    ToolStatus,
)
from harness_core.tools.reconciliation import normalize_reconciliation_observation


def test_sqlite_side_effect_ledger_closes_each_connection(tmp_path, monkeypatch) -> None:
    connections: list[sqlite3.Connection] = []
    connect = sqlite3.connect

    class TrackingConnection(sqlite3.Connection):
        pass

    def tracked_connect(database, *args, **kwargs):
        kwargs["factory"] = TrackingConnection
        connection = connect(database, *args, **kwargs)
        connections.append(connection)
        return connection

    monkeypatch.setattr(side_effects.sqlite3, "connect", tracked_connect)
    ledger = side_effects.SQLiteSideEffectLedger(tmp_path / "closed-ledger.sqlite3")
    invocation = make_invocation(
        capability_id="synthetic-payments",
        idempotency_key="fake-ledger-close",
    )

    ledger.apply(invocation)
    ledger.query(invocation)
    assert ledger.effect_count == 1

    assert len(connections) == 4
    for connection in connections:
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            connection.execute("SELECT 1")


def test_synthetic_effect_ledger_replays_original_key_and_rejects_changed_arguments(
    tmp_path,
) -> None:
    ledger = side_effects.SQLiteSideEffectLedger(tmp_path / "stable-key.sqlite3")
    invocation = make_invocation(
        invocation_id="inv-stable-key",
        capability_id="synthetic-payments",
        arguments={"amount": 25},
        idempotency_key="stable-key",
    )

    first = ledger.apply(invocation)
    replay = ledger.apply(invocation)

    assert not first.replayed
    assert replay.replayed
    assert replay.result == first.result
    assert ledger.effect_count == 1

    changed_arguments = make_invocation(
        invocation_id=invocation.invocation_id,
        capability_id=invocation.capability_id,
        arguments={"amount": 26},
        idempotency_key=invocation.idempotency_key,
    )
    with pytest.raises(side_effects.SideEffectKeyConflict, match="different scope or arguments"):
        ledger.apply(changed_arguments)

    assert ledger.effect_count == 1


def test_reconciliation_observation_requires_output_only_for_confirmed_success() -> None:
    result = ReconciliationObservation(
        invocation_id="inv-1",
        outcome=ReconciliationOutcome.CONFIRMED_SUCCEEDED,
        output={"receipt": "receipt-1"},
    )
    assert ReconciliationObservation.from_dict(result.to_dict()) == result

    with pytest.raises(ContractValidationError, match="output"):
        ReconciliationObservation(
            invocation_id="inv-1",
            outcome=ReconciliationOutcome.CONFIRMED_SUCCEEDED,
        )
    with pytest.raises(ContractValidationError, match="output"):
        ReconciliationObservation(
            invocation_id="inv-1",
            outcome=ReconciliationOutcome.UNKNOWN,
            output={"untrusted": "must not look confirmed"},
        )


def test_invalid_adapter_success_output_is_downgraded_to_unknown() -> None:
    observation = ReconciliationObservation(
        invocation_id="inv-1",
        outcome=ReconciliationOutcome.CONFIRMED_SUCCEEDED,
        output={"receipt": "receipt-1"},
    )

    normalized = normalize_reconciliation_observation(
        observation,
        invocation_id="inv-1",
        output_schema={
            "type": "object",
            "properties": {"saved": {"type": "boolean"}},
            "required": ["saved"],
            "additionalProperties": False,
        },
        output_bounds=1024,
    )

    assert normalized.outcome is ReconciliationOutcome.UNKNOWN
    assert normalized.output is None


def test_side_effect_capability_must_require_idempotency() -> None:
    with pytest.raises(ContractValidationError, match="require idempotency"):
        CapabilityDefinition(
            capability_id="payments",
            capability_version="1.0.0",
            action_id="charge",
            description="Apply one payment.",
            input_schema={"type": "object"},
            output_schema={"type": "object"},
            effect_class=EffectClass.EXTERNAL_SIDE_EFFECT,
            risk_class=RiskClass.MEDIUM,
            permission_requirements=("payments:write",),
            timeout_seconds=5,
            retry_class=RetryClass.RECONCILE_ONLY,
            idempotency_requirement=IdempotencyRequirement.NONE,
            concurrency_class=ConcurrencyClass.SERIAL,
        )


@pytest.mark.parametrize(
    ("effect_class", "output", "expected_status"),
    [
        (EffectClass.READ, {"unexpected": True}, "failed"),
        (EffectClass.READ, None, "failed"),
        (EffectClass.WRITE, {"unexpected": True}, "unknown_outcome"),
        (EffectClass.WRITE, None, "unknown_outcome"),
        (EffectClass.EXTERNAL_SIDE_EFFECT, {"unexpected": True}, "unknown_outcome"),
        (EffectClass.EXTERNAL_SIDE_EFFECT, None, "unknown_outcome"),
    ],
)
def test_successful_tool_results_are_schema_checked_for_every_effect(
    effect_class: EffectClass,
    output: dict[str, object] | None,
    expected_status: str,
) -> None:
    import asyncio

    from tests.harness.support import make_context, make_invocation

    from harness_core.contracts.tools import ToolErrorCategory, ToolResult, ToolStatus
    from harness_core.policy.authorization import ToolPolicy
    from harness_core.tools.executor import PreparedTool, ToolExecutor
    from harness_core.tools.registry import StaticCapabilityRegistry

    is_effectful = effect_class is not EffectClass.READ
    definition = CapabilityDefinition(
        capability_id="anime",
        capability_version="1.0.0",
        action_id="search",
        description="Search the test catalog.",
        input_schema={"type": "object"},
        output_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "items": {"type": "array"},
            },
            "required": ["query", "items"],
        },
        effect_class=effect_class,
        risk_class=RiskClass.MEDIUM if is_effectful else RiskClass.LOW,
        permission_requirements=("anime:read",),
        timeout_seconds=1.0,
        retry_class=RetryClass.RECONCILE_ONLY if is_effectful else RetryClass.READ_ONLY_RETRY,
        idempotency_requirement=(
            IdempotencyRequirement.REQUIRED if is_effectful else IdempotencyRequirement.NONE
        ),
        concurrency_class=ConcurrencyClass.SERIAL,
        approval_policy_ref="test-approval" if is_effectful else None,
    )
    invocation = make_invocation(
        invocation_id="inv-invalid-output",
        capability_id="anime",
        action_id="search",
        approval_ref="approval-1" if is_effectful else None,
    )

    class InvalidSuccessPort:
        async def invoke(self, invocation, context):
            return ToolResult(
                invocation_id=invocation.invocation_id,
                status=ToolStatus.SUCCEEDED,
                output=output,
            )

    executor = ToolExecutor(
        registry=StaticCapabilityRegistry((definition,)),
        policy=ToolPolicy(),
        port=InvalidSuccessPort(),
    )
    prepared = PreparedTool(
        definition=definition,
        invocation=invocation,
        requires_approval=is_effectful,
        approval_granted=is_effectful,
    )

    result = asyncio.run(executor.execute(prepared, make_context()))

    assert result.status.value == expected_status
    assert result.output is None
    assert result.error_code == "invalid_tool_result"
    if is_effectful:
        assert result.error_category is ToolErrorCategory.UNKNOWN_OUTCOME
    else:
        assert result.error_category is ToolErrorCategory.VALIDATION


@pytest.mark.parametrize(
    ("adapter_status", "category", "expected_status", "expected_category"),
    [
        (
            ToolStatus.FAILED,
            ToolErrorCategory.VALIDATION,
            "failed",
            ToolErrorCategory.VALIDATION,
        ),
        (
            ToolStatus.REJECTED,
            ToolErrorCategory.AUTHORIZATION,
            "rejected",
            ToolErrorCategory.AUTHORIZATION,
        ),
        (
            ToolStatus.FAILED,
            ToolErrorCategory.NOT_FOUND,
            "failed",
            ToolErrorCategory.NOT_FOUND,
        ),
        (
            ToolStatus.FAILED,
            ToolErrorCategory.BUDGET,
            "failed",
            ToolErrorCategory.BUDGET,
        ),
        (
            ToolStatus.FAILED,
            ToolErrorCategory.INTERNAL,
            "unknown_outcome",
            ToolErrorCategory.UNKNOWN_OUTCOME,
        ),
        (
            ToolStatus.FAILED,
            ToolErrorCategory.PROVIDER_ERROR,
            "unknown_outcome",
            ToolErrorCategory.UNKNOWN_OUTCOME,
        ),
        (
            ToolStatus.TIMED_OUT,
            ToolErrorCategory.TIMEOUT,
            "unknown_outcome",
            ToolErrorCategory.UNKNOWN_OUTCOME,
        ),
        (
            ToolStatus.CANCELLED,
            ToolErrorCategory.CANCELLED,
            "unknown_outcome",
            ToolErrorCategory.UNKNOWN_OUTCOME,
        ),
    ],
)
def test_write_adapter_rejection_is_preserved_only_when_no_effect_is_proven(
    adapter_status: ToolStatus,
    category: ToolErrorCategory,
    expected_status: str,
    expected_category: ToolErrorCategory,
) -> None:
    import asyncio

    from tests.harness.support import make_context

    from harness_core.contracts.tools import ToolResult
    from harness_core.policy.authorization import ToolPolicy
    from harness_core.tools.executor import PreparedTool, ToolExecutor
    from harness_core.tools.registry import StaticCapabilityRegistry

    definition = CapabilityDefinition(
        capability_id="personal.memory.propose",
        capability_version="1.0.0",
        action_id="propose",
        description="Submit one typed memory proposal.",
        input_schema={"type": "object"},
        output_schema={"type": "object"},
        effect_class=EffectClass.WRITE,
        risk_class=RiskClass.LOW,
        permission_requirements=("personal.memory.write",),
        timeout_seconds=1.0,
        retry_class=RetryClass.NO_RETRY,
        idempotency_requirement=IdempotencyRequirement.REQUIRED,
        concurrency_class=ConcurrencyClass.SERIAL,
        approval_policy_ref="test-approval",
    )
    invocation = make_invocation(
        invocation_id="inv-declared-rejection",
        capability_id="personal.memory.propose",
        action_id="propose",
        trusted_scopes=frozenset({"personal.memory.write"}),
        approval_ref="approval-1",
    )

    class DeclaredFailurePort:
        async def invoke(self, invocation, context):
            return ToolResult(
                invocation_id=invocation.invocation_id,
                status=adapter_status,
                attempt=invocation.attempt,
                error_category=category,
                error_code="proposal_rejected",
            )

    executor = ToolExecutor(
        registry=StaticCapabilityRegistry((definition,)),
        policy=ToolPolicy(),
        port=DeclaredFailurePort(),
    )
    prepared = PreparedTool(
        definition=definition,
        invocation=invocation,
        requires_approval=True,
        approval_granted=True,
    )

    result = asyncio.run(
        executor.execute(
            prepared,
            make_context(
                capability_allowlist=("personal.memory.propose",),
                scopes=frozenset({"personal.memory.write"}),
            ),
        )
    )

    assert result.status.value == expected_status
    assert result.error_category is expected_category
    assert result.error_code == (
        "proposal_rejected" if expected_status != "unknown_outcome" else "effect_outcome_uncertain"
    )
