from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from contextlib import AbstractContextManager
from typing import Any

from otakuneko_infrastructure.provider_registry import ProviderRegistry
from otakuneko_services.catalog import CatalogService
from otakuneko_services.contracts import LibraryProgressSummary, utc_now
from otakuneko_services.library import LibraryService
from otakuneko_services.media_reads import project_details, project_library_page
from otakuneko_services.progress import (
    CompletionProgress,
    EpisodicProgress,
    ProgressService,
    ReadingProgress,
)


def _run[T](awaitable: Awaitable[T]) -> T:
    return asyncio.run(awaitable)


def _add_media(
    library: LibraryService,
    context: Any,
    *,
    title: str,
    request_key: str,
    media_type: str = "anime",
    entity_kind: str = "work",
    tags: tuple[str, ...] = (),
) -> str:
    media = _run(
        library.create_local_media(
            context,
            title=title,
            media_type=media_type,
            entity_kind=entity_kind,
            request_key=f"media-{request_key}",
        )
    )
    _run(
        library.add(
            context,
            media.media_id,
            status="in_progress",
            tags=list(tags),
            expected_revision=0,
            request_key=f"item-{request_key}",
        )
    )
    return media.media_id


def _set_progress(
    progress: ProgressService,
    context: Any,
    media_id: str,
    payload: EpisodicProgress | CompletionProgress | ReadingProgress,
    *,
    unit_kind: str,
    request_key: str,
) -> None:
    _run(
        progress.put(
            context,
            media_id,
            payload,
            unit_kind=unit_kind,
            expected_revision=0,
            request_key=f"progress-{request_key}",
        )
    )


def _seed_image(
    repositories: Any,
    media_id: str,
    *,
    image_kind: str,
    url: str,
    source_id: str,
) -> None:
    with repositories.transaction() as tx:
        tx.upsert_image(
            media_id,
            source_id,
            image_kind,
            url,
            provider="test.provider",
            fetched_at=utc_now().isoformat(),
            source_updated_at=None,
            storage_policy_ref="test",
        )


def _page_items(context: Any, repositories: Any, *, limit: int = 50) -> dict[str, Any]:
    page = _run(LibraryService(repositories).list_items(context, limit=limit))
    return {item.media_id: item for item in page.items}


def _catalog(repositories: Any) -> CatalogService:
    registry = ProviderRegistry([], enabled_provider_ids=frozenset())
    return CatalogService(repositories, registry)


class _TransactionProxy:
    """Counts transaction method calls while forwarding them to the real tx."""

    def __init__(self, transaction: Any, calls: list[str]) -> None:
        self._transaction = transaction
        self._calls = calls

    def __getattr__(self, name: str) -> Any:
        value = getattr(self._transaction, name)
        if not callable(value):
            return value

        def record(*args: Any, **kwargs: Any) -> Any:
            self._calls.append(name)
            return value(*args, **kwargs)

        return record


class _CountingTransaction:
    def __init__(
        self,
        transaction: AbstractContextManager[Any],
        calls: list[str],
    ) -> None:
        self._transaction = transaction
        self._calls = calls

    def __enter__(self) -> _TransactionProxy:
        return _TransactionProxy(self._transaction.__enter__(), self._calls)

    def __exit__(self, *args: Any) -> Any:
        return self._transaction.__exit__(*args)


class _CountingRepositorySet:
    def __init__(self, repositories: Any) -> None:
        self._repositories = repositories
        self.calls: list[str] = []

    def transaction(self) -> AbstractContextManager[Any]:
        return _CountingTransaction(self._repositories.transaction(), self.calls)


def test_library_page_projects_cover_priority_and_missing_cover(
    owner_and_context: Any, sqlite_repositories: Any
) -> None:
    _, _, _, context = owner_and_context
    library = LibraryService(sqlite_repositories)

    thumbnail_only = _add_media(library, context, title="Thumbnail", request_key="thumb")
    _seed_image(
        sqlite_repositories,
        thumbnail_only,
        source_id="src-thumb",
        image_kind="thumbnail",
        url="https://img.test/thumb.jpg",
    )
    _seed_image(
        sqlite_repositories,
        thumbnail_only,
        source_id="src-backdrop",
        image_kind="backdrop",
        url="https://img.test/backdrop.jpg",
    )

    cover_media = _add_media(library, context, title="Cover", request_key="cover")
    _seed_image(
        sqlite_repositories,
        cover_media,
        source_id="src-cover",
        image_kind="cover",
        url="https://img.test/cover.jpg",
    )
    _seed_image(
        sqlite_repositories,
        cover_media,
        source_id="src-cover-thumb",
        image_kind="thumbnail",
        url="https://img.test/cover-thumb.jpg",
    )

    poster_media = _add_media(library, context, title="Poster", request_key="poster")
    _seed_image(
        sqlite_repositories,
        poster_media,
        source_id="src-poster",
        image_kind="poster",
        url="https://img.test/poster.jpg",
    )
    _seed_image(
        sqlite_repositories,
        poster_media,
        source_id="src-poster-cover",
        image_kind="cover",
        url="https://img.test/poster-cover.jpg",
    )

    backdrop_only = _add_media(library, context, title="Backdrop", request_key="backdrop")
    _seed_image(
        sqlite_repositories,
        backdrop_only,
        source_id="src-backdrop-only",
        image_kind="backdrop",
        url="https://img.test/only-backdrop.jpg",
    )

    empty = _add_media(library, context, title="Empty", request_key="empty")

    items = _page_items(context, sqlite_repositories)

    assert items[thumbnail_only].cover_url == "https://img.test/thumb.jpg"
    assert items[cover_media].cover_url == "https://img.test/cover.jpg"
    assert items[poster_media].cover_url == "https://img.test/poster.jpg"
    assert items[backdrop_only].cover_url is None
    assert items[empty].cover_url is None


def test_library_page_projects_each_progress_kind(
    owner_and_context: Any, sqlite_repositories: Any
) -> None:
    _, _, _, context = owner_and_context
    library = LibraryService(sqlite_repositories)
    progress = ProgressService(sqlite_repositories)

    reading = _add_media(
        library,
        context,
        title="Reading",
        request_key="reading",
        media_type="book",
        entity_kind="edition",
    )
    _set_progress(
        progress,
        context,
        reading,
        ReadingProgress(unit="page", position=42, total=300),
        unit_kind="",
        request_key="reading",
    )

    episodic = _add_media(library, context, title="Episodic", request_key="episodic")
    _set_progress(
        progress,
        context,
        episodic,
        EpisodicProgress(watched_count=3, total_units=24),
        unit_kind="volume",
        request_key="episodic",
    )

    unknown_total = _add_media(library, context, title="UnknownTotal", request_key="unknown")
    _set_progress(
        progress,
        context,
        unknown_total,
        EpisodicProgress(watched_count=2, total_units=None),
        unit_kind="episode",
        request_key="unknown",
    )

    completed = _add_media(library, context, title="Completed", request_key="completed")
    _set_progress(
        progress,
        context,
        completed,
        CompletionProgress(completed=True),
        unit_kind="",
        request_key="completed",
    )

    not_completed = _add_media(library, context, title="NotCompleted", request_key="open")
    _set_progress(
        progress,
        context,
        not_completed,
        CompletionProgress(completed=False),
        unit_kind="",
        request_key="open",
    )

    without_progress = _add_media(library, context, title="NoProgress", request_key="none")

    items = _page_items(context, sqlite_repositories)

    assert items[reading].progress == LibraryProgressSummary(
        kind="reading", unit_kind="page", current=42, total=300
    )
    assert items[episodic].progress == LibraryProgressSummary(
        kind="episodic", unit_kind="volume", current=3, total=24
    )
    assert items[unknown_total].progress == LibraryProgressSummary(
        kind="episodic", unit_kind="episode", current=2, total=None
    )
    assert items[completed].progress == LibraryProgressSummary(
        kind="completion", unit_kind="", current=1, total=1
    )
    assert items[not_completed].progress == LibraryProgressSummary(
        kind="completion", unit_kind="", current=0, total=1
    )
    assert items[without_progress].progress is None


def test_progress_summary_priority_prefers_episode_then_volume_then_chapter(
    owner_and_context: Any, sqlite_repositories: Any
) -> None:
    _, _, _, context = owner_and_context
    library = LibraryService(sqlite_repositories)
    progress = ProgressService(sqlite_repositories)

    media_id = _add_media(
        library,
        context,
        title="Priority",
        request_key="priority",
        media_type="book",
        entity_kind="edition",
    )
    _set_progress(
        progress,
        context,
        media_id,
        ReadingProgress(unit="page", position=10, total=100),
        unit_kind="",
        request_key="priority-reading",
    )
    items = _page_items(context, sqlite_repositories)
    assert items[media_id].progress == LibraryProgressSummary(
        kind="reading", unit_kind="page", current=10, total=100
    )

    _set_progress(
        progress,
        context,
        media_id,
        EpisodicProgress(watched_count=4, total_units=20),
        unit_kind="chapter",
        request_key="priority-chapter",
    )
    items = _page_items(context, sqlite_repositories)
    assert items[media_id].progress == LibraryProgressSummary(
        kind="episodic", unit_kind="chapter", current=4, total=20
    )

    _set_progress(
        progress,
        context,
        media_id,
        EpisodicProgress(watched_count=3, total_units=8),
        unit_kind="volume",
        request_key="priority-volume",
    )
    items = _page_items(context, sqlite_repositories)
    assert items[media_id].progress == LibraryProgressSummary(
        kind="episodic", unit_kind="volume", current=3, total=8
    )

    _set_progress(
        progress,
        context,
        media_id,
        EpisodicProgress(watched_count=5, total_units=12),
        unit_kind="episode",
        request_key="priority-episode",
    )
    items = _page_items(context, sqlite_repositories)
    assert items[media_id].progress == LibraryProgressSummary(
        kind="episodic", unit_kind="episode", current=5, total=12
    )


def test_library_page_batches_projection_queries_regardless_of_page_size(
    owner_and_context: Any, sqlite_repositories: Any
) -> None:
    _, _, _, context = owner_and_context
    library = LibraryService(sqlite_repositories)

    media_ids = [
        _add_media(library, context, title=f"Batch {index}", request_key=f"batch-{index}")
        for index in range(3)
    ]
    for index, media_id in enumerate(media_ids):
        _seed_image(
            sqlite_repositories,
            media_id,
            source_id=f"src-batch-{index}",
            image_kind="poster",
            url=f"https://img.test/batch-{index}.jpg",
        )

    counted = _CountingRepositorySet(sqlite_repositories)
    counted_library = LibraryService(counted)
    _run(counted_library.list_items(context, limit=1))
    single_page_calls = list(counted.calls)

    counted.calls.clear()
    _run(counted_library.list_items(context, limit=3))
    full_page_calls = list(counted.calls)

    for calls in (single_page_calls, full_page_calls):
        assert calls.count("list_library_items") == 1
        assert calls.count("list_library_item_tags_batch") == 1
        assert calls.count("list_cover_images_batch") == 1
        assert calls.count("list_progress_batch") == 1
        assert calls.count("list_ratings_batch") == 1
        assert "get_library_item_tags" not in calls
        assert "list_images" not in calls
        assert "list_ratings" not in calls

    # A page of three items must not add per-item projection queries.
    assert len(single_page_calls) == len(full_page_calls)


def test_media_details_projects_cover_and_library_item(
    owner_and_context: Any, sqlite_repositories: Any
) -> None:
    _, _, _, context = owner_and_context
    library = LibraryService(sqlite_repositories)
    progress = ProgressService(sqlite_repositories)
    catalog = _catalog(sqlite_repositories)

    member = _add_media(library, context, title="Member", request_key="member", tags=("favorite",))
    _seed_image(
        sqlite_repositories,
        member,
        source_id="src-member",
        image_kind="poster",
        url="https://img.test/member-poster.jpg",
    )
    _set_progress(
        progress,
        context,
        member,
        EpisodicProgress(watched_count=2, total_units=12),
        unit_kind="episode",
        request_key="member",
    )
    library_row = _page_items(context, sqlite_repositories)[member]

    details = _run(catalog.get_media(context, member))
    assert details.cover_url == "https://img.test/member-poster.jpg"
    assert details.library_item_id == library_row.library_item_id
    assert details.library_item is not None
    assert details.library_item.library_item_id == library_row.library_item_id
    assert details.library_item.tags == ("favorite",)
    assert details.library_item.cover_url == "https://img.test/member-poster.jpg"
    assert details.library_item.progress == LibraryProgressSummary(
        kind="episodic", unit_kind="episode", current=2, total=12
    )

    not_member = _run(
        library.create_local_media(
            context,
            title="Not Member",
            media_type="anime",
            entity_kind="work",
            request_key="media-not-member",
        )
    )
    _seed_image(
        sqlite_repositories,
        not_member.media_id,
        source_id="src-not-member",
        image_kind="cover",
        url="https://img.test/not-member-cover.jpg",
    )
    not_member_details = _run(catalog.get_media(context, not_member.media_id))
    assert not_member_details.cover_url == "https://img.test/not-member-cover.jpg"
    assert not_member_details.library_item is None
    assert not_member_details.library_item_id is None

    without_cover = _run(
        library.create_local_media(
            context,
            title="Without Cover",
            media_type="anime",
            entity_kind="work",
            request_key="media-without-cover",
        )
    )
    without_cover_details = _run(catalog.get_media(context, without_cover.media_id))
    assert without_cover_details.cover_url is None
    assert without_cover_details.library_item is None


def test_mcp_projections_expose_cover_and_progress_additively(
    owner_and_context: Any, sqlite_repositories: Any
) -> None:
    _, _, _, context = owner_and_context
    library = LibraryService(sqlite_repositories)
    progress = ProgressService(sqlite_repositories)
    catalog = _catalog(sqlite_repositories)

    media_id = _add_media(library, context, title="Mcp", request_key="mcp")
    _seed_image(
        sqlite_repositories,
        media_id,
        source_id="src-mcp",
        image_kind="poster",
        url="https://img.test/mcp-poster.jpg",
    )
    _set_progress(
        progress,
        context,
        media_id,
        EpisodicProgress(watched_count=1, total_units=6),
        unit_kind="episode",
        request_key="mcp",
    )

    details = _run(catalog.get_media(context, media_id))
    projected = project_details(details)
    assert projected["cover_url"] == "https://img.test/mcp-poster.jpg"
    assert projected["library_item"]["media_id"] == media_id
    assert projected["library_item"]["progress"] == {
        "kind": "episodic",
        "unit_kind": "episode",
        "current": 1,
        "total": 6,
    }

    page = _run(library.list_items(context, limit=20))
    projected_page = project_library_page(page)
    row = projected_page["items"][0]
    assert row["cover_url"] == "https://img.test/mcp-poster.jpg"
    assert row["progress"] == {
        "kind": "episodic",
        "unit_kind": "episode",
        "current": 1,
        "total": 6,
    }


def test_update_item_projects_cover_and_progress_like_list(
    owner_and_context: Any, sqlite_repositories: Any
) -> None:
    """PATCH-library-item responses must carry the same read projection as list_items."""
    _, _, _, context = owner_and_context
    library = LibraryService(sqlite_repositories)
    progress = ProgressService(sqlite_repositories)

    media_id = _add_media(
        library,
        context,
        title="Pin Target",
        request_key="pin-projection",
        media_type="book",
        entity_kind="edition",
    )
    _seed_image(
        sqlite_repositories,
        media_id,
        source_id="src-pin",
        image_kind="poster",
        url="https://img.test/pin.jpg",
    )
    _set_progress(
        progress,
        context,
        media_id,
        ReadingProgress(unit="page", position=10, total=100),
        unit_kind="",
        request_key="pin-projection-progress",
    )

    listed = _page_items(context, sqlite_repositories)[media_id]
    assert listed.cover_url == "https://img.test/pin.jpg"

    updated = _run(
        library.update_item(
            context,
            listed.library_item_id,
            {"pinned": True},
            expected_revision=listed.revision,
            request_key="pin-projection-update",
        )
    )

    assert updated.pinned is True
    assert updated.cover_url == listed.cover_url
    assert updated.display_title == listed.display_title
    assert updated.progress == listed.progress

    replayed = _run(
        library.update_item(
            context,
            listed.library_item_id,
            {"pinned": True},
            expected_revision=listed.revision,
            request_key="pin-projection-update",
        )
    )

    assert replayed.revision == updated.revision
    assert replayed.pinned is True
    assert replayed.cover_url == listed.cover_url
    assert replayed.display_title == listed.display_title
    assert replayed.progress == listed.progress
