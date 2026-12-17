from __future__ import annotations

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from uuid import UUID, uuid4

import pytest

from otakuneko_infrastructure.database import SqlExecutor
from otakuneko_infrastructure.repositories import BusinessRepositories
from otakuneko_services.contracts import ServiceError
from otakuneko_services.identity import IdentityService
from otakuneko_services.users import UserService


def test_identity_lock_uses_postgresql_row_lock() -> None:
    class Cursor:
        def fetchone(self):
            return None

    class Connection:
        def __init__(self) -> None:
            self.calls: list[tuple[str, tuple[object, ...]]] = []

        def execute(self, sql: str, parameters: tuple[object, ...]):
            self.calls.append((sql, parameters))
            return Cursor()

    connection = Connection()
    repositories = BusinessRepositories(SqlExecutor(connection, "postgresql"))
    user_id = str(uuid4())

    repositories.lock_user_for_update(user_id)

    assert connection.calls == [
        ("SELECT user_id FROM users WHERE user_id=%s FOR UPDATE", (UUID(user_id),))
    ]


def test_identity_unlink_waits_for_per_user_lock_before_counting(
    owner_and_context,
    sqlite_repositories,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, owner, _, context = owner_and_context
    first_identity = str(uuid4())
    second_identity = str(uuid4())
    with sqlite_repositories.transaction() as tx:
        tx.create_external_identity(
            first_identity,
            owner.user_id,
            "https://id.example",
            "subject-first",
            "2026-10-30T00:00:00+00:00",
        )
        tx.create_external_identity(
            second_identity,
            owner.user_id,
            "https://id.example",
            "subject-second",
            "2026-10-30T00:00:00+00:00",
        )

    original_transaction = sqlite_repositories.transaction
    count_started = threading.Event()
    unlink_started = threading.Event()

    @contextmanager
    def tracked_transaction():
        with original_transaction() as tx:
            original_count = tx.count_user_identities

            def count_user_identities(user_id: str) -> int:
                count_started.set()
                return original_count(user_id)

            tx.count_user_identities = count_user_identities
            yield tx

    monkeypatch.setattr(sqlite_repositories, "transaction", tracked_transaction)
    identity = IdentityService(sqlite_repositories)

    def unlink() -> None:
        unlink_started.set()
        identity.unlink_external_identity(context, first_identity)

    pool = ThreadPoolExecutor(max_workers=1)
    try:
        with original_transaction() as lock_tx:
            lock_tx.execute(
                "UPDATE users SET user_id=user_id WHERE user_id=?",
                (owner.user_id,),
            )
            future = pool.submit(unlink)
            assert unlink_started.wait(timeout=2)
            assert not count_started.wait(timeout=0.2)

        future.result(timeout=5)
    finally:
        pool.shutdown(wait=True)

    with original_transaction() as tx:
        assert tx.count_user_identities(owner.user_id) == 1


def test_profile_update_reports_revision_conflict_when_compare_and_swap_loses(
    owner_and_context,
    sqlite_repositories,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, _, _, context = owner_and_context
    save_user_profile = BusinessRepositories.save_user_profile

    def competing_update(
        tx: BusinessRepositories,
        tenant_id: str,
        owner_id: str,
        display_name: str,
        locale: str | None,
        timezone: str | None,
        expected_revision: int,
        now: str,
    ) -> int:
        updated = save_user_profile(
            tx,
            tenant_id,
            owner_id,
            "Concurrent winner",
            "en-US",
            "UTC",
            expected_revision,
            now,
        )
        assert updated == 1
        return 0

    monkeypatch.setattr(BusinessRepositories, "save_user_profile", competing_update)

    with pytest.raises(ServiceError, match="revision_mismatch"):
        asyncio.run(
            UserService(sqlite_repositories).update_profile(
                context,
                display_name="Losing update",
                locale="zh-CN",
                timezone="Asia/Shanghai",
                expected_revision=0,
                request_key="profile-race",
            )
        )
