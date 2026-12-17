from __future__ import annotations

import asyncio
from typing import Any

import pytest

from otakuneko_services.contracts import ServiceError
from otakuneko_services.library import LibraryService
from otakuneko_services.library_query import (
    MAX_BATCH,
    LibraryQueryService,
)
from otakuneko_services.media_reads import project_library_query


def _run(awaitable: Any) -> Any:
    return asyncio.run(awaitable)


def _add(
    library: LibraryService,
    context: Any,
    *,
    title: str,
    media_type: str = "anime",
    status: str = "planned",
    rating: int | None = None,
    tags: tuple[str, ...] = (),
    key: str,
) -> Any:
    async def create() -> Any:
        media = await library.create_local_media(
            context,
            title=title,
            media_type=media_type,
            entity_kind="work",
            request_key=f"{key}-media",
        )
        return await library.add(
            context,
            media.media_id,
            status=status,
            rating=rating,
            tags=tags,
            request_key=key,
        )

    return _run(create())


def test_query_filters_rating_status_and_tags(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    library = LibraryService(sqlite_repositories)
    query = LibraryQueryService(sqlite_repositories)
    first = _add(
        library,
        context,
        title="Completed Anime",
        status="completed",
        rating=9,
        tags=("favourite", "rewatch"),
        key="q-1",
    )
    _add(library, context, title="Planned Manga", media_type="manga", rating=5, key="q-2")

    by_status = _run(query.query(context, statuses=("completed",)))
    assert [item.library_item_id for item in by_status.items] == [first.library_item_id]
    assert by_status.items[0].media_title == "Completed Anime"
    assert by_status.items[0].display_title == "Completed Anime"
    assert by_status.items[0].bangumi_id is None
    assert set(by_status.items[0].tags) == {"favourite", "rewatch"}
    projected = project_library_query(by_status)
    assert projected["items"][0]["display_title"] == "Completed Anime"
    assert projected["items"][0]["bangumi_id"] is None

    by_rating = _run(query.query(context, min_rating=8))
    assert [item.library_item_id for item in by_rating.items] == [first.library_item_id]

    by_tag = _run(query.query(context, tags=("Favourite",)))
    assert [item.library_item_id for item in by_tag.items] == [first.library_item_id]

    by_type = _run(query.query(context, media_types=("manga",)))
    assert len(by_type.items) == 1
    assert by_type.items[0].media_type == "manga"


def test_query_pages_with_cursor_and_keeps_stable_order(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    library = LibraryService(sqlite_repositories)
    query = LibraryQueryService(sqlite_repositories)
    created = [
        _add(library, context, title=f"Title {index}", key=f"p-{index}").library_item_id
        for index in range(5)
    ]

    seen: list[str] = []
    cursor = None
    for _ in range(10):
        page = _run(query.query(context, limit=2, after=cursor))
        seen.extend(item.library_item_id for item in page.items)
        cursor = page.next_cursor
        if cursor is None:
            break
    assert sorted(seen) == sorted(created)
    assert len(seen) == len(set(seen))


def test_stats_aggregates_status_rating_and_tags(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    library = LibraryService(sqlite_repositories)
    query = LibraryQueryService(sqlite_repositories)
    _add(library, context, title="A", status="completed", rating=8, tags=("Action",), key="s-1")
    _add(
        library,
        context,
        title="B",
        status="completed",
        rating=4,
        tags=("Action", "Quiet"),
        key="s-2",
    )
    _add(library, context, title="C", status="planned", key="s-3")

    stats = _run(query.stats(context))
    assert stats.total == 3
    assert stats.by_status == {"completed": 2, "planned": 1}
    assert stats.rated_count == 2
    assert stats.average_rating == 6.0
    assert stats.rating_histogram == {4: 1, 8: 1}
    assert stats.top_tags[0] == ("Action", 2)


def test_media_batch_returns_visible_metadata_and_bounds(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    library = LibraryService(sqlite_repositories)
    query = LibraryQueryService(sqlite_repositories)
    first = _add(library, context, title="First", media_type="anime", key="b-1")
    second = _add(library, context, title="Second", media_type="manga", key="b-2")

    items = _run(query.media_batch(context, (first.media_id, second.media_id, "unknown-media")))
    assert [item.media_id for item in items] == [first.media_id, second.media_id]
    assert items[0].title == "First"
    assert items[1].media_type == "manga"

    with pytest.raises(ServiceError, match="invalid_batch_size"):
        _run(query.media_batch(context, tuple(f"media-{index}" for index in range(MAX_BATCH + 1))))
    with pytest.raises(ServiceError, match="invalid_media_id"):
        _run(query.media_batch(context, ("",)))


def test_query_rejects_untrusted_filters_and_foreign_owner(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    library = LibraryService(sqlite_repositories)
    query = LibraryQueryService(sqlite_repositories)
    _add(library, context, title="Only", key="f-1")

    with pytest.raises(ServiceError, match="invalid_status"):
        _run(query.query(context, statuses=("archived",)))
    with pytest.raises(ServiceError, match="invalid_media_type"):
        _run(query.query(context, media_types=("hologram",)))
    with pytest.raises(ServiceError, match="invalid_limit"):
        _run(query.query(context, limit=0))
    with pytest.raises(ServiceError, match="invalid_rating_range"):
        _run(query.query(context, min_rating=9, max_rating=3))
    with pytest.raises(ServiceError, match="invalid_timestamp"):
        _run(query.query(context, created_from="not-a-date"))

    intruder = type(context)(
        principal_id="intruder",
        principal_kind="user",
        tenant_id=context.tenant_id,
        scopes=context.scopes,
        auth_method=context.auth_method,
        session_ref=context.session_ref,
        authorization_subject_ref="intruder",
        request_id="intruder-request",
    )
    with pytest.raises(ServiceError):
        _run(query.query(intruder))
