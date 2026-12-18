from __future__ import annotations

from dataclasses import replace

import pytest
from tests.harness.support import make_invocation

from harness_adapters.fakes.side_effects import SideEffectKeyConflict, SQLiteSideEffectLedger
from harness_core.tools.idempotency import make_scoped_idempotency_key


def _key(**overrides: str | None) -> str:
    values = {
        "invocation_id": "inv-1",
        "capability_id": "billing-service",
        "capability_version": "1.0.0",
        "action_id": "charge",
        "principal_id": "user-1",
        "principal_kind": "user",
        "authorization_subject_ref": "user-1",
        "delegation_ref": None,
        "tenant_id": "tenant-1",
    }
    values.update(overrides)
    return make_scoped_idempotency_key(**values)


@pytest.mark.parametrize(
    "scope_change",
    [
        {"capability_id": "other-service"},
        {"capability_version": "2.0.0"},
        {"action_id": "refund"},
        {"principal_id": "user-2"},
        {"principal_kind": "system"},
        {"authorization_subject_ref": "user-2"},
        {"delegation_ref": "grant-2"},
        {"tenant_id": "tenant-2"},
    ],
)
def test_runtime_idempotency_key_is_stable_and_scoped(scope_change: dict[str, str]) -> None:
    assert _key() == _key()
    assert _key() != _key(**scope_change)


def test_key_does_not_change_for_same_invocation_retry() -> None:
    invocation = make_invocation(
        invocation_id="inv-side-effect",
        capability_id="billing-service",
        action_id="charge",
        arguments={"amount": 25},
    )
    key = make_scoped_idempotency_key(
        invocation_id=invocation.invocation_id,
        capability_id=invocation.capability_id,
        capability_version=invocation.capability_version,
        action_id=invocation.action_id,
        principal_id=invocation.trusted_principal_id,
        principal_kind=invocation.trusted_principal_kind,
        authorization_subject_ref=invocation.trusted_authorization_subject_ref,
        delegation_ref=invocation.trusted_delegation_ref,
        tenant_id=invocation.trusted_tenant_id,
    )
    retry = replace(invocation, attempt=invocation.attempt + 1)

    assert key == make_scoped_idempotency_key(
        invocation_id=retry.invocation_id,
        capability_id=retry.capability_id,
        capability_version=retry.capability_version,
        action_id=retry.action_id,
        principal_id=retry.trusted_principal_id,
        principal_kind=retry.trusted_principal_kind,
        authorization_subject_ref=retry.trusted_authorization_subject_ref,
        delegation_ref=retry.trusted_delegation_ref,
        tenant_id=retry.trusted_tenant_id,
    )


def test_independent_ledger_deduplicates_effect_and_rejects_key_reuse(tmp_path) -> None:
    ledger = SQLiteSideEffectLedger(tmp_path / "effects.sqlite3")
    invocation = make_invocation(
        invocation_id="inv-ledger",
        capability_id="billing-service",
        action_id="charge",
        idempotency_key=_key(invocation_id="inv-ledger"),
        arguments={"amount": 25},
    )

    first = ledger.apply(invocation)
    replay = ledger.apply(invocation)

    assert first.result == replay.result
    assert first.replayed is False
    assert replay.replayed is True
    assert ledger.effect_count == 1

    changed = replace(invocation, arguments={"amount": 50}, arguments_digest="")
    with pytest.raises(SideEffectKeyConflict):
        ledger.apply(changed)
    assert ledger.effect_count == 1
