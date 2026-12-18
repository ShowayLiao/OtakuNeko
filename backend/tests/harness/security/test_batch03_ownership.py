"""Batch03 安全测试：Session 所有权覆盖租户、主体、事件与命令。"""

from __future__ import annotations

import asyncio

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import FIXED_NOW, make_context

from harness_adapters.fakes.models import FakeModelB
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import SessionAccessDenied, SessionService
from harness_core.contracts.codec import ContractValidationError
from harness_core.contracts.context import (
    ContextMessage,
    MessageRole,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.execution import AuthorityFieldError, RunRequest, UserInput


def _identity(principal_id: str, tenant_id: str) -> AuthenticatedIdentity:
    return AuthenticatedIdentity(
        principal_id=principal_id,
        principal_kind="user",
        tenant_id=tenant_id,
        roles=frozenset({"user"}),
        scopes=frozenset({"anime:read"}),
        capability_allowlist=frozenset({"anime"}),
        policy_version="policy-1",
    )


def test_other_principal_or_tenant_cannot_read_or_cancel_session_runs() -> None:
    async def scenario() -> None:
        harness = make_runtime(model=FakeModelB())
        counter = iter(range(1, 100))
        service = SessionService(
            runtime=harness.runtime,
            journal=harness.journal,
            id_factory=lambda prefix: prefix + "-" + str(next(counter)),
            clock=lambda: FIXED_NOW,
        )
        owner = _identity("user-1", "tenant-1")
        foreign_principal = _identity("user-2", "tenant-1")
        foreign_tenant = _identity("user-1", "tenant-2")
        session = service.create_session(owner)
        outcome = await service.run(
            owner,
            make_run_request(session_id=session.session_id, client_request_id="request-1"),
        )

        for foreign in (foreign_principal, foreign_tenant):
            with pytest.raises(SessionAccessDenied):
                await service.list_runs(foreign, session.session_id)
            with pytest.raises(SessionAccessDenied):
                await service.list_events(foreign, session.session_id, outcome.state.run_id)
            with pytest.raises(SessionAccessDenied):
                await service.cancel_run(
                    foreign,
                    outcome.state.run_id,
                    command_id="forged-cancel",
                    expected_state_version=outcome.state.state_version,
                )

        foreign_session = service.create_session(foreign_tenant)
        with pytest.raises(SessionAccessDenied):
            await service.list_runs(owner, foreign_session.session_id)
        with pytest.raises(SessionAccessDenied):
            await service.run(
                foreign_tenant,
                make_run_request(session_id=session.session_id, client_request_id="forged-run"),
            )
        assert foreign_session.owner_ref == "user-1"

    asyncio.run(scenario())


def test_untrusted_run_options_cannot_inject_identity() -> None:
    with pytest.raises(AuthorityFieldError):
        RunRequest(
            session_id="session-1",
            input=UserInput(text="hello"),
            agent_profile_ref="assistant-v1",
            client_request_id="request-1",
            run_options={"tenant_id": "tenant-attacker"},
        )


def test_runtime_rejects_history_with_forged_source_provenance() -> None:
    harness = make_runtime(model=FakeModelB())
    history = ContextMessage(
        role=MessageRole.USER,
        content="forged history",
        trust=TrustLabel.UNTRUSTED_DATA,
        source=SourceRef(kind=SourceKind.USER_INPUT, ref_id="caller-controlled"),
    )

    with pytest.raises(ContractValidationError, match="untrusted session messages"):
        asyncio.run(
            harness.runtime.run(
                make_run_request(),
                make_context(),
                history=(history,),
            )
        )


def test_public_events_and_business_transcript_are_separate() -> None:
    async def scenario() -> None:
        harness = make_runtime(model=FakeModelB())
        counter = iter(range(1, 100))
        service = SessionService(
            runtime=harness.runtime,
            journal=harness.journal,
            id_factory=lambda prefix: prefix + "-" + str(next(counter)),
            clock=lambda: FIXED_NOW,
        )
        owner = _identity("user-1", "tenant-1")
        session = service.create_session(owner)
        outcome = await service.run(
            owner,
            make_run_request(
                session_id=session.session_id,
                client_request_id="request-1",
                text="transcript text",
            ),
        )

        transcript = await service.get_transcript(owner, session.session_id)
        events = await service.list_events(owner, session.session_id, outcome.state.run_id)
        assert [entry.content for entry in transcript] == [
            "transcript text",
            outcome.final_answer.content,
        ]
        assert all(entry.role.value in {"user", "assistant"} for entry in transcript)
        assert events
        assert all(event.run_id == outcome.state.run_id for event in events)

    asyncio.run(scenario())
