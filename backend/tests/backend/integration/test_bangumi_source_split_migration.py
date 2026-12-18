from __future__ import annotations

import hashlib
from pathlib import Path
from uuid import uuid4

from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_infrastructure.repository_sets import SqliteRepositorySet


def _apply_migrations(executor, migrations) -> None:
    for migration in migrations:
        raw = migration.read_bytes()
        for statement in raw.decode("utf-8").split(";"):
            if statement.strip():
                executor.execute(statement.strip())
        executor.execute(
            "INSERT INTO schema_migrations(version,name,checksum,applied_at) VALUES(?,?,?,?)",
            (
                int(migration.name[:4]),
                migration.name,
                hashlib.sha256(raw).hexdigest(),
                "2026-11-03T00:00:00+00:00",
            ),
        )


def test_sqlite_0017_renames_legacy_bangumi_source_provenance(tmp_path):
    database = SqliteDatabase(tmp_path / "upgrade.sqlite3")
    SqliteRepositorySet(database)
    migration_root = Path(__file__).resolve().parents[3] / "migrations" / "sqlite"
    migrations = sorted(migration_root.glob("[0-9][0-9][0-9][0-9]_*.sql"))

    with database.transaction() as executor:
        executor.execute(
            "CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY,name TEXT NOT NULL,"
            "checksum TEXT NOT NULL,applied_at TEXT NOT NULL) STRICT"
        )
        _apply_migrations(executor, migrations[:16])

    tenant_id = str(uuid4())
    owner_id = str(uuid4())
    timestamp = "2026-11-03T00:00:00+00:00"
    legacy_media = str(uuid4())
    duplicate_media = str(uuid4())
    legacy_title = str(uuid4())
    public_title = str(uuid4())
    duplicate_title = str(uuid4())
    duplicate_public_title = str(uuid4())

    with database.transaction() as executor:
        executor.execute(
            "INSERT INTO users(user_id,tenant_id,display_name,status,created_at,updated_at) "
            "VALUES(?,?,?,'active',?,?)",
            (owner_id, tenant_id, "Migration Owner", timestamp, timestamp),
        )
        for media_id in (legacy_media, duplicate_media):
            executor.execute(
                "INSERT INTO media_items(media_id,media_type,entity_kind,visibility,tenant_id,"
                "owner_id,canonical_title,canonical_title_source,lifecycle,revision,created_at,"
                "updated_at) VALUES(?,?,'work','private',?,?,?,?, 'active',1,?,?)",
                (
                    media_id,
                    "anime",
                    tenant_id,
                    owner_id,
                    "Migration Media",
                    "bangumi.api",
                    timestamp,
                    timestamp,
                ),
            )
        executor.execute(
            "INSERT INTO media_titles(media_title_id,media_id,title,title_type,language,"
            "normalized_title,source,is_primary,created_at,updated_at) "
            "VALUES(?,?,?,'primary','ja',?,'bangumi.api',1,?,?)",
            (legacy_title, legacy_media, "Legacy", "legacy", timestamp, timestamp),
        )
        executor.execute(
            "INSERT INTO media_titles(media_title_id,media_id,title,title_type,language,"
            "normalized_title,source,is_primary,created_at,updated_at) "
            "VALUES(?,?,?,'primary','ja',?,'bangumi.public',1,?,?)",
            (public_title, duplicate_media, "Public", "public", timestamp, timestamp),
        )
        executor.execute(
            "INSERT INTO media_titles(media_title_id,media_id,title,title_type,language,"
            "normalized_title,source,is_primary,created_at,updated_at) "
            "VALUES(?,?,?,'primary','ja',?,'bangumi.api',1,?,?)",
            (duplicate_title, duplicate_media, "Legacy", "legacy", timestamp, timestamp),
        )
        executor.execute(
            "INSERT INTO media_titles(media_title_id,media_id,title,title_type,language,"
            "normalized_title,source,is_primary,created_at,updated_at) "
            "VALUES(?,?,?,'primary','ja',?,'bangumi.public',0,?,?)",
            (
                duplicate_public_title,
                duplicate_media,
                "Legacy",
                "legacy",
                timestamp,
                timestamp,
            ),
        )
        executor.execute(
            "INSERT INTO media_source_values(media_id,source_id,provider,field_name,value_json,"
            "value_type,fetched_at,source_updated_at,storage_policy_ref,completeness) "
            "VALUES(?,?,'bangumi','tags','[\"a\"]','string_list',?,NULL,'cache','complete')",
            (legacy_media, "bangumi.api", timestamp),
        )
        executor.execute(
            "INSERT INTO media_ratings(media_id,source_id,provider,score,scale_min,scale_max,"
            "vote_count,fetched_at,source_updated_at,storage_policy_ref) "
            "VALUES(?,?,'bangumi',8.0,0.0,10.0,NULL,?,NULL,'cache')",
            (legacy_media, "bangumi.api", timestamp),
        )
        executor.execute(
            "INSERT INTO media_images(media_id,source_id,provider,image_kind,url,fetched_at,"
            "source_updated_at,storage_policy_ref) "
            "VALUES(?,?,'bangumi','poster','https://example.invalid/p.jpg',?,NULL,'cache')",
            (legacy_media, "bangumi.api", timestamp),
        )

    with database.transaction() as executor:
        raw = migrations[16].read_bytes()
        for statement in raw.decode("utf-8").split(";"):
            if statement.strip():
                executor.execute(statement.strip())
        executor.execute(
            "INSERT INTO schema_migrations(version,name,checksum,applied_at) VALUES(?,?,?,?)",
            (
                int(migrations[16].name[:4]),
                migrations[16].name,
                hashlib.sha256(raw).hexdigest(),
                "2026-11-03T00:00:00+00:00",
            ),
        )

    with database.transaction() as executor:
        rows = executor.execute(
            "SELECT source,is_primary FROM media_titles WHERE media_id=?",
            (legacy_media,),
        ).fetchall()
        assert len(rows) == 1
        assert rows[0]["source"] == "bangumi.public"
        assert rows[0]["is_primary"] == 1

        duplicate_rows = executor.execute(
            "SELECT source,title,is_primary FROM media_titles WHERE media_id=? ORDER BY title",
            (duplicate_media,),
        ).fetchall()
        assert len(duplicate_rows) == 2
        assert {row["source"] for row in duplicate_rows} == {"bangumi.public"}
        primary = [row for row in duplicate_rows if row["is_primary"] == 1]
        assert len(primary) == 1
        assert primary[0]["title"] == "Public"

        assert (
            executor.execute(
                "SELECT source_id,provider FROM media_source_values WHERE media_id=?",
                (legacy_media,),
            ).fetchone()["source_id"]
            == "bangumi.public"
        )
        assert (
            executor.execute(
                "SELECT source_id FROM media_ratings WHERE media_id=?", (legacy_media,)
            ).fetchone()["source_id"]
            == "bangumi.public"
        )
        assert (
            executor.execute(
                "SELECT source_id FROM media_images WHERE media_id=?", (legacy_media,)
            ).fetchone()["source_id"]
            == "bangumi.public"
        )
        assert (
            executor.execute(
                "SELECT canonical_title_source FROM media_items WHERE media_id=?",
                (legacy_media,),
            ).fetchone()["canonical_title_source"]
            == "bangumi.public"
        )
