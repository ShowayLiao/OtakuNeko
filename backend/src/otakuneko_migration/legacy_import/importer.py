from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib import import_module
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from otakuneko_infrastructure.catalog_repository import CatalogRepository
from otakuneko_infrastructure.database import SqlExecutor
from otakuneko_migration.legacy_import.mapping import (
    MediaClassification,
    ProgressClassification,
    classify_library_fields,
    classify_media,
    classify_progress,
    classify_schedule,
    normalize_legacy_timestamp,
)
from otakuneko_services.normalization import normalize_catalog_title

MAPPING_VERSION = "batch11-f-mapping-v1"
SOURCE_SCHEMA_VERSION = "otakuneko-legacy-model-v1"
IMPORT_BATCH_SIZE = 250
SOURCE_TABLE_COLUMNS: dict[str, tuple[str, ...]] = {
    "users": ("id",),
    "subject": ("id", "source", "source_id", "type", "name", "name_cn", "series", "eps", "volumes"),
    "collection": (
        "id",
        "user_id",
        "source",
        "source_id",
        "type",
        "rate",
        "comment",
        "updated_at",
        "tags",
        "vol_status",
        "ep_status",
        "subject_type",
    ),
    "schedules": (
        "id",
        "source",
        "source_id",
        "day_of_week",
        "start_time",
        "watch_day",
        "watch_time",
        "duration",
        "user_id",
        "watch_type",
    ),
}
SELECT_COLUMNS: dict[str, tuple[str, ...]] = {
    "users": ("id",),
    "subject": ("id", "source", "source_id", "type", "name", "name_cn", "series", "eps", "volumes"),
    "collection": SOURCE_TABLE_COLUMNS["collection"],
    "schedules": SOURCE_TABLE_COLUMNS["schedules"],
}


@dataclass(frozen=True, slots=True)
class SourceCollection:
    record: dict[str, Any]
    subject: dict[str, Any] | None
    user_exists: bool


@dataclass(slots=True)
class SourceSnapshot:
    fingerprint: str
    dialect: str
    connection: Any
    has_schedules: bool
    sqlite_path: Path | None = None

    def verify_stable(self) -> None:
        if self.sqlite_path is not None and _file_sha256(self.sqlite_path) != self.fingerprint:
            raise ValueError("source snapshot changed while being read")

    def iter_collection_batches(self) -> Iterator[list[SourceCollection]]:
        columns = SELECT_COLUMNS["collection"]
        subject_columns = SELECT_COLUMNS["subject"]
        collection_select = ",".join(f'c."{column}" AS "c_{column}"' for column in columns)
        subject_select = ",".join(f's."{column}" AS "s_{column}"' for column in subject_columns)
        query = (
            f"SELECT {collection_select},{subject_select},u.id AS source_user_present "
            'FROM "collection" c '
            'LEFT JOIN "subject" s ON s.source=c.source AND s.source_id=c.source_id '
            'LEFT JOIN "users" u ON u.id=c.user_id '
            "ORDER BY c.id"
        )
        if self.dialect == "sqlite":
            cursor = self.connection.execute(query)
            try:
                while rows := cursor.fetchmany(IMPORT_BATCH_SIZE):
                    yield [_source_collection(row, columns, subject_columns) for row in rows]
            finally:
                cursor.close()
            return

        with self.connection.cursor(name=f"legacy_collections_{uuid4().hex}") as cursor:
            cursor.execute(query)
            while rows := cursor.fetchmany(IMPORT_BATCH_SIZE):
                yield [_source_collection(row, columns, subject_columns) for row in rows]

    def iter_schedule_batches(self) -> Iterator[list[dict[str, Any]]]:
        if not self.has_schedules:
            return
        columns = SELECT_COLUMNS["schedules"]
        selected = ",".join(f'"{column}"' for column in columns)
        query = f'SELECT {selected} FROM "schedules" ORDER BY id'
        if self.dialect == "sqlite":
            cursor = self.connection.execute(query)
            try:
                while rows := cursor.fetchmany(IMPORT_BATCH_SIZE):
                    yield [dict(row) for row in rows]
            finally:
                cursor.close()
            return

        with self.connection.cursor(name=f"legacy_schedules_{uuid4().hex}") as cursor:
            cursor.execute(query)
            while rows := cursor.fetchmany(IMPORT_BATCH_SIZE):
                yield [_json_safe(dict(row)) for row in rows]


@dataclass(frozen=True, slots=True)
class TargetSpec:
    dialect: str
    sqlite_path: Path | None = None
    postgres_dsn: str | None = None


@dataclass(frozen=True, slots=True)
class PlannedCollection:
    source_id: str
    tenant_id: str
    owner_id: str
    media: MediaClassification
    media_id: str
    create_media: bool
    library_id: str
    status: str
    rating: int | None
    notes: str | None
    tags: list[tuple[str, str]]
    updated_at: str
    library_exists: bool
    progress: list[tuple[str, ProgressClassification, bool]]


@dataclass(frozen=True, slots=True)
class Analysis:
    planned: list[PlannedCollection]
    quarantines: list[tuple[str, str, str]]
    title_collisions: int


def run_import(
    *,
    manifest_path: Path,
    target_sqlite: Path | None = None,
    target_postgres_dsn: str | None = None,
    staging_path: Path,
    report_path: Path,
    apply: bool = False,
    approval_ref: str | None = None,
) -> dict[str, Any]:
    manifest_file = manifest_path.resolve()
    manifest = _read_manifest(manifest_file)
    target = _target_spec(target_sqlite, target_postgres_dsn)
    _validate_operation_paths(
        manifest,
        manifest_file,
        target,
        staging_path,
        report_path,
    )
    target_fingerprint = _target_fingerprint(target)
    owner_crosswalk = manifest["owner_crosswalk"]
    mapping_fingerprint = _mapping_fingerprint(owner_crosswalk)
    report: dict[str, Any]
    with _read_source(manifest, manifest_file.parent) as source:
        expected_fingerprint = manifest["source"]["fingerprint"]
        if source.fingerprint != expected_fingerprint:
            raise ValueError("source fingerprint does not match the approved manifest")
        batch_id = hashlib.sha256(
            f"{source.fingerprint}:{MAPPING_VERSION}:{mapping_fingerprint}:{target_fingerprint}".encode()
        ).hexdigest()
        if apply:
            _require_apply_approval(
                manifest,
                approval_ref,
                mapping_fingerprint,
                target_fingerprint,
                manifest_file.parent,
            )

        with _staging_database(staging_path) as staging:
            _prepare_staging(staging, batch_id, owner_crosswalk)
            counts = _empty_counts()
            with _target_transaction(target, read_only=True) as tx:
                _validate_target_schema(tx)
                for source_batch in source.iter_collection_batches():
                    staging.execute("BEGIN IMMEDIATE")
                    try:
                        analysis = _analyze_batch(
                            source_batch,
                            owner_crosswalk,
                            tx,
                            batch_id,
                            staging=staging,
                        )
                        _stage_collection_batch(staging, batch_id, source_batch, analysis)
                        _accumulate_analysis_counts(counts, analysis, len(source_batch))
                        staging.commit()
                    except BaseException:
                        staging.rollback()
                        raise
                for schedule_batch in source.iter_schedule_batches():
                    staging.execute("BEGIN IMMEDIATE")
                    try:
                        _stage_schedule_batch(staging, batch_id, schedule_batch)
                        counts["source_schedules"] += len(schedule_batch)
                        counts["quarantined"] += len(schedule_batch)
                        staging.commit()
                    except BaseException:
                        staging.rollback()
                        raise

                counts["media_name_collisions"] = int(
                    staging.execute(
                        "SELECT count(*) FROM ("
                        "SELECT title_hash FROM preflight_title_identities "
                        "WHERE batch_id=? GROUP BY title_hash HAVING count(*) > 1"
                        ")",
                        (batch_id,),
                    ).fetchone()[0]
                )
            source.verify_stable()
            counts.update({"rejected": 0, "updated": 0})
            quarantine_fingerprint = _quarantine_fingerprint_from_staging(staging, batch_id)
            if (
                apply
                and manifest["approval"].get("quarantine_fingerprint") != quarantine_fingerprint
            ):
                raise ValueError("quarantine review does not match the current source records")

            if apply:
                now = datetime.now(UTC).isoformat()
                totals = {
                    "library_imported": 0,
                    "progress_imported": 0,
                    "library_skipped_existing": 0,
                    "progress_skipped_existing": 0,
                    "media_reused": 0,
                }
                _record_ledger(
                    staging_path,
                    batch_id,
                    source.fingerprint,
                    "applying",
                    counts,
                    part_number=None,
                )
                for part_number, source_batch in enumerate(
                    source.iter_collection_batches(), start=1
                ):
                    with _target_transaction(target, read_only=False) as tx:
                        _validate_target_schema(tx)
                        analysis = _analyze_batch(
                            source_batch,
                            owner_crosswalk,
                            tx,
                            batch_id,
                        )
                        (
                            part_library_imported,
                            part_progress_imported,
                            part_media_reused,
                            part_library_skipped,
                            part_progress_skipped,
                        ) = _apply_plan(tx, analysis, now)
                    part_counts = {
                        "library_imported": part_library_imported,
                        "progress_imported": part_progress_imported,
                        "library_skipped_existing": part_library_skipped,
                        "progress_skipped_existing": part_progress_skipped,
                        "media_reused": part_media_reused,
                    }
                    for key, value in part_counts.items():
                        totals[key] += value
                    _record_ledger(
                        staging_path,
                        batch_id,
                        source.fingerprint,
                        "applied",
                        part_counts,
                        part_number=part_number,
                        batch_status="applying",
                        batch_counts=totals,
                    )
                counts.update(totals)
                counts["activities_created"] = 0
                _record_ledger(
                    staging_path,
                    batch_id,
                    source.fingerprint,
                    "applied",
                    counts,
                    part_number=None,
                )
                mode = "apply"
            else:
                counts["library_imported"] = 0
                counts["progress_imported"] = 0
                counts["activities_created"] = 0
                _record_ledger(
                    staging_path,
                    batch_id,
                    source.fingerprint,
                    "dry_run",
                    counts,
                )
                mode = "dry_run"

            reasons = {
                str(row[0]): int(row[1])
                for row in staging.execute(
                    "SELECT reason_code,count(*) FROM staged_quarantines "
                    "WHERE batch_id=? GROUP BY reason_code ORDER BY reason_code",
                    (batch_id,),
                )
            }
            report = {
                "batch_id": batch_id,
                "mapping_version": MAPPING_VERSION,
                "mapping_fingerprint": mapping_fingerprint,
                "quarantine_fingerprint": quarantine_fingerprint,
                "source_fingerprint": source.fingerprint,
                "source_schema_version": SOURCE_SCHEMA_VERSION,
                "target_dialect": target.dialect,
                "target_fingerprint": target_fingerprint,
                "mode": mode,
                "counts": counts,
                "quarantine_reasons": reasons,
            }
    _write_report(report_path, report, batch_id, staging_path)
    return report


def _target_spec(sqlite_path: Path | None, postgres_dsn: str | None) -> TargetSpec:
    if (sqlite_path is None) == (postgres_dsn is None):
        raise ValueError("select exactly one explicit target database")
    if sqlite_path is not None:
        return TargetSpec("sqlite", sqlite_path=sqlite_path.resolve())
    if not postgres_dsn:
        raise ValueError("PostgreSQL target DSN is empty")
    return TargetSpec("postgresql", postgres_dsn=postgres_dsn)


def _target_fingerprint(target: TargetSpec) -> str:
    if target.sqlite_path is not None:
        identity: dict[str, str] = {
            "dialect": target.dialect,
            "path": str(target.sqlite_path.resolve()),
        }
    elif target.postgres_dsn is not None:
        psycopg = import_module("psycopg")
        with psycopg.connect(target.postgres_dsn) as connection:
            parameters = connection.info.get_parameters()
        identity = {
            "dialect": target.dialect,
            **{
                key: str(parameters[key])
                for key in ("host", "hostaddr", "port", "dbname", "service", "options")
                if parameters.get(key) is not None
            },
        }
    else:
        raise ValueError("target database identity is unavailable")
    canonical = json.dumps(identity, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _validate_operation_paths(
    manifest: dict[str, Any],
    manifest_path: Path,
    target: TargetSpec,
    staging_path: Path,
    report_path: Path,
) -> None:
    source = manifest["source"]
    inputs: list[tuple[str, Path]] = [("manifest", manifest_path)]
    if source.get("kind") == "sqlite":
        _append_sqlite_paths(
            inputs,
            "source snapshot",
            _resolve_manifest_path(source["path"], manifest_path.parent),
        )
    elif isinstance(source.get("snapshot_archive"), dict):
        archive_path = source["snapshot_archive"].get("path")
        if isinstance(archive_path, str) and archive_path:
            inputs.append(
                ("source archive", _resolve_manifest_path(archive_path, manifest_path.parent))
            )
    if target.sqlite_path is not None:
        _append_sqlite_paths(inputs, "target database", target.sqlite_path)
    backup = manifest.get("target_backup")
    if isinstance(backup, dict):
        backup_path = backup.get("path")
        if isinstance(backup_path, str) and backup_path:
            resolved_backup = _resolve_manifest_path(backup_path, manifest_path.parent)
            if target.dialect == "sqlite":
                _append_sqlite_paths(inputs, "target backup", resolved_backup)
            else:
                inputs.append(("target backup", resolved_backup))

    outputs = [
        ("staging database", staging_path.resolve()),
        ("report", report_path.resolve()),
        ("quarantine report", report_path.resolve().with_suffix(".quarantine.jsonl")),
    ]
    seen: list[tuple[str, Path]] = []
    for label, path in inputs + outputs:
        resolved = path.resolve()
        for other_label, other_path in seen:
            if _paths_alias(resolved, other_path):
                raise ValueError(f"staging/report paths must not overlap {other_label} and {label}")
        seen.append((label, resolved))


def _append_sqlite_paths(inputs: list[tuple[str, Path]], label: str, path: Path) -> None:
    inputs.append((label, path))
    inputs.extend(
        (f"{label} {suffix} sidecar", Path(f"{path}{suffix}"))
        for suffix in ("-wal", "-shm", "-journal")
    )


def _resolve_manifest_path(raw_path: str, manifest_dir: Path) -> Path:
    path = Path(raw_path)
    return (manifest_dir / path).resolve() if not path.is_absolute() else path.resolve()


def _paths_alias(left: Path, right: Path) -> bool:
    if os.path.normcase(str(left)) == os.path.normcase(str(right)):
        return True
    if left.exists() and right.exists():
        try:
            return left.samefile(right)
        except OSError:
            return False
    return False


def _read_manifest(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError("cannot read import manifest") from error
    if not isinstance(data, dict) or data.get("manifest_version") != 1:
        raise ValueError("unsupported import manifest version")
    if data.get("mapping_version") != MAPPING_VERSION:
        raise ValueError("manifest mapping version is not supported")
    source = data.get("source")
    if not isinstance(source, dict) or source.get("schema_version") != SOURCE_SCHEMA_VERSION:
        raise ValueError("manifest source schema version is not supported")
    if source.get("kind") == "sqlite" and not source.get("snapshot_reference"):
        raise ValueError("SQLite source snapshot reference is required")
    fingerprint = source.get("fingerprint")
    if not isinstance(fingerprint, str) or len(fingerprint) != 64:
        raise ValueError("manifest source fingerprint is invalid")
    try:
        int(fingerprint, 16)
    except ValueError as error:
        raise ValueError("manifest source fingerprint is invalid") from error
    crosswalk = data.get("owner_crosswalk")
    if not isinstance(crosswalk, dict):
        raise ValueError("owner crosswalk must be an explicit object")
    for source_user_id, target in crosswalk.items():
        if not isinstance(source_user_id, str) or not isinstance(target, dict):
            raise ValueError("owner crosswalk entry is invalid")
        tenant_id = target.get("tenant_id")
        user_id = target.get("user_id")
        if not isinstance(tenant_id, str) or not isinstance(user_id, str):
            raise ValueError("owner crosswalk must map to explicit target IDs")
        _validate_uuid(tenant_id, "owner crosswalk tenant ID")
        _validate_uuid(user_id, "owner crosswalk user ID")
    return data


def _validate_uuid(value: str, label: str) -> None:
    try:
        UUID(value)
    except ValueError as error:
        raise ValueError(f"{label} must be a UUID") from error


def _mapping_fingerprint(owner_crosswalk: dict[str, Any]) -> str:
    canonical = json.dumps(
        owner_crosswalk,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


@contextmanager
def _read_source(manifest: dict[str, Any], manifest_dir: Path) -> Iterator[SourceSnapshot]:
    source = manifest["source"]
    kind = source.get("kind")
    if kind == "sqlite":
        raw_path = source.get("path")
        if not isinstance(raw_path, str) or not raw_path:
            raise ValueError("SQLite source path is required")
        path = _resolve_manifest_path(raw_path, manifest_dir)
        if Path(str(path) + "-wal").exists():
            raise ValueError("SQLite source must be a consolidated, standalone snapshot")
        before = _file_sha256(path)
        try:
            connection = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
            try:
                connection.row_factory = sqlite3.Row
                connection.execute("BEGIN")
                has_schedules = _validate_sqlite_source_schema(connection)
                yield SourceSnapshot(before, "sqlite", connection, has_schedules, path)
            finally:
                connection.close()
        except (OSError, sqlite3.Error) as error:
            raise ValueError("cannot read legacy SQLite snapshot") from error
        if before != _file_sha256(path):
            raise ValueError("source snapshot changed while being read")
        return
    if kind == "postgresql":
        env_name = source.get("dsn_env")
        if not isinstance(env_name, str) or not env_name:
            raise ValueError("PostgreSQL source must name a DSN environment variable")
        dsn = os.environ.get(env_name)
        if not dsn:
            raise ValueError("PostgreSQL source DSN environment variable is unset")
        snapshot_archive = source.get("snapshot_archive")
        if not isinstance(snapshot_archive, dict):
            raise ValueError("PostgreSQL source requires a verified snapshot archive")
        archive_path = _resolve_manifest_path(str(snapshot_archive.get("path", "")), manifest_dir)
        if _file_sha256(archive_path) != snapshot_archive.get("sha256"):
            raise ValueError("PostgreSQL source snapshot archive fingerprint mismatch")
        if not snapshot_archive.get("restore_verification_reference"):
            raise ValueError("PostgreSQL source snapshot restore evidence is required")
        with _read_postgresql_source(dsn) as postgres_source:
            yield postgres_source
        return
    raise ValueError("unsupported legacy source database kind")


def _file_sha256(path: Path) -> str:
    try:
        digest = hashlib.sha256()
        with path.open("rb") as source_file:
            while block := source_file.read(1024 * 1024):
                digest.update(block)
        return digest.hexdigest()
    except OSError as error:
        raise ValueError("snapshot file is not readable") from error


def fingerprint_sqlite_snapshot(path: Path) -> str:
    path = path.resolve()
    if Path(str(path) + "-wal").exists():
        raise ValueError("SQLite source must be a consolidated, standalone snapshot")
    before = _file_sha256(path)
    connection = sqlite3.connect(f"{path.as_uri()}?mode=ro&immutable=1", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        _validate_sqlite_source_schema(connection)
    finally:
        connection.close()
    if before != _file_sha256(path):
        raise ValueError("source snapshot changed while being read")
    return before


def fingerprint_postgresql_snapshot(dsn: str) -> str:
    with _read_postgresql_source(dsn) as source:
        return source.fingerprint


def _validate_sqlite_source_schema(connection: sqlite3.Connection) -> bool:
    present_tables = {
        str(row["name"])
        for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    for table, required_columns in SOURCE_TABLE_COLUMNS.items():
        if table == "schedules" and table not in present_tables:
            continue
        if table not in present_tables:
            raise ValueError(f"legacy snapshot is missing required table: {table}")
        columns = {str(row["name"]) for row in connection.execute(f'PRAGMA table_info("{table}")')}
        if not set(required_columns).issubset(columns):
            raise ValueError(f"legacy snapshot schema is unsupported: {table}")
    duplicate = connection.execute(
        'SELECT 1 FROM "subject" GROUP BY source,source_id HAVING count(*)>1 LIMIT 1'
    ).fetchone()
    if duplicate is not None:
        raise ValueError("legacy snapshot contains duplicate external subject identity")
    return "schedules" in present_tables


@contextmanager
def _read_postgresql_source(dsn: str) -> Iterator[SourceSnapshot]:
    psycopg = import_module("psycopg")
    dict_row = import_module("psycopg.rows").dict_row
    connection = psycopg.connect(dsn, row_factory=dict_row)
    try:
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        present_columns = connection.execute(
            "SELECT table_name, column_name FROM information_schema.columns "
            "WHERE table_schema=current_schema()"
        ).fetchall()
        schema: dict[str, set[str]] = defaultdict(set)
        for row in present_columns:
            schema[str(row["table_name"])].add(str(row["column_name"]))
        for table, required_columns in SOURCE_TABLE_COLUMNS.items():
            if table == "schedules" and table not in schema:
                continue
            if table not in schema or not set(required_columns).issubset(schema[table]):
                raise ValueError(f"legacy snapshot schema is unsupported: {table}")
        duplicate = connection.execute(
            'SELECT 1 FROM "subject" GROUP BY source,source_id HAVING count(*)>1 LIMIT 1'
        ).fetchone()
        if duplicate is not None:
            raise ValueError("legacy snapshot contains duplicate external subject identity")
        fingerprint = _postgres_rows_fingerprint(connection, schema)
        yield SourceSnapshot(fingerprint, "postgresql", connection, "schedules" in schema)
    finally:
        connection.close()


def _source_collection(
    row: Any,
    collection_columns: tuple[str, ...],
    subject_columns: tuple[str, ...],
) -> SourceCollection:
    record = {column: _json_safe(row[f"c_{column}"]) for column in collection_columns}
    subject_id = row["s_id"]
    subject = (
        {column: _json_safe(row[f"s_{column}"]) for column in subject_columns}
        if subject_id is not None
        else None
    )
    return SourceCollection(record, subject, row["source_user_present"] is not None)


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, datetime):
        return value.isoformat()
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _postgres_rows_fingerprint(connection: Any, schema: dict[str, set[str]]) -> str:
    digest = hashlib.sha256()
    for table in sorted(SOURCE_TABLE_COLUMNS):
        if table == "schedules" and table not in schema:
            continue
        selected = ",".join(f'"{column}"' for column in SELECT_COLUMNS[table])
        with connection.cursor(name=f"legacy_fingerprint_{table}_{uuid4().hex}") as cursor:
            cursor.execute(f'SELECT {selected} FROM "{table}" ORDER BY id')
            while rows := cursor.fetchmany(IMPORT_BATCH_SIZE):
                for row in rows:
                    digest.update(table.encode())
                    digest.update(b"\0")
                    digest.update(
                        json.dumps(
                            _json_safe(dict(row)),
                            ensure_ascii=False,
                            sort_keys=True,
                            separators=(",", ":"),
                        ).encode()
                    )
                    digest.update(b"\n")
    return digest.hexdigest()


@contextmanager
def _target_transaction(target: TargetSpec, *, read_only: bool) -> Iterator[CatalogRepository]:
    if target.dialect == "sqlite":
        if target.sqlite_path is None:
            raise ValueError("SQLite target path is required")
        path = target.sqlite_path
        if read_only:
            uri = f"{path.as_uri()}?mode=ro"
            connection = sqlite3.connect(uri, uri=True)
        else:
            connection = sqlite3.connect(path)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA foreign_keys=ON")
            if not read_only:
                connection.execute("BEGIN IMMEDIATE")
            yield CatalogRepository(SqlExecutor(connection, "sqlite"))
            if not read_only:
                connection.commit()
        except BaseException:
            if not read_only:
                connection.rollback()
            raise
        finally:
            connection.close()
        return

    if target.postgres_dsn is None:
        raise ValueError("PostgreSQL target DSN is required")
    psycopg = import_module("psycopg")
    dict_row = import_module("psycopg.rows").dict_row
    with psycopg.connect(target.postgres_dsn, row_factory=dict_row) as connection:
        if read_only:
            connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        else:
            connection.execute("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE")
        yield CatalogRepository(SqlExecutor(connection, "postgresql"))


def _validate_target_schema(tx: CatalogRepository) -> None:
    try:
        row = tx.execute("SELECT max(version) AS version FROM schema_migrations").fetchone()
    except Exception as error:
        raise ValueError("target database has no supported business schema") from error
    if row is None or row["version"] is None or int(row["version"]) < 6:
        raise ValueError("target business schema must be migrated through version 6")


def _analyze_batch(
    source_batch: list[SourceCollection],
    owner_crosswalk: dict[str, Any],
    tx: CatalogRepository,
    batch_id: str,
    *,
    staging: sqlite3.Connection | None = None,
) -> Analysis:
    planned: list[PlannedCollection] = []
    quarantines: list[tuple[str, str, str]] = []
    known_media: dict[tuple[str, str, str], tuple[str, bool]] = {}
    planned_library_keys: set[tuple[str, str, str]] = set()
    planned_progress_keys: set[tuple[str, str, str, str, str]] = set()

    for source_row in source_batch:
        row = source_row.record
        source_id = str(row.get("id", ""))
        source_user_id = str(row.get("user_id", ""))
        if not source_row.user_exists:
            quarantines.append(("collection", source_id, "orphan_source_user"))
            continue
        crosswalk = owner_crosswalk.get(source_user_id)
        if not isinstance(crosswalk, dict):
            quarantines.append(("collection", source_id, "owner_mapping_missing"))
            continue
        tenant_id = str(crosswalk["tenant_id"])
        owner_id = str(crosswalk["user_id"])
        target_user = tx.get_user(tenant_id, owner_id)
        if target_user is None or target_user.get("status") != "active":
            quarantines.append(("collection", source_id, "owner_mapping_target_unavailable"))
            continue

        source_subject = source_row.subject
        if source_subject is None:
            quarantines.append(("collection", source_id, "subject_reference_missing"))
            continue
        try:
            media = classify_media(source_subject)
            raw_subject_type = row.get("subject_type")
            if raw_subject_type not in (None, 0, "0"):
                try:
                    matching_type = int(raw_subject_type) == int(source_subject["type"])
                except (TypeError, ValueError):
                    matching_type = False
                if not matching_type:
                    raise ValueError("subject_type_mismatch")
            status, rating, notes, tags = classify_library_fields(row)
            updated_at = normalize_legacy_timestamp(row.get("updated_at"))
            progress_specs = classify_progress(source_subject, row, media.media_type)
        except (KeyError, TypeError, ValueError) as error:
            reason = str(error) if str(error) else "invalid_legacy_record"
            quarantines.append(("collection", source_id, reason))
            continue

        external_key = (media.provider, media.media_type, media.external_id)
        external = tx.find_by_external_ref(*external_key)
        if external_key in known_media:
            media_id, create_media = known_media[external_key]
            if create_media:
                known_media[external_key] = (media_id, False)
                create_media = False
        elif staging is not None:
            previous = staging.execute(
                "SELECT media_id FROM preflight_media_keys "
                "WHERE batch_id=? AND provider=? AND media_type=? AND external_id=?",
                (batch_id, *external_key),
            ).fetchone()
            if previous is not None:
                media_id, create_media = str(previous[0]), False
            else:
                media_id = (
                    str(external["media_id"])
                    if external is not None
                    else _stable_id(
                        batch_id,
                        "media",
                        f"{media.provider}:{media.media_type}:{media.external_id}",
                    )
                )
                create_media = external is None
                staging.execute(
                    "INSERT INTO preflight_media_keys VALUES(?,?,?,?,?)",
                    (batch_id, *external_key, media_id),
                )
            known_media[external_key] = (media_id, create_media)
        elif external is not None:
            media_id, create_media = str(external["media_id"]), False
            known_media[external_key] = (media_id, create_media)
        else:
            media_id = _stable_id(
                batch_id,
                "media",
                f"{media.provider}:{media.media_type}:{media.external_id}",
            )
            create_media = True
            known_media[external_key] = (media_id, create_media)
        if staging is not None:
            title_hash = _digest(normalize_catalog_title(media.title))
            identity_hash = _digest("\0".join(external_key))
            staging.execute(
                "INSERT OR IGNORE INTO preflight_title_identities VALUES(?,?,?)",
                (batch_id, title_hash, identity_hash),
            )
        library_key = (tenant_id, owner_id, media_id)
        library_exists = (
            tx.get_library_item(tenant_id, owner_id, media_id) is not None
            or library_key in planned_library_keys
        )
        if staging is not None:
            previous_library = staging.execute(
                "SELECT 1 FROM preflight_library_keys "
                "WHERE batch_id=? AND tenant_id=? AND user_id=? AND media_id=?",
                (batch_id, *library_key),
            ).fetchone()
            library_exists = library_exists or previous_library is not None
            staging.execute(
                "INSERT OR IGNORE INTO preflight_library_keys VALUES(?,?,?,?)",
                (batch_id, *library_key),
            )
        planned_library_keys.add(library_key)
        progress: list[tuple[str, ProgressClassification, bool]] = []
        for progress_spec in progress_specs:
            progress_key = (
                tenant_id,
                owner_id,
                media_id,
                progress_spec.kind,
                progress_spec.unit_kind,
            )
            existing = tx.get_progress(
                tenant_id, owner_id, media_id, progress_spec.kind, progress_spec.unit_kind
            )
            exists = existing is not None or progress_key in planned_progress_keys
            if staging is not None:
                previous_progress = staging.execute(
                    "SELECT 1 FROM preflight_progress_keys "
                    "WHERE batch_id=? AND tenant_id=? AND user_id=? AND media_id=? "
                    "AND kind=? AND unit_kind=?",
                    (batch_id, *progress_key),
                ).fetchone()
                exists = exists or previous_progress is not None
                staging.execute(
                    "INSERT OR IGNORE INTO preflight_progress_keys VALUES(?,?,?,?,?,?)",
                    (batch_id, *progress_key),
                )
            planned_progress_keys.add(progress_key)
            progress.append(
                (
                    _stable_id(batch_id, "progress", f"{source_id}:{progress_spec.unit_kind}"),
                    progress_spec,
                    exists,
                )
            )

        planned.append(
            PlannedCollection(
                source_id,
                tenant_id,
                owner_id,
                media,
                media_id,
                create_media,
                _stable_id(batch_id, "library", source_id),
                status,
                rating,
                notes,
                tags,
                updated_at,
                library_exists,
                progress,
            )
        )

    planned.sort(key=lambda item: item.source_id)
    quarantines.sort()
    return Analysis(planned, quarantines, 0)


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _stable_id(batch_id: str, entity: str, source_key: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"otakuneko-batch11-f:{batch_id}:{entity}:{source_key}"))


def _empty_counts() -> dict[str, int]:
    return {
        "source_collections": 0,
        "source_schedules": 0,
        "would_create_media": 0,
        "media_reused": 0,
        "would_import_library": 0,
        "library_skipped_existing": 0,
        "would_import_progress": 0,
        "progress_skipped_existing": 0,
        "quarantined": 0,
        "rejected": 0,
        "updated": 0,
        "media_name_collisions": 0,
    }


def _accumulate_analysis_counts(
    counts: dict[str, int], analysis: Analysis, source_count: int
) -> None:
    counts["source_collections"] += source_count
    counts["would_create_media"] += sum(1 for item in analysis.planned if item.create_media)
    counts["media_reused"] += sum(1 for item in analysis.planned if not item.create_media)
    counts["would_import_library"] += sum(1 for item in analysis.planned if not item.library_exists)
    counts["library_skipped_existing"] += sum(1 for item in analysis.planned if item.library_exists)
    counts["would_import_progress"] += sum(
        1 for item in analysis.planned for _, _, exists in item.progress if not exists
    )
    counts["progress_skipped_existing"] += sum(
        1 for item in analysis.planned for _, _, exists in item.progress if exists
    )
    counts["quarantined"] += len(analysis.quarantines)


def _apply_plan(
    tx: CatalogRepository, analysis: Analysis, now: str
) -> tuple[int, int, int, int, int]:
    imported = progress_imported = reused_media = skipped_library = skipped_progress = 0
    for item in analysis.planned:
        if item.create_media:
            tx.create_public_media(
                item.media_id,
                item.media.media_type,
                item.media.entity_kind,
                item.media.title,
                "legacy-import",
                original_language=None,
                release_year=None,
                now=now,
            )
            tx.attach_external_ref(
                item.media.provider,
                item.media.media_type,
                item.media.external_id,
                item.media_id,
                url=None,
                observed_at=now,
                source_updated_at=None,
            )
        else:
            reused_media += 1

        if item.library_exists:
            skipped_library += 1
        else:
            tx.create_library_item(
                item.library_id,
                item.tenant_id,
                item.owner_id,
                item.media_id,
                item.status,
                item.rating,
                item.notes,
                "import",
                item.updated_at,
            )
            tx.replace_library_item_tags(
                item.tenant_id,
                item.owner_id,
                item.library_id,
                item.tags,
                item.updated_at,
            )
            imported += 1

        for progress_id, progress_spec, exists in item.progress:
            if exists:
                skipped_progress += 1
                continue
            tx.create_progress(
                progress_id,
                item.tenant_id,
                item.owner_id,
                item.media_id,
                progress_spec.kind,
                progress_spec.unit_kind,
                progress_spec.payload,
                "import",
                item.updated_at,
            )
            progress_imported += 1
    return imported, progress_imported, reused_media, skipped_library, skipped_progress


@contextmanager
def _staging_database(staging_path: Path) -> Iterator[sqlite3.Connection]:
    staging_path = staging_path.resolve()
    staging_path.parent.mkdir(parents=True, exist_ok=True)
    with suppress(OSError):
        os.chmod(staging_path.parent, 0o700)
    connection = sqlite3.connect(staging_path)
    try:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS import_batches (
                batch_id TEXT PRIMARY KEY, source_fingerprint TEXT NOT NULL,
                mapping_version TEXT NOT NULL, status TEXT NOT NULL, counts_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS staged_records (
                batch_id TEXT NOT NULL, source_table TEXT NOT NULL, source_id TEXT NOT NULL,
                payload_json TEXT NOT NULL, disposition TEXT NOT NULL, reason_code TEXT NULL,
                PRIMARY KEY(batch_id, source_table, source_id)
            );
            CREATE TABLE IF NOT EXISTS staged_owner_crosswalk (
                batch_id TEXT NOT NULL, source_user_id TEXT NOT NULL,
                tenant_id TEXT NOT NULL, target_user_id TEXT NOT NULL,
                PRIMARY KEY(batch_id, source_user_id)
            );
            CREATE TABLE IF NOT EXISTS batch_ledger (
                batch_id TEXT NOT NULL, part_number INTEGER NOT NULL,
                part_checksum TEXT NOT NULL, status TEXT NOT NULL, counts_json TEXT NOT NULL,
                PRIMARY KEY(batch_id, part_number)
            );
            CREATE TABLE IF NOT EXISTS staged_quarantines (
                batch_id TEXT NOT NULL, source_table TEXT NOT NULL, source_id TEXT NOT NULL,
                reason_code TEXT NOT NULL,
                PRIMARY KEY(batch_id, source_table, source_id)
            );
            CREATE TABLE IF NOT EXISTS preflight_media_keys (
                batch_id TEXT NOT NULL, provider TEXT NOT NULL, media_type TEXT NOT NULL,
                external_id TEXT NOT NULL, media_id TEXT NOT NULL,
                PRIMARY KEY(batch_id, provider, media_type, external_id)
            );
            CREATE TABLE IF NOT EXISTS preflight_library_keys (
                batch_id TEXT NOT NULL, tenant_id TEXT NOT NULL, user_id TEXT NOT NULL,
                media_id TEXT NOT NULL,
                PRIMARY KEY(batch_id, tenant_id, user_id, media_id)
            );
            CREATE TABLE IF NOT EXISTS preflight_progress_keys (
                batch_id TEXT NOT NULL, tenant_id TEXT NOT NULL, user_id TEXT NOT NULL,
                media_id TEXT NOT NULL, kind TEXT NOT NULL, unit_kind TEXT NOT NULL,
                PRIMARY KEY(batch_id, tenant_id, user_id, media_id, kind, unit_kind)
            );
            CREATE TABLE IF NOT EXISTS preflight_title_identities (
                batch_id TEXT NOT NULL, title_hash TEXT NOT NULL, identity_hash TEXT NOT NULL,
                PRIMARY KEY(batch_id, title_hash, identity_hash)
            );
            """
        )
        yield connection
    finally:
        connection.close()
        with suppress(OSError):
            os.chmod(staging_path, 0o600)


def _prepare_staging(
    connection: sqlite3.Connection, batch_id: str, owner_crosswalk: dict[str, Any]
) -> None:
    connection.execute("BEGIN IMMEDIATE")
    for table in (
        "staged_records",
        "staged_owner_crosswalk",
        "staged_quarantines",
        "preflight_media_keys",
        "preflight_library_keys",
        "preflight_progress_keys",
        "preflight_title_identities",
    ):
        connection.execute(f"DELETE FROM {table} WHERE batch_id=?", (batch_id,))
    for source_user_id, target in sorted(owner_crosswalk.items()):
        connection.execute(
            "INSERT INTO staged_owner_crosswalk VALUES(?,?,?,?)",
            (batch_id, source_user_id, target["tenant_id"], target["user_id"]),
        )
    connection.commit()


def _stage_collection_batch(
    connection: sqlite3.Connection,
    batch_id: str,
    source_batch: list[SourceCollection],
    analysis: Analysis,
) -> None:
    quarantined = {
        source_id: reason
        for table, source_id, reason in analysis.quarantines
        if table == "collection"
    }
    planned_by_id = {item.source_id: item for item in analysis.planned}
    for source_row in source_batch:
        row = source_row.record
        source_id = str(row.get("id", ""))
        reason = quarantined.get(source_id)
        item = planned_by_id.get(source_id)
        safe_mapping: dict[str, Any] = {}
        if item is not None:
            safe_mapping = {
                "target_tenant_id": item.tenant_id,
                "target_user_id": item.owner_id,
                "provider": item.media.provider,
                "entity_type": item.media.media_type,
                "external_id": item.media.external_id,
                "target_media_id": item.media_id,
                "target_library_id": item.library_id,
                "library_status": item.status,
                "rating": item.rating,
                "notes_present": item.notes is not None,
                "tag_count": len(item.tags),
                "progress": [
                    {
                        "kind": spec.kind,
                        "unit_kind": spec.unit_kind,
                        "payload": spec.payload,
                    }
                    for _, spec, _ in item.progress
                ],
            }
        _stage_record(connection, batch_id, "collection", source_id, safe_mapping, reason)


def _stage_schedule_batch(
    connection: sqlite3.Connection, batch_id: str, schedule_batch: list[dict[str, Any]]
) -> None:
    for row in schedule_batch:
        source_id = str(row.get("id", ""))
        classification = classify_schedule(row)
        reason = classification.reason_code or "ambiguous_schedule_semantics"
        _stage_record(connection, batch_id, "schedules", source_id, {}, reason)


def _stage_record(
    connection: sqlite3.Connection,
    batch_id: str,
    table: str,
    source_id: str,
    safe_mapping: dict[str, Any],
    reason: str | None,
) -> None:
    payload = json.dumps(safe_mapping, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    disposition = "quarantine" if reason is not None else "staged"
    connection.execute(
        "INSERT OR REPLACE INTO staged_records VALUES(?,?,?,?,?,?)",
        (batch_id, table, source_id, payload, disposition, reason),
    )
    if reason is not None:
        connection.execute(
            "INSERT OR REPLACE INTO staged_quarantines VALUES(?,?,?,?)",
            (batch_id, table, source_id, reason),
        )


def _quarantine_fingerprint_from_staging(connection: sqlite3.Connection, batch_id: str) -> str:
    digest = hashlib.sha256()
    digest.update(b"[")
    first = True
    cursor = connection.execute(
        "SELECT source_table,source_id,reason_code FROM staged_quarantines "
        "WHERE batch_id=? ORDER BY source_table,source_id,reason_code",
        (batch_id,),
    )
    for row in cursor:
        if not first:
            digest.update(b",")
        first = False
        digest.update(
            json.dumps(list(row), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        )
    digest.update(b"]")
    return digest.hexdigest()


def _record_ledger(
    staging_path: Path,
    batch_id: str,
    source_fingerprint: str,
    status: str,
    counts: dict[str, int],
    *,
    part_number: int | None = 1,
    batch_status: str | None = None,
    batch_counts: dict[str, int] | None = None,
) -> None:
    connection = sqlite3.connect(staging_path.resolve())
    try:
        batch_serialized = json.dumps(
            batch_counts if batch_counts is not None else counts,
            sort_keys=True,
            separators=(",", ":"),
        )
        connection.execute(
            "INSERT INTO import_batches VALUES(?,?,?,?,?) "
            "ON CONFLICT(batch_id) DO UPDATE SET "
            "status=excluded.status,counts_json=excluded.counts_json",
            (
                batch_id,
                source_fingerprint,
                MAPPING_VERSION,
                batch_status or status,
                batch_serialized,
            ),
        )
        if part_number is not None:
            serialized = json.dumps(counts, sort_keys=True, separators=(",", ":"))
            digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()
            connection.execute(
                "INSERT INTO batch_ledger VALUES(?,?,?,?,?) "
                "ON CONFLICT(batch_id,part_number) DO UPDATE SET "
                "part_checksum=excluded.part_checksum,status=excluded.status,"
                "counts_json=excluded.counts_json",
                (batch_id, part_number, digest, status, serialized),
            )
        connection.commit()
    finally:
        connection.close()


def _require_apply_approval(
    manifest: dict[str, Any],
    approval_ref: str | None,
    mapping_fingerprint: str,
    target_fingerprint: str,
    manifest_dir: Path,
) -> None:
    approval = manifest.get("approval")
    if (
        not isinstance(approval, dict)
        or not approval_ref
        or approval.get("reference") != approval_ref
    ):
        raise ValueError("apply requires the matching explicit owner approval reference")
    if not approval.get("quarantine_review_reference"):
        raise ValueError("apply requires owner review evidence for the quarantine set")
    if approval.get("mapping_fingerprint") != mapping_fingerprint:
        raise ValueError("Owner approval does not match the current crosswalk")
    if approval.get("target_fingerprint") != target_fingerprint:
        raise ValueError("Owner approval does not match the current target database")
    backup = manifest.get("target_backup")
    if not isinstance(backup, dict) or not backup.get("restore_verification_reference"):
        raise ValueError("apply requires verified target backup and restore evidence")
    if backup.get("target_fingerprint") != target_fingerprint:
        raise ValueError("target backup evidence does not match the current target database")
    backup_path = Path(str(backup.get("path", "")))
    if not backup_path.is_absolute():
        backup_path = (manifest_dir / backup_path).resolve()
    if _file_sha256(backup_path) != backup.get("sha256"):
        raise ValueError("target backup fingerprint mismatch")


def _write_report(
    report_path: Path,
    report: dict[str, Any],
    batch_id: str,
    staging_path: Path,
) -> None:
    report_path = report_path.resolve()
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    quarantine_path = report_path.with_suffix(".quarantine.jsonl")
    with (
        sqlite3.connect(staging_path.resolve()) as connection,
        quarantine_path.open("w", encoding="utf-8", newline="\n") as output,
    ):
        cursor = connection.execute(
            "SELECT source_table,source_id,reason_code FROM staged_quarantines "
            "WHERE batch_id=? ORDER BY source_table,source_id,reason_code",
            (batch_id,),
        )
        for table, source_id, reason in cursor:
            output.write(
                json.dumps(
                    {
                        "batch_id": batch_id,
                        "source_table": table,
                        "source_id": source_id,
                        "reason_code": reason,
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                )
                + "\n"
            )
