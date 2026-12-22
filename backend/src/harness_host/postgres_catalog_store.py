"""PostgreSQL implementation of RunCatalogStore in the ``harness_host`` schema."""

from __future__ import annotations

from datetime import UTC, datetime

from harness_adapters.state.postgres_pool import (
    HarnessPostgresPool,
    ensure_schema_baseline,
    run_with_pg_retry,
)

from .catalog_guard import ToolCatalogDriftError

HARNESS_HOST_CATALOG_SCHEMA = "harness_host"
HARNESS_HOST_CATALOG_SCHEMA_VERSION = 1

CATALOG_BASELINE_STATEMENTS: tuple[str, ...] = (
    f"""CREATE TABLE IF NOT EXISTS {HARNESS_HOST_CATALOG_SCHEMA}.tool_catalog_runs (
        run_id TEXT PRIMARY KEY,
        snapshot_id TEXT NOT NULL,
        recorded_at TEXT NOT NULL
    )""",
)


class PostgresRunCatalogStore:
    """Persists tool catalog snapshot ids in PostgreSQL ``harness_host`` schema."""

    def __init__(self, pool: HarnessPostgresPool) -> None:
        self._pool = pool

    def open(self) -> None:
        with self._pool.transaction() as connection:
            ensure_schema_baseline(
                connection,
                schema_name=HARNESS_HOST_CATALOG_SCHEMA,
                version=HARNESS_HOST_CATALOG_SCHEMA_VERSION,
                statements=CATALOG_BASELINE_STATEMENTS,
                migrations_table="catalog_schema_migrations",
            )

    def snapshot_for(self, run_id: str) -> str | None:
        with self._pool.transaction() as connection:
            row = connection.execute(
                f"SELECT snapshot_id FROM {HARNESS_HOST_CATALOG_SCHEMA}.tool_catalog_runs "
                "WHERE run_id = %s",
                (run_id,),
            ).fetchone()
        return None if row is None else str(row["snapshot_id"])

    def bind(self, run_id: str, snapshot_id: str) -> None:
        def _op() -> None:
            with self._pool.transaction() as connection:
                connection.execute(
                    f"INSERT INTO {HARNESS_HOST_CATALOG_SCHEMA}.tool_catalog_runs "
                    "(run_id, snapshot_id, recorded_at) VALUES (%s, %s, %s) "
                    "ON CONFLICT (run_id) DO NOTHING",
                    (run_id, snapshot_id, datetime.now(UTC).isoformat()),
                )
                row = connection.execute(
                    f"SELECT snapshot_id FROM {HARNESS_HOST_CATALOG_SCHEMA}.tool_catalog_runs "
                    "WHERE run_id = %s",
                    (run_id,),
                ).fetchone()
                if row is not None and str(row["snapshot_id"]) != snapshot_id:
                    raise ToolCatalogDriftError(
                        f"run {run_id!r} was bound to tool catalog {row['snapshot_id']!r}, "
                        f"current composition is {snapshot_id!r}"
                    )

        run_with_pg_retry(_op)

    def delete_runs(self, run_ids: tuple[str, ...] | list[str]) -> int:
        if not run_ids:
            return 0
        placeholders = ", ".join("%s" for _ in run_ids)
        with self._pool.transaction() as connection:
            cursor = connection.execute(
                f"DELETE FROM {HARNESS_HOST_CATALOG_SCHEMA}.tool_catalog_runs "
                f"WHERE run_id IN ({placeholders})",
                tuple(run_ids),
            )
            return int(cursor.rowcount)


__all__ = [
    "CATALOG_BASELINE_STATEMENTS",
    "HARNESS_HOST_CATALOG_SCHEMA",
    "HARNESS_HOST_CATALOG_SCHEMA_VERSION",
    "PostgresRunCatalogStore",
]
