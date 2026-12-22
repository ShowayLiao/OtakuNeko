"""Shared PostgreSQL connection pool and migration helper for Harness stores.

Lives in ``harness_adapters`` so ``harness_core`` never imports ``psycopg`` or
``psycopg_pool``. All pool operations are synchronous and called from bounded
worker threads (``asyncio.to_thread``) so the asyncio event loop never blocks.
"""

from __future__ import annotations

import hashlib
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

_RETRYABLE_SQLSTATES = frozenset({"40001", "40P01"})
_MAX_TX_RETRIES = 3
_RETRY_BASE_DELAY_S = 0.01


def _is_retryable_pg_error(error: BaseException) -> bool:
    sqlstate = getattr(error, "sqlstate", None)
    return isinstance(sqlstate, str) and sqlstate in _RETRYABLE_SQLSTATES


def run_with_pg_retry[T](operation: Callable[[], T], *, max_attempts: int = _MAX_TX_RETRIES) -> T:
    """Retry a complete short PG transaction on serialization/deadlock conflicts."""

    attempts = max(1, int(max_attempts))
    for attempt in range(attempts):
        try:
            return operation()
        except BaseException as error:
            if attempt + 1 >= attempts or not _is_retryable_pg_error(error):
                raise
            time.sleep(_RETRY_BASE_DELAY_S * (2**attempt))
    raise RuntimeError("unreachable retry loop")  # pragma: no cover


def schema_checksum(statements: Sequence[str]) -> str:
    joined = "\n;\n".join(statement.strip() for statement in statements)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


def ensure_schema_baseline(
    connection: Any,
    *,
    schema_name: str,
    version: int,
    statements: Sequence[str],
    migrations_table: str = "schema_migrations",
    allow_newer_version: bool = True,
) -> None:
    """Apply an idempotent versioned baseline inside one logical PG schema.

    Follows Expand-Contract rollback safety: if the database holds a newer
    version than this binary knows (for example after rolling back to the
    previous image), startup proceeds unless the existing baseline checksum
    itself diverges.
    """

    if not schema_name.isidentifier():
        raise ValueError(f"invalid schema name: {schema_name!r}")
    if not migrations_table.isidentifier():
        raise ValueError(f"invalid migrations table name: {migrations_table!r}")
    checksum = schema_checksum(statements)
    connection.execute(f"CREATE SCHEMA IF NOT EXISTS {schema_name}")
    qualified = f"{schema_name}.{migrations_table}"
    connection.execute(
        f"""CREATE TABLE IF NOT EXISTS {qualified} (
                version INTEGER PRIMARY KEY,
                checksum TEXT NOT NULL,
                applied_at TEXT NOT NULL
            )"""
    )
    row = connection.execute(
        f"SELECT checksum FROM {qualified} WHERE version = %s",
        (version,),
    ).fetchone()
    if row is not None:
        stored = row["checksum"] if isinstance(row, dict) else row[0]
        if str(stored) != checksum:
            raise RuntimeError(
                f"schema {schema_name!r} version {version} checksum mismatch"
            )
        return
    max_row = connection.execute(
        f"SELECT MAX(version) AS max_version FROM {qualified}"
    ).fetchone()
    max_version = (
        max_row["max_version"] if isinstance(max_row, dict) else (max_row[0] if max_row else None)
    )
    if max_version is not None and int(max_version) > version:
        if allow_newer_version:
            return
        raise RuntimeError(
            f"schema {schema_name!r} version {max_version} is newer than supported {version}"
        )
    for statement in statements:
        connection.execute(statement)
    connection.execute(
        f"""INSERT INTO {qualified} (version, checksum, applied_at)
            VALUES (%s, %s, %s)""",
        (version, checksum, datetime.now(UTC).isoformat().replace("+00:00", "Z")),
    )


class HarnessPostgresPool:
    """Lifecycle-managed connection pool dedicated to Harness stores."""

    def __init__(
        self,
        dsn: str,
        *,
        min_connections: int = 2,
        max_connections: int = 16,
        pool_timeout_seconds: float = 5.0,
        statement_timeout_ms: int = 10_000,
        idle_transaction_timeout_ms: int = 30_000,
        pool_name: str = "otakuneko-harness",
    ) -> None:
        if not dsn:
            raise ValueError("Harness PostgreSQL DSN must be explicitly configured")
        if min_connections < 1 or max_connections < min_connections:
            raise ValueError("Harness PostgreSQL pool bounds must satisfy 1 <= min <= max")
        if pool_timeout_seconds <= 0:
            raise ValueError("Harness PostgreSQL pool timeout must be positive")
        self.dsn = dsn
        self.min_connections = min_connections
        self.max_connections = max_connections
        self.pool_timeout_seconds = pool_timeout_seconds
        self.statement_timeout_ms = statement_timeout_ms
        self.idle_transaction_timeout_ms = idle_transaction_timeout_ms
        self._pool_name = pool_name
        self._pool: Any | None = None
        self._lock = threading.Lock()
        self._closed = False

    def _get_pool(self) -> Any:
        if self._closed:
            raise RuntimeError("Harness PostgreSQL connection pool is closed")
        if self._pool is not None:
            return self._pool
        with self._lock:
            if self._closed:
                raise RuntimeError("Harness PostgreSQL connection pool is closed")
            if self._pool is None:
                from importlib import import_module

                dict_row = import_module("psycopg.rows").dict_row
                connection_pool = import_module("psycopg_pool").ConnectionPool
                self._pool = connection_pool(
                    conninfo=self.dsn,
                    kwargs={"row_factory": dict_row},
                    min_size=self.min_connections,
                    max_size=self.max_connections,
                    timeout=self.pool_timeout_seconds,
                    name=self._pool_name,
                    open=True,
                )
        return self._pool

    def close(self) -> None:
        with self._lock:
            self._closed = True
            pool, self._pool = self._pool, None
        if pool is not None:
            pool.close()

    def pool_metrics(self) -> dict[str, int]:
        pool = self._pool
        if pool is None:
            return {
                "pool_min": self.min_connections,
                "pool_max": self.max_connections,
                "pool_size": 0,
                "pool_available": 0,
                "requests_waiting": 0,
                "wait_timeouts": 0,
            }
        stats = pool.get_stats()

        def _stat(key: str, default: int = 0) -> int:
            raw = stats.get(key) if isinstance(stats, dict) else getattr(stats, key, None)
            return default if raw is None else int(raw)

        return {
            "pool_min": _stat("pool_min", self.min_connections),
            "pool_max": _stat("pool_max", self.max_connections),
            "pool_size": _stat("pool_size"),
            "pool_available": _stat("pool_available"),
            "requests_waiting": _stat("requests_waiting"),
            "wait_timeouts": _stat("wait_timeouts", _stat("requests_wait_timeouts")),
        }

    @contextmanager
    def transaction(self) -> Iterator[Any]:
        pool = self._get_pool()
        try:
            with pool.connection(self.pool_timeout_seconds) as connection:
                connection.execute(
                    f"SET LOCAL statement_timeout = {int(self.statement_timeout_ms)}"
                )
                connection.execute(
                    f"SET LOCAL idle_in_transaction_session_timeout = "
                    f"{int(self.idle_transaction_timeout_ms)}"
                )
                try:
                    yield connection
                    connection.commit()
                except BaseException:
                    connection.rollback()
                    raise
        except TimeoutError:
            raise
        except Exception as error:
            if type(error).__name__ == "PoolTimeout":
                raise TimeoutError("Harness PostgreSQL connection pool timeout") from error
            raise


__all__ = [
    "HarnessPostgresPool",
    "ensure_schema_baseline",
    "run_with_pg_retry",
    "schema_checksum",
]
