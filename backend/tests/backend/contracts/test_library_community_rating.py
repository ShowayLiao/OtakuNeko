from __future__ import annotations

import asyncio
from typing import Any

from otakuneko_services.contracts import LibraryCommunityRating, utc_now
from otakuneko_services.library import LibraryService
from otakuneko_services.media_reads import project_library_page


def _run[T](awaitable: Any) -> T:
    return asyncio.run(awaitable)


def _add_media(
    library: LibraryService,
    context: Any,
    *,
    title: str,
    request_key: str,
) -> str:
    media = _run(
        library.create_local_media(
            context,
            title=title,
            media_type="anime",
            entity_kind="work",
            request_key=f"media-{request_key}",
        )
    )
    _run(
        library.add(
            context,
            media.media_id,
            status="planned",
            expected_revision=0,
            request_key=f"item-{request_key}",
        )
    )
    return media.media_id


def _seed_rating(
    repositories: Any,
    media_id: str,
    *,
    source_id: str,
    provider: str,
    score: float,
    scale_min: float = 0.0,
    scale_max: float = 10.0,
    vote_count: int | None = None,
) -> None:
    with repositories.transaction() as tx:
        tx.upsert_rating(
            media_id,
            source_id,
            provider=provider,
            score=score,
            scale_min=scale_min,
            scale_max=scale_max,
            vote_count=vote_count,
            fetched_at=utc_now().isoformat(),
            source_updated_at=None,
            storage_policy_ref="test",
        )


def _item_by_media(page: Any, media_id: str) -> Any:
    return next(item for item in page.items if item.media_id == media_id)


def test_library_page_projects_community_rating_provider_priority(
    owner_and_context: Any, sqlite_repositories: Any
) -> None:
    _, _, _, context = owner_and_context
    library = LibraryService(sqlite_repositories)
    media_id = _add_media(library, context, title="Rated", request_key="rated")
    _seed_rating(
        sqlite_repositories,
        media_id,
        source_id="openlibrary.search",
        provider="openlibrary",
        score=4.2,
        vote_count=None,
    )
    _seed_rating(
        sqlite_repositories,
        media_id,
        source_id="tmdb.api",
        provider="tmdb",
        score=7.1,
        vote_count=50,
    )
    _seed_rating(
        sqlite_repositories,
        media_id,
        source_id="bangumi.public",
        provider="bangumi",
        score=8.63,
        vote_count=3155,
    )

    page = _run(library.list_items(context, limit=50))
    item = _item_by_media(page, media_id)
    assert item.community_rating == LibraryCommunityRating(
        score=8.63,
        scale_min=0.0,
        scale_max=10.0,
        provider="bangumi",
        vote_count=3155,
    )

    projected = project_library_page(page)
    row = next(row for row in projected["items"] if row["media_id"] == media_id)
    assert row["community_rating"] == {
        "score": 8.63,
        "scale_min": 0.0,
        "scale_max": 10.0,
        "provider": "bangumi",
        "vote_count": 3155,
    }


def test_library_page_breaks_same_provider_ties_by_source_id(
    owner_and_context: Any, sqlite_repositories: Any
) -> None:
    _, _, _, context = owner_and_context
    library = LibraryService(sqlite_repositories)
    media_id = _add_media(library, context, title="Tie", request_key="tie")
    _seed_rating(
        sqlite_repositories,
        media_id,
        source_id="bangumi.public",
        provider="bangumi",
        score=8.0,
    )
    _seed_rating(
        sqlite_repositories,
        media_id,
        source_id="bangumi.api",
        provider="bangumi",
        score=7.0,
    )

    item = _run(library.list_items(context, limit=50)).items[0]
    assert item.community_rating == LibraryCommunityRating(7.0, 0.0, 10.0, "bangumi", None)


def test_library_page_without_ratings_projects_null_community_rating(
    owner_and_context: Any, sqlite_repositories: Any
) -> None:
    _, _, _, context = owner_and_context
    library = LibraryService(sqlite_repositories)
    _add_media(library, context, title="Unrated", request_key="unrated")

    page = _run(library.list_items(context, limit=50))
    assert page.items[0].community_rating is None
    assert project_library_page(page)["items"][0]["community_rating"] is None
