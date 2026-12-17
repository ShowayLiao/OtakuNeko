"""Assist store: opening the database owns its data directory."""

from __future__ import annotations

from otakuneko_backend.assist_store import AssistStore


def test_assist_store_creates_missing_parent_directories(tmp_path) -> None:
    path = tmp_path / "nested" / "browser-agent" / "agent-assist.sqlite3"

    store = AssistStore(path)
    try:
        assert path.exists()
        assert store.path == path
    finally:
        store.close()
