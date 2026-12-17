from __future__ import annotations

import json
import os
import platform
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from uuid import UUID

import pytest

from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_infrastructure.repository_sets import SqliteRepositorySet

BATCH_SIZE = 5_000
CATALOG_TIMESTAMP = "2026-11-06T00:00:00+00:00"


def _percentile(samples: list[float], fraction: float) -> float:
    ordered = sorted(samples)
    if not ordered:
        return 0.0
    index = min(len(ordered) - 1, max(0, int((len(ordered) - 1) * fraction)))
    return ordered[index]


def _summary(samples_ms: list[float]) -> dict[str, float]:
    return {
        "p50_ms": _percentile(samples_ms, 0.50),
        "p95_ms": _percentile(samples_ms, 0.95),
        "p99_ms": _percentile(samples_ms, 0.99),
    }


def _seed_catalog(database: SqliteDatabase, start: int, count: int) -> float:
    started = time.perf_counter()
    with database.transaction() as tx:
        for offset in range(0, count, BATCH_SIZE):
            media_rows = []
            title_rows = []
            end = min(count, offset + BATCH_SIZE)
            for index in range(start + offset, start + end):
                media_id = str(UUID(int=index + 1))
                title_id = str(UUID(int=index + 1_000_001))
                title = f"Performance Title {index:07d}"
                normalized = title.casefold()
                media_rows.append(
                    (
                        media_id,
                        "anime",
                        "work",
                        "public",
                        None,
                        None,
                        title,
                        "active",
                        None,
                        1,
                        CATALOG_TIMESTAMP,
                        CATALOG_TIMESTAMP,
                    )
                )
                title_rows.append(
                    (
                        title_id,
                        media_id,
                        title,
                        "primary",
                        "",
                        normalized,
                        "performance-fixture",
                        1,
                        CATALOG_TIMESTAMP,
                        CATALOG_TIMESTAMP,
                    )
                )
            tx.connection.executemany(
                "INSERT INTO media_items(media_id,media_type,entity_kind,visibility,tenant_id,"
                "owner_id,canonical_title,lifecycle,merged_into_media_id,revision,created_at,"
                "updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                media_rows,
            )
            tx.connection.executemany(
                "INSERT INTO media_titles(media_title_id,media_id,title,title_type,language,"
                "normalized_title,source,is_primary,created_at,updated_at) "
                "VALUES(?,?,?, ?,?,?,?,?,?,?)",
                title_rows,
            )
            title_placeholders = ",".join("?" for _ in title_rows)
            search_rows = tx.connection.execute(
                "SELECT rowid,media_id,normalized_title FROM media_titles "
                f"WHERE media_title_id IN ({title_placeholders})",
                tuple(row[0] for row in title_rows),
            ).fetchall()
            tx.connection.executemany(
                "INSERT INTO media_title_search(rowid,media_id,normalized_title) VALUES(?,?,?)",
                search_rows,
            )
    return time.perf_counter() - started


def _catalog_query(database: SqliteDatabase, normalized_title: str) -> float:
    started = time.perf_counter()
    with SqliteRepositorySet(database).transaction() as tx:
        rows = tx.search_local(
            tenant_id="performance-tenant",
            owner_id="00000000-0000-0000-0000-000000000001",
            like_pattern=f"%{normalized_title}%",
            search_text=normalized_title,
            media_types=frozenset(),
            entity_kinds=frozenset(),
            languages=frozenset(),
            include_private=False,
            limit=20,
            offset=0,
        )
    if not rows:
        raise AssertionError("performance query did not find its seeded catalog row")
    return (time.perf_counter() - started) * 1000


def _performance_enabled() -> None:
    if os.environ.get("OTAKUNEKO_RUN_PERFORMANCE") != "1":
        pytest.skip("Long SQLite performance acceptance runs only in the Batch11-E gate")


def _write_metrics(name: str, result: dict[str, object]) -> None:
    backend_root = Path(__file__).resolve().parents[3]
    report_dir = backend_root / ".artifacts" / "performance"
    report_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "name": name,
        "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "machine": {
            "platform": platform.platform(),
            "processor": platform.processor(),
            "cpu_count": os.cpu_count(),
            "python": platform.python_version(),
        },
        "database": "SQLite",
        "sqlite_version": sqlite3.sqlite_version,
        "sqlite_config": {
            "journal_mode": "WAL",
            "synchronous": "FULL",
            "busy_timeout_ms": 5000,
        },
        **result,
    }
    (report_dir / f"{name}.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8"
    )


def test_sqlite_recent_catalog_search_preserves_order_and_rare_fallback(tmp_path: Path) -> None:
    database = SqliteDatabase(tmp_path / "catalog-order.sqlite3")
    repositories = SqliteRepositorySet(database)
    repositories.migrate()
    _seed_catalog(database, 0, 1_000)
    with repositories.transaction() as tx:
        tx.execute(
            "UPDATE media_items SET updated_at=? WHERE media_id=?",
            ("2026-11-07T00:00:00+00:00", str(UUID(int=2))),
        )
        recent = tx.search_local(
            tenant_id="performance-tenant",
            owner_id="00000000-0000-0000-0000-000000000001",
            like_pattern="%performance%",
            search_text="performance",
            media_types=frozenset(),
            entity_kinds=frozenset(),
            languages=frozenset(),
            include_private=False,
            limit=20,
            offset=15,
        )
        rare = tx.search_local(
            tenant_id="performance-tenant",
            owner_id="00000000-0000-0000-0000-000000000001",
            like_pattern="%performance title 0000000%",
            search_text="performance title 0000000",
            media_types=frozenset(),
            entity_kinds=frozenset(),
            languages=frozenset(),
            include_private=False,
            limit=20,
            offset=0,
        )

    assert [row["media_id"] for row in recent] == [
        str(UUID(int=index)) for index in range(986, 966, -1)
    ]
    assert [row["media_id"] for row in rare] == [str(UUID(int=1))]


@pytest.mark.parametrize("row_count", [10_000, 100_000, 1_000_000])
def test_sqlite_catalog_scale_queries(tmp_path: Path, row_count: int) -> None:
    _performance_enabled()
    database = SqliteDatabase(tmp_path / f"catalog-{row_count}.sqlite3")
    SqliteRepositorySet(database).migrate()
    import_seconds = _seed_catalog(database, 0, row_count)
    query_title = f"performance title {row_count - 1:07d}"
    sample_count = 100 if row_count < 1_000_000 else 30
    samples_ms = [_catalog_query(database, query_title) for _ in range(sample_count)]
    summary = _summary(samples_ms)
    common_samples_ms = [_catalog_query(database, "performance") for _ in range(5)]
    common_summary = _summary(common_samples_ms)
    _write_metrics(
        f"sqlite-catalog-{row_count}",
        {
            "row_count": row_count,
            "import_seconds": import_seconds,
            "database_bytes": (tmp_path / f"catalog-{row_count}.sqlite3").stat().st_size,
            "query_samples": len(samples_ms),
            "query_shape": "CatalogRepository.search_local SQLite FTS5 trigram substring",
            "data_distribution": "deterministic public media with one primary title each",
            "query_latency": summary,
            "common_query_latency": common_summary,
        },
    )
    assert summary["p95_ms"] <= 300
    assert common_summary["p95_ms"] <= 300


def test_sqlite_queries_remain_bounded_during_100k_import(tmp_path: Path) -> None:
    _performance_enabled()
    database = SqliteDatabase(tmp_path / "catalog-import-load.sqlite3")
    SqliteRepositorySet(database).migrate()
    _seed_catalog(database, 0, 10_000)
    samples_ms: list[float] = []
    failures: list[str] = []
    import_started = time.perf_counter()

    def import_remaining() -> None:
        try:
            for batch_start in range(10_000, 110_000, BATCH_SIZE):
                _seed_catalog(database, batch_start, BATCH_SIZE)
        except sqlite3.Error as error:
            failures.append(type(error).__name__)

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(import_remaining)
        query_title = "performance title 0005000"
        while not future.done():
            try:
                samples_ms.append(_catalog_query(database, query_title))
            except sqlite3.Error as error:
                failures.append(type(error).__name__)
        future.result()

    summary = _summary(samples_ms)
    _write_metrics(
        "sqlite-queries-during-100k-import",
        {
            "rows_before_import": 10_000,
            "rows_after_import": 110_000,
            "import_duration_seconds": time.perf_counter() - import_started,
            "query_samples": len(samples_ms),
            "query_latency": summary,
            "query_shape": "CatalogRepository.search_local SQLite FTS5 trigram substring",
            "data_distribution": "deterministic public media with one primary title each",
            "operation_errors": len(failures),
            "operation_error_types": sorted(set(failures)),
        },
    )
    assert not failures
    assert samples_ms
    assert summary["p95_ms"] <= 1_000


@pytest.mark.parametrize("writer_count", [1, 2])
def test_sqlite_sixty_second_concurrent_load(tmp_path: Path, writer_count: int) -> None:
    _performance_enabled()
    database_path = tmp_path / f"concurrency-{writer_count}-writers.sqlite3"
    database = SqliteDatabase(database_path)
    repositories = SqliteRepositorySet(database)
    repositories.migrate()
    with database.transaction() as tx:
        tx.execute(
            "INSERT INTO users(user_id,tenant_id,display_name,status,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?)",
            (
                str(UUID(int=900_001)),
                str(UUID(int=900_002)),
                "Performance Owner",
                "active",
                CATALOG_TIMESTAMP,
                CATALOG_TIMESTAMP,
            ),
        )
        tx.execute(
            "INSERT INTO local_owner_setup(singleton,tenant_id,user_id,completed_at) "
            "VALUES(1,?,?,?)",
            (str(UUID(int=900_002)), str(UUID(int=900_001)), CATALOG_TIMESTAMP),
        )
    _seed_catalog(database, 0, 1_000)

    duration_seconds = 60
    deadline = time.monotonic() + duration_seconds
    start_barrier = Barrier(writer_count + 5)
    writer_latencies: list[list[float]] = [[] for _ in range(writer_count)]
    writer_lock_waits: list[list[float]] = [[] for _ in range(writer_count)]
    reader_latencies: list[list[float]] = [[] for _ in range(5)]
    failures: list[str] = []

    def writer(worker_id: int) -> None:
        key = f"performance_writer_{worker_id}"
        iteration = 0
        start_barrier.wait()
        while time.monotonic() < deadline:
            started = time.perf_counter()
            try:
                with database.transaction() as tx:
                    lock_wait_started = time.perf_counter()
                    tx.execute("BEGIN IMMEDIATE")
                    writer_lock_waits[worker_id].append(
                        (time.perf_counter() - lock_wait_started) * 1000
                    )
                    tx.execute(
                        "INSERT INTO user_settings(tenant_id,owner_id,setting_key,value_json,"
                        "schema_version,updated_at) VALUES(?,?,?,?,?,?) "
                        "ON CONFLICT(tenant_id,owner_id,setting_key) DO UPDATE SET "
                        "value_json=excluded.value_json,updated_at=excluded.updated_at",
                        (
                            str(UUID(int=900_002)),
                            str(UUID(int=900_001)),
                            key,
                            json.dumps({"iteration": iteration}, separators=(",", ":")),
                            "1",
                            CATALOG_TIMESTAMP,
                        ),
                    )
                writer_latencies[worker_id].append((time.perf_counter() - started) * 1000)
            except sqlite3.Error as error:
                failures.append(type(error).__name__)
            iteration += 1

    def reader(worker_id: int) -> None:
        start_barrier.wait()
        while time.monotonic() < deadline:
            try:
                reader_latencies[worker_id].append(
                    _catalog_query(database, "performance title 0000500")
                )
            except sqlite3.OperationalError as error:
                failures.append(type(error).__name__)

    with ThreadPoolExecutor(max_workers=writer_count + 5) as pool:
        futures = [pool.submit(writer, index) for index in range(writer_count)]
        futures.extend(pool.submit(reader, index) for index in range(5))
        for future in futures:
            future.result(timeout=duration_seconds + 30)

    writer_samples = [sample for worker_samples in writer_latencies for sample in worker_samples]
    lock_wait_samples = [
        sample for worker_samples in writer_lock_waits for sample in worker_samples
    ]
    reader_samples = [sample for worker_samples in reader_latencies for sample in worker_samples]
    reader_summary = _summary(reader_samples)
    writer_summary = _summary(writer_samples)
    lock_wait_summary = _summary(lock_wait_samples)
    with database.transaction() as tx:
        setting_rows = tx.execute(
            "SELECT setting_key,value_json FROM user_settings "
            "WHERE tenant_id=? AND owner_id=? ORDER BY setting_key",
            (str(UUID(int=900_002)), str(UUID(int=900_001))),
        ).fetchall()
    expected_keys = {f"performance_writer_{index}" for index in range(writer_count)}
    actual_keys = {row["setting_key"] for row in setting_rows}
    if actual_keys != expected_keys:
        failures.append("writer_state_mismatch")
    for row in setting_rows:
        stored = json.loads(row["value_json"])
        if not isinstance(stored.get("iteration"), int) or stored["iteration"] < 0:
            failures.append("writer_value_mismatch")
    _write_metrics(
        f"sqlite-concurrency-{writer_count}-writers-5-readers",
        {
            "duration_seconds": duration_seconds,
            "writer_count": writer_count,
            "reader_count": 5,
            "read_operations": len(reader_samples),
            "write_operations": len(writer_samples),
            "reader_latency": reader_summary,
            "writer_transaction_latency": writer_summary,
            "writer_lock_wait_latency": lock_wait_summary,
            "data_distribution": "1000 public catalog rows and one settings key per writer",
            "query_shape": "CatalogRepository.search_local SQLite FTS5 trigram substring",
            "operation_errors": len(failures),
            "operation_error_types": sorted(set(failures)),
        },
    )
    assert reader_samples and writer_samples
    assert not failures
    assert reader_summary["p95_ms"] <= 300
