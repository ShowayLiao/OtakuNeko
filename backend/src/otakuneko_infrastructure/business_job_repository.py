"""Persistence for durable business jobs (``business_jobs`` table)."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any
from uuid import uuid4

from otakuneko_infrastructure.repositories import BusinessRepositories, _dict

_JOB_COLUMNS = (
    "job_id",
    "tenant_id",
    "owner_id",
    "job_kind",
    "provider",
    "status",
    "phase",
    "progress_json",
    "payload_json",
    "result_json",
    "error_code",
    "attempt",
    "max_attempts",
    "request_key",
    "lease_owner",
    "lease_expires_at",
    "created_at",
    "updated_at",
    "started_at",
    "completed_at",
)
_JSON_COLUMNS = frozenset({"progress_json", "payload_json", "result_json"})
_ACTIVE_STATUSES = ("queued", "running")
_TERMINAL_STATUSES = frozenset({"succeeded", "failed", "cancelled"})


class BusinessJobConflictError(RuntimeError):
    """An active job already exists for the same (job_kind, provider)."""

    def __init__(self, code: str = "job_already_running") -> None:
        super().__init__(code)
        self.code = code


class BusinessJobRepository(BusinessRepositories):
    """Minimal job store; every method is meant to run inside one transaction."""

    def _now_value(self) -> str:
        return datetime.now().astimezone().isoformat()

    def _opt_date(self, value: str | None) -> Any:
        return None if value is None else self._date(value)

    def create_job(
        self,
        *,
        job_id: str,
        job_kind: str,
        provider: str | None,
        payload: dict[str, Any],
        tenant_id: str | None = None,
        owner_id: str | None = None,
        request_key: str | None = None,
        max_attempts: int = 3,
        now: str,
        phase: str = "queued",
    ) -> dict[str, Any]:
        job_id = job_id or str(uuid4())
        parameters = (
            self._id(job_id),
            tenant_id,
            self._id(owner_id) if owner_id is not None else None,
            job_kind,
            provider,
            "queued",
            phase,
            self._json({"phase": phase}),
            self._json(payload),
            None,
            None,
            0,
            max_attempts,
            request_key,
            None,
            None,
            self._date(now),
            self._date(now),
            None,
            None,
        )
        sql = (
            f"INSERT INTO business_jobs({', '.join(_JOB_COLUMNS)}) "
            f"VALUES({', '.join('?' for _ in _JOB_COLUMNS)})"
        )
        try:
            self.execute(sql, parameters)
        except Exception as error:  # unique partial index = another active job
            if _is_unique_violation(error):
                raise BusinessJobConflictError() from error
            raise
        created = self.get_job(job_id)
        if created is None:  # pragma: no cover - defensive
            raise RuntimeError("job was not persisted")
        return created

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        row = _dict(
            self.execute(
                "SELECT * FROM business_jobs WHERE job_id = ?", (self._id(job_id),)
            ).fetchone()
        )
        return _job_result(self, row)

    def get_job_by_request_key(
        self,
        request_key: str,
        *,
        job_kind: str | None = None,
        provider: str | None = None,
    ) -> dict[str, Any] | None:
        """Newest job recorded with one idempotency key (scoped when given)."""
        clauses = ["request_key = ?"]
        parameters: list[Any] = [request_key]
        if job_kind is not None:
            clauses.append("job_kind = ?")
            parameters.append(job_kind)
        if provider is not None:
            clauses.append("provider = ?")
            parameters.append(provider)
        row = _dict(
            self.execute(
                f"SELECT * FROM business_jobs WHERE {' AND '.join(clauses)} "
                "ORDER BY created_at DESC LIMIT 1",
                tuple(parameters),
            ).fetchone()
        )
        return _job_result(self, row)

    def find_active_job(self, job_kind: str, provider: str | None) -> dict[str, Any] | None:
        if provider is None:
            sql = (
                "SELECT * FROM business_jobs WHERE job_kind = ? AND provider IS NULL "
                "AND status IN ('queued','running') LIMIT 1"
            )
            parameters: tuple[Any, ...] = (job_kind,)
        else:
            sql = (
                "SELECT * FROM business_jobs WHERE job_kind = ? AND provider = ? "
                "AND status IN ('queued','running') LIMIT 1"
            )
            parameters = (job_kind, provider)
        row = _dict(self.execute(sql, parameters).fetchone())
        return _job_result(self, row)

    def list_jobs(
        self,
        *,
        status: str | None = None,
        job_kind: str | None = None,
        provider: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        parameters: list[Any] = []
        if status is not None:
            clauses.append("status = ?")
            parameters.append(status)
        if job_kind is not None:
            clauses.append("job_kind = ?")
            parameters.append(job_kind)
        if provider is not None:
            clauses.append("provider = ?")
            parameters.append(provider)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self.execute(
            f"SELECT * FROM business_jobs{where} ORDER BY created_at DESC, job_id LIMIT ?",
            (*parameters, int(limit)),
        ).fetchall()
        return [
            result
            for row in rows
            if row is not None and (result := _job_result(self, _dict(row))) is not None
        ]

    def claim_job(
        self,
        job_id: str,
        *,
        lease_owner: str,
        lease_expires_at: str,
        now: str,
    ) -> dict[str, Any] | None:
        cursor = self.execute(
            "UPDATE business_jobs SET status = 'running', phase = COALESCE(phase, 'running'), "
            "attempt = attempt + 1, lease_owner = ?, lease_expires_at = ?, "
            "updated_at = ?, started_at = COALESCE(started_at, ?) "
            "WHERE job_id = ? AND status IN ('queued','running') "
            "AND (lease_owner IS NULL OR lease_owner = ?)",
            (
                lease_owner,
                self._date(lease_expires_at),
                self._date(now),
                self._date(now),
                self._id(job_id),
                lease_owner,
            ),
        )
        if not _rowcount(cursor):
            return None
        return self.get_job(job_id)

    def update_job_progress(
        self,
        job_id: str,
        *,
        phase: str | None,
        progress: dict[str, Any] | None,
        now: str,
        lease_owner: str | None = None,
        lease_expires_at: str | None = None,
    ) -> dict[str, Any] | None:
        lease_clause, lease_parameters = _lease_clause(lease_owner)
        cursor = self.execute(
            "UPDATE business_jobs SET phase = COALESCE(?, phase), progress_json = ?, "
            "updated_at = ?, lease_expires_at = COALESCE(?, lease_expires_at) "
            f"WHERE job_id = ? AND status = 'running'{lease_clause}",
            (
                phase,
                self._json(progress) if progress is not None else None,
                self._date(now),
                self._opt_date(lease_expires_at),
                self._id(job_id),
                *lease_parameters,
            ),
        )
        if not _rowcount(cursor):
            return None
        return self.get_job(job_id)

    def complete_job(
        self,
        job_id: str,
        *,
        result: dict[str, Any] | None,
        now: str,
        lease_owner: str | None = None,
    ) -> dict[str, Any] | None:
        lease_clause, lease_parameters = _lease_clause(lease_owner)
        cursor = self.execute(
            "UPDATE business_jobs SET status = 'succeeded', phase = 'completed', "
            "result_json = ?, progress_json = ?, error_code = NULL, completed_at = ?, "
            "updated_at = ?, lease_owner = NULL, lease_expires_at = NULL "
            f"WHERE job_id = ? AND status = 'running'{lease_clause}",
            (
                self._json(result) if result is not None else None,
                self._json({"phase": "completed"}),
                self._date(now),
                self._date(now),
                self._id(job_id),
                *lease_parameters,
            ),
        )
        if not _rowcount(cursor):
            return None
        return self.get_job(job_id)

    def fail_job(
        self,
        job_id: str,
        *,
        error_code: str,
        now: str,
        lease_owner: str | None = None,
    ) -> dict[str, Any] | None:
        lease_clause, lease_parameters = _lease_clause(lease_owner)
        cursor = self.execute(
            "UPDATE business_jobs SET status = 'failed', phase = 'failed', error_code = ?, "
            "completed_at = ?, updated_at = ?, lease_owner = NULL, lease_expires_at = NULL "
            f"WHERE job_id = ? AND status = 'running'{lease_clause}",
            (
                error_code,
                self._date(now),
                self._date(now),
                self._id(job_id),
                *lease_parameters,
            ),
        )
        if not _rowcount(cursor):
            return None
        return self.get_job(job_id)

    def cancel_job(
        self, job_id: str, *, now: str, error_code: str = "cancelled"
    ) -> dict[str, Any] | None:
        cursor = self.execute(
            "UPDATE business_jobs SET status = 'cancelled', phase = 'cancelled', "
            "error_code = COALESCE(error_code, ?), completed_at = ?, updated_at = ?, "
            "lease_owner = NULL, lease_expires_at = NULL "
            "WHERE job_id = ? AND status IN ('queued','running')",
            (error_code, self._date(now), self._date(now), self._id(job_id)),
        )
        if not _rowcount(cursor):
            return None
        return self.get_job(job_id)

    def stale_running_jobs(self, *, now: str, limit: int = 100) -> list[dict[str, Any]]:
        rows = self.execute(
            "SELECT * FROM business_jobs WHERE status = 'running' "
            "AND lease_expires_at IS NOT NULL AND lease_expires_at < ? "
            "ORDER BY updated_at LIMIT ?",
            (self._date(now), int(limit)),
        ).fetchall()
        return [
            result
            for row in rows
            if row is not None and (result := _job_result(self, _dict(row))) is not None
        ]

    def requeue_stale_job(self, job_id: str, *, now: str) -> dict[str, Any] | None:
        cursor = self.execute(
            "UPDATE business_jobs SET status = 'queued', phase = 'queued', "
            "lease_owner = NULL, lease_expires_at = NULL, updated_at = ? "
            "WHERE job_id = ? AND status = 'running'",
            (self._date(now), self._id(job_id)),
        )
        if not _rowcount(cursor):
            return None
        return self.get_job(job_id)

    def fail_stale_job(self, job_id: str, *, error_code: str, now: str) -> dict[str, Any] | None:
        cursor = self.execute(
            "UPDATE business_jobs SET status = 'failed', phase = 'failed', error_code = ?, "
            "completed_at = ?, updated_at = ?, lease_owner = NULL, lease_expires_at = NULL "
            "WHERE job_id = ? AND status = 'running'",
            (error_code, self._date(now), self._date(now), self._id(job_id)),
        )
        if not _rowcount(cursor):
            return None
        return self.get_job(job_id)


def _job_result(
    repository: BusinessJobRepository, row: dict[str, Any] | None
) -> dict[str, Any] | None:
    if row is None:
        return None
    result = dict(row)
    for column in _JSON_COLUMNS:
        result[column.removesuffix("_json")] = repository.executor.json_result(result.pop(column))
    result["job_id"] = str(result["job_id"])
    if result.get("tenant_id") is not None:
        result["tenant_id"] = str(result["tenant_id"])
    if result.get("owner_id") is not None:
        result["owner_id"] = str(result["owner_id"])
    for column in ("lease_expires_at", "created_at", "updated_at", "started_at", "completed_at"):
        result[column] = _iso(result.get(column))
    result["attempt"] = int(result.get("attempt") or 0)
    result["max_attempts"] = int(result.get("max_attempts") or 0)
    return result


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _lease_clause(lease_owner: str | None) -> tuple[str, tuple[Any, ...]]:
    if lease_owner is None:
        return "", ()
    return " AND lease_owner = ?", (lease_owner,)


def _rowcount(cursor: Any) -> bool:
    count = getattr(cursor, "rowcount", None)
    if count is None:
        return True
    try:
        return int(count) > 0
    except (TypeError, ValueError):
        return True


def _is_unique_violation(error: Exception) -> bool:
    if type(error).__name__ in {"IntegrityError", "UniqueViolation"}:
        return True
    return getattr(error, "sqlstate", None) == "23505"


def _json_text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


__all__ = [
    "BusinessJobConflictError",
    "BusinessJobRepository",
]
