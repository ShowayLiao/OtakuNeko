"""Run-scoped tool catalog binding and drift detection.

The Host composes one immutable catalog snapshot per process. This module makes
that snapshot *stable per Run*: the first tool call of a Run records the snapshot
id, later calls must present the same id, and a Host restarted with a different
composition fails the affected call closed instead of silently dispatching to a
different executor.

Only identity data is persisted (run id, snapshot id, fingerprint digests). No
executor instance, credential, or provider payload is stored.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.reconciliation import ReconciliationObservation, ReconciliationOutcome
from harness_core.contracts.tools import (
    ToolErrorCategory,
    ToolInvocation,
    ToolResult,
    ToolStatus,
)
from harness_core.ports.tools import ToolExecutionPort, ToolReconciliationPort

from .tool_composition import ToolCatalogSnapshot

_CATALOG_RUNS_SCHEMA = """
CREATE TABLE IF NOT EXISTS tool_catalog_runs (
    run_id TEXT PRIMARY KEY,
    snapshot_id TEXT NOT NULL,
    recorded_at TEXT NOT NULL
)
"""


class ToolCatalogDriftError(RuntimeError):
    """The Run was bound to a different tool catalog snapshot."""


@dataclass(frozen=True, slots=True)
class CatalogDrift:
    """Definition-level drift between a stored checkpoint and the live catalog."""

    missing: tuple[str, ...]
    changed: tuple[str, ...]
    added: tuple[str, ...]

    @property
    def blocking(self) -> tuple[str, ...]:
        """Keys whose stored definition can no longer be reproduced."""

        return self.missing + self.changed


class RunCatalogStore:
    """Persists the tool catalog snapshot id each Run was admitted with."""

    def __init__(self, path: Path) -> None:
        self._path = Path(path)

    @property
    def path(self) -> Path:
        return self._path

    def open(self) -> None:
        connection = sqlite3.connect(self._path)
        try:
            connection.execute(_CATALOG_RUNS_SCHEMA)
            connection.commit()
        finally:
            connection.close()

    def snapshot_for(self, run_id: str) -> str | None:
        connection = sqlite3.connect(self._path)
        try:
            row = connection.execute(
                "SELECT snapshot_id FROM tool_catalog_runs WHERE run_id = ?",
                (run_id,),
            ).fetchone()
        finally:
            connection.close()
        return None if row is None else str(row[0])

    def bind(self, run_id: str, snapshot_id: str) -> None:
        """Record the snapshot for a Run, or fail when it already differs."""

        connection = sqlite3.connect(self._path)
        try:
            connection.execute(_CATALOG_RUNS_SCHEMA)
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT snapshot_id FROM tool_catalog_runs WHERE run_id = ?",
                (run_id,),
            ).fetchone()
            if row is None:
                connection.execute(
                    "INSERT INTO tool_catalog_runs (run_id, snapshot_id, recorded_at) "
                    "VALUES (?, ?, ?)",
                    (run_id, snapshot_id, datetime.now(UTC).isoformat()),
                )
            elif str(row[0]) != snapshot_id:
                connection.rollback()
                raise ToolCatalogDriftError(
                    f"run {run_id!r} was bound to tool catalog {row[0]!r}, "
                    f"current composition is {snapshot_id!r}"
                )
            connection.commit()
        finally:
            connection.close()

    def delete_runs(self, run_ids: tuple[str, ...] | list[str]) -> int:
        if not run_ids:
            return 0
        placeholders = ", ".join("?" for _ in run_ids)
        connection = sqlite3.connect(self._path)
        try:
            connection.execute(_CATALOG_RUNS_SCHEMA)
            deleted = connection.execute(
                f"DELETE FROM tool_catalog_runs WHERE run_id IN ({placeholders})",
                tuple(run_ids),
            ).rowcount
            connection.commit()
            return int(deleted)
        finally:
            connection.close()


def verify_catalog_against_hashes(
    catalog: ToolCatalogSnapshot,
    capability_hashes: dict[str, str],
) -> CatalogDrift:
    """Compare a stored checkpoint fingerprint map with the live catalog."""

    live = catalog.fingerprints
    missing = tuple(sorted(key for key in capability_hashes if key not in live))
    changed = tuple(
        sorted(
            key for key, digest in capability_hashes.items() if key in live and live[key] != digest
        )
    )
    added = tuple(sorted(key for key in live if key not in capability_hashes))
    return CatalogDrift(missing=missing, changed=changed, added=added)


class CatalogBoundToolExecutor(ToolExecutionPort):
    """Fails calls closed when a Run's tool catalog has drifted.

    Wraps the composed Host router so the check happens after Runtime
    authorization and immediately before external dispatch.
    """

    def __init__(
        self,
        inner: ToolExecutionPort,
        catalog: ToolCatalogSnapshot,
        store: RunCatalogStore,
        *,
        reconciler: ToolReconciliationPort | None = None,
    ) -> None:
        self._inner = inner
        self._catalog = catalog
        self._store = store
        self._reconciler = reconciler

    @property
    def catalog(self) -> ToolCatalogSnapshot:
        return self._catalog

    async def invoke(self, invocation: ToolInvocation, context: ExecutionContext) -> ToolResult:
        try:
            self._store.bind(context.run_id, self._catalog.snapshot_id)
        except ToolCatalogDriftError:
            return ToolResult(
                invocation_id=invocation.invocation_id,
                status=ToolStatus.REJECTED,
                attempt=invocation.attempt,
                error_category=ToolErrorCategory.PROVIDER_ERROR,
                error_code="tool_catalog_drift",
            )
        return await self._inner.invoke(invocation, context)

    async def query_outcome(
        self,
        invocation: ToolInvocation,
        context: ExecutionContext,
    ) -> ReconciliationObservation:
        unknown = ReconciliationObservation(
            invocation_id=invocation.invocation_id,
            outcome=ReconciliationOutcome.UNKNOWN,
        )
        try:
            self._store.bind(context.run_id, self._catalog.snapshot_id)
        except ToolCatalogDriftError:
            return unknown
        if self._reconciler is None:
            return unknown
        return await self._reconciler.query_outcome(invocation, context)
