"""Append-only personal business history.

The history deliberately lives outside the Harness Journal: it records business
facts about a user's library (rating changed 8 -> 10, progress 3 -> 4) that the
Interest Engine may consume incrementally later.  Writes happen in the same
transaction as the business update they describe, and are deduplicated by a
stable ``event_key`` so a retried request cannot produce a second event.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from otakuneko_services.context import check_context_access
from otakuneko_services.contracts import ServiceError, ServiceRequestContext, utc_now
from otakuneko_services.ports import RepositorySet

EVENT_TYPES = frozenset(
    {
        "library.added",
        "library.removed",
        "library.status_changed",
        "library.rating_changed",
        "library.tags_changed",
        "library.notes_changed",
        "library.custom_title_changed",
        "progress.updated",
        "library.imported",
    }
)
EVENT_SOURCES = frozenset({"local", "import", "merge", "agent", "sync"})
ENTITY_KINDS = frozenset({"library_item", "progress_record", "media"})


@dataclass(frozen=True, slots=True)
class BusinessEvent:
    sequence: int
    event_id: str
    tenant_id: str
    owner_id: str
    media_id: str | None
    entity_kind: str
    entity_id: str | None
    event_type: str
    old_value: Any
    new_value: Any
    occurred_at: str | None
    recorded_at: str
    source: str
    request_key: str | None
    operation_id: str | None
    source_reference: dict[str, Any] | None
    payload_version: int = 1


@dataclass(frozen=True, slots=True)
class BusinessEventPage:
    events: tuple[BusinessEvent, ...]
    next_sequence: int | None


def event_key(
    *,
    request_key: str | None = None,
    operation_id: str | None = None,
    event_type: str,
    entity_id: str | None,
) -> str:
    """Builds the stable idempotency key of one business operation event."""

    subject = request_key or operation_id
    if not subject:
        raise ValueError("business event requires request_key or operation_id")
    return f"{subject}:{event_type}:{entity_id or '-'}"


def _event(row: dict[str, Any]) -> BusinessEvent:
    return BusinessEvent(
        sequence=int(row["sequence"]),
        event_id=str(row["event_id"]),
        tenant_id=str(row["tenant_id"]),
        owner_id=str(row["owner_id"]),
        media_id=str(row["media_id"]) if row.get("media_id") is not None else None,
        entity_kind=str(row["entity_kind"]),
        entity_id=str(row["entity_id"]) if row.get("entity_id") is not None else None,
        event_type=str(row["event_type"]),
        old_value=row.get("old_value"),
        new_value=row.get("new_value"),
        occurred_at=row.get("occurred_at"),
        recorded_at=str(row["recorded_at"]),
        source=str(row["source"]),
        request_key=row.get("request_key"),
        operation_id=(str(row["operation_id"]) if row.get("operation_id") is not None else None),
        source_reference=row.get("source_reference"),
        payload_version=int(row.get("payload_version") or 1),
    )


def append_event(
    tx: Any,
    *,
    tenant_id: str,
    owner_id: str,
    event_type: str,
    source: str,
    media_id: str | None = None,
    entity_kind: str = "library_item",
    entity_id: str | None = None,
    old_value: Any = None,
    new_value: Any = None,
    occurred_at: str | None = None,
    request_key: str | None = None,
    operation_id: str | None = None,
    source_reference: dict[str, Any] | None = None,
    event_key_override: str | None = None,
) -> BusinessEvent | None:
    """Appends one business event inside an existing transaction.

    Returns the appended event, or ``None`` when the same ``event_key`` already
    exists (a retry of an operation that was already recorded).
    """

    if event_type not in EVENT_TYPES:
        raise ValueError(f"unknown business event type: {event_type}")
    if source not in EVENT_SOURCES:
        raise ValueError(f"unknown business event source: {source}")
    if entity_kind not in ENTITY_KINDS:
        raise ValueError(f"unknown business event entity kind: {entity_kind}")
    key = event_key_override or event_key(
        request_key=request_key,
        operation_id=operation_id,
        event_type=event_type,
        entity_id=entity_id,
    )
    sequence = tx.append_business_event(
        event_id=str(uuid4()),
        event_key=key,
        tenant_id=tenant_id,
        owner_id=owner_id,
        media_id=media_id,
        entity_kind=entity_kind,
        entity_id=entity_id,
        event_type=event_type,
        old_value=old_value,
        new_value=new_value,
        occurred_at=occurred_at,
        recorded_at=utc_now().isoformat(),
        source=source,
        request_key=request_key,
        operation_id=operation_id,
        source_reference=source_reference,
    )
    if sequence is None:
        return None
    row = tx.get_business_event_by_key(key)
    if row is None:  # pragma: no cover - insert and re-read happen in one transaction
        raise RuntimeError("business event was not readable after append")
    return _event(row)


class BusinessEventService:
    """Read-only, owner-scoped access to personal business history."""

    MAX_LIMIT = 200

    def __init__(self, repositories: RepositorySet) -> None:
        self.repositories = repositories

    async def list_events(
        self,
        context: ServiceRequestContext,
        *,
        after_sequence: int = 0,
        limit: int = 50,
        media_id: str | None = None,
        event_types: tuple[str, ...] | list[str] = (),
        recorded_from: str | None = None,
        recorded_to: str | None = None,
    ) -> BusinessEventPage:
        owner_id = context.authorization_subject_ref
        if not owner_id:
            raise ServiceError("permission_denied")
        if not 1 <= limit <= self.MAX_LIMIT or after_sequence < 0:
            raise ServiceError("invalid_query")
        event_type_tuple = tuple(event_types)
        if any(event_type not in EVENT_TYPES for event_type in event_type_tuple):
            raise ServiceError("invalid_query")
        with self.repositories.transaction() as tx:
            check_context_access(
                tx, context, tenant_id=context.tenant_id, owner_id=owner_id, scope="library.read"
            )
            rows = tx.list_business_events(
                context.tenant_id,
                owner_id,
                after_sequence=after_sequence,
                limit=limit,
                media_id=media_id,
                event_types=event_type_tuple,
                recorded_from=recorded_from,
                recorded_to=recorded_to,
            )
        events = tuple(_event(row) for row in rows)
        next_sequence = events[-1].sequence if len(events) == limit else None
        return BusinessEventPage(events=events, next_sequence=next_sequence)

    async def list_history(
        self,
        context: ServiceRequestContext,
        media_id: str,
        *,
        after_sequence: int = 0,
        limit: int = 50,
        event_types: tuple[str, ...] | list[str] = (),
    ) -> BusinessEventPage:
        return await self.list_events(
            context,
            after_sequence=after_sequence,
            limit=limit,
            media_id=media_id,
            event_types=event_types,
        )
