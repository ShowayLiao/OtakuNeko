from __future__ import annotations

from uuid import uuid4

import pytest

from otakuneko_services.ports import RepositorySet


def _exercise_repository_contract(name: str, repositories: RepositorySet) -> None:
    repositories.migrate()
    user_id = str(uuid4())
    media_id = str(uuid4())
    tenant_id = f"tenant-{uuid4()}"
    library_item_id = str(uuid4())
    with repositories.transaction() as tx:
        tx.create_user(user_id, tenant_id, "Contract User", "2026-10-30T00:00:00+00:00")
        tx.create_local_media(
            media_id,
            tenant_id,
            user_id,
            "Manga volume",
            "manga",
            "edition",
            "2026-10-30T00:00:00+00:00",
        )
        tx.create_library_item(
            library_item_id,
            tenant_id,
            user_id,
            media_id,
            "planned",
            None,
            None,
            "local",
            "2026-10-30T00:00:00+00:00",
        )
        assert tx.get_library_item(tenant_id, user_id, media_id) is not None

    rollback_media_id = str(uuid4())
    rollback_item_id = str(uuid4())
    with pytest.raises(RuntimeError), repositories.transaction() as tx:
        tx.create_local_media(
            rollback_media_id,
            tenant_id,
            user_id,
            "Rolled Back Media",
            "book",
            "work",
            "2026-10-30T00:00:00+00:00",
        )
        tx.create_library_item(
            rollback_item_id,
            tenant_id,
            user_id,
            rollback_media_id,
            "planned",
            None,
            None,
            "local",
            "2026-10-30T00:00:00+00:00",
        )
        raise RuntimeError("rollback contract")
    with repositories.transaction() as tx:
        assert tx.get_local_media(tenant_id, user_id, rollback_media_id) is None
        assert tx.get_library_item_by_id(tenant_id, user_id, rollback_item_id) is None


def test_sqlite_repository_contract(sqlite_repositories):
    _exercise_repository_contract("sqlite", sqlite_repositories)


def test_postgresql_repository_contract(postgres_repository_set):
    _exercise_repository_contract("postgresql", postgres_repository_set)
