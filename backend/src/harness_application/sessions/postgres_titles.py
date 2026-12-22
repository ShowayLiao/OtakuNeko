"""PostgreSQL implementation of TitleJobStore in the ``harness_transcript`` schema."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from harness_adapters.state.postgres_pool import HarnessPostgresPool, run_with_pg_retry

from .titles import TitleJob, TitleJobStatus

HARNESS_TRANSCRIPT_SCHEMA = "harness_transcript"


def _job_from_row(row: Mapping[str, Any]) -> TitleJob:
    return TitleJob(
        session_id=str(row["session_id"]),
        status=TitleJobStatus(str(row["status"])),
        attempts=int(row["attempts"]),
        next_retry_at=None if row["next_retry_at"] is None else str(row["next_retry_at"]),
        last_error_code=None if row["last_error_code"] is None else str(row["last_error_code"]),
    )


class PostgresTitleJobStore:
    """Concurrent PostgreSQL title job queue using ``FOR UPDATE SKIP LOCKED``."""

    def __init__(
        self, pool: HarnessPostgresPool, *, schema_name: str = HARNESS_TRANSCRIPT_SCHEMA
    ) -> None:
        self._pool = pool
        self._schema = schema_name

    def ensure(self, session_id: str, *, at: str) -> TitleJob | None:
        def _op() -> TitleJob | None:
            with self._pool.transaction() as conn:
                conn.execute(
                    f"""INSERT INTO {self._schema}.session_title_jobs(
                            session_id, status, attempts, created_at, updated_at
                        )
                        SELECT %s, 'pending', 0, %s, %s
                        WHERE EXISTS (
                            SELECT 1 FROM {self._schema}.application_sessions AS session
                            WHERE session.session_id = %s AND session.title IS NULL
                        )
                        ON CONFLICT (session_id) DO NOTHING""",
                    (session_id, at, at, session_id),
                )
                row = conn.execute(
                    f"""SELECT session_id, status, attempts, next_retry_at, last_error_code
                        FROM {self._schema}.session_title_jobs WHERE session_id = %s""",
                    (session_id,),
                ).fetchone()
                return None if row is None else _job_from_row(row)

        return run_with_pg_retry(_op)

    def rearm(self, session_id: str, *, at: str) -> None:
        def _op() -> None:
            with self._pool.transaction() as conn:
                conn.execute(
                    f"""UPDATE {self._schema}.session_title_jobs
                        SET status = 'pending', attempts = 0, next_retry_at = NULL,
                            lease_owner = NULL, lease_expires_at = NULL, last_error_code = NULL,
                            completed_at = NULL, updated_at = %s
                        WHERE session_id = %s AND status = 'exhausted'""",
                    (at, session_id),
                )

        run_with_pg_retry(_op)

    def get(self, session_id: str) -> TitleJob | None:
        with self._pool.transaction() as conn:
            row = conn.execute(
                f"""SELECT session_id, status, attempts, next_retry_at, last_error_code
                    FROM {self._schema}.session_title_jobs WHERE session_id = %s""",
                (session_id,),
            ).fetchone()
            return None if row is None else _job_from_row(row)

    def claim(
        self,
        session_id: str,
        *,
        at: str,
        lease_owner: str,
        lease_expires_at: str,
        force: bool = False,
    ) -> TitleJob | None:
        due = "" if force else " AND (next_retry_at IS NULL OR next_retry_at <= %s)"
        lease = "" if force else " AND (lease_expires_at IS NULL OR lease_expires_at <= %s)"
        params: list[Any] = [lease_owner, lease_expires_at, at, session_id]
        if not force:
            params.extend((at, at))

        def _op() -> TitleJob | None:
            with self._pool.transaction() as conn:
                cursor = conn.execute(
                    f"""UPDATE {self._schema}.session_title_jobs
                        SET status = 'running', lease_owner = %s, lease_expires_at = %s,
                            updated_at = %s
                        WHERE session_id = %s AND status IN ('pending', 'running'){due}{lease}
                        RETURNING session_id, status, attempts, next_retry_at, last_error_code""",
                    tuple(params),
                )
                row = cursor.fetchone()
                return None if row is None else _job_from_row(row)

        return run_with_pg_retry(_op)

    def claim_due(
        self,
        *,
        at: str,
        lease_owner: str,
        lease_expires_at: str,
        limit: int,
    ) -> tuple[TitleJob, ...]:
        def _op() -> tuple[TitleJob, ...]:
            with self._pool.transaction() as conn:
                rows = conn.execute(
                    f"""SELECT session_id FROM {self._schema}.session_title_jobs
                        WHERE status IN ('pending', 'running')
                          AND (next_retry_at IS NULL OR next_retry_at <= %s)
                          AND (lease_expires_at IS NULL OR lease_expires_at <= %s)
                        ORDER BY COALESCE(next_retry_at, created_at), session_id
                        LIMIT %s
                        FOR UPDATE SKIP LOCKED""",
                    (at, at, max(1, int(limit))),
                ).fetchall()
                claimed: list[TitleJob] = []
                for row in rows:
                    updated = conn.execute(
                        f"""UPDATE {self._schema}.session_title_jobs
                            SET status = 'running', lease_owner = %s, lease_expires_at = %s,
                                updated_at = %s
                            WHERE session_id = %s
                            RETURNING session_id, status, attempts, next_retry_at,
                                      last_error_code""",
                        (lease_owner, lease_expires_at, at, str(row["session_id"])),
                    ).fetchone()
                    if updated is not None:
                        claimed.append(_job_from_row(updated))
                return tuple(claimed)

        return run_with_pg_retry(_op)

    def complete(self, session_id: str, *, at: str) -> None:
        def _op() -> None:
            with self._pool.transaction() as conn:
                conn.execute(
                    f"""UPDATE {self._schema}.session_title_jobs
                        SET status = 'succeeded', attempts = attempts + 1, completed_at = %s,
                            next_retry_at = NULL, lease_owner = NULL, lease_expires_at = NULL,
                            last_error_code = NULL, updated_at = %s
                        WHERE session_id = %s""",
                    (at, at, session_id),
                )

        run_with_pg_retry(_op)

    def fail(
        self,
        session_id: str,
        *,
        at: str,
        attempts: int,
        error_code: str,
        exhausted: bool,
        next_retry_at: str | None = None,
    ) -> None:
        status = "exhausted" if exhausted else "pending"

        def _op() -> None:
            with self._pool.transaction() as conn:
                conn.execute(
                    f"""UPDATE {self._schema}.session_title_jobs
                        SET status = %s, attempts = %s, last_error_code = %s,
                            next_retry_at = %s, lease_owner = NULL, lease_expires_at = NULL,
                            updated_at = %s
                        WHERE session_id = %s""",
                    (status, int(attempts), error_code, next_retry_at, at, session_id),
                )

        run_with_pg_retry(_op)

    def release(self, session_id: str, *, at: str) -> None:
        def _op() -> None:
            with self._pool.transaction() as conn:
                conn.execute(
                    f"""UPDATE {self._schema}.session_title_jobs
                        SET status = 'pending', lease_owner = NULL, lease_expires_at = NULL,
                            updated_at = %s
                        WHERE session_id = %s AND status = 'running'""",
                    (at, session_id),
                )

        run_with_pg_retry(_op)

    def drop(self, session_id: str) -> None:
        def _op() -> None:
            with self._pool.transaction() as conn:
                conn.execute(
                    f"DELETE FROM {self._schema}.session_title_jobs WHERE session_id = %s",
                    (session_id,),
                )

        run_with_pg_retry(_op)

    def missing(self, *, after: str | None, limit: int) -> tuple[str, ...]:
        with self._pool.transaction() as conn:
            if after is None:
                rows = conn.execute(
                    f"""SELECT s.session_id
                        FROM {self._schema}.application_sessions AS s
                        LEFT JOIN {self._schema}.session_title_jobs AS j
                          ON j.session_id = s.session_id
                        WHERE s.title IS NULL AND j.session_id IS NULL
                          AND EXISTS (
                              SELECT 1 FROM {self._schema}.transcript_entries AS e
                              WHERE e.session_id = s.session_id AND e.role = 'user'
                          )
                          AND EXISTS (
                              SELECT 1 FROM {self._schema}.transcript_entries AS e
                              WHERE e.session_id = s.session_id AND e.role = 'assistant'
                          )
                        ORDER BY s.session_id
                        LIMIT %s""",
                    (max(1, int(limit)),),
                ).fetchall()
            else:
                rows = conn.execute(
                    f"""SELECT s.session_id
                        FROM {self._schema}.application_sessions AS s
                        LEFT JOIN {self._schema}.session_title_jobs AS j
                          ON j.session_id = s.session_id
                        WHERE s.title IS NULL AND j.session_id IS NULL
                          AND s.session_id > %s
                          AND EXISTS (
                              SELECT 1 FROM {self._schema}.transcript_entries AS e
                              WHERE e.session_id = s.session_id AND e.role = 'user'
                          )
                          AND EXISTS (
                              SELECT 1 FROM {self._schema}.transcript_entries AS e
                              WHERE e.session_id = s.session_id AND e.role = 'assistant'
                          )
                        ORDER BY s.session_id
                        LIMIT %s""",
                    (after, max(1, int(limit))),
                ).fetchall()
            return tuple(str(row["session_id"]) for row in rows)


__all__ = ["HARNESS_TRANSCRIPT_SCHEMA", "PostgresTitleJobStore"]
