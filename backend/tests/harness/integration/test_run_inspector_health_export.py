"""RI9: bounded Trace Health and safe exports over the same Journal projection."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import make_context, make_run_state

import harness_host.run_inspector as inspector_module
from harness_adapters.fakes.models import FakeModelB
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import SessionAccessDenied, SessionService
from harness_application.sessions.sqlite_transcript import SQLiteTranscript
from harness_core.contracts.events import EventDurability, EventEnvelope, EventType
from harness_core.contracts.execution import RunResult, RunStatus
from harness_core.contracts.journal import JournalCommit
from harness_core.contracts.session import CommandActor, CreateRunCommand
from harness_host.run_inspector import RunInspectorService

CURSOR_KEY = b"ri9-health-export-cursor-key-000001"
CANARY = "RI9-PRIVATE-EXPORT-CANARY"
_TERMINAL = {RunStatus.SUCCEEDED, RunStatus.FAILED, RunStatus.CANCELLED, RunStatus.TIMED_OUT}


def _timestamp(seconds: int = 0) -> str:
    return f"2026-12-02T00:{seconds // 60:02d}:{seconds % 60:02d}Z"


def _identity(principal: str = "user-1") -> AuthenticatedIdentity:
    return AuthenticatedIdentity(
        principal_id=principal,
        principal_kind="user",
        tenant_id="tenant-1",
        roles=frozenset({"user"}),
        scopes=frozenset({"anime:read"}),
        capability_allowlist=frozenset({"anime"}),
        policy_version="policy-1",
    )


def _event(
    sequence: int,
    event_type: EventType,
    payload: dict[str, Any],
    *,
    run_id: str,
    model_call_id: str | None = None,
) -> EventEnvelope:
    return EventEnvelope(
        event_id=f"{run_id}-evt-{sequence:05d}",
        run_id=run_id,
        sequence=sequence,
        occurred_at=_timestamp(sequence),
        event_type=event_type.value,
        payload_type=event_type.value,
        durability=EventDurability.DURABLE_FACT,
        payload=payload,
        model_call_id=model_call_id,
    )


class _Harness:
    def __init__(self, tmp_path: Path) -> None:
        self.journal = SQLiteRunJournal(tmp_path / "journal.sqlite3")
        self.transcript = SQLiteTranscript(tmp_path / "transcript.sqlite3")
        self.sessions = SessionService(
            runtime=make_runtime(model=FakeModelB(), journal=self.journal).runtime,
            journal=self.journal,
            transcript=self.transcript,
        )
        self.inspector = RunInspectorService(
            authorizer=self.sessions,
            reader=self.journal,
            cursor_key=CURSOR_KEY,
            clock=lambda: _timestamp(59),
        )
        self.identity = _identity()
        self.other = _identity("user-2")
        self.session_id = self.sessions.create_session(self.identity).session_id

    def close(self) -> None:
        self.transcript.close()
        self.journal.close()

    async def seed_large_run(self, run_id: str = "run-large", *, tool_pairs: int = 119) -> None:
        actor = CommandActor(
            principal_id=self.identity.principal_id,
            tenant_id=self.identity.tenant_id,
            session_id=self.session_id,
            run_kind="conversation",
            principal_kind="user",
            authorization_subject_ref=self.identity.principal_id,
        )
        request_id = f"request-{run_id}"
        await self.journal.reserve(
            CreateRunCommand(
                command_id=request_id,
                expected_state_version=0,
                actor=actor,
                request=make_run_request(
                    session_id=self.session_id,
                    client_request_id=request_id,
                ),
                execution_context=make_context(
                    principal_id=self.identity.principal_id,
                    tenant_id=self.identity.tenant_id,
                    run_id=run_id,
                    session_id=self.session_id,
                ),
            ),
            run_id=run_id,
        )
        sequence = 0
        version = 0
        state_event = _event(1, EventType.RUN_STARTED, {"status": "running"}, run_id=run_id)
        events: list[EventEnvelope] = [state_event]
        sequence = 1
        for pair in range(tool_pairs):
            sequence += 1
            invocation = f"inv-{pair:03d}"
            events.append(
                _event(
                    sequence,
                    EventType.TOOL_INTENT,
                    {
                        "invocation_id": invocation,
                        "capability_id": "anime",
                        "action_id": "search",
                    },
                    run_id=run_id,
                )
            )
            sequence += 1
            events.append(
                _event(
                    sequence,
                    EventType.TOOL_COMPLETED,
                    {
                        "invocation_id": invocation,
                        "status": "succeeded",
                        "latency_ms": 3,
                        "output_digest": "sha256:deadbeef",
                    },
                    run_id=run_id,
                )
            )
        sequence += 1
        events.append(
            _event(
                sequence,
                EventType.RUN_COMPLETED,
                {
                    "status": "succeeded",
                    "final_answer": CANARY,
                    "error_message": CANARY,
                },
                run_id=run_id,
            )
        )
        version = 1
        # The Journal admits one state transition per commit; append the events
        # in one commit while keeping the state/event invariant.
        state = make_run_state(
            run_id=run_id,
            state_version=version,
            status=RunStatus.SUCCEEDED,
            last_durable_sequence=sequence,
            updated_at=_timestamp(sequence),
        )
        await self.journal.commit(
            JournalCommit(
                run_id=run_id,
                expected_state_version=0,
                new_state=state,
                events=tuple(events),
                run_result=RunResult(
                    run_id=run_id,
                    status=RunStatus.SUCCEEDED,
                    finished_at=_timestamp(sequence),
                ),
            )
        )

    async def seed_running_run(self, run_id: str = "run-running") -> None:
        actor = CommandActor(
            principal_id=self.identity.principal_id,
            tenant_id=self.identity.tenant_id,
            session_id=self.session_id,
            run_kind="conversation",
            principal_kind="user",
            authorization_subject_ref=self.identity.principal_id,
        )
        request_id = f"request-{run_id}"
        await self.journal.reserve(
            CreateRunCommand(
                command_id=request_id,
                expected_state_version=0,
                actor=actor,
                request=make_run_request(
                    session_id=self.session_id,
                    client_request_id=request_id,
                ),
                execution_context=make_context(
                    principal_id=self.identity.principal_id,
                    tenant_id=self.identity.tenant_id,
                    run_id=run_id,
                    session_id=self.session_id,
                ),
            ),
            run_id=run_id,
        )
        events = (
            _event(1, EventType.RUN_STARTED, {"status": "running"}, run_id=run_id),
            _event(
                2,
                EventType.MODEL_STARTED,
                {
                    "model_call_id": "mc-1",
                    "context_snapshot_ref": "snapshot-1",
                    "context_snapshot_hash": "sha256:ctx",
                    "compaction_count": 0,
                },
                run_id=run_id,
                model_call_id="mc-1",
            ),
            _event(
                3,
                EventType.TOOL_INTENT,
                {
                    "invocation_id": "inv-1",
                    "capability_id": "anime",
                    "action_id": "search",
                },
                run_id=run_id,
                model_call_id="mc-1",
            ),
        )
        await self.journal.commit(
            JournalCommit(
                run_id=run_id,
                expected_state_version=0,
                new_state=make_run_state(
                    run_id=run_id,
                    state_version=1,
                    status=RunStatus.RUNNING,
                    last_durable_sequence=3,
                    updated_at=_timestamp(3),
                ),
                events=events,
            )
        )


def test_health_reports_partial_page_without_false_terminal_issues(tmp_path: Path) -> None:
    harness = _Harness(tmp_path)
    try:
        asyncio.run(harness.seed_large_run())
        snapshot = asyncio.run(
            harness.inspector.snapshot(
                harness.identity, session_id=harness.session_id, run_id="run-large", page_size=200
            )
        )
        assert len(snapshot.events) == 200
        assert snapshot.health.checked_range["through_sequence"] == 200
        codes = {issue.code for issue in snapshot.health.issues}
        assert "missing_terminal" not in codes
        assert "incomplete_operation" not in codes

        report = asyncio.run(
            harness.inspector.health(
                harness.identity, session_id=harness.session_id, run_id="run-large"
            )
        )
        body = report.to_dict()
        assert body["schema_version"] == "1.0"
        assert body["health"]["through_sequence"] == 240
        assert body["health"]["phase"] == "ok"
        assert body["health"]["coverage"] == "durable_only"
        assert body["health"]["checked_range"] == {
            "earliest_sequence": 1,
            "through_sequence": 240,
        }
        assert body["health"]["issues"] == []
    finally:
        harness.close()


def test_export_uses_the_safe_projection_and_reports_completeness(tmp_path: Path) -> None:
    harness = _Harness(tmp_path)
    try:
        asyncio.run(harness.seed_large_run())
        bundle = asyncio.run(
            harness.inspector.export(
                harness.identity, session_id=harness.session_id, run_id="run-large"
            )
        )
        body = bundle.to_dict()
        assert body["schema_version"] == "1.0"
        assert body["truncated_events"] is False
        assert body["through_sequence"] == 240
        assert body["earliest_sequence"] == 1
        assert body["generated_at"] == _timestamp(59)
        assert len(body["events"]) == 240
        assert body["run"]["execution_state"] == "succeeded"
        assert body["health"]["phase"] == "ok"
        # The export reuses the same whitelist: free text never reaches it.
        serialized = json.dumps(body)
        assert CANARY not in serialized
        assert "final_answer" not in serialized
    finally:
        harness.close()


def test_export_bounds_the_authorized_range(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness = _Harness(tmp_path)
    try:
        asyncio.run(harness.seed_large_run())
        monkeypatch.setattr(inspector_module, "EXPORT_MAX_EVENTS", 4)
        bundle = asyncio.run(
            harness.inspector.export(
                harness.identity, session_id=harness.session_id, run_id="run-large"
            )
        )
        body = bundle.to_dict()
        assert body["truncated_events"] is True
        assert body["through_sequence"] == 240
        assert len(body["events"]) == 4
        assert body["health"]["checked_range"]["through_sequence"] == 4
        assert "missing_terminal" not in {issue["code"] for issue in body["health"]["issues"]}
    finally:
        harness.close()


def test_health_and_export_keep_pending_work_visible(tmp_path: Path) -> None:
    harness = _Harness(tmp_path)
    try:
        asyncio.run(harness.seed_running_run())
        health = asyncio.run(
            harness.inspector.health(
                harness.identity, session_id=harness.session_id, run_id="run-running"
            )
        )
        assert health.health.phase == "ok"
        assert health.health.checked_range == {
            "earliest_sequence": 1,
            "through_sequence": 3,
        }
        bundle = asyncio.run(
            harness.inspector.export(
                harness.identity, session_id=harness.session_id, run_id="run-running"
            )
        )
        body = bundle.to_dict()
        assert body["truncated_events"] is False
        assert body["run"]["execution_state"] == "running"
        assert "missing_terminal" not in {issue["code"] for issue in body["health"]["issues"]}
        operations = {operation.operation_id: operation for operation in bundle.operations}
        tool = next(operation for operation in operations.values() if operation.kind == "tool")
        assert tool.execution_state == "intent_recorded"
    finally:
        harness.close()


def test_health_and_export_never_write(tmp_path: Path) -> None:
    harness = _Harness(tmp_path)
    try:
        asyncio.run(harness.seed_large_run(tool_pairs=2))
        statements: list[str] = []
        for connection in (
            harness.journal._connection,
            harness.journal._read_connection,
        ):
            connection.set_trace_callback(statements.append)
        try:
            asyncio.run(
                harness.inspector.health(
                    harness.identity,
                    session_id=harness.session_id,
                    run_id="run-large",
                )
            )
            asyncio.run(
                harness.inspector.export(
                    harness.identity,
                    session_id=harness.session_id,
                    run_id="run-large",
                )
            )
        finally:
            for connection in (
                harness.journal._connection,
                harness.journal._read_connection,
            ):
                connection.set_trace_callback(None)
        writes = [
            statement
            for statement in statements
            if statement.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE", "REPLACE"))
        ]
        assert writes == []
        assert any(statement.lstrip().upper().startswith("SELECT") for statement in statements)
    finally:
        harness.close()


def test_health_and_export_reject_unavailable_runs(tmp_path: Path) -> None:
    harness = _Harness(tmp_path)
    try:
        asyncio.run(harness.seed_large_run())
        with pytest.raises(SessionAccessDenied):
            asyncio.run(
                harness.inspector.health(
                    harness.other, session_id=harness.session_id, run_id="run-large"
                )
            )
        with pytest.raises(SessionAccessDenied):
            asyncio.run(
                harness.inspector.export(
                    harness.other, session_id=harness.session_id, run_id="run-large"
                )
            )
    finally:
        harness.close()
