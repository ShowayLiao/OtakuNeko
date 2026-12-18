from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Any

from otakuneko_infrastructure.repository_sets import PostgresRepositorySet


class _EmptyResult:
    def fetchall(self) -> list[Any]:
        return []

    def fetchmany(self, size: int) -> list[Any]:
        return []


class _RecordingExecutor:
    def __init__(self) -> None:
        self.statements: list[str] = []

    def execute(self, statement: str, params: object = None) -> _EmptyResult:
        self.statements.append(statement)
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


def test_postgres_migrations_strip_utf8_bom_before_executing_sql(tmp_path: Path) -> None:
    path = tmp_path / "0001_bom.sql"
    path.write_bytes(b"\xef\xbb\xbfCREATE TABLE sample (id INTEGER);\n")
    executor = _RecordingExecutor()
    repository = PostgresRepositorySet(_FakePostgresDatabase(executor))  # type: ignore[arg-type]
    repository._migration_root = tmp_path

    repository.migrate()

    assert "CREATE TABLE sample (id INTEGER)" in executor.statements
    assert not any(statement.startswith("\ufeff") for statement in executor.statements)
