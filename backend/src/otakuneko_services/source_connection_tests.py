"""Persisted source connection-test records (``source_connection_tests``).

Only terminal outcomes are stored; ``untested``/``testing`` are derived on read.
The records are per owner and source so a public anonymous probe and an account
credential test never overwrite each other.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

CONNECTION_TEST_UNTESTED = "untested"
CONNECTION_TEST_TESTING = "testing"
CONNECTION_TEST_SUCCESS = "success"
CONNECTION_TEST_FAILED = "failed"


@dataclass(frozen=True, slots=True)
class SourceConnectionTest:
    source_id: str
    state: str = CONNECTION_TEST_UNTESTED
    error_code: str | None = None
    message: str | None = None
    checked_at: str | None = None

    @property
    def ok(self) -> bool | None:
        if self.state == CONNECTION_TEST_SUCCESS:
            return True
        if self.state == CONNECTION_TEST_FAILED:
            return False
        return None

    def last_test_view(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "ok": self.ok,
            "error_code": self.error_code,
            "message": self.message,
            "checked_at": self.checked_at,
        }

    def action_view(self) -> dict[str, Any]:
        return self.last_test_view()


def untested(source_id: str) -> SourceConnectionTest:
    return SourceConnectionTest(source_id=source_id)


class SourceConnectionTestStore(Protocol):
    """Read/write the persisted connection-test record of one owner."""

    def list_for_owner(self, tenant_id: str, owner_id: str) -> tuple[SourceConnectionTest, ...]: ...

    def get(self, tenant_id: str, owner_id: str, source_id: str) -> SourceConnectionTest | None: ...

    def record(
        self, tenant_id: str, owner_id: str, test: SourceConnectionTest
    ) -> SourceConnectionTest: ...


__all__ = [
    "CONNECTION_TEST_FAILED",
    "CONNECTION_TEST_SUCCESS",
    "CONNECTION_TEST_TESTING",
    "CONNECTION_TEST_UNTESTED",
    "SourceConnectionTest",
    "SourceConnectionTestStore",
    "untested",
]
