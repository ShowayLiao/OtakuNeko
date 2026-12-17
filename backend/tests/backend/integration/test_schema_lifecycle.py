from __future__ import annotations

import asyncio
import hashlib
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path
from uuid import uuid4

import pytest

from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_infrastructure.repository_sets import SqliteRepositorySet
from otakuneko_services.identity import IdentityService
from otakuneko_services.library import LibraryService


def test_sqlite_schema_ledger_is_idempotent_and_backup_restores_service_data(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "primary.sqlite3"
    backup_path = tmp_path / "backup.sqlite3"
    restored_path = tmp_path / "restored.sqlite3"
    repositories = SqliteRepositorySet(SqliteDatabase(database_path))
    repositories.migrate()
    with repositories.transaction() as tx:
        first_ledger = tx.execute(
            "SELECT version,name,checksum FROM schema_migrations ORDER BY version"
        ).fetchall()

    migration_root = Path(__file__).resolve().parents[3] / "migrations" / "sqlite"
    migrations = sorted(migration_root.glob("[0-9][0-9][0-9][0-9]_*.sql"))
    assert [int(row["version"]) for row in first_ledger] == list(range(1, len(migrations) + 1))
    assert [(row["name"], row["checksum"]) for row in first_ledger] == [
        (migration.name, hashlib.sha256(migration.read_bytes()).hexdigest())
        for migration in migrations
    ]

    repositories.migrate()
    with repositories.transaction() as tx:
        second_ledger = tx.execute(
            "SELECT version,name,checksum FROM schema_migrations ORDER BY version"
        ).fetchall()
    assert [tuple(row) for row in second_ledger] == [tuple(row) for row in first_ledger]

    identity = IdentityService(repositories, local_setup_secret="temporary-test-secret")
    owner = identity.initialize_local_owner("temporary-test-secret", display_name="Backup Owner")
    session_token = identity.issue_local_session()
    context = identity.context_from_session(session_token)
    media = asyncio.run(
        LibraryService(repositories).create_local_media(
            context,
            title="Backup Record",
            media_type="book",
            entity_kind="work",
            request_key="backup-media",
        )
    )
    asyncio.run(
        LibraryService(repositories).add_item(
            context, media.media_id, status="planned", request_key="backup-library"
        )
    )

    with (
        closing(sqlite3.connect(database_path)) as source,
        closing(sqlite3.connect(backup_path)) as destination,
    ):
        source.backup(destination)
    with (
        closing(sqlite3.connect(backup_path)) as source,
        closing(sqlite3.connect(restored_path)) as destination,
    ):
        source.backup(destination)

    restored = SqliteRepositorySet(SqliteDatabase(restored_path))
    restored.migrate()
    with closing(sqlite3.connect(restored_path)) as check:
        assert check.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert check.execute("PRAGMA foreign_key_check").fetchall() == []
        assert check.execute("SELECT count(*) FROM users").fetchone() == (1,)
        assert check.execute("SELECT count(*) FROM library_items").fetchone() == (1,)
        assert check.execute("SELECT count(*) FROM auth_sessions").fetchone() == (1,)

    restored_identity = IdentityService(restored, local_setup_secret=None)
    assert restored_identity.get_local_owner().user_id == owner.user_id
    restored_context = restored_identity.context_from_session(session_token)
    restored_page = asyncio.run(LibraryService(restored).list_items(restored_context))
    assert len(restored_page.items) == 1
    assert restored_page.items[0].media_id == media.media_id


def test_sqlite_search_migration_backfills_legacy_local_titles(tmp_path: Path) -> None:
    database = SqliteDatabase(tmp_path / "legacy.sqlite3")
    migration_root = Path(__file__).resolve().parents[3] / "migrations" / "sqlite"
    legacy_root = tmp_path / "sqlite-v0005"
    legacy_root.mkdir()
    for migration in sorted(migration_root.glob("000[1-5]_*.sql")):
        shutil.copyfile(migration, legacy_root / migration.name)

    repositories = SqliteRepositorySet(database)
    repositories._migration_root = legacy_root
    repositories.migrate()
    identity = IdentityService(repositories, local_setup_secret="legacy-owner-secret")
    owner = identity.initialize_local_owner("legacy-owner-secret", display_name="Legacy Owner")
    media_id = str(uuid4())
    with repositories.transaction() as tx:
        tx.create_local_media(
            media_id,
            owner.tenant_id,
            owner.user_id,
            "Ｆinal   Fantasy Dawn",
            "book",
            "work",
            "2026-11-06T00:00:00+00:00",
        )

    repositories._migration_root = migration_root
    repositories.migrate()
    with repositories.transaction() as tx:
        indexed = tx.execute(
            "SELECT media_id FROM media_title_search WHERE media_title_search MATCH ?",
            ('"final fantasy"',),
        ).fetchall()
        title = tx.execute(
            "SELECT title,normalized_title,source,is_primary FROM media_titles WHERE media_id=?",
            (media_id,),
        ).fetchone()

    assert any(str(row["media_id"]) == media_id for row in indexed)
    assert tuple(title) == ("Ｆinal   Fantasy Dawn", "final fantasy dawn", "local", 1)


def test_failed_sqlite_migration_rolls_back_ddl_and_ledger(tmp_path: Path) -> None:
    migration_root = Path(__file__).resolve().parents[3] / "migrations" / "sqlite"
    migrations = sorted(migration_root.glob("[0-9][0-9][0-9][0-9]_*.sql"))
    staged = tmp_path / "staged-sqlite"
    staged.mkdir()
    for migration in migrations[:-1]:
        shutil.copyfile(migration, staged / migration.name)

    database_path = tmp_path / "rollback.sqlite3"
    repositories = SqliteRepositorySet(SqliteDatabase(database_path))
    repositories._migration_root = staged
    repositories.migrate()

    final = staged / migrations[-1].name
    final.write_bytes(
        migrations[-1].read_bytes()
        + b"\nCREATE TABLE rollback_probe(n INTEGER);"
        + b"\nINSERT INTO missing_probe(n) VALUES (1);"
    )
    with pytest.raises(sqlite3.OperationalError, match="missing_probe"):
        repositories.migrate()

    with closing(sqlite3.connect(database_path)) as check:
        assert (
            check.execute("SELECT name FROM sqlite_master WHERE name='rollback_probe'").fetchall()
            == []
        )
        assert check.execute("SELECT max(version) FROM schema_migrations").fetchone()[0] == (
            len(migrations) - 1
        )
        assert check.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert check.execute("PRAGMA foreign_key_check").fetchall() == []
