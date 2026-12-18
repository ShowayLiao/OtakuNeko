"""Media/catalog payload projections shared by every media consumer.

The deterministic read path (search, details, relations, broadcasts, Library,
history, progress) is a business capability, not an MCP feature. This module owns
the projection vocabulary that both the browser API and the Media MCP expose, so
the two consumers cannot drift: they call the same service methods and receive
the same payload shape. The Media MCP still owns its wire envelope, result-size
cap and error translation. Controlled local writes reuse the same item/progress
projections so the write tools return the read vocabulary.

Nothing here writes business data.
"""

from __future__ import annotations

from dataclasses import asdict, is_dataclass
from typing import Any, cast

from otakuneko_services.business_events import BusinessEventService
from otakuneko_services.catalog import (
    BroadcastSlotView,
    CatalogSearchRequest,
    CatalogSearchResult,
    CatalogService,
    MediaDetails,
    MediaSummary,
    RelationView,
)
from otakuneko_services.contracts import ServiceRequestContext
from otakuneko_services.library import LibraryService
from otakuneko_services.library_query import LibraryQueryService
from otakuneko_services.progress import ProgressService
from otakuneko_services.read_errors import (
    safe_error_code,
)

MAX_READ_ITEMS = 20


def _text(value: Any, *, maximum: int = 512) -> str | None:
    return value[:maximum] if isinstance(value, str) else None


def _summary(media: MediaSummary) -> dict[str, Any]:
    return {
        "media_id": media.media_id,
        "media_type": media.media_type,
        "entity_kind": media.entity_kind,
        "title": _text(media.title) or "",
        "original_language": _text(media.original_language, maximum=32),
        "release_year": media.release_year,
        "is_private": media.is_private,
        "title_source": _text(media.title_source, maximum=80),
    }


def _search_item(item: MediaSummary) -> dict[str, Any]:
    return {"kind": "media", **_summary(item)}


def _progress_summary(summary: Any) -> dict[str, Any] | None:
    if summary is None:
        return None
    return {
        "kind": summary.kind,
        "unit_kind": summary.unit_kind,
        "current": summary.current,
        "total": summary.total,
    }


def _community_rating(rating: Any) -> dict[str, Any] | None:
    if rating is None:
        return None
    return {
        "score": rating.score,
        "scale_min": rating.scale_min,
        "scale_max": rating.scale_max,
        "provider": _text(rating.provider, maximum=80),
        "vote_count": rating.vote_count,
    }


def _library_item(item: Any) -> dict[str, Any]:
    return {
        "library_item_id": item.library_item_id,
        "media_id": item.media_id,
        "status": item.status,
        "rating": item.rating,
        "tags": list(item.tags[:20]),
        "revision": item.revision,
        "created_at": item.created_at,
        "updated_at": item.updated_at,
        "media_title": _text(item.media_title) or "",
        "media_type": item.media_type,
        "entity_kind": item.entity_kind,
        "custom_title": _text(item.custom_title),
        "cover_url": _text(item.cover_url, maximum=2048),
        "progress": _progress_summary(item.progress),
        "community_rating": _community_rating(item.community_rating),
        "display_title": _text(item.display_title, maximum=512),
        "bangumi_id": _text(item.bangumi_id, maximum=64),
        "pinned": bool(item.pinned),
    }


def library_item_payload(item: Any) -> dict[str, Any]:
    """Project the Library item a controlled local-write tool returns."""

    return _library_item(item)


def progress_record_payload(record: Any) -> dict[str, Any]:
    """Project one Progress record a controlled local-write tool returns."""

    payload = asdict(cast(Any, record.payload)) if is_dataclass(record.payload) else record.payload
    return {
        "progress_id": record.progress_id,
        "media_id": record.media_id,
        "kind": record.kind,
        "unit_kind": record.unit_kind,
        "payload": payload,
        "revision": record.revision,
        "updated_at": record.updated_at,
    }


def media_plan_payload(plan: Any) -> dict[str, Any]:
    """Project one Media Plan a controlled local-write tool returns."""

    return asdict(plan)


def calendar_entry_payload(entry: Any) -> dict[str, Any]:
    """Project one Calendar entry a controlled local-write tool returns."""

    return asdict(entry)


def project_search(result: CatalogSearchResult) -> dict[str, Any]:
    item_count = len(result.items)
    provider_count = len(result.providers)
    items_truncated = item_count > MAX_READ_ITEMS
    providers_truncated = provider_count > 5
    return {
        "query": result.query,
        "items": [_search_item(item) for item in result.items[:MAX_READ_ITEMS]],
        "providers": [
            {
                "provider": status.provider,
                "status": status.status,
                "error_code": safe_error_code(status.error_code) if status.error_code else None,
            }
            for status in result.providers[:5]
        ],
        "partial": result.partial or items_truncated or providers_truncated,
        "counts": {"items": item_count, "providers": provider_count},
        "truncated": {"items": items_truncated, "providers": providers_truncated},
        "policy": result.policy,
        "queried_sources": list(result.queried_sources),
        "skipped_sources": list(result.skipped_sources),
        "freshness": result.freshness,
        "fetched_at": result.fetched_at,
        "next_cursor": result.next_cursor,
    }


def project_details(details: MediaDetails) -> dict[str, Any]:
    counts = {
        "titles": len(details.titles),
        "external_refs": len(details.external_refs),
        "ratings": len(details.ratings),
        "images": len(details.images),
        "relations": len(details.relations),
    }
    limits = {
        "titles": MAX_READ_ITEMS,
        "external_refs": MAX_READ_ITEMS,
        "ratings": 10,
        "images": 10,
        "relations": MAX_READ_ITEMS,
    }
    truncated = {name: counts[name] > limit for name, limit in limits.items()}
    return {
        "media": _summary(details.media),
        "titles": [
            {
                "title": _text(item.title) or "",
                "language": _text(item.language, maximum=32),
                "title_type": _text(item.title_type, maximum=40),
                "is_primary": item.is_primary,
                "source": _text(item.source, maximum=80),
                "source_updated_at": item.source_updated_at,
                "observed_at": item.observed_at,
            }
            for item in details.titles[:MAX_READ_ITEMS]
        ],
        "external_refs": [
            {
                "provider": item.provider,
                "entity_type": item.entity_type,
                "external_id": item.external_id,
                "url": _text(item.url, maximum=2048),
            }
            for item in details.external_refs[:MAX_READ_ITEMS]
        ],
        "ratings": [
            {
                "provider": item.provider,
                "score": item.score,
                "scale_min": item.scale_min,
                "scale_max": item.scale_max,
                "vote_count": item.vote_count,
                "fetched_at": item.fetched_at,
                "source_updated_at": item.source_updated_at,
            }
            for item in details.ratings[:10]
        ],
        "images": [
            {
                "provider": item.provider,
                "image_kind": item.image_kind,
                "url": _text(item.url, maximum=2048),
                "fetched_at": item.fetched_at,
            }
            for item in details.images[:10]
        ],
        "relations": [
            {
                "relation_type": item.relation_type,
                "direction": item.direction,
                "media": _summary(item.media),
                "ordinal": item.ordinal,
            }
            for item in details.relations[:MAX_READ_ITEMS]
        ],
        "cover_url": _text(details.cover_url, maximum=2048),
        "library_item": (
            _library_item(details.library_item) if details.library_item is not None else None
        ),
        "partial": any(truncated.values()),
        "counts": counts,
        "truncated": truncated,
    }


def project_relations(media_id: str, relations: tuple[RelationView, ...]) -> dict[str, Any]:
    relation_count = len(relations)
    truncated = relation_count > MAX_READ_ITEMS
    return {
        "media_id": media_id,
        "relations": [
            {
                "relation_type": item.relation_type,
                "direction": item.direction,
                "media": _summary(item.media),
                "ordinal": item.ordinal,
            }
            for item in relations[:MAX_READ_ITEMS]
        ],
        "partial": truncated,
        "counts": {"relations": relation_count},
        "truncated": {"relations": truncated},
    }


def project_broadcasts(media_id: str, slots: tuple[BroadcastSlotView, ...]) -> dict[str, Any]:
    slot_count = len(slots)
    truncated = slot_count > MAX_READ_ITEMS
    return {
        "media_id": media_id,
        "broadcasts": [
            {
                "broadcast_id": slot.broadcast_id,
                "media_id": slot.media_id,
                "episode_media_id": slot.episode_media_id,
                "provider": _text(slot.provider, maximum=80),
                "slot_kind": _text(slot.slot_kind, maximum=80),
                "starts_at": slot.starts_at,
                "ends_at": slot.ends_at,
                "timezone": _text(slot.timezone, maximum=80),
                "status": _text(slot.status, maximum=80),
            }
            for slot in slots[:MAX_READ_ITEMS]
        ],
        "partial": truncated,
        "counts": {"broadcasts": slot_count},
        "truncated": {"broadcasts": truncated},
    }


def project_library_page(page: Any) -> dict[str, Any]:
    return {
        "items": [_library_item(item) for item in page.items[:MAX_READ_ITEMS]],
        "next_cursor": page.next_cursor,
    }


def project_progress(view: Any) -> dict[str, Any]:
    record_count = len(view.records)
    unit_state_count = len(view.unit_states)
    records_truncated = record_count > MAX_READ_ITEMS
    unit_states_truncated = unit_state_count > MAX_READ_ITEMS
    records = []
    for record in view.records[:MAX_READ_ITEMS]:
        payload = (
            asdict(record.payload)
            if is_dataclass(record.payload) and not isinstance(record.payload, type)
            else {}
        )
        records.append(
            {
                "kind": record.kind,
                "unit_kind": record.unit_kind,
                "payload": payload,
                "revision": record.revision,
                "updated_at": record.updated_at,
            }
        )
    return {
        "media_id": view.media_id,
        "records": records,
        "unit_states": [
            {
                "unit_media_id": unit.unit_media_id,
                "unit_kind": unit.unit_kind,
                "state": unit.state,
                "position": unit.position,
                "updated_at": unit.updated_at,
            }
            for unit in view.unit_states[:MAX_READ_ITEMS]
        ],
        "episodic_episode_watched": view.episodic_episode_watched,
        "episodic_volume_watched": view.episodic_volume_watched,
        "partial": records_truncated or unit_states_truncated,
        "counts": {"records": record_count, "unit_states": unit_state_count},
        "truncated": {
            "records": records_truncated,
            "unit_states": unit_states_truncated,
        },
    }


def project_library_query(page: Any) -> dict[str, Any]:
    items = page.items[:MAX_READ_ITEMS]
    return {
        "items": [
            {
                "library_item_id": item.library_item_id,
                "media_id": item.media_id,
                "status": item.status,
                "rating": item.rating,
                "notes": _text(item.notes, maximum=4000),
                "tags": list(item.tags[:20]),
                "revision": item.revision,
                "created_at": item.created_at,
                "updated_at": item.updated_at,
                "media_title": _text(item.media_title) or "",
                "media_type": item.media_type,
                "entity_kind": item.entity_kind,
                "custom_title": _text(item.custom_title),
                "media_title_source": _text(item.media_title_source, maximum=128),
                "display_title": _text(item.display_title, maximum=512),
                "bangumi_id": _text(item.bangumi_id, maximum=64),
            }
            for item in items
        ],
        "next_cursor": page.next_cursor,
        "partial": len(page.items) > MAX_READ_ITEMS,
        "counts": {"items": len(page.items)},
    }


def project_library_stats(stats: Any) -> dict[str, Any]:
    return {
        "total": stats.total,
        "by_status": dict(stats.by_status),
        "rated_count": stats.rated_count,
        "average_rating": stats.average_rating,
        "rating_histogram": {str(key): value for key, value in stats.rating_histogram.items()},
        "top_tags": [{"tag": tag, "count": count} for tag, count in stats.top_tags[:20]],
    }


def project_media_batch(items: tuple[Any, ...]) -> dict[str, Any]:
    truncated = len(items) > MAX_READ_ITEMS
    return {
        "items": [
            {
                "media_id": item.media_id,
                "media_type": item.media_type,
                "entity_kind": item.entity_kind,
                "title": _text(item.title) or "",
                "title_source": _text(item.title_source, maximum=128),
                "original_language": _text(item.original_language, maximum=32),
                "release_year": item.release_year,
                "is_private": item.is_private,
            }
            for item in items[:MAX_READ_ITEMS]
        ],
        "partial": truncated,
        "counts": {"media": len(items)},
    }


def project_history(page: Any) -> dict[str, Any]:
    events = []
    for event in page.events[:MAX_READ_ITEMS]:
        events.append(
            {
                "sequence": event.sequence,
                "event_id": event.event_id,
                "media_id": event.media_id,
                "entity_kind": event.entity_kind,
                "entity_id": event.entity_id,
                "event_type": event.event_type,
                "old_value": event.old_value,
                "new_value": event.new_value,
                "occurred_at": event.occurred_at,
                "recorded_at": event.recorded_at,
                "source": event.source,
                "request_key": event.request_key,
                "operation_id": event.operation_id,
            }
        )
    return {
        "events": events,
        "next_sequence": page.next_sequence,
        "partial": len(page.events) > MAX_READ_ITEMS,
        "counts": {"events": len(page.events)},
    }


class MediaReadService:
    """Deterministic read-only media/Library use cases with a stable payload shape.

    Callers authenticate separately; this service receives an already trusted
    :class:`ServiceRequestContext` and enforces nothing but the domain rules the
    underlying services already own.
    """

    def __init__(
        self,
        *,
        catalog: CatalogService,
        library: LibraryService,
        library_query: LibraryQueryService,
        business_events: BusinessEventService,
        progress: ProgressService,
    ) -> None:
        self._catalog = catalog
        self._library = library
        self._library_query = library_query
        self._business_events = business_events
        self._progress = progress

    async def search(
        self,
        context: ServiceRequestContext,
        query: str,
        *,
        media_types: list[str] | tuple[str, ...] | None = None,
        limit: int = 20,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        result = await self._catalog.search_local(
            context,
            CatalogSearchRequest(
                query=query,
                media_types=frozenset(media_types or ()),
                # Preserve the pre-existing visibility contract: the catalog
                # search exposes public local entries only. The signed-in user's
                # private entries stay reachable through library_list/history.
                include_private=False,
                limit=limit,
                cursor=cursor,
            ),
        )
        return project_search(result)

    async def get_detail(self, context: ServiceRequestContext, media_id: str) -> dict[str, Any]:
        return project_details(await self._catalog.get_media(context, media_id))

    async def get_relations(self, context: ServiceRequestContext, media_id: str) -> dict[str, Any]:
        relations = await self._catalog.get_relations(context, media_id)
        return project_relations(media_id, relations)

    async def get_broadcasts(self, context: ServiceRequestContext, media_id: str) -> dict[str, Any]:
        slots = await self._catalog.list_source_airings(context, media_id)
        return project_broadcasts(media_id, slots)

    async def list_library(
        self,
        context: ServiceRequestContext,
        *,
        status: str | None = None,
        query: str | None = None,
        limit: int = 20,
        after: str | None = None,
    ) -> dict[str, Any]:
        page = await self._library.list_items(
            context,
            status=status,
            query=query,
            limit=limit,
            after=after,
        )
        return project_library_page(page)

    async def query_library(
        self,
        context: ServiceRequestContext,
        *,
        statuses: list[str] | tuple[str, ...] | None = None,
        tags: list[str] | tuple[str, ...] | None = None,
        min_rating: int | None = None,
        max_rating: int | None = None,
        media_types: list[str] | tuple[str, ...] | None = None,
        created_from: str | None = None,
        created_to: str | None = None,
        updated_from: str | None = None,
        updated_to: str | None = None,
        limit: int = 50,
        after: str | None = None,
    ) -> dict[str, Any]:
        page = await self._library_query.query(
            context,
            statuses=tuple(statuses or ()),
            tags=tuple(tags or ()),
            min_rating=min_rating,
            max_rating=max_rating,
            media_types=tuple(media_types or ()),
            created_from=created_from,
            created_to=created_to,
            updated_from=updated_from,
            updated_to=updated_to,
            limit=limit,
            after=after,
        )
        return project_library_query(page)

    async def library_stats(self, context: ServiceRequestContext) -> dict[str, Any]:
        return project_library_stats(await self._library_query.stats(context))

    async def media_batch(
        self, context: ServiceRequestContext, media_ids: list[str] | tuple[str, ...]
    ) -> dict[str, Any]:
        items = await self._library_query.media_batch(context, tuple(media_ids))
        return project_media_batch(items)

    async def history(
        self,
        context: ServiceRequestContext,
        *,
        media_id: str | None = None,
        after_sequence: int = 0,
        limit: int = 50,
        event_types: list[str] | tuple[str, ...] | None = None,
    ) -> dict[str, Any]:
        page = await self._business_events.list_events(
            context,
            after_sequence=after_sequence,
            limit=limit,
            media_id=media_id,
            event_types=tuple(event_types or ()),
        )
        return project_history(page)

    async def progress(self, context: ServiceRequestContext, media_id: str) -> dict[str, Any]:
        return project_progress(await self._progress.get_progress(context, media_id))
