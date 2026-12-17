from __future__ import annotations

import base64
import binascii
import hashlib
import json
from contextlib import AbstractContextManager
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from typing import Any, Protocol, cast
from uuid import uuid4

from otakuneko_services.context import check_context_access
from otakuneko_services.contracts import (
    CoverBackfillResult,
    LibraryCommunityRating,
    LibraryItem,
    ServiceError,
    ServiceRequestContext,
    utc_now,
)
from otakuneko_services.field_resolution import (
    parse_timestamp,
    resolve_source_value,
    resolve_title,
)
from otakuneko_services.media_projection import (
    COVER_IMAGE_KINDS,
    community_rating_from_rows,
    cover_url_from_rows,
    display_title_from_rows,
    library_item_from_row,
    summarize_progress_rows,
)
from otakuneko_services.normalization import normalize_catalog_title
from otakuneko_services.provider_contracts import (
    ProviderAiring,
    ProviderDescriptor,
    ProviderDetailRequest,
    ProviderEntity,
    ProviderEntityRef,
    ProviderError,
    ProviderField,
    ProviderImage,
    ProviderRating,
    ProviderRegistryPort,
    ProviderRelation,
    ProviderSearchItem,
    ProviderSearchRequest,
    ProviderTitle,
    normalize_provider_entity,
)

MAX_SEARCH_LIMIT = 50
MAX_COVER_BACKFILL = 20
SEARCH_POLICIES = frozenset({"auto", "local_preferred", "online_preferred", "offline_only"})


class CatalogStoreSet(Protocol):
    def transaction(self) -> AbstractContextManager[Any]: ...


@dataclass(frozen=True, slots=True)
class CatalogSearchRequest:
    query: str
    media_types: frozenset[str] = frozenset()
    entity_kinds: frozenset[str] = frozenset()
    languages: frozenset[str] = frozenset()
    include_private: bool = False
    limit: int = 20
    cursor: str | None = None


@dataclass(frozen=True, slots=True)
class MediaSummary:
    media_id: str
    media_type: str
    entity_kind: str
    title: str
    original_language: str | None = None
    release_year: int | None = None
    is_private: bool = False
    title_source: str | None = None
    # Read projections shared with the Library surface. They are filled by
    # local search only; details/relations keep them unset.
    cover_url: str | None = None
    display_title: str | None = None
    community_rating: LibraryCommunityRating | None = None
    bangumi_id: str | None = None


@dataclass(frozen=True, slots=True)
class ProviderStatus:
    provider: str
    status: str
    error_code: str | None = None
    retry_after_seconds: float | None = None


@dataclass(frozen=True, slots=True)
class CatalogSearchResult:
    query: str
    items: tuple[MediaSummary, ...]
    providers: tuple[ProviderStatus, ...]
    partial: bool
    fetched_at: str
    next_cursor: str | None = None
    queried_sources: tuple[str, ...] = ()
    skipped_sources: tuple[str, ...] = ()
    policy: str = "auto"
    freshness: str = "unknown"


@dataclass(frozen=True, slots=True)
class TitleView:
    title: str
    language: str | None
    title_type: str
    is_primary: bool
    source: str = ""
    source_updated_at: str | None = None
    observed_at: str = ""


@dataclass(frozen=True, slots=True)
class ExternalRefView:
    provider: str
    entity_type: str
    external_id: str
    url: str | None = None


@dataclass(frozen=True, slots=True)
class SourceValueView:
    provider: str
    field: str
    value: Any
    value_type: str
    fetched_at: str
    source_updated_at: str | None
    completeness: str
    source_id: str = ""


@dataclass(frozen=True, slots=True)
class RatingView:
    provider: str
    score: float
    scale_min: float
    scale_max: float
    vote_count: int | None
    fetched_at: str
    source_updated_at: str | None
    source_id: str = ""


@dataclass(frozen=True, slots=True)
class ImageView:
    provider: str
    image_kind: str
    url: str
    fetched_at: str
    source_id: str = ""


@dataclass(frozen=True, slots=True)
class ResolvedFieldView:
    field: str
    value: Any
    value_type: str
    source_id: str
    provider: str
    source_updated_at: str | None
    fetched_at: str
    freshness: str


@dataclass(frozen=True, slots=True)
class RelationView:
    relation_type: str
    direction: str
    media: MediaSummary
    ordinal: int | None = None


@dataclass(frozen=True, slots=True)
class MediaDetails:
    media: MediaSummary
    titles: tuple[TitleView, ...]
    external_refs: tuple[ExternalRefView, ...]
    source_values: tuple[SourceValueView, ...]
    ratings: tuple[RatingView, ...]
    images: tuple[ImageView, ...]
    relations: tuple[RelationView, ...]
    library_item_id: str | None = None
    resolved_from_media_id: str | None = None
    resolved_fields: tuple[ResolvedFieldView, ...] = ()
    cover_url: str | None = None
    library_item: LibraryItem | None = None


@dataclass(frozen=True, slots=True)
class BroadcastSlotView:
    broadcast_id: str
    media_id: str
    episode_media_id: str | None
    provider: str
    slot_kind: str
    starts_at: str
    ends_at: str | None
    timezone: str | None
    status: str


@dataclass(frozen=True, slots=True)
class ImportResult:
    import_id: str
    provider: str
    snapshot_version: str
    status: str
    record_count: int
    created_media: int
    updated_media: int
    relations: int
    broadcast_slots: int


@dataclass(frozen=True, slots=True)
class MaterializationResult:
    media: MediaSummary
    source_id: str
    created: bool
    minimal: bool
    completeness: str


@dataclass(frozen=True, slots=True)
class LookupSourceView:
    """One enabled online lookup source exposed to search surfaces."""

    source_id: str
    provider_id: str
    label: str
    priority: int
    media_types: tuple[str, ...]
    entity_kinds: tuple[str, ...]
    catalog_persistence_allowed: bool
    attribution_text: str
    attribution_url: str | None


@dataclass(frozen=True, slots=True)
class LookupSourceDirectory:
    items: tuple[LookupSourceView, ...]
    fetched_at: str


@dataclass(frozen=True, slots=True)
class LookupSourceCandidate:
    """One provider search hit, normalized for an online source search surface."""

    source_id: str
    provider_id: str
    external_id: str
    entity_type: str
    media_type: str
    entity_kind: str
    title: str
    original_title: str | None
    language: str | None
    release_year: int | None
    score: float | None
    cover_url: str | None


@dataclass(frozen=True, slots=True)
class LookupSourceSearchResult:
    source_id: str
    provider_id: str
    query: str
    items: tuple[LookupSourceCandidate, ...]
    next_cursor: str | None
    partial: bool
    fetched_at: str
    source_updated_at: str | None
    catalog_persistence_allowed: bool
    attribution_text: str
    attribution_url: str | None


def _iso(value: Any) -> str:
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _like(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _first_title(titles: tuple[ProviderTitle, ...]) -> ProviderTitle:
    for title in titles:
        if title.is_primary:
            return title
    return titles[0]


def _lookup_candidate(
    source_id: str, provider_id: str, item: ProviderSearchItem
) -> LookupSourceCandidate:
    primary = _first_title(item.titles) if item.titles else None
    title = primary.title if primary is not None else item.ref.external_id
    original_title = next(
        (
            candidate.title
            for candidate in item.titles
            if candidate is not primary and candidate.title != title
        ),
        None,
    )
    return LookupSourceCandidate(
        source_id=source_id,
        provider_id=provider_id,
        external_id=item.ref.external_id,
        entity_type=item.ref.entity_type,
        media_type=item.media_type,
        entity_kind=item.entity_kind,
        title=title,
        original_title=original_title,
        language=item.language,
        release_year=item.release_year,
        score=item.score,
        cover_url=item.cover_url,
    )


def _summary_from_row(row: dict[str, Any]) -> MediaSummary:
    return MediaSummary(
        media_id=str(row["media_id"]),
        media_type=str(row["media_type"]),
        entity_kind=str(row["entity_kind"]),
        title=str(row["canonical_title"]),
        original_language=row.get("original_language"),
        release_year=row.get("release_year"),
        is_private=str(row.get("visibility")) == "private",
        title_source=row.get("canonical_title_source"),
    )


def _summaries_with_projection(tx: Any, rows: list[dict[str, Any]]) -> tuple[MediaSummary, ...]:
    """Attach Library-shared read projections to local search rows.

    Reuses the same batch queries as `LibraryService.list_items` so the search
    surface can show covers, ratings, translated titles and Bangumi ids without
    per-item lookups or a new SQL join.
    """

    if not rows:
        return ()
    media_ids = tuple(str(row["media_id"]) for row in rows)
    cover_images = tx.list_cover_images_batch(media_ids)
    ratings_by_media = tx.list_ratings_batch(media_ids)
    translated_titles = tx.list_translated_titles_batch(media_ids)
    bangumi_ids = tx.list_external_refs_batch(media_ids, "bangumi")
    summaries: list[MediaSummary] = []
    for row in rows:
        media_id = str(row["media_id"])
        summary = _summary_from_row(row)
        display_title = display_title_from_rows(summary.title, translated_titles.get(media_id, ()))
        summaries.append(
            replace(
                summary,
                cover_url=cover_url_from_rows(cover_images.get(media_id, ())),
                display_title=display_title if display_title != summary.title else None,
                community_rating=community_rating_from_rows(ratings_by_media.get(media_id, ())),
                bangumi_id=bangumi_ids.get(media_id),
            )
        )
    return tuple(summaries)


def _digest(request: CatalogSearchRequest) -> str:
    canonical = {
        "query": request.query,
        "media_types": sorted(request.media_types),
        "entity_kinds": sorted(request.entity_kinds),
        "languages": sorted(request.languages),
        # Keep local cursors compatible with the local_only digest used before
        # provider federation was retired.
        "providers": None,
        "include_private": request.include_private,
        "limit": request.limit,
        "policy": "local_only",
    }
    return hashlib.sha256(
        json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _encode_cursor(
    digest: str, offset: int, provider_cursors: dict[str, str | None], turn: int
) -> str:
    payload = json.dumps(
        {"v": 2, "digest": digest, "offset": offset, "providers": provider_cursors, "turn": turn},
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def _decode_cursor(value: str, digest: str) -> tuple[int, dict[str, str | None], int]:
    try:
        decoded = json.loads(base64.urlsafe_b64decode(value.encode("ascii") + b"=="))
        if (
            not isinstance(decoded, dict)
            or decoded.get("v") != 2
            or decoded.get("digest") != digest
            or not isinstance(decoded.get("offset"), int)
            or decoded["offset"] < 0
            or not isinstance(decoded.get("providers"), dict)
            or not isinstance(decoded.get("turn"), int)
            or decoded["turn"] < 0
        ):
            raise ValueError("invalid cursor")
        cursors = {
            str(key): (str(item) if isinstance(item, str) else None)
            for key, item in decoded["providers"].items()
        }
        return int(decoded["offset"]), cursors, int(decoded["turn"])
    except (ValueError, TypeError, binascii.Error, json.JSONDecodeError) as error:
        raise ServiceError("invalid_cursor") from error


def _serialize_entity(entity: ProviderEntity) -> dict[str, Any]:
    return asdict(entity)


def _deserialize_entity(payload: dict[str, Any]) -> ProviderEntity:
    def ref(value: dict[str, Any]) -> ProviderEntityRef:
        return ProviderEntityRef(
            str(value["provider"]),
            str(value["entity_type"]),
            str(value["external_id"]),
            value.get("url"),
        )

    return ProviderEntity(
        ref=ref(payload["ref"]),
        media_type=str(payload["media_type"]),
        entity_kind=str(payload["entity_kind"]),
        titles=tuple(
            ProviderTitle(
                str(item["title"]),
                item.get("language"),
                str(item["title_type"]),
                bool(item["is_primary"]),
            )
            for item in payload["titles"]
        ),
        fields={
            str(key): ProviderField(
                item.get("value"),
                cast(Any, str(item["value_type"])),
                item.get("source_updated_at"),
            )
            for key, item in payload.get("fields", {}).items()
        },
        ratings=tuple(
            ProviderRating(
                float(item["score"]),
                float(item["scale_min"]),
                float(item["scale_max"]),
                item.get("vote_count"),
                item.get("source_updated_at"),
            )
            for item in payload.get("ratings", ())
        ),
        images=tuple(
            ProviderImage(cast(Any, str(item["image_kind"])), str(item["url"]))
            for item in payload.get("images", ())
        ),
        relations=tuple(
            ProviderRelation(
                str(item["relation_type"]),
                ref(item["target_ref"]),
                item.get("ordinal"),
            )
            for item in payload.get("relations", ())
        ),
        airings=tuple(
            ProviderAiring(
                str(item["external_slot_id"]),
                cast(Any, str(item["slot_kind"])),
                str(item["starts_at"]),
                item.get("ends_at"),
                item.get("timezone"),
                cast(Any, str(item.get("status", "scheduled"))),
                ref(item["episode_ref"]) if item.get("episode_ref") else None,
                item.get("source_updated_at"),
            )
            for item in payload.get("airings", ())
        ),
        source_updated_at=payload.get("source_updated_at"),
        completeness=cast(Any, str(payload.get("completeness", "complete"))),
    )


class CatalogService:
    def __init__(self, repositories: CatalogStoreSet, registry: ProviderRegistryPort) -> None:
        self.repositories = repositories
        self.registry = registry

    def _capture_registry(self) -> ProviderRegistryPort:
        snapshot = getattr(self.registry, "snapshot", None)
        return snapshot() if callable(snapshot) else self.registry

    def _source_is_enabled(self, source_id: str, snapshot: ProviderRegistryPort) -> bool:
        # The operation uses its captured snapshot for a consistent definition and
        # executor pair, while this live gate prevents newly disabled work dispatch.
        live_gate = getattr(self.registry, "is_source_enabled", None)
        if callable(live_gate):
            return bool(live_gate(source_id))
        snapshot_gate = getattr(snapshot, "is_source_enabled", None)
        return bool(snapshot_gate(source_id)) if callable(snapshot_gate) else True

    def _access(self, tx: Any, context: ServiceRequestContext, scope: str) -> None:
        owner = context.authorization_subject_ref or context.principal_id
        check_context_access(
            tx,
            context,
            tenant_id=context.tenant_id,
            owner_id=owner,
            scope=scope,
        )

    def _sources(self, registry: ProviderRegistryPort) -> tuple[Any, ...]:
        provider = getattr(registry, "sources", None)
        if provider is None:
            return ()
        try:
            return tuple(provider())
        except TypeError:
            return ()

    def _source_priorities(self, registry: ProviderRegistryPort) -> dict[str, int]:
        return {source.source_id: int(source.priority) for source in self._sources(registry)}

    def _source_ttls(self, registry: ProviderRegistryPort) -> dict[str, int]:
        return {
            source.source_id: int(source.default_ttl_seconds) for source in self._sources(registry)
        }

    def _source_for(
        self,
        provider_id: str,
        capability: str,
        *,
        registry: ProviderRegistryPort,
    ) -> str:
        for source in registry.enabled_sources(provider_ids=(provider_id,), capability=capability):
            if capability in source.capabilities:
                return source.source_id
        fallback = "lookup" if capability.startswith("lookup") else "import"
        if fallback == "lookup" and provider_id == "bangumi":
            return "bangumi.public"
        return f"{provider_id}.{'api' if fallback == 'lookup' else 'archive'}"

    def _lookup_detail_sources(
        self, provider_id: str, registry: ProviderRegistryPort
    ) -> tuple[str, ...]:
        """Enabled ``lookup_detail`` sources for a provider, in priority order."""

        try:
            sources = registry.enabled_sources(
                provider_ids=(provider_id,), capability="lookup_detail"
            )
        except (TypeError, ValueError):
            return ()
        return tuple(
            str(source.source_id)
            for source in sources
            if "lookup_detail" in getattr(source, "capabilities", frozenset())
        )

    def _resolved_fields(
        self,
        tx: Any,
        media_id: str,
        *,
        registry: ProviderRegistryPort,
        now: Any = None,
    ) -> tuple[ResolvedFieldView, ...]:
        priorities = self._source_priorities(registry)
        ttls = self._source_ttls(registry)
        current = now or utc_now()
        values = tx.list_source_values(media_id)
        names = sorted({str(value["field_name"]) for value in values})
        resolved: list[ResolvedFieldView] = []
        for field_name in names:
            selected = resolve_source_value(
                values,
                field_name=field_name,
                priorities=priorities,
                ttl_seconds=ttls,
                now=current,
            )
            if selected is None:
                continue
            resolved.append(
                ResolvedFieldView(
                    field_name,
                    selected.value,
                    selected.value_type,
                    selected.source_id,
                    selected.provider,
                    selected.source_updated_at,
                    selected.fetched_at,
                    selected.freshness,
                )
            )
        return tuple(resolved)

    async def search_local(
        self, context: ServiceRequestContext, request: CatalogSearchRequest
    ) -> CatalogSearchResult:
        """Search only persisted local media records, without consulting Providers."""

        query = request.query.strip()
        if not 1 <= len(query) <= 200:
            raise ServiceError("invalid_query")
        if not 1 <= request.limit <= MAX_SEARCH_LIMIT:
            raise ServiceError("invalid_limit")
        local_request = CatalogSearchRequest(
            query=query,
            media_types=request.media_types,
            entity_kinds=request.entity_kinds,
            languages=request.languages,
            include_private=request.include_private,
            limit=request.limit,
            cursor=request.cursor,
        )
        offset = 0
        if request.cursor:
            offset, source_cursors, turn = _decode_cursor(request.cursor, _digest(local_request))
            if source_cursors or turn:
                raise ServiceError("invalid_cursor")

        with self.repositories.transaction() as tx:
            self._access(tx, context, "catalog.read")
            owner = context.authorization_subject_ref or context.principal_id
            normalized_query = normalize_catalog_title(query)
            rows = tx.search_local(
                tenant_id=context.tenant_id,
                owner_id=owner,
                like_pattern=_like(normalized_query),
                search_text=normalized_query,
                media_types=request.media_types,
                entity_kinds=request.entity_kinds,
                languages=request.languages,
                include_private=request.include_private,
                limit=request.limit,
                offset=offset,
            )
            items = _summaries_with_projection(tx, rows)

        next_cursor = None
        if len(rows) == request.limit:
            next_cursor = _encode_cursor(_digest(local_request), offset + len(rows), {}, 0)
        return CatalogSearchResult(
            query=query,
            items=items,
            providers=(),
            partial=False,
            fetched_at=utc_now().isoformat(),
            next_cursor=next_cursor,
            queried_sources=(),
            skipped_sources=(),
            policy="local_only",
            freshness="local",
        )

    def _source_descriptor(
        self, registry: ProviderRegistryPort, provider_id: str
    ) -> ProviderDescriptor | None:
        lookup = getattr(registry, "descriptor", None)
        if not callable(lookup):
            return None
        try:
            return cast("ProviderDescriptor | None", lookup(provider_id))
        except (KeyError, LookupError, ValueError):
            return None

    async def lookup_sources(self, context: ServiceRequestContext) -> LookupSourceDirectory:
        """List the enabled online sources that search surfaces may query.

        Discovery is registry-driven: a newly registered provider that declares
        the ``lookup_search`` capability appears here without editing the HTTP
        or UI layers.
        """

        with self.repositories.transaction() as tx:
            self._access(tx, context, "catalog.read")
        registry = self._capture_registry()
        items: list[LookupSourceView] = []
        for source in self._sources(registry):
            capabilities: frozenset[str] = getattr(source, "capabilities", frozenset())
            if getattr(source, "kind", "") != "online_api" or "lookup_search" not in capabilities:
                continue
            if not self._source_is_enabled(str(source.source_id), registry):
                continue
            descriptor = self._source_descriptor(registry, str(source.provider_id))
            policy = getattr(descriptor, "storage_policy", None)
            items.append(
                LookupSourceView(
                    source_id=str(source.source_id),
                    provider_id=str(source.provider_id),
                    label=str(getattr(source, "label", "") or source.provider_id),
                    priority=int(getattr(source, "priority", 100)),
                    media_types=tuple(str(value) for value in getattr(source, "media_types", ())),
                    entity_kinds=tuple(str(value) for value in getattr(source, "entity_kinds", ())),
                    catalog_persistence_allowed=bool(
                        getattr(policy, "catalog_persistence_allowed", False)
                    ),
                    attribution_text=str(getattr(policy, "attribution_text", "") or ""),
                    attribution_url=getattr(policy, "attribution_url", None),
                )
            )
        items.sort(key=lambda item: (item.priority, item.source_id))
        return LookupSourceDirectory(items=tuple(items), fetched_at=utc_now().isoformat())

    async def search_source(
        self,
        context: ServiceRequestContext,
        *,
        source_id: str,
        query: str,
        limit: int = 20,
        language: str | None = None,
    ) -> LookupSourceSearchResult:
        """Search one enabled online lookup source through the provider port."""

        query = query.strip()
        if not 1 <= len(query) <= 200:
            raise ServiceError("invalid_query")
        if not 1 <= limit <= MAX_SEARCH_LIMIT:
            raise ServiceError("invalid_limit")
        with self.repositories.transaction() as tx:
            self._access(tx, context, "catalog.read")
        registry = self._capture_registry()
        source = next(
            (
                candidate
                for candidate in self._sources(registry)
                if candidate.source_id == source_id
            ),
            None,
        )
        if source is None or "lookup_search" not in getattr(source, "capabilities", frozenset()):
            raise ServiceError("unknown_source")
        if not self._source_is_enabled(source_id, registry):
            raise ServiceError("provider_disabled")
        descriptor = self._source_descriptor(registry, str(source.provider_id))
        lookup = registry.lookup_source(source_id) or registry.lookup(str(source.provider_id))
        if lookup is None:
            raise ServiceError("provider_capability_unavailable")
        try:
            page = await lookup.search(
                ProviderSearchRequest(
                    query=query,
                    language=language,
                    limit=min(limit, int(getattr(descriptor, "max_results_per_page", limit))),
                    deadline_ms=int(getattr(descriptor, "default_timeout_ms", 2000)),
                )
            )
        except ProviderError as error:
            raise ServiceError(error.kind) from error
        policy = getattr(descriptor, "storage_policy", None)
        return LookupSourceSearchResult(
            source_id=source_id,
            provider_id=str(source.provider_id),
            query=query,
            items=tuple(
                _lookup_candidate(source_id, str(source.provider_id), item) for item in page.items
            ),
            next_cursor=page.next_cursor,
            partial=bool(page.partial),
            fetched_at=page.fetched_at or utc_now().isoformat(),
            source_updated_at=page.source_updated_at,
            catalog_persistence_allowed=bool(getattr(policy, "catalog_persistence_allowed", False)),
            attribution_text=str(getattr(policy, "attribution_text", "") or ""),
            attribution_url=getattr(policy, "attribution_url", None),
        )

    async def get_media(self, context: ServiceRequestContext, media_id: str) -> MediaDetails:
        return await self._get_media(context, media_id, registry=self._capture_registry())

    async def _get_media(
        self,
        context: ServiceRequestContext,
        media_id: str,
        *,
        registry: ProviderRegistryPort,
    ) -> MediaDetails:
        with self.repositories.transaction() as tx:
            self._access(tx, context, "catalog.read")
            owner = context.authorization_subject_ref or context.principal_id
            row = tx.get_visible_media(context.tenant_id, owner, media_id)
            resolved_from: str | None = None
            for _ in range(8):
                if row is None:
                    raise ServiceError("not_found")
                if row["lifecycle"] != "merged":
                    break
                resolved_from = resolved_from or str(row["media_id"])
                row = tx.get_visible_media(
                    context.tenant_id, owner, str(row["merged_into_media_id"])
                )
            if row is None:
                raise ServiceError("not_found")
            return self._details(tx, context, row, resolved_from, registry=registry)

    @staticmethod
    def _source_data_is_stale(details: MediaDetails, source_id: str, ttl_seconds: int) -> bool:
        stamps: list[datetime] = []
        for view in details.source_values:
            if view.source_id != source_id:
                continue
            parsed = parse_timestamp(view.fetched_at)
            if parsed is not None:
                stamps.append(parsed)
        if not stamps:
            return True
        return (utc_now() - max(stamps)).total_seconds() > ttl_seconds

    async def refresh_media_if_stale(
        self,
        context: ServiceRequestContext,
        media_id: str,
        *,
        policy: str = "auto",
        max_age_seconds: int | None = None,
    ) -> MediaDetails:
        """Best-effort read repair: refresh stale public metadata from an online source.

        Failed refreshes keep serving the stored values; user-owned fields are untouched.
        """
        if policy not in SEARCH_POLICIES:
            raise ServiceError("invalid_policy")
        registry = self._capture_registry()
        details = await self._get_media(context, media_id, registry=registry)
        if policy == "offline_only" or not details.external_refs:
            return details
        ref = details.external_refs[0]
        descriptor = registry.descriptor(ref.provider)
        if descriptor is None or "lookup_detail" not in descriptor.capabilities:
            return details
        if not descriptor.storage_policy.catalog_persistence_allowed:
            # Read repair may keep serving stored values but never persist for a
            # lookup-only source, so the provider call is skipped as well.
            return details
        source_id = self._source_for(ref.provider, "lookup_detail", registry=registry)
        lookup = registry.lookup_source(source_id) or registry.lookup(ref.provider)
        if lookup is None:
            return details
        ttl = max_age_seconds
        if ttl is None:
            ttl = self._source_ttls(registry).get(
                source_id, descriptor.storage_policy.cache_ttl_seconds
            )
        if ttl <= 0 or not self._source_data_is_stale(details, source_id, ttl):
            return details
        provider_ref = ProviderEntityRef(ref.provider, ref.entity_type, ref.external_id, ref.url)
        if not self._source_is_enabled(source_id, registry):
            return details
        try:
            entity = await lookup.get_entity(
                ProviderDetailRequest(
                    provider_ref,
                    language=None,
                    deadline_ms=descriptor.default_timeout_ms,
                )
            )
        except ProviderError:
            return details
        try:
            normalize_provider_entity(entity, descriptor)
        except ValueError:
            return details
        with self.repositories.transaction() as tx:
            self._access(tx, context, "catalog.read")
            owner = context.authorization_subject_ref or context.principal_id
            visible = tx.get_visible_media(context.tenant_id, owner, media_id)
            if visible is None:
                raise ServiceError("not_found")
            if str(visible["visibility"]) != "public":
                return details
            self._persist_entity(
                tx,
                descriptor,
                entity,
                source_id=source_id,
                import_id=None,
                existing_media_id=media_id,
                registry=registry,
            )
        return await self._get_media(context, media_id, registry=registry)

    async def get_relations(
        self, context: ServiceRequestContext, media_id: str
    ) -> tuple[RelationView, ...]:
        with self.repositories.transaction() as tx:
            self._access(tx, context, "catalog.read")
            owner = context.authorization_subject_ref or context.principal_id
            row = tx.get_visible_media(context.tenant_id, owner, media_id)
            if row is None:
                raise ServiceError("not_found")
            return self._relations(tx, context, str(row["media_id"]))

    async def resolve_external_ref(
        self, context: ServiceRequestContext, ref: ProviderEntityRef
    ) -> MediaSummary | None:
        """Internal read-only identity resolution used by the account-sync service."""
        with self.repositories.transaction() as tx:
            self._access(tx, context, "catalog.read")
            owner = context.authorization_subject_ref or context.principal_id
            row = tx.find_by_external_ref(ref.provider, ref.entity_type, ref.external_id)
            if row is None:
                return None
            visible = tx.get_visible_media(context.tenant_id, owner, str(row["media_id"]))
            return _summary_from_row(visible) if visible else None

    async def list_source_airings(
        self, context: ServiceRequestContext, media_id: str
    ) -> tuple[BroadcastSlotView, ...]:
        with self.repositories.transaction() as tx:
            self._access(tx, context, "catalog.read")
            owner = context.authorization_subject_ref or context.principal_id
            if tx.get_visible_media(context.tenant_id, owner, media_id) is None:
                raise ServiceError("not_found")
            rows = tx.list_broadcast_slots(media_id)
        return tuple(
            BroadcastSlotView(
                str(row["broadcast_id"]),
                str(row["media_id"]),
                str(row["episode_media_id"]) if row["episode_media_id"] else None,
                str(row["provider"]),
                str(row["slot_kind"]),
                _iso(row["starts_at"]),
                _iso(row["ends_at"]) if row["ends_at"] else None,
                row.get("timezone"),
                str(row["status"]),
            )
            for row in rows
        )

    async def link_external_ref(
        self, context: ServiceRequestContext, media_id: str, ref: ProviderEntityRef
    ) -> MediaDetails:
        registry = self._capture_registry()
        descriptor = registry.descriptor(ref.provider)
        if descriptor is None:
            raise ServiceError("unknown_provider")
        if not _valid_ref(ref):
            raise ServiceError("invalid_external_ref")
        _require_catalog_persistence(descriptor)
        with self.repositories.transaction() as tx:
            self._access(tx, context, "catalog.maintain")
            owner = context.authorization_subject_ref or context.principal_id
            media = tx.get_visible_media(context.tenant_id, owner, media_id)
            if media is None:
                raise ServiceError("not_found")
            if media["visibility"] != "public":
                raise ServiceError("private_media_cannot_hold_external_ref")
            existing = tx.get_external_ref(ref.provider, ref.entity_type, ref.external_id)
            if existing is not None:
                if str(existing["media_id"]) != str(media_id):
                    raise ServiceError("external_ref_conflict")
            else:
                try:
                    tx.attach_external_ref(
                        ref.provider,
                        ref.entity_type,
                        ref.external_id,
                        media_id,
                        url=ref.url,
                        observed_at=utc_now().isoformat(),
                        source_updated_at=None,
                    )
                except Exception as error:
                    raise ServiceError("external_ref_conflict") from error
        return await self._get_media(context, media_id, registry=registry)

    async def ensure_external_entity(
        self, context: ServiceRequestContext, ref: ProviderEntityRef, *, language: str | None = None
    ) -> MediaSummary:
        registry = self._capture_registry()
        with self.repositories.transaction() as tx:
            self._access(tx, context, "catalog.maintain")
            existing = tx.find_by_external_ref(ref.provider, ref.entity_type, ref.external_id)
            if existing is not None:
                return _summary_from_row(existing)
        descriptor = registry.descriptor(ref.provider)
        if descriptor is None or "lookup_detail" not in descriptor.capabilities:
            raise ServiceError("provider_capability_unavailable")
        _require_catalog_persistence(descriptor)
        source_id = self._source_for(ref.provider, "lookup_detail", registry=registry)
        lookup = registry.lookup_source(source_id) or registry.lookup(ref.provider)
        if lookup is None:
            raise ServiceError("provider_capability_unavailable")
        if not self._source_is_enabled(source_id, registry):
            raise ServiceError("provider_disabled")
        try:
            entity = await lookup.get_entity(
                ProviderDetailRequest(
                    ref, language=language, deadline_ms=descriptor.default_timeout_ms
                )
            )
        except ProviderError as error:
            raise ServiceError(error.kind) from error
        normalize_provider_entity(entity, descriptor)
        with self.repositories.transaction() as tx:
            self._access(tx, context, "catalog.maintain")
            result = self._persist_entity(
                tx,
                descriptor,
                entity,
                source_id=source_id,
                import_id=None,
                registry=registry,
            )
        return result[0]

    async def materialize_external_ref(
        self,
        context: ServiceRequestContext,
        ref: ProviderEntityRef,
        *,
        fallback_title: str | None = None,
        fallback_media_type: str | None = None,
        fallback_entity_kind: str = "work",
        language: str | None = None,
        resolve_provider: bool = True,
    ) -> MaterializationResult:
        """Trusted materialization entry point for user business actions.

        The caller is an authenticated application use case (collect a candidate,
        commit a collection import).  It only needs ``library.write`` on its own
        library: the identity comes from ``ref`` and the display metadata comes
        from the provider lookup, never from client-supplied titles.  A trusted
        snapshot title (``fallback_title``) may seed a minimal media when the
        online provider is unavailable; without it the materialization fails.

        ``resolve_provider=False`` skips the online detail lookup and materializes
        from the trusted snapshot metadata only.  Batch imports use it so a large
        collection does not spend one provider round-trip per item; the record is
        created ``partial`` and can be refreshed afterwards.
        """

        if not _valid_ref(ref):
            raise ServiceError("invalid_external_ref")
        fallback = (fallback_title or "").strip()
        if fallback and len(fallback) > 512:
            raise ServiceError("invalid_request")
        registry = self._capture_registry()
        descriptor = registry.descriptor(ref.provider)
        if descriptor is None:
            raise ServiceError("unknown_provider")
        _require_user_import(descriptor)
        source_id = self._source_for(ref.provider, "lookup_detail", registry=registry)
        lookup_sources = self._lookup_detail_sources(ref.provider, registry)
        if not lookup_sources and not self._source_is_enabled(source_id, registry):
            raise ServiceError("source_disabled")
        preferred_source_id = lookup_sources[0] if lookup_sources else source_id
        with self.repositories.transaction() as tx:
            self._access(tx, context, "library.write")
            existing = tx.find_by_external_ref(ref.provider, ref.entity_type, ref.external_id)
            if existing is not None:
                visible = tx.get_visible_media(
                    context.tenant_id,
                    context.authorization_subject_ref or context.principal_id,
                    str(existing["media_id"]),
                )
                if visible is None:
                    raise ServiceError("not_found")
                return MaterializationResult(
                    _summary_from_row(visible),
                    preferred_source_id,
                    False,
                    False,
                    "complete",
                )
        entity: ProviderEntity | None = None
        minimal = False
        first_error: ServiceError | None = None
        for candidate in lookup_sources if resolve_provider else ():
            candidate_lookup = registry.lookup_source(candidate)
            if candidate_lookup is None and candidate == preferred_source_id:
                candidate_lookup = registry.lookup(ref.provider)
            if candidate_lookup is None or not self._source_is_enabled(candidate, registry):
                continue
            try:
                entity = await candidate_lookup.get_entity(
                    ProviderDetailRequest(
                        ref, language=language, deadline_ms=descriptor.default_timeout_ms
                    )
                )
            except ProviderError as error:
                # An unavailable source (for example the public API being down)
                # falls through to the next enabled source instead of failing
                # materialization while a trusted Archive lookup exists.
                if first_error is None:
                    first_error = ServiceError(error.kind)
                entity = None
                continue
            source_id = candidate
            break
        if entity is None:
            if fallback:
                entity = self._minimal_entity(
                    ref, fallback, fallback_media_type, fallback_entity_kind
                )
                minimal = True
                source_id = preferred_source_id
            elif not resolve_provider:
                raise ServiceError("invalid_request")
            elif first_error is not None:
                raise first_error
            else:
                raise ServiceError("provider_capability_unavailable")
        try:
            normalize_provider_entity(entity, descriptor)
        except ValueError as error:
            if minimal:
                # A snapshot-only record the provider cannot describe is reported per
                # item instead of aborting a whole batch import.
                raise ServiceError("media_materialization_failed") from error
            raise
        try:
            with self.repositories.transaction() as tx:
                self._access(tx, context, "library.write")
                summary, created = self._persist_entity(
                    tx,
                    descriptor,
                    entity,
                    source_id=source_id,
                    import_id=None,
                    registry=registry,
                    explicit_import=True,
                )
        except ServiceError:
            raise
        except Exception as error:
            with self.repositories.transaction() as tx:
                self._access(tx, context, "library.write")
                concurrent = tx.find_by_external_ref(ref.provider, ref.entity_type, ref.external_id)
            if concurrent is None:
                raise ServiceError("media_materialization_failed") from error
            return MaterializationResult(
                _summary_from_row(concurrent), source_id, False, minimal, entity.completeness
            )
        return MaterializationResult(summary, source_id, created, minimal, entity.completeness)

    @staticmethod
    def _minimal_entity(
        ref: ProviderEntityRef,
        title: str,
        media_type: str | None,
        entity_kind: str,
    ) -> ProviderEntity:
        return ProviderEntity(
            ref=ref,
            media_type=media_type or "other",
            entity_kind=entity_kind,
            titles=(ProviderTitle(title, None, "primary", True),),
            completeness="partial",
        )

    async def refresh_media(self, context: ServiceRequestContext, media_id: str) -> MediaDetails:
        registry = self._capture_registry()
        with self.repositories.transaction() as tx:
            self._access(tx, context, "catalog.maintain")
            owner = context.authorization_subject_ref or context.principal_id
            media = tx.get_visible_media(context.tenant_id, owner, media_id)
            if media is None:
                raise ServiceError("not_found")
            refs = tx.list_external_refs(media_id)
        if not refs:
            raise ServiceError("external_ref_required")
        ref = ProviderEntityRef(
            str(refs[0]["provider"]), str(refs[0]["entity_type"]), str(refs[0]["external_id"])
        )
        descriptor = registry.descriptor(ref.provider)
        if descriptor is None or "lookup_detail" not in descriptor.capabilities:
            raise ServiceError("provider_capability_unavailable")
        _require_catalog_persistence(descriptor)
        source_id = self._source_for(ref.provider, "lookup_detail", registry=registry)
        lookup = registry.lookup_source(source_id) or registry.lookup(ref.provider)
        if lookup is None:
            raise ServiceError("provider_capability_unavailable")
        if not self._source_is_enabled(source_id, registry):
            raise ServiceError("provider_disabled")
        try:
            entity = await lookup.get_entity(
                ProviderDetailRequest(ref, deadline_ms=descriptor.default_timeout_ms)
            )
        except ProviderError as error:
            raise ServiceError(error.kind) from error
        normalize_provider_entity(entity, descriptor)
        with self.repositories.transaction() as tx:
            self._access(tx, context, "catalog.maintain")
            self._persist_entity(
                tx,
                descriptor,
                entity,
                source_id=source_id,
                import_id=None,
                existing_media_id=media_id,
                registry=registry,
            )
        return await self._get_media(context, media_id, registry=registry)

    async def backfill_missing_covers(
        self, context: ServiceRequestContext, *, limit: int = MAX_COVER_BACKFILL
    ) -> CoverBackfillResult:
        """Fetch covers for the current user's Library items that are missing one.

        Only owned items that already carry an external ref are considered, and
        only a provider-supplied cover URL is stored. Each item refreshes in its
        own transaction, so a provider failure cannot leave partial rows behind.
        """
        if not 1 <= limit <= MAX_COVER_BACKFILL:
            raise ServiceError("invalid_arguments")
        owner = context.authorization_subject_ref
        if not owner:
            raise ServiceError("permission_denied")
        registry = self._capture_registry()
        with self.repositories.transaction() as tx:
            check_context_access(
                tx,
                context,
                tenant_id=context.tenant_id,
                owner_id=owner,
                scope="library.write",
            )
            media_ids = tx.list_library_items_missing_covers(context.tenant_id, owner, limit)
        checked = 0
        refreshed = 0
        failed = 0
        for media_id in media_ids:
            checked += 1
            try:
                if await self._refresh_cover(context, media_id, owner=owner, registry=registry):
                    refreshed += 1
            except ServiceError:
                failed += 1
        with self.repositories.transaction() as tx:
            check_context_access(
                tx,
                context,
                tenant_id=context.tenant_id,
                owner_id=owner,
                scope="library.write",
            )
            remaining = tx.count_library_items_missing_covers(context.tenant_id, owner)
        return CoverBackfillResult(checked, refreshed, failed, remaining)

    async def _refresh_cover(
        self,
        context: ServiceRequestContext,
        media_id: str,
        *,
        owner: str,
        registry: ProviderRegistryPort,
    ) -> bool:
        with self.repositories.transaction() as tx:
            self._check_cover_access(tx, context, owner)
            refs = tx.list_external_refs(media_id)
        if not refs:
            return False
        ref = ProviderEntityRef(
            str(refs[0]["provider"]), str(refs[0]["entity_type"]), str(refs[0]["external_id"])
        )
        descriptor = registry.descriptor(ref.provider)
        if descriptor is None or "lookup_detail" not in descriptor.capabilities:
            return False
        if not descriptor.storage_policy.catalog_persistence_allowed:
            return False
        source_id = self._source_for(ref.provider, "lookup_detail", registry=registry)
        lookup = registry.lookup_source(source_id) or registry.lookup(ref.provider)
        if lookup is None or not self._source_is_enabled(source_id, registry):
            return False
        try:
            entity = await lookup.get_entity(
                ProviderDetailRequest(ref, deadline_ms=descriptor.default_timeout_ms)
            )
            normalize_provider_entity(entity, descriptor)
        except ProviderError as error:
            raise ServiceError(error.kind) from error
        except ValueError as error:
            raise ServiceError("provider_entity_invalid") from error
        if not any(image.image_kind in COVER_IMAGE_KINDS for image in entity.images):
            return False
        with self.repositories.transaction() as tx:
            self._check_cover_access(tx, context, owner)
            self._persist_entity(
                tx,
                descriptor,
                entity,
                source_id=source_id,
                import_id=None,
                existing_media_id=media_id,
                registry=registry,
            )
            stored = tx.list_cover_images_batch((media_id,))
        return bool(stored.get(media_id))

    @staticmethod
    def _check_cover_access(tx: Any, context: ServiceRequestContext, owner: str) -> None:
        check_context_access(
            tx,
            context,
            tenant_id=context.tenant_id,
            owner_id=owner,
            scope="library.write",
        )

    async def import_entities(
        self,
        context: ServiceRequestContext,
        *,
        provider_id: str,
        snapshot_version: str,
        entities: list[ProviderEntity],
        checksum: str | None = None,
        source_id: str | None = None,
    ) -> ImportResult:
        registry = self._capture_registry()
        descriptor = registry.descriptor(provider_id)
        if descriptor is None:
            raise ServiceError("unknown_provider")
        _require_catalog_persistence(descriptor)
        if "catalog_import" not in descriptor.capabilities:
            raise ServiceError("provider_capability_unavailable")
        resolved_source = source_id or self._source_for(
            provider_id, "catalog_import", registry=registry
        )
        for entity in entities:
            normalize_provider_entity(entity, descriptor)
        import_id = str(uuid4())
        now = utc_now().isoformat()
        with self.repositories.transaction() as tx:
            self._access(tx, context, "catalog.maintain")
            tx.create_import(
                import_id,
                provider_id,
                snapshot_version,
                record_count=len(entities),
                checksum=checksum,
                now=now,
            )
            for entity in entities:
                tx.add_staging_record(
                    import_id,
                    entity.ref.entity_type,
                    entity.ref.external_id,
                    _serialize_entity(entity),
                )
        try:
            with self.repositories.transaction() as tx:
                self._access(tx, context, "catalog.maintain")
                staged = tx.list_staging_records(import_id)
                decoded = [_deserialize_entity(row["payload"]) for row in staged]
                created = 0
                updated = 0
                media_ids: dict[tuple[str, str, str], str] = {}
                for entity in decoded:
                    summary, was_created = self._persist_entity(
                        tx,
                        descriptor,
                        entity,
                        source_id=resolved_source,
                        import_id=import_id,
                        registry=registry,
                    )
                    media_ids[entity.ref.key()] = summary.media_id
                    if was_created:
                        created += 1
                    else:
                        updated += 1
                relations = self._persist_relations(tx, descriptor, decoded, media_ids)
                slots = self._persist_airings(tx, descriptor, decoded, media_ids)
                tx.supersede_active_imports(provider_id, import_id, utc_now().isoformat())
                tx.set_import_status(import_id, "active", now=utc_now().isoformat())
        except ServiceError:
            with self.repositories.transaction() as tx:
                self._access(tx, context, "catalog.maintain")
                tx.set_import_status(
                    import_id, "failed", error_code="import_failed", now=utc_now().isoformat()
                )
            raise
        except Exception as error:
            with self.repositories.transaction() as tx:
                self._access(tx, context, "catalog.maintain")
                tx.set_import_status(
                    import_id, "failed", error_code="import_failed", now=utc_now().isoformat()
                )
            raise ServiceError("import_failed") from error
        return ImportResult(
            import_id=import_id,
            provider=provider_id,
            snapshot_version=snapshot_version,
            status="active",
            record_count=len(decoded),
            created_media=created,
            updated_media=updated,
            relations=relations,
            broadcast_slots=slots,
        )

    def _details(
        self,
        tx: Any,
        context: ServiceRequestContext,
        row: dict[str, Any],
        resolved_from: str | None,
        *,
        registry: ProviderRegistryPort,
    ) -> MediaDetails:
        media_id = str(row["media_id"])
        owner = context.authorization_subject_ref or context.principal_id
        images = tx.list_images(media_id)
        cover_url = cover_url_from_rows(images)
        ratings_rows = tx.list_ratings(media_id)
        community_rating = community_rating_from_rows(ratings_rows)
        library_row = tx.get_library_item(context.tenant_id, owner, media_id)
        library_item: LibraryItem | None = None
        if library_row is not None:
            library_item = library_item_from_row(
                library_row,
                tuple(
                    tx.get_library_item_tags(
                        context.tenant_id, owner, str(library_row["library_item_id"])
                    )
                ),
                cover_url=cover_url,
                progress=summarize_progress_rows(
                    tx.list_progress(context.tenant_id, owner, media_id)
                ),
                community_rating=community_rating,
            )
        return MediaDetails(
            media=_summary_from_row(row),
            titles=tuple(
                TitleView(
                    str(title["title"]),
                    title.get("language") or None,
                    str(title["title_type"]),
                    bool(title["is_primary"]),
                    str(title["source"]),
                    _iso(title["source_updated_at"]) if title["source_updated_at"] else None,
                    _iso(title["updated_at"]),
                )
                for title in tx.list_titles(media_id)
            ),
            external_refs=tuple(
                ExternalRefView(
                    str(ref["provider"]),
                    str(ref["entity_type"]),
                    str(ref["external_id"]),
                    ref.get("external_url"),
                )
                for ref in tx.list_external_refs(media_id)
            ),
            source_values=tuple(
                SourceValueView(
                    str(value["provider"]),
                    str(value["field_name"]),
                    value["value"],
                    str(value["value_type"]),
                    _iso(value["fetched_at"]),
                    _iso(value["source_updated_at"]) if value["source_updated_at"] else None,
                    str(value.get("completeness", "complete")),
                    str(value.get("source_id", "")),
                )
                for value in tx.list_source_values(media_id)
            ),
            ratings=tuple(
                RatingView(
                    str(rating["provider"]),
                    float(rating["score"]),
                    float(rating["scale_min"]),
                    float(rating["scale_max"]),
                    int(rating["vote_count"]) if rating["vote_count"] is not None else None,
                    _iso(rating["fetched_at"]),
                    _iso(rating["source_updated_at"]) if rating["source_updated_at"] else None,
                    str(rating.get("source_id", "")),
                )
                for rating in ratings_rows
            ),
            images=tuple(
                ImageView(
                    str(image["provider"]),
                    str(image["image_kind"]),
                    str(image["url"]),
                    _iso(image["fetched_at"]),
                    str(image.get("source_id", "")),
                )
                for image in images
            ),
            relations=self._relations(tx, context, media_id),
            library_item_id=(
                str(library_row["library_item_id"]) if library_row is not None else None
            ),
            resolved_from_media_id=resolved_from,
            resolved_fields=self._resolved_fields(tx, media_id, registry=registry),
            cover_url=cover_url,
            library_item=library_item,
        )

    def _relations(
        self, tx: Any, context: ServiceRequestContext, media_id: str
    ) -> tuple[RelationView, ...]:
        owner = context.authorization_subject_ref or context.principal_id
        return tuple(
            RelationView(
                str(relation["relation_type"]),
                str(relation["direction"]),
                MediaSummary(
                    str(relation["media_id"]),
                    str(relation["media_type"]),
                    str(relation["entity_kind"]),
                    str(relation["canonical_title"]),
                    relation.get("original_language"),
                    relation.get("release_year"),
                    str(relation.get("visibility")) == "private",
                    relation.get("canonical_title_source"),
                ),
                int(relation["ordinal"]) if relation["ordinal"] is not None else None,
            )
            for relation in tx.list_relations(media_id, tenant_id=context.tenant_id, owner_id=owner)
        )

    def _persist_entity(
        self,
        tx: Any,
        descriptor: ProviderDescriptor,
        entity: ProviderEntity,
        *,
        source_id: str,
        import_id: str | None,
        registry: ProviderRegistryPort,
        existing_media_id: str | None = None,
        explicit_import: bool = False,
    ) -> tuple[MediaSummary, bool]:
        # Shared persistence entry: a caller that missed an early gate must not be
        # able to write catalog data for a lookup-only provider.
        _require_catalog_persistence(descriptor, explicit_import=explicit_import)
        now = utc_now().isoformat()
        primary = _first_title(entity.titles)
        language = primary.language
        release_year = _release_year(entity)
        existing = None
        if existing_media_id:
            existing = tx.get_media(existing_media_id)
        if existing is None:
            existing = tx.find_by_external_ref(
                entity.ref.provider, entity.ref.entity_type, entity.ref.external_id
            )
        created = existing is None
        if existing is None:
            media_id = str(uuid4())
            tx.create_public_media(
                media_id,
                entity.media_type,
                entity.entity_kind,
                primary.title.strip(),
                source_id,
                original_language=language,
                release_year=release_year,
                now=now,
            )
            tx.attach_external_ref(
                entity.ref.provider,
                entity.ref.entity_type,
                entity.ref.external_id,
                media_id,
                url=entity.ref.url,
                observed_at=now,
                source_updated_at=entity.source_updated_at,
            )
        else:
            media_id = str(existing["media_id"])
        tx.clear_primary_titles(media_id, source_id)
        for index, title in enumerate(entity.titles):
            tx.upsert_title(
                str(uuid4()),
                media_id,
                title=title.title.strip(),
                title_type=title.title_type,
                language=title.language or "",
                normalized_title=normalize_catalog_title(title.title),
                source=source_id,
                source_updated_at=entity.source_updated_at,
                is_primary=title.is_primary or index == 0,
                now=now,
            )
        self._recompute_display(
            tx,
            media_id,
            registry=registry,
            now=now,
            original_language_hint=language,
            release_year_hint=release_year,
        )
        policy = descriptor.storage_policy
        for field_name, value in entity.fields.items():
            if not policy.allows_field(field_name):
                continue
            tx.upsert_source_value(
                media_id,
                source_id,
                field_name,
                value.value,
                value.value_type,
                provider=entity.ref.provider,
                fetched_at=now,
                source_updated_at=value.source_updated_at,
                storage_policy_ref=policy.policy_id,
                completeness=entity.completeness,
            )
        if policy.persist_ratings:
            for rating in entity.ratings:
                tx.upsert_rating(
                    media_id,
                    source_id,
                    provider=entity.ref.provider,
                    score=rating.score,
                    scale_min=rating.scale_min,
                    scale_max=rating.scale_max,
                    vote_count=rating.vote_count,
                    fetched_at=now,
                    source_updated_at=rating.source_updated_at,
                    storage_policy_ref=policy.policy_id,
                )
        if policy.persist_images:
            for image in entity.images:
                tx.upsert_image(
                    media_id,
                    source_id,
                    image.image_kind,
                    image.url,
                    provider=entity.ref.provider,
                    fetched_at=now,
                    source_updated_at=None,
                    storage_policy_ref=policy.policy_id,
                )
        row = tx.get_media(media_id)
        if row is None:
            raise ServiceError("storage_unavailable")
        return _summary_from_row(row), created

    def _recompute_display(
        self,
        tx: Any,
        media_id: str,
        *,
        registry: ProviderRegistryPort,
        now: str,
        original_language_hint: str | None = None,
        release_year_hint: int | None = None,
    ) -> None:
        row = tx.get_media(media_id)
        if row is None:
            return
        chosen = resolve_title(
            tx.list_titles(media_id), priorities=self._source_priorities(registry)
        )
        if chosen is None:
            return
        canonical_title = str(chosen["title"])
        canonical_source = str(chosen["source"])
        original_language = (
            chosen.get("language") or original_language_hint or row.get("original_language")
        )
        release_year = (
            release_year_hint if release_year_hint is not None else row.get("release_year")
        )
        if (
            canonical_title != row["canonical_title"]
            or canonical_source != row.get("canonical_title_source")
            or original_language != row.get("original_language")
            or release_year != row.get("release_year")
        ):
            tx.update_media(
                media_id,
                canonical_title=canonical_title,
                canonical_title_source=canonical_source,
                original_language=original_language,
                release_year=release_year,
                now=now,
            )

    def _persist_relations(
        self,
        tx: Any,
        descriptor: ProviderDescriptor,
        entities: list[ProviderEntity],
        media_ids: dict[tuple[str, str, str], str],
    ) -> int:
        count = 0
        for entity in entities:
            source_id = media_ids[entity.ref.key()]
            for relation in entity.relations:
                target_id = media_ids.get(relation.target_ref.key())
                if target_id is None:
                    target = tx.find_by_external_ref(
                        relation.target_ref.provider,
                        relation.target_ref.entity_type,
                        relation.target_ref.external_id,
                    )
                    target_id = str(target["media_id"]) if target else None
                if target_id is None:
                    continue
                try:
                    tx.create_media_relation(
                        str(uuid4()),
                        relation.relation_type,
                        source_id,
                        target_id,
                        descriptor.provider_id,
                        utc_now().isoformat(),
                    )
                except ValueError:
                    continue
                count += 1
        return count

    def _persist_airings(
        self,
        tx: Any,
        descriptor: ProviderDescriptor,
        entities: list[ProviderEntity],
        media_ids: dict[tuple[str, str, str], str],
    ) -> int:
        count = 0
        for entity in entities:
            media_id = media_ids[entity.ref.key()]
            for airing in entity.airings:
                episode_id = None
                if airing.episode_ref is not None:
                    episode_id = media_ids.get(airing.episode_ref.key())
                    if episode_id is None:
                        episode = tx.find_by_external_ref(
                            airing.episode_ref.provider,
                            airing.episode_ref.entity_type,
                            airing.episode_ref.external_id,
                        )
                        episode_id = str(episode["media_id"]) if episode else None
                tx.replace_broadcast_slot(
                    str(uuid4()),
                    media_id,
                    episode_id,
                    provider=descriptor.provider_id,
                    external_slot_id=airing.external_slot_id,
                    slot_kind=airing.slot_kind,
                    starts_at=airing.starts_at,
                    ends_at=airing.ends_at,
                    timezone=airing.timezone,
                    status=airing.status,
                    fetched_at=utc_now().isoformat(),
                    source_updated_at=airing.source_updated_at,
                )
                count += 1
        return count


def _require_catalog_persistence(
    descriptor: ProviderDescriptor, *, explicit_import: bool = False
) -> None:
    """Reject automatic catalog writes for a lookup-only provider.

    ``explicit_import=True`` lets a trusted user action (explicit external-reference
    materialization or media collection) persist a single work even when automatic
    catalog writes are disabled, but only when the storage policy allows it.
    """

    policy = descriptor.storage_policy
    if policy.catalog_persistence_allowed:
        return
    if explicit_import and policy.explicit_import_allowed:
        return
    raise ServiceError("storage_policy_blocked")


def _require_user_import(descriptor: ProviderDescriptor) -> None:
    """Allow the trusted user import path for providers that opted in."""

    policy = descriptor.storage_policy
    if policy.catalog_persistence_allowed or policy.explicit_import_allowed:
        return
    raise ServiceError("storage_policy_blocked")


def _valid_ref(ref: ProviderEntityRef) -> bool:
    return (
        1 <= len(ref.provider) <= 64
        and 1 <= len(ref.entity_type) <= 64
        and 1 <= len(ref.external_id) <= 256
    )


def _validate_search_item(item: ProviderSearchItem, descriptor: ProviderDescriptor) -> None:
    if item.ref.provider != descriptor.provider_id:
        raise ProviderError("invalid_response")
    if not descriptor.supports(item.media_type, item.entity_kind, item.language):
        raise ProviderError("invalid_response")
    if not item.titles:
        raise ProviderError("invalid_response")
    if any(not title.title.strip() or len(title.title) > 512 for title in item.titles):
        raise ProviderError("invalid_response")


def _release_year(entity: ProviderEntity) -> int | None:
    value = entity.fields.get("release_year")
    if value is None:
        return None
    raw = value.value
    if isinstance(raw, int) and 1800 <= raw <= 2200:
        return raw
    return None
