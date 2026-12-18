"""RI2: read-side Run Inspector projections over durable Journal facts.

The Inspector is a read-only projection: it must not mutate the Journal or the
Transcript, must never expose free text or unknown payload fields, and must keep
operation/relation ids stable for the same durable facts.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import FIXED_NOW, make_context, make_run_state

from harness_adapters.fakes.models import FakeModelB
from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import SessionAccessDenied, SessionService
from harness_application.sessions.sqlite_transcript import SQLiteTranscript
from harness_core.contracts.events import EventDurability, EventEnvelope, EventType
from harness_core.contracts.execution import RunResult, RunStatus
from harness_core.contracts.journal import JournalCommit
from harness_core.contracts.session import CommandActor, CreateRunCommand
from harness_host.run_inspector import (
    InspectorCursorError,
    InspectorRunNotFound,
    InspectorSnapshotRequired,
    RunInspectorService,
)

CURSOR_KEY = b"ri2-test-cursor-key-000000000001"

_TERMINAL_EVENTS: dict[RunStatus, EventType] = {
    RunStatus.SUCCEEDED: EventType.RUN_COMPLETED,
    RunStatus.FAILED: EventType.RUN_FAILED,
    RunStatus.CANCELLED: EventType.RUN_CANCELLED,
    RunStatus.TIMED_OUT: EventType.RUN_TIMED_OUT,
}


def _identity(principal_id: str = "user-1", tenant_id: str = "tenant-1") -> AuthenticatedIdentity:
    return AuthenticatedIdentity(
        principal_id=principal_id,
        principal_kind="user",
        tenant_id=tenant_id,
        roles=frozenset({"user"}),
        scopes=frozenset({"anime:read"}),
        capability_allowlist=frozenset({"anime"}),
        policy_version="policy-1",
    )


def _actor(identity: AuthenticatedIdentity, session_id: str) -> CommandActor:
    return CommandActor(
        principal_id=identity.principal_id,
        tenant_id=identity.tenant_id,
        session_id=session_id,
        run_kind="conversation",
        principal_kind=identity.principal_kind,
        authorization_subject_ref=identity.principal_id,
    )


def _timestamp(offset_seconds: int) -> str:
    base = 0
    hours, minutes, seconds = 0, 0, offset_seconds
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"2026-10-28T{base + hours:02d}:{minutes:02d}:{seconds:02d}Z"


def _event(
    sequence: int,
    event_type: EventType,
    payload: dict[str, Any] | None = None,
    *,
    run_id: str = "run-1",
    event_id: str | None = None,
    occurred_at: str | None = None,
    **ids: Any,
) -> EventEnvelope:
    return EventEnvelope(
        event_id=event_id or f"{run_id}-evt-{sequence:04d}",
        run_id=run_id,
        sequence=sequence,
        occurred_at=occurred_at or _timestamp(sequence),
        event_type=event_type.value,
        payload_type=event_type.value,
        durability=EventDurability.DURABLE_FACT,
        payload=dict(payload or {}),
        **ids,
    )


def _is_write(statement: str) -> bool:
    normalized = statement.lstrip().upper()
    return normalized.startswith(("INSERT", "UPDATE", "DELETE", "REPLACE"))


class InspectorHarness:
    def __init__(self, tmp_path: Path) -> None:
        self.journal = SQLiteRunJournal(tmp_path / "journal.sqlite3")
        self.transcript = SQLiteTranscript(tmp_path / "transcript.sqlite3")
        runtime_harness = make_runtime(model=FakeModelB(), journal=self.journal)
        self.service = SessionService(
            runtime=runtime_harness.runtime,
            journal=self.journal,
            transcript=self.transcript,
        )
        self.inspector = RunInspectorService(
            authorizer=self.service,
            reader=self.journal,
            cursor_key=CURSOR_KEY,
        )
        self.user = _identity()
        self.other = _identity("user-2", "tenant-2")
        self.run_sessions: dict[str, str] = {}
        self.journal_statements: list[str] = []
        self.journal._connection.set_trace_callback(self.journal_statements.append)
        self.journal._read_connection.set_trace_callback(self.journal_statements.append)

    def new_session(self, identity: AuthenticatedIdentity | None = None) -> str:
        return self.service.create_session(identity or self.user).session_id

    async def create_run(
        self,
        run_id: str,
        *,
        identity: AuthenticatedIdentity | None = None,
        session_id: str | None = None,
        status: RunStatus = RunStatus.RUNNING,
    ) -> str:
        owner = identity or self.user
        session = session_id or self.new_session(owner)
        request_id = f"request-{run_id}"
        command = CreateRunCommand(
            command_id=request_id,
            expected_state_version=0,
            actor=_actor(owner, session),
            request=make_run_request(
                session_id=session,
                client_request_id=request_id,
            ),
            execution_context=make_context(
                principal_id=owner.principal_id,
                tenant_id=owner.tenant_id,
                run_id=run_id,
                session_id=session,
            ),
        )
        await self.journal.reserve(command, run_id=run_id)
        self.run_sessions[run_id] = session
        if status is not RunStatus.RUNNING:
            raise AssertionError(
                "reserve only seeds a running chain; commit the first state instead"
            )
        return session

    async def commit(
        self,
        run_id: str,
        *,
        version: int,
        last_sequence: int,
        events: tuple[EventEnvelope, ...] = (),
        status: RunStatus = RunStatus.RUNNING,
        updated_at: str | None = None,
        terminal_error: str | None = None,
        run_result: RunResult | None = None,
    ) -> None:
        finished_at = updated_at or _timestamp(max(last_sequence, 1))
        state = make_run_state(
            run_id=run_id,
            state_version=version,
            status=status,
            last_durable_sequence=last_sequence,
            updated_at=finished_at,
            terminal_error=terminal_error,
        )
        if status in _TERMINAL_EVENTS and run_result is None:
            run_result = RunResult(
                run_id=run_id,
                status=status,
                finished_at=finished_at,
            )
        await self.journal.commit(
            JournalCommit(
                run_id=run_id,
                expected_state_version=version - 1,
                new_state=state,
                events=events,
                run_result=run_result,
            )
        )

    async def start_run(self, run_id: str = "run-1", **kwargs: Any) -> None:
        await self.create_run(run_id, **kwargs)
        await self.commit(
            run_id,
            version=1,
            last_sequence=1,
            events=(
                _event(
                    1,
                    EventType.RUN_STARTED,
                    {"status": "running"},
                    run_id=run_id,
                ),
            ),
        )

    async def seed_completed_model_tool_run(self, run_id: str = "run-1") -> None:
        await self.start_run(run_id)
        await self.commit(
            run_id,
            version=2,
            last_sequence=2,
            events=(
                _event(
                    2,
                    EventType.MODEL_STARTED,
                    {
                        "model_call_id": "mc-1",
                        "context_snapshot_ref": "ctx-1",
                        "context_snapshot_hash": "hash-1",
                        "compaction_count": 0,
                    },
                    run_id=run_id,
                ),
            ),
        )
        await self.commit(
            run_id,
            version=3,
            last_sequence=4,
            events=(
                _event(
                    3,
                    EventType.TOOL_INTENT,
                    {"invocation_id": "inv-1", "capability_id": "anime", "action_id": "search"},
                    run_id=run_id,
                    model_call_id="mc-1",
                ),
                _event(
                    4,
                    EventType.TOOL_COMPLETED,
                    {
                        "invocation_id": "inv-1",
                        "status": "succeeded",
                        "latency_ms": 5,
                        "output_digest": "digest-1",
                    },
                    run_id=run_id,
                ),
            ),
        )
        await self.commit(
            run_id,
            version=4,
            last_sequence=5,
            events=(
                _event(
                    5,
                    EventType.MODEL_COMPLETED,
                    {
                        "model_call_id": "mc-1",
                        "finish_reason": "stop",
                        "latency_ms": 7,
                        "usage": {"input_tokens": 100, "output_tokens": 20},
                        "decision": {"kind": "final"},
                    },
                    run_id=run_id,
                ),
            ),
        )
        await self.commit(
            run_id,
            version=5,
            last_sequence=6,
            status=RunStatus.SUCCEEDED,
            events=(
                _event(
                    6,
                    EventType.RUN_COMPLETED,
                    {"status": "succeeded"},
                    run_id=run_id,
                ),
            ),
        )

    async def finish_running_run(self, run_id: str) -> None:
        await self.commit(
            run_id,
            version=2,
            last_sequence=2,
            status=RunStatus.SUCCEEDED,
            events=(_event(2, EventType.RUN_COMPLETED, {"status": "succeeded"}, run_id=run_id),),
        )

    @property
    def write_statements(self) -> list[str]:
        return [statement for statement in self.journal_statements if _is_write(statement)]

    def clear_statements(self) -> None:
        self.journal_statements.clear()

    @property
    def session_id(self) -> str:
        return self.run_sessions["run-1"]


def _operations(snapshot: Any) -> dict[str, Any]:
    return {operation.operation_id: operation for operation in snapshot.operations}


def _sequences(snapshot: Any) -> list[int]:
    return [int(event.sequence) for event in snapshot.events]


def test_snapshot_projects_model_context_tool_graph(tmp_path: Path) -> None:
    async def scenario() -> None:
        harness = InspectorHarness(tmp_path)
        await harness.seed_completed_model_tool_run()
        snapshot = await harness.inspector.snapshot(
            harness.user,
            session_id=harness.session_id,
            run_id="run-1",
        )
        assert _sequences(snapshot) == [1, 2, 3, 4, 5, 6]
        assert snapshot.through_sequence == 6
        assert snapshot.earliest_sequence == 1
        assert snapshot.run.execution_state == "succeeded"
        assert snapshot.run.run_id == "run-1"
        assert snapshot.run.session_id == harness.session_id
        assert snapshot.health.phase == "ok"

        operations = _operations(snapshot)
        assert operations["run:run-1:run-1"].kind == "run"
        model = operations["model:run-1:mc-1"]
        assert model.kind == "model"
        assert model.execution_state == "completed"
        assert model.timing["duration_ms"] == 7
        assert model.timing["basis"] == "measured_boundary"
        assert operations["context:run-1:ctx-1"].kind == "context"
        tool = operations["tool:run-1:inv-1"]
        assert tool.kind == "tool"
        assert tool.execution_state == "completed"
        assert tool.timing["duration_ms"] == 5

        relation_kinds = {
            (relation.kind, relation.from_operation_id, relation.to_operation_id)
            for relation in snapshot.relations
        }
        assert ("context_input", "model:run-1:mc-1", "context:run-1:ctx-1") in relation_kinds
        assert ("model_proposed", "model:run-1:mc-1", "tool:run-1:inv-1") in relation_kinds
        assert (
            "contains",
            "run:run-1:run-1",
            "model:run-1:mc-1",
        ) in relation_kinds

    asyncio.run(scenario())


def test_free_text_and_unknown_payloads_never_reach_wire(tmp_path: Path) -> None:
    async def scenario() -> None:
        harness = InspectorHarness(tmp_path)
        await harness.start_run()
        await harness.commit(
            "run-1",
            version=2,
            last_sequence=3,
            status=RunStatus.FAILED,
            events=(
                _event(
                    2,
                    EventType.RUN_RESERVED,
                    {"status": "reserved"},
                    run_id="run-1",
                ),
                _event(
                    3,
                    EventType.RUN_FAILED,
                    {
                        "status": "failed",
                        "error_code": "private-detailed-code",
                        "final_answer": "PRIVATE ANSWER BODY",
                        "final_answer_truncated": True,
                    },
                    run_id="run-1",
                ),
            ),
        )
        snapshot = await harness.inspector.snapshot(
            harness.user,
            session_id=harness.session_id,
            run_id="run-1",
        )
        encoded = json.dumps(snapshot.to_dict(), sort_keys=True)
        assert "PRIVATE ANSWER BODY" not in encoded
        # ``final_answer`` itself stays out of the wire; only the safe
        # truncation marker may appear (contract ``_SAFE_EVENT_FIELDS``).
        assert '"final_answer"' not in encoded
        assert "private-detailed-code" not in encoded
        assert snapshot.run.safe_error_code is None

        reserved = snapshot.events[1]
        assert reserved.event_type == "unmapped"
        assert dict(reserved.data) == {}
        assert snapshot.health.phase == "degraded"
        assert any(issue.code == "unsupported_event" for issue in snapshot.health.issues)

    asyncio.run(scenario())


def test_multiple_events_in_one_commit_keep_order_and_ids(tmp_path: Path) -> None:
    async def scenario() -> None:
        harness = InspectorHarness(tmp_path)
        await harness.create_run("run-1")
        await harness.commit(
            "run-1",
            version=1,
            last_sequence=2,
            events=(
                _event(1, EventType.RUN_STARTED, {"status": "running"}, run_id="run-1"),
                _event(
                    2,
                    EventType.MODEL_STARTED,
                    {
                        "model_call_id": "mc-1",
                        "context_snapshot_ref": "ctx-1",
                        "context_snapshot_hash": "hash-1",
                        "compaction_count": 0,
                    },
                    run_id="run-1",
                ),
            ),
        )
        snapshot = await harness.inspector.snapshot(
            harness.user,
            session_id=harness.session_id,
            run_id="run-1",
        )
        assert _sequences(snapshot) == [1, 2]
        operations = _operations(snapshot)
        assert operations["model:run-1:mc-1"].execution_state == "started"
        assert operations["run:run-1:run-1"].ids["run_id"] == "run-1"

    asyncio.run(scenario())


def test_concurrent_tools_under_one_model_keep_distinct_nodes(tmp_path: Path) -> None:
    async def scenario() -> None:
        harness = InspectorHarness(tmp_path)
        await harness.start_run()
        await harness.commit(
            "run-1",
            version=2,
            last_sequence=2,
            events=(
                _event(
                    2,
                    EventType.MODEL_STARTED,
                    {
                        "model_call_id": "mc-1",
                        "context_snapshot_ref": "ctx-1",
                        "context_snapshot_hash": "hash-1",
                        "compaction_count": 0,
                    },
                    run_id="run-1",
                ),
            ),
        )
        await harness.commit(
            "run-1",
            version=3,
            last_sequence=4,
            events=(
                _event(
                    3,
                    EventType.TOOL_INTENT,
                    {"invocation_id": "inv-1", "capability_id": "anime", "action_id": "search"},
                    run_id="run-1",
                    model_call_id="mc-1",
                ),
                _event(
                    4,
                    EventType.TOOL_INTENT,
                    {"invocation_id": "inv-2", "capability_id": "anime", "action_id": "search"},
                    run_id="run-1",
                    model_call_id="mc-1",
                ),
            ),
        )
        snapshot = await harness.inspector.snapshot(
            harness.user,
            session_id=harness.session_id,
            run_id="run-1",
        )
        operations = _operations(snapshot)
        assert "tool:run-1:inv-1" in operations
        assert "tool:run-1:inv-2" in operations
        assert "tool:run-1:inv-1" != "tool:run-1:inv-2"
        proposed = [
            relation
            for relation in snapshot.relations
            if relation.kind == "model_proposed"
            and relation.from_operation_id == "model:run-1:mc-1"
        ]
        assert {relation.to_operation_id for relation in proposed} == {
            "tool:run-1:inv-1",
            "tool:run-1:inv-2",
        }

    asyncio.run(scenario())


def test_approval_review_and_wait_links(tmp_path: Path) -> None:
    async def scenario() -> None:
        harness = InspectorHarness(tmp_path)
        await harness.start_run()
        await harness.commit(
            "run-1",
            version=2,
            last_sequence=8,
            events=(
                _event(
                    2,
                    EventType.TOOL_INTENT,
                    {"invocation_id": "inv-1", "capability_id": "anime", "action_id": "write"},
                    run_id="run-1",
                ),
                _event(
                    3,
                    EventType.APPROVAL_REQUESTED,
                    {
                        "approval_id": "ap-1",
                        "invocation_id": "inv-1",
                        "capability_id": "anime",
                        "action_id": "write",
                        "expires_at": FIXED_NOW,
                    },
                    run_id="run-1",
                ),
                _event(
                    4,
                    EventType.APPROVAL_REVIEW_STARTED,
                    {
                        "review_id": "rv-1",
                        "invocation_id": "inv-1",
                        "reviewer_id": "reviewer-1",
                        "reviewer_version": "1.0",
                        "policy_version": "policy-1",
                        "reserved_input_tokens": 10,
                        "reserved_output_tokens": 5,
                        "estimator_version": "estimator-1",
                    },
                    run_id="run-1",
                ),
                _event(
                    5,
                    EventType.APPROVAL_REVIEW_RESOLVED,
                    {
                        "review_id": "rv-1",
                        "invocation_id": "inv-1",
                        "reviewer_id": "reviewer-1",
                        "reviewer_version": "1.0",
                        "elapsed_ms": 12,
                        "evidence": {"private": "reviewer free text"},
                    },
                    run_id="run-1",
                ),
                _event(
                    6,
                    EventType.APPROVAL_REVIEW_APPLIED,
                    {
                        "review_id": "rv-1",
                        "invocation_id": "inv-1",
                        "decision": "approve",
                        "reviewer_id": "reviewer-1",
                        "reviewer_version": "1.0",
                    },
                    run_id="run-1",
                ),
                _event(
                    7,
                    EventType.APPROVAL_RESOLVED,
                    {"approval_id": "ap-1", "invocation_id": "inv-1", "status": "approved"},
                    run_id="run-1",
                ),
                _event(
                    8,
                    EventType.TOOL_COMPLETED,
                    {
                        "invocation_id": "inv-1",
                        "status": "succeeded",
                        "latency_ms": 9,
                        "output_digest": "digest-1",
                    },
                    run_id="run-1",
                ),
            ),
        )
        await harness.commit(
            "run-1",
            version=3,
            last_sequence=9,
            status=RunStatus.SUCCEEDED,
            events=(_event(9, EventType.RUN_COMPLETED, {"status": "succeeded"}, run_id="run-1"),),
        )
        snapshot = await harness.inspector.snapshot(
            harness.user,
            session_id=harness.session_id,
            run_id="run-1",
        )
        operations = _operations(snapshot)
        approval = operations["approval_wait:run-1:ap-1"]
        assert approval.execution_state == "resolved"
        hook = operations["hook:run-1:rv-1"]
        assert hook.execution_state == "completed"
        assert hook.extension["point"] == "approval.review"
        assert hook.extension["id"] == "rv-1"
        relation_kinds = {
            (relation.kind, relation.from_operation_id, relation.to_operation_id)
            for relation in snapshot.relations
        }
        assert (
            "requested_wait",
            "tool:run-1:inv-1",
            "approval_wait:run-1:ap-1",
        ) in relation_kinds
        assert ("reviewed", "hook:run-1:rv-1", "tool:run-1:inv-1") in relation_kinds
        assert (
            "resolved_wait",
            "approval_wait:run-1:ap-1",
            "tool:run-1:inv-1",
        ) in relation_kinds
        encoded = json.dumps(snapshot.to_dict(), sort_keys=True)
        assert "reviewer free text" not in encoded
        assert snapshot.health.phase == "ok"

    asyncio.run(scenario())


def test_unknown_outcome_reconciliation_wait_resolves(tmp_path: Path) -> None:
    async def scenario() -> None:
        harness = InspectorHarness(tmp_path)
        await harness.start_run()
        await harness.commit(
            "run-1",
            version=2,
            last_sequence=4,
            events=(
                _event(
                    2,
                    EventType.TOOL_INTENT,
                    {"invocation_id": "inv-1", "capability_id": "anime", "action_id": "write"},
                    run_id="run-1",
                ),
                _event(
                    3,
                    EventType.TOOL_UNKNOWN_OUTCOME,
                    {"invocation_id": "inv-1", "status": "unknown_outcome"},
                    run_id="run-1",
                ),
                _event(
                    4,
                    EventType.TOOL_RECONCILED,
                    {
                        "invocation_id": "inv-1",
                        "outcome": "confirmed_succeeded",
                        "source": "adapter_query",
                        "command_id": "cmd-1",
                        "command_digest": "cmd-digest-1",
                        "actor_principal_id": "user-1",
                        "output_digest": "digest-1",
                    },
                    run_id="run-1",
                ),
            ),
        )
        await harness.commit(
            "run-1",
            version=3,
            last_sequence=5,
            status=RunStatus.SUCCEEDED,
            events=(_event(5, EventType.RUN_COMPLETED, {"status": "succeeded"}, run_id="run-1"),),
        )
        snapshot = await harness.inspector.snapshot(
            harness.user,
            session_id=harness.session_id,
            run_id="run-1",
        )
        operations = _operations(snapshot)
        tool = operations["tool:run-1:inv-1"]
        assert tool.execution_state == "resolved"
        wait = operations["reconciliation_wait:run-1:inv-1"]
        assert wait.execution_state == "resolved"
        relation_kinds = {
            (relation.kind, relation.from_operation_id, relation.to_operation_id)
            for relation in snapshot.relations
        }
        assert (
            "requested_wait",
            "tool:run-1:inv-1",
            "reconciliation_wait:run-1:inv-1",
        ) in relation_kinds
        assert (
            "reconciles",
            "reconciliation_wait:run-1:inv-1",
            "tool:run-1:inv-1",
        ) in relation_kinds
        assert not any(issue.code == "unknown_effect" for issue in snapshot.health.issues)

    asyncio.run(scenario())


def test_old_events_missing_fields_still_project(tmp_path: Path) -> None:
    async def scenario() -> None:
        harness = InspectorHarness(tmp_path)
        await harness.start_run()
        await harness.commit(
            "run-1",
            version=2,
            last_sequence=4,
            events=(
                _event(2, EventType.MODEL_STARTED, {}, run_id="run-1"),
                _event(3, EventType.MODEL_COMPLETED, {}, run_id="run-1"),
                _event(4, EventType.TOOL_INTENT, {}, run_id="run-1"),
            ),
        )
        await harness.commit(
            "run-1",
            version=3,
            last_sequence=5,
            status=RunStatus.SUCCEEDED,
            events=(_event(5, EventType.RUN_COMPLETED, {"status": "succeeded"}, run_id="run-1"),),
        )
        snapshot = await harness.inspector.snapshot(
            harness.user,
            session_id=harness.session_id,
            run_id="run-1",
        )
        assert _sequences(snapshot) == [1, 2, 3, 4, 5]
        model_operations = [
            operation for operation in snapshot.operations if operation.kind == "model"
        ]
        assert len(model_operations) == 2
        assert all(
            operation.operation_id.startswith("model:run-1:unknown-")
            for operation in model_operations
        )

    asyncio.run(scenario())


def test_causation_present_and_missing(tmp_path: Path) -> None:
    async def scenario() -> None:
        harness = InspectorHarness(tmp_path)
        await harness.start_run()
        started_id = "run-1-evt-0001"
        await harness.commit(
            "run-1",
            version=2,
            last_sequence=3,
            events=(
                _event(
                    2,
                    EventType.MODEL_STARTED,
                    {
                        "model_call_id": "mc-1",
                        "context_snapshot_ref": "ctx-1",
                        "context_snapshot_hash": "hash-1",
                        "compaction_count": 0,
                    },
                    run_id="run-1",
                    causation_id=started_id,
                ),
                _event(
                    3,
                    EventType.MODEL_COMPLETED,
                    {"model_call_id": "mc-1", "finish_reason": "stop", "latency_ms": 3},
                    run_id="run-1",
                    causation_id="missing-event-id",
                ),
            ),
        )
        snapshot = await harness.inspector.snapshot(
            harness.user,
            session_id=harness.session_id,
            run_id="run-1",
        )
        caused = [
            relation
            for relation in snapshot.relations
            if relation.kind == "caused"
            and relation.from_operation_id == "run:run-1:run-1"
            and relation.to_operation_id == "model:run-1:mc-1"
        ]
        assert len(caused) == 1
        assert not any(
            relation.kind == "caused" and "missing-event-id" in relation.relation_id
            for relation in snapshot.relations
        )
        assert any(issue.code == "unresolved_relation" for issue in snapshot.health.issues)

    asyncio.run(scenario())


def test_snapshot_is_stable_and_read_only(tmp_path: Path) -> None:
    async def scenario() -> None:
        harness = InspectorHarness(tmp_path)
        await harness.start_run()
        await harness.commit(
            "run-1",
            version=2,
            last_sequence=2,
            events=(
                _event(
                    2,
                    EventType.MODEL_STARTED,
                    {
                        "model_call_id": "mc-1",
                        "context_snapshot_ref": "ctx-1",
                        "context_snapshot_hash": "hash-1",
                        "compaction_count": 0,
                    },
                    run_id="run-1",
                ),
            ),
        )
        await harness.commit(
            "run-1",
            version=3,
            last_sequence=4,
            events=(
                _event(
                    3,
                    EventType.TOOL_INTENT,
                    {"invocation_id": "inv-1", "capability_id": "anime", "action_id": "search"},
                    run_id="run-1",
                    model_call_id="mc-1",
                ),
                _event(
                    4,
                    EventType.TOOL_COMPLETED,
                    {
                        "invocation_id": "inv-1",
                        "status": "succeeded",
                        "latency_ms": 5,
                        "output_digest": "digest-1",
                    },
                    run_id="run-1",
                ),
            ),
        )
        await harness.commit(
            "run-1",
            version=4,
            last_sequence=6,
            events=(
                _event(
                    5,
                    EventType.MODEL_COMPLETED,
                    {"model_call_id": "mc-1", "finish_reason": "stop", "latency_ms": 7},
                    run_id="run-1",
                ),
                _event(
                    6,
                    EventType.TOOL_INTENT,
                    {"invocation_id": "inv-2", "capability_id": "anime", "action_id": "search"},
                    run_id="run-1",
                    model_call_id="mc-1",
                ),
            ),
        )
        harness.clear_statements()
        first = await harness.inspector.snapshot(
            harness.user,
            session_id=harness.session_id,
            run_id="run-1",
            page_size=4,
        )
        await harness.inspector.events(
            harness.user,
            session_id=harness.session_id,
            run_id="run-1",
        )
        await harness.inspector.list_runs(harness.user, limit=10)
        assert harness.write_statements == []
        assert any(
            "BEGIN DEFERRED" in statement.upper() for statement in harness.journal_statements
        )
        assert _sequences(first) == [1, 2, 3, 4]
        assert first.next_page_token is not None

        await harness.commit(
            "run-1",
            version=5,
            last_sequence=7,
            status=RunStatus.SUCCEEDED,
            events=(_event(7, EventType.RUN_COMPLETED, {"status": "succeeded"}, run_id="run-1"),),
        )
        second = await harness.inspector.snapshot(
            harness.user,
            session_id=harness.session_id,
            run_id="run-1",
        )
        assert first.through_sequence == 6
        assert _sequences(first) == [1, 2, 3, 4]
        assert second.through_sequence == 7
        assert _sequences(second) == [1, 2, 3, 4, 5, 6, 7]

    asyncio.run(scenario())


def test_snapshot_page_bound_and_events_pagination(tmp_path: Path) -> None:
    async def scenario() -> None:
        harness = InspectorHarness(tmp_path)
        await harness.start_run()
        pairs: list[EventEnvelope] = []
        sequence = 1
        for index in range(119):
            invocation = f"inv-{index:03d}"
            model_call = f"mc-{index:03d}"
            sequence += 1
            pairs.append(
                _event(
                    sequence,
                    EventType.TOOL_INTENT,
                    {"invocation_id": invocation, "capability_id": "anime", "action_id": "search"},
                    run_id="run-1",
                    model_call_id=model_call,
                )
            )
            sequence += 1
            pairs.append(
                _event(
                    sequence,
                    EventType.TOOL_COMPLETED,
                    {
                        "invocation_id": invocation,
                        "status": "succeeded",
                        "latency_ms": 1,
                        "output_digest": f"digest-{index:03d}",
                    },
                    run_id="run-1",
                )
            )
        await harness.commit(
            "run-1",
            version=2,
            last_sequence=sequence,
            events=tuple(pairs),
        )
        sequence += 1
        await harness.commit(
            "run-1",
            version=3,
            last_sequence=sequence,
            status=RunStatus.SUCCEEDED,
            events=(
                _event(sequence, EventType.RUN_COMPLETED, {"status": "succeeded"}, run_id="run-1"),
            ),
        )
        snapshot = await harness.inspector.snapshot(
            harness.user,
            session_id=harness.session_id,
            run_id="run-1",
            page_size=500,
        )
        assert snapshot.through_sequence == sequence
        assert _sequences(snapshot) == list(range(1, 201))
        assert snapshot.next_page_token is not None

        page = await harness.inspector.events(
            harness.user,
            session_id=harness.session_id,
            run_id="run-1",
            page_token=snapshot.next_page_token,
        )
        assert _sequences(page) == list(range(201, sequence + 1))
        assert page.next_page_token is None
        assert page.next_cursor.after_sequence == sequence

    asyncio.run(scenario())


def test_list_runs_owner_scoped_keyset(tmp_path: Path) -> None:
    async def scenario() -> None:
        harness = InspectorHarness(tmp_path)
        first_session = harness.new_session(harness.user)
        second_session = harness.new_session(harness.user)
        other_session = harness.new_session(harness.other)
        foreign_tenant = _identity("user-1", "tenant-2")
        foreign_session = harness.new_session(foreign_tenant)
        await harness.start_run("run-a", identity=harness.user, session_id=first_session)
        await harness.finish_running_run("run-a")
        await harness.start_run("run-b", identity=harness.user, session_id=first_session)
        await harness.start_run("run-c", identity=harness.user, session_id=second_session)
        await harness.start_run("run-d", identity=harness.other, session_id=other_session)
        await harness.start_run("run-e", identity=foreign_tenant, session_id=foreign_session)

        seen: list[str] = []
        cursor: str | None = None
        for _ in range(5):
            page = await harness.inspector.list_runs(harness.user, limit=1, cursor=cursor)
            seen.extend(item.run_id for item in page.items)
            cursor = page.next_cursor
            if cursor is None:
                break
        assert sorted(seen) == ["run-a", "run-b", "run-c"]
        assert len(seen) == len(set(seen))

        other_page = await harness.inspector.list_runs(harness.other, limit=10)
        assert [item.run_id for item in other_page.items] == ["run-d"]

    asyncio.run(scenario())


def test_snapshot_not_found_and_forbidden(tmp_path: Path) -> None:
    async def scenario() -> None:
        harness = InspectorHarness(tmp_path)
        await harness.seed_completed_model_tool_run()
        own_session = harness.session_id
        other_session = harness.new_session(harness.other)
        await harness.start_run("run-other", identity=harness.other, session_id=other_session)

        with pytest.raises(SessionAccessDenied):
            await harness.inspector.snapshot(
                harness.other,
                session_id=own_session,
                run_id="run-1",
            )
        with pytest.raises((SessionAccessDenied, InspectorRunNotFound)):
            await harness.inspector.snapshot(
                harness.user,
                session_id=own_session,
                run_id="run-missing",
            )
        with pytest.raises(SessionAccessDenied):
            await harness.inspector.snapshot(
                harness.user,
                session_id=other_session,
                run_id="run-1",
            )

    asyncio.run(scenario())


def test_events_cursor_validation(tmp_path: Path) -> None:
    async def scenario() -> None:
        harness = InspectorHarness(tmp_path)
        await harness.seed_completed_model_tool_run()
        snapshot = await harness.inspector.snapshot(
            harness.user,
            session_id=harness.session_id,
            run_id="run-1",
            page_size=2,
        )
        assert snapshot.next_page_token is not None
        continuation = await harness.inspector.events(
            harness.user,
            session_id=harness.session_id,
            run_id="run-1",
            page_token=snapshot.next_page_token,
            limit=2,
        )
        assert _sequences(continuation) == [3, 4]

        token = snapshot.next_page_token
        tampered = token[:-1] + ("A" if token[-1] != "A" else "B")
        with pytest.raises(InspectorCursorError):
            await harness.inspector.events(
                harness.user,
                session_id=harness.session_id,
                run_id="run-1",
                page_token=tampered,
            )
        with pytest.raises(InspectorCursorError):
            await harness.inspector.events(
                harness.user,
                session_id=harness.session_id,
                run_id="run-1",
                page_token="not-a-token",
            )
        await harness.start_run("run-2", identity=harness.user, session_id=harness.session_id)
        with pytest.raises(InspectorCursorError):
            await harness.inspector.events(
                harness.user,
                session_id=harness.session_id,
                run_id="run-2",
                page_token=token,
            )
        ahead = harness.inspector._token(
            "replay",
            harness.user,
            run_id="run-1",
            after=99,
            generation=snapshot.run.state_version,
        )
        with pytest.raises(InspectorSnapshotRequired):
            await harness.inspector.events(
                harness.user,
                session_id=harness.session_id,
                run_id="run-1",
                after=ahead,
            )

    asyncio.run(scenario())


def test_health_missing_terminal_and_incomplete_operation(tmp_path: Path) -> None:
    async def scenario() -> None:
        harness = InspectorHarness(tmp_path)
        await harness.start_run()
        await harness.commit(
            "run-1",
            version=2,
            last_sequence=2,
            events=(
                _event(
                    2,
                    EventType.MODEL_STARTED,
                    {
                        "model_call_id": "mc-1",
                        "context_snapshot_ref": "ctx-1",
                        "context_snapshot_hash": "hash-1",
                        "compaction_count": 0,
                    },
                    run_id="run-1",
                ),
            ),
        )
        await harness.commit(
            "run-1",
            version=3,
            last_sequence=2,
            status=RunStatus.SUCCEEDED,
        )
        snapshot = await harness.inspector.snapshot(
            harness.user,
            session_id=harness.session_id,
            run_id="run-1",
        )
        codes = {issue.code for issue in snapshot.health.issues}
        assert "missing_terminal" in codes
        assert "incomplete_operation" in codes
        assert snapshot.health.phase == "incomplete"
        assert snapshot.run.execution_state == "succeeded"

    asyncio.run(scenario())
