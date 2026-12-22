"""PostgreSQL implementation of AssistStore in the ``harness_host`` schema."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from typing import Any

from harness_adapters.state.postgres_pool import (
    HarnessPostgresPool,
    ensure_schema_baseline,
    run_with_pg_retry,
)
from harness_application.assist import AssistInvocationRecord, AssistTaskInput
from harness_core.contracts.execution import RunBudget

ASSIST_PG_SCHEMA = "harness_host"
ASSIST_PG_SCHEMA_VERSION = 1

ASSIST_BASELINE_STATEMENTS: tuple[str, ...] = (
    f"""CREATE TABLE IF NOT EXISTS {ASSIST_PG_SCHEMA}.assist_invocations (
        invocation_id TEXT PRIMARY KEY,
        scope_key TEXT NOT NULL UNIQUE,
        purpose_id TEXT NOT NULL,
        purpose_version TEXT NOT NULL,
        request_digest TEXT NOT NULL,
        model_name TEXT NOT NULL,
        model_endpoint TEXT NOT NULL,
        status TEXT NOT NULL,
        safe_error_code TEXT,
        output_json TEXT,
        usage_json TEXT,
        latency_ms INTEGER,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",
    f"""CREATE TABLE IF NOT EXISTS {ASSIST_PG_SCHEMA}.assist_tasks (
        task_id TEXT PRIMARY KEY,
        scope_key TEXT NOT NULL UNIQUE,
        tenant_id TEXT NOT NULL,
        principal_id TEXT NOT NULL,
        subject_ref TEXT NOT NULL,
        delegation_ref TEXT,
        scopes_json TEXT NOT NULL,
        purpose_id TEXT NOT NULL,
        purpose_version TEXT NOT NULL,
        media_id TEXT NOT NULL,
        tool_capability_ids_json TEXT NOT NULL,
        request_digest TEXT NOT NULL,
        model_name TEXT NOT NULL,
        model_endpoint TEXT NOT NULL,
        reasoning TEXT,
        budget_json TEXT NOT NULL,
        deadline TEXT NOT NULL,
        input_version TEXT NOT NULL,
        created_at TEXT NOT NULL,
        query_id TEXT,
        run_id TEXT
    )""",
    f"CREATE INDEX IF NOT EXISTS assist_tasks_run_id ON {ASSIST_PG_SCHEMA}.assist_tasks(run_id)",
)


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _optional_json(value: str | None) -> Any:
    return None if value is None else json.loads(value)


def _invocation_record(row: Mapping[str, Any]) -> AssistInvocationRecord:
    return AssistInvocationRecord(
        invocation_id=str(row["invocation_id"]),
        scope_key=str(row["scope_key"]),
        purpose_id=str(row["purpose_id"]),
        purpose_version=str(row["purpose_version"]),
        request_digest=str(row["request_digest"]),
        model_name=str(row["model_name"]),
        model_endpoint=str(row["model_endpoint"]),
        status=str(row["status"]),
        safe_error_code=(None if row["safe_error_code"] is None else str(row["safe_error_code"])),
        output=_optional_json(row["output_json"]),
        usage=_optional_json(row["usage_json"]),
        latency_ms=(None if row["latency_ms"] is None else int(row["latency_ms"])),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


def _task_input(row: Mapping[str, Any]) -> AssistTaskInput:
    budget_data = json.loads(str(row["budget_json"]))
    return AssistTaskInput(
        task_id=str(row["task_id"]),
        scope_key=str(row["scope_key"]),
        tenant_id=str(row["tenant_id"]),
        principal_id=str(row["principal_id"]),
        subject_ref=str(row["subject_ref"]),
        delegation_ref=(None if row["delegation_ref"] is None else str(row["delegation_ref"])),
        scopes=tuple(json.loads(str(row["scopes_json"]))),
        purpose_id=str(row["purpose_id"]),
        purpose_version=str(row["purpose_version"]),
        media_id=str(row["media_id"]),
        tool_capability_ids=tuple(json.loads(str(row["tool_capability_ids_json"]))),
        request_digest=str(row["request_digest"]),
        model_name=str(row["model_name"]),
        model_endpoint=str(row["model_endpoint"]),
        reasoning=(None if row["reasoning"] is None else str(row["reasoning"])),
        budget=RunBudget.from_dict(budget_data),
        deadline=str(row["deadline"]),
        input_version=str(row["input_version"]),
        created_at=str(row["created_at"]),
        query_id=(None if row["query_id"] is None else str(row["query_id"])),
        run_id=(None if row["run_id"] is None else str(row["run_id"])),
    )


class PostgresAssistStore:
    """Async PostgreSQL implementation matching the ``AssistStore`` contract."""

    def __init__(self, pool: HarnessPostgresPool) -> None:
        self._pool = pool
        with self._pool.transaction() as connection:
            ensure_schema_baseline(
                connection,
                schema_name=ASSIST_PG_SCHEMA,
                version=ASSIST_PG_SCHEMA_VERSION,
                statements=ASSIST_BASELINE_STATEMENTS,
                migrations_table="assist_schema_migrations",
            )

    def close(self) -> None:
        # Pool lifetime is owned by the application lifespan.
        return None

    async def reserve(
        self,
        *,
        invocation_id: str,
        scope_key: str,
        purpose_id: str,
        purpose_version: str,
        request_digest: str,
        model_name: str,
        model_endpoint: str,
        now: str,
    ) -> tuple[AssistInvocationRecord, bool]:
        def _op() -> tuple[AssistInvocationRecord, bool]:
            with self._pool.transaction() as conn:
                conn.execute(
                    f"""INSERT INTO {ASSIST_PG_SCHEMA}.assist_invocations(
                            invocation_id, scope_key, purpose_id, purpose_version,
                            request_digest, model_name, model_endpoint, status,
                            created_at, updated_at
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, 'dispatching', %s, %s)
                        ON CONFLICT (scope_key) DO NOTHING""",
                    (
                        invocation_id,
                        scope_key,
                        purpose_id,
                        purpose_version,
                        request_digest,
                        model_name,
                        model_endpoint,
                        now,
                        now,
                    ),
                )
                row = conn.execute(
                    f"SELECT * FROM {ASSIST_PG_SCHEMA}.assist_invocations "
                    "WHERE scope_key = %s",
                    (scope_key,),
                ).fetchone()
                if row is None:
                    raise RuntimeError("assist invocation reservation was not persisted")
                return _invocation_record(row), str(row["invocation_id"]) == invocation_id

        return await asyncio.to_thread(run_with_pg_retry, _op)

    async def complete(
        self,
        invocation_id: str,
        *,
        status: str,
        safe_error_code: str | None = None,
        output: Mapping[str, Any] | None = None,
        usage: Mapping[str, Any] | None = None,
        latency_ms: int | None = None,
        now: str,
    ) -> AssistInvocationRecord:
        def _op() -> AssistInvocationRecord:
            with self._pool.transaction() as conn:
                conn.execute(
                    f"""UPDATE {ASSIST_PG_SCHEMA}.assist_invocations
                        SET status = %s, safe_error_code = %s, output_json = %s,
                            usage_json = %s, latency_ms = %s, updated_at = %s
                        WHERE invocation_id = %s""",
                    (
                        status,
                        safe_error_code,
                        None if output is None else _json(output),
                        None if usage is None else _json(usage),
                        latency_ms,
                        now,
                        invocation_id,
                    ),
                )
                row = conn.execute(
                    f"SELECT * FROM {ASSIST_PG_SCHEMA}.assist_invocations "
                    "WHERE invocation_id = %s",
                    (invocation_id,),
                ).fetchone()
                if row is None:
                    raise KeyError(invocation_id)
                return _invocation_record(row)

        return await asyncio.to_thread(run_with_pg_retry, _op)

    async def get(self, invocation_id: str) -> AssistInvocationRecord | None:
        def _op() -> AssistInvocationRecord | None:
            with self._pool.transaction() as conn:
                row = conn.execute(
                    f"SELECT * FROM {ASSIST_PG_SCHEMA}.assist_invocations "
                    "WHERE invocation_id = %s",
                    (invocation_id,),
                ).fetchone()
                return None if row is None else _invocation_record(row)

        return await asyncio.to_thread(_op)

    async def get_by_scope(self, scope_key: str) -> AssistInvocationRecord | None:
        def _op() -> AssistInvocationRecord | None:
            with self._pool.transaction() as conn:
                row = conn.execute(
                    f"SELECT * FROM {ASSIST_PG_SCHEMA}.assist_invocations "
                    "WHERE scope_key = %s",
                    (scope_key,),
                ).fetchone()
                return None if row is None else _invocation_record(row)

        return await asyncio.to_thread(_op)

    async def mark_unfinished_interrupted(self, *, now: str) -> int:
        def _op() -> int:
            with self._pool.transaction() as conn:
                cursor = conn.execute(
                    f"""UPDATE {ASSIST_PG_SCHEMA}.assist_invocations
                        SET status = 'interrupted', updated_at = %s
                        WHERE status = 'dispatching'""",
                    (now,),
                )
                return int(cursor.rowcount)

        return await asyncio.to_thread(run_with_pg_retry, _op)

    async def reserve_task(self, task: AssistTaskInput) -> tuple[AssistTaskInput, bool]:
        def _op() -> tuple[AssistTaskInput, bool]:
            with self._pool.transaction() as conn:
                conn.execute(
                    f"""INSERT INTO {ASSIST_PG_SCHEMA}.assist_tasks(
                            task_id, scope_key, tenant_id, principal_id, subject_ref,
                            delegation_ref, scopes_json, purpose_id, purpose_version,
                            media_id, tool_capability_ids_json, request_digest, model_name,
                            model_endpoint, reasoning, budget_json, deadline, input_version,
                            created_at
                        ) VALUES (
                            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s, %s, %s, %s
                        ) ON CONFLICT (scope_key) DO NOTHING""",
                    (
                        task.task_id,
                        task.scope_key,
                        task.tenant_id,
                        task.principal_id,
                        task.subject_ref,
                        task.delegation_ref,
                        _json(sorted(task.scopes)),
                        task.purpose_id,
                        task.purpose_version,
                        task.media_id,
                        _json(list(task.tool_capability_ids)),
                        task.request_digest,
                        task.model_name,
                        task.model_endpoint,
                        task.reasoning,
                        _json(task.budget.to_dict()),
                        task.deadline,
                        task.input_version,
                        task.created_at,
                    ),
                )
                row = conn.execute(
                    f"SELECT * FROM {ASSIST_PG_SCHEMA}.assist_tasks WHERE scope_key = %s",
                    (task.scope_key,),
                ).fetchone()
                if row is None:
                    raise RuntimeError("assist task reservation was not persisted")
                return _task_input(row), str(row["task_id"]) == task.task_id

        return await asyncio.to_thread(run_with_pg_retry, _op)

    async def get_task(self, task_id: str) -> AssistTaskInput | None:
        def _op() -> AssistTaskInput | None:
            with self._pool.transaction() as conn:
                row = conn.execute(
                    f"SELECT * FROM {ASSIST_PG_SCHEMA}.assist_tasks WHERE task_id = %s",
                    (task_id,),
                ).fetchone()
                return None if row is None else _task_input(row)

        return await asyncio.to_thread(_op)

    async def task_for_run(self, run_id: str) -> AssistTaskInput | None:
        def _op() -> AssistTaskInput | None:
            with self._pool.transaction() as conn:
                row = conn.execute(
                    f"SELECT * FROM {ASSIST_PG_SCHEMA}.assist_tasks WHERE run_id = %s",
                    (run_id,),
                ).fetchone()
                return None if row is None else _task_input(row)

        return await asyncio.to_thread(_op)

    async def attach_query(self, task_id: str, *, query_id: str) -> AssistTaskInput:
        def _op() -> AssistTaskInput:
            with self._pool.transaction() as conn:
                conn.execute(
                    f"UPDATE {ASSIST_PG_SCHEMA}.assist_tasks "
                    "SET query_id = COALESCE(query_id, %s) WHERE task_id = %s",
                    (query_id, task_id),
                )
                row = conn.execute(
                    f"SELECT * FROM {ASSIST_PG_SCHEMA}.assist_tasks WHERE task_id = %s",
                    (task_id,),
                ).fetchone()
                if row is None:
                    raise KeyError(task_id)
                return _task_input(row)

        return await asyncio.to_thread(run_with_pg_retry, _op)

    async def attach_run(self, task_id: str, *, run_id: str) -> None:
        def _op() -> None:
            with self._pool.transaction() as conn:
                conn.execute(
                    f"UPDATE {ASSIST_PG_SCHEMA}.assist_tasks "
                    "SET run_id = COALESCE(run_id, %s) WHERE task_id = %s",
                    (run_id, task_id),
                )

        await asyncio.to_thread(run_with_pg_retry, _op)

    async def delete_for_runs(self, run_ids: tuple[str, ...] | list[str]) -> int:
        if not run_ids:
            return 0
        placeholders = ", ".join("%s" for _ in run_ids)

        def _op() -> int:
            with self._pool.transaction() as conn:
                cursor = conn.execute(
                    f"DELETE FROM {ASSIST_PG_SCHEMA}.assist_tasks "
                    f"WHERE run_id IN ({placeholders})",
                    tuple(run_ids),
                )
                return int(cursor.rowcount)

        return await asyncio.to_thread(run_with_pg_retry, _op)

    async def delete_expired_invocations(self, before_iso: str) -> int:
        def _op() -> int:
            with self._pool.transaction() as conn:
                cursor = conn.execute(
                    f"""DELETE FROM {ASSIST_PG_SCHEMA}.assist_invocations
                        WHERE updated_at <= %s AND status != 'dispatching'""",
                    (before_iso,),
                )
                return int(cursor.rowcount)

        return await asyncio.to_thread(run_with_pg_retry, _op)

    async def purge_owner(self, *, tenant_id: str, principal_id: str) -> int:
        def _op() -> int:
            with self._pool.transaction() as conn:
                cursor = conn.execute(
                    f"DELETE FROM {ASSIST_PG_SCHEMA}.assist_tasks "
                    "WHERE tenant_id = %s AND principal_id = %s",
                    (tenant_id, principal_id),
                )
                return int(cursor.rowcount)

        return await asyncio.to_thread(run_with_pg_retry, _op)


__all__ = [
    "ASSIST_BASELINE_STATEMENTS",
    "ASSIST_PG_SCHEMA",
    "ASSIST_PG_SCHEMA_VERSION",
    "PostgresAssistStore",
]
