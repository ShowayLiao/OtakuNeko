"""SessionService-level checks for the Run lifecycle projection contract.

These run against the real SQLite Journal (outbox included) and an in-memory
transcript, so they cover the application layer's unread projection and batch
status lookup without HTTP.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from tests.harness.batch02_support import make_runtime
from tests.harness.integration.test_core_v2_early_dispatch import (
    _GatedReadTool,
    _identity,
)
from tests.harness.support import FIXED_NOW

from harness_adapters.fakes.models import fake_model_capabilities
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import SessionAccessDenied, SessionService
from harness_core.contracts.execution import RunRequest, UserInput
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelCompleted,
    ModelDecision,
    ModelResponse,
    ModelStreamOpened,
)
from otakuneko_backend.browser_agent import BROWSER_AGENT_PROFILE_ID


class _FinalModel:
    capabilities = fake_model_capabilities()

    async def infer(self, request):  # pragma: no cover - stream-capable model
        raise AssertionError("the scripted model should stream")

    async def stream_control(self, request) -> AsyncIterator:
        yield ModelStreamOpened(
            model_call_id=request.model_call_id,
            provider_id="application-events-test",
            ordered_offset=0,
        )
        yield ModelCompleted(
            model_call_id=request.model_call_id,
            response=ModelResponse(
                model_call_id=request.model_call_id,
                provider_id="application-events-test",
                model_id="scripted-v1",
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(
                        disposition=Disposition.ANSWERED,
                        content="synthetic background answer",
                    ),
                ),
                finish_reason=FinishReason.STOP,
            ),
            ordered_offset=1,
        )


def _service(tmp_path: Path) -> tuple[SessionService, SQLiteRunJournal]:
    journal = SQLiteRunJournal(tmp_path / "journal.db")
    harness = make_runtime(model=_FinalModel(), tool=_GatedReadTool(), journal=journal)
    ids = iter(range(1, 1000))
    service = SessionService(
        runtime=harness.runtime,
        journal=journal,
        id_factory=lambda prefix: f"{prefix}-{next(ids)}",
        clock=lambda: FIXED_NOW,
    )
    return service, journal


def _request(session_id: str, client_request_id: str) -> RunRequest:
    return RunRequest(
        session_id=session_id,
        input=UserInput(text="background request"),
        agent_profile_ref=BROWSER_AGENT_PROFILE_ID,
        client_request_id=client_request_id,
    )


def _delegated_identity(*, scopes: frozenset[str]) -> AuthenticatedIdentity:
    return AuthenticatedIdentity(
        principal_id="agent-1",
        principal_kind="user",
        tenant_id="tenant-1",
        roles=frozenset({"user"}),
        scopes=scopes,
        capability_allowlist=frozenset({"anime"}),
        policy_version="policy-1",
        authorization_subject_ref="user-1",
        delegation_ref="grant-1",
    )


def test_session_summary_unread_and_events_project_terminal_run(tmp_path: Path) -> None:
    service, journal = _service(tmp_path)

    async def scenario() -> None:
        identity = _identity()
        session = service.create_session(identity)
        await service.run(identity, _request(session.session_id, "request-1"))

        summaries = await service.list_session_summaries(identity)
        summary = next(item for item in summaries if item.session_id == session.session_id)
        assert summary.active_run_id is None
        assert summary.last_run is not None
        assert summary.last_run.status == "succeeded"
        assert summary.read_state.unread_count == 1
        assert summary.read_state.unread_run_id == summary.last_run.run_id
        assert summary.read_state.read_position == 0
        assert summary.read_state.max_position >= 1

        head, earliest = await service.application_event_position(identity)
        assert head >= 1
        # The outbox is append-only and its sequence is database-wide, so
        # interleaved rows of other owners are not missing history: the
        # resumable watermark stays at the beginning.
        assert earliest == 0
        events = await service.list_application_events(identity, after_sequence=0, limit=100)
        types = [event.event_type for event in events]
        assert "run.state" in types
        assert "run.result_readable" in types
        readable = next(event for event in events if event.event_type == "run.result_readable")
        # Only the run's identity and cursor position, never conversation text.
        assert set(readable.payload) == {
            "run_id",
            "session_id",
            "position",
            "state_version",
        }

        statuses = await service.run_statuses(identity, (summary.last_run.run_id, "run-missing"))
        assert [view.state.run_id for view in statuses] == [summary.last_run.run_id]
        assert statuses[0].session_id == session.session_id

        state = await service.mark_session_read(
            identity, session.session_id, summary.read_state.max_position
        )
        assert state.unread_count == 0
        assert state.read_position == summary.read_state.max_position
        # A stale acknowledgement never moves the watermark backwards.
        stale = await service.mark_session_read(identity, session.session_id, 0)
        assert stale.read_position == state.read_position
        assert stale.unread_count == 0

        summaries = await service.list_session_summaries(identity)
        summary = next(item for item in summaries if item.session_id == session.session_id)
        assert summary.read_state.unread_count == 0

    try:
        asyncio.run(scenario())
    finally:
        journal.close()


def test_event_cursor_pages_and_owner_scope(tmp_path: Path) -> None:
    service, journal = _service(tmp_path)

    async def scenario() -> None:
        identity = _identity()
        session = service.create_session(identity)
        await service.run(identity, _request(session.session_id, "request-1"))
        first_page = await service.list_application_events(identity, after_sequence=0, limit=1)
        assert len(first_page) == 1
        second_page = await service.list_application_events(
            identity, after_sequence=first_page[0].sequence, limit=100
        )
        assert second_page
        assert second_page[0].sequence > first_page[0].sequence

    try:
        asyncio.run(scenario())
    finally:
        journal.close()


def test_global_event_surface_requires_current_delegation(tmp_path: Path) -> None:
    service, journal = _service(tmp_path)

    async def scenario() -> None:
        owner = _identity()
        # The owner path is unchanged: no delegation, no extra guard.
        assert await service.list_application_events(owner, after_sequence=0, limit=10) == ()
        assert await service.application_event_position(owner) == (0, 0)

        # A delegated actor without ``session:read`` must not learn about the
        # owner's Run/Session event surface, even through the global stream.
        unauthorized = _delegated_identity(scopes=frozenset({"anime:read"}))
        with pytest.raises(SessionAccessDenied):
            await service.list_application_events(unauthorized, after_sequence=0, limit=10)
        with pytest.raises(SessionAccessDenied):
            await service.application_event_position(unauthorized)

        # Holding the scope is not enough when the grant verifier is missing.
        scoped = _delegated_identity(scopes=frozenset({"session:read"}))
        with pytest.raises(SessionAccessDenied):
            await service.list_application_events(scoped, after_sequence=0, limit=10)
        with pytest.raises(SessionAccessDenied):
            await service.application_event_position(scoped)

    try:
        asyncio.run(scenario())
    finally:
        journal.close()
