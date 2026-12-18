from __future__ import annotations

import hashlib
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from otakuneko_infrastructure.catalog_repository import CatalogRepository
from otakuneko_infrastructure.database import PostgresDatabase, SqliteDatabase
from otakuneko_services.normalization import normalize_catalog_title


class BaseRepositorySet:
    dialect: str

    def __init__(self, database: SqliteDatabase | PostgresDatabase) -> None:
        self.database = database
        self.dialect = database.dialect
        source_migrations = Path(__file__).parents[2] / "migrations" / self.dialect
        package_migrations = Path(__file__).parent / "migrations" / self.dialect
        self._migration_root = (
            source_migrations if source_migrations.is_dir() else package_migrations
        )

    @contextmanager
    def transaction(self) -> Iterator[CatalogRepository]:
        with self.database.transaction() as executor:
            yield CatalogRepository(executor)

    def migrate(self) -> None:
        migrations = sorted(self._migration_root.glob("[0-9][0-9][0-9][0-9]_*.sql"))
        if not migrations:
            raise RuntimeError(f"no {self.dialect} migrations found")
        if isinstance(self.database, SqliteDatabase):
            transaction = self.database.transaction(foreign_keys=False)
        else:
            transaction = self.database.transaction()
        with transaction as executor:
            if self.dialect == "sqlite":
                executor.execute(
                    "CREATE TABLE IF NOT EXISTS schema_migrations(version INTEGER "
                    "PRIMARY KEY,name TEXT NOT NULL,checksum TEXT NOT NULL,applied_at "
                    "TEXT NOT NULL) STRICT"
                )
            else:
                executor.execute(
                    "CREATE TABLE IF NOT EXISTS schema_migrations(version INTEGER "
                    "PRIMARY KEY,name TEXT NOT NULL,checksum TEXT NOT NULL,applied_at "
                    "TIMESTAMPTZ NOT NULL)"
                )
            applied = executor.execute(
                "SELECT version,name,checksum FROM schema_migrations ORDER BY version"
            ).fetchall()
            applied_by_version = {
                int(row["version"]): (row["name"], row["checksum"]) for row in applied
            }
            max_supported = max(int(path.name[:4]) for path in migrations)
            if applied_by_version and max(applied_by_version) > max_supported:
                raise RuntimeError("database schema is newer than this application")
            for expected_version, migration in enumerate(migrations, start=1):
                version = int(migration.name[:4])
                if version != expected_version:
                    raise RuntimeError("migration versions must be sequential from 0001")
                raw = migration.read_bytes()
                checksum = hashlib.sha256(raw).hexdigest()
                existing = applied_by_version.get(version)
                if existing is not None:
                    if existing != (migration.name, checksum):
                        raise RuntimeError(f"migration checksum mismatch: {migration.name}")
                    continue
                sql = raw.decode("utf-8-sig")
                for statement in sql.split(";"):
                    if statement.strip():
                        executor.execute(statement.strip())
                if version == 6:
                    self._normalize_search_titles(executor)
                executor.execute(
                    "INSERT INTO schema_migrations(version,name,checksum,applied_at) "
                    "VALUES(?,?,?,?)",
                    (
                        version,
                        migration.name,
                        checksum,
                        executor.date_value(datetime.now(UTC).isoformat()),
                    ),
                )
            if self.dialect == "sqlite":
                violations = executor.execute("PRAGMA foreign_key_check").fetchall()
                if violations:
                    raise RuntimeError(
                        f"migrated schema violates foreign keys: {len(violations)} row(s)"
                    )

    def _normalize_search_titles(self, executor: Any) -> None:
        sqlite = self.dialect == "sqlite"
        columns = "rowid," if sqlite else ""
        rows = executor.execute(
            f"SELECT {columns}media_title_id,title,normalized_title FROM media_titles"
        )
        changed = False
        while batch := rows.fetchmany(500):
            for row in batch:
                normalized = normalize_catalog_title(str(row["title"]))
                if normalized == row["normalized_title"]:
                    continue
                if sqlite:
                    executor.execute(
                        "UPDATE media_titles SET normalized_title=? WHERE rowid=?",
                        (normalized, row["rowid"]),
                    )
                else:
                    executor.execute(
                        "UPDATE media_titles SET normalized_title=? WHERE media_title_id=?",
                        (normalized, executor.id_value(str(row["media_title_id"]))),
                    )
                changed = True
        if sqlite and changed:
            executor.execute("INSERT INTO media_title_search(media_title_search) VALUES('rebuild')")


class SqliteRepositorySet(BaseRepositorySet):
    dialect = "sqlite"

    def __init__(self, database: SqliteDatabase) -> None:
        super().__init__(database)


class PostgresRepositorySet(BaseRepositorySet):
    dialect = "postgresql"

    def __init__(self, database: PostgresDatabase) -> None:
        super().__init__(database)
