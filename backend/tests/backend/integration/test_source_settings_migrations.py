"""Migration tests for the source_settings table (SQLite and PostgreSQL)."""

from __future__ import annotations

import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_infrastructure.repository_sets import (
    PostgresRepositorySet,
    SqliteRepositorySet,
)
from otakuneko_infrastructure.source_settings_repository import (
    RepositorySourceSettingsStore,
)
from otakuneko_services.provider_settings import SourceSettings, SourceSettingsConflict

_BACKEND = Path(__file__).resolve().parents[3]
_SQLITE_MIGRATIONS = _BACKEND / "migrations" / "sqlite"
_POSTGRES_MIGRATIONS = _BACKEND / "migrations" / "postgresql"
_SETTINGS = SourceSettings(
    source_id="bangumi.public", enabled=False, configuration={"language": "zh-CN"}, revision=1
)


def _copy_until(source: Path, destination: Path, *, maximum: int) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    for migration in sorted(source.glob("[0-9][0-9][0-9][0-9]_*.sql")):
        if int(migration.name[:4]) <= maximum:
            shutil.copyfile(migration, destination / migration.name)


def _ledger(repositories: object) -> dict[str, str]:
    with repositories.transaction() as tx:  # type: ignore[attr-defined]
        rows = tx.execute("SELECT version, name FROM schema_migrations ORDER BY version").fetchall()
    return {str(row["version"]).zfill(4): str(row["name"]) for row in rows}


def test_sqlite_upgrades_an_existing_database_with_source_settings(tmp_path: Path) -> None:
    database = SqliteDatabase(tmp_path / "upgrade.sqlite3")
    names = {
        int(path.name[:4]): path.name
        for path in sorted(_SQLITE_MIGRATIONS.glob("[0-9][0-9][0-9][0-9]_*.sql"))
    }
    assert names[15] == "0015_source_settings.sql"
    legacy_root = tmp_path / "sqlite-v0014"
    _copy_until(_SQLITE_MIGRATIONS, legacy_root, maximum=14)

    repositories = SqliteRepositorySet(database)
    repositories._migration_root = legacy_root  # type: ignore[attr-defined]
    repositories.migrate()
    assert "0015" not in _ledger(repositories)

    repositories._migration_root = _SQLITE_MIGRATIONS  # type: ignore[attr-defined]
    repositories.migrate()
    ledger = _ledger(repositories)
    assert ledger["0015"] == "0015_source_settings.sql"
    assert set(ledger) == {f"{version:04d}" for version in names}

    with closing(sqlite3.connect(database.path)) as connection:
        columns = {row[1]: row for row in connection.execute("PRAGMA table_info(source_settings)")}
        assert set(columns) == {
            "source_id",
            "enabled",
            "configuration",
            "revision",
            "updated_at",
        }
        assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        for statement, params in (
            (
                "INSERT INTO source_settings VALUES (?,?,?,?,?)",
                ("bad.enabled", 2, "{}", 1, "2026-01-01T00:00:00+00:00"),
            ),
            (
                "INSERT INTO source_settings VALUES (?,?,?,?,?)",
                ("bad.revision", 1, "{}", 0, "2026-01-01T00:00:00+00:00"),
            ),
            (
                "INSERT INTO source_settings VALUES (?,?,?,?,?)",
                ("bad.json", 1, "not-json", 1, "2026-01-01T00:00:00+00:00"),
            ),
            (
                "INSERT INTO source_settings VALUES (?,?,?,?,?)",
                ("bad.array", 1, "[1]", 1, "2026-01-01T00:00:00+00:00"),
            ),
        ):
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(statement, params)
        connection.rollback()


def test_sqlite_source_settings_survive_an_in_place_upgrade(tmp_path: Path) -> None:
    database = SqliteDatabase(tmp_path / "settings.sqlite3")
    repositories = SqliteRepositorySet(database)
    repositories.migrate()
    store = RepositorySourceSettingsStore(repositories)
    assert store.list_all() == ()
    store.upsert(_SETTINGS, expected_revision=0)

    # Re-running the migration set on an already-migrated database is a no-op.
    repositories.migrate()
    loaded = store.get("bangumi.public")
    assert loaded is not None
    assert (loaded.source_id, loaded.enabled, loaded.revision) == ("bangumi.public", False, 1)
    assert dict(loaded.configuration) == {"language": "zh-CN"}
    assert loaded.updated_at is not None  # repository stamps missing timestamps
    upgraded = store.upsert(
        SourceSettings("bangumi.public", True, {"language": "en"}, revision=2),
        expected_revision=1,
    )
    assert upgraded.revision == 2
    # A writer that still holds the old revision loses the compare-and-swap.
    with pytest.raises(SourceSettingsConflict):
        store.upsert(
            SourceSettings("bangumi.public", True, {"language": "en"}, revision=2),
            expected_revision=1,
        )
    assert store.get("bangumi.public").enabled is True  # type: ignore[union-attr]


def test_postgres_upgrades_an_existing_database_with_source_settings(
    isolated_postgres_dsn: str, tmp_path: Path
) -> None:
    from otakuneko_infrastructure.database import PostgresDatabase

    names = {
        int(path.name[:4]): path.name
        for path in sorted(_POSTGRES_MIGRATIONS.glob("[0-9][0-9][0-9][0-9]_*.sql"))
    }
    assert names[14] == "0014_source_settings.sql"
    legacy_root = tmp_path / "postgresql-v0013"
    _copy_until(_POSTGRES_MIGRATIONS, legacy_root, maximum=13)

    repositories = PostgresRepositorySet(PostgresDatabase(isolated_postgres_dsn))
    repositories._migration_root = legacy_root  # type: ignore[attr-defined]
    repositories.migrate()
    assert "0014" not in _ledger(repositories)

    repositories._migration_root = _POSTGRES_MIGRATIONS  # type: ignore[attr-defined]
    repositories.migrate()
    assert _ledger(repositories)["0014"] == "0014_source_settings.sql"

    store = RepositorySourceSettingsStore(repositories)
    assert store.list_all() == ()
    store.upsert(_SETTINGS, expected_revision=0)
    first = store.get("bangumi.public")
    assert first is not None
    assert (first.source_id, first.enabled, first.revision) == ("bangumi.public", False, 1)
    assert dict(first.configuration) == {"language": "zh-CN"}
    upgraded = store.upsert(
        SourceSettings("bangumi.public", True, {"language": "en"}, revision=2),
        expected_revision=1,
    )
    assert upgraded.revision == 2
    with pytest.raises(SourceSettingsConflict):
        store.upsert(
            SourceSettings("bangumi.public", True, {"language": "en"}, revision=2),
            expected_revision=1,
        )
