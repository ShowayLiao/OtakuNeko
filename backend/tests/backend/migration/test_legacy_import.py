from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_infrastructure.repository_sets import PostgresRepositorySet, SqliteRepositorySet
from otakuneko_migration.legacy_import.importer import (
    TargetSpec,
    _read_source,
    _target_fingerprint,
    fingerprint_postgresql_snapshot,
    fingerprint_sqlite_snapshot,
    run_import,
)

TENANT_A = "00000000-0000-4000-8000-000000000001"
OWNER_A = "00000000-0000-4000-8000-000000000011"
TENANT_B = "00000000-0000-4000-8000-000000000002"
OWNER_B = "00000000-0000-4000-8000-000000000022"


def _snapshot(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT NOT NULL);
            CREATE TABLE subject (
                id INTEGER PRIMARY KEY, source TEXT NOT NULL, source_id TEXT NOT NULL,
                type INTEGER NOT NULL, name TEXT NOT NULL, name_cn TEXT,
                series INTEGER NOT NULL, eps INTEGER, volumes INTEGER
            );
            CREATE TABLE collection (
                id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, source TEXT NOT NULL,
                source_id TEXT NOT NULL, type INTEGER NOT NULL, rate INTEGER,
                comment TEXT, updated_at TEXT NOT NULL, private INTEGER NOT NULL,
                tags TEXT NOT NULL, vol_status INTEGER NOT NULL, ep_status INTEGER NOT NULL,
                subject_type INTEGER NOT NULL
            );
            CREATE TABLE schedules (
                id INTEGER PRIMARY KEY, source TEXT NOT NULL, source_id TEXT NOT NULL,
                day_of_week INTEGER, start_time TEXT, watch_day INTEGER, watch_time TEXT,
                duration INTEGER, user_id INTEGER NOT NULL, watch_type INTEGER
            );
            INSERT INTO users VALUES (7, 'never-use-this-name');
            INSERT INTO users VALUES (8, 'also-not-an-identity');
            INSERT INTO subject VALUES
                (1, 'bangumi', '101', 2, 'Shared Title', 'Shared Title', 0, 12, NULL),
                (2, 'douban', '202', 1, 'Shared Title', 'Shared Title', 0, NULL, 3),
                (3, 'unknown', '303', 99, 'Unsupported', NULL, 0, NULL, NULL),
                (4, 'bangumi', '404', 6, 'Ambiguous live action', NULL, 0, NULL, NULL);
            INSERT INTO collection VALUES
                (10, 7, 'bangumi', '101', 3, 8, 'private note marker',
                 '2026-10-01T12:00:00+00:00', 1, '["favorite"]', 0, 3, 2),
                (11, 8, 'douban', '202', 2, NULL, NULL,
                 '2026-10-02T12:00:00+00:00', 0, '[]', 2, 0, 1),
                (12, 7, 'unknown', '303', 1, NULL, NULL,
                 '2026-10-03T12:00:00+00:00', 0, '[]', 0, 0, 99),
                (13, 7, 'bangumi', '404', 3, NULL, NULL,
                 '2026-10-04T12:00:00+00:00', 0, '[]', 0, 0, 6);
            INSERT INTO schedules VALUES
                (41, 'bangumi', '101', 2, '20:00:00', 4, '21:00:00', 2, 7, 2);
            """
        )


def _target(path: Path) -> SqliteRepositorySet:
    repositories = SqliteRepositorySet(SqliteDatabase(path))
    repositories.migrate()
    with repositories.transaction() as tx:
        tx.create_user(OWNER_A, TENANT_A, "Owner A", "2026-11-01T00:00:00+00:00")
        tx.create_user(OWNER_B, TENANT_B, "Owner B", "2026-11-01T00:00:00+00:00")
    return repositories


def _verified_sqlite_backup(target_path: Path, backup_path: Path) -> None:
    with sqlite3.connect(target_path) as source, sqlite3.connect(backup_path) as backup:
        source.backup(backup)
    with (
        sqlite3.connect(backup_path) as backup,
        sqlite3.connect(backup_path.with_name("restored.sqlite3")) as restored,
    ):
        backup.backup(restored)
        restored_count = restored.execute("SELECT count(*) FROM users").fetchone()[0]
    assert restored_count == 2


def _manifest(snapshot: Path, *, backup: Path | None = None) -> dict[str, object]:
    manifest: dict[str, object] = {
        "manifest_version": 1,
        "mapping_version": "batch11-f-mapping-v1",
        "source": {
            "kind": "sqlite",
            "path": str(snapshot),
            "fingerprint": hashlib.sha256(snapshot.read_bytes()).hexdigest(),
            "schema_version": "otakuneko-legacy-model-v1",
            "snapshot_reference": "synthetic-fixture-11f",
        },
        "owner_crosswalk": {
            "7": {"tenant_id": TENANT_A, "user_id": OWNER_A},
            "8": {"tenant_id": TENANT_B, "user_id": OWNER_B},
        },
    }
    if backup is not None:
        manifest["approval"] = {
            "reference": "owner-approval-11f-test",
            "quarantine_review_reference": "quarantine-review-11f-test",
        }
        manifest["target_backup"] = {
            "path": str(backup),
            "sha256": hashlib.sha256(backup.read_bytes()).hexdigest(),
            "restore_verification_reference": "restore-check-11f-test",
        }
    return manifest


def _write_manifest(path: Path, data: dict[str, object]) -> Path:
    path.write_text(json.dumps(data, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    return path


def _bind_approval_to_dry_run(manifest_path: Path, dry_run: dict[str, object]) -> Path:
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    data["approval"]["mapping_fingerprint"] = dry_run["mapping_fingerprint"]
    data["approval"]["quarantine_fingerprint"] = dry_run["quarantine_fingerprint"]
    data["approval"]["target_fingerprint"] = dry_run["target_fingerprint"]
    data["target_backup"]["target_fingerprint"] = dry_run["target_fingerprint"]
    return _write_manifest(manifest_path, data)


def _run(
    manifest: Path,
    target: Path | None,
    staging: Path,
    report: Path,
    *,
    apply: bool = False,
    approval_ref: str | None = None,
    target_postgres_dsn: str | None = None,
) -> dict[str, object]:
    return run_import(
        manifest_path=manifest,
        target_sqlite=target,
        target_postgres_dsn=target_postgres_dsn,
        staging_path=staging,
        report_path=report,
        apply=apply,
        approval_ref=approval_ref,
    )


def test_fingerprint_sqlite_snapshot_returns_sha256_after_schema_validation(
    tmp_path: Path,
) -> None:
    snapshot = tmp_path / "legacy.sqlite3"
    _snapshot(snapshot)

    fingerprint = fingerprint_sqlite_snapshot(snapshot)

    assert fingerprint == hashlib.sha256(snapshot.read_bytes()).hexdigest()


def test_postgres_target_fingerprint_includes_effective_environment_host(monkeypatch) -> None:
    import otakuneko_migration.legacy_import.importer as importer

    class FakeConnection:
        def __init__(self, host: str) -> None:
            self.info = SimpleNamespace(
                get_parameters=lambda: {
                    "host": host,
                    "port": "5432",
                    "dbname": "target",
                    "user": "operator",
                }
            )

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

    def fake_import(module_name: str):
        if module_name == "psycopg":
            return SimpleNamespace(connect=lambda _dsn: FakeConnection(os.environ["PGHOST"]))
        if module_name == "psycopg.conninfo":
            return SimpleNamespace(conninfo_to_dict=lambda _dsn: {"dbname": "target"})
        raise AssertionError(f"unexpected import: {module_name}")

    monkeypatch.setattr(importer, "import_module", fake_import)
    target = TargetSpec("postgresql", postgres_dsn="dbname=target")
    monkeypatch.setenv("PGHOST", "database-a.internal")
    first = _target_fingerprint(target)
    monkeypatch.setenv("PGHOST", "database-b.internal")
    second = _target_fingerprint(target)

    assert first != second


def test_sqlite_source_reader_yields_bounded_collection_batches(tmp_path: Path) -> None:
    snapshot = tmp_path / "legacy.sqlite3"
    _snapshot(snapshot)
    with sqlite3.connect(snapshot) as connection:
        subjects = [
            (1000 + index, "bangumi", f"batch-{index}", 2, f"Batch {index}", None, 0, None, None)
            for index in range(247)
        ]
        collections = [
            (
                1000 + index,
                7,
                "bangumi",
                f"batch-{index}",
                1,
                None,
                None,
                "2026-10-06T12:00:00+00:00",
                0,
                "[]",
                0,
                0,
                2,
            )
            for index in range(247)
        ]
        connection.executemany("INSERT INTO subject VALUES(?,?,?,?,?,?,?,?,?)", subjects)
        connection.executemany(
            "INSERT INTO collection VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", collections
        )
    manifest = _manifest(snapshot)

    with _read_source(manifest, tmp_path) as source:
        batch_sizes = [len(batch) for batch in source.iter_collection_batches()]

    assert batch_sizes == [250, 1]


def test_dry_run_is_deterministic_read_only_and_sanitized(tmp_path: Path) -> None:
    snapshot = tmp_path / "legacy.sqlite3"
    _snapshot(snapshot)
    target_path = tmp_path / "target.sqlite3"
    repositories = _target(target_path)
    manifest = _write_manifest(tmp_path / "manifest.json", _manifest(snapshot))

    first = _run(
        manifest,
        target_path,
        tmp_path / "staging.sqlite3",
        tmp_path / "report-1.json",
    )
    second = _run(
        manifest,
        target_path,
        tmp_path / "staging.sqlite3",
        tmp_path / "report-2.json",
    )

    assert first == second
    assert first["counts"]["would_import_library"] == 2
    assert first["counts"]["would_import_progress"] == 2
    assert first["counts"]["quarantined"] == 3
    assert first["quarantine_reasons"]["unsupported_media_type"] == 1
    assert first["quarantine_reasons"]["unsupported_media_provider"] == 1
    assert first["counts"]["media_name_collisions"] == 1
    assert first["counts"]["activities_created"] == 0
    serialized = (tmp_path / "report-1.json").read_text(encoding="utf-8")
    assert "private note marker" not in serialized
    assert "Shared Title" not in serialized
    quarantine_export = (tmp_path / "report-1.quarantine.jsonl").read_text(encoding="utf-8")
    assert "private note marker" not in quarantine_export
    assert "Ambiguous live action" not in quarantine_export
    assert quarantine_export.count("\n") == 3
    staging = sqlite3.connect(tmp_path / "staging.sqlite3")
    staged_payloads = " ".join(
        row[0] for row in staging.execute("SELECT payload_json FROM staged_records")
    )
    staging.close()
    assert "private note marker" not in staged_payloads
    assert "Shared Title" not in staged_payloads
    with repositories.transaction() as tx:
        assert tx.execute("SELECT count(*) AS count FROM library_items").fetchone()["count"] == 0
        assert tx.execute("SELECT count(*) AS count FROM media_items").fetchone()["count"] == 0
        assert tx.execute("SELECT count(*) AS count FROM progress_records").fetchone()["count"] == 0


def test_dry_run_rejects_staging_path_that_aliases_source_snapshot(tmp_path: Path) -> None:
    snapshot = tmp_path / "legacy.sqlite3"
    _snapshot(snapshot)
    target_path = tmp_path / "target.sqlite3"
    _target(target_path)
    manifest = _write_manifest(tmp_path / "manifest.json", _manifest(snapshot))
    original_digest = hashlib.sha256(snapshot.read_bytes()).hexdigest()

    with pytest.raises(ValueError, match="paths must not overlap"):
        _run(manifest, target_path, snapshot, tmp_path / "report.json")

    assert hashlib.sha256(snapshot.read_bytes()).hexdigest() == original_digest


def test_dry_run_rejects_report_path_that_aliases_sqlite_target(tmp_path: Path) -> None:
    snapshot = tmp_path / "legacy.sqlite3"
    _snapshot(snapshot)
    target_path = tmp_path / "target.sqlite3"
    _target(target_path)
    manifest = _write_manifest(tmp_path / "manifest.json", _manifest(snapshot))
    original_digest = hashlib.sha256(target_path.read_bytes()).hexdigest()

    with pytest.raises(ValueError, match="paths must not overlap"):
        _run(manifest, target_path, tmp_path / "staging.sqlite3", target_path)

    assert hashlib.sha256(target_path.read_bytes()).hexdigest() == original_digest


@pytest.mark.parametrize("sidecar_suffix", ["-wal", "-shm", "-journal"])
def test_dry_run_rejects_report_path_that_aliases_sqlite_target_sidecar(
    tmp_path: Path, sidecar_suffix: str
) -> None:
    snapshot = tmp_path / "legacy.sqlite3"
    _snapshot(snapshot)
    target_path = tmp_path / "target.sqlite3"
    _target(target_path)
    manifest = _write_manifest(tmp_path / "manifest.json", _manifest(snapshot))
    original_digest = hashlib.sha256(target_path.read_bytes()).hexdigest()
    sidecar_path = Path(f"{target_path}{sidecar_suffix}")

    with pytest.raises(ValueError, match="paths must not overlap"):
        _run(manifest, target_path, tmp_path / "staging.sqlite3", sidecar_path)

    assert hashlib.sha256(target_path.read_bytes()).hexdigest() == original_digest


def test_apply_replays_idempotently_and_never_creates_activity_from_progress(
    tmp_path: Path,
) -> None:
    snapshot = tmp_path / "legacy.sqlite3"
    _snapshot(snapshot)
    target_path = tmp_path / "target.sqlite3"
    repositories = _target(target_path)
    backup = tmp_path / "verified-target-backup.sqlite3"
    _verified_sqlite_backup(target_path, backup)
    manifest = _write_manifest(tmp_path / "manifest.json", _manifest(snapshot, backup=backup))
    staging = tmp_path / "staging.sqlite3"
    review = _run(manifest, target_path, staging, tmp_path / "review.json")
    manifest = _bind_approval_to_dry_run(manifest, review)

    first = _run(
        manifest,
        target_path,
        staging,
        tmp_path / "apply-1.json",
        apply=True,
        approval_ref="owner-approval-11f-test",
    )
    replay = _run(
        manifest,
        target_path,
        staging,
        tmp_path / "apply-2.json",
        apply=True,
        approval_ref="owner-approval-11f-test",
    )

    assert first["counts"]["library_imported"] == 2
    assert first["counts"]["progress_imported"] == 2
    assert first["counts"]["activities_created"] == 0
    assert replay["counts"]["library_skipped_existing"] == 2
    assert replay["counts"]["progress_skipped_existing"] == 2
    with repositories.transaction() as tx:
        assert tx.execute("SELECT count(*) AS count FROM media_items").fetchone()["count"] == 2
        assert tx.execute("SELECT count(*) AS count FROM library_items").fetchone()["count"] == 2
        assert tx.execute("SELECT count(*) AS count FROM progress_records").fetchone()["count"] == 2
        assert tx.execute("SELECT count(*) AS count FROM media_plans").fetchone()["count"] == 0
        assert tx.execute("SELECT count(*) AS count FROM calendar_entries").fetchone()["count"] == 0
        assert (
            tx.execute("SELECT count(*) AS count FROM consumption_activities").fetchone()["count"]
            == 0
        )
        refs = tx.execute("SELECT count(*) AS count FROM media_external_refs").fetchone()["count"]
        assert refs == 2
        rows = tx.execute(
            "SELECT media_type,canonical_title FROM media_items ORDER BY media_type"
        ).fetchall()
        assert len({row["canonical_title"] for row in rows}) == 1
        assert {row["media_type"] for row in rows} == {"anime", "book"}
        library = tx.execute(
            "SELECT status,rating,notes FROM library_items ORDER BY status"
        ).fetchall()
        assert {(row["status"], row["rating"]) for row in library} == {
            ("completed", None),
            ("in_progress", 8),
        }
        assert "private note marker" in {row["notes"] for row in library if row["notes"]}
        owners = tx.execute("SELECT DISTINCT tenant_id,owner_id FROM library_items").fetchall()
        assert {(row["tenant_id"], row["owner_id"]) for row in owners} == {
            (TENANT_A, OWNER_A),
            (TENANT_B, OWNER_B),
        }
        tag = tx.execute(
            "SELECT t.name FROM library_item_tags it JOIN library_tags t USING(tag_id)"
        ).fetchone()
        assert tag["name"] == "favorite"
        progress = tx.execute("SELECT unit_kind,payload_json FROM progress_records").fetchall()
        payloads = {row["unit_kind"]: json.loads(row["payload_json"]) for row in progress}
        assert payloads["episode"]["watched_count"] == 3
        assert payloads["episode"]["total_units"] == 12
        assert payloads["volume"]["watched_count"] == 2
        assert payloads["volume"]["total_units"] == 3


def test_apply_creates_shared_new_media_once_for_multiple_owners(tmp_path: Path) -> None:
    snapshot = tmp_path / "legacy.sqlite3"
    _snapshot(snapshot)
    with sqlite3.connect(snapshot) as connection:
        connection.execute(
            "INSERT INTO collection VALUES "
            "(14,8,'bangumi','101',3,NULL,NULL,'2026-10-05T12:00:00+00:00',"
            "0,'[]',0,1,2)"
        )
    target_path = tmp_path / "target.sqlite3"
    repositories = _target(target_path)
    backup = tmp_path / "verified-target-backup.sqlite3"
    _verified_sqlite_backup(target_path, backup)
    manifest = _write_manifest(tmp_path / "manifest.json", _manifest(snapshot, backup=backup))
    review = _run(manifest, target_path, tmp_path / "staging.sqlite3", tmp_path / "review.json")
    manifest = _bind_approval_to_dry_run(manifest, review)

    result = _run(
        manifest,
        target_path,
        tmp_path / "staging.sqlite3",
        tmp_path / "apply.json",
        apply=True,
        approval_ref="owner-approval-11f-test",
    )

    assert result["counts"]["library_imported"] == 3
    with repositories.transaction() as tx:
        assert tx.execute("SELECT count(*) AS count FROM media_items").fetchone()["count"] == 2
        assert tx.execute("SELECT count(*) AS count FROM library_items").fetchone()["count"] == 3
        assert (
            tx.execute("SELECT count(*) AS count FROM media_external_refs").fetchone()["count"] == 2
        )


def test_apply_requires_explicit_owner_approval_and_verified_backup(tmp_path: Path) -> None:
    snapshot = tmp_path / "legacy.sqlite3"
    _snapshot(snapshot)
    target_path = tmp_path / "target.sqlite3"
    _target(target_path)
    manifest = _write_manifest(tmp_path / "manifest.json", _manifest(snapshot))

    with pytest.raises(ValueError, match="approval"):
        _run(
            manifest,
            target_path,
            tmp_path / "staging.sqlite3",
            tmp_path / "report.json",
            apply=True,
            approval_ref="wrong-reference",
        )


def test_apply_rejects_backup_approved_for_a_different_target(tmp_path: Path) -> None:
    snapshot = tmp_path / "legacy.sqlite3"
    _snapshot(snapshot)
    approved_target = tmp_path / "approved-target.sqlite3"
    _target(approved_target)
    other_target = tmp_path / "other-target.sqlite3"
    _target(other_target)
    backup = tmp_path / "approved-target-backup.sqlite3"
    _verified_sqlite_backup(approved_target, backup)
    manifest = _write_manifest(tmp_path / "manifest.json", _manifest(snapshot, backup=backup))
    staging = tmp_path / "staging.sqlite3"
    review = _run(manifest, approved_target, staging, tmp_path / "review.json")
    manifest = _bind_approval_to_dry_run(manifest, review)

    with pytest.raises(ValueError, match="target"):
        _run(
            manifest,
            other_target,
            staging,
            tmp_path / "apply.json",
            apply=True,
            approval_ref="owner-approval-11f-test",
        )

    with SqliteRepositorySet(SqliteDatabase(other_target)).transaction() as tx:
        assert tx.execute("SELECT count(*) AS count FROM library_items").fetchone()["count"] == 0


def test_apply_rejects_quarantine_set_changed_after_review(tmp_path: Path) -> None:
    snapshot = tmp_path / "legacy.sqlite3"
    _snapshot(snapshot)
    target_path = tmp_path / "target.sqlite3"
    _target(target_path)
    backup = tmp_path / "backup.sqlite3"
    _verified_sqlite_backup(target_path, backup)
    manifest = _write_manifest(tmp_path / "manifest.json", _manifest(snapshot, backup=backup))
    review = _run(manifest, target_path, tmp_path / "staging.sqlite3", tmp_path / "review.json")
    manifest = _bind_approval_to_dry_run(manifest, review)
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["approval"]["quarantine_fingerprint"] = "0" * 64
    manifest = _write_manifest(manifest, data)

    with pytest.raises(ValueError, match="quarantine review"):
        _run(
            manifest,
            target_path,
            tmp_path / "staging.sqlite3",
            tmp_path / "apply.json",
            apply=True,
            approval_ref="owner-approval-11f-test",
        )


def test_source_fingerprint_mismatch_is_rejected_before_target_access(tmp_path: Path) -> None:
    snapshot = tmp_path / "legacy.sqlite3"
    _snapshot(snapshot)
    data = _manifest(snapshot)
    manifest = _write_manifest(tmp_path / "manifest.json", data)
    with snapshot.open("ab") as output:
        output.write(b"changed-after-approval")

    with pytest.raises(ValueError, match="fingerprint"):
        _run(
            manifest,
            tmp_path / "missing-target.sqlite3",
            tmp_path / "staging.sqlite3",
            tmp_path / "report.json",
        )
    assert not (tmp_path / "missing-target.sqlite3").exists()


def test_apply_rejects_changed_owner_crosswalk_after_review(tmp_path: Path) -> None:
    snapshot = tmp_path / "legacy.sqlite3"
    _snapshot(snapshot)
    target_path = tmp_path / "target.sqlite3"
    _target(target_path)
    backup = tmp_path / "backup.sqlite3"
    _verified_sqlite_backup(target_path, backup)
    manifest = _write_manifest(tmp_path / "manifest.json", _manifest(snapshot, backup=backup))
    review = _run(manifest, target_path, tmp_path / "staging.sqlite3", tmp_path / "review.json")
    manifest = _bind_approval_to_dry_run(manifest, review)
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["owner_crosswalk"]["8"]["user_id"] = OWNER_A
    manifest = _write_manifest(manifest, data)

    with pytest.raises(ValueError, match="crosswalk"):
        _run(
            manifest,
            target_path,
            tmp_path / "staging.sqlite3",
            tmp_path / "apply.json",
            apply=True,
            approval_ref="owner-approval-11f-test",
        )


def test_unmapped_source_user_is_quarantined_without_name_matching(tmp_path: Path) -> None:
    snapshot = tmp_path / "legacy.sqlite3"
    _snapshot(snapshot)
    target_path = tmp_path / "target.sqlite3"
    _target(target_path)
    data = _manifest(snapshot)
    data["owner_crosswalk"].pop("8")
    manifest = _write_manifest(tmp_path / "manifest.json", data)

    report = _run(
        manifest,
        target_path,
        tmp_path / "staging.sqlite3",
        tmp_path / "report.json",
    )

    assert report["counts"]["would_import_library"] == 1
    assert report["quarantine_reasons"]["owner_mapping_missing"] == 1
    assert "also-not-an-identity" not in (tmp_path / "report.json").read_text(encoding="utf-8")


def test_failed_target_batch_rolls_back_and_can_resume(tmp_path: Path, monkeypatch) -> None:
    from otakuneko_infrastructure.repositories import BusinessRepositories

    snapshot = tmp_path / "legacy.sqlite3"
    _snapshot(snapshot)
    target_path = tmp_path / "target.sqlite3"
    repositories = _target(target_path)
    backup = tmp_path / "backup.sqlite3"
    _verified_sqlite_backup(target_path, backup)
    manifest = _write_manifest(tmp_path / "manifest.json", _manifest(snapshot, backup=backup))
    review = _run(
        manifest,
        target_path,
        tmp_path / "staging.sqlite3",
        tmp_path / "review.json",
    )
    manifest = _bind_approval_to_dry_run(manifest, review)
    original = BusinessRepositories.create_library_item
    calls = 0

    def fail_second(self, *args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("synthetic interrupted batch")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(BusinessRepositories, "create_library_item", fail_second)
    with pytest.raises(RuntimeError, match="interrupted"):
        _run(
            manifest,
            target_path,
            tmp_path / "staging.sqlite3",
            tmp_path / "failed.json",
            apply=True,
            approval_ref="owner-approval-11f-test",
        )
    with repositories.transaction() as tx:
        assert tx.execute("SELECT count(*) AS count FROM media_items").fetchone()["count"] == 0
        assert tx.execute("SELECT count(*) AS count FROM library_items").fetchone()["count"] == 0

    monkeypatch.setattr(BusinessRepositories, "create_library_item", original)
    resumed = _run(
        manifest,
        target_path,
        tmp_path / "staging.sqlite3",
        tmp_path / "resumed.json",
        apply=True,
        approval_ref="owner-approval-11f-test",
    )
    assert resumed["counts"]["library_imported"] == 2


def test_apply_commits_and_resumes_between_bounded_batches(tmp_path: Path, monkeypatch) -> None:
    from otakuneko_infrastructure.repositories import BusinessRepositories

    snapshot = tmp_path / "legacy.sqlite3"
    _snapshot(snapshot)
    with sqlite3.connect(snapshot) as connection:
        subjects = [
            (1000 + index, "bangumi", f"bulk-{index}", 2, f"Bulk {index}", None, 0, None, None)
            for index in range(249)
        ]
        collections = [
            (
                1000 + index,
                7,
                "bangumi",
                f"bulk-{index}",
                1,
                None,
                None,
                "2026-10-06T12:00:00+00:00",
                0,
                "[]",
                0,
                0,
                2,
            )
            for index in range(249)
        ]
        connection.executemany("INSERT INTO subject VALUES(?,?,?,?,?,?,?,?,?)", subjects)
        connection.executemany(
            "INSERT INTO collection VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", collections
        )
    target_path = tmp_path / "target.sqlite3"
    repositories = _target(target_path)
    backup = tmp_path / "backup.sqlite3"
    _verified_sqlite_backup(target_path, backup)
    manifest = _write_manifest(tmp_path / "manifest.json", _manifest(snapshot, backup=backup))
    staging = tmp_path / "staging.sqlite3"
    review = _run(manifest, target_path, staging, tmp_path / "review.json")
    manifest = _bind_approval_to_dry_run(manifest, review)
    original = BusinessRepositories.create_library_item
    calls = 0

    def fail_first_item_of_second_batch(self, *args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 251:
            raise RuntimeError("synthetic interrupted batch")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(
        BusinessRepositories, "create_library_item", fail_first_item_of_second_batch
    )
    with pytest.raises(RuntimeError, match="interrupted batch"):
        _run(
            manifest,
            target_path,
            staging,
            tmp_path / "failed.json",
            apply=True,
            approval_ref="owner-approval-11f-test",
        )
    with repositories.transaction() as tx:
        assert tx.execute("SELECT count(*) AS count FROM library_items").fetchone()["count"] == 248
    with sqlite3.connect(staging) as connection:
        assert connection.execute("SELECT count(*) FROM batch_ledger").fetchone()[0] == 1

    monkeypatch.setattr(BusinessRepositories, "create_library_item", original)
    resumed = _run(
        manifest,
        target_path,
        staging,
        tmp_path / "resumed.json",
        apply=True,
        approval_ref="owner-approval-11f-test",
    )
    assert resumed["counts"]["library_imported"] == 3
    with repositories.transaction() as tx:
        assert tx.execute("SELECT count(*) AS count FROM library_items").fetchone()["count"] == 251
    with sqlite3.connect(staging) as connection:
        assert connection.execute("SELECT count(*) FROM batch_ledger").fetchone()[0] == 2


def test_synthetic_import_postgresql(
    tmp_path: Path,
    isolated_postgres_dsn: str,
    isolated_postgres_repository_set: PostgresRepositorySet,
) -> None:
    snapshot = tmp_path / "legacy.sqlite3"
    _snapshot(snapshot)
    with isolated_postgres_repository_set.transaction() as tx:
        tx.create_user(OWNER_A, TENANT_A, "Owner A", "2026-11-01T00:00:00+00:00")
        tx.create_user(OWNER_B, TENANT_B, "Owner B", "2026-11-01T00:00:00+00:00")
    backup = tmp_path / "postgres-target-backup.dump"
    backup.write_bytes(b"isolated PostgreSQL backup evidence fixture")
    manifest = _write_manifest(tmp_path / "manifest.json", _manifest(snapshot, backup=backup))
    review = _run(
        manifest,
        None,
        tmp_path / "staging.sqlite3",
        tmp_path / "review.json",
        target_postgres_dsn=isolated_postgres_dsn,
    )
    manifest = _bind_approval_to_dry_run(manifest, review)

    result = _run(
        manifest,
        None,
        tmp_path / "staging.sqlite3",
        tmp_path / "report.json",
        apply=True,
        approval_ref="owner-approval-11f-test",
        target_postgres_dsn=isolated_postgres_dsn,
    )

    assert result["target_dialect"] == "postgresql"
    assert result["counts"]["library_imported"] == 2
    assert result["counts"]["progress_imported"] == 2


def test_postgresql_source_snapshot_is_read_only_and_fingerprinted(
    tmp_path: Path, isolated_postgres_dsn: str, monkeypatch
) -> None:
    psycopg = pytest.importorskip("psycopg")
    from psycopg.types.json import Jsonb

    with psycopg.connect(isolated_postgres_dsn) as connection:
        connection.execute("CREATE TABLE users (id INTEGER PRIMARY KEY)")
        connection.execute(
            "CREATE TABLE subject (id INTEGER PRIMARY KEY, source TEXT NOT NULL, "
            "source_id TEXT NOT NULL, type INTEGER NOT NULL, name TEXT NOT NULL, "
            "name_cn TEXT, series BOOLEAN NOT NULL, eps INTEGER, volumes INTEGER)"
        )
        connection.execute(
            "CREATE TABLE collection (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, "
            "source TEXT NOT NULL, source_id TEXT NOT NULL, type INTEGER NOT NULL, "
            "rate INTEGER, comment TEXT, updated_at TIMESTAMPTZ NOT NULL, tags JSONB NOT NULL, "
            "vol_status INTEGER NOT NULL, ep_status INTEGER NOT NULL, "
            "subject_type INTEGER NOT NULL)"
        )
        connection.execute("INSERT INTO users VALUES (7)")
        connection.execute(
            "INSERT INTO subject VALUES (1,'bangumi','101',2,'Anime','Anime',false,12,NULL)"
        )
        connection.execute(
            "INSERT INTO collection VALUES "
            "(10,7,'bangumi','101',3,8,'private note marker',"
            "'2026-10-01T12:00:00+00:00',%s,0,3,2)",
            (Jsonb(["favorite"]),),
        )
    fingerprint = fingerprint_postgresql_snapshot(isolated_postgres_dsn)
    monkeypatch.setenv("OTAKUNEKO_IMPORT_SOURCE_POSTGRES_DSN", isolated_postgres_dsn)
    archive = tmp_path / "source.dump"
    archive.write_bytes(b"synthetic verified PostgreSQL snapshot archive")
    data: dict[str, object] = {
        "manifest_version": 1,
        "mapping_version": "batch11-f-mapping-v1",
        "source": {
            "kind": "postgresql",
            "dsn_env": "OTAKUNEKO_IMPORT_SOURCE_POSTGRES_DSN",
            "fingerprint": fingerprint,
            "schema_version": "otakuneko-legacy-model-v1",
            "snapshot_reference": "isolated-source-restore-test",
            "snapshot_archive": {
                "path": str(archive),
                "sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
                "restore_verification_reference": "isolated-source-restore-test",
            },
        },
        "owner_crosswalk": {"7": {"tenant_id": TENANT_A, "user_id": OWNER_A}},
    }
    target_path = tmp_path / "target.sqlite3"
    _target(target_path)
    manifest = _write_manifest(tmp_path / "manifest.json", data)

    report = _run(
        manifest,
        target_path,
        tmp_path / "staging.sqlite3",
        tmp_path / "report.json",
    )

    assert report["counts"]["would_import_library"] == 1
    with psycopg.connect(isolated_postgres_dsn) as connection:
        assert connection.execute("SELECT count(*) FROM collection").fetchone()[0] == 1
