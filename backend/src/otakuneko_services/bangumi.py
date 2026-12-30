"""Bangumi-owned public catalog reads, kept separate from local Media records."""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from otakuneko_services.bangumi_readonly import (
    API_OUTPUT_BOUNDS,
    MAX_REVIEWS_PAGE_BYTES,
    REVIEWS_OUTPUT_BOUNDS,
    build_api_request,
    max_response_bytes_for,
    parse_feedback_page,
    project_api_data,
    validate_reviews_arguments,
)
from otakuneko_services.context import require_scope
from otakuneko_services.contracts import ServiceError, ServiceRequestContext, utc_now
from otakuneko_services.provider_contracts import (
    ProviderDetailRequest,
    ProviderEntity,
    ProviderEntityRef,
    ProviderError,
    ProviderRegistryPort,
    ProviderSearchItem,
    ProviderSearchRequest,
)

PUBLIC_SOURCE_ID = "bangumi.public"
ARCHIVE_SOURCE_ID = "bangumi.archive"
_SOURCE_IDS = (PUBLIC_SOURCE_ID, ARCHIVE_SOURCE_ID)
_DETAIL_FIELDS = frozenset({"summary", "date", "platform", "eps", "volumes", "tags", "rank"})
_SEARCH_TIMEOUT_SECONDS = 10.0
_BANGUMI_USER_AGENT = "OtakuNeko/1.0"


class ArchiveSourceState(Protocol):
    def list_sources(self) -> list[dict[str, Any]]: ...


@dataclass(frozen=True, slots=True)
class BangumiSourceState:
    source_id: str
    provider_id: str
    label: str
    registered: bool
    enabled: bool
    available: bool
    status: str
    reason: str | None
    capabilities: tuple[str, ...]
    dataset_version: str | None = None
    updated_at: str | None = None
    freshness_seconds: int | None = None


@dataclass(frozen=True, slots=True)
class BangumiCandidate:
    provider_id: str
    entity_type: str
    external_id: str
    url: str | None
    media_type: str
    entity_kind: str
    title: str
    language: str | None
    release_year: int | None
    score: float | None
    source_id: str
    cover_url: str | None = None


@dataclass(frozen=True, slots=True)
class BangumiSearchResult:
    query: str
    source_id: str
    status: str
    items: tuple[BangumiCandidate, ...]
    partial: bool
    error_code: str | None
    fetched_at: str
    freshness: str
    dataset_version: str | None
    source_updated_at: str | None
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class BangumiDetailResult:
    source_id: str
    status: str
    provider_id: str
    entity_type: str
    external_id: str
    url: str | None
    media_type: str | None
    entity_kind: str | None
    title: str | None
    titles: tuple[dict[str, Any], ...]
    fields: dict[str, Any]
    ratings: tuple[dict[str, Any], ...]
    source_updated_at: str | None
    fetched_at: str
    freshness: str
    dataset_version: str | None
    error_code: str | None = None


def _safe_text(value: object, *, maximum: int = 1024) -> str | None:
    if isinstance(value, str):
        stripped = value.strip()
        return stripped[:maximum] if stripped else None
    return None


def _title(item: ProviderSearchItem) -> str:
    """Prefer the Chinese translated title; fall back to the provider primary title."""

    translated = next(
        (
            title
            for title in item.titles
            if title.title_type == "translated" and (title.language or "").lower().startswith("zh")
        ),
        None,
    )
    primary = next((title for title in item.titles if title.is_primary), None)
    candidate = translated or primary or (item.titles[0] if item.titles else None)
    return _safe_text(candidate.title if candidate is not None else None, maximum=512) or ""


def _safe_field(value: object) -> object | None:
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value[:5000] if isinstance(value, str) else value
    if isinstance(value, (list, tuple)):
        return [text[:256] for text in value[:50] if isinstance(text, str)]
    return None


def _provider_error_code(error: ProviderError) -> str:
    if error.kind == "source_disabled":
        return "source_disabled"
    if error.kind == "not_found":
        return "not_found"
    if error.kind == "unsupported":
        return "unsupported"
    return "upstream_unavailable"


def _response_error_code(
    status_code: int,
    *,
    content_length: int | None,
    body_length: int,
    max_bytes: int,
) -> str | None:
    if (content_length is not None and content_length > max_bytes) or body_length > max_bytes:
        return "result_too_large"
    if status_code == 404:
        return "not_found"
    if status_code in {400, 422}:
        return "invalid_arguments"
    if status_code == 429:
        return "rate_limited"
    if not 200 <= status_code < 300:
        return "upstream_unavailable"
    return None


class BangumiService:
    """Explicit online or Archive queries by stable Bangumi external identity.

    The service reads Provider Source Ports directly. It never searches the local
    Media catalog and never creates or mutates a local media record.
    """

    def __init__(
        self,
        providers: ProviderRegistryPort,
        *,
        archive_datasets: ArchiveSourceState | None = None,
    ) -> None:
        self._providers = providers
        self._archive_datasets = archive_datasets

    def _registry_snapshot(self) -> ProviderRegistryPort:
        snapshot = getattr(self._providers, "snapshot", None)
        return snapshot() if callable(snapshot) else self._providers

    def _archive_state(self) -> dict[str, Any]:
        if self._archive_datasets is None:
            return {}
        for source in self._archive_datasets.list_sources():
            if source.get("source_id") == ARCHIVE_SOURCE_ID:
                return source
        return {}

    def source_states(self, context: ServiceRequestContext) -> tuple[BangumiSourceState, ...]:
        require_scope(context, "catalog.read")
        registry = self._registry_snapshot()
        source_descriptors = {
            str(item.source_id): item for item in getattr(registry, "sources", lambda: ())()
        }
        archive_state = self._archive_state()
        active_dataset = archive_state.get("active_dataset")
        active_dataset = active_dataset if isinstance(active_dataset, Mapping) else None
        states: list[BangumiSourceState] = []
        for source_id in _SOURCE_IDS:
            descriptor = source_descriptors.get(source_id)
            registered = descriptor is not None
            enabled = registry.source(source_id) is not None
            available = enabled
            reason: str | None = None
            status = "available"
            dataset_version = None
            updated_at = None
            freshness_seconds = None
            if not registered:
                status = "unregistered"
                reason = "provider_not_registered"
                available = False
            elif not enabled:
                status = "disabled"
                reason = "source_disabled"
                available = False
            if source_id == ARCHIVE_SOURCE_ID:
                if active_dataset is not None:
                    dataset_version = _safe_text(active_dataset.get("version"), maximum=128)
                    updated_at = _safe_text(
                        active_dataset.get("imported_at") or active_dataset.get("created_at"),
                        maximum=64,
                    )
                raw_freshness = archive_state.get("freshness_seconds")
                if isinstance(raw_freshness, int) and not isinstance(raw_freshness, bool):
                    freshness_seconds = max(0, raw_freshness)
                if enabled and active_dataset is None:
                    status = "not_ready"
                    reason = "archive_not_imported"
                    available = False
            states.append(
                BangumiSourceState(
                    source_id=source_id,
                    provider_id="bangumi",
                    label=(str(descriptor.label) if descriptor is not None else source_id),
                    registered=registered,
                    enabled=enabled,
                    available=available,
                    status=status,
                    reason=reason,
                    capabilities=tuple(
                        sorted(str(item) for item in getattr(descriptor, "capabilities", ()))
                    ),
                    dataset_version=dataset_version,
                    updated_at=updated_at,
                    freshness_seconds=freshness_seconds,
                )
            )
        return tuple(states)

    async def search(
        self,
        context: ServiceRequestContext,
        *,
        query: str,
        source_id: str,
        limit: int = 20,
        cursor: str | None = None,
        media_types: frozenset[str] = frozenset(),
    ) -> BangumiSearchResult:
        require_scope(context, "catalog.read")
        query = query.strip() if isinstance(query, str) else ""
        if not 1 <= len(query) <= 200:
            raise ServiceError("invalid_query")
        if source_id not in _SOURCE_IDS:
            raise ServiceError("invalid_source")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 50:
            raise ServiceError("invalid_limit")
        if cursor is not None and (not isinstance(cursor, str) or len(cursor) > 512):
            raise ServiceError("invalid_cursor")

        state = next(item for item in self.source_states(context) if item.source_id == source_id)
        freshness = "snapshot" if source_id == ARCHIVE_SOURCE_ID else "live"
        if not state.available:
            return BangumiSearchResult(
                query=query,
                source_id=source_id,
                status=state.status,
                items=(),
                partial=False,
                error_code=state.reason,
                fetched_at=utc_now().isoformat(),
                freshness="unknown",
                dataset_version=state.dataset_version,
                source_updated_at=state.updated_at,
                next_cursor=None,
            )

        registry = self._registry_snapshot()
        lookup = registry.lookup_source(source_id)
        if lookup is None:
            return BangumiSearchResult(
                query=query,
                source_id=source_id,
                status="unavailable",
                items=(),
                partial=False,
                error_code="source_unavailable",
                fetched_at=utc_now().isoformat(),
                freshness="unknown",
                dataset_version=state.dataset_version,
                source_updated_at=state.updated_at,
                next_cursor=None,
            )
        # Source settings may change between selecting a lookup and dispatching it.
        current_registry = self._registry_snapshot()
        if current_registry.source(source_id) is None:
            return BangumiSearchResult(
                query=query,
                source_id=source_id,
                status="disabled",
                items=(),
                partial=False,
                error_code="source_disabled",
                fetched_at=utc_now().isoformat(),
                freshness="unknown",
                dataset_version=state.dataset_version,
                source_updated_at=state.updated_at,
                next_cursor=None,
            )
        try:
            page = await asyncio.wait_for(
                lookup.search(
                    ProviderSearchRequest(
                        query=query,
                        media_types=media_types,
                        entity_kinds=frozenset({"work"}),
                        limit=limit,
                        cursor=cursor,
                        deadline_ms=int(_SEARCH_TIMEOUT_SECONDS * 1000),
                    )
                ),
                timeout=_SEARCH_TIMEOUT_SECONDS,
            )
        except TimeoutError:
            return self._failed_search(query, source_id, state, "timeout")
        except ProviderError as error:
            status = "disabled" if error.kind == "source_disabled" else "error"
            return self._failed_search(query, source_id, state, error.kind, status=status)
        except Exception:
            return self._failed_search(query, source_id, state, "provider_unavailable")

        items = tuple(
            BangumiCandidate(
                provider_id="bangumi",
                entity_type=item.ref.entity_type,
                external_id=item.ref.external_id,
                url=item.ref.url,
                media_type=item.media_type,
                entity_kind=item.entity_kind,
                title=_title(item),
                language=item.language,
                release_year=item.release_year,
                score=item.score,
                source_id=source_id,
                cover_url=item.cover_url,
            )
            for item in page.items
        )
        return BangumiSearchResult(
            query=query,
            source_id=source_id,
            status="ok",
            items=items,
            partial=page.partial,
            error_code=None,
            fetched_at=page.fetched_at or utc_now().isoformat(),
            freshness=freshness,
            dataset_version=state.dataset_version,
            source_updated_at=page.source_updated_at or state.updated_at,
            next_cursor=page.next_cursor,
        )

    @staticmethod
    def _failed_search(
        query: str,
        source_id: str,
        state: BangumiSourceState,
        error_code: str,
        *,
        status: str = "error",
    ) -> BangumiSearchResult:
        return BangumiSearchResult(
            query=query,
            source_id=source_id,
            status=status,
            items=(),
            partial=True,
            error_code=error_code,
            fetched_at=utc_now().isoformat(),
            freshness="unknown",
            dataset_version=state.dataset_version,
            source_updated_at=state.updated_at,
            next_cursor=None,
        )

    async def get_detail(
        self,
        context: ServiceRequestContext,
        *,
        external_id: str,
        source_id: str,
        entity_type: str = "subject",
    ) -> BangumiDetailResult:
        require_scope(context, "catalog.read")
        if source_id not in _SOURCE_IDS:
            raise ServiceError("invalid_source")
        if not isinstance(external_id, str) or not external_id.isdigit() or len(external_id) > 32:
            raise ServiceError("invalid_external_id")
        if entity_type not in {"subject", "episode"}:
            raise ServiceError("invalid_entity_type")
        state = next(item for item in self.source_states(context) if item.source_id == source_id)
        registry = self._registry_snapshot()
        lookup = registry.lookup_source(source_id) if state.available else None
        if lookup is None:
            raise ServiceError(state.reason or "source_unavailable")
        if self._registry_snapshot().source(source_id) is None:
            raise ServiceError("source_disabled")
        try:
            entity = await lookup.get_entity(
                ProviderDetailRequest(
                    ref=ProviderEntityRef("bangumi", entity_type, external_id),
                    deadline_ms=int(_SEARCH_TIMEOUT_SECONDS * 1000),
                )
            )
        except ProviderError as error:
            raise ServiceError(error.kind) from None
        except Exception:
            raise ServiceError("provider_unavailable") from None
        return self._project_detail(source_id, state, entity)

    def _public_lookup(self, context: ServiceRequestContext) -> Any:
        require_scope(context, "catalog.read")
        registry = self._registry_snapshot()
        if registry.source(PUBLIC_SOURCE_ID) is None:
            raise ServiceError("source_disabled")
        lookup = registry.lookup_source(PUBLIC_SOURCE_ID)
        if lookup is None:
            raise ServiceError("source_unavailable")
        return lookup

    async def api_call(
        self,
        context: ServiceRequestContext,
        *,
        endpoint: object,
        params: object,
    ) -> dict[str, Any]:
        """Execute one of the existing 32 public REST endpoints through the Source."""

        try:
            request = build_api_request(endpoint, params)
        except (TypeError, ValueError):
            raise ServiceError("invalid_arguments") from None
        lookup = self._public_lookup(context)
        raw_max_bytes = max_response_bytes_for(str(endpoint))
        try:
            response = await lookup.request_readonly_endpoint(
                request.method,
                request.path,
                params=request.query or None,
                json=request.body,
                headers={
                    "User-Agent": os.environ.get("OTAKUNEKO_BANGUMI_USER_AGENT", "").strip()
                    or _BANGUMI_USER_AGENT,
                    "Accept": "application/json",
                },
                max_bytes=raw_max_bytes,
            )
        except ProviderError as error:
            raise ServiceError(_provider_error_code(error)) from None
        code = _response_error_code(
            response.status_code,
            content_length=response.content_length,
            body_length=len(response.body or b""),
            max_bytes=raw_max_bytes,
        )
        if response.body is None:
            code = "result_too_large"
        if code is not None:
            raise ServiceError(code)
        try:
            data = json.loads(response.body or b"")
        except (TypeError, ValueError):
            raise ServiceError("upstream_unavailable") from None
        output = {
            "endpoint": endpoint,
            "data": project_api_data(
                str(endpoint),
                data,
                limit=request.local_limit,
                offset=request.local_offset,
            ),
        }
        encoded_size = len(json.dumps(output, ensure_ascii=False, separators=(",", ":")).encode())
        if encoded_size > API_OUTPUT_BOUNDS:
            raise ServiceError("result_too_large")
        return output

    async def reviews(
        self,
        context: ServiceRequestContext,
        *,
        arguments: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Read and project one public comments/reviews page through the Source."""

        try:
            query = validate_reviews_arguments(arguments)
        except (TypeError, ValueError):
            raise ServiceError("invalid_arguments") from None
        lookup = self._public_lookup(context)
        try:
            response = await lookup.request_community_page(
                query.subject_id,
                query.section,
                query.page,
                interest_type=query.interest_type,
                headers={
                    "User-Agent": os.environ.get("OTAKUNEKO_BANGUMI_USER_AGENT", "").strip()
                    or _BANGUMI_USER_AGENT,
                    "Accept": "text/html",
                },
                max_bytes=MAX_REVIEWS_PAGE_BYTES,
            )
        except ProviderError as error:
            raise ServiceError(_provider_error_code(error)) from None
        code = _response_error_code(
            response.status_code,
            content_length=response.content_length,
            body_length=len(response.body or b""),
            max_bytes=MAX_REVIEWS_PAGE_BYTES,
        )
        if response.body is None:
            code = "result_too_large"
        if code is not None:
            raise ServiceError(code)
        items, parsed_pages = parse_feedback_page(
            (response.body or b"").decode("utf-8", "replace"),
            section=query.section,
            limit=query.limit,
        )
        total_pages = parsed_pages if parsed_pages is not None else 1
        output = {
            "subject_id": query.subject_id,
            "section": query.section,
            "page": query.page,
            "total_pages": total_pages,
            "has_more": query.page < total_pages,
            query.section: items,
        }
        encoded_size = len(json.dumps(output, ensure_ascii=False, separators=(",", ":")).encode())
        if encoded_size > REVIEWS_OUTPUT_BOUNDS:
            raise ServiceError("result_too_large")
        return output

    @staticmethod
    def _project_detail(
        source_id: str, state: BangumiSourceState, entity: ProviderEntity
    ) -> BangumiDetailResult:
        fields = {
            name: safe_value
            for name, field in entity.fields.items()
            if name in _DETAIL_FIELDS and (safe_value := _safe_field(field.value)) is not None
        }
        titles = tuple(
            {
                "title": _safe_text(title.title, maximum=512) or "",
                "language": _safe_text(title.language, maximum=32),
                "title_type": _safe_text(title.title_type, maximum=32),
                "is_primary": bool(title.is_primary),
            }
            for title in entity.titles[:32]
        )
        ratings = tuple(
            {
                "score": rating.score,
                "scale_min": rating.scale_min,
                "scale_max": rating.scale_max,
                "vote_count": rating.vote_count,
                "source_updated_at": rating.source_updated_at,
            }
            for rating in entity.ratings[:10]
        )
        primary = next(
            (
                item["title"]
                for item in titles
                if item["is_primary"] and isinstance(item["title"], str)
            ),
            None,
        )
        first_title = titles[0]["title"] if titles else None
        title = primary or (first_title if isinstance(first_title, str) else None)
        return BangumiDetailResult(
            source_id=source_id,
            status="ok",
            provider_id="bangumi",
            entity_type=entity.ref.entity_type,
            external_id=entity.ref.external_id,
            url=entity.ref.url,
            media_type=entity.media_type,
            entity_kind=entity.entity_kind,
            title=title,
            titles=titles,
            fields=fields,
            ratings=ratings,
            source_updated_at=entity.source_updated_at,
            fetched_at=datetime.now(UTC).isoformat(),
            freshness="snapshot" if source_id == ARCHIVE_SOURCE_ID else "live",
            dataset_version=state.dataset_version,
        )


__all__ = [
    "ARCHIVE_SOURCE_ID",
    "PUBLIC_SOURCE_ID",
    "BangumiCandidate",
    "BangumiDetailResult",
    "BangumiSearchResult",
    "BangumiService",
    "BangumiSourceState",
]
