from __future__ import annotations

import hashlib
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_infrastructure.repository_sets import PostgresRepositorySet, SqliteRepositorySet


class _EmptyResult:
    def __init__(self, rows: list[dict[str, Any]] | None = None) -> None:
        self._rows = rows or []

    def fetchall(self) -> list[Any]:
        return list(self._rows)

    def fetchmany(self, size: int) -> list[Any]:
        return []


class _RecordingExecutor:
    def __init__(self, applied: list[dict[str, Any]] | None = None) -> None:
        self.statements: list[str] = []
        self.params: list[object] = []
        self.applied = applied or []

    def execute(self, statement: str, params: object = None) -> _EmptyResult:
        self.statements.append(statement)
        self.params.append(params)
        if statement.startswith("SELECT version,name,checksum FROM schema_migrations"):
            return _EmptyResult(self.applied)
        return _EmptyResult()

    def date_value(self, value: str) -> str:
        return value


class _FakePostgresDatabase:
    dialect = "postgresql"

    def __init__(self, executor: _RecordingExecutor) -> None:
        self.executor = executor

    @contextmanager
    def transaction(self) -> Any:
        yield self.executor


def _postgres_repository(
    tmp_path: Path,
    raw: bytes,
    applied: list[dict[str, Any]] | None = None,
) -> tuple[Path, PostgresRepositorySet, _RecordingExecutor]:
    path = tmp_path / "0001_bom.sql"
    path.write_bytes(raw)
    executor = _RecordingExecutor(applied)
    repository = PostgresRepositorySet(_FakePostgresDatabase(executor))  # type: ignore[arg-type]
    repository._migration_root = tmp_path
    return path, repository, executor


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (b"\xef\xbb\xbfCREATE TABLE sample (id INTEGER);\n", "CREATE TABLE sample (id INTEGER)"),
        (b"CREATE TABLE sample (id INTEGER);\n", "CREATE TABLE sample (id INTEGER)"),
    ],
    ids=["with-bom", "without-bom"],
)
def test_postgres_migrations_handle_bom_boundary_and_record_raw_checksum(
    tmp_path: Path, raw: bytes, expected: str
) -> None:
    path, repository, executor = _postgres_repository(tmp_path, raw)

    repository.migrate()

    assert expected in executor.statements
    assert not any(statement.startswith("\ufeff") for statement in executor.statements)
    insert_index = next(
        index
        for index, statement in enumerate(executor.statements)
        if statement.startswith("INSERT INTO schema_migrations")
    )
    params = executor.params[insert_index]
    assert isinstance(params, tuple)
    assert params[:3] == (1, path.name, hashlib.sha256(raw).hexdigest())


def test_postgres_migrations_keep_historical_raw_checksum_for_applied_bom_migration(
    tmp_path: Path,
) -> None:
    raw = b"\xef\xbb\xbfCREATE TABLE sample (id INTEGER);\n"
    path = tmp_path / "0001_bom.sql"
    applied = [
        {
            "version": 1,
            "name": path.name,
            "checksum": hashlib.sha256(raw).hexdigest(),
        }
    ]
    _, repository, executor = _postgres_repository(tmp_path, raw, applied)

    repository.migrate()

    assert not any("CREATE TABLE sample" in statement for statement in executor.statements)
    assert not any(
        statement.startswith("INSERT INTO schema_migrations") for statement in executor.statements
    )


def test_postgres_migrations_still_reject_tampered_historical_checksum(tmp_path: Path) -> None:
    raw = b"\xef\xbb\xbfCREATE TABLE sample (id INTEGER);\n"
    path = tmp_path / "0001_bom.sql"
    applied = [{"version": 1, "name": path.name, "checksum": "0" * 64}]
    _, repository, executor = _postgres_repository(tmp_path, raw, applied)

    with pytest.raises(RuntimeError, match=f"migration checksum mismatch: {path.name}"):
        repository.migrate()

    assert not any("CREATE TABLE sample" in statement for statement in executor.statements)


def test_sqlite_migrations_accept_bom_keep_raw_checksum_and_reapply_idempotently(
    tmp_path: Path,
) -> None:
    raw = b"\xef\xbb\xbfCREATE TABLE sample (id INTEGER);\n"
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    path = migrations / "0001_bom.sql"
    path.write_bytes(raw)
    repository = SqliteRepositorySet(SqliteDatabase(tmp_path / "app.sqlite3"))
    repository._migration_root = migrations

    repository.migrate()
    repository.migrate()

    with repository.database.transaction() as executor:
        rows = executor.execute(
            "SELECT version,name,checksum FROM schema_migrations ORDER BY version"
        ).fetchall()
    assert [(row["version"], row["name"], row["checksum"]) for row in rows] == [
        (1, path.name, hashlib.sha256(raw).hexdigest())
    ]
