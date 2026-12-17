from __future__ import annotations

import hashlib
import json
from pathlib import Path
from uuid import uuid4

from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_infrastructure.repository_sets import SqliteRepositorySet


def test_sqlite_0004_preserves_existing_progress_rows(tmp_path):
    database = SqliteDatabase(tmp_path / "upgrade.sqlite3")
    repositories = SqliteRepositorySet(database)
    migration_root = Path(__file__).resolve().parents[3] / "migrations" / "sqlite"
    migrations = sorted(migration_root.glob("[0-9][0-9][0-9][0-9]_*.sql"))

    with database.transaction() as executor:
        executor.execute(
            "CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY,name TEXT NOT NULL,"
            "checksum TEXT NOT NULL,applied_at TEXT NOT NULL) STRICT"
        )
        for migration in migrations[:3]:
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

    tenant_id = str(uuid4())
    owner_id = str(uuid4())
    media_id = str(uuid4())
    library_item_id = str(uuid4())
    media_title_id = str(uuid4())
    tag_id = str(uuid4())
    progress_id = str(uuid4())
    timestamp = "2026-11-03T00:00:00+00:00"
    payload = {
        "kind": "episodic",
        "payload_version": 1,
        "watched_count": 4,
        "total_units": None,
    }
    payload_json = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    with database.transaction() as executor:
        executor.execute(
            "INSERT INTO users(user_id,tenant_id,display_name,status,created_at,updated_at) "
            "VALUES(?,?,?,'active',?,?)",
            (owner_id, tenant_id, "Migration Owner", timestamp, timestamp),
        )
        executor.execute(
            "INSERT INTO media_items(media_id,media_type,entity_kind,visibility,tenant_id,owner_id,"
            "canonical_title,lifecycle,revision,created_at,updated_at) "
            "VALUES(?,?,?,'private',?,?,?,'active',1,?,?)",
            (
                media_id,
                "anime",
                "work",
                tenant_id,
                owner_id,
                "Existing Media",
                timestamp,
                timestamp,
            ),
        )
        executor.execute(
            "INSERT INTO media_titles(media_title_id,media_id,title,title_type,language,"
            "normalized_title,source,is_primary,created_at,updated_at) "
            "VALUES(?,?,?,'primary','en',?,'legacy-provider',1,?,?)",
            (media_title_id, media_id, "Existing Media", "existing media", timestamp, timestamp),
        )
        executor.execute(
            "INSERT INTO progress_records(progress_id,tenant_id,owner_id,media_id,kind,unit_kind,"
            "payload_version,payload_json,revision,last_source,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,7,'sync',?,?)",
            (
                progress_id,
                tenant_id,
                owner_id,
                media_id,
                "episodic",
                "episode",
                1,
                payload_json,
                timestamp,
                timestamp,
            ),
        )
        executor.execute(
            "INSERT INTO library_items(library_item_id,tenant_id,owner_id,media_id,status,rating,"
            "notes,source,revision,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                library_item_id,
                tenant_id,
                owner_id,
                media_id,
                "planned",
                6,
                "keep this note",
                "local",
                3,
                timestamp,
                timestamp,
            ),
        )
        executor.execute(
            "INSERT INTO library_tags(tag_id,tenant_id,owner_id,name,normalized_name,created_at) "
            "VALUES(?,?,?,?,?,?)",
            (tag_id, tenant_id, owner_id, "Saved", "saved", timestamp),
        )
        executor.execute(
            "INSERT INTO library_item_tags(library_item_id,tag_id,ordinal) VALUES(?,?,?)",
            (library_item_id, tag_id, 4),
        )

    repositories.migrate()

    with repositories.transaction() as transaction:
        row = transaction.get_progress(tenant_id, owner_id, media_id, "episodic", "episode")
        library = transaction.execute(
            "SELECT * FROM library_items WHERE library_item_id=?", (library_item_id,)
        ).fetchone()
        migrated_title = transaction.execute(
            "SELECT * FROM media_titles WHERE media_title_id=?", (media_title_id,)
        ).fetchone()
        linked_tag = transaction.execute(
            "SELECT tag_id,ordinal FROM library_item_tags WHERE library_item_id=?",
            (library_item_id,),
        ).fetchone()
        transaction.execute(
            "INSERT INTO media_titles(media_title_id,media_id,title,title_type,language,"
            "normalized_title,source,source_updated_at,is_primary,created_at,updated_at) "
            "VALUES(?,?,?,'primary','en',?,'second-provider',NULL,1,?,?)",
            (str(uuid4()), media_id, "Existing Media", "existing media", timestamp, timestamp),
        )
        source_title_count = transaction.execute(
            "SELECT count(*) AS n FROM media_titles WHERE media_id=? AND title='Existing Media'",
            (media_id,),
        ).fetchone()["n"]
        media = transaction.execute(
            "SELECT canonical_title_source FROM media_items WHERE media_id=?", (media_id,)
        ).fetchone()
    assert row is not None
    assert row["progress_id"] == progress_id
    assert row["payload"] == payload
    assert row["revision"] == 7
    assert row["last_source"] == "sync"
    assert library is not None
    assert library["source"] == "local"
    assert library["revision"] == 3
    assert library["notes"] == "keep this note"
    assert library["custom_title"] is None
    assert migrated_title is not None
    assert migrated_title["source_updated_at"] is None
    assert media is not None
    assert media["canonical_title_source"] == "legacy-provider"
    assert source_title_count == 2
    assert linked_tag is not None
    assert linked_tag["tag_id"] == tag_id
    assert linked_tag["ordinal"] == 4
