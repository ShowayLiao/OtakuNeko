from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

ProviderCapability = Literal[
    "lookup_search", "lookup_detail", "catalog_import", "account_connector"
]
SourceKind = Literal["online_api", "offline_archive"]
SourceAuthKind = Literal["none", "account"]
AccountSourceCapability = Literal[
    "account.identity.read", "collection.read", "progress.read", "collection.write"
]
_ACCOUNT_SOURCE_CAPABILITIES = frozenset(
    {"account.identity.read", "collection.read", "progress.read", "collection.write"}
)
Completeness = Literal["complete", "partial"]
FieldType = Literal["string", "integer", "number", "boolean", "date", "string_list"]


class ProviderError(Exception):
    """A bounded, safe provider failure. Never carries a raw provider payload."""

    def __init__(
        self,
        kind: Literal[
            "unavailable",
            "timeout",
            "rate_limited",
            "unauthorized",
            "not_found",
            "invalid_response",
            "proxy_error",
            "unsupported",
            "storage_policy_blocked",
            "source_disabled",
        ],
        *,
        retry_after_seconds: float | None = None,
    ) -> None:
        super().__init__(kind)
        self.kind = kind
        self.retry_after_seconds = retry_after_seconds


@dataclass(frozen=True, slots=True)
class StoragePolicy:
    """What a provider's data may be persisted for.

    ``catalog_persistence_allowed`` is the master gate for automatic/background
    catalog writes: a provider with it set to ``False`` may still be queried for
    lookups, but must never materialize media on search, bind external references,
    refresh media, import entities or write catalog maintenance data.

    ``explicit_import_allowed`` additionally allows *trusted user actions* -- the
    explicit external-reference materialization and media collection use cases --
    to create a local media row from a provider lookup. It never authorizes search
    results to be persisted, automatic refreshes or cover backfills to write, and
    it is ignored when ``catalog_persistence_allowed`` is ``True``.
    """

    policy_id: str
    persist_normalized_fields: bool
    allowed_field_names: frozenset[str]
    catalog_persistence_allowed: bool = True
    explicit_import_allowed: bool = False
    persist_ratings: bool = False
    persist_images: bool = False
    cache_ttl_seconds: int = 0
    max_retention_days: int | None = None
    attribution_text: str = ""
    attribution_url: str | None = None

    def allows_field(self, field_name: str) -> bool:
        return self.persist_normalized_fields and field_name in self.allowed_field_names


@dataclass(frozen=True, slots=True)
class SourceDescriptor:
    """One concrete way of obtaining data for a provider (identity stays provider-level).

    A provider owns external identity; a source is a query/data-acquisition surface.
    ``source_id`` is a stable code-level identifier such as ``bangumi.api`` or
    ``bangumi.archive`` and is persisted as provenance/provenance dimension only.
    """

    source_id: str
    provider_id: str
    kind: SourceKind
    capabilities: frozenset[str]
    media_types: frozenset[str]
    entity_kinds: frozenset[str]
    priority: int = 100
    default_ttl_seconds: int = 86_400
    enabled_by_default: bool = True
    label: str = ""
    auth_kind: SourceAuthKind = "none"
    account_capabilities: tuple[AccountSourceCapability, ...] = ()

    def __post_init__(self) -> None:
        if not self.source_id or len(self.source_id) > 128:
            raise ValueError("source_id must be 1-128 characters")
        if not self.source_id.startswith(f"{self.provider_id}."):
            raise ValueError("source_id must be namespaced by its provider")
        if self.auth_kind not in {"none", "account"}:
            raise ValueError("source auth_kind must be 'none' or 'account'")
        unsupported = self.capabilities - {"lookup_search", "lookup_detail", "catalog_import"}
        if unsupported:
            raise ValueError(f"source declares unsupported capabilities: {sorted(unsupported)}")
        if self.auth_kind == "account":
            if not self.account_capabilities:
                raise ValueError("account source must declare at least one account capability")
            if len(set(self.account_capabilities)) != len(self.account_capabilities):
                raise ValueError("account source declares duplicate account capabilities")
            unsupported_account = (
                frozenset(self.account_capabilities) - _ACCOUNT_SOURCE_CAPABILITIES
            )
            if unsupported_account:
                raise ValueError(
                    f"source declares unsupported account capabilities: "
                    f"{sorted(unsupported_account)}"
                )
            if self.capabilities:
                raise ValueError("account source must not declare data-acquisition capabilities")
        else:
            if self.account_capabilities:
                raise ValueError("only account sources may declare account capabilities")
            if not self.capabilities:
                raise ValueError("source must declare at least one capability")
        if self.priority < 0 or self.priority > 1000:
            raise ValueError("source priority must be within 0-1000")
        if self.default_ttl_seconds < 0:
            raise ValueError("source ttl must be non-negative")

    def supports(self, media_types: frozenset[str], entity_kinds: frozenset[str]) -> bool:
        if media_types and not (self.media_types & media_types):
            return False
        return not (entity_kinds and not (self.entity_kinds & entity_kinds))

    def can(self, capability: str) -> bool:
        return capability in self.capabilities


@dataclass(frozen=True, slots=True)
class ProviderDescriptor:
    provider_id: str
    provider_version: str
    media_types: frozenset[str]
    entity_kinds: frozenset[str]
    languages: frozenset[str]
    capabilities: frozenset[str]
    auth_kind: Literal["none", "api_key", "oauth_user"]
    storage_policy: StoragePolicy
    default_timeout_ms: int = 2000
    max_results_per_page: int = 20
    enabled_by_default: bool = False
    min_account_scopes: tuple[str, ...] = ()

    def supports(self, media_type: str, entity_kind: str, language: str | None) -> bool:
        if media_type not in self.media_types or entity_kind not in self.entity_kinds:
            return False
        return not language or not self.languages or language in self.languages


@dataclass(frozen=True, slots=True)
class ProviderEntityRef:
    provider: str
    entity_type: str
    external_id: str
    url: str | None = None

    def key(self) -> tuple[str, str, str]:
        return self.provider, self.entity_type, self.external_id


@dataclass(frozen=True, slots=True)
class ProviderTitle:
    title: str
    language: str | None = None
    title_type: str = "primary"
    is_primary: bool = False


@dataclass(frozen=True, slots=True)
class ProviderField:
    value: Any
    value_type: FieldType
    source_updated_at: str | None = None


@dataclass(frozen=True, slots=True)
class ProviderRating:
    score: float
    scale_min: float = 0.0
    scale_max: float = 10.0
    vote_count: int | None = None
    source_updated_at: str | None = None


@dataclass(frozen=True, slots=True)
class ProviderImage:
    image_kind: Literal["poster", "backdrop", "cover", "thumbnail"]
    url: str


@dataclass(frozen=True, slots=True)
class ProviderRelation:
    relation_type: str
    target_ref: ProviderEntityRef
    ordinal: int | None = None


@dataclass(frozen=True, slots=True)
class ProviderAiring:
    external_slot_id: str
    slot_kind: Literal["airing", "release"]
    starts_at: str
    ends_at: str | None = None
    timezone: str | None = None
    status: Literal["scheduled", "aired", "cancelled"] = "scheduled"
    episode_ref: ProviderEntityRef | None = None
    source_updated_at: str | None = None


@dataclass(frozen=True, slots=True)
class ProviderEntity:
    ref: ProviderEntityRef
    media_type: str
    entity_kind: str
    titles: tuple[ProviderTitle, ...]
    fields: Mapping[str, ProviderField] = field(default_factory=dict)
    ratings: tuple[ProviderRating, ...] = ()
    images: tuple[ProviderImage, ...] = ()
    relations: tuple[ProviderRelation, ...] = ()
    airings: tuple[ProviderAiring, ...] = ()
    source_updated_at: str | None = None
    completeness: Completeness = "complete"


@dataclass(frozen=True, slots=True)
class ProviderSearchRequest:
    query: str
    media_types: frozenset[str] = frozenset()
    entity_kinds: frozenset[str] = frozenset()
    language: str | None = None
    limit: int = 20
    cursor: str | None = None
    deadline_ms: int = 2000


@dataclass(frozen=True, slots=True)
class ProviderSearchItem:
    ref: ProviderEntityRef
    media_type: str
    entity_kind: str
    titles: tuple[ProviderTitle, ...]
    language: str | None = None
    release_year: int | None = None
    score: float | None = None
    cover_url: str | None = None


@dataclass(frozen=True, slots=True)
class ProviderSearchPage:
    items: tuple[ProviderSearchItem, ...]
    next_cursor: str | None = None
    partial: bool = False
    fetched_at: str = ""
    source_updated_at: str | None = None


@dataclass(frozen=True, slots=True)
class ProviderDetailRequest:
    ref: ProviderEntityRef
    language: str | None = None
    deadline_ms: int = 2000


@dataclass(frozen=True, slots=True)
class ProviderImportManifest:
    provider: str
    snapshot_version: str
    checksum: str | None = None
    record_count_estimate: int | None = None


class CatalogLookup(Protocol):
    async def search(self, request: ProviderSearchRequest) -> ProviderSearchPage: ...

    async def get_entity(self, request: ProviderDetailRequest) -> ProviderEntity: ...


class CatalogImport(Protocol):
    def manifest(self) -> ProviderImportManifest: ...

    def read(self) -> AsyncIterator[ProviderEntity]: ...


class SourceRegistration:
    """A enabled-by-default SourceDescriptor plus its concrete lookup/importer."""

    def __init__(
        self,
        source: SourceDescriptor,
        *,
        lookup: CatalogLookup | None = None,
        importer: CatalogImport | None = None,
    ) -> None:
        needs_lookup = bool({"lookup_search", "lookup_detail"} & source.capabilities)
        if needs_lookup and lookup is None:
            raise ValueError(f"source {source.source_id} declares lookup without an implementation")
        if "catalog_import" in source.capabilities and importer is None:
            raise ValueError(f"source {source.source_id} declares import without an implementation")
        self.source = source
        self.lookup = lookup
        self.importer = importer


def default_sources_for(
    descriptor: ProviderDescriptor,
    *,
    lookup: CatalogLookup | None,
    importer: CatalogImport | None,
    default_ttl_seconds: int | None = None,
) -> tuple[SourceRegistration, ...]:
    """Derive one api + one archive source for legacy single-lookup providers."""
    ttl = (
        default_ttl_seconds
        if default_ttl_seconds is not None
        else descriptor.storage_policy.cache_ttl_seconds
    )
    sources: list[SourceRegistration] = []
    lookup_capabilities = descriptor.capabilities & {"lookup_search", "lookup_detail"}
    if lookup is not None and lookup_capabilities:
        sources.append(
            SourceRegistration(
                SourceDescriptor(
                    source_id=f"{descriptor.provider_id}.api",
                    provider_id=descriptor.provider_id,
                    kind="online_api",
                    capabilities=frozenset(lookup_capabilities),
                    media_types=descriptor.media_types,
                    entity_kinds=descriptor.entity_kinds,
                    priority=100,
                    default_ttl_seconds=max(ttl, 0),
                    label="online api",
                ),
                lookup=lookup,
            )
        )
    if importer is not None:
        sources.append(
            SourceRegistration(
                SourceDescriptor(
                    source_id=f"{descriptor.provider_id}.archive",
                    provider_id=descriptor.provider_id,
                    kind="offline_archive",
                    capabilities=frozenset({"catalog_import"}),
                    media_types=descriptor.media_types,
                    entity_kinds=descriptor.entity_kinds,
                    priority=200,
                    default_ttl_seconds=max(ttl, 0),
                    label="offline archive",
                ),
                importer=importer,
            )
        )
    return tuple(sources)


class ProviderRegistration:
    """An explicit, validated provider composition; absent capabilities stay None."""

    def __init__(
        self,
        descriptor: ProviderDescriptor,
        *,
        lookup: CatalogLookup | None = None,
        importer: CatalogImport | None = None,
        account_connector: object | None = None,
        sources: tuple[SourceRegistration, ...] | None = None,
    ) -> None:
        missing: list[str] = []
        if "lookup_search" in descriptor.capabilities and lookup is None and not sources:
            missing.append("lookup_search")
        if "lookup_detail" in descriptor.capabilities and lookup is None and not sources:
            missing.append("lookup_detail")
        if "catalog_import" in descriptor.capabilities and importer is None and not sources:
            missing.append("catalog_import")
        if "account_connector" in descriptor.capabilities and account_connector is None:
            missing.append("account_connector")
        if missing:
            raise ValueError(
                f"provider {descriptor.provider_id} declares capabilities without implementations: "
                f"{', '.join(missing)}"
            )
        resolved = (
            sources
            if sources is not None
            else default_sources_for(descriptor, lookup=lookup, importer=importer)
        )
        seen: set[str] = set()
        for registration in resolved:
            if registration.source.provider_id != descriptor.provider_id:
                raise ValueError("source registration belongs to another provider")
            if registration.source.source_id in seen:
                raise ValueError(f"duplicate source: {registration.source.source_id}")
            if registration.source.auth_kind == "account" and account_connector is None:
                raise ValueError(
                    f"source {registration.source.source_id} requires an account connector"
                )
            if registration.source.auth_kind == "account" and (
                registration.lookup is not None or registration.importer is not None
            ):
                raise ValueError(
                    f"account source {registration.source.source_id} must not bind a lookup"
                )
            seen.add(registration.source.source_id)
        self.descriptor = descriptor
        self.sources = tuple(resolved)
        lookup = (
            lookup
            if lookup is not None
            else next((item.lookup for item in self.sources if item.lookup is not None), None)
        )
        importer = (
            importer
            if importer is not None
            else next((item.importer for item in self.sources if item.importer is not None), None)
        )
        self.lookup = lookup
        self.importer = importer
        self.account_connector = account_connector

    def with_sources(self, extra: tuple[SourceRegistration, ...]) -> ProviderRegistration:
        merged = {registration.source.source_id: registration for registration in self.sources}
        for incoming in extra:
            existing = merged.get(incoming.source.source_id)
            if existing is None:
                merged[incoming.source.source_id] = incoming
                continue
            merged[incoming.source.source_id] = SourceRegistration(
                incoming.source,
                lookup=incoming.lookup if incoming.lookup is not None else existing.lookup,
                importer=incoming.importer if incoming.importer is not None else existing.importer,
            )
        return ProviderRegistration(
            self.descriptor,
            lookup=self.lookup,
            importer=self.importer,
            account_connector=self.account_connector,
            sources=tuple(merged.values()),
        )


class ProviderRegistryPort(Protocol):
    def enabled_descriptors(self) -> tuple[ProviderDescriptor, ...]: ...

    def select(
        self,
        *,
        media_types: frozenset[str] = frozenset(),
        entity_kinds: frozenset[str] = frozenset(),
        language: str | None = None,
        provider_ids: tuple[str, ...] | None = None,
    ) -> tuple[ProviderDescriptor, ...]: ...

    def enabled_sources(
        self,
        *,
        media_types: frozenset[str] = frozenset(),
        entity_kinds: frozenset[str] = frozenset(),
        provider_ids: tuple[str, ...] | None = None,
        kinds: frozenset[str] = frozenset(),
        capability: str | None = None,
    ) -> tuple[SourceDescriptor, ...]: ...

    def descriptor(self, provider_id: str) -> ProviderDescriptor | None: ...

    def source(self, source_id: str) -> SourceDescriptor | None: ...

    def lookup(self, provider_id: str) -> CatalogLookup | None: ...

    def lookup_source(self, source_id: str) -> CatalogLookup | None: ...

    def importer(self, provider_id: str) -> CatalogImport | None: ...


def normalize_provider_entity(entity: ProviderEntity, descriptor: ProviderDescriptor) -> None:
    """Validate adapter output before it reaches a database transaction."""
    if entity.ref.provider != descriptor.provider_id:
        raise ValueError("provider entity ref does not match descriptor")
    if not entity.ref.external_id or len(entity.ref.external_id) > 256:
        raise ValueError("invalid provider external id")
    if not descriptor.supports(entity.media_type, entity.entity_kind, None):
        raise ValueError("provider entity type is not declared by the descriptor")
    if not entity.titles:
        raise ValueError("provider entity requires at least one title")
    if len(entity.titles) > 32 or len(entity.fields) > 64:
        raise ValueError("provider entity exceeds field/title bounds")
    if len(entity.relations) > 100 or len(entity.airings) > 100:
        raise ValueError("provider entity exceeds relation/airing bounds")
    for title in entity.titles:
        if not title.title.strip() or len(title.title) > 512:
            raise ValueError("invalid provider title")
        if title.title_type not in {"primary", "original", "translated", "alias", "short"}:
            raise ValueError("invalid provider title type")
    for field_name, value in entity.fields.items():
        if not field_name or len(field_name) > 128:
            raise ValueError("invalid provider field name")
        if value.value_type not in {
            "string",
            "integer",
            "number",
            "boolean",
            "date",
            "string_list",
        }:
            raise ValueError("invalid provider field type")
    for relation in entity.relations:
        if relation.target_ref.provider != descriptor.provider_id:
            raise ValueError("provider relation target belongs to another provider")
    for airing in entity.airings:
        if not airing.external_slot_id or len(airing.external_slot_id) > 256:
            raise ValueError("invalid provider airing id")


# ---------------------------------------------------------------------------
# TMDB read port
# ---------------------------------------------------------------------------
# Provider implementations may depend on this ports module but not on the
# concrete ``otakuneko_services.tmdb`` service, so the TMDB read contract
# (DTOs and lookup protocol) is defined here.

TMDB_SOURCE_ID = "tmdb.api"
TMDB_PROVIDER_ID = "tmdb"


@dataclass(frozen=True, slots=True)
class TmdbCandidate:
    provider_id: str
    entity_type: str
    external_id: str
    media_type: str
    title: str
    original_title: str | None
    overview: str | None
    release_date: str | None
    poster_url: str | None
    genre_ids: tuple[int, ...]
    rating: float | None
    vote_count: int | None


@dataclass(frozen=True, slots=True)
class TmdbPage:
    source_id: str
    language: str
    page: int
    next_page: int | None
    items: tuple[TmdbCandidate, ...]


@dataclass(frozen=True, slots=True)
class TmdbSeasonSummary:
    external_id: str | None
    season_number: int
    name: str | None
    overview: str | None
    air_date: str | None
    episode_count: int | None
    poster_url: str | None


@dataclass(frozen=True, slots=True)
class TmdbWorkDetail:
    provider_id: str
    entity_type: str
    external_id: str
    media_type: str
    title: str
    original_title: str | None
    overview: str | None
    release_date: str | None
    poster_url: str | None
    genre_ids: tuple[int, ...]
    genre_names: tuple[str, ...]
    origin_countries: tuple[str, ...]
    show_type: str | None
    runtime_minutes: int | None
    seasons: tuple[TmdbSeasonSummary, ...]
    rating: float | None = None
    vote_count: int | None = None


@dataclass(frozen=True, slots=True)
class TmdbEpisode:
    provider_id: str
    entity_type: str
    external_id: str
    parent_external_id: str
    season_number: int
    episode_number: int
    name: str | None
    overview: str | None
    air_date: str | None
    runtime_minutes: int | None
    still_url: str | None
    rating: float | None
    vote_count: int | None


@dataclass(frozen=True, slots=True)
class TmdbSeason:
    provider_id: str
    entity_type: str
    external_id: str
    parent_external_id: str
    season_number: int
    name: str | None
    overview: str | None
    air_date: str | None
    poster_url: str | None
    episodes: tuple[TmdbEpisode, ...]


class TmdbLookupPort(Protocol):
    """Read-only TMDB lookups consumed by :class:`TmdbService`.

    Implementations validate the deployment switch and the configured bearer
    token before every upstream call, so a stale registry snapshot cannot keep
    calling TMDB after the Source has been disabled.
    """

    async def search_works(
        self,
        *,
        query: str,
        media_type: str,
        page: int,
        language: str,
    ) -> TmdbPage: ...

    async def discover_works(
        self,
        *,
        media_type: str,
        country: str | None,
        category: str | None,
        page: int,
        language: str,
    ) -> TmdbPage: ...

    async def work(
        self,
        *,
        media_type: str,
        external_id: str,
        language: str,
    ) -> TmdbWorkDetail: ...

    async def season(
        self,
        *,
        external_id: str,
        season_number: int,
        language: str,
    ) -> TmdbSeason: ...

    async def episode(
        self,
        *,
        external_id: str,
        season_number: int,
        episode_number: int,
        language: str,
    ) -> TmdbEpisode: ...

    async def connection_probe(self) -> str | None: ...
