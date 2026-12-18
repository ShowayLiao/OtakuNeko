"""Deterministic Interest Foundation input built from trusted local data.

This module intentionally stops before any model call: it assembles a bounded,
owner-scoped snapshot of the current Library plus a business-event cursor that
an authorised Interest analysis (for example the existing Personal learning
pipeline) may consume.  It never contacts a third-party provider and never
accepts an owner identifier from the caller.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from otakuneko_services.contracts import ServiceError, ServiceRequestContext, utc_now
from otakuneko_services.library_query import (
    MAX_LIMIT,
    LibraryQueryItem,
    LibraryQueryService,
    LibraryStats,
    MediaMetadata,
)

PROMPT_VERSION = "interest-input-v1"
DEFAULT_MIN_RATING = 8
DEFAULT_SIGNAL_LIMIT = 20
DEFAULT_EVENT_LIMIT = 50
MAX_PUBLIC_TAG_LOOKUPS = 5

INTEREST_EVENT_TYPES = frozenset(
    {
        "library.added",
        "library.removed",
        "library.status_changed",
        "library.rating_changed",
        "library.tags_changed",
        "library.notes_changed",
        "library.imported",
        "progress.updated",
    }
)


@dataclass(frozen=True, slots=True)
class InterestEvidenceQuery:
    after_sequence: int = 0
    event_limit: int = DEFAULT_EVENT_LIMIT
    min_rating: int = DEFAULT_MIN_RATING
    statuses: tuple[str, ...] = ()
    media_types: tuple[str, ...] = ()
    limit: int = DEFAULT_SIGNAL_LIMIT


@dataclass(frozen=True, slots=True)
class InterestSignal:
    media_id: str
    title: str
    media_type: str
    status: str
    rating: int | None
    personal_tags: tuple[str, ...]
    public_tags: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class InterestEventDigest:
    sequence: int
    event_type: str
    media_id: str | None
    old_value: Any
    new_value: Any
    occurred_at: str | None
    recorded_at: str
    source: str


@dataclass(frozen=True, slots=True)
class InterestAnalysisInput:
    prompt_version: str
    stats: LibraryStats
    high_rated: tuple[InterestSignal, ...]
    recent_events: tuple[InterestEventDigest, ...]
    event_cursor: int
    generated_at: str
    partial: bool


class InterestFoundationService:
    """Build bounded analysis input from the owner's local Library."""

    def __init__(
        self,
        library_query: LibraryQueryService,
        business_events: Any,
        catalog: Any,
        *,
        max_public_tag_lookups: int = MAX_PUBLIC_TAG_LOOKUPS,
    ) -> None:
        self.library_query = library_query
        self.business_events = business_events
        self.catalog = catalog
        self.max_public_tag_lookups = max_public_tag_lookups

    async def build_input(
        self,
        context: ServiceRequestContext,
        query: InterestEvidenceQuery | None = None,
    ) -> InterestAnalysisInput:
        request = query or InterestEvidenceQuery()
        if not isinstance(request, InterestEvidenceQuery):
            raise ServiceError("invalid_interest_query")
        if not 1 <= request.limit <= MAX_LIMIT:
            raise ServiceError("invalid_limit")
        if not 1 <= request.event_limit <= 200:
            raise ServiceError("invalid_limit")
        if request.after_sequence < 0:
            raise ServiceError("invalid_cursor")
        if not 0 <= request.min_rating <= 10:
            raise ServiceError("invalid_rating")

        stats = await self.library_query.stats(context)
        items: list[LibraryQueryItem] = []
        cursor: str | None = None
        while len(items) < request.limit:
            page = await self.library_query.query(
                context,
                statuses=request.statuses,
                media_types=request.media_types,
                min_rating=request.min_rating,
                limit=min(request.limit - len(items), MAX_LIMIT),
                after=cursor,
            )
            items.extend(page.items)
            cursor = page.next_cursor
            if cursor is None:
                break
        metadata = await self.library_query.media_batch(
            context, tuple(item.media_id for item in items)
        )
        metadata_by_id: dict[str, MediaMetadata] = {item.media_id: item for item in metadata}
        public_tags = await self._public_tags(context, items[: self.max_public_tag_lookups])
        signals = tuple(
            InterestSignal(
                media_id=item.media_id,
                title=item.media_title,
                media_type=item.media_type,
                status=item.status,
                rating=item.rating,
                personal_tags=item.tags,
                public_tags=public_tags.get(item.media_id, ()),
            )
            for item in items
            if item.media_id in metadata_by_id
        )

        event_page = await self.business_events.list_events(
            context,
            after_sequence=request.after_sequence,
            limit=request.event_limit,
            event_types=tuple(sorted(INTEREST_EVENT_TYPES)),
        )
        events = tuple(
            InterestEventDigest(
                sequence=event.sequence,
                event_type=event.event_type,
                media_id=event.media_id,
                old_value=event.old_value,
                new_value=event.new_value,
                occurred_at=event.occurred_at,
                recorded_at=event.recorded_at,
                source=event.source,
            )
            for event in event_page.events
        )
        return InterestAnalysisInput(
            prompt_version=PROMPT_VERSION,
            stats=stats,
            high_rated=signals,
            recent_events=events,
            event_cursor=event_page.next_sequence,
            generated_at=utc_now().isoformat(),
            partial=len(items) >= request.limit or len(event_page.events) >= request.event_limit,
        )

    async def _public_tags(
        self, context: ServiceRequestContext, items: Any
    ) -> dict[str, tuple[str, ...]]:
        output: dict[str, tuple[str, ...]] = {}
        for item in items:
            try:
                details = await self.catalog.get_media(context, item.media_id)
            except ServiceError:
                continue
            values = getattr(details, "resolved_fields", ())
            tags = next(
                (
                    field.value
                    for field in values
                    if getattr(field, "field", None) == "tags"
                    and isinstance(field.value, (list, tuple))
                ),
                (),
            )
            output[item.media_id] = tuple(
                str(tag) for tag in tags[:20] if isinstance(tag, (str, int, float))
            )
        return output
