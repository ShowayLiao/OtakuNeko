"""Journal SQLite schema migration regression tests."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from harness_adapters.state import schema as schema_module
from harness_adapters.state.schema import SCHEMA_VERSION
from harness_adapters.state.sqlite import SQLiteRunJournal


def test_schema_v17_journal_migrates_to_current_version(tmp_path: Path) -> None:
    """v17 Journal 必须能继续升级，而不是在版本门禁处被拒绝。"""

    path = tmp_path / "v17-journal.sqlite3"
    connection = sqlite3.connect(str(path))
    try:
        for version in range(1, 18):
            for statement in getattr(schema_module, f"SCHEMA_V{version}"):
                connection.execute(statement)
        connection.execute("PRAGMA user_version = 17")
        connection.commit()
    finally:
        connection.close()

    with SQLiteRunJournal(path) as journal:
        assert (
            int(journal._connection.execute("PRAGMA user_version").fetchone()[0]) == SCHEMA_VERSION
        )
        tables = {
            str(row[0])
            for row in journal._connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert "pause_command_receipts" in tables
