"""Persistence adapter for ``source_connection_tests`` records."""

from __future__ import annotations

from typing import Any

from otakuneko_infrastructure.repositories import BusinessRepositories
from otakuneko_services.source_connection_tests import SourceConnectionTest

_COLUMNS = ("tenant_id", "owner_id", "source_id", "state", "error_code", "message", "checked_at")
_SELECT = f"SELECT {', '.join(_COLUMNS)} FROM source_connection_tests"


def _timestamp_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return str(value.isoformat())


class SourceConnectionTestRepository(BusinessRepositories):
    """Transaction-scoped access to persisted source connection tests."""

    def list_for_owner(self, tenant_id: str, owner_id: str) -> tuple[SourceConnectionTest, ...]:
        rows = self.execute(
            f"{_SELECT} WHERE tenant_id=? AND owner_id=? ORDER BY source_id",
            (tenant_id, self._id(owner_id)),
        ).fetchall()
        return tuple(self._test(dict(row)) for row in rows)

    def get(self, tenant_id: str, owner_id: str, source_id: str) -> SourceConnectionTest | None:
        row = self.execute(
            f"{_SELECT} WHERE tenant_id=? AND owner_id=? AND source_id=?",
            (tenant_id, self._id(owner_id), source_id),
        ).fetchone()
        return self._test(dict(row)) if row is not None else None

    def record(
        self, tenant_id: str, owner_id: str, test: SourceConnectionTest
    ) -> SourceConnectionTest:
        self.execute(
            "INSERT INTO source_connection_tests(tenant_id,owner_id,source_id,state,"
            "error_code,message,checked_at) VALUES(?,?,?,?,?,?,?) "
            "ON CONFLICT(tenant_id,owner_id,source_id) DO UPDATE SET "
            "state=excluded.state, error_code=excluded.error_code, "
            "message=excluded.message, checked_at=excluded.checked_at",
            (
                tenant_id,
                self._id(owner_id),
                test.source_id,
                test.state,
                test.error_code,
                test.message,
                self._date(test.checked_at or ""),
            ),
        )
        persisted = self.get(tenant_id, owner_id, test.source_id)
        if persisted is None:  # pragma: no cover - defensive
            raise RuntimeError("connection test was not persisted")
        return persisted

    def _test(self, row: dict[str, Any]) -> SourceConnectionTest:
        return SourceConnectionTest(
            source_id=str(row["source_id"]),
            state=str(row["state"]),
            error_code=row.get("error_code"),
            message=row.get("message"),
            checked_at=_timestamp_text(row.get("checked_at")),
        )


class RepositorySourceConnectionTestStore:
    """Transaction-per-call adapter implementing ``SourceConnectionTestStore``."""

    def __init__(self, repositories: Any) -> None:
        self._repositories = repositories

    def list_for_owner(self, tenant_id: str, owner_id: str) -> tuple[SourceConnectionTest, ...]:
        with self._repositories.transaction() as transaction:
            return SourceConnectionTestRepository(transaction.executor).list_for_owner(
                tenant_id, owner_id
            )

    def get(self, tenant_id: str, owner_id: str, source_id: str) -> SourceConnectionTest | None:
        with self._repositories.transaction() as transaction:
            return SourceConnectionTestRepository(transaction.executor).get(
                tenant_id, owner_id, source_id
            )

    def record(
        self, tenant_id: str, owner_id: str, test: SourceConnectionTest
    ) -> SourceConnectionTest:
        with self._repositories.transaction() as transaction:
            return SourceConnectionTestRepository(transaction.executor).record(
                tenant_id, owner_id, test
            )


__all__ = ["RepositorySourceConnectionTestStore", "SourceConnectionTestRepository"]
