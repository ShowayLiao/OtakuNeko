"""The TMDB read tools expose the identity a ``library_collect`` call can use.

``TmdbCandidate``/``TmdbWorkDetail`` carry the *catalog* entity kind (``work``),
but the TMDB provider reference is keyed by the media type (``movie``/``tv``, see
``TmdbLookup._ENTITY_KINDS``). A tool payload that echoes the catalog kind makes
an agent collect the wrong external reference, so these projections must publish
the media type as ``entity_type``.
"""

from __future__ import annotations

from types import SimpleNamespace

from otakuneko_backend.mcp import tmdb_tools


def test_search_results_expose_the_tmdb_reference_type() -> None:
    candidate = SimpleNamespace(
        provider_id="tmdb",
        entity_type="work",
        external_id="1391021",
        media_type="movie",
        title="欢迎来龙餐馆",
        original_title="Welcome to the Dragon Restaurant",
        overview="",
        release_date="2026-12-01",
        poster_url=None,
        genre_ids=(12,),
        rating=7.5,
        vote_count=12,
    )

    payload = tmdb_tools._candidate_payload(candidate)

    assert payload["entity_type"] == "movie"
    assert payload["external_id"] == "1391021"


def test_work_detail_exposes_the_tmdb_reference_type() -> None:
    work = SimpleNamespace(
        provider_id="tmdb",
        entity_type="work",
        external_id="1399",
        media_type="tv",
        title="Show",
        original_title="Show",
        overview="",
        release_date=None,
        poster_url=None,
        genre_ids=(),
        genre_names=(),
        origin_countries=(),
        show_type=None,
        runtime_minutes=None,
        seasons=(),
    )

    payload = tmdb_tools._work_payload(work)

    assert payload["entity_type"] == "tv"
    assert payload["external_id"] == "1399"
