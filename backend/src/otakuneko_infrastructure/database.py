from __future__ import annotations

import re
import sqlite3
import threading
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

_EMBEDDED_UUID = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)
_DDL_STATEMENT = re.compile(
    r"^\s*(?:(?:--[^\n]*(?:\n|$))|(?:/\*.*?\*/\s*))*"
    r"(?:CREATE|ALTER|DROP)\b",
    re.IGNORECASE | re.DOTALL,
)


class SqlExecutor:
    def __init__(self, connection: Any, dialect: str, *, begin_ddl: bool = False) -> None:
        self.connection = connection
        self.dialect = dialect
        self.begin_ddl = begin_ddl

    def execute(self, sql: str, parameters: Sequence[Any] = ()) -> Any:
        if self.dialect == "postgresql":
            sql = sql.replace("?", "%s")
            return self.connection.execute(sql, parameters)
        # Python's legacy sqlite3 transaction control starts a transaction for
        # DML but not for DDL. Within a database transaction, start it before
        # the first DDL statement so failed migrations roll back their tables,
        # while read-then-write transactions keep SQLite's deferred locking
        # semantics and do not pin a stale snapshot after a SELECT.
        if self.begin_ddl and not self.connection.in_transaction and _DDL_STATEMENT.match(sql):
            self.connection.execute("BEGIN")
        return self.connection.execute(sql, parameters)

    def json_value(self, value: Any) -> Any:
        if self.dialect == "postgresql":
            from importlib import import_module

            Jsonb = import_module("psycopg.types.json").Jsonb
            return Jsonb(value)
        import json

        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    def date_value(self, value: str) -> Any:
        if self.dialect == "postgresql":
            from datetime import datetime

            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        return value

    def id_value(self, value: str) -> Any:
        if self.dialect == "postgresql":
            from uuid import UUID

            try:
                return UUID(value)
            except ValueError:
                # Identity columns are UUID typed while trusted reference strings
                # keep a provenance tag (``session:<uuid>``, ``mcp-<uuid>``, ...).
                # Persist the embedded canonical identity for those references.
                embedded = _EMBEDDED_UUID.search(value)
                if embedded is None:
                    raise
                return UUID(embedded.group(0))
        return value

    def json_result(self, value: Any) -> Any:
        if self.dialect == "postgresql":
            return value
        if isinstance(value, (dict, list)):
            return value
        if isinstance(value, str):
            import json

            return json.loads(value)
        return value


class SqliteDatabase:
    dialect = "sqlite"

    def __init__(self, path: str | Path, *, busy_timeout_ms: int = 5000) -> None:
        self.path = Path(path)
        self.busy_timeout_ms = busy_timeout_ms

    @contextmanager
    def transaction(self, *, foreign_keys: bool = True) -> Iterator[SqlExecutor]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=self.busy_timeout_ms / 1000)
        connection.row_factory = sqlite3.Row
        try:
            # Schema migrations rebuild tables that other tables reference, which
            # SQLite only allows while foreign-key enforcement is disabled; the
            # migration runner then validates the result with PRAGMA foreign_key_check.
            connection.execute(f"PRAGMA foreign_keys={'ON' if foreign_keys else 'OFF'}")
            connection.execute("PRAGMA journal_mode=WAL")
            # Long write batches (for example a large collection import) need
            # temporary storage for sorts; spilling that into the system temp
            # directory can fail with SQLITE_CANTOPEN under restrictive ACLs.
            connection.execute("PRAGMA temp_store=MEMORY")
            connection.execute("PRAGMA synchronous=FULL")
            connection.execute(f"PRAGMA busy_timeout={int(self.busy_timeout_ms)}")
            yield SqlExecutor(connection, self.dialect, begin_ddl=True)
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()


class PostgresDatabase:
    dialect = "postgresql"

    def __init__(
        self,
        dsn: str,
        *,
        max_connections: int = 5,
        min_connections: int = 1,
        pool_timeout_seconds: float = 5.0,
        statement_timeout_ms: int = 10_000,
        transaction_timeout_ms: int = 30_000,
        pool_name: str = "otakuneko-business",
    ) -> None:
        if not dsn:
            raise ValueError("PostgreSQL DSN must be explicitly configured")
        if min_connections < 1 or max_connections < min_connections:
            raise ValueError("PostgreSQL pool bounds must satisfy 1 <= min <= max")
        if pool_timeout_seconds <= 0:
            raise ValueError("PostgreSQL pool timeout must be positive")
        self.dsn = dsn
        self.min_connections = min_connections
        self.max_connections = max_connections
        self.pool_timeout_seconds = pool_timeout_seconds
        self.statement_timeout_ms = statement_timeout_ms
        self.transaction_timeout_ms = transaction_timeout_ms
        self._pool_name = pool_name
        self._pool: Any | None = None
        self._pool_lock = threading.Lock()
        self._closed = False

    def _get_pool(self) -> Any:
        if self._closed:
            raise RuntimeError("PostgreSQL connection pool is closed")
        if self._pool is not None:
            return self._pool
        with self._pool_lock:
            if self._closed:
                raise RuntimeError("PostgreSQL connection pool is closed")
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
        """Close the lifecycle-owned pool and release all pooled connections."""

        with self._pool_lock:
            self._closed = True
            pool, self._pool = self._pool, None
        if pool is not None:
            pool.close()

    def pool_metrics(self) -> dict[str, int]:
        """Expose pool saturation counters without opening a new pool."""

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
    def transaction(self) -> Iterator[SqlExecutor]:
        pool = self._get_pool()
        try:
            connection_context = pool.connection(self.pool_timeout_seconds)
            with connection_context as connection:
                executor = SqlExecutor(connection, self.dialect)
                executor.execute(f"SET LOCAL statement_timeout = {int(self.statement_timeout_ms)}")
                executor.execute(
                    f"SET LOCAL idle_in_transaction_session_timeout = "
                    f"{int(self.transaction_timeout_ms)}"
                )
                started = time.monotonic()
                try:
                    yield executor
                    if (time.monotonic() - started) * 1000 > self.transaction_timeout_ms:
                        raise TimeoutError("business transaction exceeded configured timeout")
                    connection.commit()
                except BaseException:
                    connection.rollback()
                    raise
        except TimeoutError:
            raise
        except Exception as error:
            # psycopg_pool raises PoolTimeout (a TimeoutError subclass). Keep the
            # pool's timeout semantics visible to HTTP/readiness callers.
            if type(error).__name__ == "PoolTimeout":
                raise TimeoutError("PostgreSQL connection pool timeout") from error
            raise
