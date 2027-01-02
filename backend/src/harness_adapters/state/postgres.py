"""PostgreSQL transactional implementation of RunJournalPort and RunAdmissionPort.

Uses the ``harness_journal`` logical schema with ``HarnessPostgresPool``,
per-row ``FOR UPDATE`` locks, ``FOR UPDATE SKIP LOCKED`` task dispatch, and
``ON CONFLICT`` idempotent receipts so distinct Runs execute concurrently.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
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
from harness_core.contracts.approval import ApprovalCommandReceipt, ApprovalRequest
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
from harness_core.state.checkpoint import RunCheckpoint
from harness_core.state.commit import (
    project_tool_result_for_journal,
    validate_journal_commit,
)

from .approvals import (
    decode_approval,
    decode_approval_receipt,
    encode_approval,
    encode_approval_receipt,
    validate_approval_replay,
    validate_approval_update,
)
from .checkpoint_codec import decode_checkpoint, encode_checkpoint
from .inspector_reads import InspectorOwner, InspectorRunRow, InspectorRunSlice
from .postgres_pool import HarnessPostgresPool, ensure_schema_baseline, run_with_pg_retry
from .postgres_schema import (
    HARNESS_JOURNAL_BASELINE_STATEMENTS,
    HARNESS_JOURNAL_SCHEMA,
    HARNESS_JOURNAL_SCHEMA_VERSION,
)

_S = HARNESS_JOURNAL_SCHEMA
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


def _artifact_from_row(row: Mapping[str, Any]) -> StoredToolResultArtifact:
    return StoredToolResultArtifact(
        artifact_ref=str(row["artifact_ref"]),
        run_id=str(row["run_id"]),
        invocation_id=str(row["invocation_id"]),
        tenant_id=str(row["tenant_id"]),
        principal_id=str(row["principal_id"]),
        capture_reason=str(row["capture_reason"]),
        media_type=str(row["media_type"]),
        byte_size=int(row["byte_size"]),
        sha256=str(row["sha256"]),
        preview=str(row["preview"]),
        content=str(row["content"]),
        created_at=str(row["created_at"]),
    )


def _application_event_from_row(row: Mapping[str, Any]) -> ApplicationEvent:
    return ApplicationEvent(
        event_id=str(row["event_id"]),
        event_type=str(row["event_type"]),
        source=str(row["source"]),
        subject_id=str(row["subject_id"]),
        occurred_at=str(row["occurred_at"]),
        tenant_id=str(row["tenant_id"]),
        principal_id=str(row["principal_id"]),
        sequence=int(row["sequence"]),
        payload=_object(str(row["payload_json"])),
        session_id=None if row["session_id"] is None else str(row["session_id"]),
    )


def _actor_from_row(row: Mapping[str, Any]) -> CommandActor:
    principal_kind = str(row["principal_kind"])
    subject = (
        None if row["authorization_subject_ref"] is None else str(row["authorization_subject_ref"])
    )
    return CommandActor(
        tenant_id=str(row["tenant_id"]),
        principal_id=str(row["principal_id"]),
        session_id=str(row["session_id"]),
        principal_kind=principal_kind,  # type: ignore[arg-type]
        authorization_subject_ref=subject,
        delegation_ref=None if row["delegation_ref"] is None else str(row["delegation_ref"]),
    )


def _task_query_from_row(row: Mapping[str, Any]) -> TaskQueryRecord:
    authority = TaskQueryAuthority(**_object(str(row["authority_json"])))
    request = TaskQueryRequest.from_dict(_object(str(row["request_json"])))
    receipt = TaskQueryReceipt.from_dict(_object(str(row["receipt_json"])))
    return TaskQueryRecord(authority=authority, request=request, receipt=receipt)


def _store_approval_pg(conn: Any, approval: ApprovalRequest) -> None:
    conn.execute(
        f"""INSERT INTO {_S}.approvals(approval_id, run_id, approval_json)
            VALUES (%s, %s, %s)
            ON CONFLICT (approval_id) DO UPDATE SET approval_json = EXCLUDED.approval_json""",
        (approval.approval_id, approval.run_id, encode_approval(approval)),
    )


class PostgresRunJournal(TaskQueryQueuePort):
    """Concurrent PostgreSQL Journal sharing the Harness connection pool."""

    def __init__(self, pool: HarnessPostgresPool) -> None:
        self._pool = pool
        with self._pool.transaction() as conn:
            ensure_schema_baseline(
                conn,
                schema_name=_S,
                version=HARNESS_JOURNAL_SCHEMA_VERSION,
                statements=HARNESS_JOURNAL_BASELINE_STATEMENTS,
            )
            conn.execute(f"DELETE FROM {_S}.session_deletions")

    def close(self) -> None:
        # Pool lifetime is owned by the application lifespan.
        return None

    async def _run[T](self, fn: Callable[..., T], /, *args: Any, **kwargs: Any) -> T:
        return await asyncio.to_thread(lambda: run_with_pg_retry(lambda: fn(*args, **kwargs)))

    # -- TaskQueryQueuePort -------------------------------------------------

    async def accept(
        self,
        record: TaskQueryRecord,
        *,
        queue_capacity: int = 100,
    ) -> TaskQueryRecord:
        return await self._run(self._accept_sync, record, queue_capacity=queue_capacity)

    def _accept_sync(
        self,
        record: TaskQueryRecord,
        *,
        queue_capacity: int = 100,
    ) -> TaskQueryRecord:
        tenant_id, producer_id, subject_ref, submission_key = record.scope_key
        if (
            isinstance(queue_capacity, bool)
            or not isinstance(queue_capacity, int)
            or queue_capacity < 0
        ):
            raise ContractValidationError("queue_capacity must be a non-negative integer")
        with self._pool.transaction() as conn:
            # Serialize admission capacity checks across concurrent workers.
            conn.execute("SELECT pg_advisory_xact_lock(hashtext('harness_task_query_accept'))")
            existing_row = conn.execute(
                f"""SELECT * FROM {_S}.task_queries
                    WHERE tenant_id = %s AND producer_id = %s
                      AND authorization_subject_ref = %s AND submission_key = %s
                    FOR UPDATE""",
                (tenant_id, producer_id, subject_ref or "", submission_key),
            ).fetchone()
            if existing_row is not None:
                existing = _task_query_from_row(existing_row)
                if existing.receipt.request_digest != record.receipt.request_digest:
                    raise TaskQueryConflictError(
                        "submission key was already used for different content"
                    )
                return existing

            query_id = record.receipt.query_id
            existing_id = conn.execute(
                f"SELECT 1 FROM {_S}.task_queries WHERE query_id = %s",
                (query_id,),
            ).fetchone()
            if existing_id is not None:
                raise TaskQueryConflictError("query_id is already assigned")

            pending_row = conn.execute(
                f"""SELECT COUNT(*) AS count FROM {_S}.task_queries
                    WHERE status IN (%s, %s, %s)""",
                (
                    TaskQueryStatus.ACCEPTED.value,
                    TaskQueryStatus.WAITING_DEPENDENCY.value,
                    TaskQueryStatus.READY.value,
                ),
            ).fetchone()
            if int(pending_row["count"]) >= queue_capacity:
                raise TaskQueryQueueFullError("Task Query queue is full")

            conn.execute(
                f"""INSERT INTO {_S}.task_queries(
                        query_id, tenant_id, producer_id, authorization_subject_ref,
                        submission_key, request_digest, status, priority, mutex_key,
                        authority_json, request_json, receipt_json
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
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
            return record

    async def get_by_submission(self, scope_key: TaskQueryKey) -> TaskQueryRecord | None:
        return await self._run(self._get_by_submission_sync, scope_key)

    def _get_by_submission_sync(self, scope_key: TaskQueryKey) -> TaskQueryRecord | None:
        tenant_id, producer_id, subject_ref, submission_key = scope_key
        with self._pool.transaction() as conn:
            row = conn.execute(
                f"""SELECT * FROM {_S}.task_queries
                    WHERE tenant_id = %s AND producer_id = %s
                      AND authorization_subject_ref = %s AND submission_key = %s""",
                (tenant_id, producer_id, subject_ref or "", submission_key),
            ).fetchone()
            return None if row is None else _task_query_from_row(row)

    async def get_by_id(self, query_id: str) -> TaskQueryRecord | None:
        return await self._run(self._get_by_id_sync, query_id)

    def _get_by_id_sync(self, query_id: str) -> TaskQueryRecord | None:
        with self._pool.transaction() as conn:
            row = conn.execute(
                f"SELECT * FROM {_S}.task_queries WHERE query_id = %s",
                (query_id,),
            ).fetchone()
            return None if row is None else _task_query_from_row(row)

    async def list_dispatch_candidates(self) -> tuple[TaskQueryRecord, ...]:
        return await self._run(self._list_dispatch_candidates_sync)

    def _list_dispatch_candidates_sync(self) -> tuple[TaskQueryRecord, ...]:
        with self._pool.transaction() as conn:
            rows = conn.execute(
                f"""SELECT * FROM {_S}.task_queries
                    WHERE status IN (%s, %s, %s)
                    ORDER BY priority DESC, queue_order ASC""",
                (
                    TaskQueryStatus.ACCEPTED.value,
                    TaskQueryStatus.WAITING_DEPENDENCY.value,
                    TaskQueryStatus.READY.value,
                ),
            ).fetchall()
            return tuple(_task_query_from_row(row) for row in rows)

    async def list_run_bound(self) -> tuple[TaskQueryRecord, ...]:
        return await self._run(self._list_run_bound_sync)

    def _list_run_bound_sync(self) -> tuple[TaskQueryRecord, ...]:
        with self._pool.transaction() as conn:
            rows = conn.execute(
                f"""SELECT * FROM {_S}.task_queries
                    WHERE status = %s
                    ORDER BY queue_order ASC""",
                (TaskQueryStatus.RUN_BOUND.value,),
            ).fetchall()
            return tuple(_task_query_from_row(row) for row in rows)

    async def load_run_start(self, query_id: str) -> TaskRunStart | None:
        return await self._run(self._load_run_start_sync, query_id)

    def _load_run_start_sync(self, query_id: str) -> TaskRunStart | None:
        with self._pool.transaction() as conn:
            row = conn.execute(
                f"SELECT task_run_start_json FROM {_S}.task_queries WHERE query_id = %s",
                (query_id,),
            ).fetchone()
            if row is None or row["task_run_start_json"] is None:
                return None
            return TaskRunStart.from_dict(_object(str(row["task_run_start_json"])))

    async def update_status(
        self,
        query_id: str,
        status: TaskQueryStatus,
        *,
        failure_code: str | None = None,
    ) -> TaskQueryRecord:
        return await self._run(
            self._update_status_sync,
            query_id,
            status,
            failure_code=failure_code,
        )

    def _update_status_sync(
        self,
        query_id: str,
        status: TaskQueryStatus,
        *,
        failure_code: str | None = None,
    ) -> TaskQueryRecord:
        with self._pool.transaction() as conn:
            row = conn.execute(
                f"SELECT * FROM {_S}.task_queries WHERE query_id = %s FOR UPDATE",
                (query_id,),
            ).fetchone()
            if row is None:
                raise KeyError(query_id)
            record = _task_query_from_row(row)
            current = record.receipt.status
            if current is status:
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
            conn.execute(
                f"""UPDATE {_S}.task_queries
                    SET status = %s, status_version = status_version + 1,
                        failure_code = %s, receipt_json = %s
                    WHERE query_id = %s""",
                (status.value, failure_code, _json(updated_receipt.to_dict()), query_id),
            )
            return replace(record, receipt=updated_receipt)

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
        return await self._run(
            self._reserve_run_sync,
            query_id=query_id,
            run_id=run_id,
            start=start,
            state=state,
            checkpoint=checkpoint,
            event=event,
            max_active_runs=max_active_runs,
            now=now,
        )

    def _reserve_run_sync(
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

        with self._pool.transaction() as conn:
            # Serialize global active-run count and mutex_key checks across workers.
            conn.execute("SELECT pg_advisory_xact_lock(hashtext('harness_task_query_reserve'))")
            row = conn.execute(
                f"SELECT * FROM {_S}.task_queries WHERE query_id = %s FOR UPDATE",
                (query_id,),
            ).fetchone()
            if row is None:
                raise KeyError(query_id)
            record = _task_query_from_row(row)
            existing_run_start = row["task_run_start_json"]
            if record.receipt.status is TaskQueryStatus.RUN_BOUND:
                if existing_run_start != _json(start.to_dict()):
                    raise TaskQueryConflictError(
                        "Task Query is already bound to a different RunStart"
                    )
                return record
            if record.receipt.status is not TaskQueryStatus.READY:
                return None

            active_rows = conn.execute(
                f"""SELECT tq.mutex_key, r.state_json
                    FROM {_S}.task_queries tq
                    JOIN {_S}.runs r ON r.run_id = tq.run_id
                    WHERE tq.status = %s""",
                (TaskQueryStatus.RUN_BOUND.value,),
            ).fetchall()
            active_count = 0
            for active_row in active_rows:
                active_state = RunState.from_dict(_object(str(active_row["state_json"])))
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
                        return None
            if active_count >= max_active_runs:
                return None

            encoded_checkpoint = encode_checkpoint(checkpoint)
            start_json = _json(start.to_dict())
            updated_receipt = replace(
                record.receipt,
                status=TaskQueryStatus.RUN_BOUND,
                run_id=run_id,
            )
            ts = utc_now()
            conn.execute(
                f"""INSERT INTO {_S}.runs(run_id, state_version, status, state_json, updated_at)
                    VALUES (%s, %s, %s, %s, %s)""",
                (run_id, state.state_version, state.status.value, _json(state.to_dict()), ts),
            )
            conn.execute(
                f"""INSERT INTO {_S}.runtime_events(run_id, sequence, event_id, event_json)
                    VALUES (%s, %s, %s, %s)""",
                (run_id, event.sequence, event.event_id, _json(event.to_dict())),
            )
            conn.execute(
                f"""INSERT INTO {_S}.checkpoints(
                        run_id, state_version, last_durable_sequence, checksum, checkpoint_json
                    ) VALUES (%s, %s, %s, %s, %s)""",
                (
                    run_id,
                    checkpoint.state_version,
                    checkpoint.last_durable_sequence,
                    checkpoint.checksum,
                    encoded_checkpoint,
                ),
            )
            conn.execute(
                f"""UPDATE {_S}.task_queries
                    SET status = %s, status_version = status_version + 1,
                        run_id = %s, task_run_start_json = %s, receipt_json = %s
                    WHERE query_id = %s""",
                (
                    TaskQueryStatus.RUN_BOUND.value,
                    run_id,
                    start_json,
                    _json(updated_receipt.to_dict()),
                    query_id,
                ),
            )
            return replace(record, receipt=updated_receipt)

    # -- RunJournalPort -----------------------------------------------------

    def _emit_run_state_outbox(
        self,
        conn: Any,
        *,
        run_id: str,
        state: RunState,
        occurred_at: str,
    ) -> None:
        owner = conn.execute(
            f"""SELECT tenant_id, principal_id, session_id FROM {_S}.run_owners
                WHERE run_id = %s""",
            (run_id,),
        ).fetchone()
        if owner is None:
            return
        event_id = f"run-state:{run_id}:{state.state_version}"
        payload = RunStateEventPayload(
            run_id=run_id,
            status=state.status.value,
            state_version=state.state_version,
            last_durable_sequence=state.last_durable_sequence,
            updated_at=occurred_at,
            session_id=str(owner["session_id"]),
            error_code=safe_run_error_code(state.terminal_error),
        )
        conn.execute(
            f"""INSERT INTO {_S}.run_state_outbox(
                    event_id, event_type, source, subject_id, session_id,
                    tenant_id, principal_id, occurred_at, payload_json
                ) VALUES (%s, %s, 'journal', %s, %s, %s, %s, %s, %s)
                ON CONFLICT (event_id) DO NOTHING""",
            (
                event_id,
                RUN_STATE_EVENT,
                run_id,
                str(owner["session_id"]),
                str(owner["tenant_id"]),
                str(owner["principal_id"]),
                occurred_at,
                _json(payload.to_dict()),
            ),
        )

    def _commit_in_tx(self, conn: Any, commit: JournalCommit) -> CommitResult:
        row = conn.execute(
            f"SELECT state_version, status, state_json FROM {_S}.runs WHERE run_id = %s FOR UPDATE",
            (commit.run_id,),
        ).fetchone()
        current_state = None if row is None else RunState.from_dict(_object(str(row["state_json"])))
        existing_events_rows = conn.execute(
            f"""SELECT event_id, sequence, event_json FROM {_S}.runtime_events
                WHERE run_id = %s ORDER BY sequence""",
            (commit.run_id,),
        ).fetchall()
        existing_events = tuple(
            EventEnvelope.from_dict(_object(str(e["event_json"]))) for e in existing_events_rows
        )
        step_rows = conn.execute(
            f"SELECT step_id, step_json FROM {_S}.steps WHERE run_id = %s",
            (commit.run_id,),
        ).fetchall()
        existing_steps = {
            str(r["step_id"]): StepRecord.from_dict(_object(str(r["step_json"]))) for r in step_rows
        }
        intent_rows = conn.execute(
            f"SELECT invocation_id, intent_json FROM {_S}.invocation_intents WHERE run_id = %s",
            (commit.run_id,),
        ).fetchall()
        existing_intents = {
            str(r["invocation_id"]): ToolInvocation.from_dict(_object(str(r["intent_json"])))
            for r in intent_rows
        }
        res_rows = conn.execute(
            f"""SELECT ir.invocation_id, ir.result_json
                FROM {_S}.invocation_results AS ir
                JOIN {_S}.invocation_intents AS ii ON ii.invocation_id = ir.invocation_id
                WHERE ii.run_id = %s""",
            (commit.run_id,),
        ).fetchall()
        existing_results = {
            str(r["invocation_id"]): ToolResult.from_dict(_object(str(r["result_json"])))
            for r in res_rows
        }
        rr_row = conn.execute(
            f"SELECT result_json, final_answer_json FROM {_S}.run_results WHERE run_id = %s",
            (commit.run_id,),
        ).fetchone()
        existing_run_result = (
            None if rr_row is None else RunResult.from_dict(_object(str(rr_row["result_json"])))
        )
        existing_final_answer = (
            None
            if rr_row is None or rr_row["final_answer_json"] is None
            else FinalAnswer.from_dict(_object(str(rr_row["final_answer_json"])))
        )
        app_rows = conn.execute(
            f"SELECT approval_id, approval_json FROM {_S}.approvals WHERE run_id = %s",
            (commit.run_id,),
        ).fetchall()
        existing_approvals = {
            str(r["approval_id"]): decode_approval(str(r["approval_json"])) for r in app_rows
        }
        q_rows = conn.execute(
            f"SELECT question_id, question_json FROM {_S}.questions WHERE run_id = %s",
            (commit.run_id,),
        ).fetchall()
        existing_questions = {
            str(r["question_id"]): AskUserQuestion.from_dict(_object(str(r["question_json"])))
            for r in q_rows
        }
        cp_row = conn.execute(
            f"SELECT checkpoint_json FROM {_S}.checkpoints WHERE run_id = %s",
            (commit.run_id,),
        ).fetchone()
        current_checkpoint = (
            None if cp_row is None else decode_checkpoint(str(cp_row["checkpoint_json"]))
        )
        max_fact_row = conn.execute(
            f"SELECT COALESCE(MAX(fact_sequence), 0) AS max_seq "
            f"FROM {_S}.loop_facts WHERE run_id = %s",
            (commit.run_id,),
        ).fetchone()
        last_seq = validate_journal_commit(
            commit,
            current_state=current_state,
            existing_events=existing_events,
            existing_steps=existing_steps,
            existing_intents=existing_intents,
            existing_results=existing_results,
            existing_run_result=existing_run_result,
            existing_final_answer=existing_final_answer,
            existing_approvals=existing_approvals,
            existing_questions=existing_questions,
            current_checkpoint=current_checkpoint,
            max_accepted_fact_sequence=int(max_fact_row["max_seq"]),
        )
        now = utc_now()
        state = commit.new_state
        if row is None:
            conn.execute(
                f"""INSERT INTO {_S}.runs(run_id, state_version, status, state_json, updated_at)
                    VALUES (%s, %s, %s, %s, %s)""",
                (
                    state.run_id,
                    state.state_version,
                    state.status.value,
                    _json(state.to_dict()),
                    now,
                ),
            )
        else:
            conn.execute(
                f"""UPDATE {_S}.runs
                    SET state_version = %s, status = %s, state_json = %s, updated_at = %s
                    WHERE run_id = %s AND state_version = %s""",
                (
                    state.state_version,
                    state.status.value,
                    _json(state.to_dict()),
                    now,
                    state.run_id,
                    commit.expected_state_version,
                ),
            )
        for step in commit.steps:
            conn.execute(
                f"""INSERT INTO {_S}.steps(run_id, step_id, step_json)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (run_id, step_id) DO UPDATE SET step_json = EXCLUDED.step_json""",
                (commit.run_id, step.step_id, _json(step.to_dict())),
            )
        for intent in commit.invocation_intents:
            conn.execute(
                f"""INSERT INTO {_S}.invocation_intents(invocation_id, run_id, intent_json)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (invocation_id) DO NOTHING""",
                (intent.invocation_id, commit.run_id, _json(intent.to_dict())),
            )
        for result in commit.invocation_results:
            projected = project_tool_result_for_journal(result)
            conn.execute(
                f"""INSERT INTO {_S}.invocation_results(invocation_id, result_json)
                    VALUES (%s, %s)
                    ON CONFLICT (invocation_id) DO UPDATE
                        SET result_json = EXCLUDED.result_json""",
                (projected.invocation_id, _json(projected.to_dict())),
            )
        accepted_events = 0
        for event in commit.events:
            if event.durability is EventDurability.DURABLE_FACT and event.sequence is not None:
                inserted = conn.execute(
                    f"""INSERT INTO {_S}.runtime_events(run_id, sequence, event_id, event_json)
                        VALUES (%s, %s, %s, %s)
                        ON CONFLICT (run_id, event_id) DO NOTHING""",
                    (commit.run_id, event.sequence, event.event_id, _json(event.to_dict())),
                ).rowcount
                accepted_events += int(inserted)
        if commit.approval_request is not None:
            _store_approval_pg(conn, commit.approval_request)
        if commit.question is not None:
            conn.execute(
                f"""INSERT INTO {_S}.questions(question_id, run_id, question_json)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (question_id) DO UPDATE
                        SET question_json = EXCLUDED.question_json""",
                (commit.question.question_id, commit.run_id, _json(commit.question.to_dict())),
            )
        if commit.user_input_receipt is not None:
            receipt = commit.user_input_receipt
            conn.execute(
                f"""INSERT INTO {_S}.user_input_command_receipts(
                        command_id, question_id, command_digest, receipt_json
                    ) VALUES (%s, %s, %s, %s)
                    ON CONFLICT (command_id) DO NOTHING""",
                (
                    receipt.command_id,
                    receipt.question_id,
                    receipt.command_digest,
                    _json(receipt.to_dict()),
                ),
            )
        if commit.provider_continuation is not None:
            continuation = commit.provider_continuation
            conn.execute(
                f"""INSERT INTO {_S}.provider_continuations(
                        run_id, model_call_id, ref, provider_id, protocol,
                        payload_json, tool_call_ids_json, payload_digest
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (run_id, model_call_id) DO NOTHING""",
                (
                    continuation.run_id,
                    continuation.model_call_id,
                    continuation.continuation.ref,
                    continuation.continuation.provider_id,
                    continuation.continuation.protocol,
                    _json(continuation.continuation.payload),
                    _json(list(continuation.continuation.tool_call_ids)),
                    continuation.continuation.payload_digest,
                ),
            )
            conn.execute(
                f"DELETE FROM {_S}.provider_continuations "
                "WHERE run_id = %s AND model_call_id <> %s",
                (continuation.run_id, continuation.model_call_id),
            )
        if commit.checkpoint is not None:
            cp = commit.checkpoint
            conn.execute(
                f"""INSERT INTO {_S}.checkpoints(
                        run_id, state_version, last_durable_sequence, checksum, checkpoint_json
                    ) VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (run_id) DO UPDATE SET
                        state_version = EXCLUDED.state_version,
                        last_durable_sequence = EXCLUDED.last_durable_sequence,
                        checksum = EXCLUDED.checksum,
                        checkpoint_json = EXCLUDED.checkpoint_json""",
                (
                    cp.run_id,
                    cp.state_version,
                    cp.last_durable_sequence,
                    cp.checksum,
                    encode_checkpoint(cp),
                ),
            )
        if commit.run_result is not None:
            conn.execute(
                f"""INSERT INTO {_S}.run_results(run_id, result_json, final_answer_json)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (run_id) DO UPDATE SET
                        result_json = EXCLUDED.result_json,
                        final_answer_json = EXCLUDED.final_answer_json""",
                (
                    commit.run_id,
                    _json(commit.run_result.to_dict()),
                    None if commit.final_answer is None else _json(commit.final_answer.to_dict()),
                ),
            )
        if state.status in TERMINAL_RUN_STATUSES:
            owner = conn.execute(
                f"""SELECT tenant_id, principal_id, session_id FROM {_S}.run_owners
                    WHERE run_id = %s""",
                (commit.run_id,),
            ).fetchone()
            if owner is not None:
                conn.execute(
                    f"""DELETE FROM {_S}.session_slots
                        WHERE tenant_id = %s AND principal_id = %s
                          AND session_id = %s AND active_run_id = %s""",
                    (
                        str(owner["tenant_id"]),
                        str(owner["principal_id"]),
                        str(owner["session_id"]),
                        commit.run_id,
                    ),
                )
        self._emit_run_state_outbox(conn, run_id=commit.run_id, state=state, occurred_at=now)
        return CommitResult(
            run_id=state.run_id,
            state_version=state.state_version,
            last_durable_sequence=last_seq,
            events_accepted=accepted_events,
        )

    async def commit(self, commit: JournalCommit) -> CommitResult:
        return await self._run(self._commit_sync, commit)

    def _commit_sync(self, commit: JournalCommit) -> CommitResult:
        with self._pool.transaction() as conn:
            return self._commit_in_tx(conn, commit)

    async def accept_fact(self, fact: LoopFactRecord) -> LoopFactRecord:
        return await self._run(self._accept_fact_sync, fact)

    def _accept_fact_sync(self, fact: LoopFactRecord) -> LoopFactRecord:
        with self._pool.transaction() as conn:
            conn.execute(
                f"SELECT 1 FROM {_S}.runs WHERE run_id = %s FOR UPDATE",
                (fact.run_id,),
            )
            existing = conn.execute(
                f"SELECT fact_digest, fact_json FROM {_S}.loop_facts "
                "WHERE run_id = %s AND fact_id = %s",
                (fact.run_id, fact.fact_id),
            ).fetchone()
            if existing is not None:
                if str(existing["fact_digest"]) != fact.fact_digest:
                    raise JournalError(f"fact {fact.fact_id!r} digest conflict")
                return LoopFactRecord.from_dict(_object(str(existing["fact_json"])))
            seq_row = conn.execute(
                f"SELECT COALESCE(MAX(fact_sequence), 0) + 1 AS next_seq "
                f"FROM {_S}.loop_facts WHERE run_id = %s",
                (fact.run_id,),
            ).fetchone()
            stored = replace(fact, fact_sequence=int(seq_row["next_seq"]))
            conn.execute(
                f"""INSERT INTO {_S}.loop_facts(
                        run_id, fact_sequence, fact_id, fact_type, fact_digest, fact_json
                    ) VALUES (%s, %s, %s, %s, %s, %s)""",
                (
                    stored.run_id,
                    stored.fact_sequence,
                    stored.fact_id,
                    stored.fact_type,
                    stored.fact_digest,
                    _json(stored.to_dict()),
                ),
            )
            return stored

    async def list_facts(
        self, run_id: str, *, after_sequence: int = 0
    ) -> tuple[LoopFactRecord, ...]:
        return await self._run(self._list_facts_sync, run_id, after_sequence=after_sequence)

    def _list_facts_sync(
        self, run_id: str, *, after_sequence: int = 0
    ) -> tuple[LoopFactRecord, ...]:
        with self._pool.transaction() as conn:
            rows = conn.execute(
                f"""SELECT fact_json FROM {_S}.loop_facts
                    WHERE run_id = %s AND fact_sequence > %s
                    ORDER BY fact_sequence ASC""",
                (run_id, after_sequence),
            ).fetchall()
            return tuple(LoopFactRecord.from_dict(_object(str(r["fact_json"]))) for r in rows)

    async def load_run(self, run_id: str) -> RunState | None:
        return await self._run(self._load_run_sync, run_id)

    def _load_run_sync(self, run_id: str) -> RunState | None:
        with self._pool.transaction() as conn:
            row = conn.execute(
                f"SELECT state_json FROM {_S}.runs WHERE run_id = %s",
                (run_id,),
            ).fetchone()
            return None if row is None else RunState.from_dict(_object(str(row["state_json"])))

    async def load_checkpoint(self, run_id: str) -> RunCheckpoint | None:
        return await self._run(self._load_checkpoint_sync, run_id)

    def _load_checkpoint_sync(self, run_id: str) -> RunCheckpoint | None:
        with self._pool.transaction() as conn:
            row = conn.execute(
                f"SELECT checkpoint_json FROM {_S}.checkpoints WHERE run_id = %s",
                (run_id,),
            ).fetchone()
            return None if row is None else decode_checkpoint(str(row["checkpoint_json"]))

    async def list_events(
        self,
        run_id: str,
        *,
        after_sequence: int = 0,
        limit: int | None = None,
    ) -> tuple[EventEnvelope, ...]:
        return await self._run(
            self._list_events_sync, run_id, after_sequence=after_sequence, limit=limit
        )

    def _list_events_sync(
        self, run_id: str, *, after_sequence: int = 0, limit: int | None = None
    ) -> tuple[EventEnvelope, ...]:
        with self._pool.transaction() as conn:
            if limit is None:
                rows = conn.execute(
                    f"""SELECT event_json FROM {_S}.runtime_events
                        WHERE run_id = %s AND sequence > %s ORDER BY sequence ASC""",
                    (run_id, after_sequence),
                ).fetchall()
            else:
                rows = conn.execute(
                    f"""SELECT event_json FROM {_S}.runtime_events
                        WHERE run_id = %s AND sequence > %s ORDER BY sequence ASC LIMIT %s""",
                    (run_id, after_sequence, max(1, int(limit))),
                ).fetchall()
            return tuple(EventEnvelope.from_dict(_object(str(r["event_json"]))) for r in rows)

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
        return await self._run(
            self._read_inspector_slice_sync,
            tenant_id=tenant_id,
            owner_ref=owner_ref,
            session_id=session_id,
            run_id=run_id,
            event_limit=event_limit,
            after_sequence=after_sequence,
            through_sequence=through_sequence,
        )

    def _read_inspector_slice_sync(
        self,
        *,
        tenant_id: str,
        owner_ref: str,
        session_id: str,
        run_id: str,
        event_limit: int,
        after_sequence: int,
        through_sequence: int | None,
    ) -> InspectorRunSlice | None:
        if event_limit < 0:
            raise ValueError("event_limit must be non-negative")
        if after_sequence < 0:
            raise ValueError("after_sequence must be non-negative")
        with self._pool.transaction() as conn:
            owner_row = conn.execute(
                f"""SELECT * FROM {_S}.run_owners AS o
                    WHERE o.run_id = %s AND o.tenant_id = %s
                      AND COALESCE(o.authorization_subject_ref, o.principal_id) = %s
                      AND o.session_id = %s""",
                (run_id, tenant_id, owner_ref, session_id),
            ).fetchone()
            if owner_row is None:
                return None
            run_row = conn.execute(
                f"SELECT state_json FROM {_S}.runs WHERE run_id = %s",
                (run_id,),
            ).fetchone()
            if run_row is None:
                return None
            owner = InspectorOwner(
                run_id=str(owner_row["run_id"]),
                tenant_id=str(owner_row["tenant_id"]),
                principal_id=str(owner_row["principal_id"]),
                session_id=str(owner_row["session_id"]),
                principal_kind=str(owner_row["principal_kind"]),
                authorization_subject_ref=(
                    None
                    if owner_row["authorization_subject_ref"] is None
                    else str(owner_row["authorization_subject_ref"])
                ),
                delegation_ref=(
                    None
                    if owner_row["delegation_ref"] is None
                    else str(owner_row["delegation_ref"])
                ),
            )
            state = RunState.from_dict(_object(str(run_row["state_json"])))
            step_rows = conn.execute(
                f"SELECT step_json FROM {_S}.steps WHERE run_id = %s ORDER BY step_id",
                (run_id,),
            ).fetchall()
            steps = tuple(StepRecord.from_dict(_object(str(r["step_json"]))) for r in step_rows)
            bounds = conn.execute(
                f"""SELECT MIN(sequence) AS earliest, MAX(sequence) AS latest
                    FROM {_S}.runtime_events WHERE run_id = %s""",
                (run_id,),
            ).fetchone()
            earliest = 0 if bounds["earliest"] is None else int(bounds["earliest"])
            completed_through = 0 if bounds["latest"] is None else int(bounds["latest"])
            if completed_through == 0:
                return InspectorRunSlice(
                    owner=owner,
                    state=state,
                    steps=steps,
                    events=(),
                    earliest_sequence=0,
                    completed_through=0,
                    has_more=False,
                )
            upper = completed_through
            if through_sequence is not None:
                upper = min(upper, through_sequence)
            evt_rows = conn.execute(
                f"""SELECT event_json FROM {_S}.runtime_events
                    WHERE run_id = %s AND sequence > %s AND sequence <= %s
                    ORDER BY sequence ASC LIMIT %s""",
                (run_id, after_sequence, upper, event_limit + 1),
            ).fetchall()
            has_more = len(evt_rows) > event_limit
            events = tuple(
                EventEnvelope.from_dict(_object(str(r["event_json"])))
                for r in evt_rows[:event_limit]
            )
            return InspectorRunSlice(
                owner=owner,
                state=state,
                steps=steps,
                events=events,
                earliest_sequence=earliest,
                completed_through=completed_through,
                has_more=has_more,
            )

    async def list_inspector_runs(
        self,
        *,
        tenant_id: str,
        owner_ref: str,
        limit: int,
        after_sort_key: str | None = None,
        after_run_id: str | None = None,
        statuses: tuple[str, ...] | None = None,
        query: str | None = None,
        since: str | None = None,
        until: str | None = None,
    ) -> tuple[InspectorRunRow, ...]:
        return await self._run(
            self._list_inspector_runs_sync,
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

    def _list_inspector_runs_sync(
        self,
        *,
        tenant_id: str,
        owner_ref: str,
        limit: int,
        after_sort_key: str | None,
        after_run_id: str | None,
        statuses: tuple[str, ...] | None,
        query: str | None,
        since: str | None,
        until: str | None,
    ) -> tuple[InspectorRunRow, ...]:
        if limit < 1:
            raise ValueError("limit must be positive")
        if (after_sort_key is None) != (after_run_id is None):
            raise ValueError("keyset components must be provided together")
        sort_expr = "COALESCE(r.state_json::json->>'created_at', r.updated_at, '')"
        sql = f"""SELECT o.run_id, o.session_id, r.state_json, {sort_expr} AS sort_key
                  FROM {_S}.run_owners AS o
                  JOIN {_S}.runs AS r ON r.run_id = o.run_id
                  WHERE o.tenant_id = %s
                    AND COALESCE(o.authorization_subject_ref, o.principal_id) = %s
                    AND o.session_id IS NOT NULL AND o.session_id <> ''"""
        params: list[Any] = [tenant_id, owner_ref]
        if statuses:
            placeholders = ", ".join("%s" for _ in statuses)
            sql += f" AND r.state_json::json->>'status' IN ({placeholders})"
            params.extend(statuses)
        if query:
            sql += " AND (strpos(o.run_id, %s) > 0 OR strpos(o.session_id, %s) > 0)"
            params.extend((query, query))
        if since is not None:
            sql += f" AND left({sort_expr}, 19) >= %s"
            params.append(since)
        if until is not None:
            sql += f" AND left({sort_expr}, 19) <= %s"
            params.append(until)
        if after_sort_key is not None:
            sql += f" AND (({sort_expr} || '~'), o.run_id) < ((%s || '~'), %s)"
            params.extend((after_sort_key, after_run_id))
        sql += " ORDER BY sort_key DESC, o.run_id DESC LIMIT %s"
        params.append(limit)
        with self._pool.transaction() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
            return tuple(
                InspectorRunRow(
                    run_id=str(r["run_id"]),
                    session_id=str(r["session_id"]),
                    state=RunState.from_dict(_object(str(r["state_json"]))),
                    sort_key=str(r["sort_key"]),
                )
                for r in rows
            )

    async def list_application_events(
        self,
        *,
        tenant_id: str,
        principal_id: str,
        after_sequence: int = 0,
        limit: int = 100,
        session_id: str | None = None,
    ) -> tuple[ApplicationEvent, ...]:
        return await self._run(
            self._list_application_events_sync,
            tenant_id=tenant_id,
            principal_id=principal_id,
            after_sequence=after_sequence,
            limit=limit,
            session_id=session_id,
        )

    def _list_application_events_sync(
        self,
        *,
        tenant_id: str,
        principal_id: str,
        after_sequence: int,
        limit: int,
        session_id: str | None,
    ) -> tuple[ApplicationEvent, ...]:
        with self._pool.transaction() as conn:
            if session_id is None:
                rows = conn.execute(
                    f"""SELECT * FROM {_S}.run_state_outbox
                        WHERE tenant_id = %s AND principal_id = %s AND sequence > %s
                        ORDER BY sequence ASC LIMIT %s""",
                    (tenant_id, principal_id, after_sequence, max(1, int(limit))),
                ).fetchall()
            else:
                rows = conn.execute(
                    f"""SELECT * FROM {_S}.run_state_outbox
                        WHERE tenant_id = %s AND principal_id = %s
                          AND session_id = %s AND sequence > %s
                        ORDER BY sequence ASC LIMIT %s""",
                    (tenant_id, principal_id, session_id, after_sequence, max(1, int(limit))),
                ).fetchall()
            return tuple(_application_event_from_row(r) for r in rows)

    async def application_event_position(self, *, tenant_id: str, principal_id: str) -> int:
        return await self._run(
            self._application_event_position_sync, tenant_id=tenant_id, principal_id=principal_id
        )

    def _application_event_position_sync(self, *, tenant_id: str, principal_id: str) -> int:
        with self._pool.transaction() as conn:
            row = conn.execute(
                f"""SELECT COALESCE(MAX(sequence), 0) AS head FROM {_S}.run_state_outbox
                    WHERE tenant_id = %s AND principal_id = %s""",
                (tenant_id, principal_id),
            ).fetchone()
            return int(row["head"])

    async def application_event_earliest_position(
        self, *, tenant_id: str, principal_id: str
    ) -> int:
        return await self._run(
            self._application_event_earliest_position_sync,
            tenant_id=tenant_id,
            principal_id=principal_id,
        )

    def _application_event_earliest_position_sync(
        self, *, tenant_id: str, principal_id: str
    ) -> int:
        # ``run_state_outbox.sequence`` is a database-wide identity column shared
        # across all owners, so another owner's events leave gaps before a user's
        # first row. The outbox is append-only, so the earliest resumable cursor is 0.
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
        return await self._run(
            self._record_result_readable_sync,
            tenant_id=tenant_id,
            principal_id=principal_id,
            session_id=session_id,
            run_id=run_id,
            position=position,
            state_version=state_version,
            occurred_at=occurred_at,
        )

    def _record_result_readable_sync(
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
        with self._pool.transaction() as conn:
            existing = conn.execute(
                f"SELECT 1 FROM {_S}.run_state_outbox WHERE event_id = %s",
                (event_id,),
            ).fetchone()
            if existing is not None:
                return None
            payload = ResultReadableEventPayload(
                run_id=run_id,
                session_id=session_id,
                position=position,
                state_version=state_version,
            )
            conn.execute(
                f"""INSERT INTO {_S}.run_state_outbox(
                        event_id, event_type, source, subject_id, session_id,
                        tenant_id, principal_id, occurred_at, payload_json
                    ) VALUES (%s, %s, 'journal', %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (event_id) DO NOTHING""",
                (
                    event_id,
                    RUN_RESULT_READABLE_EVENT,
                    run_id,
                    session_id,
                    tenant_id,
                    principal_id,
                    occurred_at,
                    _json(payload.to_dict()),
                ),
            )
            row = conn.execute(
                f"SELECT * FROM {_S}.run_state_outbox WHERE event_id = %s",
                (event_id,),
            ).fetchone()
            return None if row is None else _application_event_from_row(row)

    async def latest_runs_for_sessions(
        self,
        *,
        tenant_id: str,
        principal_id: str,
        session_ids: Sequence[str],
    ) -> Mapping[str, RunActivityProjection]:
        return await self._run(
            self._latest_runs_for_sessions_sync,
            tenant_id=tenant_id,
            principal_id=principal_id,
            session_ids=tuple(session_ids),
        )

    def _latest_runs_for_sessions_sync(
        self, *, tenant_id: str, principal_id: str, session_ids: tuple[str, ...]
    ) -> Mapping[str, RunActivityProjection]:
        if not session_ids:
            return {}
        placeholders = ", ".join("%s" for _ in session_ids)
        with self._pool.transaction() as conn:
            rows = conn.execute(
                f"""SELECT DISTINCT ON (ro.session_id)
                           ro.session_id, r.run_id, r.status, r.state_version,
                           COALESCE(r.updated_at, '') AS updated_at, r.state_json
                    FROM {_S}.run_owners AS ro
                    JOIN {_S}.runs AS r ON r.run_id = ro.run_id
                    WHERE ro.tenant_id = %s AND ro.principal_id = %s
                      AND ro.session_id IN ({placeholders})
                    ORDER BY ro.session_id, r.updated_at DESC NULLS LAST, ro.run_id DESC""",
                (tenant_id, principal_id, *session_ids),
            ).fetchall()
            projections: dict[str, RunActivityProjection] = {}
            for r in rows:
                state = RunState.from_dict(_object(str(r["state_json"])))
                session_id = str(r["session_id"])
                projections[session_id] = RunActivityProjection(
                    run_id=str(r["run_id"]),
                    session_id=session_id,
                    status=str(r["status"]),
                    state_version=int(r["state_version"]),
                    last_durable_sequence=state.last_durable_sequence,
                    updated_at=str(r["updated_at"]),
                    terminal_error=safe_run_error_code(state.terminal_error),
                )
            return projections

    async def list_steps(self, run_id: str) -> tuple[StepRecord, ...]:
        return await self._run(self._list_steps_sync, run_id)

    def _list_steps_sync(self, run_id: str) -> tuple[StepRecord, ...]:
        with self._pool.transaction() as conn:
            rows = conn.execute(
                f"SELECT step_json FROM {_S}.steps WHERE run_id = %s ORDER BY step_id",
                (run_id,),
            ).fetchall()
            return tuple(StepRecord.from_dict(_object(str(r["step_json"]))) for r in rows)

    async def load_invocation(self, invocation_id: str) -> ToolInvocation | None:
        return await self._run(self._load_invocation_sync, invocation_id)

    def _load_invocation_sync(self, invocation_id: str) -> ToolInvocation | None:
        with self._pool.transaction() as conn:
            row = conn.execute(
                f"SELECT intent_json FROM {_S}.invocation_intents WHERE invocation_id = %s",
                (invocation_id,),
            ).fetchone()
            return (
                None if row is None else ToolInvocation.from_dict(_object(str(row["intent_json"])))
            )

    async def load_result(self, invocation_id: str) -> ToolResult | None:
        return await self._run(self._load_result_sync, invocation_id)

    def _load_result_sync(self, invocation_id: str) -> ToolResult | None:
        with self._pool.transaction() as conn:
            row = conn.execute(
                f"SELECT result_json FROM {_S}.invocation_results WHERE invocation_id = %s",
                (invocation_id,),
            ).fetchone()
            return None if row is None else ToolResult.from_dict(_object(str(row["result_json"])))

    # -- ToolResultArtifactStore --------------------------------------------

    async def store(self, draft: ToolResultArtifactDraft) -> StoredToolResultArtifact:
        return await self._run(self._store_artifact_sync, draft)

    def _store_artifact_sync(self, draft: ToolResultArtifactDraft) -> StoredToolResultArtifact:
        with self._pool.transaction() as conn:
            existing = conn.execute(
                f"""SELECT * FROM {_S}.tool_result_artifacts
                    WHERE run_id = %s AND artifact_ref = %s""",
                (draft.run_id, draft.artifact_ref),
            ).fetchone()
            if existing is not None:
                return _artifact_from_row(existing)
            used_row = conn.execute(
                f"SELECT COALESCE(SUM(byte_size), 0) AS total "
                f"FROM {_S}.tool_result_artifacts WHERE run_id = %s",
                (draft.run_id,),
            ).fetchone()
            if int(used_row["total"]) + draft.byte_size > MAX_RUN_ARTIFACT_BYTES:
                raise ArtifactError(ARTIFACT_ERROR_RUN_QUOTA_EXCEEDED)
            row = conn.execute(
                f"""INSERT INTO {_S}.tool_result_artifacts(
                        artifact_ref, run_id, invocation_id, tenant_id, principal_id,
                        capture_reason, media_type, byte_size, sha256, preview, content, created_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING *""",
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
                    draft.created_at,
                ),
            ).fetchone()
            return _artifact_from_row(row)

    async def load(
        self,
        artifact_ref: str,
        *,
        tenant_id: str,
        principal_id: str,
        run_id: str | None = None,
    ) -> StoredToolResultArtifact | None:
        return await self._run(
            self._load_artifact_sync,
            artifact_ref,
            tenant_id=tenant_id,
            principal_id=principal_id,
            run_id=run_id,
        )

    def _load_artifact_sync(
        self, artifact_ref: str, *, tenant_id: str, principal_id: str, run_id: str | None
    ) -> StoredToolResultArtifact | None:
        with self._pool.transaction() as conn:
            if run_id is None:
                row = conn.execute(
                    f"""SELECT * FROM {_S}.tool_result_artifacts
                        WHERE artifact_ref = %s
                          AND tenant_id = %s AND principal_id = %s
                        LIMIT 1""",
                    (artifact_ref, tenant_id, principal_id),
                ).fetchone()
            else:
                row = conn.execute(
                    f"""SELECT * FROM {_S}.tool_result_artifacts
                        WHERE run_id = %s AND artifact_ref = %s
                          AND tenant_id = %s AND principal_id = %s""",
                    (run_id, artifact_ref, tenant_id, principal_id),
                ).fetchone()
            return None if row is None else _artifact_from_row(row)

    async def purge_run(self, run_id: str) -> int:
        return await self._run(self._purge_run_sync, run_id)

    def _purge_run_sync(self, run_id: str) -> int:
        with self._pool.transaction() as conn:
            cursor = conn.execute(
                f"DELETE FROM {_S}.tool_result_artifacts WHERE run_id = %s",
                (run_id,),
            )
            return int(cursor.rowcount)

    async def purge_session(self, *, tenant_id: str, principal_id: str, session_id: str) -> int:
        return await self._run(
            self._purge_session_sync,
            tenant_id=tenant_id,
            principal_id=principal_id,
            session_id=session_id,
        )

    def _purge_session_sync(self, *, tenant_id: str, principal_id: str, session_id: str) -> int:
        with self._pool.transaction() as conn:
            cursor = conn.execute(
                f"""DELETE FROM {_S}.tool_result_artifacts
                    WHERE tenant_id = %s AND principal_id = %s AND run_id IN (
                        SELECT run_id FROM {_S}.run_owners
                        WHERE tenant_id = %s AND principal_id = %s AND session_id = %s
                    )""",
                (tenant_id, principal_id, tenant_id, principal_id, session_id),
            )
            return int(cursor.rowcount)

    async def purge_session_runs(
        self, *, tenant_id: str, principal_id: str, session_id: str
    ) -> tuple[str, ...]:
        return await self._run(
            self._purge_session_runs_sync,
            tenant_id=tenant_id,
            principal_id=principal_id,
            session_id=session_id,
        )

    def _purge_session_runs_sync(
        self, *, tenant_id: str, principal_id: str, session_id: str
    ) -> tuple[str, ...]:
        with self._pool.transaction() as conn:
            owner_rows = conn.execute(
                f"""SELECT ro.run_id, r.status
                    FROM {_S}.run_owners AS ro
                    LEFT JOIN {_S}.runs AS r ON r.run_id = ro.run_id
                    WHERE ro.tenant_id = %s AND ro.principal_id = %s AND ro.session_id = %s
                    FOR UPDATE OF ro""",
                (tenant_id, principal_id, session_id),
            ).fetchall()
            if not owner_rows:
                return ()
            for row in owner_rows:
                status = row["status"]
                if status is not None and str(status) not in _TERMINAL_STATUS_VALUES:
                    return ()
            run_ids = tuple(str(r["run_id"]) for r in owner_rows)
            placeholders = ", ".join("%s" for _ in run_ids)
            conn.execute(
                f"DELETE FROM {_S}.tool_result_artifacts WHERE run_id IN ({placeholders})",
                run_ids,
            )
            conn.execute(
                f"DELETE FROM {_S}.task_queries WHERE run_id IN ({placeholders})",
                run_ids,
            )
            conn.execute(
                f"DELETE FROM {_S}.session_slots "
                "WHERE tenant_id = %s AND principal_id = %s AND session_id = %s",
                (tenant_id, principal_id, session_id),
            )
            conn.execute(
                f"DELETE FROM {_S}.run_admissions "
                "WHERE tenant_id = %s AND principal_id = %s AND session_id = %s",
                (tenant_id, principal_id, session_id),
            )
            conn.execute(
                f"DELETE FROM {_S}.session_admissions_v2 WHERE run_id IN ({placeholders})",
                run_ids,
            )
            conn.execute(
                f"DELETE FROM {_S}.run_state_outbox "
                "WHERE tenant_id = %s AND principal_id = %s AND session_id = %s",
                (tenant_id, principal_id, session_id),
            )
            conn.execute(f"DELETE FROM {_S}.runs WHERE run_id IN ({placeholders})", run_ids)
            conn.execute(f"DELETE FROM {_S}.run_owners WHERE run_id IN ({placeholders})", run_ids)
            return run_ids

    async def prune_orphans(self, *, older_than_seconds: float = 86_400.0) -> int:
        return await self._run(self._prune_orphans_sync, older_than_seconds=older_than_seconds)

    def _prune_orphans_sync(self, *, older_than_seconds: float) -> int:
        cutoff = _utc_cutoff(older_than_seconds)
        with self._pool.transaction() as conn:
            cursor = conn.execute(
                f"""DELETE FROM {_S}.tool_result_artifacts
                    WHERE created_at < %s
                      AND run_id NOT IN (SELECT run_id FROM {_S}.runs)""",
                (cutoff,),
            )
            return int(cursor.rowcount)

    # -- Results & Continuations --------------------------------------------

    async def load_run_result(self, run_id: str) -> RunResult | None:
        return await self._run(self._load_run_result_sync, run_id)

    def _load_run_result_sync(self, run_id: str) -> RunResult | None:
        with self._pool.transaction() as conn:
            row = conn.execute(
                f"SELECT result_json FROM {_S}.run_results WHERE run_id = %s",
                (run_id,),
            ).fetchone()
            return None if row is None else RunResult.from_dict(_object(str(row["result_json"])))

    async def load_final_answer(self, run_id: str) -> FinalAnswer | None:
        return await self._run(self._load_final_answer_sync, run_id)

    def _load_final_answer_sync(self, run_id: str) -> FinalAnswer | None:
        with self._pool.transaction() as conn:
            row = conn.execute(
                f"SELECT final_answer_json FROM {_S}.run_results WHERE run_id = %s",
                (run_id,),
            ).fetchone()
            if row is None or row["final_answer_json"] is None:
                return None
            return FinalAnswer.from_dict(_object(str(row["final_answer_json"])))

    async def load_latest_provider_continuation(
        self, run_id: str
    ) -> ProviderContinuationRecord | None:
        return await self._run(self._load_latest_continuation_sync, run_id)

    def _load_latest_continuation_sync(self, run_id: str) -> ProviderContinuationRecord | None:
        with self._pool.transaction() as conn:
            row = conn.execute(
                f"""SELECT run_id, model_call_id, ref, provider_id, protocol,
                           payload_json, tool_call_ids_json, payload_digest
                    FROM {_S}.provider_continuations
                    WHERE run_id = %s ORDER BY model_call_id DESC LIMIT 1""",
                (run_id,),
            ).fetchone()
            if row is None:
                return None
            return ProviderContinuationRecord(
                run_id=str(row["run_id"]),
                model_call_id=str(row["model_call_id"]),
                continuation=ProviderContinuation(
                    ref=str(row["ref"]),
                    provider_id=str(row["provider_id"]),
                    protocol=str(row["protocol"]),
                    payload=_object(str(row["payload_json"])),
                    tool_call_ids=tuple(json.loads(str(row["tool_call_ids_json"]))),
                    payload_digest=str(row["payload_digest"]),
                ),
            )

    # -- Command Receipts ---------------------------------------------------

    async def load_cancel_receipt(self, command_id: str) -> CancelCommandReceipt | None:
        return await self._run(
            self._load_receipt_sync, "cancel_receipts", command_id, CancelCommandReceipt
        )

    async def has_cancel_receipt(self, run_id: str) -> bool:
        return await self._run(self._has_cancel_receipt_sync, run_id)

    def _has_cancel_receipt_sync(self, run_id: str) -> bool:
        with self._pool.transaction() as conn:
            row = conn.execute(
                f"SELECT 1 FROM {_S}.cancel_receipts WHERE run_id = %s LIMIT 1",
                (run_id,),
            ).fetchone()
            return row is not None

    async def save_cancel_receipt(self, receipt: CancelCommandReceipt) -> CancelCommandReceipt:
        return await self._run(
            self._save_receipt_sync, "cancel_receipts", receipt, CancelCommandReceipt
        )

    async def load_pause_receipt(self, command_id: str) -> PauseCommandReceipt | None:
        return await self._run(
            self._load_receipt_sync, "pause_command_receipts", command_id, PauseCommandReceipt
        )

    async def save_pause_receipt(self, receipt: PauseCommandReceipt) -> PauseCommandReceipt:
        return await self._run(
            self._save_receipt_sync, "pause_command_receipts", receipt, PauseCommandReceipt
        )

    def _load_receipt_sync(self, table: str, command_id: str, cls: Any) -> Any:
        with self._pool.transaction() as conn:
            row = conn.execute(
                f"SELECT receipt_json FROM {_S}.{table} WHERE command_id = %s",
                (command_id,),
            ).fetchone()
            return None if row is None else cls.from_dict(_object(str(row["receipt_json"])))

    def _save_receipt_sync(self, table: str, receipt: Any, cls: Any) -> Any:
        with self._pool.transaction() as conn:
            conn.execute(
                f"""INSERT INTO {_S}.{table}(command_id, command_digest, run_id, receipt_json)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (command_id) DO NOTHING""",
                (
                    receipt.command_id,
                    receipt.command_digest,
                    receipt.run_id,
                    _json(receipt.to_dict()),
                ),
            )
            row = conn.execute(
                f"SELECT command_digest, receipt_json FROM {_S}.{table} WHERE command_id = %s",
                (receipt.command_id,),
            ).fetchone()
            if str(row["command_digest"]) != receipt.command_digest:
                raise JournalError(f"command {receipt.command_id!r} digest conflict")
            return cls.from_dict(_object(str(row["receipt_json"])))

    async def load_resume_receipt(self, command_id: str) -> ResumeCommandReceipt | None:
        return await self._run(
            self._load_receipt_sync, "resume_command_receipts", command_id, ResumeCommandReceipt
        )

    async def claim_resume_receipt(
        self, receipt: ResumeCommandReceipt
    ) -> tuple[ResumeCommandReceipt, bool]:
        return await self._run(self._claim_resume_receipt_sync, receipt)

    def _claim_resume_receipt_sync(
        self, receipt: ResumeCommandReceipt
    ) -> tuple[ResumeCommandReceipt, bool]:
        with self._pool.transaction() as conn:
            inserted = conn.execute(
                f"""INSERT INTO {_S}.resume_command_receipts(
                        command_id, command_digest, run_id, receipt_json
                    ) VALUES (%s, %s, %s, %s)
                    ON CONFLICT (command_id) DO NOTHING""",
                (
                    receipt.command_id,
                    receipt.command_digest,
                    receipt.run_id,
                    _json(receipt.to_dict()),
                ),
            ).rowcount
            row = conn.execute(
                f"SELECT command_digest, receipt_json FROM {_S}.resume_command_receipts "
                "WHERE command_id = %s",
                (receipt.command_id,),
            ).fetchone()
            if str(row["command_digest"]) != receipt.command_digest:
                raise JournalError(f"resume command {receipt.command_id!r} digest conflict")
            return ResumeCommandReceipt.from_dict(_object(str(row["receipt_json"]))), bool(inserted)

    async def complete_resume_receipt(self, receipt: ResumeCommandReceipt) -> ResumeCommandReceipt:
        return await self._run(self._complete_resume_receipt_sync, receipt)

    def _complete_resume_receipt_sync(self, receipt: ResumeCommandReceipt) -> ResumeCommandReceipt:
        with self._pool.transaction() as conn:
            conn.execute(
                f"""UPDATE {_S}.resume_command_receipts
                    SET receipt_json = %s
                    WHERE command_id = %s AND command_digest = %s""",
                (_json(receipt.to_dict()), receipt.command_id, receipt.command_digest),
            )
            return receipt

    # -- Approvals & Questions ----------------------------------------------

    async def load_approval(self, approval_id: str) -> ApprovalRequest | None:
        return await self._run(self._load_approval_sync, approval_id)

    def _load_approval_sync(self, approval_id: str) -> ApprovalRequest | None:
        with self._pool.transaction() as conn:
            row = conn.execute(
                f"SELECT approval_json FROM {_S}.approvals WHERE approval_id = %s",
                (approval_id,),
            ).fetchone()
            return None if row is None else decode_approval(_object(str(row["approval_json"])))

    async def load_approval_receipt(self, command_id: str) -> ApprovalCommandReceipt | None:
        return await self._run(self._load_approval_receipt_sync, command_id)

    def _load_approval_receipt_sync(self, command_id: str) -> ApprovalCommandReceipt | None:
        with self._pool.transaction() as conn:
            row = conn.execute(
                f"SELECT receipt_json FROM {_S}.approval_command_receipts WHERE command_id = %s",
                (command_id,),
            ).fetchone()
            return (
                None if row is None else decode_approval_receipt(_object(str(row["receipt_json"])))
            )

    async def commit_approval_resolution(
        self,
        *,
        expected_state_version: int,
        expected: ApprovalRequest,
        updated: ApprovalRequest,
        receipt: ApprovalCommandReceipt,
    ) -> ApprovalCommandReceipt:
        return await self._run(
            self._commit_approval_resolution_sync,
            expected_state_version=expected_state_version,
            expected=expected,
            updated=updated,
            receipt=receipt,
        )

    def _commit_approval_resolution_sync(
        self,
        *,
        expected_state_version: int,
        expected: ApprovalRequest,
        updated: ApprovalRequest,
        receipt: ApprovalCommandReceipt,
    ) -> ApprovalCommandReceipt:
        with self._pool.transaction() as conn:
            existing_receipt = conn.execute(
                f"SELECT command_digest, receipt_json FROM {_S}.approval_command_receipts "
                "WHERE command_id = %s",
                (receipt.command_id,),
            ).fetchone()
            if existing_receipt is not None:
                found = decode_approval_receipt(str(existing_receipt["receipt_json"]))
                validate_approval_replay(found, receipt)
                return found
            run_row = conn.execute(
                f"SELECT state_version FROM {_S}.runs WHERE run_id = %s FOR UPDATE",
                (expected.run_id,),
            ).fetchone()
            if run_row is None or int(run_row["state_version"]) != expected_state_version:
                raise JournalError("run state version changed before approval commit")
            app_row = conn.execute(
                f"SELECT approval_json FROM {_S}.approvals WHERE approval_id = %s FOR UPDATE",
                (expected.approval_id,),
            ).fetchone()
            if app_row is None:
                raise JournalError(f"unknown approval {expected.approval_id!r}")
            validate_approval_update(expected, updated, receipt)
            _store_approval_pg(conn, updated)
            conn.execute(
                f"""INSERT INTO {_S}.approval_command_receipts(
                        command_id, approval_id, command_digest, receipt_json
                    ) VALUES (%s, %s, %s, %s)""",
                (
                    receipt.command_id,
                    receipt.approval_id,
                    receipt.command_digest,
                    encode_approval_receipt(receipt),
                ),
            )
            return receipt

    async def load_question(self, question_id: str) -> AskUserQuestion | None:
        return await self._run(self._load_question_sync, question_id)

    def _load_question_sync(self, question_id: str) -> AskUserQuestion | None:
        with self._pool.transaction() as conn:
            row = conn.execute(
                f"SELECT question_json FROM {_S}.questions WHERE question_id = %s",
                (question_id,),
            ).fetchone()
            return (
                None
                if row is None
                else AskUserQuestion.from_dict(_object(str(row["question_json"])))
            )

    async def load_user_input_receipt(self, command_id: str) -> UserInputCommandReceipt | None:
        return await self._run(self._load_user_input_receipt_sync, command_id)

    def _load_user_input_receipt_sync(self, command_id: str) -> UserInputCommandReceipt | None:
        with self._pool.transaction() as conn:
            row = conn.execute(
                f"SELECT receipt_json FROM {_S}.user_input_command_receipts WHERE command_id = %s",
                (command_id,),
            ).fetchone()
            return (
                None
                if row is None
                else UserInputCommandReceipt.from_dict(_object(str(row["receipt_json"])))
            )

    async def commit_user_input(
        self,
        *,
        commit: JournalCommit,
        fact: LoopFactRecord,
    ) -> tuple[CommitResult, LoopFactRecord]:
        return await self._run(self._commit_user_input_sync, commit=commit, fact=fact)

    def _commit_user_input_sync(
        self, *, commit: JournalCommit, fact: LoopFactRecord
    ) -> tuple[CommitResult, LoopFactRecord]:
        if commit.question is None or commit.user_input_receipt is None:
            raise JournalError("commit_user_input requires a question and its receipt")
        receipt = commit.user_input_receipt
        if receipt.status is not QuestionStatus.ANSWERED:
            raise JournalError("commit_user_input requires an answered question receipt")
        with self._pool.transaction() as conn:
            conn.execute(
                f"SELECT 1 FROM {_S}.runs WHERE run_id = %s FOR UPDATE",
                (commit.run_id,),
            )
            replay_row = conn.execute(
                f"""SELECT command_digest, receipt_json
                    FROM {_S}.user_input_command_receipts WHERE command_id = %s""",
                (receipt.command_id,),
            ).fetchone()
            if replay_row is not None:
                previous = UserInputCommandReceipt.from_dict(
                    _object(str(replay_row["receipt_json"]))
                )
                if (
                    previous.command_digest != str(replay_row["command_digest"])
                    or previous.command_digest != receipt.command_digest
                    or previous.run_id != receipt.run_id
                    or previous.question_id != receipt.question_id
                ):
                    raise JournalError("user-input command was reused with different content")
                state_row = conn.execute(
                    f"SELECT state_version, state_json FROM {_S}.runs WHERE run_id = %s",
                    (commit.run_id,),
                ).fetchone()
                fact_row = conn.execute(
                    f"SELECT fact_json FROM {_S}.loop_facts WHERE run_id = %s AND fact_id = %s",
                    (fact.run_id, fact.fact_id),
                ).fetchone()
                if state_row is None or fact_row is None:
                    raise JournalError("replayed user-input command has no committed result")
                stored_state = RunState.from_dict(_object(str(state_row["state_json"])))
                stored = CommitResult(
                    run_id=commit.run_id,
                    state_version=int(state_row["state_version"]),
                    last_durable_sequence=stored_state.last_durable_sequence,
                    events_accepted=0,
                )
                stored_fact = LoopFactRecord.from_dict(_object(str(fact_row["fact_json"])))
                return stored, stored_fact
            existing_fact = conn.execute(
                f"SELECT fact_digest, fact_json FROM {_S}.loop_facts "
                "WHERE run_id = %s AND fact_id = %s",
                (fact.run_id, fact.fact_id),
            ).fetchone()
            if existing_fact is not None:
                if str(existing_fact["fact_digest"]) != fact.fact_digest:
                    raise JournalError(f"fact {fact.fact_id!r} digest conflict")
                stored_fact = LoopFactRecord.from_dict(_object(str(existing_fact["fact_json"])))
            else:
                seq_row = conn.execute(
                    f"SELECT COALESCE(MAX(fact_sequence), 0) + 1 AS next_seq "
                    f"FROM {_S}.loop_facts WHERE run_id = %s",
                    (fact.run_id,),
                ).fetchone()
                stored_fact = replace(fact, fact_sequence=int(seq_row["next_seq"]))
                conn.execute(
                    f"""INSERT INTO {_S}.loop_facts(
                            run_id, fact_sequence, fact_id, fact_type, fact_digest, fact_json
                        ) VALUES (%s, %s, %s, %s, %s, %s)""",
                    (
                        stored_fact.run_id,
                        stored_fact.fact_sequence,
                        stored_fact.fact_id,
                        stored_fact.fact_type,
                        stored_fact.fact_digest,
                        _json(stored_fact.to_dict()),
                    ),
                )
            # Commit run state & checkpoint AFTER loop_facts so validate_journal_commit
            # sees the new accepted_fact_cursor within the same atomic transaction.
            result = self._commit_in_tx(conn, commit)
            return result, stored_fact

    async def save_user_input_receipt(
        self,
        receipt: UserInputCommandReceipt,
        *,
        question: AskUserQuestion | None = None,
    ) -> UserInputCommandReceipt:
        return await self._run(self._save_user_input_receipt_sync, receipt, question=question)

    def _save_user_input_receipt_sync(
        self, receipt: UserInputCommandReceipt, *, question: AskUserQuestion | None
    ) -> UserInputCommandReceipt:
        with self._pool.transaction() as conn:
            if question is not None and question.status is not QuestionStatus.PENDING:
                conn.execute(
                    f"""UPDATE {_S}.questions SET question_json = %s WHERE question_id = %s""",
                    (_json(question.to_dict()), question.question_id),
                )
            conn.execute(
                f"""INSERT INTO {_S}.user_input_command_receipts(
                        command_id, question_id, command_digest, receipt_json
                    ) VALUES (%s, %s, %s, %s)
                    ON CONFLICT (command_id) DO NOTHING""",
                (
                    receipt.command_id,
                    receipt.question_id,
                    receipt.command_digest,
                    _json(receipt.to_dict()),
                ),
            )
            return receipt

    # -- RunAdmissionPort ---------------------------------------------------

    async def reserve(self, command: CreateRunCommand, *, run_id: str) -> AdmissionReservation:
        return await self._run(self._reserve_admission_sync, command, run_id=run_id)

    def _reserve_admission_sync(
        self, command: CreateRunCommand, *, run_id: str
    ) -> AdmissionReservation:
        actor = command.actor
        request = command.request
        session_id = actor.require_session_id()
        request_scope = (actor.tenant_id, actor.principal_id, session_id)
        slot_scope = (actor.tenant_id, actor.owner_ref, session_id)
        digest = admission_request_fingerprint(request, actor)
        with self._pool.transaction() as conn:
            conn.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                (f"session_slot:{actor.tenant_id}:{actor.owner_ref}:{session_id}",),
            )
            deleting = conn.execute(
                f"""SELECT 1 FROM {_S}.session_deletions
                    WHERE tenant_id = %s AND principal_id = %s AND session_id = %s""",
                slot_scope,
            ).fetchone()
            if deleting is not None:
                raise SessionBusy(f"session {session_id!r} is being deleted")
            existing = conn.execute(
                f"""SELECT request_digest, run_id FROM {_S}.run_admissions
                    WHERE tenant_id = %s AND principal_id = %s
                      AND session_id = %s AND request_id = %s""",
                (*request_scope, command.command_id),
            ).fetchone()
            if existing is not None:
                if str(existing["request_digest"]) != digest:
                    raise IdempotencyConflict(
                        "same client_request_id was used with a different request"
                    )
                existing_run_id = str(existing["run_id"])
                existing_state = conn.execute(
                    f"SELECT status FROM {_S}.runs WHERE run_id = %s",
                    (existing_run_id,),
                ).fetchone()
                admission_state = conn.execute(
                    f"SELECT phase FROM {_S}.session_admissions_v2 WHERE run_id = %s",
                    (existing_run_id,),
                ).fetchone()
                if existing_state is None and admission_state is None:
                    raise AdmissionUnavailable(
                        "legacy admission has no frozen history and cannot be replayed safely"
                    )
                if (
                    admission_state is not None
                    and str(admission_state["phase"]) == AdmissionPhase.ADMISSION_FAILED.value
                ):
                    return AdmissionReservation(run_id=existing_run_id, created=False)
                if (
                    existing_state is None
                    or str(existing_state["status"]) not in _TERMINAL_STATUS_VALUES
                ):
                    slot = conn.execute(
                        f"""SELECT active_run_id FROM {_S}.session_slots
                            WHERE tenant_id = %s AND principal_id = %s AND session_id = %s
                            FOR UPDATE""",
                        slot_scope,
                    ).fetchone()
                    if slot is not None and str(slot["active_run_id"]) != existing_run_id:
                        other_state = conn.execute(
                            f"SELECT status FROM {_S}.runs WHERE run_id = %s",
                            (str(slot["active_run_id"]),),
                        ).fetchone()
                        other_status = None if other_state is None else str(other_state["status"])
                        if other_status not in _TERMINAL_STATUS_VALUES:
                            raise SessionBusy(f"session {session_id!r} already has an active run")
                        conn.execute(
                            f"""DELETE FROM {_S}.session_slots
                                WHERE tenant_id = %s AND principal_id = %s AND session_id = %s""",
                            slot_scope,
                        )
                        slot = None
                    if slot is None:
                        conn.execute(
                            f"""INSERT INTO {_S}.session_slots(
                                    tenant_id, principal_id, session_id, active_run_id
                                ) VALUES (%s, %s, %s, %s)""",
                            (*slot_scope, existing_run_id),
                        )
                return AdmissionReservation(run_id=existing_run_id, created=False)
            slot = conn.execute(
                f"""SELECT active_run_id FROM {_S}.session_slots
                    WHERE tenant_id = %s AND principal_id = %s AND session_id = %s
                    FOR UPDATE""",
                slot_scope,
            ).fetchone()
            if slot is not None:
                active_run_id = str(slot["active_run_id"])
                state_row = conn.execute(
                    f"SELECT status FROM {_S}.runs WHERE run_id = %s",
                    (active_run_id,),
                ).fetchone()
                status = None if state_row is None else str(state_row["status"])
                if status not in _TERMINAL_STATUS_VALUES:
                    raise SessionBusy(
                        f"session {session_id!r} already has active run {active_run_id!r}"
                    )
                conn.execute(
                    f"""DELETE FROM {_S}.session_slots
                        WHERE tenant_id = %s AND principal_id = %s AND session_id = %s""",
                    slot_scope,
                )
            conn.execute(
                f"""INSERT INTO {_S}.run_owners(
                        run_id, tenant_id, principal_id, session_id,
                        principal_kind, authorization_subject_ref, delegation_ref
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s)""",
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
            conn.execute(
                f"""INSERT INTO {_S}.run_admissions(
                        tenant_id, principal_id, session_id, request_id,
                        request_digest, run_id, request_json
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                (
                    *request_scope,
                    command.command_id,
                    digest,
                    run_id,
                    _json(request.to_dict()),
                ),
            )
            conn.execute(
                f"""INSERT INTO {_S}.session_slots(
                        tenant_id, principal_id, session_id, active_run_id
                    ) VALUES (%s, %s, %s, %s)""",
                (*slot_scope, run_id),
            )
            conn.execute(
                f"""INSERT INTO {_S}.session_admissions_v2(
                        run_id, phase, history_version, history_refs_json, failure_code
                    ) VALUES (%s, %s, NULL, NULL, NULL)""",
                (run_id, AdmissionPhase.RESERVED.value),
            )
            return AdmissionReservation(run_id=run_id, created=True)

    async def begin_session_delete(self, actor: CommandActor) -> None:
        await self._run(self._begin_session_delete_sync, actor)

    def _begin_session_delete_sync(self, actor: CommandActor) -> None:
        session_id = actor.require_session_id()
        scope = (actor.tenant_id, actor.owner_ref, session_id)
        with self._pool.transaction() as conn:
            conn.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                (f"session_slot:{actor.tenant_id}:{actor.owner_ref}:{session_id}",),
            )
            slot = conn.execute(
                f"""SELECT active_run_id FROM {_S}.session_slots
                    WHERE tenant_id = %s AND principal_id = %s AND session_id = %s
                    FOR UPDATE""",
                scope,
            ).fetchone()
            if slot is not None:
                state = conn.execute(
                    f"SELECT status FROM {_S}.runs WHERE run_id = %s",
                    (str(slot["active_run_id"]),),
                ).fetchone()
                if state is None or str(state["status"]) not in _TERMINAL_STATUS_VALUES:
                    raise SessionBusy(f"session {session_id!r} already has an active run")
                conn.execute(
                    f"""DELETE FROM {_S}.session_slots
                        WHERE tenant_id = %s AND principal_id = %s AND session_id = %s""",
                    scope,
                )
            conn.execute(
                f"""INSERT INTO {_S}.session_deletions(tenant_id, principal_id, session_id)
                    VALUES (%s, %s, %s)
                    ON CONFLICT DO NOTHING""",
                scope,
            )

    async def end_session_delete(self, actor: CommandActor) -> None:
        await self._run(self._end_session_delete_sync, actor)

    def _end_session_delete_sync(self, actor: CommandActor) -> None:
        with self._pool.transaction() as conn:
            conn.execute(
                f"""DELETE FROM {_S}.session_deletions
                    WHERE tenant_id = %s AND principal_id = %s AND session_id = %s""",
                (actor.tenant_id, actor.owner_ref, actor.require_session_id()),
            )

    async def get_admission(self, run_id: str) -> AdmissionState | None:
        return await self._run(self._get_admission_sync, run_id)

    def _get_admission_sync(self, run_id: str) -> AdmissionState | None:
        with self._pool.transaction() as conn:
            row = conn.execute(
                f"""SELECT phase, history_version, history_refs_json, failure_code
                    FROM {_S}.session_admissions_v2 WHERE run_id = %s""",
                (run_id,),
            ).fetchone()
            if row is None:
                return None
            return AdmissionState(
                run_id=run_id,
                phase=AdmissionPhase(str(row["phase"])),
                history_version=(
                    None if row["history_version"] is None else int(row["history_version"])
                ),
                history_refs=(
                    ()
                    if row["history_refs_json"] is None
                    else tuple(json.loads(str(row["history_refs_json"])))
                ),
                failure_code=None if row["failure_code"] is None else str(row["failure_code"]),
            )

    async def freeze_history(
        self, run_id: str, *, history_version: int, history_refs: tuple[str, ...]
    ) -> AdmissionState:
        return await self._run(
            self._freeze_history_sync,
            run_id,
            history_version=history_version,
            history_refs=history_refs,
        )

    def _freeze_history_sync(
        self, run_id: str, *, history_version: int, history_refs: tuple[str, ...]
    ) -> AdmissionState:
        with self._pool.transaction() as conn:
            row = conn.execute(
                f"""SELECT phase, history_version, history_refs_json, failure_code
                    FROM {_S}.session_admissions_v2 WHERE run_id = %s FOR UPDATE""",
                (run_id,),
            ).fetchone()
            if row is None:
                raise AdmissionUnavailable(f"admission {run_id!r} has no v2 history record")
            if row["history_version"] is not None:
                stored_refs = (
                    ()
                    if row["history_refs_json"] is None
                    else tuple(json.loads(str(row["history_refs_json"])))
                )
                if (int(row["history_version"]), stored_refs) != (history_version, history_refs):
                    raise IdempotencyConflict("admission history snapshot cannot be changed")
                return AdmissionState(
                    run_id=run_id,
                    phase=AdmissionPhase(str(row["phase"])),
                    history_version=int(row["history_version"]),
                    history_refs=stored_refs,
                    failure_code=None if row["failure_code"] is None else str(row["failure_code"]),
                )
            if AdmissionPhase(str(row["phase"])) is not AdmissionPhase.RESERVED:
                raise IdempotencyConflict("admission history must freeze before user recording")
            conn.execute(
                f"""UPDATE {_S}.session_admissions_v2
                    SET history_version = %s, history_refs_json = %s
                    WHERE run_id = %s""",
                (history_version, _json(list(history_refs)), run_id),
            )
            return AdmissionState(
                run_id=run_id,
                phase=AdmissionPhase(str(row["phase"])),
                history_version=history_version,
                history_refs=history_refs,
                failure_code=None if row["failure_code"] is None else str(row["failure_code"]),
            )

    async def mark_user_recorded(self, run_id: str) -> None:
        await self._run(self._mark_user_recorded_sync, run_id)

    def _mark_user_recorded_sync(self, run_id: str) -> None:
        with self._pool.transaction() as conn:
            row = conn.execute(
                f"""SELECT phase, history_version FROM {_S}.session_admissions_v2
                    WHERE run_id = %s FOR UPDATE""",
                (run_id,),
            ).fetchone()
            if row is None:
                raise AdmissionUnavailable(f"admission {run_id!r} has no v2 state")
            phase = AdmissionPhase(str(row["phase"]))
            if phase in {AdmissionPhase.USER_RECORDED, AdmissionPhase.RUN_CREATED}:
                return
            if phase is not AdmissionPhase.RESERVED or row["history_version"] is None:
                raise IdempotencyConflict("user entry requires a frozen admission history")
            conn.execute(
                f"""UPDATE {_S}.session_admissions_v2
                    SET phase = %s WHERE run_id = %s""",
                (AdmissionPhase.USER_RECORDED.value, run_id),
            )

    async def mark_admission_failed(self, run_id: str, *, failure_code: str) -> None:
        await self._run(self._mark_admission_failed_sync, run_id, failure_code=failure_code)

    def _mark_admission_failed_sync(self, run_id: str, *, failure_code: str) -> None:
        with self._pool.transaction() as conn:
            row = conn.execute(
                f"SELECT phase FROM {_S}.session_admissions_v2 WHERE run_id = %s FOR UPDATE",
                (run_id,),
            ).fetchone()
            if row is None:
                owner = conn.execute(
                    f"SELECT 1 FROM {_S}.run_owners WHERE run_id = %s",
                    (run_id,),
                ).fetchone()
                if owner is None:
                    raise AdmissionUnavailable(f"admission {run_id!r} has no owner record")
                conn.execute(
                    f"""INSERT INTO {_S}.session_admissions_v2(
                            run_id, phase, history_version, history_refs_json, failure_code
                        ) VALUES (%s, %s, NULL, NULL, %s)""",
                    (run_id, AdmissionPhase.ADMISSION_FAILED.value, failure_code),
                )
                conn.execute(f"DELETE FROM {_S}.session_slots WHERE active_run_id = %s", (run_id,))
            elif AdmissionPhase(str(row["phase"])) is not AdmissionPhase.RUN_CREATED:
                conn.execute(
                    f"""UPDATE {_S}.session_admissions_v2
                        SET phase = %s, failure_code = %s WHERE run_id = %s""",
                    (AdmissionPhase.ADMISSION_FAILED.value, failure_code, run_id),
                )
                conn.execute(f"DELETE FROM {_S}.session_slots WHERE active_run_id = %s", (run_id,))

    async def complete(
        self,
        actor: CommandActor,
        *,
        run_id: str,
        terminal: bool,
        run_missing: bool,
    ) -> None:
        await self._run(
            self._complete_admission_sync,
            actor,
            run_id=run_id,
            terminal=terminal,
            run_missing=run_missing,
        )

    def _complete_admission_sync(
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
        with self._pool.transaction() as conn:
            row = conn.execute(
                f"SELECT phase FROM {_S}.session_admissions_v2 WHERE run_id = %s FOR UPDATE",
                (run_id,),
            ).fetchone()
            if row is None:
                return
            slot = conn.execute(
                f"""SELECT active_run_id FROM {_S}.session_slots
                    WHERE tenant_id = %s AND principal_id = %s AND session_id = %s
                    FOR UPDATE""",
                (actor.tenant_id, actor.owner_ref, session_id),
            ).fetchone()
            slot_held = slot is not None and str(slot["active_run_id"]) == run_id
            if str(row["phase"]) in {
                AdmissionPhase.RUN_CREATED.value,
                AdmissionPhase.ADMISSION_FAILED.value,
            } and not (terminal and slot_held):
                return
            conn.execute(
                f"""UPDATE {_S}.session_admissions_v2
                    SET phase = %s WHERE run_id = %s AND phase <> %s""",
                (
                    AdmissionPhase.RUN_CREATED.value,
                    run_id,
                    AdmissionPhase.ADMISSION_FAILED.value,
                ),
            )
            if terminal:
                conn.execute(
                    f"""DELETE FROM {_S}.session_slots
                        WHERE tenant_id = %s AND principal_id = %s
                          AND session_id = %s AND active_run_id = %s""",
                    (actor.tenant_id, actor.owner_ref, session_id, run_id),
                )

    # -- Owner / Run queries ------------------------------------------------

    async def owner_for_run(self, run_id: str) -> CommandActor | None:
        return await self._run(self._owner_for_run_sync, run_id)

    def _owner_for_run_sync(self, run_id: str) -> CommandActor | None:
        with self._pool.transaction() as conn:
            row = conn.execute(
                f"SELECT * FROM {_S}.run_owners WHERE run_id = %s",
                (run_id,),
            ).fetchone()
            return None if row is None else _actor_from_row(row)

    async def owners_for_runs(self, run_ids: tuple[str, ...]) -> Mapping[str, CommandActor]:
        return await self._run(self._owners_for_runs_sync, run_ids)

    def _owners_for_runs_sync(self, run_ids: tuple[str, ...]) -> Mapping[str, CommandActor]:
        if not run_ids:
            return {}
        placeholders = ", ".join("%s" for _ in run_ids)
        with self._pool.transaction() as conn:
            rows = conn.execute(
                f"SELECT * FROM {_S}.run_owners WHERE run_id IN ({placeholders})",
                run_ids,
            ).fetchall()
            return {str(r["run_id"]): _actor_from_row(r) for r in rows}

    async def unfinished_run_owners_for_owner(
        self,
        *,
        tenant_id: str,
        owner_ref: str,
    ) -> Mapping[str, CommandActor]:
        return await self._run(
            self._unfinished_run_owners_for_owner_sync,
            tenant_id,
            owner_ref,
        )

    def _unfinished_run_owners_for_owner_sync(
        self,
        tenant_id: str,
        owner_ref: str,
    ) -> Mapping[str, CommandActor]:
        placeholders = ", ".join("%s" for _ in _TERMINAL_STATUS_VALUES)
        with self._pool.transaction() as conn:
            rows = conn.execute(
                f"""SELECT o.run_id, o.tenant_id, o.principal_id, o.session_id,
                           o.principal_kind, o.authorization_subject_ref, o.delegation_ref
                    FROM {_S}.run_owners AS o
                    JOIN {_S}.runs AS r ON r.run_id = o.run_id
                    WHERE o.tenant_id = %s
                      AND COALESCE(o.authorization_subject_ref, o.principal_id) = %s
                      AND r.status NOT IN ({placeholders})
                    ORDER BY r.updated_at ASC NULLS LAST, r.run_id ASC""",
                (tenant_id, owner_ref, *_TERMINAL_STATUS_VALUES),
            ).fetchall()
            return {str(r["run_id"]): _actor_from_row(r) for r in rows}

    async def load_runs(self, run_ids: tuple[str, ...]) -> Mapping[str, RunState]:
        return await self._run(self._load_runs_sync, run_ids)

    def _load_runs_sync(self, run_ids: tuple[str, ...]) -> Mapping[str, RunState]:
        if not run_ids:
            return {}
        placeholders = ", ".join("%s" for _ in run_ids)
        with self._pool.transaction() as conn:
            rows = conn.execute(
                f"SELECT run_id, state_json FROM {_S}.runs WHERE run_id IN ({placeholders})",
                run_ids,
            ).fetchall()
            return {
                str(r["run_id"]): RunState.from_dict(_object(str(r["state_json"]))) for r in rows
            }

    async def client_request_id_for_run(self, run_id: str) -> str | None:
        return await self._run(self._client_request_id_for_run_sync, run_id)

    def _client_request_id_for_run_sync(self, run_id: str) -> str | None:
        with self._pool.transaction() as conn:
            row = conn.execute(
                f"SELECT request_id FROM {_S}.run_admissions WHERE run_id = %s LIMIT 1",
                (run_id,),
            ).fetchone()
            return None if row is None else str(row["request_id"])

    async def client_request_ids_for_runs(self, run_ids: tuple[str, ...]) -> Mapping[str, str]:
        return await self._run(self._client_request_ids_for_runs_sync, run_ids)

    def _client_request_ids_for_runs_sync(self, run_ids: tuple[str, ...]) -> Mapping[str, str]:
        ids = tuple(dict.fromkeys(run_ids))
        if not ids:
            return {}
        placeholders = ", ".join("%s" for _ in ids)
        with self._pool.transaction() as conn:
            rows = conn.execute(
                f"""SELECT run_id, request_id FROM {_S}.run_admissions
                    WHERE run_id IN ({placeholders})""",
                ids,
            ).fetchall()
            return {str(r["run_id"]): str(r["request_id"]) for r in rows}

    async def request_for_run(self, run_id: str) -> RunRequest | None:
        return await self._run(self._request_for_run_sync, run_id)

    def _request_for_run_sync(self, run_id: str) -> RunRequest | None:
        with self._pool.transaction() as conn:
            row = conn.execute(
                f"SELECT request_json FROM {_S}.run_admissions WHERE run_id = %s LIMIT 1",
                (run_id,),
            ).fetchone()
            if row is None or row["request_json"] is None:
                return None
            return RunRequest.from_dict(_object(str(row["request_json"])))

    async def verify_request(
        self,
        run_id: str,
        request: RunRequest,
        actor: CommandActor,
    ) -> None:
        await self._run(self._verify_request_sync, run_id, request, actor)

    def _verify_request_sync(
        self,
        run_id: str,
        request: RunRequest,
        actor: CommandActor,
    ) -> None:
        digest = admission_request_fingerprint(request, actor)
        with self._pool.transaction() as conn:
            row = conn.execute(
                f"SELECT request_digest FROM {_S}.run_admissions WHERE run_id = %s LIMIT 1",
                (run_id,),
            ).fetchone()
            owner_row = conn.execute(
                f"SELECT * FROM {_S}.run_owners WHERE run_id = %s",
                (run_id,),
            ).fetchone()
            owner = None if owner_row is None else _actor_from_row(owner_row)
            if (
                row is None
                or owner is None
                or not owner.same_execution_identity(actor)
                or str(row["request_digest"]) != digest
            ):
                raise IdempotencyConflict("resume request does not match the admitted Run request")

    async def list_run_ids(self, actor: CommandActor) -> tuple[str, ...]:
        return await self._run(self._list_run_ids_sync, actor)

    def _list_run_ids_sync(self, actor: CommandActor) -> tuple[str, ...]:
        session_id = actor.require_session_id()
        with self._pool.transaction() as conn:
            rows = conn.execute(
                f"""SELECT admissions.run_id
                    FROM {_S}.run_admissions AS admissions
                    JOIN {_S}.run_owners AS owners ON owners.run_id = admissions.run_id
                    WHERE owners.tenant_id = %s
                      AND COALESCE(owners.authorization_subject_ref, owners.principal_id) = %s
                      AND owners.session_id = %s
                    ORDER BY admissions.run_id""",
                (actor.tenant_id, actor.owner_ref, session_id),
            ).fetchall()
            return tuple(dict.fromkeys(str(r["run_id"]) for r in rows))

    async def session_repair_snapshot(
        self, actor: CommandActor
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """Return (runs_needing_admission_repair, terminal_run_ids) in one query."""
        return await self._run(self._session_repair_snapshot_sync, actor)

    def _session_repair_snapshot_sync(
        self, actor: CommandActor
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        session_id = actor.require_session_id()
        with self._pool.transaction() as conn:
            rows = conn.execute(
                f"""SELECT admissions.run_id,
                           sa.phase AS phase,
                           sa.failure_code AS failure_code,
                           runs.status AS run_status,
                           slot.active_run_id AS active_run_id
                    FROM {_S}.run_admissions AS admissions
                    JOIN {_S}.run_owners AS owners ON owners.run_id = admissions.run_id
                    LEFT JOIN {_S}.session_admissions_v2 AS sa ON sa.run_id = admissions.run_id
                    LEFT JOIN {_S}.runs AS runs ON runs.run_id = admissions.run_id
                    LEFT JOIN {_S}.session_slots AS slot
                      ON slot.tenant_id = owners.tenant_id
                     AND slot.principal_id = COALESCE(
                         owners.authorization_subject_ref, owners.principal_id
                     )
                     AND slot.session_id = owners.session_id
                    WHERE owners.tenant_id = %s
                      AND COALESCE(owners.authorization_subject_ref, owners.principal_id) = %s
                      AND owners.session_id = %s
                    ORDER BY admissions.run_id""",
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

    async def list_unfinished_runs(self) -> tuple[RunState, ...]:
        return await self._run(self._list_unfinished_runs_sync)

    def _list_unfinished_runs_sync(self) -> tuple[RunState, ...]:
        placeholders = ", ".join("%s" for _ in _TERMINAL_STATUS_VALUES)
        with self._pool.transaction() as conn:
            rows = conn.execute(
                f"""SELECT state_json FROM {_S}.runs
                    WHERE status NOT IN ({placeholders})
                    ORDER BY updated_at ASC NULLS LAST, run_id ASC""",
                tuple(_TERMINAL_STATUS_VALUES),
            ).fetchall()
            return tuple(RunState.from_dict(_object(str(r["state_json"]))) for r in rows)

    async def list_unfinished_admissions(self) -> tuple[AdmissionState, ...]:
        return await self._run(self._list_unfinished_admissions_sync)

    def _list_unfinished_admissions_sync(self) -> tuple[AdmissionState, ...]:
        with self._pool.transaction() as conn:
            rows = conn.execute(
                f"""SELECT run_id, phase, history_version, history_refs_json, failure_code
                    FROM {_S}.session_admissions_v2
                    WHERE phase IN ('reserved', 'user_recorded')"""
            ).fetchall()
            return tuple(
                AdmissionState(
                    run_id=str(r["run_id"]),
                    phase=AdmissionPhase(str(r["phase"])),
                    history_version=(
                        None if r["history_version"] is None else int(r["history_version"])
                    ),
                    history_refs=(
                        ()
                        if r["history_refs_json"] is None
                        else tuple(json.loads(str(r["history_refs_json"])))
                    ),
                    failure_code=None if r["failure_code"] is None else str(r["failure_code"]),
                )
                for r in rows
            )

    async def count_steps(self, run_id: str) -> int:
        return await self._run(self._count_steps_sync, run_id)

    def _count_steps_sync(self, run_id: str) -> int:
        with self._pool.transaction() as conn:
            row = conn.execute(
                f"SELECT COUNT(*) AS total FROM {_S}.steps WHERE run_id = %s",
                (run_id,),
            ).fetchone()
            return int(row["total"])

    # -- Recovery & Journal Lease -------------------------------------------

    async def load_recovery_attempt(self, run_id: str) -> RecoveryAttempt | None:
        return await self._run(self._load_recovery_attempt_sync, run_id)

    def _load_recovery_attempt_sync(self, run_id: str) -> RecoveryAttempt | None:
        with self._pool.transaction() as conn:
            row = conn.execute(
                f"SELECT * FROM {_S}.recovery_attempts WHERE run_id = %s",
                (run_id,),
            ).fetchone()
            if row is None:
                return None
            return RecoveryAttempt(
                run_id=str(row["run_id"]),
                attempts=int(row["attempts"]),
                max_attempts=int(row["max_attempts"]),
                policy_version=str(row["policy_version"]),
                progress_digest=str(row["progress_digest"]),
                last_error_code=(
                    None if row["last_error_code"] is None else str(row["last_error_code"])
                ),
                updated_at=str(row["updated_at"]),
                schema_version=int(row["schema_version"]),
            )

    async def save_recovery_attempt(self, attempt: RecoveryAttempt) -> RecoveryAttempt:
        return await self._run(self._save_recovery_attempt_sync, attempt)

    def _save_recovery_attempt_sync(self, attempt: RecoveryAttempt) -> RecoveryAttempt:
        with self._pool.transaction() as conn:
            conn.execute(
                f"""INSERT INTO {_S}.recovery_attempts(
                        run_id, attempts, max_attempts, policy_version, progress_digest,
                        last_error_code, updated_at, schema_version
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (run_id) DO UPDATE SET
                        attempts = EXCLUDED.attempts,
                        max_attempts = EXCLUDED.max_attempts,
                        policy_version = EXCLUDED.policy_version,
                        progress_digest = EXCLUDED.progress_digest,
                        last_error_code = EXCLUDED.last_error_code,
                        updated_at = EXCLUDED.updated_at,
                        schema_version = EXCLUDED.schema_version""",
                (
                    attempt.run_id,
                    attempt.attempts,
                    attempt.max_attempts,
                    attempt.policy_version,
                    attempt.progress_digest,
                    attempt.last_error_code,
                    str(attempt.updated_at),
                    attempt.schema_version,
                ),
            )
            return attempt

    async def claim_journal_lease(
        self,
        owner_id: str,
        *,
        now: float,
        expires_at: float,
    ) -> JournalLease | None:
        return await self._run(
            self._claim_journal_lease_sync,
            owner_id,
            now=now,
            expires_at=expires_at,
        )

    def _claim_journal_lease_sync(
        self, owner_id: str, *, now: float, expires_at: float
    ) -> JournalLease | None:
        name = _JOURNAL_LEASE_NAME
        with self._pool.transaction() as conn:
            conn.execute(
                f"""INSERT INTO {_S}.journal_leases(name, owner_id, claimed_at, expires_at, version)
                    VALUES (%s, %s, %s, %s, 1)
                    ON CONFLICT (name) DO NOTHING""",
                (name, owner_id, now, expires_at),
            )
            row = conn.execute(
                f"SELECT * FROM {_S}.journal_leases WHERE name = %s FOR UPDATE",
                (name,),
            ).fetchone()
            if (
                str(row["owner_id"]) == owner_id
                and float(row["claimed_at"]) == now
                and int(row["version"]) == 1
            ):
                return JournalLease(
                    name=name,
                    owner_id=owner_id,
                    claimed_at=float(row["claimed_at"]),
                    expires_at=float(row["expires_at"]),
                    version=int(row["version"]),
                )
            if float(row["expires_at"]) <= now or str(row["owner_id"]) == owner_id:
                updated = conn.execute(
                    f"""UPDATE {_S}.journal_leases
                        SET owner_id = %s, claimed_at = %s, expires_at = %s, version = version + 1
                        WHERE name = %s
                        RETURNING *""",
                    (owner_id, now, expires_at, name),
                ).fetchone()
                return JournalLease(
                    name=name,
                    owner_id=str(updated["owner_id"]),
                    claimed_at=float(updated["claimed_at"]),
                    expires_at=float(updated["expires_at"]),
                    version=int(updated["version"]),
                )
            return None

    async def renew_journal_lease(
        self, lease: JournalLease, *, now: float, expires_at: float
    ) -> JournalLease | None:
        return await self._run(
            self._renew_journal_lease_sync, lease, now=now, expires_at=expires_at
        )

    def _renew_journal_lease_sync(
        self, lease: JournalLease, *, now: float, expires_at: float
    ) -> JournalLease | None:
        _ = now
        with self._pool.transaction() as conn:
            updated = conn.execute(
                f"""UPDATE {_S}.journal_leases
                    SET expires_at = %s, version = version + 1
                    WHERE name = %s AND owner_id = %s AND version = %s
                    RETURNING *""",
                (expires_at, lease.name, lease.owner_id, lease.version),
            ).fetchone()
            if updated is None:
                return None
            return JournalLease(
                name=str(updated["name"]),
                owner_id=str(updated["owner_id"]),
                claimed_at=float(updated["claimed_at"]),
                expires_at=float(updated["expires_at"]),
                version=int(updated["version"]),
            )

    async def release_journal_lease(self, lease: JournalLease) -> None:
        await self._run(self._release_journal_lease_sync, lease)

    def _release_journal_lease_sync(self, lease: JournalLease) -> None:
        with self._pool.transaction() as conn:
            conn.execute(
                f"""DELETE FROM {_S}.journal_leases
                    WHERE name = %s AND owner_id = %s AND version = %s""",
                (lease.name, lease.owner_id, lease.version),
            )


__all__ = ["PostgresRunJournal"]
