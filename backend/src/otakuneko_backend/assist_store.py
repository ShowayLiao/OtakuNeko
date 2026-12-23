"""Durable metadata store for the independent Agent entry points.

Two tables live in ``agent-assist.sqlite3`` inside the Agent data directory:

* ``assist_invocations`` records one-shot inference facts (never the raw prompt,
  credential or reasoning payload) so a lost response can be replayed and a
  restart can mark unfinished attempts ``interrupted``.
* ``assist_tasks`` holds the immutable frozen input of one background tool task;
  the Task Query / Run Journal remains the only execution ledger.

This module is an outer adapter: it owns SQLite and JSON encoding only.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any, cast

from harness_application.assist import (
    AssistInvocationRecord,
    AssistTaskInput,
)
from harness_core.contracts.execution import RunBudget

_SCHEMA = """
CREATE TABLE IF NOT EXISTS assist_invocations (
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
);

CREATE TABLE IF NOT EXISTS assist_tasks (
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
);

CREATE INDEX IF NOT EXISTS assist_tasks_run_id ON assist_tasks(run_id);
"""

_UNFINISHED_INVOCATION_STATUSES = ("dispatching",)


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _optional_json(value: str | None) -> Any:
    if value is None:
        return None
    return json.loads(value)


class _AssistDatabase:
    """One SQLite connection guarded by a process-wide lock.

    The v1 deployment runs a single Worker; writes are short metadata
    transactions, so a lock plus ``BEGIN IMMEDIATE`` keeps idempotent
    reservation deterministic without a second connection.
    """

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)
        # The parent directory belongs to the application data layout. Create it
        # here so opening the assist database never depends on another component
        # (such as the credential key file) having run first.
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(
            str(self._path),
            timeout=5.0,
            isolation_level=None,
            check_same_thread=False,
        )
        self._connection.row_factory = sqlite3.Row
        try:
            self._connection.execute("PRAGMA journal_mode = WAL")
            self._connection.execute("PRAGMA synchronous = FULL")
            self._connection.execute("PRAGMA busy_timeout = 5000")
            self._connection.executescript(_SCHEMA)
            self._upgrade_schema()
        except BaseException:
            self._connection.close()
            raise

    def _upgrade_schema(self) -> None:
        """Add columns introduced after a file was first created."""

        columns = {
            str(row["name"])
            for row in self._connection.execute("PRAGMA table_info(assist_invocations)").fetchall()
        }
        if "latency_ms" not in columns:
            self._connection.execute("ALTER TABLE assist_invocations ADD COLUMN latency_ms INTEGER")

    def close(self) -> None:
        self._connection.close()

    def reserve_invocation(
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
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            connection.execute(
                """INSERT INTO assist_invocations(
                       invocation_id, scope_key, purpose_id, purpose_version,
                       request_digest, model_name, model_endpoint, status,
                       created_at, updated_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, 'dispatching', ?, ?)
                   ON CONFLICT(scope_key) DO NOTHING""",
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
            row = connection.execute(
                "SELECT * FROM assist_invocations WHERE scope_key = ?", (scope_key,)
            ).fetchone()
            if row is None:  # pragma: no cover - the insert above always leaves a row
                raise RuntimeError("assist invocation reservation was not persisted")
            created = row["invocation_id"] == invocation_id
            connection.commit()
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise
        return _invocation_record(row), created

    def complete_invocation(
        self,
        invocation_id: str,
        *,
        status: str,
        safe_error_code: str | None,
        output: Mapping[str, Any] | None,
        usage: Mapping[str, Any] | None,
        latency_ms: int | None,
        now: str,
    ) -> AssistInvocationRecord:
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            connection.execute(
                """UPDATE assist_invocations
                   SET status = ?, safe_error_code = ?, output_json = ?,
                       usage_json = ?, latency_ms = ?, updated_at = ?
                   WHERE invocation_id = ?""",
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
            row = connection.execute(
                "SELECT * FROM assist_invocations WHERE invocation_id = ?", (invocation_id,)
            ).fetchone()
            if row is None:
                raise KeyError(invocation_id)
            connection.commit()
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise
        return _invocation_record(row)

    def get_invocation(self, invocation_id: str) -> AssistInvocationRecord | None:
        row = self._connection.execute(
            "SELECT * FROM assist_invocations WHERE invocation_id = ?", (invocation_id,)
        ).fetchone()
        return None if row is None else _invocation_record(row)

    def get_invocation_by_scope(self, scope_key: str) -> AssistInvocationRecord | None:
        row = self._connection.execute(
            "SELECT * FROM assist_invocations WHERE scope_key = ?", (scope_key,)
        ).fetchone()
        return None if row is None else _invocation_record(row)

    def mark_unfinished_interrupted(self, *, now: str) -> int:
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            updated = connection.execute(
                """UPDATE assist_invocations
                   SET status = 'interrupted', updated_at = ?
                   WHERE status IN ('dispatching')""",
                (now,),
            ).rowcount
            connection.commit()
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise
        return int(updated)

    def reserve_task(self, task: AssistTaskInput) -> tuple[AssistTaskInput, bool]:
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            connection.execute(
                """INSERT INTO assist_tasks(
                       task_id, scope_key, tenant_id, principal_id, subject_ref,
                       delegation_ref, scopes_json, purpose_id, purpose_version,
                       media_id, tool_capability_ids_json, request_digest, model_name,
                       model_endpoint, reasoning, budget_json, deadline, input_version,
                       created_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(scope_key) DO NOTHING""",
                (
                    task.task_id,
                    task.scope_key,
                    task.tenant_id,
                    task.principal_id,
                    task.subject_ref,
                    task.delegation_ref,
                    _json(list(task.scopes)),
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
            row = connection.execute(
                "SELECT * FROM assist_tasks WHERE scope_key = ?", (task.scope_key,)
            ).fetchone()
            if row is None:  # pragma: no cover - the insert above always leaves a row
                raise RuntimeError("assist task reservation was not persisted")
            created = row["task_id"] == task.task_id
            connection.commit()
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise
        return _task_input(row), created

    def get_task(self, task_id: str) -> AssistTaskInput | None:
        row = self._connection.execute(
            "SELECT * FROM assist_tasks WHERE task_id = ?", (task_id,)
        ).fetchone()
        return None if row is None else _task_input(row)

    def delete_for_runs(self, run_ids: tuple[str, ...] | list[str]) -> int:
        if not run_ids:
            return 0
        placeholders = ", ".join("?" for _ in run_ids)
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            deleted = connection.execute(
                f"DELETE FROM assist_tasks WHERE run_id IN ({placeholders})",
                tuple(run_ids),
            ).rowcount
            connection.commit()
            return int(deleted)
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise

    def delete_expired_invocations(self, before_iso: str) -> int:
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            deleted = connection.execute(
                """DELETE FROM assist_invocations
                   WHERE updated_at <= ? AND status != 'dispatching'""",
                (before_iso,),
            ).rowcount
            connection.commit()
            return int(deleted)
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise

    def purge_owner(self, *, tenant_id: str, principal_id: str) -> int:
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            deleted = connection.execute(
                "DELETE FROM assist_tasks WHERE tenant_id = ? AND principal_id = ?",
                (tenant_id, principal_id),
            ).rowcount
            connection.commit()
            return int(deleted)
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise

    def task_for_run(self, run_id: str) -> AssistTaskInput | None:
        row = self._connection.execute(
            "SELECT * FROM assist_tasks WHERE run_id = ?", (run_id,)
        ).fetchone()
        return None if row is None else _task_input(row)

    def attach_query(self, task_id: str, *, query_id: str) -> AssistTaskInput:
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            connection.execute(
                "UPDATE assist_tasks SET query_id = ? WHERE task_id = ?",
                (query_id, task_id),
            )
            row = connection.execute(
                "SELECT * FROM assist_tasks WHERE task_id = ?", (task_id,)
            ).fetchone()
            if row is None:
                raise KeyError(task_id)
            connection.commit()
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise
        return _task_input(row)

    def attach_run(self, task_id: str, *, run_id: str) -> None:
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            connection.execute(
                "UPDATE assist_tasks SET run_id = ? WHERE task_id = ?", (run_id, task_id)
            )
            connection.commit()
        except BaseException:
            if connection.in_transaction:
                connection.rollback()
            raise


def _optional_str(value: Any) -> str | None:
    return None if value is None else str(value)


def _optional_int(value: Any) -> int | None:
    return None if value is None else int(value)


def _invocation_record(row: sqlite3.Row) -> AssistInvocationRecord:
    return AssistInvocationRecord(
        invocation_id=str(row["invocation_id"]),
        scope_key=str(row["scope_key"]),
        purpose_id=str(row["purpose_id"]),
        purpose_version=str(row["purpose_version"]),
        request_digest=str(row["request_digest"]),
        model_name=str(row["model_name"]),
        model_endpoint=str(row["model_endpoint"]),
        status=str(row["status"]),
        safe_error_code=_optional_str(row["safe_error_code"]),
        output=_optional_json(row["output_json"]),
        usage=_optional_json(row["usage_json"]),
        latency_ms=_optional_int(row["latency_ms"]),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


def _task_input(row: sqlite3.Row) -> AssistTaskInput:
    return AssistTaskInput(
        task_id=str(row["task_id"]),
        scope_key=str(row["scope_key"]),
        tenant_id=str(row["tenant_id"]),
        principal_id=str(row["principal_id"]),
        subject_ref=str(row["subject_ref"]),
        delegation_ref=_optional_str(row["delegation_ref"]),
        scopes=tuple(str(item) for item in json.loads(row["scopes_json"])),
        purpose_id=str(row["purpose_id"]),
        purpose_version=str(row["purpose_version"]),
        media_id=str(row["media_id"]),
        tool_capability_ids=tuple(
            str(item) for item in json.loads(row["tool_capability_ids_json"])
        ),
        model_name=str(row["model_name"]),
        model_endpoint=str(row["model_endpoint"]),
        reasoning=_optional_str(row["reasoning"]),
        budget=RunBudget.from_dict(json.loads(row["budget_json"])),
        deadline=str(row["deadline"]),
        request_digest=str(row["request_digest"]),
        input_version=str(row["input_version"]),
        created_at=str(row["created_at"]),
        query_id=_optional_str(row["query_id"]),
        run_id=_optional_str(row["run_id"]),
    )


class AssistStore:
    """Async facade over the assist metadata database.

    All access is serialized through one thread lock: the store is a short,
    metadata-only store and the v1 deployment runs a single Worker.
    """

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)
        self._database = _AssistDatabase(self._path)
        self._lock = threading.Lock()

    @property
    def path(self) -> Path:
        return self._path

    def close(self) -> None:
        self._database.close()

    def _locked(self, operation: Any, args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
        with self._lock:
            return operation(*args, **kwargs)

    async def _run(self, operation: Any, /, *args: Any, **kwargs: Any) -> Any:
        return await asyncio.to_thread(self._locked, operation, args, kwargs)

    # --- inference records -------------------------------------------------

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
        result: Any = await self._run(
            self._database.reserve_invocation,
            invocation_id=invocation_id,
            scope_key=scope_key,
            purpose_id=purpose_id,
            purpose_version=purpose_version,
            request_digest=request_digest,
            model_name=model_name,
            model_endpoint=model_endpoint,
            now=now,
        )
        return cast(tuple[AssistInvocationRecord, bool], result)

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
        result: Any = await self._run(
            self._database.complete_invocation,
            invocation_id,
            status=status,
            safe_error_code=safe_error_code,
            output=output,
            usage=usage,
            latency_ms=latency_ms,
            now=now,
        )
        return cast(AssistInvocationRecord, result)

    async def get(self, invocation_id: str) -> AssistInvocationRecord | None:
        return cast(
            "AssistInvocationRecord | None",
            await self._run(self._database.get_invocation, invocation_id),
        )

    async def get_by_scope(self, scope_key: str) -> AssistInvocationRecord | None:
        return cast(
            "AssistInvocationRecord | None",
            await self._run(self._database.get_invocation_by_scope, scope_key),
        )

    async def mark_unfinished_interrupted(self, *, now: str) -> int:
        return cast(int, await self._run(self._database.mark_unfinished_interrupted, now=now))

    # --- frozen task input -------------------------------------------------

    async def reserve_task(self, task: AssistTaskInput) -> tuple[AssistTaskInput, bool]:
        return cast(
            "tuple[AssistTaskInput, bool]",
            await self._run(self._database.reserve_task, task),
        )

    async def get_task(self, task_id: str) -> AssistTaskInput | None:
        return cast(
            "AssistTaskInput | None",
            await self._run(self._database.get_task, task_id),
        )

    async def task_for_run(self, run_id: str) -> AssistTaskInput | None:
        return cast(
            "AssistTaskInput | None",
            await self._run(self._database.task_for_run, run_id),
        )

    async def attach_query(self, task_id: str, *, query_id: str) -> AssistTaskInput:
        return cast(
            AssistTaskInput,
            await self._run(self._database.attach_query, task_id, query_id=query_id),
        )

    async def attach_run(self, task_id: str, *, run_id: str) -> None:
        await self._run(self._database.attach_run, task_id, run_id=run_id)

    async def delete_for_runs(self, run_ids: tuple[str, ...] | list[str]) -> int:
        return cast(int, await self._run(self._database.delete_for_runs, run_ids))

    async def delete_expired_invocations(self, before_iso: str) -> int:
        return cast(int, await self._run(self._database.delete_expired_invocations, before_iso))

    async def purge_owner(self, *, tenant_id: str, principal_id: str) -> int:
        return cast(
            int,
            await self._run(
                self._database.purge_owner, tenant_id=tenant_id, principal_id=principal_id
            ),
        )


__all__ = ["AssistStore"]
