"""Unit tests for the TMDB read-only service and its DTO contract."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any

import pytest

from otakuneko_services.contracts import ServiceError, ServiceRequestContext
from otakuneko_services.provider_contracts import ProviderError
from otakuneko_services.tmdb import (
    TmdbCandidate,
    TmdbEpisode,
    TmdbPage,
    TmdbSeason,
    TmdbSeasonSummary,
    TmdbService,
    TmdbSourceState,
    TmdbWorkDetail,
)


def _context(*, scopes: frozenset[str] = frozenset({"catalog.read"})) -> ServiceRequestContext:
    return ServiceRequestContext(
        principal_id="principal-1",
        principal_kind="local_owner",
        tenant_id="tenant-1",
        scopes=scopes,
        auth_method="local_session",
        session_ref=None,
        authorization_subject_ref=None,
        request_id="request-1",
    )


def _candidate(
    *, external_id: str = "603", media_type: str = "movie", title: str = "The Matrix"
) -> TmdbCandidate:
    return TmdbCandidate(
        provider_id="tmdb",
        entity_type="work",
        external_id=external_id,
        media_type=media_type,
        title=title,
        original_title=title,
        overview="A hacker learns the truth.",
        release_date="1999-03-30",
        poster_url="https://image.tmdb.org/t/p/w500/poster.jpg",
        genre_ids=(28, 878),
        rating=8.2,
        vote_count=24000,
    )


def _page(*, page: int = 1, next_page: int | None = 2, language: str = "zh-CN") -> TmdbPage:
    return TmdbPage(
        source_id="tmdb.api",
        language=language,
        page=page,
        next_page=next_page,
        items=(_candidate(),),
    )


def _detail() -> TmdbWorkDetail:
    return TmdbWorkDetail(
        provider_id="tmdb",
        entity_type="work",
        external_id="1399",
        media_type="tv",
        title="Game of Thrones",
        original_title="Game of Thrones",
        overview="Noble families fight for the Iron Throne.",
        release_date="2011-04-17",
        poster_url="https://image.tmdb.org/t/p/w500/poster.jpg",
        genre_ids=(18, 10765),
        genre_names=("Drama", "Sci-Fi & Fantasy"),
        origin_countries=("US",),
        show_type="Scripted",
        runtime_minutes=60,
        seasons=(TmdbSeasonSummary("3624", 1, "Season 1", None, "2011-04-17", 10, None),),
    )


def _season() -> TmdbSeason:
    episode = TmdbEpisode(
        provider_id="tmdb",
        entity_type="episode",
        external_id="63056",
        parent_external_id="1399",
        season_number=1,
        episode_number=1,
        name="Winter Is Coming",
        overview="Ned Stark receives a royal visit.",
        air_date="2011-04-17",
        runtime_minutes=62,
        still_url="https://image.tmdb.org/t/p/w500/still.jpg",
        rating=8.0,
        vote_count=1000,
    )
    return TmdbSeason(
        provider_id="tmdb",
        entity_type="season",
        external_id="3624",
        parent_external_id="1399",
        season_number=1,
        name="Season 1",
        overview="The first season.",
        air_date="2011-04-17",
        poster_url="https://image.tmdb.org/t/p/w500/season.jpg",
        episodes=(episode,),
    )


def _episode() -> TmdbEpisode:
    return _season().episodes[0]


class _FakeLookup:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.error: ProviderError | None = None
        self.raises: Exception | None = None
        self.delay = 0.0
        self.page = _page()
        self.detail = _detail()
        self.season_result = _season()
        self.episode_result = _episode()

    def _record(self, name: str, kwargs: dict[str, Any]) -> None:
        self.calls.append((name, kwargs))
        if self.raises is not None:
            raise self.raises
        if self.error is not None:
            raise self.error

    async def _maybe_delay(self) -> None:
        if self.delay:
            await asyncio.sleep(self.delay)

    async def search_works(self, **kwargs: Any) -> TmdbPage:
        self._record("search_works", kwargs)
        await self._maybe_delay()
        return self.page

    async def discover_works(self, **kwargs: Any) -> TmdbPage:
        self._record("discover_works", kwargs)
        await self._maybe_delay()
        return self.page

    async def work(self, **kwargs: Any) -> TmdbWorkDetail:
        self._record("work", kwargs)
        await self._maybe_delay()
        return self.detail

    async def season(self, **kwargs: Any) -> TmdbSeason:
        self._record("season", kwargs)
        await self._maybe_delay()
        return self.season_result

    async def episode(self, **kwargs: Any) -> TmdbEpisode:
        self._record("episode", kwargs)
        await self._maybe_delay()
        return self.episode_result

    async def connection_probe(self) -> str | None:
        self.calls.append(("connection_probe", {}))
        return "https://image.tmdb.org/t/p/"


def _service(
    lookup: _FakeLookup | None = None,
    *,
    state: TmdbSourceState | None = None,
    timeout_seconds: float = 3.0,
) -> TmdbService:
    fake = lookup or _FakeLookup()
    return TmdbService(
        lookup=lambda: fake,
        state=lambda: (
            state or TmdbSourceState(enabled=True, deployment_locked=False, configured=True)
        ),
        timeout_seconds=timeout_seconds,
    )


def _code(operation: Any) -> str:
    with pytest.raises(ServiceError) as captured:
        asyncio.run(operation())
    return captured.value.code


def test_source_state_gates_every_read() -> None:
    lookup = _FakeLookup()
    locked = TmdbService(
        lookup=lambda: lookup,
        state=lambda: TmdbSourceState(enabled=True, deployment_locked=True, configured=True),
    )
    assert _code(lambda: locked.search(_context(), query="dune")) == "source_deployment_locked"

    disabled = TmdbService(
        lookup=lambda: lookup,
        state=lambda: TmdbSourceState(enabled=False, deployment_locked=False, configured=True),
    )
    assert _code(lambda: disabled.search(_context(), query="dune")) == "source_disabled"

    unconfigured = TmdbService(
        lookup=lambda: lookup,
        state=lambda: TmdbSourceState(enabled=True, deployment_locked=False, configured=False),
    )
    assert (
        _code(lambda: unconfigured.search(_context(), query="dune")) == "source_needs_configuration"
    )

    missing = TmdbService(
        lookup=lambda: None,
        state=lambda: TmdbSourceState(enabled=True, deployment_locked=False, configured=True),
    )
    assert _code(lambda: missing.search(_context(), query="dune")) == "source_disabled"
    assert lookup.calls == []


def test_service_requires_catalog_read_scope() -> None:
    service = _service()
    assert (
        _code(lambda: service.search(_context(scopes=frozenset({"catalog.manage"})), query="x"))
        == "permission_denied"
    )


def test_search_maps_arguments_and_uses_configured_language() -> None:
    lookup = _FakeLookup()
    service = _service(
        lookup,
        state=TmdbSourceState(
            enabled=True, deployment_locked=False, configured=True, language="en-US"
        ),
    )
    page = asyncio.run(service.search(_context(), query="  dune  ", media_type="all", page=2))
    assert page is lookup.page
    assert lookup.calls == [
        (
            "search_works",
            {"query": "dune", "media_type": "all", "page": 2, "language": "en-US"},
        )
    ]


def test_search_defaults_to_zh_cn_and_allows_explicit_language() -> None:
    lookup = _FakeLookup()
    service = _service(lookup)
    asyncio.run(service.search(_context(), query="dune"))
    asyncio.run(service.search(_context(), query="dune", language="en-US"))
    assert lookup.calls[0][1]["language"] == "zh-CN"
    assert lookup.calls[1][1]["language"] == "en-US"


@pytest.mark.parametrize(
    ("kwargs", "code"),
    [
        ({"query": ""}, "invalid_query"),
        ({"query": "x" * 201}, "invalid_query"),
        ({"query": "x", "media_type": "person"}, "invalid_media_type"),
        ({"query": "x", "page": 0}, "invalid_page"),
        ({"query": "x", "page": 501}, "invalid_page"),
        ({"query": "x", "language": "ja-JP"}, "invalid_language"),
    ],
)
def test_search_rejects_invalid_arguments(kwargs: dict[str, Any], code: str) -> None:
    lookup = _FakeLookup()
    service = _service(lookup)
    assert _code(lambda: service.search(_context(), **kwargs)) == code
    assert lookup.calls == []


def test_discover_normalizes_country_and_rejects_invalid_combinations() -> None:
    lookup = _FakeLookup()
    service = _service(lookup)
    asyncio.run(service.discover(_context(), media_type="tv", country="cn", category="variety"))
    assert lookup.calls[-1] == (
        "discover_works",
        {
            "media_type": "tv",
            "country": "CN",
            "category": "variety",
            "page": 1,
            "language": "zh-CN",
        },
    )
    assert (
        _code(lambda: service.discover(_context(), media_type="movie", category="variety"))
        == "invalid_category"
    )
    assert _code(lambda: service.discover(_context(), media_type="tv", country="CHN")) == (
        "invalid_country"
    )
    assert _code(lambda: service.discover(_context(), media_type="all")) == "invalid_media_type"
    # Rejected combinations never reach the provider.
    assert len(lookup.calls) == 1


def test_work_season_and_episode_validate_identifiers_and_ranges() -> None:
    lookup = _FakeLookup()
    service = _service(lookup)
    assert (
        _code(lambda: service.get_work(_context(), media_type="all", external_id="1"))
        == "invalid_media_type"
    )
    assert (
        _code(lambda: service.get_work(_context(), media_type="movie", external_id="abc"))
        == "invalid_external_id"
    )
    assert _code(lambda: service.get_season(_context(), external_id="1", season_number=-1)) == (
        "invalid_season_number"
    )
    assert (
        _code(
            lambda: service.get_episode(
                _context(), external_id="1", season_number=1, episode_number=0
            )
        )
        == "invalid_episode_number"
    )
    assert lookup.calls == []


def test_work_season_and_episode_forward_dtos_and_allow_specials() -> None:
    lookup = _FakeLookup()
    service = _service(lookup)
    detail = asyncio.run(
        service.get_work(_context(), media_type="tv", external_id="1399", language="en-US")
    )
    season = asyncio.run(service.get_season(_context(), external_id="1399", season_number=0))
    episode = asyncio.run(
        service.get_episode(_context(), external_id="1399", season_number=0, episode_number=1)
    )
    assert detail is lookup.detail
    assert season is lookup.season_result
    assert episode is lookup.episode_result
    assert lookup.calls[1][1]["season_number"] == 0


@pytest.mark.parametrize(
    ("kind", "code"),
    [
        ("unauthorized", "upstream_auth_failed"),
        ("not_found", "not_found"),
        ("timeout", "upstream_timeout"),
        ("unavailable", "upstream_unavailable"),
        ("invalid_response", "upstream_unavailable"),
        ("source_disabled", "source_disabled"),
    ],
)
def test_provider_errors_map_to_safe_service_codes(kind: str, code: str) -> None:
    lookup = _FakeLookup()
    lookup.error = ProviderError(kind)  # type: ignore[arg-type]
    service = _service(lookup)
    assert _code(lambda: service.search(_context(), query="dune")) == code


def test_rate_limit_keeps_retry_after_hint() -> None:
    lookup = _FakeLookup()
    lookup.error = ProviderError("rate_limited", retry_after_seconds=7)
    service = _service(lookup)
    with pytest.raises(ServiceError) as captured:
        asyncio.run(service.search(_context(), query="dune"))
    assert captured.value.code == "rate_limited"
    assert getattr(captured.value, "retry_after_seconds", None) == 7


def test_slow_provider_is_bounded_by_service_timeout() -> None:
    lookup = _FakeLookup()
    lookup.delay = 0.2
    service = _service(lookup, timeout_seconds=0.01)
    assert _code(lambda: service.search(_context(), query="dune")) == "upstream_timeout"


def test_unexpected_provider_failure_is_masked() -> None:
    lookup = _FakeLookup()
    lookup.raises = RuntimeError("upstream payload leaked")
    service = _service(lookup)
    with pytest.raises(ServiceError) as captured:
        asyncio.run(service.search(_context(), query="dune"))
    assert captured.value.code == "upstream_unavailable"
    assert "leaked" not in str(captured.value)


def test_state_language_falls_back_to_zh_cn_when_unsupported() -> None:
    lookup = _FakeLookup()
    service = _service(
        lookup,
        state=TmdbSourceState(
            enabled=True, deployment_locked=False, configured=True, language="fr-FR"
        ),
    )
    asyncio.run(service.search(_context(), query="dune"))
    assert lookup.calls[0][1]["language"] == "zh-CN"


def test_page_dto_keeps_next_page_contract() -> None:
    service = _service()
    page = asyncio.run(service.search(_context(), query="dune"))
    assert page.source_id == "tmdb.api"
    assert page.next_page == 2
    assert page.items[0].external_id == "603"
    assert replace(page, page=2, next_page=None).next_page is None
