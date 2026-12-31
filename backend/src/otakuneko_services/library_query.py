"""Bounded Personal Library read models for analysis tooling.

The Personal Agent analyses the owner's Library without loading the whole
collection into one model context.  Every method here:

* requires a trusted :class:`ServiceRequestContext` and the ``library.read``
  scope;
* derives ``tenant_id``/``owner_id`` from the context, never from arguments;
* enforces a hard result budget (``limit``/``MAX_BATCH``) and a stable page
  cursor so callers can page deterministically;
* returns plain dataclasses that adapters may project into MCP payloads.
"""

from __future__ import annotations

import base64
import binascii
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from otakuneko_services.context import check_context_access
from otakuneko_services.contracts import ServiceError, ServiceRequestContext
from otakuneko_services.library import MEDIA_TYPES, _tags
from otakuneko_services.media_projection import display_title_from_rows

LIBRARY_STATUSES = frozenset({"planned", "in_progress", "completed", "on_hold", "dropped"})
DEFAULT_LIMIT = 50
MAX_LIMIT = 100
MAX_BATCH = 50
_MAX_RATING = 10


@dataclass(frozen=True, slots=True)
class LibraryQueryItem:
    library_item_id: str
    media_id: str
    status: str
    rating: int | None
    notes: str | None
    tags: tuple[str, ...]
    revision: int
    created_at: str
    updated_at: str
    media_title: str
    media_type: str
    entity_kind: str
    custom_title: str | None
    media_title_source: str | None
    display_title: str | None
    bangumi_id: str | None


@dataclass(frozen=True, slots=True)
class LibraryQueryPage:
    items: tuple[LibraryQueryItem, ...]
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class LibraryStats:
    total: int
    by_status: dict[str, int]
    rated_count: int
    average_rating: float | None
    rating_histogram: dict[int, int]
    top_tags: tuple[tuple[str, int], ...]


@dataclass(frozen=True, slots=True)
class MediaMetadata:
    media_id: str
    media_type: str
    entity_kind: str
    title: str
    title_source: str | None
    original_language: str | None
    release_year: int | None
    is_private: bool


class LibraryQueryService:
    """Trusted, bounded read access to one owner's current Library."""

    def __init__(self, repositories: Any) -> None:
        self.repositories = repositories

    async def query(
        self,
        context: ServiceRequestContext,
        *,
        statuses: tuple[str, ...] = (),
        tags: tuple[str, ...] = (),
        min_rating: int | None = None,
        max_rating: int | None = None,
        media_types: tuple[str, ...] = (),
        created_from: str | None = None,
        created_to: str | None = None,
        updated_from: str | None = None,
        updated_to: str | None = None,
        limit: int = DEFAULT_LIMIT,
        after: str | None = None,
    ) -> LibraryQueryPage:
        owner = _owner(context)
        if not 1 <= limit <= MAX_LIMIT:
            raise ServiceError("invalid_limit")
        normalized_statuses = _statuses(statuses)
        normalized_types = _media_types(media_types)
        normalized_tags = tuple(normalized for _, normalized in _tags(tags))
        _validate_rating(min_rating, "min_rating")
        _validate_rating(max_rating, "max_rating")
        if min_rating is not None and max_rating is not None and min_rating > max_rating:
            raise ServiceError("invalid_rating_range")
        created_window = (_timestamp(created_from), _timestamp(created_to))
        updated_window = (_timestamp(updated_from), _timestamp(updated_to))
        cursor = _decode_cursor(after)
        with self.repositories.transaction() as tx:
            check_context_access(
                tx,
                context,
                tenant_id=context.tenant_id,
                owner_id=owner,
                scope="library.read",
            )
            rows = tx.query_library_items(
                context.tenant_id,
                owner,
                statuses=normalized_statuses,
                tags=normalized_tags,
                min_rating=min_rating,
                max_rating=max_rating,
                media_types=normalized_types,
                created_from=created_window[0],
                created_to=created_window[1],
                updated_from=updated_window[0],
                updated_to=updated_window[1],
                after=cursor,
                limit=limit + 1,
            )
            page_rows = rows[:limit]
            tags_by_item = tx.list_library_item_tags_batch(
                context.tenant_id,
                owner,
                tuple(str(row["library_item_id"]) for row in page_rows),
            )
            media_ids = tuple(str(row["media_id"]) for row in page_rows)
            translated_titles = tx.list_translated_titles_batch(media_ids)
            bangumi_ids = tx.list_external_refs_batch(media_ids, "bangumi")
        next_cursor = None
        if len(rows) > limit and page_rows:
            last = page_rows[-1]
            next_cursor = _encode_cursor(_iso(last["created_at"]), str(last["library_item_id"]))
        return LibraryQueryPage(
            items=tuple(
                _item_from_row(
                    row,
                    tags_by_item.get(str(row["library_item_id"]), []),
                    display_title=display_title_from_rows(
                        str(row.get("media_title", "")),
                        translated_titles.get(str(row["media_id"]), ()),
                    ),
                    bangumi_id=bangumi_ids.get(str(row["media_id"])),
                )
                for row in page_rows
            ),
            next_cursor=next_cursor,
        )

    async def stats(self, context: ServiceRequestContext) -> LibraryStats:
        owner = _owner(context)
        with self.repositories.transaction() as tx:
            check_context_access(
                tx,
                context,
                tenant_id=context.tenant_id,
                owner_id=owner,
                scope="library.read",
            )
            raw = tx.library_stats(context.tenant_id, owner)
        return LibraryStats(
            total=int(raw["total"]),
            by_status={str(key): int(value) for key, value in raw["by_status"].items()},
            rated_count=int(raw["rated_count"]),
            average_rating=raw["average_rating"],
            rating_histogram={
                int(key): int(value) for key, value in raw["rating_histogram"].items()
            },
            top_tags=tuple((str(name), int(count)) for name, count in raw["top_tags"]),
        )

    async def media_type_stats(self, context: ServiceRequestContext) -> dict[str, Any]:
        """Return lightweight owner-scoped counts for the header summary."""
        owner = _owner(context)
        with self.repositories.transaction() as tx:
            check_context_access(
                tx,
                context,
                tenant_id=context.tenant_id,
                owner_id=owner,
                scope="library.read",
            )
            raw = tx.library_media_type_counts(context.tenant_id, owner)
        by_media_type = {
            media_type: int(raw.get(media_type, 0)) for media_type in sorted(MEDIA_TYPES)
        }
        return {"total": sum(by_media_type.values()), "by_media_type": by_media_type}

    async def media_batch(
        self, context: ServiceRequestContext, media_ids: tuple[str, ...]
    ) -> tuple[MediaMetadata, ...]:
        owner = _owner(context)
        unique: list[str] = []
        for media_id in media_ids:
            if not isinstance(media_id, str) or not 1 <= len(media_id) <= 64:
                raise ServiceError("invalid_media_id")
            if media_id not in unique:
                unique.append(media_id)
        if not 1 <= len(unique) <= MAX_BATCH:
            raise ServiceError("invalid_batch_size")
        with self.repositories.transaction() as tx:
            check_context_access(
                tx,
                context,
                tenant_id=context.tenant_id,
                owner_id=owner,
                scope="library.read",
            )
            rows = tx.list_visible_media(context.tenant_id, owner, tuple(unique))
        by_id = {str(row["media_id"]): row for row in rows}
        return tuple(
            _metadata_from_row(by_id[media_id]) for media_id in unique if media_id in by_id
        )


def _owner(context: ServiceRequestContext) -> str:
    owner = context.authorization_subject_ref or context.principal_id
    if not owner:
        raise ServiceError("not_found")
    return owner


def _statuses(statuses: tuple[str, ...]) -> tuple[str, ...]:
    output: list[str] = []
    for status in statuses:
        if status not in LIBRARY_STATUSES:
            raise ServiceError("invalid_status")
        if status not in output:
            output.append(status)
    return tuple(output)


def _media_types(media_types: tuple[str, ...]) -> tuple[str, ...]:
    output: list[str] = []
    for media_type in media_types:
        if media_type not in MEDIA_TYPES:
            raise ServiceError("invalid_media_type")
        if media_type not in output:
            output.append(media_type)
    return tuple(output)


def _validate_rating(value: int | None, field: str) -> None:
    if value is None:
        return
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= _MAX_RATING:
        raise ServiceError("invalid_rating")


def _timestamp(value: str | None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value:
        raise ServiceError("invalid_timestamp")
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as error:
        raise ServiceError("invalid_timestamp") from error
    return parsed.astimezone(UTC).isoformat()


def _iso(value: Any) -> str:
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _item_from_row(
    row: dict[str, Any],
    tags: list[str],
    *,
    display_title: str | None = None,
    bangumi_id: str | None = None,
) -> LibraryQueryItem:
    return LibraryQueryItem(
        library_item_id=str(row["library_item_id"]),
        media_id=str(row["media_id"]),
        status=str(row["status"]),
        rating=int(row["rating"]) if row.get("rating") is not None else None,
        notes=row.get("notes"),
        tags=tuple(tags),
        revision=int(row["revision"]),
        created_at=_iso(row["created_at"]),
        updated_at=_iso(row["updated_at"]),
        media_title=str(row["media_title"]),
        media_type=str(row["media_type"]),
        entity_kind=str(row["entity_kind"]),
        custom_title=row.get("custom_title"),
        media_title_source=row.get("media_title_source"),
        display_title=display_title,
        bangumi_id=bangumi_id,
    )


def _metadata_from_row(row: dict[str, Any]) -> MediaMetadata:
    return MediaMetadata(
        media_id=str(row["media_id"]),
        media_type=str(row["media_type"]),
        entity_kind=str(row["entity_kind"]),
        title=str(row["canonical_title"]),
        title_source=row.get("canonical_title_source"),
        original_language=row.get("original_language"),
        release_year=int(row["release_year"]) if row.get("release_year") is not None else None,
        is_private=row.get("visibility") == "private",
    )


def _encode_cursor(created_at: str, library_item_id: str) -> str:
    payload = json.dumps(
        {"v": 1, "created_at": created_at, "library_item_id": library_item_id},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def _decode_cursor(value: str | None) -> tuple[str, str] | None:
    if value is None:
        return None
    if not isinstance(value, str) or not 1 <= len(value) <= 1024:
        raise ServiceError("invalid_cursor")
    padded = value + "=" * (-len(value) % 4)
    try:
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
    except (ValueError, binascii.Error, UnicodeDecodeError) as error:
        raise ServiceError("invalid_cursor") from error
    if not isinstance(payload, dict) or payload.get("v") != 1:
        raise ServiceError("invalid_cursor")
    created_at = payload.get("created_at")
    library_item_id = payload.get("library_item_id")
    if not isinstance(created_at, str) or not isinstance(library_item_id, str):
        raise ServiceError("invalid_cursor")
    if not 1 <= len(created_at) <= 64 or not 1 <= len(library_item_id) <= 64:
        raise ServiceError("invalid_cursor")
    try:
        datetime.fromisoformat(created_at.replace("Z", "+00:00"))
        UUID(library_item_id)
    except ValueError as error:
        raise ServiceError("invalid_cursor") from error
    return created_at, library_item_id


__all__ = [
    "DEFAULT_LIMIT",
    "LIBRARY_STATUSES",
    "MAX_BATCH",
    "MAX_LIMIT",
    "LibraryQueryItem",
    "LibraryQueryPage",
    "LibraryQueryService",
    "LibraryStats",
    "MediaMetadata",
]
