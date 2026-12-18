"""Expose business events as personal evidence candidates.

The business side (library / progress history) records immutable domain events in
``personal_business_events``.  This module adapts those rows into the *evidence
input shape* used by the Personal learning pipeline.  It is deliberately pure
data plumbing:

* it performs no database access, no network calls and no model calls;
* the caller supplies tenant and owner identifiers from a trusted context;
  evidence text is never allowed to grant identity or privilege;
* every event maps to one deterministic evidence candidate identified by
  ``business_event:<event_id>`` so re-reading a batch never creates duplicates;
* event values (library notes, tags, titles) are untrusted user data.  They are
  serialized as data only and must never be interpreted as instructions.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

BUSINESS_EVENT_SOURCE_SYSTEM = "otakuneko"
BUSINESS_EVENT_SOURCE_KIND = "business_event"
DEFAULT_EVENT_LIMIT = 50
MAX_EVENT_LIMIT = 200


def business_event_idempotency_key(event_id: str) -> str:
    """Stable evidence identity for a business event."""
    return f"{BUSINESS_EVENT_SOURCE_KIND}:{event_id}"


@dataclass(frozen=True, slots=True)
class BusinessEventRecord:
    """Normalized view of one ``personal_business_events`` row."""

    sequence: int
    event_id: str
    tenant_id: str
    owner_id: str
    media_id: str | None
    entity_kind: str
    entity_id: str | None
    event_type: str
    old_value: Any = None
    new_value: Any = None
    occurred_at: str | None = None
    recorded_at: str = ""
    source: str = ""
    request_key: str | None = None
    operation_id: str | None = None
    source_reference: dict[str, Any] | None = None

    @classmethod
    def from_row(
        cls,
        row: Mapping[str, Any],
        *,
        tenant_id: str,
        owner_id: str,
    ) -> BusinessEventRecord | None:
        """Normalize a mapping row; returns ``None`` when the row is unusable.

        Malformed optional fields (``media_id``, JSON values, timestamps) are
        coerced defensively instead of raising.  Rows whose tenant/owner do not
        match the trusted caller are rejected so a reader cannot leak another
        owner's business history into this subject's evidence.
        """
        sequence = _coerce_sequence(row.get("sequence", row.get("event_sequence")))
        if sequence is None:
            return None
        event_id = _coerce_text(row.get("event_id"))
        if not event_id:
            return None
        row_tenant = _coerce_text(row.get("tenant_id"))
        if row_tenant and row_tenant != tenant_id:
            return None
        row_owner = _coerce_text(row.get("owner_id"))
        if row_owner and row_owner != owner_id:
            return None
        return cls(
            sequence=sequence,
            event_id=event_id,
            tenant_id=tenant_id,
            owner_id=owner_id,
            media_id=_coerce_identifier(row.get("media_id")),
            entity_kind=_coerce_text(row.get("entity_kind")) or "unknown",
            entity_id=_coerce_identifier(row.get("entity_id")),
            event_type=_coerce_text(row.get("event_type")) or "unknown",
            old_value=row.get("old_value"),
            new_value=row.get("new_value"),
            occurred_at=_coerce_text(row.get("occurred_at")) or None,
            recorded_at=_coerce_text(row.get("recorded_at")),
            source=_coerce_text(row.get("source")),
            request_key=_coerce_text(row.get("request_key")) or None,
            operation_id=_coerce_text(row.get("operation_id")) or None,
            source_reference=_coerce_mapping(row.get("source_reference")),
        )


@dataclass(frozen=True, slots=True)
class BusinessEventBatch:
    """Evidence candidates read after a sequence cursor plus the next cursor."""

    events: tuple[dict[str, Any], ...]
    next_sequence: int


class BusinessEventReader(Protocol):
    """Read business events for one owner, bounded by a sequence cursor."""

    def list_business_events(
        self,
        tenant_id: str,
        owner_id: str,
        *,
        after_sequence: int,
        limit: int,
    ) -> tuple[Sequence[Mapping[str, Any]], int | None]: ...


class BusinessEventSourceClient:
    """Map business event rows to deterministic evidence candidates.

    ``reader`` is either an object exposing ``list_business_events`` or the
    callable itself.  It must return ``(rows, next_sequence)`` where rows are
    mappings ordered or orderable by their integer ``sequence`` and
    ``next_sequence`` may be ``None`` to derive the cursor from the rows.
    """

    def __init__(self, reader: BusinessEventReader | Callable[..., Any]) -> None:
        read = getattr(reader, "list_business_events", None)
        if read is None:
            if not callable(reader):
                raise TypeError("reader must be callable or expose list_business_events")
            read = reader
        self._read: Callable[..., Any] = read

    def read_events(
        self,
        *,
        tenant_id: str,
        owner_id: str,
        after_sequence: int = 0,
        limit: int = DEFAULT_EVENT_LIMIT,
    ) -> BusinessEventBatch:
        """Return evidence candidates recorded after ``after_sequence``.

        The caller's trusted tenant/owner scope is authoritative; event rows are
        treated as untrusted data and unfiltered rows are rejected by
        :meth:`BusinessEventRecord.from_row`.
        """
        _require_scope_id(tenant_id, "tenant_id")
        _require_scope_id(owner_id, "owner_id")
        _require_cursor(after_sequence)
        _require_limit(limit)
        result = self._read(
            tenant_id,
            owner_id,
            after_sequence=after_sequence,
            limit=limit,
        )
        rows, reader_cursor = _unpack_reader_result(result)
        records: list[BusinessEventRecord] = []
        for row in rows:
            if not isinstance(row, Mapping):
                continue
            record = BusinessEventRecord.from_row(row, tenant_id=tenant_id, owner_id=owner_id)
            if record is None or record.sequence <= after_sequence:
                continue
            records.append(record)
        records.sort(key=lambda record: record.sequence)
        next_sequence = after_sequence
        for record in records:
            next_sequence = max(next_sequence, record.sequence)
        if reader_cursor is not None and reader_cursor > next_sequence:
            next_sequence = reader_cursor
        return BusinessEventBatch(
            events=tuple(_evidence_for(record) for record in records),
            next_sequence=next_sequence,
        )


def _evidence_for(record: BusinessEventRecord) -> dict[str, Any]:
    return {
        "kind": BUSINESS_EVENT_SOURCE_KIND,
        "source_ref": {
            "system": BUSINESS_EVENT_SOURCE_SYSTEM,
            "kind": BUSINESS_EVENT_SOURCE_KIND,
            "id": record.event_id,
        },
        "occurred_at": record.recorded_at or record.occurred_at or "",
        "text": _evidence_text(record),
        "idempotency_key": business_event_idempotency_key(record.event_id),
    }


def _evidence_text(record: BusinessEventRecord) -> str:
    """Canonical JSON describing the event; user values stay inert data."""
    payload = {
        "event_type": record.event_type,
        "entity_kind": record.entity_kind,
        "entity_id": record.entity_id,
        "media_id": record.media_id,
        "old_value": record.old_value,
        "new_value": record.new_value,
        "source": record.source,
        "occurred_at": record.occurred_at,
        "recorded_at": record.recorded_at,
    }
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )


def _unpack_reader_result(result: Any) -> tuple[Sequence[Any], int | None]:
    if isinstance(result, tuple) and len(result) == 2 and not isinstance(result[1], Mapping):
        rows, cursor = result
        if cursor is not None and not _is_int(cursor):
            raise TypeError("reader next_sequence must be an int or None")
        return _coerce_rows(rows), cursor
    return _coerce_rows(result), None


def _coerce_rows(value: Any) -> Sequence[Any]:
    if value is None:
        return ()
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return value
    raise TypeError("reader rows must be a sequence of mappings")


def _require_scope_id(value: str, field: str) -> None:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{field} must be a non-empty string")


def _require_cursor(value: int) -> None:
    if not _is_int(value) or value < 0:
        raise ValueError("after_sequence must be a non-negative integer")


def _require_limit(value: int) -> None:
    if not _is_int(value) or not 1 <= value <= MAX_EVENT_LIMIT:
        raise ValueError(f"limit must be between 1 and {MAX_EVENT_LIMIT}")


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _coerce_sequence(value: Any) -> int | None:
    if _is_int(value) and value >= 1:
        return int(value)
    if isinstance(value, str) and value.isdigit():
        parsed = int(value)
        return parsed if parsed >= 1 else None
    return None


def _coerce_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if value is None:
        return ""
    if _is_int(value):
        return str(value)
    return ""


def _coerce_identifier(value: Any) -> str | None:
    if isinstance(value, str) and value:
        return value
    return None


def _coerce_mapping(value: Any) -> dict[str, Any] | None:
    if isinstance(value, Mapping):
        return dict(value)
    if isinstance(value, str) and value:
        try:
            decoded = json.loads(value)
        except json.JSONDecodeError:
            return None
        return dict(decoded) if isinstance(decoded, Mapping) else None
    return None


__all__ = [
    "BUSINESS_EVENT_SOURCE_KIND",
    "BUSINESS_EVENT_SOURCE_SYSTEM",
    "BusinessEventBatch",
    "BusinessEventReader",
    "BusinessEventRecord",
    "BusinessEventSourceClient",
    "DEFAULT_EVENT_LIMIT",
    "MAX_EVENT_LIMIT",
    "business_event_idempotency_key",
]
