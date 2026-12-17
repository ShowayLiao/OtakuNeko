"""Map an authorized external account snapshot into inert learning candidates.

The Personal domain never calls a provider and never reads credentials. A host
adapter supplies the already-fetched rows that belong to the subject's current
active account connection; this module re-validates that boundary, re-checks that
the connection is still active, and exposes snapshot item digests as source and
evidence candidates. Snapshot content stays as data: it can support a later
analysis proposal but cannot grant permissions or act as an instruction.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal, Protocol

ACCOUNT_SNAPSHOT_OWNER_SERVICE = "account_sync"
BANGUMI_PROVIDER = "bangumi"
DEFAULT_SNAPSHOT_ITEM_LIMIT = 50
MAX_SNAPSHOT_ITEM_LIMIT = 200

SnapshotCollectionStatus = Literal["evidence_available", "external_unavailable"]


def account_snapshot_scope(provider: str = BANGUMI_PROVIDER) -> str:
    """Return the learning read scope for one external account provider."""

    if not provider.strip():
        raise ValueError("provider must not be empty")
    return f"personal.source.{provider.strip()}.account.read"


@dataclass(frozen=True, slots=True)
class ActiveAccountConnection:
    """The subject's currently authorized connection for one provider."""

    binding_id: str
    provider: str
    external_account_id: str

    def __post_init__(self) -> None:
        for field in ("binding_id", "provider", "external_account_id"):
            if not getattr(self, field).strip():
                raise ValueError(f"{field} must not be empty")


@dataclass(frozen=True, slots=True)
class CompleteAccountSnapshot:
    """A complete, already persisted remote snapshot owned by a binding."""

    snapshot_id: str
    binding_id: str
    provider: str
    content_digest: str
    observed_at: str

    def __post_init__(self) -> None:
        for field in ("snapshot_id", "binding_id", "provider", "content_digest"):
            if not getattr(self, field).strip():
                raise ValueError(f"{field} must not be empty")
        _require_utc(self.observed_at, "observed_at")


@dataclass(frozen=True, slots=True)
class AccountSnapshotItem:
    """One remote item inside a complete snapshot; values are untrusted data."""

    snapshot_item_id: str
    entity_type: str
    external_id: str
    remote_item_digest: str
    observed_at: str

    def __post_init__(self) -> None:
        for field in (
            "snapshot_item_id",
            "entity_type",
            "external_id",
            "remote_item_digest",
        ):
            if not getattr(self, field).strip():
                raise ValueError(f"{field} must not be empty")
        _require_utc(self.observed_at, "observed_at")


class AccountSnapshotReader(Protocol):
    """Host-side read boundary over persisted account snapshots."""

    def active_connection(
        self, tenant_id: str, owner_id: str, provider: str
    ) -> ActiveAccountConnection | None: ...

    def latest_complete_snapshot(
        self, connection: ActiveAccountConnection
    ) -> CompleteAccountSnapshot | None: ...

    def snapshot_items(
        self, snapshot: CompleteAccountSnapshot
    ) -> tuple[AccountSnapshotItem, ...]: ...


@dataclass(frozen=True, slots=True)
class SnapshotEvidenceCandidate:
    """A bounded source/evidence candidate derived from one snapshot item."""

    source_kind: str
    source_id: str
    source_version: str
    source_span_ref: str
    excerpt_or_digest: str
    observed_at: str


@dataclass(frozen=True, slots=True)
class SnapshotCollection:
    status: SnapshotCollectionStatus
    connection: ActiveAccountConnection | None
    candidates: tuple[SnapshotEvidenceCandidate, ...]


class AccountSnapshotEvidenceClient:
    """Collect bounded evidence candidates for the subject's current connection."""

    def __init__(self, reader: AccountSnapshotReader, *, provider: str = BANGUMI_PROVIDER) -> None:
        self._reader = reader
        self._provider = provider.strip()
        self._scope = account_snapshot_scope(self._provider)

    @property
    def provider(self) -> str:
        return self._provider

    @property
    def scope(self) -> str:
        return self._scope

    def active_connection(self, tenant_id: str, owner_id: str) -> ActiveAccountConnection | None:
        connection = self._reader.active_connection(tenant_id, owner_id, self._provider)
        if connection is not None and connection.provider != self._provider:
            raise ValueError("account connection provider does not match the client")
        return connection

    def collect(
        self, tenant_id: str, owner_id: str, *, limit: int = DEFAULT_SNAPSHOT_ITEM_LIMIT
    ) -> SnapshotCollection:
        if not 1 <= limit <= MAX_SNAPSHOT_ITEM_LIMIT:
            raise ValueError(
                f"an account snapshot read requires 1..{MAX_SNAPSHOT_ITEM_LIMIT} items"
            )
        connection = self.active_connection(tenant_id, owner_id)
        if connection is None:
            return SnapshotCollection("external_unavailable", None, ())
        snapshot = self._reader.latest_complete_snapshot(connection)
        if snapshot is None or snapshot.binding_id != connection.binding_id:
            return SnapshotCollection("external_unavailable", connection, ())
        items = self._reader.snapshot_items(snapshot)[:limit]
        candidates = tuple(
            SnapshotEvidenceCandidate(
                source_kind=f"{self._provider}.account.{item.entity_type}",
                source_id=f"{connection.binding_id}:{item.external_id}",
                source_version=item.remote_item_digest,
                source_span_ref=f"{item.entity_type}:{item.external_id}",
                excerpt_or_digest=item.remote_item_digest,
                observed_at=item.observed_at,
            )
            for item in items
        )
        return SnapshotCollection("evidence_available", connection, candidates)


def _require_utc(value: str, field: str) -> None:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError(f"{field} must be an ISO-8601 timestamp") from error
    if parsed.tzinfo is None or parsed.utcoffset() != UTC.utcoffset(parsed):
        raise ValueError(f"{field} must be UTC")


__all__ = [
    "ACCOUNT_SNAPSHOT_OWNER_SERVICE",
    "BANGUMI_PROVIDER",
    "ActiveAccountConnection",
    "AccountSnapshotEvidenceClient",
    "AccountSnapshotItem",
    "AccountSnapshotReader",
    "CompleteAccountSnapshot",
    "DEFAULT_SNAPSHOT_ITEM_LIMIT",
    "MAX_SNAPSHOT_ITEM_LIMIT",
    "SnapshotCollection",
    "SnapshotEvidenceCandidate",
    "account_snapshot_scope",
]
