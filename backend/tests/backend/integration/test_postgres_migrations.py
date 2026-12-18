from __future__ import annotations

import asyncio
import hashlib
import os
import re
import shutil
import subprocess
from importlib import import_module
from pathlib import Path
from typing import Any

import pytest

from otakuneko_infrastructure.database import PostgresDatabase
from otakuneko_infrastructure.repository_sets import PostgresRepositorySet
from otakuneko_services.identity import IdentityService
from otakuneko_services.library import LibraryService


def _pg_tools_environment(dsn: str) -> tuple[list[str], dict[str, str]]:
    conninfo_to_dict = import_module("psycopg.conninfo").conninfo_to_dict
    info = conninfo_to_dict(dsn)
    args: list[str] = []
    for key, flag in (
        ("host", "--host"),
        ("hostaddr", "--hostaddr"),
        ("port", "--port"),
        ("user", "--username"),
        ("dbname", "--dbname"),
    ):
        value = info.get(key)
        if value:
            args.extend((flag, value))
    env = dict(os.environ)
    for key, env_key in (
        ("password", "PGPASSWORD"),
        ("sslmode", "PGSSLMODE"),
        ("sslrootcert", "PGSSLROOTCERT"),
        ("sslcert", "PGSSLCERT"),
        ("sslkey", "PGSSLKEY"),
        ("options", "PGOPTIONS"),
        ("connect_timeout", "PGCONNECT_TIMEOUT"),
    ):
        if info.get(key):
            env[env_key] = info[key]
    return args, env


def _pg_tool_major_version(tool: str) -> int:
    completed = subprocess.run(
        [tool, "--version"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, (
        f"{tool} --version failed with exit code {completed.returncode}"
    )
    match = re.search(r"\(PostgreSQL\)\s+(\d+)", completed.stdout)
    assert match is not None, f"unrecognized {tool} version output: {completed.stdout!r}"
    return int(match.group(1))


def test_postgres_migration_ledger_and_backup_restore(
    isolated_postgres_dsn: str, tmp_path: Path
) -> None:
    pg_dump = shutil.which("pg_dump")
    pg_restore = shutil.which("pg_restore")
    if pg_dump is None or pg_restore is None:
        pytest.skip("PostgreSQL client tools are unavailable for the isolated backup/restore test")

    conninfo_to_dict = import_module("psycopg.conninfo").conninfo_to_dict
    info: dict[str, Any] = conninfo_to_dict(isolated_postgres_dsn)
    options = info.get("options", "")
    match = re.search(r"(?:^|\s)-c\s+search_path=([A-Za-z0-9_]+)(?:\s|$)", options)
    assert match is not None
    schema = match.group(1)
    assert re.fullmatch(r"gate04_[0-9a-f]{32}", schema)

    repositories = PostgresRepositorySet(PostgresDatabase(isolated_postgres_dsn))
    repositories.migrate()
    with repositories.transaction() as tx:
        server_version = tx.execute(
            "SELECT current_setting('server_version_num') AS version_num"
        ).fetchone()
    server_major = int(server_version["version_num"]) // 10000
    dump_major = _pg_tool_major_version(pg_dump)
    restore_major = _pg_tool_major_version(pg_restore)
    assert dump_major == restore_major == server_major, (
        "backup/restore requires matching PostgreSQL client and server major versions: "
        f"pg_dump={dump_major}, pg_restore={restore_major}, server={server_major}"
    )
    migration_root = Path(__file__).resolve().parents[3] / "migrations" / "postgresql"
    migrations = sorted(migration_root.glob("[0-9][0-9][0-9][0-9]_*.sql"))
    with repositories.transaction() as tx:
        ledger = tx.execute(
            "SELECT version,name,checksum FROM schema_migrations ORDER BY version"
        ).fetchall()
    assert [int(row["version"]) for row in ledger] == list(range(1, len(migrations) + 1))
    assert [(row["name"], row["checksum"]) for row in ledger] == [
        (migration.name, hashlib.sha256(migration.read_bytes()).hexdigest())
        for migration in migrations
    ]

    identity = IdentityService(repositories, local_setup_secret="test-only-owner-secret")
    owner = identity.initialize_local_owner("test-only-owner-secret", display_name="Restore Owner")
    session_token = identity.issue_local_session()
    context = identity.context_from_session(session_token)
    media = asyncio.run(
        LibraryService(repositories).create_local_media(
            context,
            title="PostgreSQL Restore Record",
            media_type="book",
            entity_kind="work",
            request_key="pg-backup-media",
        )
    )
    asyncio.run(
        LibraryService(repositories).add_item(
            context, media.media_id, request_key="pg-backup-library"
        )
    )

    dump_path = tmp_path / "business-schema.dump"
    tool_args, tool_env = _pg_tools_environment(isolated_postgres_dsn)
    dump = subprocess.run(
        [pg_dump, *tool_args, "--schema", schema, "--format=custom", "--file", str(dump_path)],
        env=tool_env,
        capture_output=True,
        check=False,
    )
    assert dump.returncode == 0, f"pg_dump failed with exit code {dump.returncode}"
    restore = subprocess.run(
        [
            pg_restore,
            *tool_args,
            "--schema",
            schema,
            "--clean",
            "--if-exists",
            "--no-owner",
            "--no-privileges",
            "--exit-on-error",
            str(dump_path),
        ],
        env=tool_env,
        capture_output=True,
        check=False,
    )
    assert restore.returncode == 0, f"pg_restore failed with exit code {restore.returncode}"

    repositories.migrate()
    restored_identity = IdentityService(repositories, local_setup_secret=None)
    assert restored_identity.get_local_owner().user_id == owner.user_id
    restored_context = restored_identity.context_from_session(session_token)
    page = asyncio.run(LibraryService(repositories).list_items(restored_context))
    assert len(page.items) == 1
    assert page.items[0].media_id == media.media_id
    with repositories.transaction() as tx:
        assert tx.execute("SELECT count(*) AS count FROM schema_migrations").fetchone()[
            "count"
        ] == len(migrations)
        assert tx.execute("SELECT count(*) AS count FROM library_items").fetchone()["count"] == 1


def test_postgres_search_migration_normalizes_legacy_local_titles(
    isolated_postgres_dsn: str, tmp_path: Path
) -> None:
    repositories = PostgresRepositorySet(PostgresDatabase(isolated_postgres_dsn))
    migration_root = Path(__file__).resolve().parents[3] / "migrations" / "postgresql"
    legacy_root = tmp_path / "postgresql-v0005"
    legacy_root.mkdir()
    for migration in sorted(migration_root.glob("[0-9][0-9][0-9][0-9]_*.sql")):
        if int(migration.name[:4]) <= 5:
            shutil.copyfile(migration, legacy_root / migration.name)

    repositories._migration_root = legacy_root
    repositories.migrate()
    identity = IdentityService(repositories, local_setup_secret="legacy-owner-secret")
    owner = identity.initialize_local_owner("legacy-owner-secret", display_name="Legacy Owner")
    media_id = "11111111-1111-4111-8111-111111111111"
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
        title = tx.execute(
            "SELECT normalized_title FROM media_titles WHERE media_id=? AND source='local'",
            (tx._id(media_id),),
        ).fetchone()
        matches = tx.search_local(
            tenant_id=owner.tenant_id,
            owner_id=owner.user_id,
            like_pattern="%final fantasy%",
            search_text="final fantasy",
            media_types=frozenset(),
            entity_kinds=frozenset(),
            languages=frozenset(),
            include_private=True,
            limit=10,
            offset=0,
        )

    assert title is not None and title["normalized_title"] == "final fantasy dawn"
    assert any(str(row["media_id"]) == media_id for row in matches)
