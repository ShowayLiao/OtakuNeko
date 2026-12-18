"""Unit coverage for the internal TMDB wire payload projection."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from otakuneko_backend.internal_api import _tmdb_payload
from otakuneko_services.contracts import ServiceError


@dataclass(frozen=True, slots=True)
class _Candidate:
    provider_id: str = "tmdb"
    entity_type: str = "work"
    external_id: str = "1391021"
    media_type: str = "movie"
    title: str = "娆㈣繋鏉ラ緳椁愰"


@dataclass(frozen=True, slots=True)
class _Page:
    items: tuple[_Candidate, ...] = ()
    page: int = 1


@dataclass(frozen=True, slots=True)
class _Season:
    entity_type: str = "season"
    media_type: str = "tv"
    season_number: int = 1


@dataclass(frozen=True, slots=True)
class _NestedPage:
    results: tuple[tuple[_Candidate, ...], ...] = ()


def test_catalog_entity_kinds_are_projected_onto_provider_reference_types() -> None:
    payload = _tmdb_payload(
        _Page(
            items=(
                _Candidate(),
                _Candidate(entity_type="series", media_type="tv"),
            )
        )
    )

    assert payload["items"][0]["entity_type"] == "movie"
    assert payload["items"][1]["entity_type"] == "tv"
    assert payload["items"][0]["media_type"] == "movie"
    assert payload["items"][0]["title"] == "娆㈣繋鏉ラ緳椁愰"


def test_nested_candidates_are_projected_as_well() -> None:
    payload = _tmdb_payload(_NestedPage(results=((_Candidate(media_type="tv"),),)))

    assert payload["results"][0][0]["entity_type"] == "tv"


def test_non_reference_entity_types_are_preserved() -> None:
    assert _tmdb_payload(_Season())["entity_type"] == "season"


def test_non_dataclass_values_are_rejected() -> None:
    with pytest.raises(ServiceError) as failure:
        _tmdb_payload({"entity_type": "work"})

    assert failure.value.code == "internal_error"
