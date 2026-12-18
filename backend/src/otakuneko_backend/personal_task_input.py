"""Task input readers for Personal analysis evidence outside the session store.

A background analysis Run may only see the task's frozen evidence. Session
evidence is resolved by ``SessionPersonalTranscriptClient``; account-snapshot
evidence belongs to an external connection, so it must be resolved from the
latest complete snapshot of the subject's active binding. This module adapts
that stored snapshot content into the same read boundary the analysis task
expects, without copying snapshot data into Personal evidence.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Protocol

from harness_adapters.personal_task_query import PersonalTaskTranscriptReader
from otakuneko_infrastructure.account_sync_repository import AccountSyncStore
from otakuneko_personal.account_snapshot_evidence import (
    ACCOUNT_SNAPSHOT_OWNER_SERVICE,
    account_snapshot_scope,
)
from otakuneko_personal.contracts import SourceRef, TrustedPersonalContext

_TEXT_LIMIT = 4_000


@dataclass(frozen=True, slots=True)
class AccountSnapshotItemText:
    """One snapshot item's current digest and untrusted display text."""

    binding_id: str
    digest: str
    text: str


class AccountSnapshotTextReader(Protocol):
    def read_item_text(
        self,
        tenant_id: str,
        owner_id: str,
        provider: str,
        entity_type: str,
        external_id: str,
    ) -> AccountSnapshotItemText | None: ...


class AccountSnapshotContentReader:
    """Read one item from the active binding's latest complete snapshot."""

    def __init__(self, store: AccountSyncStore) -> None:
        self._store = store

    def read_item_text(
        self,
        tenant_id: str,
        owner_id: str,
        provider: str,
        entity_type: str,
        external_id: str,
    ) -> AccountSnapshotItemText | None:
        with self._store.transaction() as tx:
            binding = tx.get_active_binding(tenant_id, owner_id, provider)
            if binding is None:
                return None
            binding_id = str(binding["binding_id"])
            snapshot = tx.latest_complete_snapshot(binding_id)
            if snapshot is None:
                return None
            rows = tx.list_remote_snapshot_items(str(snapshot["snapshot_id"]))
        for row in rows:
            if str(row.get("entity_type")) != entity_type:
                continue
            if str(row.get("external_id")) != external_id:
                continue
            return AccountSnapshotItemText(
                binding_id=binding_id,
                digest=str(row.get("remote_item_digest") or ""),
                text=_item_text(row),
            )
        return None


@dataclass(frozen=True, slots=True)
class _SnapshotSource:
    provider: str
    entity_type: str
    binding_id: str
    external_id: str


@dataclass(frozen=True, slots=True)
class _SourceHit:
    role: str
    text: str


def _item_text(row: dict[str, object]) -> str:
    entity_type = str(row.get("entity_type") or "")
    external_id = str(row.get("external_id") or "")
    parts = [f"{entity_type}:{external_id}"]
    title = row.get("remote_title")
    if title:
        parts.append(str(title))
    media_type = row.get("remote_media_type")
    if media_type:
        parts.append(str(media_type))
    fields = row.get("remote_fields_json")
    if fields:
        parts.append(fields if isinstance(fields, str) else json.dumps(fields, ensure_ascii=False))
    if len(parts) == 1:
        digest = row.get("remote_item_digest")
        if digest:
            parts.append(str(digest))
    return " | ".join(parts)[:_TEXT_LIMIT]


def _parse_source(context: TrustedPersonalContext, source: SourceRef) -> _SnapshotSource | None:
    if source.owner_service != ACCOUNT_SNAPSHOT_OWNER_SERVICE:
        return None
    provider, separator, entity_type = source.source_kind.partition(".account.")
    if not separator or not provider or not entity_type:
        return None
    binding_id, separator, external_id = source.source_id.partition(":")
    if not separator or not binding_id or not external_id:
        return None
    if account_snapshot_scope(provider) not in context.scopes:
        return None
    return _SnapshotSource(
        provider=provider,
        entity_type=entity_type,
        binding_id=binding_id,
        external_id=external_id,
    )


class AccountSnapshotTaskReader:
    """Resolve account-snapshot evidence for a background analysis task."""

    def __init__(self, reader: AccountSnapshotTextReader) -> None:
        self._reader = reader

    async def current_source_version(
        self, context: TrustedPersonalContext, source: SourceRef
    ) -> str | None:
        parsed = _parse_source(context, source)
        if parsed is None:
            return None
        item = self._read(context, parsed)
        return None if item is None else item.digest

    async def read_authorized_source(
        self,
        context: TrustedPersonalContext,
        source: SourceRef,
        span_ref: str,
    ) -> _SourceHit | None:
        parsed = _parse_source(context, source)
        if parsed is None or not span_ref.strip():
            return None
        item = self._read(context, parsed)
        if (
            item is None
            or item.binding_id != parsed.binding_id
            or item.digest != source.source_version
        ):
            return None
        return _SourceHit(role="user", text=item.text)

    def _read(
        self, context: TrustedPersonalContext, parsed: _SnapshotSource
    ) -> AccountSnapshotItemText | None:
        return self._reader.read_item_text(
            context.tenant_id,
            context.subject_ref,
            parsed.provider,
            parsed.entity_type,
            parsed.external_id,
        )


__all__ = [
    "AccountSnapshotContentReader",
    "AccountSnapshotItemText",
    "AccountSnapshotTaskReader",
    "AccountSnapshotTextReader",
    "PersonalTaskTranscriptReader",
]
