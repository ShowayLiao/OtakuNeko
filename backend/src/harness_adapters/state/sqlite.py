"""SQLite transactional implementation of RunJournalPort and RunAdmissionPort."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial
from os import PathLike
from typing import Any

from harness_core.contracts.application_events import (
    RUN_RESULT_READABLE_EVENT,
    RUN_STATE_EVENT,
    ApplicationEvent,
    ResultReadableEventPayload,
    RunActivityProjection,
    RunStateEventPayload,
    safe_run_error_code,
)
from harness_core.contracts.approval import (
    ApprovalCommandReceipt,
    ApprovalRequest,
)
from harness_core.contracts.artifacts import (
    ARTIFACT_ERROR_RUN_QUOTA_EXCEEDED,
    MAX_RUN_ARTIFACT_BYTES,
    ArtifactError,
    StoredToolResultArtifact,
    ToolResultArtifactDraft,
)
from harness_core.contracts.codec import (
    ContractValidationError,
    canonical_json_bytes,
    format_utc,
    parse_utc,
    utc_now,
)
from harness_core.contracts.events import EventDurability, EventEnvelope
from harness_core.contracts.execution import (
    TERMINAL_RUN_STATUSES,
    RunRequest,
    RunResult,
    RunState,
    RunStatus,
    StepRecord,
)
from harness_core.contracts.interaction import (
    AskUserQuestion,
    QuestionStatus,
    UserInputCommandReceipt,
)
from harness_core.contracts.journal import (
    CommitResult,
    JournalCommit,
    JournalError,
    LoopFactRecord,
    ProviderContinuationRecord,
)
from harness_core.contracts.models import FinalAnswer
from harness_core.contracts.reasoning import ProviderContinuation
from harness_core.contracts.recovery import RecoveryAttempt
from harness_core.contracts.session import (
    CancelCommandReceipt,
    CommandActor,
    CreateRunCommand,
    PauseCommandReceipt,
    ResumeCommandReceipt,
)
from harness_core.contracts.task_query import (
    TaskQueryAuthority,
    TaskQueryConflictError,
    TaskQueryKey,
    TaskQueryQueueFullError,
    TaskQueryReceipt,
    TaskQueryRecord,
    TaskQueryRequest,
    TaskQueryStatus,
    TaskRunStart,
)
from harness_core.contracts.tools import ToolInvocation, ToolResult
from harness_core.ports.admission import (
    AdmissionPhase,
    AdmissionReservation,
    AdmissionState,
    AdmissionUnavailable,
)
from harness_core.ports.recovery import JournalLease
from harness_core.ports.task_query import TaskQueryQueuePort
from harness_core.runtime.admission import (
    IdempotencyConflict,
    SessionBusy,
    admission_request_fingerprint,
)
from harness_core.runtime.store_executor import SyncStoreExecutor
from harness_core.state.checkpoint import RunCheckpoint
from harness_core.state.commit import (
    JournalEventFacts,
    project_tool_result_for_journal,
    validate_journal_commit,
)

from .approvals import (
    decode_approval,
    decode_approval_receipt,
    encode_approval,
    encode_approval_receipt,
    store_approval,
    validate_approval_replay,
    validate_approval_update,
)
from .checkpoint_codec import decode_checkpoint, encode_checkpoint
from .inspector_reads import InspectorRunRow, InspectorRunSlice, list_owner_runs, read_run_slice
from .migrations import apply_migrations

_TERMINAL_STATUS_VALUES = frozenset(status.value for status in TERMINAL_RUN_STATUSES)
_JOURNAL_LEASE_NAME = "run-execution"


def _json(value: Any) -> str:
    return canonical_json_bytes(value).decode("utf-8")


def _object(value: str) -> Mapping[str, Any]:
    decoded = json.loads(value)
    if not isinstance(decoded, dict):
        raise ValueError("stored contract JSON must be an object")
    return decoded


def _utc_cutoff(older_than_seconds: float) -> str:
    return format_utc(datetime.now(UTC) - timedelta(seconds=max(0.0, older_than_seconds)))


def _artifact_from_row(row: sqlite3.Row) -> StoredToolResultArtifact:
    return StoredToolResultArtifact(
        artifact_ref=row["artifact_ref"],
        run_id=row["run_id"],
        invocation_id=row["invocation_id"],
        tenant_id=row["tenant_id"],
        principal_id=row["principal_id"],
        capture_reason=row["capture_reason"],
        media_type=row["media_type"],
        byte_size=row["byte_size"],
        sha256=row["sha256"],
        preview=row["preview"],
        content=row["content"],
        created_at=row["created_at"],
    )


def _application_event_from_row(row: sqlite3.Row) -> ApplicationEvent:
    return ApplicationEvent(
        event_id=row["event_id"],
        event_type=row["event_type"],
        source=row["source"],
        subject_id=row["subject_id"],
        occurred_at=row["occurred_at"],
        tenant_id=row["tenant_id"],
        principal_id=row["principal_id"],
        sequence=int(row["sequence"]),
        payload=_object(row["payload_json"]),
        session_id=row["session_id"],
    )


class SQLiteRunJournal(TaskQueryQueuePort):
    """Single-worker durable Journal using SQLite transactions and CAS."""

    def __init__(self, path: str | PathLike[str]) -> None:
        self._connection = sqlite3.connect(
            str(path),
            timeout=5.0,
            isolation_level=None,
            check_same_thread=False,
        )
        self._connection.row_factory = sqlite3.Row
        try:
            self._configure()
            apply_migrations(self._connection)
            # The Journal is a single-worker store. A process crash can leave a
            # session deletion marker behind; no live worker can own it here.
            self._connection.execute("DELETE FROM session_deletions")
            # Artifacts captured just before a crash may never have reached a Run
            # commit; they are unreachable by any safe read path and are reclaimed.
            self._prune_orphan_artifacts(older_than_seconds=86_400.0)
        except BaseException:
            self._connection.close()
            raise
        # Every later statement runs on this single writer thread, so one whole
        # Journal transaction is always owned by one controlled execution context.
        self._store = SyncStoreExecutor("journal", retry_on_busy=True)
        # Reads stay on the event-loop thread: they take no write lock and carry
        # no fsync, so a read-only WAL connection keeps single-Run latency near
        # the synchronous baseline while fsync-heavy writes move to the store
        # thread. WAL readers observe the last committed snapshot, which is the
        # same durable truth the writer commits.
        self._read_connection = sqlite3.connect(str(path), timeout=5.0, isolation_level=None)
        self._read_connection.row_factory = sqlite3.Row
        self._read_connection.execute("PRAGMA foreign_keys = ON")
        self._read_connection.execute("PRAGMA busy_timeout = 5000")
        self._read_connection.execute("PRAGMA synchronous = FULL")

    def _configure(self) -> None:
        self._connection.execute("PRAGMA foreign_keys = ON")
        foreign_keys = int(self._connection.execute("PRAGMA foreign_keys").fetchone()[0])
        mode = str(self._connection.execute("PRAGMA journal_mode = WAL").fetchone()[0]).lower()
        self._connection.execute("PRAGMA synchronous = FULL")
        synchronous = int(self._connection.execute("PRAGMA synchronous").fetchone()[0])
        self._connection.execute("PRAGMA busy_timeout = 5000")
        if foreign_keys != 1 or mode != "wal" or synchronous != 2:
            raise RuntimeError(
                "SQLite Journal requires foreign_keys=ON, journal_mode=WAL, synchronous=FULL"
            )

    def close(self) -> None:
        store = getattr(self, "_store", None)
        if store is not None:
            store.close()
        read_connection = getattr(self, "_read_connection", None)
        if read_connection is not None:
            read_connection.close()
        self._connection.close()

    def __enter__(self) -> SQLiteRunJournal:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    async def accept(
        self,
        record: TaskQueryRecord,
        *,
        queue_capacity: int = 100,
    ) -> TaskQueryRecord:
        return await self._store.run(
            lambda: self._sync_accept(record, queue_capacity=queue_capacity)
        )

    def _sync_accept(
        self,
        record: TaskQueryRecord,
        *,
        queue_capacity: int = 100,
    ) -> TaskQueryRecord:
        """Persist one scoped Task Query receipt in the Harness Journal database."""
        connection = self._connection
        tenant_id, producer_id, subject_ref, submission_key = record.scope_key
        if (
            isinstance(queue_capacity, bool)
            or not isinstance(queue_capacity, int)
            or queue_capacity < 0
        ):
            raise ContractValidationError("queue_capacity must be a non-negative integer")
        connection.execute("BEGIN IMMEDIATE")
        try:
            existing_row = connection.execute(
                "SELECT * FROM task_queries WHERE tenant_id = ? AND producer_id = ? "
                "AND authorization_subject_ref = ? AND submission_key = ?",
                (tenant_id, producer_id, subject_ref or "", submission_key),
            ).fetchone()
            if existing_row is not None:
                existing = self._task_query_from_row(existing_row)
                if existing.receipt.request_digest != record.receipt.request_digest:
                    raise TaskQueryConflictError(
                        "submission key was already used for different content"
                    )
                connection.commit()
                return existing

            query_id = record.receipt.query_id
            existing_id = connection.execute(
                "SELECT 1 FROM task_queries WHERE query_id = ?", (query_id,)
            ).fetchone()
            if existing_id is not None:
                raise TaskQueryConflictError("query_id is already assigned")

            pending_count = int(
                connection.execute(
                    "SELECT COUNT(*) FROM task_queries WHERE status IN (?, ?, ?)",
                    (
                        TaskQueryStatus.ACCEPTED.value,
                        TaskQueryStatus.WAITING_DEPENDENCY.value,
                        TaskQueryStatus.READY.value,
                    ),
                ).fetchone()[0]
            )
            if pending_count >= queue_capacity:
                raise TaskQueryQueueFullError("Task Query queue is full")

            connection.execute(
                """INSERT INTO task_queries (
                    query_id, tenant_id, producer_id, authorization_subject_ref,
                    submission_key, request_digest, status, priority, mutex_key,
                    authority_json, request_json, receipt_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    query_id,
                    tenant_id,
                    producer_id,
                    subject_ref or "",
                    submission_key,
                    record.receipt.request_digest,
                    record.receipt.status.value,
                    record.request.priority,
                    record.request.mutex_key,
                    _json(record.authority.digest_fields()),
                    _json(record.request.to_dict()),
                    _json(record.receipt.to_dict()),
                ),
            )
            connection.commit()
            return record
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise

    async def get_by_submission(self, scope_key: TaskQueryKey) -> TaskQueryRecord | None:
        return self._sync_get_by_submission(scope_key)

    def _sync_get_by_submission(self, scope_key: TaskQueryKey) -> TaskQueryRecord | None:
        tenant_id, producer_id, subject_ref, submission_key = scope_key
        row = self._read_connection.execute(
            "SELECT * FROM task_queries WHERE tenant_id = ? AND producer_id = ? "
            "AND authorization_subject_ref = ? AND submission_key = ?",
            (tenant_id, producer_id, subject_ref or "", submission_key),
        ).fetchone()
        return None if row is None else self._task_query_from_row(row)

    async def get_by_id(self, query_id: str) -> TaskQueryRecord | None:
        return self._sync_get_by_id(query_id)

    def _sync_get_by_id(self, query_id: str) -> TaskQueryRecord | None:
        row = self._read_connection.execute(
            "SELECT * FROM task_queries WHERE query_id = ?", (query_id,)
        ).fetchone()
        return None if row is None else self._task_query_from_row(row)

    async def list_dispatch_candidates(self) -> tuple[TaskQueryRecord, ...]:
        return self._sync_list_dispatch_candidates()

    def _sync_list_dispatch_candidates(self) -> tuple[TaskQueryRecord, ...]:
        rows = self._read_connection.execute(
            "SELECT * FROM task_queries WHERE status IN (?, ?, ?) "
            "ORDER BY priority DESC, queue_order ASC",
            (
                TaskQueryStatus.ACCEPTED.value,
                TaskQueryStatus.WAITING_DEPENDENCY.value,
                TaskQueryStatus.READY.value,
            ),
        ).fetchall()
        return tuple(self._task_query_from_row(row) for row in rows)

    async def list_run_bound(self) -> tuple[TaskQueryRecord, ...]:
        return self._sync_list_run_bound()

    def _sync_list_run_bound(self) -> tuple[TaskQueryRecord, ...]:
        rows = self._read_connection.execute(
            "SELECT * FROM task_queries WHERE status = ? ORDER BY queue_order ASC",
            (TaskQueryStatus.RUN_BOUND.value,),
        ).fetchall()
        return tuple(self._task_query_from_row(row) for row in rows)

    async def load_run_start(self, query_id: str) -> TaskRunStart | None:
        return self._sync_load_run_start(query_id)

    def _sync_load_run_start(self, query_id: str) -> TaskRunStart | None:
        row = self._read_connection.execute(
            "SELECT task_run_start_json FROM task_queries WHERE query_id = ?",
            (query_id,),
        ).fetchone()
        if row is None or row["task_run_start_json"] is None:
            return None
        return TaskRunStart.from_dict(_object(row["task_run_start_json"]))

    async def update_status(
        self,
        query_id: str,
        status: TaskQueryStatus,
        *,
        failure_code: str | None = None,
    ) -> TaskQueryRecord:
        return await self._store.run(
            lambda: self._sync_update_status(query_id, status, failure_code=failure_code)
        )

    def _sync_update_status(
        self,
        query_id: str,
        status: TaskQueryStatus,
        *,
        failure_code: str | None = None,
    ) -> TaskQueryRecord:
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            row = connection.execute(
                "SELECT * FROM task_queries WHERE query_id = ?", (query_id,)
            ).fetchone()
            if row is None:
                raise KeyError(query_id)
            record = self._task_query_from_row(row)
            current = record.receipt.status
            if current is status:
                connection.commit()
                return record
            allowed = {
                TaskQueryStatus.ACCEPTED: {
                    TaskQueryStatus.WAITING_DEPENDENCY,
                    TaskQueryStatus.READY,
                    TaskQueryStatus.REJECTED,
                    TaskQueryStatus.CANCELLED,
                },
                TaskQueryStatus.WAITING_DEPENDENCY: {
                    TaskQueryStatus.READY,
                    TaskQueryStatus.REJECTED,
                    TaskQueryStatus.CANCELLED,
                },
                TaskQueryStatus.READY: {
                    TaskQueryStatus.REJECTED,
                    TaskQueryStatus.CANCELLED,
                },
            }
            if status not in allowed.get(current, set()):
                raise ContractValidationError(
                    f"Task Query status cannot transition {current.value} -> {status.value}"
                )
            if failure_code is not None and status not in {
                TaskQueryStatus.REJECTED,
                TaskQueryStatus.CANCELLED,
            }:
                raise ContractValidationError("failure_code only applies to rejected/cancelled")
            if failure_code is not None:
                failure_code = failure_code.strip()
                if not failure_code or len(failure_code) > 64:
                    raise ContractValidationError("failure_code must be a short safe code")
            updated_receipt = replace(record.receipt, status=status)
            connection.execute(
                "UPDATE task_queries SET status = ?, status_version = status_version + 1, "
                "failure_code = ?, receipt_json = ? WHERE query_id = ?",
                (status.value, failure_code, _json(updated_receipt.to_dict()), query_id),
            )
            connection.commit()
            return replace(record, receipt=updated_receipt)
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise

    async def reserve_run(
        self,
        *,
        query_id: str,
        run_id: str,
        start: TaskRunStart,
        state: RunState,
        checkpoint: RunCheckpoint,
        event: EventEnvelope,
        max_active_runs: int,
        now: str,
    ) -> TaskQueryRecord | None:
        return await self._store.run(
            partial(
                self._sync_reserve_run,
                query_id=query_id,
                run_id=run_id,
                start=start,
                state=state,
                checkpoint=checkpoint,
                event=event,
                max_active_runs=max_active_runs,
                now=now,
            )
        )

    def _sync_reserve_run(
        self,
        *,
        query_id: str,
        run_id: str,
        start: TaskRunStart,
        state: RunState,
        checkpoint: RunCheckpoint,
        event: EventEnvelope,
        max_active_runs: int,
        now: str,
    ) -> TaskQueryRecord | None:
        if start.query_id != query_id or state.run_id != run_id or checkpoint.run_id != run_id:
            raise ContractValidationError("Task Run reservation references do not match")
        if (
            state.state_version != 1
            or state.status is not RunStatus.QUEUED
            or state.last_durable_sequence != 1
            or state.policy_version is None
            or checkpoint.state_version != 1
            or checkpoint.last_durable_sequence != 1
            or checkpoint.policy_version != state.policy_version
            or event.run_id != run_id
            or event.sequence != 1
            or event.durability is not EventDurability.DURABLE_FACT
            or event.event_type != "run.reserved"
            or event.payload.get("query_id") != query_id
        ):
            raise ContractValidationError(
                "Task Run reservation is not a valid initial Journal fact"
            )
        checkpoint.verify_integrity()
        if parse_utc(start.deadline, "deadline") <= parse_utc(now, "now"):
            raise ContractValidationError("Task Run deadline has expired")
        if isinstance(max_active_runs, bool) or max_active_runs < 1:
            raise ContractValidationError("max_active_runs must be a positive integer")

        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            row = connection.execute(
                "SELECT * FROM task_queries WHERE query_id = ?", (query_id,)
            ).fetchone()
            if row is None:
                raise KeyError(query_id)
            record = self._task_query_from_row(row)
            existing_run_start = row["task_run_start_json"]
            if record.receipt.status is TaskQueryStatus.RUN_BOUND:
                if existing_run_start != _json(start.to_dict()):
                    raise TaskQueryConflictError(
                        "Task Query is already bound to a different RunStart"
                    )
                connection.commit()
                return record
            if record.receipt.status is not TaskQueryStatus.READY:
                connection.commit()
                return None

            active_rows = connection.execute(
                "SELECT tq.mutex_key, r.state_json FROM task_queries tq "
                "JOIN runs r ON r.run_id = tq.run_id WHERE tq.status = ?",
                (TaskQueryStatus.RUN_BOUND.value,),
            ).fetchall()
            active_count = 0
            for active_row in active_rows:
                active_state = RunState.from_dict(_object(active_row["state_json"]))
                if active_state.status in {
                    RunStatus.QUEUED,
                    RunStatus.RUNNING,
                    RunStatus.RECOVERING,
                    RunStatus.INTERRUPTED,
                }:
                    active_count += 1
                    if (
                        record.request.mutex_key is not None
                        and active_row["mutex_key"] == record.request.mutex_key
                    ):
                        connection.commit()
                        return None
            if active_count >= max_active_runs:
                connection.commit()
                return None

            encoded_checkpoint = encode_checkpoint(checkpoint)
            start_json = _json(start.to_dict())
            updated_receipt = replace(
                record.receipt,
                status=TaskQueryStatus.RUN_BOUND,
                run_id=run_id,
            )
            connection.execute(
                "INSERT INTO runs(run_id, state_version, status, state_json) VALUES (?, ?, ?, ?)",
                (run_id, state.state_version, state.status.value, _json(state.to_dict())),
            )
            connection.execute(
                "INSERT INTO runtime_events(run_id, sequence, event_id, event_json) "
                "VALUES (?, ?, ?, ?)",
                (run_id, event.sequence, event.event_id, _json(event.to_dict())),
            )
            connection.execute(
                "INSERT INTO checkpoints(run_id, state_version, last_durable_sequence, "
                "checksum, checkpoint_json) VALUES (?, ?, ?, ?, ?)",
                (
                    run_id,
                    checkpoint.state_version,
                    checkpoint.last_durable_sequence,
                    checkpoint.checksum,
                    encoded_checkpoint,
                ),
            )
            connection.execute(
                "UPDATE task_queries SET status = ?, status_version = status_version + 1, "
                "run_id = ?, task_run_start_json = ?, receipt_json = ? WHERE query_id = ?",
                (
                    TaskQueryStatus.RUN_BOUND.value,
                    run_id,
                    start_json,
                    _json(updated_receipt.to_dict()),
                    query_id,
                ),
            )
            connection.commit()
            return replace(record, receipt=updated_receipt)
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise

    @staticmethod
    def _task_query_from_row(row: sqlite3.Row) -> TaskQueryRecord:
        authority = TaskQueryAuthority(**_object(row["authority_json"]))
        request = TaskQueryRequest.from_dict(_object(row["request_json"]))
        receipt = TaskQueryReceipt.from_dict(_object(row["receipt_json"]))
        return TaskQueryRecord(authority=authority, request=request, receipt=receipt)

    async def commit(self, commit: JournalCommit) -> CommitResult:
        return await self._store.run(lambda: self._sync_commit(commit))

    def _sync_commit(self, commit: JournalCommit) -> CommitResult:
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            last_sequence = self._commit_in_transaction(commit)
            connection.commit()
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise
        return CommitResult(
            run_id=commit.run_id,
            state_version=commit.new_state.state_version,
            last_durable_sequence=last_sequence,
            events_accepted=len(commit.events),
        )

    def _commit_in_transaction(self, commit: JournalCommit) -> int:
        connection = self._connection
        current_row = connection.execute(
            "SELECT state_json FROM runs WHERE run_id = ?", (commit.run_id,)
        ).fetchone()
        current = (
            None if current_row is None else RunState.from_dict(_object(current_row["state_json"]))
        )
        current_checkpoint_row = connection.execute(
            "SELECT checkpoint_json FROM checkpoints WHERE run_id = ?",
            (commit.run_id,),
        ).fetchone()
        current_checkpoint = (
            None
            if current_checkpoint_row is None
            else decode_checkpoint(current_checkpoint_row["checkpoint_json"])
        )
        fact_sequence_row = connection.execute(
            "SELECT COALESCE(MAX(fact_sequence), 0) AS max_sequence "
            "FROM loop_facts WHERE run_id = ?",
            (commit.run_id,),
        ).fetchone()
        max_fact_sequence = int(fact_sequence_row["max_sequence"])
        event_ids = [event.event_id for event in commit.events]
        known_event_ids: frozenset[str] = frozenset()
        if event_ids:
            placeholders = ",".join("?" for _ in event_ids)
            known_event_ids = frozenset(
                row["event_id"]
                for row in connection.execute(
                    f"""SELECT event_id FROM runtime_events
                        WHERE run_id = ? AND event_id IN ({placeholders})""",
                    (commit.run_id, *event_ids),
                ).fetchall()
            )
        last_event_row = connection.execute(
            "SELECT COALESCE(MAX(sequence), 0) AS last_sequence "
            "FROM runtime_events WHERE run_id = ?",
            (commit.run_id,),
        ).fetchone()
        last_existing_sequence = int(last_event_row["last_sequence"])
        event_facts = JournalEventFacts(
            known_event_ids=known_event_ids,
            last_sequence=last_existing_sequence,
        )
        step_rows = connection.execute(
            "SELECT step_id, step_json FROM steps WHERE run_id = ?", (commit.run_id,)
        ).fetchall()
        existing_steps = {
            row["step_id"]: StepRecord.from_dict(_object(row["step_json"])) for row in step_rows
        }
        intent_ids = [intent.invocation_id for intent in commit.invocation_intents]
        intent_ids.extend(result.invocation_id for result in commit.invocation_results)
        pending_invocation_id = commit.new_state.pending_invocation_ref
        if pending_invocation_id is not None:
            intent_ids.append(pending_invocation_id)
        existing_intents = self._load_intents(intent_ids)
        result_ids = [result.invocation_id for result in commit.invocation_results]
        if pending_invocation_id is not None:
            result_ids.append(pending_invocation_id)
        existing_results = self._load_results(result_ids)
        if any(result.invocation_id in existing_results for result in commit.invocation_results):
            # Reconciliation/retry of an existing invocation is a rare path: it needs the
            # durable tool.reconciled events for that invocation, so it falls back to a
            # scoped history read instead of the normal commit writes trusting frozen facts.
            event_rows = connection.execute(
                "SELECT event_json FROM runtime_events WHERE run_id = ? ORDER BY sequence",
                (commit.run_id,),
            ).fetchall()
            recon_events: dict[str, list[EventEnvelope]] = {}
            for row in event_rows:
                event = EventEnvelope.from_dict(_object(row["event_json"]))
                if (
                    event.event_type == "tool.reconciled"
                    and event.invocation_id in existing_results
                ):
                    recon_events.setdefault(event.invocation_id, []).append(event)
            event_facts = JournalEventFacts(
                known_event_ids=known_event_ids,
                last_sequence=last_existing_sequence,
                reconciliation_by_invocation={
                    invocation_id: tuple(items) for invocation_id, items in recon_events.items()
                },
            )
        result_row = connection.execute(
            "SELECT result_json, final_answer_json FROM run_results WHERE run_id = ?",
            (commit.run_id,),
        ).fetchone()
        prior_result = (
            None if result_row is None else RunResult.from_dict(_object(result_row["result_json"]))
        )
        prior_answer = (
            None
            if result_row is None or result_row["final_answer_json"] is None
            else FinalAnswer.from_dict(_object(result_row["final_answer_json"]))
        )
        prior_approval = None
        existing_approvals: dict[str, ApprovalRequest] = {}
        if commit.approval_request is not None:
            approval_row = connection.execute(
                "SELECT approval_json FROM approvals WHERE approval_id = ?",
                (commit.approval_request.approval_id,),
            ).fetchone()
            if approval_row is not None:
                prior_approval = decode_approval(approval_row["approval_json"])
                existing_approvals[prior_approval.approval_id] = prior_approval
        question = getattr(commit, "question", None)
        existing_questions: dict[str, AskUserQuestion] = {}
        if question is not None:
            question_row = connection.execute(
                "SELECT question_json FROM questions WHERE question_id = ?",
                (question.question_id,),
            ).fetchone()
            if question_row is not None:
                prior_question = AskUserQuestion.from_dict(_object(question_row["question_json"]))
                existing_questions[prior_question.question_id] = prior_question
        last_sequence = validate_journal_commit(
            commit,
            current_state=current,
            existing_steps=existing_steps,
            existing_intents=existing_intents,
            existing_results=existing_results,
            existing_run_result=prior_result,
            existing_final_answer=prior_answer,
            existing_approvals=existing_approvals,
            existing_questions=existing_questions,
            current_checkpoint=current_checkpoint,
            max_accepted_fact_sequence=max_fact_sequence,
            event_facts=event_facts,
        )

        connection.execute(
            """INSERT INTO runs(run_id, state_version, status, state_json, updated_at)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(run_id) DO UPDATE SET
                 state_version=excluded.state_version,
                 status=excluded.status,
                 state_json=excluded.state_json,
                 updated_at=excluded.updated_at""",
            (
                commit.run_id,
                commit.new_state.state_version,
                commit.new_state.status.value,
                _json(commit.new_state.to_dict()),
                commit.new_state.updated_at,
            ),
        )
        # Globally observable Run lifecycle changes are projected into the same
        # transaction: an event exists if and only if the state change committed.
        self._record_run_state_outbox(connection, commit, current)

        connection.executemany(
            """INSERT INTO runtime_events(
                   run_id, sequence, event_id, event_json
               ) VALUES (?, ?, ?, ?)""",
            [
                (
                    event.run_id,
                    event.sequence,
                    event.event_id,
                    _json(event.to_dict()),
                )
                for event in commit.events
            ],
        )
        connection.executemany(
            """INSERT INTO steps(run_id, step_id, step_json) VALUES (?, ?, ?)
               ON CONFLICT(run_id, step_id) DO UPDATE SET step_json=excluded.step_json""",
            [(step.run_id, step.step_id, _json(step.to_dict())) for step in commit.steps],
        )
        connection.executemany(
            """INSERT INTO invocation_intents(
                   invocation_id, run_id, intent_json
               ) VALUES (?, ?, ?)
               ON CONFLICT(invocation_id) DO UPDATE SET
                   run_id=excluded.run_id, intent_json=excluded.intent_json""",
            [
                (intent.invocation_id, intent.run_id, _json(intent.to_dict()))
                for intent in commit.invocation_intents
            ],
        )
        connection.executemany(
            """INSERT INTO invocation_results(
                   invocation_id, result_json
               ) VALUES (?, ?)
               ON CONFLICT(invocation_id) DO UPDATE SET result_json=excluded.result_json""",
            [
                (
                    result.invocation_id,
                    _json(project_tool_result_for_journal(result).to_dict()),
                )
                for result in commit.invocation_results
            ],
        )
        if commit.run_result is not None:
            connection.execute(
                """INSERT OR IGNORE INTO run_results(run_id, result_json, final_answer_json)
                   VALUES (?, ?, ?)""",
                (
                    commit.run_id,
                    _json(commit.run_result.to_dict()),
                    None if commit.final_answer is None else _json(commit.final_answer.to_dict()),
                ),
            )
        if commit.checkpoint is not None:
            encoded_checkpoint = encode_checkpoint(commit.checkpoint)
            connection.execute(
                """INSERT INTO checkpoints(
                       run_id, state_version, last_durable_sequence, checksum, checkpoint_json
                   ) VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(run_id) DO UPDATE SET
                     state_version=excluded.state_version,
                     last_durable_sequence=excluded.last_durable_sequence,
                     checksum=excluded.checksum,
                     checkpoint_json=excluded.checkpoint_json""",
                (
                    commit.run_id,
                    commit.checkpoint.state_version,
                    commit.checkpoint.last_durable_sequence,
                    commit.checkpoint.checksum,
                    encoded_checkpoint,
                ),
            )
        if commit.provider_continuation is not None:
            record = commit.provider_continuation
            continuation = record.continuation
            connection.execute(
                """INSERT INTO provider_continuations(
                       run_id, model_call_id, ref, provider_id, protocol,
                       payload_json, tool_call_ids_json, payload_digest
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(run_id, model_call_id) DO UPDATE SET
                     ref=excluded.ref,
                     provider_id=excluded.provider_id,
                     protocol=excluded.protocol,
                     payload_json=excluded.payload_json,
                     tool_call_ids_json=excluded.tool_call_ids_json,
                     payload_digest=excluded.payload_digest""",
                (
                    record.run_id,
                    record.model_call_id,
                    continuation.ref,
                    continuation.provider_id,
                    continuation.protocol,
                    _json(continuation.payload),
                    _json(list(continuation.tool_call_ids)),
                    continuation.payload_digest,
                ),
            )
            # 鍙繚鐣欒 Run 鏈€鏂颁竴娆″凡鎻愪氦妯″瀷璋冪敤鐨勭画鎺ョ姸鎬侊紝閬垮厤鏃犵晫澧為暱銆?
            connection.execute(
                "DELETE FROM provider_continuations WHERE run_id = ? AND model_call_id <> ?",
                (record.run_id, record.model_call_id),
            )
        if commit.approval_request is not None:
            store_approval(
                connection,
                commit.approval_request,
                previous=prior_approval,
            )
        question = getattr(commit, "question", None)
        if question is not None:
            connection.execute(
                """INSERT INTO questions(question_id, run_id, question_json)
                   VALUES (?, ?, ?)
                   ON CONFLICT(question_id) DO UPDATE SET
                     run_id=excluded.run_id,
                     question_json=excluded.question_json""",
                (
                    question.question_id,
                    question.run_id,
                    _json(question.to_dict()),
                ),
            )
        receipt = getattr(commit, "user_input_receipt", None)
        if receipt is not None:
            connection.execute(
                """INSERT INTO user_input_command_receipts(
                       command_id, question_id, command_digest, receipt_json
                   ) VALUES (?, ?, ?, ?)""",
                (
                    receipt.command_id,
                    receipt.question_id,
                    receipt.command_digest,
                    _json(receipt.to_dict()),
                ),
            )
        if commit.run_result is not None:
            self._close_task_query_for_result(connection, commit.run_id)
        return last_sequence

    @staticmethod
    def _close_task_query_for_result(connection: sqlite3.Connection, run_id: str) -> None:
        row = connection.execute(
            "SELECT * FROM task_queries WHERE run_id = ?", (run_id,)
        ).fetchone()
        if row is None:
            return
        record = SQLiteRunJournal._task_query_from_row(row)
        result_ref = f"run-result:{run_id}"
        if record.receipt.status is TaskQueryStatus.CLOSED:
            if record.receipt.result_ref == result_ref:
                return
            raise JournalError("closed Task Query has a different result reference")
        if record.receipt.status is not TaskQueryStatus.RUN_BOUND:
            raise JournalError("terminal Run does not match a run_bound Task Query")
        updated_receipt = replace(
            record.receipt,
            status=TaskQueryStatus.CLOSED,
            result_ref=result_ref,
        )
        connection.execute(
            "UPDATE task_queries SET status = ?, status_version = status_version + 1, "
            "failure_code = NULL, receipt_json = ? WHERE query_id = ?",
            (
                TaskQueryStatus.CLOSED.value,
                _json(updated_receipt.to_dict()),
                record.receipt.query_id,
            ),
        )

    async def accept_fact(self, fact: LoopFactRecord) -> LoopFactRecord:
        return await self._store.run(lambda: self._sync_accept_fact(fact))

    def _sync_accept_fact(self, fact: LoopFactRecord) -> LoopFactRecord:
        if fact.fact_sequence != 0:
            raise JournalError("AcceptFact requests must not assign fact_sequence")
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            accepted = self._accept_fact_in_transaction(fact)
            connection.commit()
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise
        return accepted

    def _accept_fact_in_transaction(self, fact: LoopFactRecord) -> LoopFactRecord:
        connection = self._connection
        if (
            connection.execute("SELECT 1 FROM runs WHERE run_id = ?", (fact.run_id,)).fetchone()
            is None
        ):
            raise JournalError("cannot accept a Loop fact for an unknown Run")
        existing_row = connection.execute(
            "SELECT fact_type, fact_digest, fact_json FROM loop_facts "
            "WHERE run_id = ? AND fact_id = ?",
            (fact.run_id, fact.fact_id),
        ).fetchone()
        if existing_row is not None:
            if (
                existing_row["fact_type"] != fact.fact_type
                or existing_row["fact_digest"] != fact.fact_digest
            ):
                raise JournalError(f"fact_id {fact.fact_id!r} has different content")
            accepted = LoopFactRecord.from_dict(_object(existing_row["fact_json"]))
            return accepted
        sequence_row = connection.execute(
            "SELECT COALESCE(MAX(fact_sequence), 0) + 1 AS next_sequence "
            "FROM loop_facts WHERE run_id = ?",
            (fact.run_id,),
        ).fetchone()
        accepted = replace(fact, fact_sequence=int(sequence_row["next_sequence"]))
        connection.execute(
            "INSERT INTO loop_facts(run_id, fact_sequence, fact_id, fact_type, "
            "fact_digest, fact_json) VALUES (?, ?, ?, ?, ?, ?)",
            (
                accepted.run_id,
                accepted.fact_sequence,
                accepted.fact_id,
                accepted.fact_type,
                accepted.fact_digest,
                _json(accepted.to_dict()),
            ),
        )
        return accepted

    async def list_facts(
        self,
        run_id: str,
        *,
        after_sequence: int = 0,
    ) -> tuple[LoopFactRecord, ...]:
        return self._sync_list_facts(run_id, after_sequence=after_sequence)

    def _sync_list_facts(
        self,
        run_id: str,
        *,
        after_sequence: int = 0,
    ) -> tuple[LoopFactRecord, ...]:
        if after_sequence < 0:
            raise ValueError("after_sequence must be non-negative")
        rows = self._read_connection.execute(
            "SELECT fact_json FROM loop_facts WHERE run_id = ? AND fact_sequence > ? "
            "ORDER BY fact_sequence",
            (run_id, after_sequence),
        ).fetchall()
        return tuple(LoopFactRecord.from_dict(_object(row["fact_json"])) for row in rows)

    def _load_intents(self, invocation_ids: Iterable[str]) -> dict[str, ToolInvocation]:
        values = tuple(invocation_ids)
        if not values:
            return {}
        placeholders = ",".join("?" for _ in values)
        rows = self._connection.execute(
            f"""SELECT invocation_id, intent_json FROM invocation_intents
                WHERE invocation_id IN ({placeholders})""",
            values,
        ).fetchall()
        return {
            row["invocation_id"]: ToolInvocation.from_dict(_object(row["intent_json"]))
            for row in rows
        }

    def _load_results(self, invocation_ids: Iterable[str]) -> dict[str, ToolResult]:
        values = tuple(invocation_ids)
        if not values:
            return {}
        placeholders = ",".join("?" for _ in values)
        rows = self._connection.execute(
            f"""SELECT invocation_id, result_json FROM invocation_results
                WHERE invocation_id IN ({placeholders})""",
            values,
        ).fetchall()
        return {
            row["invocation_id"]: ToolResult.from_dict(_object(row["result_json"])) for row in rows
        }

    async def load_run(self, run_id: str) -> RunState | None:
        return self._sync_load_run(run_id)

    def _sync_load_run(self, run_id: str) -> RunState | None:
        row = self._read_connection.execute(
            "SELECT state_json FROM runs WHERE run_id = ?", (run_id,)
        ).fetchone()
        return None if row is None else RunState.from_dict(_object(row["state_json"]))

    async def load_checkpoint(self, run_id: str) -> RunCheckpoint | None:
        return self._sync_load_checkpoint(run_id)

    def _sync_load_checkpoint(self, run_id: str) -> RunCheckpoint | None:
        row = self._read_connection.execute(
            """SELECT state_version, last_durable_sequence, checksum, checkpoint_json
               FROM checkpoints WHERE run_id = ?""",
            (run_id,),
        ).fetchone()
        if row is None:
            return None
        checkpoint = decode_checkpoint(row["checkpoint_json"])
        if (
            checkpoint.run_id != run_id
            or checkpoint.state_version != row["state_version"]
            or checkpoint.last_durable_sequence != row["last_durable_sequence"]
            or checkpoint.checksum != row["checksum"]
        ):
            raise ValueError("checkpoint columns do not match the encoded checkpoint")
        return checkpoint

    async def list_events(
        self,
        run_id: str,
        *,
        after_sequence: int = 0,
        limit: int | None = None,
    ) -> tuple[EventEnvelope, ...]:
        return self._sync_list_events(run_id, after_sequence=after_sequence, limit=limit)

    def _sync_list_events(
        self,
        run_id: str,
        *,
        after_sequence: int = 0,
        limit: int | None = None,
    ) -> tuple[EventEnvelope, ...]:
        if limit is None:
            rows = self._read_connection.execute(
                """SELECT event_json FROM runtime_events
                   WHERE run_id = ? AND sequence > ? ORDER BY sequence""",
                (run_id, after_sequence),
            ).fetchall()
        else:
            rows = self._read_connection.execute(
                """SELECT event_json FROM runtime_events
                   WHERE run_id = ? AND sequence > ? ORDER BY sequence LIMIT ?""",
                (run_id, after_sequence, limit),
            ).fetchall()
        return tuple(EventEnvelope.from_dict(_object(row["event_json"])) for row in rows)

    # -- Run Inspector read projections ---------------------------------------
    #
    # The Host Inspector needs one owner-scoped aggregate view per Run. Both
    # reads stay on the read connection and complete inside one deferred
    # transaction, so a concurrently committed Run transition cannot tear the
    # snapshot (owner row, Run state, Steps, ordered events) into two versions.

    async def read_inspector_slice(
        self,
        *,
        tenant_id: str,
        owner_ref: str,
        session_id: str,
        run_id: str,
        event_limit: int,
        after_sequence: int = 0,
        through_sequence: int | None = None,
    ) -> InspectorRunSlice | None:
        return read_run_slice(
            self._read_connection,
            tenant_id=tenant_id,
            owner_ref=owner_ref,
            session_id=session_id,
            run_id=run_id,
            after_sequence=after_sequence,
            event_limit=event_limit,
            through_sequence=through_sequence,
        )

    async def list_inspector_runs(
        self,
        *,
        tenant_id: str,
        owner_ref: str,
        limit: int,
        after_sort_key: str | None = None,
        after_run_id: str | None = None,
        statuses: Sequence[str] | None = None,
        query: str | None = None,
        since: str | None = None,
        until: str | None = None,
    ) -> tuple[InspectorRunRow, ...]:
        return list_owner_runs(
            self._read_connection,
            tenant_id=tenant_id,
            owner_ref=owner_ref,
            limit=limit,
            after_sort_key=after_sort_key,
            after_run_id=after_run_id,
            statuses=statuses,
            query=query,
            since=since,
            until=until,
        )

    # -- Durable application event source (Run state outbox) -----------------

    def _record_run_state_outbox(
        self,
        connection: sqlite3.Connection,
        commit: JournalCommit,
        current: RunState | None,
    ) -> None:
        """Project one committed Run lifecycle transition into the outbox.

        Runs without an owner record cannot be attributed to an identity; they
        predate admission bookkeeping and are intentionally not published.
        """

        previous_status = None if current is None else current.status.value
        status = commit.new_state.status.value
        if previous_status == status:
            return
        owner_row = connection.execute(
            "SELECT tenant_id, principal_id, session_id FROM run_owners WHERE run_id = ?",
            (commit.run_id,),
        ).fetchone()
        if owner_row is None:
            return
        session_id = owner_row["session_id"] or None
        payload = RunStateEventPayload(
            run_id=commit.run_id,
            status=status,
            state_version=commit.new_state.state_version,
            last_durable_sequence=commit.new_state.last_durable_sequence,
            updated_at=commit.new_state.updated_at,
            session_id=session_id,
            error_code=safe_run_error_code(commit.new_state.terminal_error),
        ).to_dict()
        connection.execute(
            """INSERT INTO run_state_outbox(
                   event_id, event_type, source, subject_id, session_id,
                   tenant_id, principal_id, occurred_at, payload_json
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                f"journal:{RUN_STATE_EVENT}:{commit.run_id}:{commit.new_state.state_version}",
                RUN_STATE_EVENT,
                "journal",
                commit.run_id,
                session_id,
                owner_row["tenant_id"],
                owner_row["principal_id"],
                commit.new_state.updated_at,
                _json(payload),
            ),
        )

    async def list_application_events(
        self,
        *,
        tenant_id: str,
        principal_id: str,
        after_sequence: int,
        limit: int,
        session_id: str | None = None,
    ) -> tuple[ApplicationEvent, ...]:
        return self._sync_list_application_events(
            tenant_id=tenant_id,
            principal_id=principal_id,
            after_sequence=after_sequence,
            limit=limit,
            session_id=session_id,
        )

    def _sync_list_application_events(
        self,
        *,
        tenant_id: str,
        principal_id: str,
        after_sequence: int,
        limit: int,
        session_id: str | None = None,
    ) -> tuple[ApplicationEvent, ...]:
        clauses = ["tenant_id = ?", "principal_id = ?", "sequence > ?"]
        parameters: list[Any] = [tenant_id, principal_id, after_sequence]
        if session_id is not None:
            clauses.append("session_id = ?")
            parameters.append(session_id)
        rows = self._read_connection.execute(
            f"""SELECT * FROM run_state_outbox
                WHERE {" AND ".join(clauses)}
                ORDER BY sequence LIMIT ?""",
            (*parameters, limit),
        ).fetchall()
        return tuple(_application_event_from_row(row) for row in rows)

    async def application_event_position(self, *, tenant_id: str, principal_id: str) -> int:
        row = self._read_connection.execute(
            """SELECT COALESCE(MAX(sequence), 0) AS position FROM run_state_outbox
               WHERE tenant_id = ? AND principal_id = ?""",
            (tenant_id, principal_id),
        ).fetchone()
        return int(row["position"])

    async def application_event_earliest_position(
        self, *, tenant_id: str, principal_id: str
    ) -> int:
        # ``run_state_outbox.sequence`` is a database-wide AUTOINCREMENT
        # column, so an owner's rows are naturally interleaved with holes
        # owned by other principals. MIN(sequence) therefore says nothing
        # about missing history. The outbox is append-only (there is no
        # retention/trimming path), so every owner retains its full history
        # and the earliest resumable position is the beginning of time.
        _ = (tenant_id, principal_id)
        return 0

    async def record_result_readable(
        self,
        *,
        tenant_id: str,
        principal_id: str,
        session_id: str,
        run_id: str,
        position: int,
        state_version: int,
        occurred_at: str,
    ) -> ApplicationEvent | None:
        event_id = f"journal:{RUN_RESULT_READABLE_EVENT}:{run_id}:{position}"
        # Transcript repair runs on the read path; once the event exists there is
        # nothing to publish, so keep that path read-only instead of taking a
        # write transaction on every history load.
        published = (
            self._read_connection.execute(
                "SELECT 1 FROM run_state_outbox WHERE event_id = ?", (event_id,)
            ).fetchone()
            is not None
        )
        if published:
            return None
        return await self._store.run(
            lambda: self._sync_record_result_readable(
                tenant_id=tenant_id,
                principal_id=principal_id,
                session_id=session_id,
                run_id=run_id,
                position=position,
                state_version=state_version,
                occurred_at=occurred_at,
            )
        )

    def _sync_record_result_readable(
        self,
        *,
        tenant_id: str,
        principal_id: str,
        session_id: str,
        run_id: str,
        position: int,
        state_version: int,
        occurred_at: str,
    ) -> ApplicationEvent:
        event_id = f"journal:{RUN_RESULT_READABLE_EVENT}:{run_id}:{position}"
        payload = ResultReadableEventPayload(
            run_id=run_id,
            session_id=session_id,
            position=position,
            state_version=state_version,
        ).to_dict()
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            connection.execute(
                """INSERT INTO run_state_outbox(
                       event_id, event_type, source, subject_id, session_id,
                       tenant_id, principal_id, occurred_at, payload_json
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(event_id) DO NOTHING""",
                (
                    event_id,
                    RUN_RESULT_READABLE_EVENT,
                    "journal",
                    run_id,
                    session_id,
                    tenant_id,
                    principal_id,
                    occurred_at,
                    _json(payload),
                ),
            )
            row = connection.execute(
                "SELECT * FROM run_state_outbox WHERE event_id = ?", (event_id,)
            ).fetchone()
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        if row is None:
            raise JournalError(f"result-readable event {event_id} was not persisted")
        return _application_event_from_row(row)

    async def latest_runs_for_sessions(
        self, *, tenant_id: str, principal_id: str, session_ids: tuple[str, ...]
    ) -> Mapping[str, RunActivityProjection]:
        return self._sync_latest_runs_for_sessions(
            tenant_id=tenant_id, principal_id=principal_id, session_ids=session_ids
        )

    def _sync_latest_runs_for_sessions(
        self, *, tenant_id: str, principal_id: str, session_ids: tuple[str, ...]
    ) -> Mapping[str, RunActivityProjection]:
        if not session_ids:
            return {}
        placeholders = ",".join("?" for _ in session_ids)
        rows = self._read_connection.execute(
            f"""SELECT session_id, run_id, status, state_version, updated_at, state_json
                FROM (
                    SELECT o.session_id AS session_id,
                           r.run_id AS run_id,
                           r.status AS status,
                           r.state_version AS state_version,
                           COALESCE(r.updated_at, '') AS updated_at,
                           r.state_json AS state_json,
                           ROW_NUMBER() OVER (
                               PARTITION BY o.session_id
                               ORDER BY COALESCE(r.updated_at, '') DESC, r.rowid DESC
                           ) AS position
                    FROM run_owners o
                    JOIN runs r ON r.run_id = o.run_id
                    WHERE o.tenant_id = ? AND o.principal_id = ?
                      AND o.session_id IN ({placeholders})
                )
                WHERE position = 1""",
            (tenant_id, principal_id, *session_ids),
        ).fetchall()
        projections: dict[str, RunActivityProjection] = {}
        for row in rows:
            state = RunState.from_dict(_object(row["state_json"]))
            projections[row["session_id"]] = RunActivityProjection(
                run_id=row["run_id"],
                session_id=row["session_id"],
                status=row["status"],
                state_version=int(row["state_version"]),
                last_durable_sequence=state.last_durable_sequence,
                updated_at=row["updated_at"],
                terminal_error=safe_run_error_code(state.terminal_error),
            )
        return projections

    async def list_steps(self, run_id: str) -> tuple[StepRecord, ...]:
        return self._sync_list_steps(run_id)

    def _sync_list_steps(self, run_id: str) -> tuple[StepRecord, ...]:
        rows = self._read_connection.execute(
            "SELECT step_json FROM steps WHERE run_id = ? ORDER BY rowid", (run_id,)
        ).fetchall()
        return tuple(StepRecord.from_dict(_object(row["step_json"])) for row in rows)

    async def load_invocation(self, invocation_id: str) -> ToolInvocation | None:
        return self._sync_load_invocation(invocation_id)

    def _sync_load_invocation(self, invocation_id: str) -> ToolInvocation | None:
        row = self._read_connection.execute(
            "SELECT intent_json FROM invocation_intents WHERE invocation_id = ?",
            (invocation_id,),
        ).fetchone()
        return None if row is None else ToolInvocation.from_dict(_object(row["intent_json"]))

    async def load_result(self, invocation_id: str) -> ToolResult | None:
        return self._sync_load_result(invocation_id)

    def _sync_load_result(self, invocation_id: str) -> ToolResult | None:
        row = self._read_connection.execute(
            "SELECT result_json FROM invocation_results WHERE invocation_id = ?",
            (invocation_id,),
        ).fetchone()
        return None if row is None else ToolResult.from_dict(_object(row["result_json"]))

    async def store(self, draft: ToolResultArtifactDraft) -> StoredToolResultArtifact:
        return await self._store.run(lambda: self._sync_store(draft))

    def _sync_store(self, draft: ToolResultArtifactDraft) -> StoredToolResultArtifact:
        """Persist one original tool payload idempotently, bounded per Run."""

        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            existing = connection.execute(
                """SELECT * FROM tool_result_artifacts
                   WHERE run_id = ? AND artifact_ref = ?""",
                (draft.run_id, draft.artifact_ref),
            ).fetchone()
            if existing is not None:
                connection.commit()
                return _artifact_from_row(existing)
            used = int(
                connection.execute(
                    """SELECT COALESCE(SUM(byte_size), 0) FROM tool_result_artifacts
                       WHERE run_id = ?""",
                    (draft.run_id,),
                ).fetchone()[0]
            )
            if used + draft.byte_size > MAX_RUN_ARTIFACT_BYTES:
                raise ArtifactError(ARTIFACT_ERROR_RUN_QUOTA_EXCEEDED)
            created_at = draft.created_at if draft.created_at is not None else utc_now()
            connection.execute(
                """INSERT INTO tool_result_artifacts (
                       artifact_ref, run_id, invocation_id, tenant_id, principal_id,
                       capture_reason, media_type, byte_size, sha256, preview,
                       content, created_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    draft.artifact_ref,
                    draft.run_id,
                    draft.invocation_id,
                    draft.tenant_id,
                    draft.principal_id,
                    draft.capture_reason,
                    draft.media_type,
                    draft.byte_size,
                    draft.sha256,
                    draft.preview,
                    draft.content,
                    created_at,
                ),
            )
            connection.commit()
            return StoredToolResultArtifact(
                artifact_ref=draft.artifact_ref,
                run_id=draft.run_id,
                invocation_id=draft.invocation_id,
                tenant_id=draft.tenant_id,
                principal_id=draft.principal_id,
                capture_reason=draft.capture_reason,
                media_type=draft.media_type,
                byte_size=draft.byte_size,
                sha256=draft.sha256,
                preview=draft.preview,
                content=draft.content,
                created_at=created_at,
            )
        except BaseException:
            connection.rollback()
            raise

    async def load(
        self,
        artifact_ref: str,
        *,
        tenant_id: str,
        principal_id: str,
        run_id: str | None = None,
    ) -> StoredToolResultArtifact | None:
        return self._sync_load(
            artifact_ref,
            tenant_id=tenant_id,
            principal_id=principal_id,
            run_id=run_id,
        )

    def _sync_load(
        self,
        artifact_ref: str,
        *,
        tenant_id: str,
        principal_id: str,
        run_id: str | None = None,
    ) -> StoredToolResultArtifact | None:
        row = self._read_connection.execute(
            """SELECT * FROM tool_result_artifacts
               WHERE artifact_ref = ? AND tenant_id = ? AND principal_id = ?
                 AND (? IS NULL OR run_id = ?)""",
            (artifact_ref, tenant_id, principal_id, run_id, run_id),
        ).fetchone()
        return None if row is None else _artifact_from_row(row)

    async def purge_run(self, run_id: str) -> int:
        return await self._store.run(lambda: self._sync_purge_run(run_id))

    def _sync_purge_run(self, run_id: str) -> int:
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            deleted = connection.execute(
                "DELETE FROM tool_result_artifacts WHERE run_id = ?",
                (run_id,),
            ).rowcount
            connection.commit()
            return int(deleted)
        except BaseException:
            connection.rollback()
            raise

    async def purge_session(
        self,
        *,
        tenant_id: str,
        principal_id: str,
        session_id: str,
    ) -> int:
        return await self._store.run(
            partial(
                self._sync_purge_session,
                tenant_id=tenant_id,
                principal_id=principal_id,
                session_id=session_id,
            )
        )

    def _sync_purge_session(
        self,
        *,
        tenant_id: str,
        principal_id: str,
        session_id: str,
    ) -> int:
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            deleted = connection.execute(
                """DELETE FROM tool_result_artifacts
                   WHERE tenant_id = ? AND principal_id = ? AND run_id IN (
                       SELECT run_id FROM run_owners
                       WHERE tenant_id = ? AND principal_id = ? AND session_id = ?
                   )""",
                (tenant_id, principal_id, tenant_id, principal_id, session_id),
            ).rowcount
            connection.commit()
            return int(deleted)
        except BaseException:
            connection.rollback()
            raise

    async def purge_session_runs(
        self,
        *,
        tenant_id: str,
        principal_id: str,
        session_id: str,
    ) -> tuple[str, ...]:
        return await self._store.run(
            partial(
                self._sync_purge_session_runs,
                tenant_id=tenant_id,
                principal_id=principal_id,
                session_id=session_id,
            )
        )

    def _sync_purge_session_runs(
        self,
        *,
        tenant_id: str,
        principal_id: str,
        session_id: str,
    ) -> tuple[str, ...]:
        """Remove terminal Runs and derived rows for one deleted/expired Session."""

        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            owner_rows = connection.execute(
                """SELECT ro.run_id, r.status
                   FROM run_owners AS ro
                   LEFT JOIN runs AS r ON r.run_id = ro.run_id
                   WHERE ro.tenant_id = ? AND ro.principal_id = ? AND ro.session_id = ?""",
                (tenant_id, principal_id, session_id),
            ).fetchall()
            if not owner_rows:
                connection.commit()
                return ()
            for row in owner_rows:
                status = row["status"]
                if status is not None and str(status) not in _TERMINAL_STATUS_VALUES:
                    connection.rollback()
                    return ()
            run_ids = tuple(str(row["run_id"]) for row in owner_rows)
            placeholders = ", ".join("?" for _ in run_ids)
            connection.execute(
                f"DELETE FROM tool_result_artifacts WHERE run_id IN ({placeholders})",
                run_ids,
            )
            connection.execute(
                f"DELETE FROM task_queries WHERE run_id IN ({placeholders})",
                run_ids,
            )
            connection.execute(
                "DELETE FROM session_slots WHERE tenant_id = ? AND principal_id = ? "
                "AND session_id = ?",
                (tenant_id, principal_id, session_id),
            )
            connection.execute(
                "DELETE FROM run_admissions WHERE tenant_id = ? AND principal_id = ? "
                "AND session_id = ?",
                (tenant_id, principal_id, session_id),
            )
            connection.execute(
                f"DELETE FROM session_admissions_v2 WHERE run_id IN ({placeholders})",
                run_ids,
            )
            connection.execute(
                "DELETE FROM run_state_outbox WHERE tenant_id = ? AND principal_id = ? "
                "AND session_id = ?",
                (tenant_id, principal_id, session_id),
            )
            connection.execute(
                f"DELETE FROM runs WHERE run_id IN ({placeholders})",
                run_ids,
            )
            connection.execute(
                f"DELETE FROM run_owners WHERE run_id IN ({placeholders})",
                run_ids,
            )
            connection.commit()
            return run_ids
        except BaseException:
            connection.rollback()
            raise

    async def prune_orphans(self, *, older_than_seconds: float = 86_400.0) -> int:
        return await self._store.run(
            lambda: self._sync_prune_orphans(older_than_seconds=older_than_seconds)
        )

    def _sync_prune_orphans(self, *, older_than_seconds: float = 86_400.0) -> int:
        return self._prune_orphan_artifacts(older_than_seconds=older_than_seconds)

    def _prune_orphan_artifacts(self, *, older_than_seconds: float) -> int:
        cutoff = _utc_cutoff(older_than_seconds)
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            deleted = connection.execute(
                """DELETE FROM tool_result_artifacts
                   WHERE created_at < ?
                     AND run_id NOT IN (SELECT run_id FROM runs)""",
                (cutoff,),
            ).rowcount
            connection.commit()
            return int(deleted)
        except BaseException:
            connection.rollback()
            raise

    async def load_run_result(self, run_id: str) -> RunResult | None:
        return self._sync_load_run_result(run_id)

    def _sync_load_run_result(self, run_id: str) -> RunResult | None:
        row = self._read_connection.execute(
            "SELECT result_json FROM run_results WHERE run_id = ?", (run_id,)
        ).fetchone()
        return None if row is None else RunResult.from_dict(_object(row["result_json"]))

    async def load_final_answer(self, run_id: str) -> FinalAnswer | None:
        return self._sync_load_final_answer(run_id)

    def _sync_load_final_answer(self, run_id: str) -> FinalAnswer | None:
        row = self._read_connection.execute(
            "SELECT final_answer_json FROM run_results WHERE run_id = ?", (run_id,)
        ).fetchone()
        return (
            None
            if row is None or row["final_answer_json"] is None
            else FinalAnswer.from_dict(_object(row["final_answer_json"]))
        )

    async def load_latest_provider_continuation(
        self, run_id: str
    ) -> ProviderContinuationRecord | None:
        return self._sync_load_latest_provider_continuation(run_id)

    def _sync_load_latest_provider_continuation(
        self, run_id: str
    ) -> ProviderContinuationRecord | None:
        row = self._read_connection.execute(
            """SELECT model_call_id, ref, provider_id, protocol, payload_json,
                      tool_call_ids_json, payload_digest
               FROM provider_continuations
               WHERE run_id = ? ORDER BY rowid DESC LIMIT 1""",
            (run_id,),
        ).fetchone()
        if row is None:
            return None
        stored_call_ids = json.loads(row["tool_call_ids_json"])
        if not isinstance(stored_call_ids, list):
            raise ValueError("stored provider continuation tool_call_ids must be a list")
        continuation = ProviderContinuation(
            ref=row["ref"],
            provider_id=row["provider_id"],
            protocol=row["protocol"],
            payload=_object(row["payload_json"]),
            tool_call_ids=tuple(stored_call_ids),
            payload_digest=row["payload_digest"],
        )
        return ProviderContinuationRecord(
            run_id=run_id,
            model_call_id=row["model_call_id"],
            continuation=continuation,
        )

    async def load_cancel_receipt(self, command_id: str) -> CancelCommandReceipt | None:
        return self._sync_load_cancel_receipt(command_id)

    def _sync_load_cancel_receipt(self, command_id: str) -> CancelCommandReceipt | None:
        row = self._read_connection.execute(
            "SELECT receipt_json FROM cancel_receipts WHERE command_id = ?", (command_id,)
        ).fetchone()
        return None if row is None else CancelCommandReceipt.from_dict(_object(row["receipt_json"]))

    async def has_cancel_receipt(self, run_id: str) -> bool:
        return self._sync_has_cancel_receipt(run_id)

    def _sync_has_cancel_receipt(self, run_id: str) -> bool:
        return (
            self._read_connection.execute(
                "SELECT 1 FROM cancel_receipts WHERE run_id = ? LIMIT 1", (run_id,)
            ).fetchone()
            is not None
        )

    async def save_cancel_receipt(self, receipt: CancelCommandReceipt) -> CancelCommandReceipt:
        return await self._store.run(lambda: self._sync_save_cancel_receipt(receipt))

    def _sync_save_cancel_receipt(self, receipt: CancelCommandReceipt) -> CancelCommandReceipt:
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            existing = connection.execute(
                """SELECT command_digest, run_id, receipt_json
                   FROM cancel_receipts WHERE command_id = ?""",
                (receipt.command_id,),
            ).fetchone()
            if existing is not None:
                if (
                    existing["command_digest"] != receipt.command_digest
                    or existing["run_id"] != receipt.run_id
                ):
                    raise JournalError(f"command_id {receipt.command_id} has different content")
                stored = CancelCommandReceipt.from_dict(_object(existing["receipt_json"]))
                connection.rollback()
                return stored
            if (
                connection.execute(
                    "SELECT 1 FROM runs WHERE run_id = ?", (receipt.run_id,)
                ).fetchone()
                is None
            ):
                raise JournalError(f"run {receipt.run_id} does not exist")
            connection.execute(
                """INSERT INTO cancel_receipts(
                       command_id, command_digest, run_id, receipt_json
                   ) VALUES (?, ?, ?, ?)""",
                (
                    receipt.command_id,
                    receipt.command_digest,
                    receipt.run_id,
                    _json(receipt.to_dict()),
                ),
            )
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        return receipt

    async def load_pause_receipt(self, command_id: str) -> PauseCommandReceipt | None:
        return self._sync_load_pause_receipt(command_id)

    def _sync_load_pause_receipt(self, command_id: str) -> PauseCommandReceipt | None:
        row = self._read_connection.execute(
            "SELECT receipt_json FROM pause_command_receipts WHERE command_id = ?",
            (command_id,),
        ).fetchone()
        return None if row is None else PauseCommandReceipt.from_dict(_object(row["receipt_json"]))

    async def save_pause_receipt(self, receipt: PauseCommandReceipt) -> PauseCommandReceipt:
        return await self._store.run(lambda: self._sync_save_pause_receipt(receipt))

    def _sync_save_pause_receipt(self, receipt: PauseCommandReceipt) -> PauseCommandReceipt:
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            existing = connection.execute(
                """SELECT command_digest, run_id, receipt_json
                   FROM pause_command_receipts WHERE command_id = ?""",
                (receipt.command_id,),
            ).fetchone()
            if existing is not None:
                if (
                    existing["command_digest"] != receipt.command_digest
                    or existing["run_id"] != receipt.run_id
                ):
                    raise JournalError(f"command_id {receipt.command_id} has different content")
                stored = PauseCommandReceipt.from_dict(_object(existing["receipt_json"]))
                connection.rollback()
                return stored
            if (
                connection.execute(
                    "SELECT 1 FROM runs WHERE run_id = ?", (receipt.run_id,)
                ).fetchone()
                is None
            ):
                raise JournalError(f"run {receipt.run_id} does not exist")
            connection.execute(
                """INSERT INTO pause_command_receipts(
                       command_id, command_digest, run_id, receipt_json
                   ) VALUES (?, ?, ?, ?)""",
                (
                    receipt.command_id,
                    receipt.command_digest,
                    receipt.run_id,
                    _json(receipt.to_dict()),
                ),
            )
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        return receipt

    async def load_resume_receipt(self, command_id: str) -> ResumeCommandReceipt | None:
        return self._sync_load_resume_receipt(command_id)

    def _sync_load_resume_receipt(self, command_id: str) -> ResumeCommandReceipt | None:
        row = self._read_connection.execute(
            "SELECT receipt_json FROM resume_command_receipts WHERE command_id = ?",
            (command_id,),
        ).fetchone()
        return None if row is None else ResumeCommandReceipt.from_dict(_object(row["receipt_json"]))

    async def claim_resume_receipt(
        self, receipt: ResumeCommandReceipt
    ) -> tuple[ResumeCommandReceipt, bool]:
        return await self._store.run(lambda: self._sync_claim_resume_receipt(receipt))

    def _sync_claim_resume_receipt(
        self, receipt: ResumeCommandReceipt
    ) -> tuple[ResumeCommandReceipt, bool]:
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            existing = connection.execute(
                """SELECT command_digest, run_id, receipt_json
                   FROM resume_command_receipts WHERE command_id = ?""",
                (receipt.command_id,),
            ).fetchone()
            if existing is not None:
                if (
                    existing["command_digest"] != receipt.command_digest
                    or existing["run_id"] != receipt.run_id
                ):
                    raise JournalError(f"command_id {receipt.command_id} has different content")
                stored = ResumeCommandReceipt.from_dict(_object(existing["receipt_json"]))
                connection.rollback()
                return stored, False
            run_exists = connection.execute(
                "SELECT 1 FROM runs WHERE run_id = ?", (receipt.run_id,)
            ).fetchone()
            if run_exists is None:
                raise JournalError(f"run {receipt.run_id} does not exist")
            connection.execute(
                """INSERT INTO resume_command_receipts(
                       command_id, command_digest, run_id, receipt_json
                   ) VALUES (?, ?, ?, ?)""",
                (
                    receipt.command_id,
                    receipt.command_digest,
                    receipt.run_id,
                    _json(receipt.to_dict()),
                ),
            )
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        return receipt, True

    async def complete_resume_receipt(self, receipt: ResumeCommandReceipt) -> ResumeCommandReceipt:
        return await self._store.run(lambda: self._sync_complete_resume_receipt(receipt))

    def _sync_complete_resume_receipt(self, receipt: ResumeCommandReceipt) -> ResumeCommandReceipt:
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            existing = connection.execute(
                """SELECT command_digest, run_id, receipt_json
                   FROM resume_command_receipts WHERE command_id = ?""",
                (receipt.command_id,),
            ).fetchone()
            if (
                existing is None
                or existing["command_digest"] != receipt.command_digest
                or existing["run_id"] != receipt.run_id
            ):
                raise JournalError(f"resume command {receipt.command_id} has no matching claim")
            stored = ResumeCommandReceipt.from_dict(_object(existing["receipt_json"]))
            if stored.phase == "completed":
                connection.rollback()
                return stored
            connection.execute(
                "UPDATE resume_command_receipts SET receipt_json = ? WHERE command_id = ?",
                (_json(receipt.to_dict()), receipt.command_id),
            )
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        return receipt

    async def load_approval(self, approval_id: str) -> ApprovalRequest | None:
        return self._sync_load_approval(approval_id)

    def _sync_load_approval(self, approval_id: str) -> ApprovalRequest | None:
        row = self._read_connection.execute(
            "SELECT approval_json FROM approvals WHERE approval_id = ?", (approval_id,)
        ).fetchone()
        return None if row is None else decode_approval(row["approval_json"])

    async def load_approval_receipt(self, command_id: str) -> ApprovalCommandReceipt | None:
        return self._sync_load_approval_receipt(command_id)

    def _sync_load_approval_receipt(self, command_id: str) -> ApprovalCommandReceipt | None:
        row = self._read_connection.execute(
            "SELECT receipt_json FROM approval_command_receipts WHERE command_id = ?",
            (command_id,),
        ).fetchone()
        return None if row is None else decode_approval_receipt(row["receipt_json"])

    async def commit_approval_resolution(
        self,
        *,
        expected_state_version: int,
        expected: ApprovalRequest,
        updated: ApprovalRequest,
        receipt: ApprovalCommandReceipt,
    ) -> ApprovalCommandReceipt:
        return await self._store.run(
            partial(
                self._sync_commit_approval_resolution,
                expected_state_version=expected_state_version,
                expected=expected,
                updated=updated,
                receipt=receipt,
            )
        )

    def _sync_commit_approval_resolution(
        self,
        *,
        expected_state_version: int,
        expected: ApprovalRequest,
        updated: ApprovalRequest,
        receipt: ApprovalCommandReceipt,
    ) -> ApprovalCommandReceipt:
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            previous_row = connection.execute(
                """SELECT command_digest, approval_id, receipt_json
                   FROM approval_command_receipts WHERE command_id = ?""",
                (receipt.command_id,),
            ).fetchone()
            if previous_row is not None:
                previous = decode_approval_receipt(previous_row["receipt_json"])
                stored = validate_approval_replay(previous, receipt)
                connection.rollback()
                return stored

            state_row = connection.execute(
                "SELECT state_version, status, state_json FROM runs WHERE run_id = ?",
                (expected.run_id,),
            ).fetchone()
            if (
                state_row is None
                or state_row["state_version"] != expected_state_version
                or state_row["status"] != "waiting_approval"
                or RunState.from_dict(_object(state_row["state_json"])).pending_approval_ref
                != expected.approval_id
            ):
                raise JournalError("approval command Run state changed")
            current_row = connection.execute(
                "SELECT approval_json FROM approvals WHERE approval_id = ?",
                (expected.approval_id,),
            ).fetchone()
            if current_row is None:
                raise JournalError("approval request does not exist")
            current_approval = decode_approval(current_row["approval_json"])
            if current_approval != expected:
                raise JournalError("approval request changed before command commit")
            validate_approval_update(expected, updated, receipt)
            connection.execute(
                "UPDATE approvals SET approval_json = ? WHERE approval_id = ?",
                (encode_approval(updated), updated.approval_id),
            )
            connection.execute(
                """INSERT INTO approval_command_receipts(
                       command_id, approval_id, command_digest, receipt_json
                   ) VALUES (?, ?, ?, ?)""",
                (
                    receipt.command_id,
                    receipt.approval_id,
                    receipt.command_digest,
                    encode_approval_receipt(receipt),
                ),
            )
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        return receipt

    async def load_question(self, question_id: str) -> AskUserQuestion | None:
        return self._sync_load_question(question_id)

    def _sync_load_question(self, question_id: str) -> AskUserQuestion | None:
        row = self._read_connection.execute(
            "SELECT question_json FROM questions WHERE question_id = ?",
            (question_id,),
        ).fetchone()
        return None if row is None else AskUserQuestion.from_dict(_object(row["question_json"]))

    async def load_user_input_receipt(
        self,
        command_id: str,
    ) -> UserInputCommandReceipt | None:
        return self._sync_load_user_input_receipt(command_id)

    def _sync_load_user_input_receipt(
        self,
        command_id: str,
    ) -> UserInputCommandReceipt | None:
        row = self._read_connection.execute(
            "SELECT receipt_json FROM user_input_command_receipts WHERE command_id = ?",
            (command_id,),
        ).fetchone()
        return (
            None if row is None else UserInputCommandReceipt.from_dict(_object(row["receipt_json"]))
        )

    async def commit_user_input(
        self,
        *,
        commit: JournalCommit,
        fact: LoopFactRecord,
    ) -> tuple[CommitResult, LoopFactRecord]:
        return await self._store.run(lambda: self._sync_commit_user_input(commit=commit, fact=fact))

    def _sync_commit_user_input(
        self,
        *,
        commit: JournalCommit,
        fact: LoopFactRecord,
    ) -> tuple[CommitResult, LoopFactRecord]:
        if commit.question is None or commit.user_input_receipt is None:
            raise JournalError("commit_user_input requires a question and its receipt")
        receipt = commit.user_input_receipt
        if receipt.status is not QuestionStatus.ANSWERED:
            raise JournalError("commit_user_input requires an answered question receipt")
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            replay_row = connection.execute(
                """SELECT command_digest, receipt_json
                   FROM user_input_command_receipts WHERE command_id = ?""",
                (receipt.command_id,),
            ).fetchone()
            if replay_row is not None:
                previous = UserInputCommandReceipt.from_dict(_object(replay_row["receipt_json"]))
                if (
                    previous.command_digest != replay_row["command_digest"]
                    or previous.command_digest != receipt.command_digest
                    or previous.run_id != receipt.run_id
                    or previous.question_id != receipt.question_id
                ):
                    raise JournalError("user-input command was reused with different content")
                state_row = connection.execute(
                    "SELECT state_version, last_durable_sequence FROM runs WHERE run_id = ?",
                    (commit.run_id,),
                ).fetchone()
                fact_row = connection.execute(
                    "SELECT fact_json FROM loop_facts WHERE run_id = ? AND fact_id = ?",
                    (fact.run_id, fact.fact_id),
                ).fetchone()
                if state_row is None or fact_row is None:
                    raise JournalError("replayed user-input command has no committed result")
                stored = CommitResult(
                    run_id=commit.run_id,
                    state_version=int(state_row["state_version"]),
                    last_durable_sequence=int(state_row["last_durable_sequence"]),
                    events_accepted=0,
                )
                stored_fact = LoopFactRecord.from_dict(_object(fact_row["fact_json"]))
                connection.rollback()
                return stored, stored_fact
            accepted = self._accept_fact_in_transaction(fact)
            last_sequence = self._commit_in_transaction(commit)
            connection.commit()
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise
        return (
            CommitResult(
                run_id=commit.run_id,
                state_version=commit.new_state.state_version,
                last_durable_sequence=last_sequence,
                events_accepted=len(commit.events),
            ),
            accepted,
        )

    async def reserve(
        self,
        command: CreateRunCommand,
        *,
        run_id: str,
    ) -> AdmissionReservation:
        return await self._store.run(lambda: self._sync_reserve(command, run_id=run_id))

    def _sync_reserve(
        self,
        command: CreateRunCommand,
        *,
        run_id: str,
    ) -> AdmissionReservation:
        actor = command.actor
        session_id = actor.require_session_id()
        request_scope = (actor.tenant_id, actor.principal_id, session_id)
        slot_scope = (actor.tenant_id, actor.owner_ref, session_id)
        fingerprint = admission_request_fingerprint(command.request, actor)
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            deletion = connection.execute(
                """SELECT 1 FROM session_deletions
                   WHERE tenant_id = ? AND principal_id = ? AND session_id = ?""",
                slot_scope,
            ).fetchone()
            if deletion is not None:
                raise SessionBusy(f"session {session_id!r} is being deleted")
            existing = connection.execute(
                """SELECT request_digest, run_id FROM run_admissions
                   WHERE tenant_id = ? AND principal_id = ?
                     AND session_id = ? AND request_id = ?""",
                (*request_scope, command.command_id),
            ).fetchone()
            if existing is not None:
                if existing["request_digest"] != fingerprint:
                    raise IdempotencyConflict(
                        "same client_request_id was used with a different request"
                    )
                existing_run_id = existing["run_id"]
                existing_state = connection.execute(
                    "SELECT status FROM runs WHERE run_id = ?", (existing_run_id,)
                ).fetchone()
                admission_state = connection.execute(
                    "SELECT phase FROM session_admissions_v2 WHERE run_id = ?",
                    (existing_run_id,),
                ).fetchone()
                if existing_state is None and admission_state is None:
                    raise AdmissionUnavailable(
                        "legacy admission has no frozen history and cannot be replayed safely"
                    )
                if (
                    admission_state is not None
                    and admission_state["phase"] == AdmissionPhase.ADMISSION_FAILED.value
                ):
                    connection.commit()
                    return AdmissionReservation(run_id=existing_run_id, created=False)
                if (
                    existing_state is None
                    or existing_state["status"] not in _TERMINAL_STATUS_VALUES
                ):
                    slot = connection.execute(
                        """SELECT active_run_id FROM session_slots
                           WHERE tenant_id = ? AND principal_id = ? AND session_id = ?""",
                        slot_scope,
                    ).fetchone()
                    if slot is not None and slot["active_run_id"] != existing_run_id:
                        other_state = connection.execute(
                            "SELECT status FROM runs WHERE run_id = ?",
                            (slot["active_run_id"],),
                        ).fetchone()
                        other_status = None if other_state is None else other_state["status"]
                        if other_status not in _TERMINAL_STATUS_VALUES:
                            raise SessionBusy(f"session {session_id!r} already has an active run")
                        connection.execute(
                            """DELETE FROM session_slots
                               WHERE tenant_id = ? AND principal_id = ? AND session_id = ?""",
                            slot_scope,
                        )
                        slot = None
                    if slot is None:
                        connection.execute(
                            """INSERT INTO session_slots(
                                   tenant_id, principal_id, session_id, active_run_id
                               ) VALUES (?, ?, ?, ?)""",
                            (*slot_scope, existing_run_id),
                        )
                connection.commit()
                return AdmissionReservation(run_id=existing_run_id, created=False)

            slot = connection.execute(
                """SELECT active_run_id FROM session_slots
                   WHERE tenant_id = ? AND principal_id = ? AND session_id = ?""",
                slot_scope,
            ).fetchone()
            if slot is not None:
                active_run_id = slot["active_run_id"]
                state_row = connection.execute(
                    "SELECT status FROM runs WHERE run_id = ?", (active_run_id,)
                ).fetchone()
                status = None if state_row is None else state_row["status"]
                if status not in _TERMINAL_STATUS_VALUES:
                    raise SessionBusy(f"session {session_id!r} already has an active run")
                connection.execute(
                    """DELETE FROM session_slots
                       WHERE tenant_id = ? AND principal_id = ? AND session_id = ?""",
                    slot_scope,
                )

            connection.execute(
                """INSERT INTO run_owners(
                       run_id, tenant_id, principal_id, session_id, principal_kind,
                       authorization_subject_ref, delegation_ref
                   ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    run_id,
                    actor.tenant_id,
                    actor.principal_id,
                    session_id,
                    actor.principal_kind,
                    actor.authorization_subject_ref,
                    actor.delegation_ref,
                ),
            )
            connection.execute(
                """INSERT INTO run_admissions(
                       tenant_id, principal_id, session_id, request_id, request_digest, run_id,
                       request_json
                   ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    *request_scope,
                    command.command_id,
                    fingerprint,
                    run_id,
                    json.dumps(command.request.to_dict(), separators=(",", ":")),
                ),
            )
            connection.execute(
                "INSERT INTO session_admissions_v2(run_id, phase) VALUES (?, 'reserved')",
                (run_id,),
            )
            connection.execute(
                """INSERT INTO session_slots(tenant_id, principal_id, session_id, active_run_id)
                   VALUES (?, ?, ?, ?)""",
                (*slot_scope, run_id),
            )
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        return AdmissionReservation(run_id=run_id, created=True)

    async def begin_session_delete(self, actor: CommandActor) -> None:
        return await self._store.run(lambda: self._sync_begin_session_delete(actor))

    def _sync_begin_session_delete(self, actor: CommandActor) -> None:
        session_id = actor.require_session_id()
        scope = (actor.tenant_id, actor.owner_ref, session_id)
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            slot = connection.execute(
                """SELECT active_run_id FROM session_slots
                   WHERE tenant_id = ? AND principal_id = ? AND session_id = ?""",
                scope,
            ).fetchone()
            if slot is not None:
                state = connection.execute(
                    "SELECT status FROM runs WHERE run_id = ?", (slot["active_run_id"],)
                ).fetchone()
                if state is None or state["status"] not in _TERMINAL_STATUS_VALUES:
                    raise SessionBusy(f"session {session_id!r} already has an active run")
                connection.execute(
                    """DELETE FROM session_slots
                       WHERE tenant_id = ? AND principal_id = ? AND session_id = ?""",
                    scope,
                )
            connection.execute(
                """INSERT INTO session_deletions(tenant_id, principal_id, session_id)
                   VALUES (?, ?, ?)""",
                scope,
            )
            connection.commit()
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise

    async def end_session_delete(self, actor: CommandActor) -> None:
        return await self._store.run(lambda: self._sync_end_session_delete(actor))

    def _sync_end_session_delete(self, actor: CommandActor) -> None:
        self._connection.execute(
            """DELETE FROM session_deletions
               WHERE tenant_id = ? AND principal_id = ? AND session_id = ?""",
            (actor.tenant_id, actor.owner_ref, actor.require_session_id()),
        )

    async def get_admission(self, run_id: str) -> AdmissionState | None:
        return self._sync_get_admission(run_id)

    def _sync_get_admission(
        self,
        run_id: str,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> AdmissionState | None:
        connection = connection or self._read_connection
        row = connection.execute(
            """SELECT phase, history_version, history_refs_json, failure_code
               FROM session_admissions_v2 WHERE run_id = ?""",
            (run_id,),
        ).fetchone()
        if row is None:
            return None
        refs_json = row["history_refs_json"]
        refs = () if refs_json is None else tuple(json.loads(refs_json))
        version = row["history_version"]
        return AdmissionState(
            run_id=run_id,
            phase=AdmissionPhase(row["phase"]),
            history_version=None if version is None else int(version),
            history_refs=refs,
            failure_code=row["failure_code"],
        )

    async def freeze_history(
        self,
        run_id: str,
        *,
        history_version: int,
        history_refs: tuple[str, ...],
    ) -> AdmissionState:
        return await self._store.run(
            partial(
                self._sync_freeze_history,
                run_id,
                history_version=history_version,
                history_refs=history_refs,
            )
        )

    def _sync_freeze_history(
        self,
        run_id: str,
        *,
        history_version: int,
        history_refs: tuple[str, ...],
    ) -> AdmissionState:
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            row = connection.execute(
                """SELECT phase, history_version, history_refs_json, failure_code
                   FROM session_admissions_v2 WHERE run_id = ?""",
                (run_id,),
            ).fetchone()
            if row is None:
                raise AdmissionUnavailable(f"admission {run_id!r} has no v2 history record")
            refs_json = row["history_refs_json"]
            if row["history_version"] is not None:
                stored_refs = tuple(json.loads(refs_json))
                if (int(row["history_version"]), stored_refs) != (history_version, history_refs):
                    raise IdempotencyConflict("admission history snapshot cannot be changed")
            else:
                if AdmissionPhase(row["phase"]) is not AdmissionPhase.RESERVED:
                    raise IdempotencyConflict("admission history must freeze before user recording")
                connection.execute(
                    """UPDATE session_admissions_v2
                       SET history_version = ?, history_refs_json = ? WHERE run_id = ?""",
                    (history_version, json.dumps(history_refs, separators=(",", ":")), run_id),
                )
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        state = self._sync_get_admission(run_id, connection=self._connection)
        if state is None:
            raise AdmissionUnavailable(f"admission {run_id!r} disappeared after history freeze")
        return state

    async def mark_user_recorded(self, run_id: str) -> None:
        return await self._store.run(lambda: self._sync_mark_user_recorded(run_id))

    def _sync_mark_user_recorded(self, run_id: str) -> None:
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            row = connection.execute(
                "SELECT phase, history_version FROM session_admissions_v2 WHERE run_id = ?",
                (run_id,),
            ).fetchone()
            if row is None:
                raise AdmissionUnavailable(f"admission {run_id!r} has no v2 state")
            phase = AdmissionPhase(row["phase"])
            if phase in {AdmissionPhase.USER_RECORDED, AdmissionPhase.RUN_CREATED}:
                connection.commit()
                return
            if phase is not AdmissionPhase.RESERVED or row["history_version"] is None:
                raise IdempotencyConflict("user entry requires a frozen admission history")
            connection.execute(
                "UPDATE session_admissions_v2 SET phase = 'user_recorded' WHERE run_id = ?",
                (run_id,),
            )
            connection.commit()
        except BaseException:
            connection.rollback()
            raise

    async def mark_admission_failed(self, run_id: str, *, failure_code: str) -> None:
        return await self._store.run(
            lambda: self._sync_mark_admission_failed(run_id, failure_code=failure_code)
        )

    def _sync_mark_admission_failed(self, run_id: str, *, failure_code: str) -> None:
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            row = connection.execute(
                "SELECT phase FROM session_admissions_v2 WHERE run_id = ?", (run_id,)
            ).fetchone()
            if row is None:
                owner = connection.execute(
                    "SELECT 1 FROM run_owners WHERE run_id = ?", (run_id,)
                ).fetchone()
                if owner is None:
                    raise AdmissionUnavailable(f"admission {run_id!r} has no owner record")
                connection.execute(
                    """INSERT INTO session_admissions_v2(run_id, phase, failure_code)
                       VALUES (?, 'admission_failed', ?)""",
                    (run_id, failure_code),
                )
                connection.execute("DELETE FROM session_slots WHERE active_run_id = ?", (run_id,))
            elif AdmissionPhase(row["phase"]) is not AdmissionPhase.RUN_CREATED:
                connection.execute(
                    """UPDATE session_admissions_v2
                       SET phase = 'admission_failed', failure_code = ? WHERE run_id = ?""",
                    (failure_code, run_id),
                )
                connection.execute("DELETE FROM session_slots WHERE active_run_id = ?", (run_id,))
            connection.commit()
        except BaseException:
            connection.rollback()
            raise

    async def complete(
        self,
        actor: CommandActor,
        *,
        run_id: str,
        terminal: bool,
        run_missing: bool,
    ) -> None:
        return await self._store.run(
            partial(
                self._sync_complete,
                actor,
                run_id=run_id,
                terminal=terminal,
                run_missing=run_missing,
            )
        )

    def _sync_complete(
        self,
        actor: CommandActor,
        *,
        run_id: str,
        terminal: bool,
        run_missing: bool,
    ) -> None:
        if run_missing:
            return
        session_id = actor.require_session_id()
        connection = self._connection
        row = connection.execute(
            "SELECT phase FROM session_admissions_v2 WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        if row is None:
            return
        slot = connection.execute(
            """SELECT active_run_id FROM session_slots
               WHERE tenant_id = ? AND principal_id = ? AND session_id = ?""",
            (actor.tenant_id, actor.owner_ref, session_id),
        ).fetchone()
        slot_held = slot is not None and slot["active_run_id"] == run_id
        if row["phase"] in {"run_created", "admission_failed"} and not (terminal and slot_held):
            # Already settled: completing again must not open a write transaction.
            return
        connection.execute("BEGIN IMMEDIATE")
        try:
            connection.execute(
                """UPDATE session_admissions_v2 SET phase = 'run_created'
                   WHERE run_id = ? AND phase != 'admission_failed'""",
                (run_id,),
            )
            if terminal:
                connection.execute(
                    """DELETE FROM session_slots
                       WHERE tenant_id = ? AND principal_id = ? AND session_id = ?
                         AND active_run_id = ?""",
                    (actor.tenant_id, actor.owner_ref, session_id, run_id),
                )
            connection.commit()
        except BaseException:
            connection.rollback()
            raise

    async def owner_for_run(self, run_id: str) -> CommandActor | None:
        return self._sync_owner_for_run(run_id)

    def _sync_owner_for_run(
        self,
        run_id: str,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> CommandActor | None:
        connection = connection or self._read_connection
        row = connection.execute(
            """SELECT tenant_id, principal_id, session_id, principal_kind,
                      authorization_subject_ref, delegation_ref
               FROM run_owners WHERE run_id = ?""",
            (run_id,),
        ).fetchone()
        if row is None:
            return None
        return CommandActor(
            tenant_id=row["tenant_id"],
            principal_id=row["principal_id"],
            session_id=row["session_id"],
            principal_kind=row["principal_kind"],
            authorization_subject_ref=row["authorization_subject_ref"],
            delegation_ref=row["delegation_ref"],
        )

    async def owners_for_runs(self, run_ids: tuple[str, ...]) -> Mapping[str, CommandActor]:
        """Batch owner lookup for status reconciliation (one indexed query)."""

        if not run_ids:
            return {}
        placeholders = ",".join("?" for _ in run_ids)
        rows = self._read_connection.execute(
            f"""SELECT run_id, tenant_id, principal_id, session_id, principal_kind,
                       authorization_subject_ref, delegation_ref
                FROM run_owners WHERE run_id IN ({placeholders})""",
            run_ids,
        ).fetchall()
        return {
            row["run_id"]: CommandActor(
                tenant_id=row["tenant_id"],
                principal_id=row["principal_id"],
                session_id=row["session_id"],
                principal_kind=row["principal_kind"],
                authorization_subject_ref=row["authorization_subject_ref"],
                delegation_ref=row["delegation_ref"],
            )
            for row in rows
        }

    async def unfinished_run_owners_for_owner(
        self,
        *,
        tenant_id: str,
        owner_ref: str,
    ) -> Mapping[str, CommandActor]:
        """Owner/tenant-scoped unfinished Runs joined to their admission owners."""

        placeholders = ", ".join("?" for _ in _TERMINAL_STATUS_VALUES)
        rows = self._read_connection.execute(
            f"""SELECT o.run_id, o.tenant_id, o.principal_id, o.session_id, o.principal_kind,
                       o.authorization_subject_ref, o.delegation_ref
                FROM run_owners AS o
                JOIN runs AS r ON r.run_id = o.run_id
                WHERE o.tenant_id = ?
                  AND COALESCE(o.authorization_subject_ref, o.principal_id) = ?
                  AND r.status NOT IN ({placeholders})
                ORDER BY r.run_id""",
            (tenant_id, owner_ref, *_TERMINAL_STATUS_VALUES),
        ).fetchall()
        return {
            str(row["run_id"]): CommandActor(
                tenant_id=row["tenant_id"],
                principal_id=row["principal_id"],
                session_id=row["session_id"],
                principal_kind=row["principal_kind"],
                authorization_subject_ref=row["authorization_subject_ref"],
                delegation_ref=row["delegation_ref"],
            )
            for row in rows
        }

    async def load_runs(self, run_ids: tuple[str, ...]) -> Mapping[str, RunState]:
        """Batch Run state load for status reconciliation (one indexed query)."""

        if not run_ids:
            return {}
        placeholders = ",".join("?" for _ in run_ids)
        rows = self._read_connection.execute(
            f"SELECT run_id, state_json FROM runs WHERE run_id IN ({placeholders})",
            run_ids,
        ).fetchall()
        return {row["run_id"]: RunState.from_dict(_object(row["state_json"])) for row in rows}

    async def client_request_id_for_run(self, run_id: str) -> str | None:
        return self._sync_client_request_id_for_run(run_id)

    def _sync_client_request_id_for_run(self, run_id: str) -> str | None:
        row = self._read_connection.execute(
            "SELECT request_id FROM run_admissions WHERE run_id = ?", (run_id,)
        ).fetchone()
        return None if row is None else str(row["request_id"])

    async def client_request_ids_for_runs(self, run_ids: tuple[str, ...]) -> Mapping[str, str]:
        ids = tuple(dict.fromkeys(run_ids))
        if not ids:
            return {}
        placeholders = ",".join("?" for _ in ids)
        rows = self._read_connection.execute(
            f"SELECT run_id, request_id FROM run_admissions WHERE run_id IN ({placeholders})",
            ids,
        ).fetchall()
        return {str(row["run_id"]): str(row["request_id"]) for row in rows}

    async def request_for_run(self, run_id: str) -> RunRequest | None:
        return self._sync_request_for_run(run_id)

    def _sync_request_for_run(self, run_id: str) -> RunRequest | None:
        row = self._read_connection.execute(
            "SELECT request_json FROM run_admissions WHERE run_id = ?", (run_id,)
        ).fetchone()
        if row is None or row["request_json"] is None:
            return None
        return RunRequest.from_dict(_object(row["request_json"]))

    async def verify_request(
        self,
        run_id: str,
        request: RunRequest,
        actor: CommandActor,
    ) -> None:
        return self._sync_verify_request(run_id, request, actor)

    def _sync_verify_request(
        self,
        run_id: str,
        request: RunRequest,
        actor: CommandActor,
    ) -> None:
        row = self._read_connection.execute(
            "SELECT request_digest FROM run_admissions WHERE run_id = ?", (run_id,)
        ).fetchone()
        owner = self._sync_owner_for_run(run_id)
        if (
            row is None
            or owner is None
            or not owner.same_execution_identity(actor)
            or row["request_digest"] != admission_request_fingerprint(request, actor)
        ):
            raise IdempotencyConflict("resume request does not match the admitted Run request")

    async def list_run_ids(self, actor: CommandActor) -> tuple[str, ...]:
        return self._sync_list_run_ids(actor)

    def _sync_list_run_ids(self, actor: CommandActor) -> tuple[str, ...]:
        session_id = actor.require_session_id()
        rows = self._read_connection.execute(
            """SELECT admissions.run_id FROM run_admissions AS admissions
               JOIN run_owners AS owners ON owners.run_id = admissions.run_id
               WHERE owners.tenant_id = ?
                 AND COALESCE(owners.authorization_subject_ref, owners.principal_id) = ?
                 AND owners.session_id = ?
               ORDER BY admissions.rowid""",
            (actor.tenant_id, actor.owner_ref, session_id),
        ).fetchall()
        return tuple(dict.fromkeys(row["run_id"] for row in rows))

    async def session_repair_snapshot(
        self, actor: CommandActor
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """Return (runs_needing_admission_repair, terminal_run_ids) in one read query."""
        return self._sync_session_repair_snapshot(actor)

    def _sync_session_repair_snapshot(
        self, actor: CommandActor
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        session_id = actor.require_session_id()
        rows = self._read_connection.execute(
            """SELECT admissions.run_id,
                      sa.phase AS phase,
                      sa.failure_code AS failure_code,
                      runs.status AS run_status,
                      slot.active_run_id AS active_run_id
               FROM run_admissions AS admissions
               JOIN run_owners AS owners ON owners.run_id = admissions.run_id
               LEFT JOIN session_admissions_v2 AS sa ON sa.run_id = admissions.run_id
               LEFT JOIN runs AS runs ON runs.run_id = admissions.run_id
               LEFT JOIN session_slots AS slot
                 ON slot.tenant_id = owners.tenant_id
                AND slot.principal_id = COALESCE(
                    owners.authorization_subject_ref, owners.principal_id
                )
                AND slot.session_id = owners.session_id
               WHERE owners.tenant_id = ?
                 AND COALESCE(owners.authorization_subject_ref, owners.principal_id) = ?
                 AND owners.session_id = ?
               ORDER BY admissions.rowid""",
            (actor.tenant_id, actor.owner_ref, session_id),
        ).fetchall()
        terminal_statuses = set(_TERMINAL_STATUS_VALUES)
        needs_admission: list[str] = []
        terminal: list[str] = []
        seen: set[str] = set()
        for row in rows:
            run_id = str(row["run_id"])
            if run_id in seen:
                continue
            seen.add(run_id)
            phase = None if row["phase"] is None else str(row["phase"])
            failure_code = row["failure_code"]
            status = None if row["run_status"] is None else str(row["run_status"])
            slot_held = row["active_run_id"] is not None and str(row["active_run_id"]) == run_id
            is_terminal = status in terminal_statuses
            if is_terminal:
                terminal.append(run_id)
            if phase is None:
                continue
            if (
                phase in {AdmissionPhase.RESERVED.value, AdmissionPhase.USER_RECORDED.value}
                or (phase == AdmissionPhase.ADMISSION_FAILED.value and failure_code is None)
                or (
                    phase == AdmissionPhase.RUN_CREATED.value
                    and (status is None or (is_terminal and slot_held))
                )
            ):
                needs_admission.append(run_id)
        return tuple(needs_admission), tuple(terminal)

    # -- Host supervision surface (CONTRACTS 搂8.8) -------------------------

    async def list_unfinished_runs(self) -> tuple[RunState, ...]:
        return self._sync_list_unfinished_runs()

    def _sync_list_unfinished_runs(self) -> tuple[RunState, ...]:
        rows = self._read_connection.execute(
            "SELECT state_json FROM runs WHERE status NOT IN (?, ?, ?, ?) ORDER BY run_id",
            (
                RunStatus.SUCCEEDED.value,
                RunStatus.FAILED.value,
                RunStatus.CANCELLED.value,
                RunStatus.TIMED_OUT.value,
            ),
        ).fetchall()
        return tuple(RunState.from_dict(_object(row["state_json"])) for row in rows)

    async def list_unfinished_admissions(self) -> tuple[AdmissionState, ...]:
        return self._sync_list_unfinished_admissions()

    def _sync_list_unfinished_admissions(self) -> tuple[AdmissionState, ...]:
        rows = self._read_connection.execute(
            """SELECT run_id, phase, history_version, history_refs_json, failure_code
               FROM session_admissions_v2 WHERE phase IN (?, ?) ORDER BY run_id""",
            (
                AdmissionPhase.RESERVED.value,
                AdmissionPhase.USER_RECORDED.value,
            ),
        ).fetchall()
        admissions: list[AdmissionState] = []
        for row in rows:
            refs_json = row["history_refs_json"]
            version = row["history_version"]
            admissions.append(
                AdmissionState(
                    run_id=row["run_id"],
                    phase=AdmissionPhase(row["phase"]),
                    history_version=None if version is None else int(version),
                    history_refs=() if refs_json is None else tuple(json.loads(refs_json)),
                    failure_code=row["failure_code"],
                )
            )
        return tuple(admissions)

    async def count_steps(self, run_id: str) -> int:
        return self._sync_count_steps(run_id)

    def _sync_count_steps(self, run_id: str) -> int:
        row = self._read_connection.execute(
            "SELECT COUNT(*) AS total FROM steps WHERE run_id = ?", (run_id,)
        ).fetchone()
        return 0 if row is None else int(row["total"])

    async def load_recovery_attempt(self, run_id: str) -> RecoveryAttempt | None:
        return self._sync_load_recovery_attempt(run_id)

    def _sync_load_recovery_attempt(self, run_id: str) -> RecoveryAttempt | None:
        row = self._read_connection.execute(
            """SELECT attempts, max_attempts, policy_version, progress_digest,
                      last_error_code, updated_at, schema_version
               FROM recovery_attempts WHERE run_id = ?""",
            (run_id,),
        ).fetchone()
        if row is None:
            return None
        return RecoveryAttempt(
            run_id=run_id,
            attempts=int(row["attempts"]),
            max_attempts=int(row["max_attempts"]),
            policy_version=row["policy_version"],
            progress_digest=row["progress_digest"],
            last_error_code=row["last_error_code"],
            updated_at=row["updated_at"],
            schema_version=int(row["schema_version"]),
        )

    async def save_recovery_attempt(self, attempt: RecoveryAttempt) -> RecoveryAttempt:
        return await self._store.run(lambda: self._sync_save_recovery_attempt(attempt))

    def _sync_save_recovery_attempt(self, attempt: RecoveryAttempt) -> RecoveryAttempt:
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            connection.execute(
                """INSERT INTO recovery_attempts
                       (run_id, attempts, max_attempts, policy_version, progress_digest,
                        last_error_code, updated_at, schema_version)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(run_id) DO UPDATE SET
                       attempts = excluded.attempts,
                       max_attempts = excluded.max_attempts,
                       policy_version = excluded.policy_version,
                       progress_digest = excluded.progress_digest,
                       last_error_code = excluded.last_error_code,
                       updated_at = excluded.updated_at,
                       schema_version = excluded.schema_version""",
                (
                    attempt.run_id,
                    attempt.attempts,
                    attempt.max_attempts,
                    attempt.policy_version,
                    attempt.progress_digest,
                    attempt.last_error_code,
                    attempt.updated_at,
                    attempt.schema_version,
                ),
            )
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        return attempt

    async def claim_journal_lease(
        self,
        owner_id: str,
        *,
        now: float,
        expires_at: float,
    ) -> JournalLease | None:
        return await self._store.run(
            lambda: self._sync_claim_journal_lease(owner_id, now=now, expires_at=expires_at)
        )

    def _sync_claim_journal_lease(
        self,
        owner_id: str,
        *,
        now: float,
        expires_at: float,
    ) -> JournalLease | None:
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            row = connection.execute(
                """SELECT owner_id, claimed_at, expires_at, version
                   FROM journal_leases WHERE name = ?""",
                (_JOURNAL_LEASE_NAME,),
            ).fetchone()
            if row is not None and row["owner_id"] != owner_id and float(row["expires_at"]) > now:
                connection.rollback()
                return None
            version = 1 if row is None else int(row["version"]) + 1
            claimed_at = (
                float(row["claimed_at"]) if row is not None and row["owner_id"] == owner_id else now
            )
            connection.execute(
                """INSERT INTO journal_leases (name, owner_id, claimed_at, expires_at, version)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(name) DO UPDATE SET
                       owner_id = excluded.owner_id,
                       claimed_at = excluded.claimed_at,
                       expires_at = excluded.expires_at,
                       version = excluded.version""",
                (_JOURNAL_LEASE_NAME, owner_id, claimed_at, expires_at, version),
            )
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        return JournalLease(
            name=_JOURNAL_LEASE_NAME,
            owner_id=owner_id,
            claimed_at=claimed_at,
            expires_at=expires_at,
            version=version,
        )

    async def renew_journal_lease(
        self,
        lease: JournalLease,
        *,
        now: float,
        expires_at: float,
    ) -> JournalLease | None:
        return await self._store.run(
            lambda: self._sync_renew_journal_lease(lease, now=now, expires_at=expires_at)
        )

    def _sync_renew_journal_lease(
        self,
        lease: JournalLease,
        *,
        now: float,
        expires_at: float,
    ) -> JournalLease | None:
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            row = connection.execute(
                "SELECT owner_id, version FROM journal_leases WHERE name = ?",
                (lease.name,),
            ).fetchone()
            if (
                row is None
                or row["owner_id"] != lease.owner_id
                or int(row["version"]) != lease.version
            ):
                connection.rollback()
                return None
            version = lease.version + 1
            connection.execute(
                "UPDATE journal_leases SET expires_at = ?, version = ? WHERE name = ?",
                (expires_at, version, lease.name),
            )
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        return JournalLease(
            name=lease.name,
            owner_id=lease.owner_id,
            claimed_at=lease.claimed_at,
            expires_at=expires_at,
            version=version,
        )

    async def release_journal_lease(self, lease: JournalLease) -> None:
        return await self._store.run(lambda: self._sync_release_journal_lease(lease))

    def _sync_release_journal_lease(self, lease: JournalLease) -> None:
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            connection.execute(
                "DELETE FROM journal_leases WHERE name = ? AND owner_id = ? AND version = ?",
                (lease.name, lease.owner_id, lease.version),
            )
            connection.commit()
        except BaseException:
            connection.rollback()
            raise


__all__ = ["SQLiteRunJournal"]
