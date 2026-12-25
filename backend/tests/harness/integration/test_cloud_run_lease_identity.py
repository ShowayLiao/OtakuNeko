"""R01A: lease quota follows the trusted authorized subject across actors and tenants."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import pytest
from tests.harness.batch02_support import make_run_request
from tests.harness.support import FIXED_NOW, make_context, make_run_state

from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import SessionAccessDenied, SessionService
from harness_application.sessions.sqlite_transcript import SQLiteTranscript
from harness_core.contracts.execution import RunResult, RunStatus
from harness_core.contracts.journal import JournalCommit
from harness_core.contracts.models import Disposition, FinalAnswer
from harness_core.contracts.session import CommandActor, CreateRunCommand
from otakuneko_backend.cloud_guard import CloudConcurrencyExceeded, RunConcurrencyGuard

NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


def _identity(
    principal: str,
    *,
    tenant: str,
    kind: str = "user",
    subject: str | None = None,
    delegation: str | None = None,
    scopes: frozenset[str] = frozenset({"anime:read"}),
) -> AuthenticatedIdentity:
    return AuthenticatedIdentity(
        principal_id=principal,
        principal_kind=cast(Any, kind),
        tenant_id=tenant,
        roles=frozenset({"user" if kind == "user" else "agent"}),
        scopes=scopes,
        capability_allowlist=frozenset({"anime"}),
        policy_version="policy-1",
        authorization_subject_ref=subject,
        delegation_ref=delegation,
    )


def _alice_direct() -> AuthenticatedIdentity:
    return _identity("alice", tenant="tenant-1")


def _alice_delegated() -> AuthenticatedIdentity:
    return _identity(
        "system:agent-1",
        tenant="tenant-1",
        kind="system",
        subject="alice",
        delegation="grant-1",
        scopes=frozenset({"session:read", "anime:read"}),
    )


class _Verifier:
    def __init__(self, current: bool = True) -> None:
        self.current = current
        self.contexts: list[Any] = []

    async def is_current(self, context: Any) -> bool:
        self.contexts.append(context)
        return self.current


async def _seed_run(
    journal: SQLiteRunJournal,
    transcript: SQLiteTranscript,
    *,
    run_id: str,
    identity: AuthenticatedIdentity,
    session_id: str,
    terminal: bool = False,
    session_created_at: datetime = NOW,
) -> None:
    transcript.create_session(
        session_id,
        owner_ref=identity.owner_ref,
        tenant_id=identity.tenant_id,
        created_at=session_created_at.isoformat(),
    )
    actor = CommandActor(
        principal_id=identity.principal_id,
        principal_kind=identity.principal_kind,
        authorization_subject_ref=identity.authorization_subject_ref,
        delegation_ref=identity.delegation_ref,
        tenant_id=identity.tenant_id,
        session_id=session_id,
    )
    request = make_run_request(session_id=session_id, client_request_id=f"request-{run_id}")
    context = make_context(
        principal_id=identity.principal_id,
        principal_kind=identity.principal_kind,
        authorization_subject_ref=identity.authorization_subject_ref,
        delegation_ref=identity.delegation_ref,
        tenant_id=identity.tenant_id,
        roles=identity.roles,
        scopes=identity.scopes,
        run_id=run_id,
        trace_id=f"trace-{run_id}",
        session_id=session_id,
        capability_allowlist=identity.capability_allowlist,
        policy_version=identity.policy_version,
    )
    command = CreateRunCommand(
        command_id=f"request-{run_id}",
        expected_state_version=0,
        actor=actor,
        request=request,
        execution_context=context,
    )
    await journal.reserve(command, run_id=run_id)
    await journal.commit(
        JournalCommit(
            run_id=run_id,
            expected_state_version=0,
            new_state=make_run_state(run_id=run_id, state_version=1, status=RunStatus.RUNNING),
        )
    )
    if terminal:
        await journal.commit(
            JournalCommit(
                run_id=run_id,
                expected_state_version=1,
                new_state=make_run_state(
                    run_id=run_id, state_version=2, status=RunStatus.SUCCEEDED
                ),
                run_result=RunResult(
                    run_id=run_id,
                    status=RunStatus.SUCCEEDED,
                    finished_at=FIXED_NOW,
                    final_output_ref=f"answer:{run_id}",
                ),
                final_answer=FinalAnswer(disposition=Disposition.ANSWERED, content="answer"),
            )
        )


def test_lease_scope_uses_subject_and_tenant_across_direct_and_delegated_runs(
    tmp_path,
) -> None:
    journal = SQLiteRunJournal(tmp_path / "journal.sqlite3")
    transcript = SQLiteTranscript(tmp_path / "transcript.sqlite3")
    verifier = _Verifier(current=True)
    try:
        service = SessionService(
            runtime=cast(Any, None),
            journal=journal,
            transcript=transcript,
            delegation_verifier=verifier,
            id_factory=lambda prefix: f"{prefix}-deterministic",
            conversation_retention_days=14,
            retention_clock=lambda: NOW,
        )

        async def seed() -> None:
            await _seed_run(
                journal,
                transcript,
                run_id="run-direct",
                identity=_alice_direct(),
                session_id="s-direct",
            )
            await _seed_run(
                journal,
                transcript,
                run_id="run-delegated",
                identity=_alice_delegated(),
                session_id="s-delegated",
            )
            # Another resource owned by Alice (a separate Session).
            await _seed_run(
                journal,
                transcript,
                run_id="run-resource2",
                identity=_alice_direct(),
                session_id="s-resource2",
            )
            await _seed_run(
                journal,
                transcript,
                run_id="run-expired",
                identity=_alice_direct(),
                session_id="s-expired",
                session_created_at=NOW - timedelta(days=15),
            )
            await _seed_run(
                journal,
                transcript,
                run_id="run-bob",
                identity=_identity("bob", tenant="tenant-1"),
                session_id="s-bob",
            )
            await _seed_run(
                journal,
                transcript,
                run_id="run-tenant2",
                identity=_identity("alice", tenant="tenant-2"),
                session_id="s-tenant2",
            )
            await _seed_run(
                journal,
                transcript,
                run_id="run-terminal",
                identity=_alice_direct(),
                session_id="s-terminal",
                terminal=True,
            )

        asyncio.run(seed())
        expected_authoritative = frozenset(
            {"run-direct", "run-delegated", "run-resource2", "run-expired"}
        )
        expected_visible = frozenset({"run-direct", "run-delegated", "run-resource2"})

        # 1. Ordinary direct user, 2. same subject's own + delegated runs,
        # 3. same subject on another authorized resource, 7. tenant isolation.
        assert (
            asyncio.run(service.list_active_run_ids_for_reconciliation(_alice_direct()))
            == expected_authoritative
        )
        assert (
            asyncio.run(service.list_active_run_ids_for_reconciliation(_alice_delegated()))
            == expected_authoritative
        )
        assert asyncio.run(
            service.list_active_run_ids_for_reconciliation(_identity("bob", tenant="tenant-1"))
        ) == frozenset({"run-bob"})
        assert asyncio.run(
            service.list_active_run_ids_for_reconciliation(_identity("alice", tenant="tenant-2"))
        ) == frozenset({"run-tenant2"})

        direct_visible = asyncio.run(service.list_active_runs(_alice_direct(), limit=100))
        assert {view.run_id for view in direct_visible} == expected_visible
        delegated_visible = asyncio.run(service.list_active_runs(_alice_delegated(), limit=100))
        assert {view.run_id for view in delegated_visible} == expected_visible
        owned_control = asyncio.run(service.list_owned_active_runs(_alice_direct(), limit=100))
        # The trusted lifecycle view retains the expired-Session Run.
        assert {view.run_id for view in owned_control} == expected_authoritative

        # 5. Session retention expiry hides the Run from user visibility but
        # never removes it from the authoritative unfinished lease set.
        assert "run-expired" not in {view.run_id for view in direct_visible}
        assert "run-expired" in expected_authoritative

        # Direct and delegated actors of Alice share one per-user lease quota.
        guard = RunConcurrencyGuard(max_per_user=1, max_global=10)
        direct_lease = guard.acquire(tenant_id="tenant-1", owner_ref="alice")
        guard.bind_run("run-direct", direct_lease)
        live_direct = asyncio.run(service.list_active_run_ids_for_reconciliation(_alice_direct()))
        # The delegated actor's reconcile shares the same authoritative scope:
        # the still-running direct Run keeps its lease held.
        assert (
            guard.reconcile_owner_runs(
                tenant_id="tenant-1", owner_ref="alice", active_run_ids=live_direct
            )
            == 0
        )
        with pytest.raises(CloudConcurrencyExceeded) as denied:
            guard.acquire(tenant_id="tenant-1", owner_ref="alice")
        assert denied.value.reason == "per_user_limit"
        assert guard.active_for_owner(tenant_id="tenant-1", owner_ref="alice") == 1
        # Other subjects and same-named subject in another tenant are isolated.
        bob_lease = guard.acquire(tenant_id="tenant-1", owner_ref="bob")
        tenant2_lease = guard.acquire(tenant_id="tenant-2", owner_ref="alice")
        guard.bind_run("run-bob", bob_lease)
        guard.bind_run("run-tenant2", tenant2_lease)
        assert guard.active_for_owner(tenant_id="tenant-1", owner_ref="bob") == 1
        assert guard.active_for_owner(tenant_id="tenant-2", owner_ref="alice") == 1

        # 4. Revocation hides delegated reads and rejects new principal-wide
        # reads, but an unfinished Run retains its subject lease until terminal.
        verifier.current = False
        with pytest.raises(SessionAccessDenied):
            asyncio.run(service.list_active_runs(_alice_delegated(), limit=100))
        still_live = asyncio.run(service.list_active_run_ids_for_reconciliation(_alice_delegated()))
        assert "run-delegated" in still_live
        assert (
            guard.reconcile_owner_runs(
                tenant_id="tenant-1", owner_ref="alice", active_run_ids=still_live
            )
            == 0
        )
        assert guard.active_for_owner(tenant_id="tenant-1", owner_ref="alice") == 1

        # Terminal Runs are excluded by the scoped query; once the authoritative
        # set reports the bound Run terminal, reconciliation releases promptly.
        assert "run-terminal" not in still_live
        after_finish = still_live - {"run-direct"}
        assert (
            guard.reconcile_owner_runs(
                tenant_id="tenant-1", owner_ref="alice", active_run_ids=after_finish
            )
            == 1
        )
        assert guard.active_for_owner(tenant_id="tenant-1", owner_ref="alice") == 0
        replacement = guard.acquire(tenant_id="tenant-1", owner_ref="alice")
        guard.release(replacement)
        # Other owners/tenants were never affected by Alice's reconciliation.
        assert guard.active_for_owner(tenant_id="tenant-1", owner_ref="bob") == 1
        assert guard.active_for_owner(tenant_id="tenant-2", owner_ref="alice") == 1
        guard.release(bob_lease)
        guard.release(tenant2_lease)
    finally:
        journal.close()
        transcript.close()
