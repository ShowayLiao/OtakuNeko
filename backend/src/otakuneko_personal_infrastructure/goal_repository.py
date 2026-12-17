"""Persistence for authoritative Personal Goals, Schedules, and their receipts."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import uuid4

from otakuneko_infrastructure.database import (
    PostgresDatabase,
    SqlExecutor,
    SqliteDatabase,
)
from otakuneko_personal.contracts import TrustedPersonalContext
from otakuneko_personal.errors import IdempotencyConflict, VersionConflict
from otakuneko_personal.goals import Goal, GoalOperationReceipt
from otakuneko_personal.schedule import (
    Schedule,
    ScheduleOperationReceipt,
    ScheduleSyncReceipt,
)
from otakuneko_personal.settings import utc_now
from otakuneko_personal_infrastructure.repository import PersonalRepository

_GOAL_COLUMNS = (
    "goal_id,tenant_id,subject_ref,schema_version,title,description,status,progress,"
    "deadline_at,time_zone,version,created_at,updated_at,audit_ref"
)
_SCHEDULE_COLUMNS = (
    "schedule_id,tenant_id,subject_ref,schema_version,title,schedule_kind,starts_at,"
    "duration_minutes,time_zone,repeat_rule,deadline_at,status,goal_id,version,"
    "created_at,updated_at,audit_ref"
)
_GOAL_RECEIPT_COLUMNS = (
    "receipt_id,tenant_id,subject_ref,operation_key,request_hash,effect_id,goal_id,"
    "goal_version,submission_status,submitted_at,audit_ref,schema_version"
)
_SCHEDULE_RECEIPT_COLUMNS = (
    "receipt_id,tenant_id,subject_ref,operation_key,request_hash,effect_id,schedule_id,"
    "schedule_version,submission_status,submitted_at,audit_ref,schema_version"
)
_SYNC_RECEIPT_COLUMNS = (
    "receipt_id,tenant_id,subject_ref,operation_key,request_hash,schedule_id,"
    "sync_target,sync_status,requested_at,audit_ref,schema_version"
)


def _iso(value: Any) -> str:
    if isinstance(value, datetime):
        return value.isoformat().replace("+00:00", "Z")
    return str(value)


def _optional_iso(value: Any) -> str | None:
    return None if value is None else _iso(value)


def _optional_text(value: Any) -> str | None:
    return None if value is None else str(value)


def _optional_int(value: Any) -> int | None:
    return None if value is None else int(value)


class PersonalGoalRepository:
    """Persistence for the Goal and Schedule domain authority objects."""

    def __init__(self, database: SqliteDatabase | PostgresDatabase) -> None:
        self.database = database

    def migrate(self) -> None:
        PersonalRepository(self.database).migrate()

    # -- goals ---------------------------------------------------------

    def get_goal(self, context: TrustedPersonalContext, goal_id: str) -> Goal | None:
        with self.database.transaction() as executor:
            return self._get_goal_tx(executor, context, goal_id)

    def list_goals(
        self,
        context: TrustedPersonalContext,
        *,
        limit: int,
        status: str | None = None,
    ) -> tuple[Goal, ...]:
        clauses = ["tenant_id=?", "subject_ref=?"]
        sql_tail = " ORDER BY updated_at DESC, goal_id DESC LIMIT ?"
        with self.database.transaction() as executor:
            parameters: list[Any] = [
                executor.id_value(context.tenant_id),
                executor.id_value(context.subject_ref),
            ]
            if status is not None:
                clauses.append("status=?")
                parameters.append(status)
            sql = (
                f"SELECT {_GOAL_COLUMNS} FROM personal_goals WHERE "
                + " AND ".join(clauses)
                + sql_tail
            )
            rows = executor.execute(sql, (*parameters, limit)).fetchall()
            return tuple(self._goal_from_row(row) for row in rows)

    def list_overdue_goals(
        self,
        context: TrustedPersonalContext,
        *,
        now: str,
    ) -> tuple[Goal, ...]:
        sql = (
            f"SELECT {_GOAL_COLUMNS} FROM personal_goals "
            "WHERE tenant_id=? AND subject_ref=? AND status='active' "
            "AND deadline_at IS NOT NULL AND deadline_at <= ? "
            "ORDER BY deadline_at ASC, goal_id ASC LIMIT 100"
        )
        with self.database.transaction() as executor:
            rows = executor.execute(
                sql,
                (
                    executor.id_value(context.tenant_id),
                    executor.id_value(context.subject_ref),
                    executor.date_value(now),
                ),
            ).fetchall()
            return tuple(self._goal_from_row(row) for row in rows)

    def get_goal_receipt(
        self,
        context: TrustedPersonalContext,
        operation_key: str,
    ) -> GoalOperationReceipt | None:
        with self.database.transaction() as executor:
            row = self._goal_receipt_row_tx(executor, context, operation_key)
            if row is None or str(row["submission_status"]) != "committed":
                return None
            return self._goal_receipt_from_row(row)

    def apply_goal_change(
        self,
        context: TrustedPersonalContext,
        *,
        goal: Goal,
        expected_version: int,
        operation_key: str,
        request_digest: str,
    ) -> GoalOperationReceipt:
        with self.database.transaction() as executor:
            tenant = executor.id_value(context.tenant_id)
            subject = executor.id_value(context.subject_ref)
            reserved = executor.execute(
                "INSERT INTO personal_goal_receipts ("
                + _GOAL_RECEIPT_COLUMNS
                + ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(tenant_id, subject_ref, operation_key) DO NOTHING",
                (
                    executor.id_value(str(uuid4())),
                    tenant,
                    subject,
                    operation_key,
                    request_digest,
                    None,
                    executor.id_value(goal.goal_id),
                    None,
                    "pending",
                    executor.date_value(utc_now()),
                    executor.id_value(context.audit_ref),
                    goal.schema_version,
                ),
            )
            if reserved.rowcount != 1:
                existing = self._goal_receipt_row_tx(executor, context, operation_key)
                if existing is None:
                    raise RuntimeError("goal receipt reservation was lost")
                if str(existing["request_hash"]) != request_digest:
                    raise IdempotencyConflict(
                        "goal operation key was reused with different content"
                    )
                if str(existing["submission_status"]) != "committed":
                    raise IdempotencyConflict("goal operation is already in progress")
                return self._goal_receipt_from_row(existing)
            if expected_version == 0:
                inserted = executor.execute(
                    "INSERT INTO personal_goals (" + _GOAL_COLUMNS + ") "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(tenant_id, subject_ref, goal_id) DO NOTHING",
                    self._goal_parameters(executor, goal),
                )
                if inserted.rowcount != 1:
                    raise VersionConflict(
                        current_version=self._current_goal_version(
                            executor, tenant, subject, goal.goal_id
                        )
                    )
            else:
                updated = executor.execute(
                    "UPDATE personal_goals SET title=?,description=?,status=?,progress=?,"
                    "deadline_at=?,time_zone=?,version=?,updated_at=?,audit_ref=? "
                    "WHERE tenant_id=? AND subject_ref=? AND goal_id=? AND version=?",
                    (
                        goal.title,
                        goal.description,
                        goal.status,
                        goal.progress,
                        _optional_instant(executor, goal.deadline_at),
                        goal.time_zone,
                        goal.version,
                        executor.date_value(goal.updated_at),
                        executor.id_value(goal.audit_ref),
                        tenant,
                        subject,
                        executor.id_value(goal.goal_id),
                        expected_version,
                    ),
                )
                if updated.rowcount != 1:
                    raise VersionConflict(
                        current_version=self._current_goal_version(
                            executor, tenant, subject, goal.goal_id
                        )
                    )
            effect_id = f"{goal.goal_id}:{goal.version}"
            executor.execute(
                "UPDATE personal_goal_receipts SET effect_id=?, goal_version=?, "
                "submission_status='committed' "
                "WHERE tenant_id=? AND subject_ref=? AND operation_key=?",
                (effect_id, goal.version, tenant, subject, operation_key),
            )
            row = self._goal_receipt_row_tx(executor, context, operation_key)
            if row is None:
                raise RuntimeError("goal receipt disappeared after commit")
            return self._goal_receipt_from_row(row)

    def _get_goal_tx(
        self,
        executor: SqlExecutor,
        context: TrustedPersonalContext,
        goal_id: str,
    ) -> Goal | None:
        row = executor.execute(
            f"SELECT {_GOAL_COLUMNS} FROM personal_goals "
            "WHERE tenant_id=? AND subject_ref=? AND goal_id=?",
            (
                executor.id_value(context.tenant_id),
                executor.id_value(context.subject_ref),
                executor.id_value(goal_id),
            ),
        ).fetchone()
        return None if row is None else self._goal_from_row(row)

    def _current_goal_version(
        self,
        executor: SqlExecutor,
        tenant: object,
        subject: object,
        goal_id: str,
    ) -> int | None:
        row = executor.execute(
            "SELECT version FROM personal_goals WHERE tenant_id=? AND subject_ref=? AND goal_id=?",
            (tenant, subject, executor.id_value(goal_id)),
        ).fetchone()
        return None if row is None else int(row["version"])

    def _goal_receipt_row_tx(
        self,
        executor: SqlExecutor,
        context: TrustedPersonalContext,
        operation_key: str,
    ) -> Any:
        return executor.execute(
            f"SELECT {_GOAL_RECEIPT_COLUMNS} FROM personal_goal_receipts "
            "WHERE tenant_id=? AND subject_ref=? AND operation_key=?",
            (
                executor.id_value(context.tenant_id),
                executor.id_value(context.subject_ref),
                operation_key,
            ),
        ).fetchone()

    def _goal_from_row(self, row: Any) -> Goal:
        return Goal(
            schema_version=str(row["schema_version"]),
            goal_id=str(row["goal_id"]),
            tenant_id=str(row["tenant_id"]),
            subject_ref=str(row["subject_ref"]),
            title=str(row["title"]),
            description=str(row["description"]),
            status=str(row["status"]),
            progress=int(row["progress"]),
            deadline_at=_optional_iso(row["deadline_at"]),
            time_zone=str(row["time_zone"]),
            version=int(row["version"]),
            created_at=_iso(row["created_at"]),
            updated_at=_iso(row["updated_at"]),
            audit_ref=str(row["audit_ref"]),
        )

    def _goal_receipt_from_row(self, row: Any) -> GoalOperationReceipt:
        version = _optional_int(row["goal_version"])
        if version is None or row["effect_id"] is None:
            raise RuntimeError("committed goal receipt is missing its effect")
        return GoalOperationReceipt(
            schema_version=str(row["schema_version"]),
            receipt_id=str(row["receipt_id"]),
            tenant_id=str(row["tenant_id"]),
            subject_ref=str(row["subject_ref"]),
            operation_key=str(row["operation_key"]),
            request_hash=str(row["request_hash"]),
            effect_id=str(row["effect_id"]),
            goal_id=str(row["goal_id"]),
            goal_version=version,
            submitted_at=_iso(row["submitted_at"]),
            audit_ref=str(row["audit_ref"]),
        )

    def _goal_parameters(
        self,
        executor: SqlExecutor,
        goal: Goal,
    ) -> tuple[Any, ...]:
        return (
            executor.id_value(goal.goal_id),
            executor.id_value(goal.tenant_id),
            executor.id_value(goal.subject_ref),
            goal.schema_version,
            goal.title,
            goal.description,
            goal.status,
            goal.progress,
            _optional_instant(executor, goal.deadline_at),
            goal.time_zone,
            goal.version,
            executor.date_value(goal.created_at),
            executor.date_value(goal.updated_at),
            executor.id_value(goal.audit_ref),
        )

    # -- schedules -----------------------------------------------------

    def get_schedule(
        self,
        context: TrustedPersonalContext,
        schedule_id: str,
    ) -> Schedule | None:
        with self.database.transaction() as executor:
            return self._get_schedule_tx(executor, context, schedule_id)

    def list_schedules(
        self,
        context: TrustedPersonalContext,
        *,
        limit: int,
        status: str | None = None,
    ) -> tuple[Schedule, ...]:
        clauses = ["tenant_id=?", "subject_ref=?"]
        sql_tail = " ORDER BY starts_at DESC, schedule_id DESC LIMIT ?"
        with self.database.transaction() as executor:
            parameters: list[Any] = [
                executor.id_value(context.tenant_id),
                executor.id_value(context.subject_ref),
            ]
            if status is not None:
                clauses.append("status=?")
                parameters.append(status)
            sql = (
                f"SELECT {_SCHEDULE_COLUMNS} FROM personal_schedules WHERE "
                + " AND ".join(clauses)
                + sql_tail
            )
            rows = executor.execute(sql, (*parameters, limit)).fetchall()
            return tuple(self._schedule_from_row(row) for row in rows)

    def list_upcoming_schedules(
        self,
        context: TrustedPersonalContext,
        *,
        starts_after: str,
        starts_before: str,
    ) -> tuple[Schedule, ...]:
        sql = (
            f"SELECT {_SCHEDULE_COLUMNS} FROM personal_schedules "
            "WHERE tenant_id=? AND subject_ref=? AND status='scheduled' "
            "AND starts_at >= ? AND starts_at <= ? "
            "ORDER BY starts_at ASC, schedule_id ASC LIMIT 100"
        )
        with self.database.transaction() as executor:
            rows = executor.execute(
                sql,
                (
                    executor.id_value(context.tenant_id),
                    executor.id_value(context.subject_ref),
                    executor.date_value(starts_after),
                    executor.date_value(starts_before),
                ),
            ).fetchall()
            return tuple(self._schedule_from_row(row) for row in rows)

    def get_schedule_receipt(
        self,
        context: TrustedPersonalContext,
        operation_key: str,
    ) -> ScheduleOperationReceipt | None:
        with self.database.transaction() as executor:
            row = self._schedule_receipt_row_tx(executor, context, operation_key)
            if row is None or str(row["submission_status"]) != "committed":
                return None
            return self._schedule_receipt_from_row(row)

    def apply_schedule_change(
        self,
        context: TrustedPersonalContext,
        *,
        schedule: Schedule,
        expected_version: int,
        operation_key: str,
        request_digest: str,
    ) -> ScheduleOperationReceipt:
        with self.database.transaction() as executor:
            tenant = executor.id_value(context.tenant_id)
            subject = executor.id_value(context.subject_ref)
            reserved = executor.execute(
                "INSERT INTO personal_schedule_receipts ("
                + _SCHEDULE_RECEIPT_COLUMNS
                + ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(tenant_id, subject_ref, operation_key) DO NOTHING",
                (
                    executor.id_value(str(uuid4())),
                    tenant,
                    subject,
                    operation_key,
                    request_digest,
                    None,
                    executor.id_value(schedule.schedule_id),
                    None,
                    "pending",
                    executor.date_value(utc_now()),
                    executor.id_value(context.audit_ref),
                    schedule.schema_version,
                ),
            )
            if reserved.rowcount != 1:
                existing = self._schedule_receipt_row_tx(executor, context, operation_key)
                if existing is None:
                    raise RuntimeError("schedule receipt reservation was lost")
                if str(existing["request_hash"]) != request_digest:
                    raise IdempotencyConflict(
                        "schedule operation key was reused with different content"
                    )
                if str(existing["submission_status"]) != "committed":
                    raise IdempotencyConflict("schedule operation is already in progress")
                return self._schedule_receipt_from_row(existing)
            if expected_version == 0:
                inserted = executor.execute(
                    "INSERT INTO personal_schedules (" + _SCHEDULE_COLUMNS + ") "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(tenant_id, subject_ref, schedule_id) DO NOTHING",
                    self._schedule_parameters(executor, schedule),
                )
                if inserted.rowcount != 1:
                    raise VersionConflict(
                        current_version=self._current_schedule_version(
                            executor, tenant, subject, schedule.schedule_id
                        )
                    )
            else:
                updated = executor.execute(
                    "UPDATE personal_schedules SET title=?,schedule_kind=?,starts_at=?,"
                    "duration_minutes=?,time_zone=?,repeat_rule=?,deadline_at=?,status=?,"
                    "goal_id=?,version=?,updated_at=?,audit_ref=? "
                    "WHERE tenant_id=? AND subject_ref=? AND schedule_id=? AND version=?",
                    (
                        schedule.title,
                        schedule.schedule_kind,
                        executor.date_value(schedule.starts_at),
                        schedule.duration_minutes,
                        schedule.time_zone,
                        schedule.repeat_rule,
                        _optional_instant(executor, schedule.deadline_at),
                        schedule.status,
                        None if schedule.goal_id is None else executor.id_value(schedule.goal_id),
                        schedule.version,
                        executor.date_value(schedule.updated_at),
                        executor.id_value(schedule.audit_ref),
                        tenant,
                        subject,
                        executor.id_value(schedule.schedule_id),
                        expected_version,
                    ),
                )
                if updated.rowcount != 1:
                    raise VersionConflict(
                        current_version=self._current_schedule_version(
                            executor, tenant, subject, schedule.schedule_id
                        )
                    )
            effect_id = f"{schedule.schedule_id}:{schedule.version}"
            executor.execute(
                "UPDATE personal_schedule_receipts SET effect_id=?, schedule_version=?, "
                "submission_status='committed' "
                "WHERE tenant_id=? AND subject_ref=? AND operation_key=?",
                (effect_id, schedule.version, tenant, subject, operation_key),
            )
            row = self._schedule_receipt_row_tx(executor, context, operation_key)
            if row is None:
                raise RuntimeError("schedule receipt disappeared after commit")
            return self._schedule_receipt_from_row(row)

    def get_sync_receipt(
        self,
        context: TrustedPersonalContext,
        operation_key: str,
    ) -> ScheduleSyncReceipt | None:
        with self.database.transaction() as executor:
            return self._sync_receipt_tx(executor, context, operation_key)

    def record_sync_request(
        self,
        context: TrustedPersonalContext,
        *,
        receipt: ScheduleSyncReceipt,
    ) -> ScheduleSyncReceipt:
        with self.database.transaction() as executor:
            inserted = executor.execute(
                "INSERT INTO personal_schedule_sync_receipts ("
                + _SYNC_RECEIPT_COLUMNS
                + ") VALUES (?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(tenant_id, subject_ref, operation_key) DO NOTHING",
                (
                    executor.id_value(receipt.receipt_id),
                    executor.id_value(receipt.tenant_id),
                    executor.id_value(receipt.subject_ref),
                    receipt.operation_key,
                    receipt.request_hash,
                    executor.id_value(receipt.schedule_id),
                    receipt.sync_target,
                    receipt.sync_status,
                    executor.date_value(receipt.requested_at),
                    executor.id_value(receipt.audit_ref),
                    receipt.schema_version,
                ),
            )
            if inserted.rowcount != 1:
                existing = self._sync_receipt_tx(executor, context, receipt.operation_key)
                if existing is None:
                    raise RuntimeError("sync receipt reservation was lost")
                if existing.request_hash != receipt.request_hash:
                    raise IdempotencyConflict("schedule sync key was reused with different content")
                return existing
            return receipt

    def _get_schedule_tx(
        self,
        executor: SqlExecutor,
        context: TrustedPersonalContext,
        schedule_id: str,
    ) -> Schedule | None:
        row = executor.execute(
            f"SELECT {_SCHEDULE_COLUMNS} FROM personal_schedules "
            "WHERE tenant_id=? AND subject_ref=? AND schedule_id=?",
            (
                executor.id_value(context.tenant_id),
                executor.id_value(context.subject_ref),
                executor.id_value(schedule_id),
            ),
        ).fetchone()
        return None if row is None else self._schedule_from_row(row)

    def _current_schedule_version(
        self,
        executor: SqlExecutor,
        tenant: object,
        subject: object,
        schedule_id: str,
    ) -> int | None:
        row = executor.execute(
            "SELECT version FROM personal_schedules "
            "WHERE tenant_id=? AND subject_ref=? AND schedule_id=?",
            (tenant, subject, executor.id_value(schedule_id)),
        ).fetchone()
        return None if row is None else int(row["version"])

    def _schedule_receipt_row_tx(
        self,
        executor: SqlExecutor,
        context: TrustedPersonalContext,
        operation_key: str,
    ) -> Any:
        return executor.execute(
            f"SELECT {_SCHEDULE_RECEIPT_COLUMNS} FROM personal_schedule_receipts "
            "WHERE tenant_id=? AND subject_ref=? AND operation_key=?",
            (
                executor.id_value(context.tenant_id),
                executor.id_value(context.subject_ref),
                operation_key,
            ),
        ).fetchone()

    def _sync_receipt_tx(
        self,
        executor: SqlExecutor,
        context: TrustedPersonalContext,
        operation_key: str,
    ) -> ScheduleSyncReceipt | None:
        row = executor.execute(
            f"SELECT {_SYNC_RECEIPT_COLUMNS} FROM personal_schedule_sync_receipts "
            "WHERE tenant_id=? AND subject_ref=? AND operation_key=?",
            (
                executor.id_value(context.tenant_id),
                executor.id_value(context.subject_ref),
                operation_key,
            ),
        ).fetchone()
        if row is None:
            return None
        return ScheduleSyncReceipt(
            schema_version=str(row["schema_version"]),
            receipt_id=str(row["receipt_id"]),
            tenant_id=str(row["tenant_id"]),
            subject_ref=str(row["subject_ref"]),
            operation_key=str(row["operation_key"]),
            request_hash=str(row["request_hash"]),
            schedule_id=str(row["schedule_id"]),
            sync_target=str(row["sync_target"]),
            sync_status=str(row["sync_status"]),
            requested_at=_iso(row["requested_at"]),
            audit_ref=str(row["audit_ref"]),
        )

    def _schedule_from_row(self, row: Any) -> Schedule:
        return Schedule(
            schema_version=str(row["schema_version"]),
            schedule_id=str(row["schedule_id"]),
            tenant_id=str(row["tenant_id"]),
            subject_ref=str(row["subject_ref"]),
            title=str(row["title"]),
            schedule_kind=str(row["schedule_kind"]),
            starts_at=_iso(row["starts_at"]),
            duration_minutes=int(row["duration_minutes"]),
            time_zone=str(row["time_zone"]),
            repeat_rule=_optional_text(row["repeat_rule"]),
            deadline_at=_optional_iso(row["deadline_at"]),
            status=str(row["status"]),
            goal_id=_optional_text(row["goal_id"]),
            version=int(row["version"]),
            created_at=_iso(row["created_at"]),
            updated_at=_iso(row["updated_at"]),
            audit_ref=str(row["audit_ref"]),
        )

    def _schedule_receipt_from_row(self, row: Any) -> ScheduleOperationReceipt:
        version = _optional_int(row["schedule_version"])
        if version is None or row["effect_id"] is None:
            raise RuntimeError("committed schedule receipt is missing its effect")
        return ScheduleOperationReceipt(
            schema_version=str(row["schema_version"]),
            receipt_id=str(row["receipt_id"]),
            tenant_id=str(row["tenant_id"]),
            subject_ref=str(row["subject_ref"]),
            operation_key=str(row["operation_key"]),
            request_hash=str(row["request_hash"]),
            effect_id=str(row["effect_id"]),
            schedule_id=str(row["schedule_id"]),
            schedule_version=version,
            submitted_at=_iso(row["submitted_at"]),
            audit_ref=str(row["audit_ref"]),
        )

    def _schedule_parameters(
        self,
        executor: SqlExecutor,
        schedule: Schedule,
    ) -> tuple[Any, ...]:
        return (
            executor.id_value(schedule.schedule_id),
            executor.id_value(schedule.tenant_id),
            executor.id_value(schedule.subject_ref),
            schedule.schema_version,
            schedule.title,
            schedule.schedule_kind,
            executor.date_value(schedule.starts_at),
            schedule.duration_minutes,
            schedule.time_zone,
            schedule.repeat_rule,
            _optional_instant(executor, schedule.deadline_at),
            schedule.status,
            None if schedule.goal_id is None else executor.id_value(schedule.goal_id),
            schedule.version,
            executor.date_value(schedule.created_at),
            executor.date_value(schedule.updated_at),
            executor.id_value(schedule.audit_ref),
        )


def _optional_instant(executor: SqlExecutor, value: str | None) -> object:
    return None if value is None else executor.date_value(value)
