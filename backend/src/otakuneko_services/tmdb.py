"""TMDB-owned public catalog reads, kept separate from local Media records.

The service reads a TMDB Source Port directly. It never searches the local Media
catalog and never creates or mutates a local media record. Only the read-only
preview flows defined by the TMDB work package are exposed here.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from dataclasses import dataclass

from otakuneko_services.context import require_scope
from otakuneko_services.contracts import ServiceError, ServiceRequestContext
from otakuneko_services.provider_contracts import (
    ProviderError,
    TmdbCandidate,
    TmdbEpisode,
    TmdbLookupPort,
    TmdbPage,
    TmdbSeason,
    TmdbSeasonSummary,
    TmdbWorkDetail,
)

DEFAULT_LANGUAGE = "zh-CN"
SUPPORTED_LANGUAGES = frozenset({"zh-CN", "en-US"})
SEARCH_MEDIA_TYPES = frozenset({"all", "movie", "tv"})
DISCOVER_MEDIA_TYPES = frozenset({"movie", "tv"})
DETAIL_MEDIA_TYPES = frozenset({"movie", "tv"})
MAX_PAGE = 500

__all__ = [
    "DEFAULT_LANGUAGE",
    "DISCOVER_MEDIA_TYPES",
    "DETAIL_MEDIA_TYPES",
    "MAX_PAGE",
    "SEARCH_MEDIA_TYPES",
    "SUPPORTED_LANGUAGES",
    "TmdbCandidate",
    "TmdbEpisode",
    "TmdbLookupPort",
    "TmdbPage",
    "TmdbRateLimited",
    "TmdbSeason",
    "TmdbSeasonSummary",
    "TmdbService",
    "TmdbSourceState",
    "TmdbWorkDetail",
]


_DEFAULT_TIMEOUT_SECONDS = 3.0
_COUNTRY_PATTERN = re.compile(r"^[A-Z]{2}$")
_CATEGORY_VARIETY = "variety"


@dataclass(frozen=True, slots=True)
class TmdbSourceState:
    enabled: bool
    deployment_locked: bool
    configured: bool
    language: str | None = None


class TmdbRateLimited(ServiceError):
    """Rate-limited upstream call carrying the advertised retry delay."""

    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__("rate_limited")
        self.retry_after_seconds = retry_after_seconds


_PROVIDER_ERROR_CODES: dict[str, str] = {
    "unauthorized": "upstream_auth_failed",
    "not_found": "not_found",
    "timeout": "upstream_timeout",
    "source_disabled": "source_disabled",
    "invalid_response": "upstream_unavailable",
    "unavailable": "upstream_unavailable",
    "unsupported": "upstream_unavailable",
    "storage_policy_blocked": "upstream_unavailable",
}


def _invalid(name: str) -> ServiceError:
    return ServiceError(name)


def _external_id(value: object) -> str:
    if not isinstance(value, str) or not value.isdigit() or len(value) > 32:
        raise _invalid("invalid_external_id")
    return value


def _page(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_PAGE:
        raise _invalid("invalid_page")
    return value


def _language(value: object, fallback: str) -> str:
    if value is None or value == "":
        return fallback
    if not isinstance(value, str) or value not in SUPPORTED_LANGUAGES:
        raise _invalid("invalid_language")
    return value


def _season_number(value: object, *, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= 1000:
        raise _invalid("invalid_season_number")
    return value


def _episode_number(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 10000:
        raise _invalid("invalid_episode_number")
    return value


class TmdbService:
    """Explicit read-only TMDB queries through the ``tmdb.api`` Source."""

    def __init__(
        self,
        *,
        lookup: Callable[[], TmdbLookupPort | None],
        state: Callable[[], TmdbSourceState],
        timeout_seconds: float = _DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self._lookup = lookup
        self._state = state
        self._timeout_seconds = timeout_seconds

    def _ready(self, context: ServiceRequestContext) -> tuple[TmdbLookupPort, TmdbSourceState]:
        require_scope(context, "catalog.read")
        state = self._state()
        if state.deployment_locked:
            raise ServiceError("source_deployment_locked")
        if not state.enabled:
            raise ServiceError("source_disabled")
        if not state.configured:
            raise ServiceError("source_needs_configuration")
        lookup = self._lookup()
        if lookup is None:
            raise ServiceError("source_disabled")
        return lookup, state

    @staticmethod
    def _fallback_language(state: TmdbSourceState) -> str:
        language = state.language
        if isinstance(language, str) and language in SUPPORTED_LANGUAGES:
            return language
        return DEFAULT_LANGUAGE

    async def _call(self, operation: Callable[[], object]) -> object:
        try:
            return await asyncio.wait_for(
                operation(),  # type: ignore[arg-type]
                timeout=self._timeout_seconds,
            )
        except TimeoutError:
            raise ServiceError("upstream_timeout") from None
        except ProviderError as error:
            if error.kind == "rate_limited":
                hint = error.retry_after_seconds
                retry_after = int(hint) if hint is not None and hint > 0 else 1
                raise TmdbRateLimited(retry_after) from None
            code = _PROVIDER_ERROR_CODES.get(error.kind, "upstream_unavailable")
            raise ServiceError(code) from None
        except ServiceError:
            raise
        except Exception:
            raise ServiceError("upstream_unavailable") from None

    async def search(
        self,
        context: ServiceRequestContext,
        *,
        query: object,
        media_type: object = "all",
        page: object = 1,
        language: object = None,
    ) -> TmdbPage:
        lookup, state = self._ready(context)
        text = query.strip() if isinstance(query, str) else ""
        if not 1 <= len(text) <= 200:
            raise _invalid("invalid_query")
        if not isinstance(media_type, str) or media_type not in SEARCH_MEDIA_TYPES:
            raise _invalid("invalid_media_type")
        language_value = _language(language, self._fallback_language(state))
        return await self._call(
            lambda: lookup.search_works(
                query=text,
                media_type=media_type,
                page=_page(page),
                language=language_value,
            )
        )  # type: ignore[return-value]

    async def discover(
        self,
        context: ServiceRequestContext,
        *,
        media_type: object,
        country: object = None,
        category: object = None,
        page: object = 1,
        language: object = None,
    ) -> TmdbPage:
        lookup, state = self._ready(context)
        if not isinstance(media_type, str) or media_type not in DISCOVER_MEDIA_TYPES:
            raise _invalid("invalid_media_type")
        country_value: str | None = None
        if country is not None and country != "":
            if not isinstance(country, str):
                raise _invalid("invalid_country")
            country_value = country.strip().upper()
            if not _COUNTRY_PATTERN.fullmatch(country_value):
                raise _invalid("invalid_country")
        category_value: str | None = None
        if category is not None and category != "":
            if not isinstance(category, str) or category != _CATEGORY_VARIETY:
                raise _invalid("invalid_category")
            if media_type != "tv":
                raise _invalid("invalid_category")
            category_value = category
        language_value = _language(language, self._fallback_language(state))
        return await self._call(
            lambda: lookup.discover_works(
                media_type=media_type,
                country=country_value,
                category=category_value,
                page=_page(page),
                language=language_value,
            )
        )  # type: ignore[return-value]

    async def get_work(
        self,
        context: ServiceRequestContext,
        *,
        media_type: object,
        external_id: object,
        language: object = None,
    ) -> TmdbWorkDetail:
        lookup, state = self._ready(context)
        if not isinstance(media_type, str) or media_type not in DETAIL_MEDIA_TYPES:
            raise _invalid("invalid_media_type")
        language_value = _language(language, self._fallback_language(state))
        return await self._call(
            lambda: lookup.work(
                media_type=media_type,
                external_id=_external_id(external_id),
                language=language_value,
            )
        )  # type: ignore[return-value]

    async def get_season(
        self,
        context: ServiceRequestContext,
        *,
        external_id: object,
        season_number: object,
        language: object = None,
    ) -> TmdbSeason:
        lookup, state = self._ready(context)
        language_value = _language(language, self._fallback_language(state))
        return await self._call(
            lambda: lookup.season(
                external_id=_external_id(external_id),
                season_number=_season_number(season_number, minimum=0),
                language=language_value,
            )
        )  # type: ignore[return-value]

    async def get_episode(
        self,
        context: ServiceRequestContext,
        *,
        external_id: object,
        season_number: object,
        episode_number: object,
        language: object = None,
    ) -> TmdbEpisode:
        lookup, state = self._ready(context)
        language_value = _language(language, self._fallback_language(state))
        return await self._call(
            lambda: lookup.episode(
                external_id=_external_id(external_id),
                season_number=_season_number(season_number, minimum=0),
                episode_number=_episode_number(episode_number),
                language=language_value,
            )
        )  # type: ignore[return-value]
