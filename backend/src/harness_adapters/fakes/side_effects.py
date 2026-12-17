"""Independent SQLite ledger and adapter for deterministic side-effect tests."""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from harness_core.contracts.codec import digest_json
from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.reconciliation import (
    ReconciliationObservation,
    ReconciliationOutcome,
)
from harness_core.contracts.tools import (
    ToolErrorCategory,
    ToolInvocation,
    ToolResult,
    ToolStatus,
)


class SideEffectKeyConflict(ValueError):
    """A key was previously bound to a different scope or argument digest."""


@dataclass(frozen=True, slots=True)
class SideEffectEntry:
    result: dict[str, Any]
    replayed: bool


class SQLiteSideEffectLedger:
    """A separately persisted synthetic service ledger, independent of RunJournal."""

    def __init__(self, path: str | Path) -> None:
        self._path = str(path)
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """CREATE TABLE IF NOT EXISTS synthetic_effects (
                    idempotency_key TEXT PRIMARY KEY,
                    scope_digest TEXT NOT NULL,
                    arguments_digest TEXT NOT NULL,
                    result_json TEXT NOT NULL
                )"""
            )

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    @staticmethod
    def _scope_digest(invocation: ToolInvocation) -> str:
        return digest_json(
            {
                "capability_id": invocation.capability_id,
                "capability_version": invocation.capability_version,
                "action_id": invocation.action_id,
                "principal_id": invocation.trusted_principal_id,
                "tenant_id": invocation.trusted_tenant_id,
            }
        )

    def apply(self, invocation: ToolInvocation) -> SideEffectEntry:
        if not invocation.idempotency_key:
            raise SideEffectKeyConflict("side effect requires a stable idempotency key")
        scope_digest = self._scope_digest(invocation)
        result = {
            "effect_id": f"effect:{digest_json({'key': invocation.idempotency_key})}",
            "applied": True,
        }
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT scope_digest, arguments_digest, result_json FROM synthetic_effects "
                "WHERE idempotency_key = ?",
                (invocation.idempotency_key,),
            ).fetchone()
            if row is not None:
                if (
                    row["scope_digest"] != scope_digest
                    or row["arguments_digest"] != invocation.arguments_digest
                ):
                    raise SideEffectKeyConflict(
                        "idempotency key was reused with a different scope or arguments"
                    )
                return SideEffectEntry(result=json.loads(row["result_json"]), replayed=True)
            connection.execute(
                "INSERT INTO synthetic_effects VALUES (?, ?, ?, ?)",
                (
                    invocation.idempotency_key,
                    scope_digest,
                    invocation.arguments_digest,
                    json.dumps(result, sort_keys=True, separators=(",", ":")),
                ),
            )
            return SideEffectEntry(result=result, replayed=False)

    def query(self, invocation: ToolInvocation) -> ReconciliationObservation:
        if not invocation.idempotency_key:
            raise SideEffectKeyConflict("side effect requires a stable idempotency key")
        with closing(self._connect()) as connection, connection:
            row = connection.execute(
                "SELECT scope_digest, arguments_digest, result_json FROM synthetic_effects "
                "WHERE idempotency_key = ?",
                (invocation.idempotency_key,),
            ).fetchone()
        if row is None:
            return ReconciliationObservation(
                invocation_id=invocation.invocation_id,
                outcome=ReconciliationOutcome.CONFIRMED_NOT_APPLIED,
            )
        if (
            row["scope_digest"] != self._scope_digest(invocation)
            or row["arguments_digest"] != invocation.arguments_digest
        ):
            return ReconciliationObservation(
                invocation_id=invocation.invocation_id,
                outcome=ReconciliationOutcome.UNKNOWN,
            )
        return ReconciliationObservation(
            invocation_id=invocation.invocation_id,
            outcome=ReconciliationOutcome.CONFIRMED_SUCCEEDED,
            output=json.loads(row["result_json"]),
        )

    @property
    def effect_count(self) -> int:
        with closing(self._connect()) as connection, connection:
            return int(connection.execute("SELECT count(*) FROM synthetic_effects").fetchone()[0])


class SQLiteSideEffectTool:
    """Fake tool with deterministic failpoints used by subprocess crash tests."""

    def __init__(
        self,
        path: str | Path,
        *,
        lose_response: bool = False,
        block_at: str | None = None,
        marker: str | Path | None = None,
    ) -> None:
        self.ledger = SQLiteSideEffectLedger(path)
        self._lose_response = lose_response
        self._block_at = block_at
        self._marker = None if marker is None else Path(marker)

    def _block(self, point: str) -> None:
        if self._block_at != point:
            return
        if self._marker is None:
            raise ValueError("a marker path is required for a blocking failpoint")
        self._marker.parent.mkdir(parents=True, exist_ok=True)
        self._marker.write_text(point, encoding="utf-8")
        threading.Event().wait(60)

    async def invoke(
        self,
        invocation: ToolInvocation,
        context: ExecutionContext,
    ) -> ToolResult:
        del context
        self._block("before_effect")
        entry = self.ledger.apply(invocation)
        self._block("after_effect")
        if self._lose_response:
            return ToolResult(
                invocation_id=invocation.invocation_id,
                status=ToolStatus.UNKNOWN_OUTCOME,
                attempt=invocation.attempt,
                error_category=ToolErrorCategory.UNKNOWN_OUTCOME,
                error_code="synthetic_response_lost",
            )
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            attempt=invocation.attempt,
            output=entry.result,
        )

    async def query_outcome(
        self,
        invocation: ToolInvocation,
        context: ExecutionContext,
    ) -> ReconciliationObservation:
        del context
        return self.ledger.query(invocation)


__all__ = [
    "SQLiteSideEffectLedger",
    "SQLiteSideEffectTool",
    "SideEffectEntry",
    "SideEffectKeyConflict",
]
