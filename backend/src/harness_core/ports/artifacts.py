"""ToolResult 原文 Artifact 的只读/写入 Port。

实现方负责持久化、按 Run/owner 隔离与生命周期清理；调用方负责授权判定。
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from harness_core.contracts.artifacts import (
    StoredToolResultArtifact,
    ToolResultArtifactDraft,
)


@runtime_checkable
class ToolResultArtifactPort(Protocol):
    """Durable store for original tool payloads that projections would lose."""

    async def store(self, draft: ToolResultArtifactDraft) -> StoredToolResultArtifact:
        """Persist one draft idempotently; raises ``ArtifactError`` on safe failure."""

    async def load(
        self,
        artifact_ref: str,
        *,
        tenant_id: str,
        principal_id: str,
        run_id: str | None = None,
    ) -> StoredToolResultArtifact | None:
        """Return the artifact only when it belongs to the given owner (and Run) scope.

        ``run_id`` is the authoritative ownership scope for a captured ToolResult: a content
        address alone never proves that another Run owns the same bytes. Callers that know the
        owning Run should always pass it; omitting it is only for owner-scoped diagnostics.
        """

    async def purge_run(self, run_id: str) -> int:
        """Delete every artifact owned by one Run; returns the deleted row count."""

    async def purge_session(
        self,
        *,
        tenant_id: str,
        principal_id: str,
        session_id: str,
    ) -> int:
        """Delete artifacts of every Run owned by one Session."""

    async def prune_orphans(self, *, older_than_seconds: float = 86_400.0) -> int:
        """Delete artifacts whose Run never became durable (crash between capture and commit)."""


__all__ = ["ToolResultArtifactPort"]
