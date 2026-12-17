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
        statement_timeout_ms: int = 10_000,
        transaction_timeout_ms: int = 30_000,
    ) -> None:
        if not dsn:
            raise ValueError("PostgreSQL DSN must be explicitly configured")
        self.dsn = dsn
        self.statement_timeout_ms = statement_timeout_ms
        self.transaction_timeout_ms = transaction_timeout_ms
        self._connection_limit = threading.BoundedSemaphore(max_connections)

    @contextmanager
    def transaction(self) -> Iterator[SqlExecutor]:
        with self._connection_limit:
            from importlib import import_module

            psycopg = import_module("psycopg")
            dict_row = import_module("psycopg.rows").dict_row
            with psycopg.connect(self.dsn, row_factory=dict_row) as connection:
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
