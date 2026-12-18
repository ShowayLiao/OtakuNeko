"""Read-only TMDB API v3 lookup.

This adapter owns HTTP transport, credential presentation and upstream field
decoding only: product DTOs live in ``otakuneko_services.tmdb`` and the service
layer applies product validation and error projection. No raw upstream payload
is logged or returned.

Every outbound call first re-reads the latest Source switch (``source_gate``)
and the latest configured bearer token (``token_provider``), so a stale
registry snapshot can never keep calling TMDB after the Source was disabled or
its credential was removed.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Any

from otakuneko_infrastructure.providers.http import JsonHttpClient
from otakuneko_services.provider_contracts import (
    TMDB_PROVIDER_ID,
    TMDB_SOURCE_ID,
    ProviderDetailRequest,
    ProviderEntity,
    ProviderEntityRef,
    ProviderError,
    ProviderField,
    ProviderImage,
    ProviderRating,
    ProviderSearchItem,
    ProviderSearchPage,
    ProviderSearchRequest,
    ProviderTitle,
    TmdbCandidate,
    TmdbEpisode,
    TmdbPage,
    TmdbSeason,
    TmdbSeasonSummary,
    TmdbWorkDetail,
)

_DEFAULT_BASE_URL = "https://api.themoviedb.org/3"
_DEFAULT_IMAGE_BASE_URL = "https://image.tmdb.org/t/p/w500"
_IMAGE_SIZE = "w500"
_HTTPS_URL = re.compile(r"^https://[A-Za-z0-9.-]+(?::\d{1,5})?(?:/[A-Za-z0-9._~/-]*)?$")
_EXTERNAL_ID = re.compile(r"^[1-9][0-9]{0,19}$")
_VARIETY_GENRE_ID = "10764"
_SEARCH_ENDPOINTS = ("movie", "tv")
_ENTITY_KINDS = {"movie": "work", "tv": "series"}
_PROVIDER = "tmdb"
_MAX_SEASON_NUMBER = 1000
_MAX_EPISODE_NUMBER = 100000


class TmdbLookup:
    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        access_token: str | None = None,
        language: str = "en-US",
        http_client: object | None = None,
        token_provider: Callable[[], str | None] | None = None,
        source_gate: Callable[[], bool] | None = None,
    ) -> None:
        normalized = (base_url or _DEFAULT_BASE_URL).strip().rstrip("/")
        if not _HTTPS_URL.fullmatch(normalized):
            raise ValueError("tmdb base_url must be an absolute HTTPS URL")
        self.base_url = normalized
        self.api_key = api_key
        self.access_token = access_token
        self.language = language
        self._token_provider = token_provider
        self._source_gate = source_gate
        self._image_base_url: str | None = None
        if isinstance(http_client, JsonHttpClient):
            self.http = http_client
        elif http_client is not None:
            self.http = JsonHttpClient(http_client)  # type: ignore[arg-type]
        else:
            self.http = JsonHttpClient()

    # ------------------------------------------------------------------
    # request preparation
    # ------------------------------------------------------------------
    def _current_token(self) -> str | None:
        if self._token_provider is not None:
            token = self._token_provider()
            if isinstance(token, str) and token.strip():
                return token.strip()
        return self.access_token or None

    def _ensure_ready(self) -> str | None:
        if self._source_gate is not None and not self._source_gate():
            raise ProviderError("source_disabled")
        token = self._current_token()
        if token is None and not self.api_key:
            # The service reports ``source_needs_configuration`` from the
            # Source state; this fallback only prevents an unauthenticated call.
            raise ProviderError("source_disabled")
        return token

    def _headers(self, token: str | None) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    @staticmethod
    def _params(language: str | None, **values: Any) -> dict[str, Any]:
        params: dict[str, Any] = dict(values)
        if language:
            params["language"] = language
        return params

    async def _fetch(
        self,
        path: str,
        *,
        token: str | None,
        language: str | None,
        **values: Any,
    ) -> Any:
        params = self._params(language, **values)
        if token is None and self.api_key:
            params["api_key"] = self.api_key
        return await self.http.request_json(
            "GET",
            f"{self.base_url}{path}",
            params=params,
            headers=self._headers(token),
            source_id=TMDB_SOURCE_ID,
        )

    def _poster_url(self, path: str | None) -> str | None:
        if not path:
            return None
        base = self._image_base_url or _DEFAULT_IMAGE_BASE_URL
        return f"{base}{path}" if path.startswith("/") else f"{base}/{path}"

    # ------------------------------------------------------------------
    # TmdbLookupPort
    # ------------------------------------------------------------------
    async def search_works(
        self,
        *,
        query: str,
        media_type: str,
        page: int,
        language: str,
    ) -> TmdbPage:
        token = self._ensure_ready()
        if media_type == "all":
            data = await self._fetch(
                "/search/multi",
                token=token,
                language=language,
                query=query,
                include_adult="false",
                page=page,
            )
            return self._page(data, language=language, page=page, media_type=None)
        if media_type not in _ENTITY_KINDS:
            raise ProviderError("unsupported")
        data = await self._fetch(
            f"/search/{media_type}",
            token=token,
            language=language,
            query=query,
            include_adult="false",
            page=page,
        )
        return self._page(data, language=language, page=page, media_type=media_type)

    async def discover_works(
        self,
        *,
        media_type: str,
        country: str | None,
        category: str | None,
        page: int,
        language: str,
    ) -> TmdbPage:
        token = self._ensure_ready()
        if media_type not in _ENTITY_KINDS:
            raise ProviderError("unsupported")
        values: dict[str, Any] = {"include_adult": "false", "page": page}
        if country:
            values["with_origin_country"] = country
        if category == "variety" and media_type == "tv":
            values["with_genres"] = _VARIETY_GENRE_ID
        data = await self._fetch(
            f"/discover/{media_type}", token=token, language=language, **values
        )
        return self._page(data, language=language, page=page, media_type=media_type)

    async def work(
        self,
        *,
        media_type: str,
        external_id: str,
        language: str,
    ) -> TmdbWorkDetail:
        token = self._ensure_ready()
        if media_type not in _ENTITY_KINDS:
            raise ProviderError("unsupported")
        identifier = _external_id(external_id)
        data = await self._fetch(f"/{media_type}/{identifier}", token=token, language=language)
        return _work_detail(self._object(data), media_type, identifier, self._poster_url)

    async def season(
        self,
        *,
        external_id: str,
        season_number: int,
        language: str,
    ) -> TmdbSeason:
        token = self._ensure_ready()
        identifier = _external_id(external_id)
        number = _number(season_number, "season_number", maximum=_MAX_SEASON_NUMBER)
        data = self._object(
            await self._fetch(f"/tv/{identifier}/season/{number}", token=token, language=language)
        )
        episodes = data.get("episodes")
        if episodes is not None and not isinstance(episodes, list):
            raise ProviderError("invalid_response")
        items = tuple(
            _episode_item(self._object(raw), identifier, number, self._poster_url)
            for raw in episodes or ()
        )
        return TmdbSeason(
            provider_id=TMDB_PROVIDER_ID,
            entity_type="season",
            external_id=_text(data.get("id")) or f"{identifier}:{number}",
            parent_external_id=identifier,
            season_number=_optional_int(data.get("season_number"), number),
            name=_text(data.get("name")),
            overview=_text(data.get("overview")),
            air_date=_text(data.get("air_date")),
            poster_url=self._poster_url(_text(data.get("poster_path"))),
            episodes=items,
        )

    async def episode(
        self,
        *,
        external_id: str,
        season_number: int,
        episode_number: int,
        language: str,
    ) -> TmdbEpisode:
        token = self._ensure_ready()
        identifier = _external_id(external_id)
        number = _number(season_number, "season_number", maximum=_MAX_SEASON_NUMBER)
        episode_value = _number(episode_number, "episode_number", maximum=_MAX_EPISODE_NUMBER)
        data = self._object(
            await self._fetch(
                f"/tv/{identifier}/season/{number}/episode/{episode_value}",
                token=token,
                language=language,
            )
        )
        return _episode_item(data, identifier, number, self._poster_url)

    async def connection_probe(self) -> str | None:
        token = self._ensure_ready()
        data = self._object(await self._fetch("/configuration", token=token, language=None))
        images = data.get("images")
        if not isinstance(images, Mapping):
            raise ProviderError("invalid_response")
        secure_base = _text(images.get("secure_base_url"))
        if secure_base is None or not secure_base.startswith("https://"):
            raise ProviderError("invalid_response")
        size = _IMAGE_SIZE
        sizes = images.get("poster_sizes")
        if isinstance(sizes, list) and sizes:
            candidates = [item for item in sizes if isinstance(item, str) and item]
            if candidates and _IMAGE_SIZE not in candidates:
                size = candidates[-1]
        base = f"{secure_base.rstrip('/')}/{size}"
        self._image_base_url = base
        return base

    # ------------------------------------------------------------------
    # legacy CatalogLookup contract
    # ------------------------------------------------------------------
    async def search(self, request: ProviderSearchRequest) -> ProviderSearchPage:
        media_types = request.media_types or frozenset(_SEARCH_ENDPOINTS)
        items: list[ProviderSearchItem] = []
        for endpoint in _SEARCH_ENDPOINTS:
            if endpoint not in media_types:
                continue
            page = await self.search_works(
                query=request.query,
                media_type=endpoint,
                page=1,
                language=request.language or self.language,
            )
            items.extend(
                _search_item(candidate, _ENTITY_KINDS[endpoint]) for candidate in page.items
            )
        return ProviderSearchPage(tuple(items[: request.limit]), partial=False)

    async def get_entity(self, request: ProviderDetailRequest) -> ProviderEntity:
        entity_type = request.ref.entity_type
        if entity_type not in _ENTITY_KINDS:
            raise ProviderError("unsupported")
        detail = await self.work(
            media_type=entity_type,
            external_id=request.ref.external_id,
            language=request.language or self.language,
        )
        titles = [ProviderTitle(detail.title, None, "primary", True)]
        if detail.original_title and detail.original_title != detail.title:
            titles.append(ProviderTitle(detail.original_title, None, "original", False))
        fields: dict[str, ProviderField] = {}
        if detail.overview:
            fields["summary"] = ProviderField(detail.overview, "string")
        if detail.release_date:
            fields["release_date"] = ProviderField(detail.release_date, "date")
        if detail.runtime_minutes is not None:
            fields["runtime"] = ProviderField(detail.runtime_minutes, "integer")
        images = (
            (ProviderImage("poster", detail.poster_url),) if detail.poster_url is not None else ()
        )
        ratings = (
            (
                ProviderRating(
                    detail.rating,
                    scale_min=0.0,
                    scale_max=10.0,
                    vote_count=detail.vote_count,
                ),
            )
            if detail.rating is not None
            else ()
        )
        return ProviderEntity(
            ref=ProviderEntityRef(
                _PROVIDER,
                entity_type,
                detail.external_id,
                f"https://www.themoviedb.org/{entity_type}/{detail.external_id}",
            ),
            media_type=detail.media_type,
            entity_kind=_ENTITY_KINDS[entity_type],
            titles=tuple(titles),
            fields=fields,
            ratings=ratings,
            images=images,
        )

    # ------------------------------------------------------------------
    # decoding helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _object(value: Any) -> Mapping[str, Any]:
        if not isinstance(value, Mapping):
            raise ProviderError("invalid_response")
        return value

    def _page(
        self,
        value: Any,
        *,
        language: str,
        page: int,
        media_type: str | None,
    ) -> TmdbPage:
        data = self._object(value)
        results = data.get("results")
        if not isinstance(results, list):
            raise ProviderError("invalid_response")
        total_pages = _int(data.get("total_pages"))
        items: list[TmdbCandidate] = []
        for raw in results:
            if not isinstance(raw, Mapping):
                continue
            item_media = media_type or _text(raw.get("media_type"))
            if item_media not in _ENTITY_KINDS:
                # Search/multi also returns people; they are not work candidates.
                continue
            candidate = _candidate(raw, item_media, self._poster_url)
            if candidate is not None:
                items.append(candidate)
        next_page = page + 1 if total_pages is not None and page < total_pages else None
        return TmdbPage(
            source_id=TMDB_SOURCE_ID,
            language=language,
            page=page,
            next_page=next_page,
            items=tuple(items),
        )


def _search_item(candidate: TmdbCandidate, entity_kind: str) -> ProviderSearchItem:
    titles = [ProviderTitle(candidate.title, candidate.media_type, "primary", True)]
    if candidate.original_title and candidate.original_title != candidate.title:
        titles.append(ProviderTitle(candidate.original_title, None, "original", False))
    return ProviderSearchItem(
        ref=ProviderEntityRef(_PROVIDER, candidate.media_type, candidate.external_id),
        media_type=candidate.media_type,
        entity_kind=entity_kind,
        titles=tuple(titles),
        release_year=_release_year(candidate.release_date),
        score=candidate.rating,
    )


def _candidate(
    raw: Mapping[str, Any],
    media_type: str,
    poster: Callable[[str | None], str | None],
) -> TmdbCandidate | None:
    external_id = _text(raw.get("id"))
    title = _text(raw.get("title") or raw.get("name"))
    if external_id is None or title is None:
        return None
    return TmdbCandidate(
        provider_id=TMDB_PROVIDER_ID,
        entity_type="work",
        external_id=external_id,
        media_type=media_type,
        title=title,
        original_title=_text(raw.get("original_title") or raw.get("original_name")),
        overview=_text(raw.get("overview")),
        release_date=_text(raw.get("release_date") or raw.get("first_air_date")),
        poster_url=poster(_text(raw.get("poster_path"))),
        genre_ids=_genre_ids(raw.get("genre_ids")),
        rating=_float(raw.get("vote_average")),
        vote_count=_int(raw.get("vote_count")),
    )


def _work_detail(
    raw: Mapping[str, Any],
    media_type: str,
    fallback_id: str,
    poster: Callable[[str | None], str | None],
) -> TmdbWorkDetail:
    external_id = _text(raw.get("id")) or fallback_id
    title = _text(raw.get("title") or raw.get("name"))
    if title is None:
        raise ProviderError("invalid_response")
    genres = raw.get("genres")
    genre_ids: list[int] = []
    genre_names: list[str] = []
    if isinstance(genres, list):
        for item in genres:
            if not isinstance(item, Mapping):
                continue
            genre_id = _int(item.get("id"))
            if genre_id is not None:
                genre_ids.append(genre_id)
            name = _text(item.get("name"))
            if name:
                genre_names.append(name)
    raw_seasons = raw.get("seasons")
    seasons: list[TmdbSeasonSummary] = []
    if isinstance(raw_seasons, list):
        for item in raw_seasons:
            if not isinstance(item, Mapping):
                continue
            seasons.append(
                TmdbSeasonSummary(
                    external_id=_text(item.get("id")),
                    season_number=_optional_int(item.get("season_number"), 0),
                    name=_text(item.get("name")),
                    overview=_text(item.get("overview")),
                    air_date=_text(item.get("air_date")),
                    episode_count=_int(item.get("episode_count")),
                    poster_url=poster(_text(item.get("poster_path"))),
                )
            )
    runtime: int | None
    if media_type == "movie":
        runtime = _int(raw.get("runtime"))
    else:
        runtimes = raw.get("episode_run_time")
        runtime = _int(runtimes[0]) if isinstance(runtimes, list) and runtimes else None
    return TmdbWorkDetail(
        provider_id=TMDB_PROVIDER_ID,
        entity_type="work",
        external_id=external_id,
        media_type=media_type,
        title=title,
        original_title=_text(raw.get("original_title") or raw.get("original_name")),
        overview=_text(raw.get("overview")),
        release_date=_text(raw.get("release_date") or raw.get("first_air_date")),
        poster_url=poster(_text(raw.get("poster_path"))),
        genre_ids=tuple(genre_ids),
        genre_names=tuple(genre_names),
        origin_countries=_string_list(raw.get("origin_country")),
        show_type=_text(raw.get("type")) if media_type == "tv" else None,
        runtime_minutes=runtime,
        seasons=tuple(seasons),
        rating=_float(raw.get("vote_average")),
        vote_count=_int(raw.get("vote_count")),
    )


def _episode_item(
    raw: Mapping[str, Any],
    parent_external_id: str,
    season_number: int,
    poster: Callable[[str | None], str | None],
) -> TmdbEpisode:
    season = _optional_int(raw.get("season_number"), season_number)
    episode_number = _int(raw.get("episode_number"))
    if episode_number is None:
        raise ProviderError("invalid_response")
    external_id = _text(raw.get("id")) or f"{parent_external_id}:{season}:{episode_number}"
    return TmdbEpisode(
        provider_id=TMDB_PROVIDER_ID,
        entity_type="episode",
        external_id=external_id,
        parent_external_id=parent_external_id,
        season_number=season,
        episode_number=episode_number,
        name=_text(raw.get("name")),
        overview=_text(raw.get("overview")),
        air_date=_text(raw.get("air_date")),
        runtime_minutes=_int(raw.get("runtime")),
        still_url=poster(_text(raw.get("still_path"))),
        rating=_float(raw.get("vote_average")),
        vote_count=_int(raw.get("vote_count")),
    )


def _external_id(value: str) -> str:
    if not isinstance(value, str) or not _EXTERNAL_ID.fullmatch(value.strip()):
        raise ProviderError("unsupported")
    return value.strip()


def _number(value: int, name: str, *, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= maximum:
        raise ProviderError("unsupported")
    return value


def _genre_ids(value: Any) -> tuple[int, ...]:
    if not isinstance(value, list):
        return ()
    ids: list[int] = []
    for item in value:
        parsed = _int(item)
        if parsed is not None:
            ids.append(parsed)
    return tuple(ids)


def _string_list(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(item.strip() for item in value if isinstance(item, str) and item.strip())


def _text(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return None


def _int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    return None


def _optional_int(value: Any, default: int) -> int:
    parsed = _int(value)
    return default if parsed is None else parsed


def _float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _release_year(value: str | None) -> int | None:
    if value and len(value) >= 4 and value[:4].isdigit():
        return int(value[:4])
    return None


__all__ = ["TmdbLookup"]
