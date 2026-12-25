"""R01: active-Run visibility follows resource authorization; leases stay authoritative."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast

import pytest

from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import SessionAccessDenied, SessionService
from harness_core.contracts.execution import RunStatus
from otakuneko_backend.cloud_guard import CloudConcurrencyExceeded, RunConcurrencyGuard

NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


def _identity(principal: str = "user-1", *, tenant: str = "tenant-1") -> AuthenticatedIdentity:
    return AuthenticatedIdentity(
        principal_id=principal,
        principal_kind="user",
        tenant_id=tenant,
        roles=frozenset({"user"}),
        scopes=frozenset({"anime:read"}),
        capability_allowlist=frozenset({"anime"}),
        policy_version="policy-1",
    )


def _delegated(*, scopes: frozenset[str] | None = None) -> AuthenticatedIdentity:
    return AuthenticatedIdentity(
        principal_id="system:agent-1",
        principal_kind="system",
        tenant_id="tenant-1",
        roles=frozenset({"agent"}),
        scopes=scopes if scopes is not None else frozenset({"session:read", "anime:read"}),
        capability_allowlist=frozenset({"anime"}),
        policy_version="policy-1",
        authorization_subject_ref="user-1",
        delegation_ref="grant-1",
    )


class _Transcript:
    def __init__(self, sessions: dict[str, tuple[str, str]], activity: dict[str, str]) -> None:
        self._sessions = sessions
        self._activity = activity

    def owner(self, session_id: str) -> tuple[str, str] | None:
        return self._sessions.get(session_id)

    def last_activity_at(self, session_id: str) -> str | None:
        return self._activity.get(session_id)


class _Journal:
    def __init__(self, run_ids: list[str]) -> None:
        self.run_ids = run_ids

    async def list_unfinished_runs(self) -> tuple[Any, ...]:
        return tuple(SimpleNamespace(run_id=run_id) for run_id in self.run_ids)

    async def load_runs(self, run_ids: tuple[str, ...]) -> dict[str, Any]:
        known = set(self.run_ids)
        return {
            run_id: SimpleNamespace(run_id=run_id, status=RunStatus.RUNNING)
            for run_id in run_ids
            if run_id in known
        }


class _Admission:
    def __init__(self, owners: dict[str, tuple[str, str, str | None]]) -> None:
        self.owners = owners

    async def owner_for_run(self, run_id: str) -> Any:
        value = self.owners.get(run_id)
        if value is None:
            return None
        owner_ref, tenant_id, session_id = value
        return SimpleNamespace(owner_ref=owner_ref, tenant_id=tenant_id, session_id=session_id)

    async def unfinished_run_owners_for_owner(
        self, *, tenant_id: str, owner_ref: str
    ) -> dict[str, Any]:
        return {
            run_id: SimpleNamespace(owner_ref=owner, tenant_id=tenant, session_id=session_id)
            for run_id, (owner, tenant, session_id) in self.owners.items()
            if owner == owner_ref and tenant == tenant_id
        }

    async def owners_for_runs(self, run_ids: tuple[str, ...]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for run_id in run_ids:
            value = self.owners.get(run_id)
            if value is not None:
                owner_ref, tenant_id, session_id = value
                result[run_id] = SimpleNamespace(
                    owner_ref=owner_ref, tenant_id=tenant_id, session_id=session_id
                )
        return result

    async def client_request_ids_for_runs(self, run_ids: tuple[str, ...]) -> dict[str, str]:
        return {run_id: f"request-{run_id}" for run_id in run_ids if run_id in self.owners}

    async def get_admission(self, run_id: str) -> None:
        return None


class _Verifier:
    def __init__(self, *, current: bool = True) -> None:
        self.current = current
        self.contexts: list[Any] = []

    async def is_current(self, context: Any) -> bool:
        self.contexts.append(context)
        return self.current


def _service(
    *,
    runs: dict[str, tuple[str, str, str | None]],
    sessions: dict[str, tuple[str, str]],
    activity: dict[str, str] | None = None,
    verifier: _Verifier | None = None,
) -> SessionService:
    return SessionService(
        runtime=cast(Any, None),
        journal=cast(Any, _Journal(list(runs))),
        transcript=cast(Any, _Transcript(sessions, activity or {})),
        admission=cast(Any, _Admission(runs)),
        delegation_verifier=verifier,
        id_factory=lambda prefix: f"{prefix}-deterministic",
        conversation_retention_days=14,
        retention_clock=lambda: NOW,
    )


def test_active_runs_isolated_by_tenant_and_account_and_limit_applies_to_visible_set() -> None:
    now = NOW.isoformat()
    owners: dict[str, tuple[str, str, str | None]] = {}
    sessions: dict[str, tuple[str, str]] = {}
    # 150 unfinished Runs of unrelated accounts precede the caller's rows.
    for index in range(150):
        run_id = f"other-{index:03d}"
        owners[run_id] = ("someone-else", "tenant-1", f"other-session-{index}")
    for run_id, session_id, owner, tenant in (
        ("own-b", "s-b", "user-1", "tenant-1"),
        ("own-a", "s-a", "user-1", "tenant-1"),
        ("same-name-other-tenant", "s-a", "user-1", "tenant-2"),
        ("other-account", "s-c", "user-2", "tenant-1"),
        ("task-owned", None, "user-1", "tenant-1"),
        ("missing-admission", "s-a", None, "tenant-1"),
    ):
        owners[run_id] = (owner, tenant, session_id)
    for session_id, owner, tenant in (
        ("s-a", "user-1", "tenant-1"),
        ("s-b", "user-1", "tenant-1"),
        ("s-c", "user-2", "tenant-1"),
    ):
        sessions[session_id] = (owner, tenant)
    activity = {session_id: now for session_id in sessions}
    service = _service(runs=owners, sessions=sessions, activity=activity)

    visible = asyncio.run(service.list_active_runs(_identity(), limit=1))
    assert [view.run_id for view in visible] == ["own-b"]
    assert all(view.session_id in {"s-a", "s-b"} for view in visible)
    both = asyncio.run(service.list_active_runs(_identity(), limit=10))
    assert {view.run_id for view in both} == {"own-a", "own-b"}
    assert (
        asyncio.run(service.list_active_runs(_identity("user-2"), limit=10))[0].run_id
        == "other-account"
    )
    assert asyncio.run(service.list_active_runs(_identity(tenant="tenant-2"), limit=10)) == ()


def test_expired_sessions_hidden_from_user_list_but_authoritative_lease_set_keeps_them() -> None:
    now = NOW.isoformat()
    old = (NOW - timedelta(days=14, seconds=1)).isoformat()
    owners = {
        "healthy-run": ("user-1", "tenant-1", "healthy"),
        "expired-run": ("user-1", "tenant-1", "expired"),
        "task-run": ("user-1", "tenant-1", None),
        "other-expired": ("user-2", "tenant-1", "other"),
    }
    sessions = {
        "healthy": ("user-1", "tenant-1"),
        "expired": ("user-1", "tenant-1"),
        "other": ("user-2", "tenant-1"),
    }
    activity = {"healthy": now, "expired": old, "other": old}
    service = _service(runs=owners, sessions=sessions, activity=activity)
    visible = asyncio.run(service.list_active_runs(_identity(), limit=100))
    assert [view.run_id for view in visible] == ["healthy-run"]
    raw = asyncio.run(service.list_active_run_ids_for_reconciliation(_identity()))
    assert raw == frozenset({"healthy-run", "expired-run", "task-run"})
    owned_control = asyncio.run(service.list_owned_active_runs(_identity(), limit=100))
    assert [view.run_id for view in owned_control] == ["healthy-run", "expired-run"]

    guard = RunConcurrencyGuard(max_per_user=1, max_global=10, clock=lambda: 1000.0)
    lease = guard.acquire(tenant_id="tenant-1", owner_ref="user-1")
    guard.bind_run("expired-run", lease)
    # A naive reconciliation with the user-visible set would release this lease.
    assert (
        guard.reconcile_owner_runs(tenant_id="tenant-1", owner_ref="user-1", active_run_ids=raw)
        == 0
    )
    assert guard.active_for_owner(tenant_id="tenant-1", owner_ref="user-1") == 1
    with pytest.raises(CloudConcurrencyExceeded):
        guard.acquire(tenant_id="tenant-1", owner_ref="user-1")
    # Only after the authoritative unfinished set drops the run is it released.
    assert (
        guard.reconcile_owner_runs(
            tenant_id="tenant-1",
            owner_ref="user-1",
            active_run_ids=frozenset({"healthy-run", "task-run"}),
        )
        == 1
    )
    assert guard.active_for_owner(tenant_id="tenant-1", owner_ref="user-1") == 0


def test_delegated_active_runs_require_scope_and_current_grant() -> None:
    now = NOW.isoformat()
    owners = {"run-delegated": ("user-1", "tenant-1", "s-a")}
    sessions = {"s-a": ("user-1", "tenant-1")}
    valid_verifier = _Verifier(current=True)
    service = _service(
        runs=owners, sessions=sessions, activity={"s-a": now}, verifier=valid_verifier
    )
    visible = asyncio.run(service.list_active_runs(_delegated(), limit=10))
    assert [view.run_id for view in visible] == ["run-delegated"]
    # First a principal-wide grant check, then the per-Run resource check.
    assert len(valid_verifier.contexts) == 2
    assert valid_verifier.contexts[1].session_id == "s-a"
    assert valid_verifier.contexts[1].run_id == "run-delegated"

    missing_scope_verifier = _Verifier(current=True)
    missing = _service(
        runs=owners, sessions=sessions, activity={"s-a": now}, verifier=missing_scope_verifier
    )
    with pytest.raises(SessionAccessDenied, match="does not authorize session history"):
        asyncio.run(
            missing.list_active_runs(_delegated(scopes=frozenset({"anime:read"})), limit=10)
        )
    assert missing_scope_verifier.contexts == []

    revoked_verifier = _Verifier(current=False)
    revoked = _service(
        runs=owners, sessions=sessions, activity={"s-a": now}, verifier=revoked_verifier
    )
    with pytest.raises(SessionAccessDenied, match="no longer current"):
        asyncio.run(revoked.list_active_runs(_delegated(), limit=10))
    # Direct owner control-plane projection is not gated by a delegate grant.
    assert asyncio.run(revoked.list_owned_active_runs(_identity()))[0].run_id == "run-delegated"
    # Even if the list is empty, a revoked/missing-scope delegate is rejected.
    empty = _service(runs={}, sessions={}, verifier=_Verifier(current=False))
    with pytest.raises(SessionAccessDenied):
        asyncio.run(empty.list_active_runs(_delegated(), limit=10))
    with pytest.raises(SessionAccessDenied):
        asyncio.run(empty.list_active_runs(_delegated(scopes=frozenset({"anime:read"})), limit=10))


def test_run_missing_transcript_owner_is_not_exposed_even_if_admission_claims_it() -> None:
    service = _service(
        runs={"orphan-run": ("user-1", "tenant-1", "missing-session")},
        sessions={},
        activity={"missing-session": NOW.isoformat()},
    )
    assert asyncio.run(service.list_active_runs(_identity(), limit=100)) == ()
    # Authoritative owned view is for trusted cleanup and still knows the id.
    assert asyncio.run(service.list_active_run_ids_for_reconciliation(_identity())) == frozenset(
        {"orphan-run"}
    )
    with pytest.raises(ValueError):
        asyncio.run(service.list_active_runs(_identity(), limit=0))
