from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any, Literal

from otakuneko_infrastructure.database import PostgresDatabase, SqlExecutor, SqliteDatabase
from otakuneko_personal.account_snapshot_evidence import ACCOUNT_SNAPSHOT_OWNER_SERVICE
from otakuneko_personal.contracts import (
    Evidence,
    PersonalTask,
    SourceRef,
    TrustedPersonalContext,
)
from otakuneko_personal.errors import IdempotencyConflict, VersionConflict
from otakuneko_personal.learning_contracts import (
    EvidenceProgressRecord,
    LearningSettingReceipt,
    LearningSettings,
    RunOutcomeRecord,
    TaskQuerySubmissionRecord,
)
from otakuneko_personal.settings import normalize_background_budget
from otakuneko_personal_infrastructure.repository import PersonalRepository

_TERMINAL_STATUSES = frozenset({"succeeded", "failed", "cancelled", "skipped"})


def _iso(value: Any) -> str:
    if isinstance(value, datetime):
        return value.isoformat().replace("+00:00", "Z")
    return str(value)


def _optional_iso(value: Any) -> str | None:
    return None if value is None else _iso(value)


class PersonalLearningRepository:
    """Persistence for learning switches, analysis tasks, submissions and outcomes."""

    def __init__(self, database: SqliteDatabase | PostgresDatabase) -> None:
        self.database = database
        self._personal = PersonalRepository(database)

    # -- tasks ---------------------------------------------------------

    def add_task(self, task: PersonalTask) -> None:
        self._personal.add_task(task)

    def background_dispatch_count(self, tenant_id: str, subject_ref: str, utc_date: str) -> int:
        parsed_date = date.fromisoformat(utc_date)
        database_date: Any = parsed_date if self.database.dialect == "postgresql" else utc_date
        with self.database.transaction() as executor:
            row = executor.execute(
                "SELECT dispatched_runs FROM personal_background_dispatch_counters "
                "WHERE tenant_id=? AND subject_ref=? AND utc_date=?",
                (
                    executor.id_value(tenant_id),
                    executor.id_value(subject_ref),
                    database_date,
                ),
            ).fetchone()
        return int(row["dispatched_runs"]) if row is not None else 0

    def has_background_dispatch_reservation(
        self, tenant_id: str, subject_ref: str, task_id: str
    ) -> bool:
        """Whether this task already holds a daily dispatch reservation."""

        with self.database.transaction() as executor:
            row = executor.execute(
                "SELECT 1 FROM personal_background_dispatch_reservations "
                "WHERE tenant_id=? AND subject_ref=? AND task_id=?",
                (
                    executor.id_value(tenant_id),
                    executor.id_value(subject_ref),
                    executor.id_value(task_id),
                ),
            ).fetchone()
        return row is not None

    def latest_source_event_consumed_at(self, tenant_id: str, subject_ref: str) -> str | None:
        """Latest timestamp at which conversation events were consumed for learning."""

        with self.database.transaction() as executor:
            row = executor.execute(
                "SELECT MAX(consumed_at) AS consumed_at FROM personal_source_event_progress "
                "WHERE tenant_id=? AND subject_ref=? AND owner_service='session'",
                (executor.id_value(tenant_id), executor.id_value(subject_ref)),
            ).fetchone()
        value = None if row is None else row["consumed_at"]
        return str(value) if value is not None else None

    def pending_analysis_evidence_count(self, tenant_id: str, subject_ref: str) -> int:
        """Count consumed conversation evidence still waiting for incremental analysis."""

        with self.database.transaction() as executor:
            row = executor.execute(
                "SELECT COUNT(*) AS total FROM personal_source_event_progress "
                "WHERE tenant_id=? AND subject_ref=? AND owner_service='session' "
                "AND evidence_status='registered' AND analysis_status='pending'",
                (executor.id_value(tenant_id), executor.id_value(subject_ref)),
            ).fetchone()
        return int(row["total"]) if row is not None else 0

    def reserve_background_dispatch(
        self,
        task: PersonalTask,
        *,
        utc_date: str,
        max_runs_per_day: int,
        settings_version: int,
        reserved_at: str,
        audit_ref: str,
    ) -> bool:
        """Atomically reserve one daily dispatch, deduplicated globally by task id.

        Returns ``False`` at the configured limit. A successful reservation survives
        restarts and is returned as successful on retries, including retries on a later
        UTC date after an unknown Task Query submission.
        """

        parsed_date = date.fromisoformat(utc_date)
        database_date: Any = parsed_date if self.database.dialect == "postgresql" else utc_date
        if max_runs_per_day < 1 or settings_version < 1:
            raise ValueError("background dispatch limits and settings version must be positive")
        query_key = f"personal-task:{task.task_id}"
        learning_snapshot = task.budget_snapshot.get("personal_learning", {})
        if not isinstance(learning_snapshot, dict):
            learning_snapshot = {}
        frozen_settings_version = settings_version
        source_scope = [
            {"source_ref_id": ref.source_ref_id, "source_version": ref.source_version}
            for ref in task.source_scope
        ]
        evidence_refs = [
            {"evidence_id": ref.evidence_id, "version": ref.version}
            for ref in task.exact_evidence_refs
        ]
        with self.database.transaction() as executor:
            settings_row = executor.execute(
                "SELECT incremental_enabled,dreaming_enabled,historical_lookback_enabled,"
                "external_sources_enabled,background_budget_json,version "
                "FROM personal_learning_settings WHERE tenant_id=? AND subject_ref=?",
                (
                    executor.id_value(task.tenant_id),
                    executor.id_value(task.subject_ref),
                ),
            ).fetchone()
            if settings_row is None:
                return False
            frozen_settings_version = int(settings_row["version"])
            lane = learning_snapshot.get("learning_lane")
            lane_enabled = (
                bool(settings_row["incremental_enabled"])
                if lane == "incremental"
                else bool(settings_row["dreaming_enabled"])
                if lane == "dreaming"
                else False
            )
            if (
                not lane_enabled
                or (
                    learning_snapshot.get("requires_historical_lookback") is True
                    and not bool(settings_row["historical_lookback_enabled"])
                )
                or (
                    learning_snapshot.get("requires_external_source") is True
                    and not bool(settings_row["external_sources_enabled"])
                )
            ):
                return False
            try:
                current_budget = normalize_background_budget(
                    executor.json_result(settings_row["background_budget_json"])
                )
            except (TypeError, ValueError):
                return False
            frozen_evidence_limit = task.budget_snapshot.get(
                "max_evidence_items_per_run", current_budget["max_evidence_items_per_run"]
            )
            if (
                isinstance(frozen_evidence_limit, bool)
                or not isinstance(frozen_evidence_limit, int)
                or len(task.exact_evidence_refs)
                > min(frozen_evidence_limit, current_budget["max_evidence_items_per_run"])
            ):
                return False
            # The daily dispatch counter is an account-level budget, so it follows the
            # current setting. A task's frozen snapshot still bounds per-run cost (the
            # evidence limit above) but must not pin the daily capacity, otherwise a
            # raised limit could never drain tasks queued under an older, tighter budget.
            effective_run_limit = min(
                max_runs_per_day,
                current_budget["max_runs_per_day"],
            )
            executor.execute(
                "INSERT INTO personal_background_dispatch_counters(tenant_id,subject_ref,utc_date,"
                "dispatched_runs,version,updated_at,audit_ref) VALUES(?,?,?,0,1,?,?) "
                "ON CONFLICT(tenant_id,subject_ref,utc_date) DO NOTHING",
                (
                    executor.id_value(task.tenant_id),
                    executor.id_value(task.subject_ref),
                    database_date,
                    executor.date_value(reserved_at),
                    executor.id_value(audit_ref),
                ),
            )
            existing = executor.execute(
                "SELECT query_key FROM personal_background_dispatch_reservations "
                "WHERE tenant_id=? AND subject_ref=? AND task_id=?",
                (
                    executor.id_value(task.tenant_id),
                    executor.id_value(task.subject_ref),
                    executor.id_value(task.task_id),
                ),
            ).fetchone()
            if existing is not None:
                if str(existing["query_key"]) != query_key:
                    raise IdempotencyConflict("background task reservation key changed")
                return True

            incremented = executor.execute(
                "UPDATE personal_background_dispatch_counters "
                "SET dispatched_runs=dispatched_runs+1,"
                "version=version+1,updated_at=?,audit_ref=? WHERE tenant_id=? AND subject_ref=? "
                "AND utc_date=? AND dispatched_runs < ?",
                (
                    executor.date_value(reserved_at),
                    executor.id_value(audit_ref),
                    executor.id_value(task.tenant_id),
                    executor.id_value(task.subject_ref),
                    database_date,
                    effective_run_limit,
                ),
            )
            if incremented.rowcount != 1:
                existing = executor.execute(
                    "SELECT query_key FROM personal_background_dispatch_reservations "
                    "WHERE tenant_id=? AND subject_ref=? AND task_id=?",
                    (
                        executor.id_value(task.tenant_id),
                        executor.id_value(task.subject_ref),
                        executor.id_value(task.task_id),
                    ),
                ).fetchone()
                return bool(existing is not None and str(existing["query_key"]) == query_key)

            inserted = executor.execute(
                "INSERT INTO personal_background_dispatch_reservations(tenant_id,subject_ref,"
                "task_id,utc_date,settings_version,query_key,source_scope_json,evidence_refs_json,"
                "reserved_at,audit_ref,schema_version) VALUES(?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(tenant_id,subject_ref,task_id) DO NOTHING",
                (
                    executor.id_value(task.tenant_id),
                    executor.id_value(task.subject_ref),
                    executor.id_value(task.task_id),
                    database_date,
                    frozen_settings_version,
                    query_key,
                    executor.json_value(source_scope),
                    executor.json_value(evidence_refs),
                    executor.date_value(reserved_at),
                    executor.id_value(audit_ref),
                    "1.0",
                ),
            )
            if inserted.rowcount == 1:
                return True

            # A concurrent retry reserved the stable task key after our initial read.
            # Undo this transaction's counter increment before returning the winner.
            executor.execute(
                "UPDATE personal_background_dispatch_counters "
                "SET dispatched_runs=dispatched_runs-1,"
                "version=version+1,updated_at=?,audit_ref=? WHERE tenant_id=? AND subject_ref=? "
                "AND utc_date=? AND dispatched_runs > 0",
                (
                    executor.date_value(reserved_at),
                    executor.id_value(audit_ref),
                    executor.id_value(task.tenant_id),
                    executor.id_value(task.subject_ref),
                    database_date,
                ),
            )
            existing = executor.execute(
                "SELECT query_key FROM personal_background_dispatch_reservations "
                "WHERE tenant_id=? AND subject_ref=? AND task_id=?",
                (
                    executor.id_value(task.tenant_id),
                    executor.id_value(task.subject_ref),
                    executor.id_value(task.task_id),
                ),
            ).fetchone()
            if existing is None or str(existing["query_key"]) != query_key:
                raise RuntimeError("background dispatch reservation conflict did not resolve")
            return True

    def release_background_dispatch(
        self,
        tenant_id: str,
        subject_ref: str,
        task_id: str,
        *,
        released_at: str,
        audit_ref: str,
    ) -> bool:
        """Return one reserved daily dispatch for a task that will never run.

        Returns ``False`` when the task holds no reservation (it was skipped before
        dispatch), which callers treat as a no-op. The reservation row is the dedupe
        key, so releasing twice cannot decrement the counter twice.
        """

        with self.database.transaction() as executor:
            reservation = executor.execute(
                "SELECT utc_date FROM personal_background_dispatch_reservations "
                "WHERE tenant_id=? AND subject_ref=? AND task_id=?",
                (
                    executor.id_value(tenant_id),
                    executor.id_value(subject_ref),
                    executor.id_value(task_id),
                ),
            ).fetchone()
            if reservation is None:
                return False
            deleted = executor.execute(
                "DELETE FROM personal_background_dispatch_reservations "
                "WHERE tenant_id=? AND subject_ref=? AND task_id=?",
                (
                    executor.id_value(tenant_id),
                    executor.id_value(subject_ref),
                    executor.id_value(task_id),
                ),
            )
            if deleted.rowcount != 1:
                return False
            executor.execute(
                "UPDATE personal_background_dispatch_counters "
                "SET dispatched_runs=dispatched_runs-1,version=version+1,updated_at=?,audit_ref=? "
                "WHERE tenant_id=? AND subject_ref=? AND utc_date=? AND dispatched_runs > 0",
                (
                    executor.date_value(released_at),
                    executor.id_value(audit_ref),
                    executor.id_value(tenant_id),
                    executor.id_value(subject_ref),
                    reservation["utc_date"],
                ),
            )
            return True

    def get_task(self, tenant_id: str, subject_ref: str, task_id: str) -> PersonalTask | None:
        return self._personal.get_task(tenant_id, subject_ref, task_id)

    def get_evidence(self, tenant_id: str, subject_ref: str, evidence_id: str) -> Evidence | None:
        return self._personal.get_evidence(tenant_id, subject_ref, evidence_id)

    def get_source(self, tenant_id: str, subject_ref: str, source_ref_id: str) -> SourceRef | None:
        return self._personal.get_source(tenant_id, subject_ref, source_ref_id)

    def list_enabled_subjects(
        self,
        *,
        after: tuple[str, str] | None = None,
        limit: int = 50,
    ) -> tuple[tuple[str, str], ...]:
        """Return a bounded keyset page of subjects with a background lane enabled."""
        if not 1 <= limit <= 500:
            raise ValueError("subject page limit must be between 1 and 500")
        # Bind real booleans instead of the integer literal 1: PostgreSQL stores
        # these columns as BOOLEAN (SQLite as INTEGER) and only the dialect
        # replaces placeholders, so a literal comparison fails on PostgreSQL.
        sql = (
            "SELECT tenant_id,subject_ref FROM personal_learning_settings "
            "WHERE (incremental_enabled=? OR dreaming_enabled=?)"
        )
        with self.database.transaction() as executor:
            parameters: list[Any] = [True, True]
            if after is not None:
                sql += " AND (tenant_id>? OR (tenant_id=? AND subject_ref>?))"
                parameters.extend(
                    [
                        executor.id_value(after[0]),
                        executor.id_value(after[0]),
                        executor.id_value(after[1]),
                    ]
                )
            sql += " ORDER BY tenant_id,subject_ref LIMIT ?"
            rows = executor.execute(sql, (*parameters, limit)).fetchall()
        return tuple((str(row["tenant_id"]), str(row["subject_ref"])) for row in rows)

    def list_pending_analysis_evidence(
        self,
        tenant_id: str,
        subject_ref: str,
        *,
        limit: int = 20,
    ) -> tuple[tuple[Evidence, SourceRef], ...]:
        """Recover registered evidence not yet covered by durable analysis progress."""
        if not 1 <= limit <= 20:
            raise ValueError("analysis evidence page limit must be between 1 and 20")
        with self.database.transaction() as executor:
            rows = executor.execute(
                "SELECT evidence_id FROM ("
                "SELECT e.evidence_id AS evidence_id FROM personal_source_event_progress p "
                "JOIN personal_evidence e ON e.tenant_id=p.tenant_id "
                "AND e.subject_ref=p.subject_ref AND e.evidence_id=p.evidence_id "
                "JOIN personal_sources s ON s.tenant_id=e.tenant_id "
                "AND s.subject_ref=e.subject_ref AND s.source_ref_id=e.source_ref_id "
                "WHERE p.tenant_id=? AND p.subject_ref=? AND p.owner_service='session' "
                "AND p.evidence_status='registered' AND p.analysis_status='pending' "
                "AND e.valid_status='valid' AND s.source_version=p.source_version "
                "AND NOT EXISTS (SELECT 1 FROM personal_evidence_progress ep "
                "WHERE ep.tenant_id=e.tenant_id AND ep.subject_ref=e.subject_ref "
                "AND ep.evidence_id=e.evidence_id AND ep.evidence_version=e.version) "
                "UNION "
                "SELECT e.evidence_id AS evidence_id FROM personal_evidence e "
                "JOIN personal_sources s ON s.tenant_id=e.tenant_id "
                "AND s.subject_ref=e.subject_ref AND s.source_ref_id=e.source_ref_id "
                "WHERE e.tenant_id=? AND e.subject_ref=? AND s.owner_service=? "
                "AND e.valid_status='valid' "
                "AND NOT EXISTS (SELECT 1 FROM personal_evidence_progress ep "
                "WHERE ep.tenant_id=e.tenant_id AND ep.subject_ref=e.subject_ref "
                "AND ep.evidence_id=e.evidence_id AND ep.evidence_version=e.version)) "
                "ORDER BY evidence_id LIMIT ?",
                (
                    executor.id_value(tenant_id),
                    executor.id_value(subject_ref),
                    executor.id_value(tenant_id),
                    executor.id_value(subject_ref),
                    ACCOUNT_SNAPSHOT_OWNER_SERVICE,
                    limit,
                ),
            ).fetchall()
        candidates: list[tuple[Evidence, SourceRef]] = []
        for row in rows:
            evidence = self.get_evidence(tenant_id, subject_ref, str(row["evidence_id"]))
            if evidence is None:
                continue
            source = self.get_source(tenant_id, subject_ref, evidence.source_ref_id)
            if source is not None and source.source_version:
                candidates.append((evidence, source))
        return tuple(candidates)

    def is_forgotten_source_span(
        self, tenant_id: str, subject_ref: str, source_ref_id: str, source_span_ref: str
    ) -> bool:
        return self._personal.is_forgotten_source_span(
            tenant_id, subject_ref, source_ref_id, source_span_ref
        )

    def update_task(
        self, task: PersonalTask, *, expected_version: int | None = None
    ) -> PersonalTask:
        expected = task.version - 1 if expected_version is None else expected_version
        with self.database.transaction() as executor:
            updated = executor.execute(
                "UPDATE personal_tasks SET status=?,attempt=?,receipt_refs_json=?,"
                "linked_query_id=?,linked_run_id=?,result_ref=?,version=?,updated_at=?,"
                "audit_ref=? WHERE tenant_id=? AND subject_ref=? AND task_id=? AND version=?",
                (
                    task.status,
                    task.attempt,
                    executor.json_value(task.receipt_refs),
                    executor.id_value(task.linked_query_id) if task.linked_query_id else None,
                    executor.id_value(task.linked_run_id) if task.linked_run_id else None,
                    task.result_ref,
                    task.version,
                    executor.date_value(task.updated_at),
                    executor.id_value(task.audit_ref),
                    executor.id_value(task.tenant_id),
                    executor.id_value(task.subject_ref),
                    executor.id_value(task.task_id),
                    expected,
                ),
            )
            if updated.rowcount != 1:
                row = executor.execute(
                    "SELECT version FROM personal_tasks WHERE tenant_id=? AND subject_ref=? "
                    "AND task_id=?",
                    (
                        executor.id_value(task.tenant_id),
                        executor.id_value(task.subject_ref),
                        executor.id_value(task.task_id),
                    ),
                ).fetchone()
                current = int(row["version"]) if row is not None else None
                raise VersionConflict(current_version=current)
        return task

    def list_tasks(
        self,
        tenant_id: str,
        subject_ref: str,
        *,
        limit: int,
        position: tuple[str, str] | None = None,
        status: str | None = None,
    ) -> tuple[tuple[PersonalTask, ...], str | None]:
        from otakuneko_personal.tasks import encode_task_cursor

        clauses = ["tenant_id=?", "subject_ref=?"]
        parameters: list[Any] = [tenant_id, subject_ref]
        if position is not None:
            created_at, task_id = position
            if self.database.dialect == "postgresql":
                clauses.append("(created_at < ? OR (created_at = ? AND task_id::text < ?))")
            else:
                clauses.append("(created_at < ? OR (created_at = ? AND task_id < ?))")
            parameters.extend([created_at, created_at, task_id])
        if status is not None:
            clauses.append("status=?")
            parameters.append(status)
        sql = (
            "SELECT task_id FROM personal_tasks WHERE "
            + " AND ".join(clauses)
            + " ORDER BY created_at DESC, task_id DESC LIMIT ?"
        )
        with self.database.transaction() as executor:
            rows = executor.execute(sql, (*parameters, limit + 1)).fetchall()
        task_ids = [str(row["task_id"]) for row in rows]
        tasks = tuple(
            task
            for task_id in task_ids[:limit]
            if (task := self._personal.get_task(tenant_id, subject_ref, task_id)) is not None
        )
        next_cursor = encode_task_cursor(tasks[-1]) if len(rows) > limit and tasks else None
        return tasks, next_cursor

    def count_tasks(
        self,
        tenant_id: str,
        subject_ref: str,
        *,
        status: str | None = None,
    ) -> int:
        """Count analysis tasks for the subject, ignoring pagination."""

        clauses = ["tenant_id=?", "subject_ref=?"]
        parameters: list[Any] = [tenant_id, subject_ref]
        if status is not None:
            clauses.append("status=?")
            parameters.append(status)
        sql = "SELECT COUNT(*) AS total FROM personal_tasks WHERE " + " AND ".join(clauses)
        with self.database.transaction() as executor:
            row = executor.execute(sql, tuple(parameters)).fetchone()
        return int(row["total"]) if row is not None else 0

    # -- learning settings --------------------------------------------

    def get_settings(self, tenant_id: str, subject_ref: str) -> LearningSettings | None:
        with self.database.transaction() as executor:
            return self._get_settings_tx(executor, tenant_id, subject_ref)

    def _get_settings_tx(
        self, executor: SqlExecutor, tenant_id: str, subject_ref: str
    ) -> LearningSettings | None:
        row = executor.execute(
            "SELECT schema_version,tenant_id,subject_ref,online_enabled,incremental_enabled,"
            "dreaming_enabled,historical_lookback_enabled,external_sources_enabled,informed_at,"
            "background_budget_json,version,updated_at,audit_ref FROM personal_learning_settings "
            "WHERE tenant_id=? AND subject_ref=?",
            (executor.id_value(tenant_id), executor.id_value(subject_ref)),
        ).fetchone()
        if row is None:
            return None
        return LearningSettings(
            schema_version=str(row["schema_version"]),
            tenant_id=str(row["tenant_id"]),
            subject_ref=str(row["subject_ref"]),
            online_enabled=bool(row["online_enabled"]),
            incremental_enabled=bool(row["incremental_enabled"]),
            dreaming_enabled=bool(row["dreaming_enabled"]),
            historical_lookback_enabled=bool(row["historical_lookback_enabled"]),
            external_sources_enabled=bool(row["external_sources_enabled"]),
            informed_at=_optional_iso(row["informed_at"]),
            background_budget=executor.json_result(row["background_budget_json"]),
            version=int(row["version"]),
            updated_at=_iso(row["updated_at"]),
            audit_ref=str(row["audit_ref"]),
        )

    def insert_settings(self, settings: LearningSettings) -> LearningSettings:
        with self.database.transaction() as executor:
            payload = self._settings_columns(executor, settings)
            inserted = executor.execute(
                "INSERT INTO personal_learning_settings(schema_version,tenant_id,subject_ref,"
                "online_enabled,incremental_enabled,dreaming_enabled,"
                "historical_lookback_enabled,external_sources_enabled,informed_at,"
                "background_budget_json,version,updated_at,audit_ref) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(tenant_id,subject_ref) DO NOTHING",
                payload,
            )
            if inserted.rowcount == 1:
                return settings
            existing = self._get_settings_tx(executor, settings.tenant_id, settings.subject_ref)
            if existing is None:
                raise RuntimeError("learning settings insert did not persist")
            return existing

    def update_settings(
        self, settings: LearningSettings, *, expected_version: int
    ) -> LearningSettings:
        with self.database.transaction() as executor:
            updated = executor.execute(
                "UPDATE personal_learning_settings SET schema_version=?,online_enabled=?,"
                "incremental_enabled=?,dreaming_enabled=?,historical_lookback_enabled=?,"
                "external_sources_enabled=?,informed_at=?,background_budget_json=?,version=?,"
                "updated_at=?,audit_ref=? WHERE tenant_id=? AND subject_ref=? AND version=?",
                (
                    settings.schema_version,
                    settings.online_enabled,
                    settings.incremental_enabled,
                    settings.dreaming_enabled,
                    settings.historical_lookback_enabled,
                    settings.external_sources_enabled,
                    executor.date_value(settings.informed_at) if settings.informed_at else None,
                    executor.json_value(dict(settings.background_budget)),
                    settings.version,
                    executor.date_value(settings.updated_at),
                    executor.id_value(settings.audit_ref),
                    executor.id_value(settings.tenant_id),
                    executor.id_value(settings.subject_ref),
                    expected_version,
                ),
            )
            if updated.rowcount != 1:
                current = self._get_settings_tx(executor, settings.tenant_id, settings.subject_ref)
                raise VersionConflict(current_version=current.version if current else None)
        return settings

    @staticmethod
    def _settings_columns(executor: SqlExecutor, settings: LearningSettings) -> tuple[Any, ...]:
        values: tuple[Any, ...] = (
            settings.schema_version,
            executor.id_value(settings.tenant_id),
            executor.id_value(settings.subject_ref),
            settings.online_enabled,
            settings.incremental_enabled,
            settings.dreaming_enabled,
            settings.historical_lookback_enabled,
            settings.external_sources_enabled,
            executor.date_value(settings.informed_at) if settings.informed_at else None,
            executor.json_value(dict(settings.background_budget)),
            settings.version,
            executor.date_value(settings.updated_at),
            executor.id_value(settings.audit_ref),
        )
        return values

    def add_setting_receipt(self, receipt: LearningSettingReceipt) -> LearningSettingReceipt:
        with self.database.transaction() as executor:
            inserted = executor.execute(
                "INSERT INTO personal_learning_setting_receipts(receipt_id,tenant_id,subject_ref,"
                "operation_key,request_hash,settings_version,settings_json,submitted_at,audit_ref,"
                "schema_version) VALUES(?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(tenant_id,subject_ref,operation_key) DO NOTHING",
                (
                    executor.id_value(receipt.receipt_id),
                    executor.id_value(receipt.tenant_id),
                    executor.id_value(receipt.subject_ref),
                    receipt.operation_key,
                    receipt.request_hash,
                    receipt.settings_version,
                    executor.json_value(receipt.settings_json),
                    executor.date_value(receipt.submitted_at),
                    executor.id_value(receipt.audit_ref),
                    receipt.schema_version,
                ),
            )
            if inserted.rowcount != 1:
                existing = self._get_receipt_tx(
                    executor, receipt.tenant_id, receipt.subject_ref, receipt.operation_key
                )
                if existing is None or existing.request_hash != receipt.request_hash:
                    raise IdempotencyConflict(
                        "learning settings operation key was reused with different content"
                    )
                return existing
        return receipt

    def apply_settings_update(
        self,
        settings: LearningSettings,
        *,
        expected_version: int,
        receipt: LearningSettingReceipt,
        revoke_lanes: tuple[str, ...] = (),
    ) -> LearningSettings:
        """Persist a versioned settings update together with its replay receipt.

        Both rows share one transaction so a crash can never leave an applied
        settings version without the receipt that makes the retry idempotent.
        """

        with self.database.transaction() as executor:
            updated = executor.execute(
                "UPDATE personal_learning_settings SET schema_version=?,online_enabled=?,"
                "incremental_enabled=?,dreaming_enabled=?,historical_lookback_enabled=?,"
                "external_sources_enabled=?,informed_at=?,background_budget_json=?,version=?,"
                "updated_at=?,audit_ref=? WHERE tenant_id=? AND subject_ref=? AND version=?",
                (
                    settings.schema_version,
                    settings.online_enabled,
                    settings.incremental_enabled,
                    settings.dreaming_enabled,
                    settings.historical_lookback_enabled,
                    settings.external_sources_enabled,
                    executor.date_value(settings.informed_at) if settings.informed_at else None,
                    executor.json_value(dict(settings.background_budget)),
                    settings.version,
                    executor.date_value(settings.updated_at),
                    executor.id_value(settings.audit_ref),
                    executor.id_value(settings.tenant_id),
                    executor.id_value(settings.subject_ref),
                    expected_version,
                ),
            )
            if updated.rowcount != 1:
                current = self._get_settings_tx(executor, settings.tenant_id, settings.subject_ref)
                raise VersionConflict(current_version=current.version if current else None)
            self._cancel_queued_background_tasks_tx(
                executor,
                settings.tenant_id,
                settings.subject_ref,
                lanes=revoke_lanes,
                updated_at=settings.updated_at,
                audit_ref=settings.audit_ref,
            )
            inserted = executor.execute(
                "INSERT INTO personal_learning_setting_receipts(receipt_id,tenant_id,subject_ref,"
                "operation_key,request_hash,settings_version,settings_json,submitted_at,audit_ref,"
                "schema_version) VALUES(?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(tenant_id,subject_ref,operation_key) DO NOTHING",
                (
                    executor.id_value(receipt.receipt_id),
                    executor.id_value(receipt.tenant_id),
                    executor.id_value(receipt.subject_ref),
                    receipt.operation_key,
                    receipt.request_hash,
                    receipt.settings_version,
                    executor.json_value(receipt.settings_json),
                    executor.date_value(receipt.submitted_at),
                    executor.id_value(receipt.audit_ref),
                    receipt.schema_version,
                ),
            )
            if inserted.rowcount != 1:
                existing = self._get_receipt_tx(
                    executor, receipt.tenant_id, receipt.subject_ref, receipt.operation_key
                )
                if existing is None or existing.request_hash != receipt.request_hash:
                    raise IdempotencyConflict(
                        "learning settings operation key was reused with different content"
                    )
                return LearningSettings(**dict(existing.settings_json))
        return settings

    def _cancel_queued_background_tasks_tx(
        self,
        executor: SqlExecutor,
        tenant_id: str,
        subject_ref: str,
        *,
        lanes: tuple[str, ...],
        updated_at: str,
        audit_ref: str,
    ) -> None:
        for lane in lanes:
            if lane not in {"incremental", "dreaming"}:
                raise ValueError("unsupported Personal learning lane")
            if self.database.dialect == "postgresql":
                lane_predicate = (
                    "budget_snapshot_json->'personal_learning'->>'learning_lane'=? "
                    "AND budget_snapshot_json->'personal_learning'->>'background'='true'"
                )
            else:
                lane_predicate = (
                    "json_extract(budget_snapshot_json,'$.personal_learning.learning_lane')=? "
                    "AND json_extract(budget_snapshot_json,'$.personal_learning.background')=1"
                )
            executor.execute(
                "UPDATE personal_tasks SET status='cancelled',result_ref='authorization_revoked',"
                "version=version+1,updated_at=?,audit_ref=? WHERE tenant_id=? AND subject_ref=? "
                "AND status IN ('queued','waiting_authorization') AND " + lane_predicate,
                (
                    executor.date_value(updated_at),
                    executor.id_value(audit_ref),
                    executor.id_value(tenant_id),
                    executor.id_value(subject_ref),
                    lane,
                ),
            )

    def get_setting_receipt(
        self, tenant_id: str, subject_ref: str, operation_key: str
    ) -> LearningSettingReceipt | None:
        with self.database.transaction() as executor:
            return self._get_receipt_tx(executor, tenant_id, subject_ref, operation_key)

    def _get_receipt_tx(
        self, executor: SqlExecutor, tenant_id: str, subject_ref: str, operation_key: str
    ) -> LearningSettingReceipt | None:
        row = executor.execute(
            "SELECT receipt_id,tenant_id,subject_ref,operation_key,request_hash,"
            "settings_version,settings_json,submitted_at,audit_ref,schema_version "
            "FROM personal_learning_setting_receipts WHERE tenant_id=? AND subject_ref=? "
            "AND operation_key=?",
            (
                executor.id_value(tenant_id),
                executor.id_value(subject_ref),
                operation_key,
            ),
        ).fetchone()
        if row is None:
            return None
        return LearningSettingReceipt(
            receipt_id=str(row["receipt_id"]),
            tenant_id=str(row["tenant_id"]),
            subject_ref=str(row["subject_ref"]),
            operation_key=str(row["operation_key"]),
            request_hash=str(row["request_hash"]),
            settings_version=int(row["settings_version"]),
            settings_json=executor.json_result(row["settings_json"]),
            submitted_at=_iso(row["submitted_at"]),
            audit_ref=str(row["audit_ref"]),
            schema_version=str(row["schema_version"]),
        )

    # -- task query submissions ---------------------------------------

    def get_submission(
        self, tenant_id: str, subject_ref: str, query_key: str
    ) -> TaskQuerySubmissionRecord | None:
        with self.database.transaction() as executor:
            row = executor.execute(
                "SELECT query_key,task_id,query_id,request_hash "
                "FROM personal_task_query_submissions WHERE tenant_id=? AND subject_ref=? "
                "AND query_key=?",
                (
                    executor.id_value(tenant_id),
                    executor.id_value(subject_ref),
                    query_key,
                ),
            ).fetchone()
        return _submission_from_row(row) if row is not None else None

    def upsert_submission(
        self,
        tenant_id: str,
        subject_ref: str,
        record: TaskQuerySubmissionRecord,
        *,
        submitted_at: str,
        audit_ref: str,
    ) -> TaskQuerySubmissionRecord:
        with self.database.transaction() as executor:
            inserted = executor.execute(
                "INSERT INTO personal_task_query_submissions(tenant_id,subject_ref,query_key,"
                "task_id,query_id,request_hash,submitted_at,audit_ref,schema_version) "
                "VALUES(?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(tenant_id,subject_ref,query_key) DO NOTHING",
                (
                    executor.id_value(tenant_id),
                    executor.id_value(subject_ref),
                    record.query_key,
                    executor.id_value(record.task_id),
                    executor.id_value(record.query_id) if record.query_id else None,
                    record.request_hash,
                    executor.date_value(submitted_at),
                    executor.id_value(audit_ref),
                    "1.0",
                ),
            )
            if inserted.rowcount == 1:
                return record
            row = executor.execute(
                "SELECT query_key,task_id,query_id,request_hash "
                "FROM personal_task_query_submissions WHERE tenant_id=? AND subject_ref=? "
                "AND query_key=?",
                (
                    executor.id_value(tenant_id),
                    executor.id_value(subject_ref),
                    record.query_key,
                ),
            ).fetchone()
            if row is None:
                raise RuntimeError("task query submission uniqueness conflict did not resolve")
            existing = _submission_from_row(row)
            if existing.request_hash != record.request_hash:
                raise IdempotencyConflict(
                    "task query submission key was reused with different content"
                )
            if existing.query_id is None and record.query_id is not None:
                executor.execute(
                    "UPDATE personal_task_query_submissions SET query_id=? "
                    "WHERE tenant_id=? AND subject_ref=? AND query_key=?",
                    (
                        executor.id_value(record.query_id),
                        executor.id_value(tenant_id),
                        executor.id_value(subject_ref),
                        record.query_key,
                    ),
                )
                return record
            return existing

    # -- run outcomes --------------------------------------------------

    def get_outcome(self, tenant_id: str, subject_ref: str, run_id: str) -> RunOutcomeRecord | None:
        with self.database.transaction() as executor:
            row = executor.execute(
                "SELECT run_id,task_id,status,payload_json,observed_at,audit_ref "
                "FROM personal_run_outcomes WHERE tenant_id=? AND subject_ref=? AND run_id=?",
                (
                    executor.id_value(tenant_id),
                    executor.id_value(subject_ref),
                    executor.id_value(run_id),
                ),
            ).fetchone()
        return _outcome_from_row(row, self.database.dialect) if row is not None else None

    def add_outcome(
        self,
        tenant_id: str,
        subject_ref: str,
        record: RunOutcomeRecord,
    ) -> RunOutcomeRecord:
        with self.database.transaction() as executor:
            inserted = executor.execute(
                "INSERT INTO personal_run_outcomes(tenant_id,subject_ref,run_id,task_id,status,"
                "payload_json,observed_at,audit_ref,schema_version) VALUES(?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(tenant_id,subject_ref,run_id) DO NOTHING",
                (
                    executor.id_value(tenant_id),
                    executor.id_value(subject_ref),
                    executor.id_value(record.run_id),
                    executor.id_value(record.task_id),
                    record.status,
                    executor.json_value(dict(record.payload)),
                    executor.date_value(record.observed_at),
                    executor.id_value(record.audit_ref),
                    "1.0",
                ),
            )
            if inserted.rowcount == 1:
                return record
            row = executor.execute(
                "SELECT run_id,task_id,status,payload_json,observed_at,audit_ref "
                "FROM personal_run_outcomes WHERE tenant_id=? AND subject_ref=? AND run_id=?",
                (
                    executor.id_value(tenant_id),
                    executor.id_value(subject_ref),
                    executor.id_value(record.run_id),
                ),
            ).fetchone()
            if row is None:
                raise RuntimeError("run outcome uniqueness conflict did not resolve")
            existing = _outcome_from_row(row, self.database.dialect)
            if dict(existing.payload) != dict(record.payload) or existing.status != record.status:
                raise IdempotencyConflict("run outcome was already recorded with different content")
            return existing

    # -- evidence progress --------------------------------------------

    def add_evidence_progress(
        self,
        record: EvidenceProgressRecord,
        *,
        task: PersonalTask | None = None,
        context: TrustedPersonalContext | None = None,
    ) -> bool | None:
        with self.database.transaction() as executor:
            if (
                task is not None
                and task.trigger_source != "user"
                and (
                    context is None
                    or not self._background_result_authorized_tx(executor, task, record, context)
                )
            ):
                return None
            inserted = executor.execute(
                "INSERT INTO personal_evidence_progress(progress_id,tenant_id,subject_ref,task_id,"
                "evidence_id,evidence_version,source_ref_id,analyzed_at,audit_ref,schema_version) "
                "VALUES(?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(tenant_id,subject_ref,task_id,evidence_id) DO NOTHING",
                (
                    executor.id_value(record.progress_id),
                    executor.id_value(record.tenant_id),
                    executor.id_value(record.subject_ref),
                    executor.id_value(record.task_id),
                    executor.id_value(record.evidence_id),
                    record.evidence_version,
                    executor.id_value(record.source_ref_id),
                    executor.date_value(record.analyzed_at),
                    executor.id_value(record.audit_ref),
                    "1.0",
                ),
            )
            return bool(inserted.rowcount == 1)

    def _background_result_authorized_tx(
        self,
        executor: SqlExecutor,
        task: PersonalTask,
        record: EvidenceProgressRecord,
        context: TrustedPersonalContext,
    ) -> bool:
        if (
            task.tenant_id != context.tenant_id
            or task.subject_ref != context.subject_ref
            or task.authorization_ref != context.authorization_ref
            or task.authorization_version != context.authorization_version
            or record.tenant_id != task.tenant_id
            or record.subject_ref != task.subject_ref
            or record.task_id != task.task_id
        ):
            return False
        snapshot = task.budget_snapshot.get("personal_learning", {})
        if not isinstance(snapshot, dict) or snapshot.get("background") is not True:
            return False
        lane = snapshot.get("learning_lane")
        lock_clause = " FOR SHARE" if self.database.dialect == "postgresql" else ""
        settings_row = executor.execute(
            "SELECT incremental_enabled,dreaming_enabled,historical_lookback_enabled,"
            "external_sources_enabled,background_budget_json FROM personal_learning_settings "
            "WHERE tenant_id=? AND subject_ref=?" + lock_clause,
            (
                executor.id_value(task.tenant_id),
                executor.id_value(task.subject_ref),
            ),
        ).fetchone()
        if settings_row is None:
            return False
        lane_enabled = (
            bool(settings_row["incremental_enabled"])
            if lane == "incremental"
            else bool(settings_row["dreaming_enabled"])
            if lane == "dreaming"
            else False
        )
        if (
            not lane_enabled
            or (
                snapshot.get("requires_historical_lookback") is True
                and not bool(settings_row["historical_lookback_enabled"])
            )
            or (
                snapshot.get("requires_external_source") is True
                and not bool(settings_row["external_sources_enabled"])
            )
        ):
            return False
        try:
            limits = normalize_background_budget(
                executor.json_result(settings_row["background_budget_json"])
            )
        except (TypeError, ValueError):
            return False
        if len(task.exact_evidence_refs) > limits["max_evidence_items_per_run"]:
            return False
        expected_source = next(
            (
                ref.source_version
                for ref in task.source_scope
                if ref.source_ref_id == record.source_ref_id
            ),
            None,
        )
        if expected_source is None:
            return False
        lock_clause = " FOR SHARE OF e,s" if self.database.dialect == "postgresql" else ""
        current = executor.execute(
            "SELECT e.version,e.valid_status,e.source_ref_id,s.source_version "
            "FROM personal_evidence e JOIN personal_sources s ON "
            "s.tenant_id=e.tenant_id AND s.subject_ref=e.subject_ref "
            "AND s.source_ref_id=e.source_ref_id WHERE e.tenant_id=? AND e.subject_ref=? "
            "AND e.evidence_id=?" + lock_clause,
            (
                executor.id_value(record.tenant_id),
                executor.id_value(record.subject_ref),
                executor.id_value(record.evidence_id),
            ),
        ).fetchone()
        return bool(
            current is not None
            and int(current["version"]) == record.evidence_version
            and str(current["valid_status"]) == "valid"
            and str(current["source_ref_id"]) == record.source_ref_id
            and str(current["source_version"]) == expected_source
        )

    def list_progress(
        self, tenant_id: str, subject_ref: str, task_id: str
    ) -> tuple[EvidenceProgressRecord, ...]:
        with self.database.transaction() as executor:
            rows = executor.execute(
                "SELECT progress_id,tenant_id,subject_ref,task_id,evidence_id,evidence_version,"
                "source_ref_id,analyzed_at,audit_ref FROM personal_evidence_progress "
                "WHERE tenant_id=? AND subject_ref=? AND task_id=? "
                "ORDER BY analyzed_at ASC, evidence_id ASC",
                (
                    executor.id_value(tenant_id),
                    executor.id_value(subject_ref),
                    executor.id_value(task_id),
                ),
            ).fetchall()
        return tuple(
            EvidenceProgressRecord(
                progress_id=str(row["progress_id"]),
                tenant_id=str(row["tenant_id"]),
                subject_ref=str(row["subject_ref"]),
                task_id=str(row["task_id"]),
                evidence_id=str(row["evidence_id"]),
                evidence_version=int(row["evidence_version"]),
                source_ref_id=str(row["source_ref_id"]),
                analyzed_at=_iso(row["analyzed_at"]),
                audit_ref=str(row["audit_ref"]),
            )
            for row in rows
        )


def _submission_from_row(row: Any) -> TaskQuerySubmissionRecord:
    return TaskQuerySubmissionRecord(
        query_key=str(row["query_key"]),
        task_id=str(row["task_id"]),
        query_id=str(row["query_id"]) if row["query_id"] is not None else None,
        request_hash=str(row["request_hash"]),
    )


def _outcome_from_row(row: Any, dialect: str) -> RunOutcomeRecord:
    payload = row["payload_json"]
    if isinstance(payload, str):
        payload = json.loads(payload)
    return RunOutcomeRecord(
        run_id=str(row["run_id"]),
        task_id=str(row["task_id"]),
        status=_status(str(row["status"])),
        payload=dict(payload),
        observed_at=_iso(row["observed_at"]),
        audit_ref=str(row["audit_ref"]),
    )


def _status(value: str) -> Literal["terminal", "waiting", "unknown"]:
    if value not in {"terminal", "waiting", "unknown"}:
        raise ValueError(f"unsupported run outcome status {value!r}")
    return value  # type: ignore[return-value]


_TERMINAL = _TERMINAL_STATUSES
