from __future__ import annotations

import asyncio
from typing import Any

import pytest

from otakuneko_services.contracts import ServiceError
from otakuneko_services.library import LibraryService


def _run(awaitable: Any) -> Any:
    return asyncio.run(awaitable)


def _collect(library: LibraryService, context: Any, *, title: str, status: str, key: str) -> Any:
    async def create() -> Any:
        media = await library.create_local_media(
            context,
            title=title,
            media_type="anime",
            entity_kind="work",
            request_key=f"{key}-media",
        )
        return await library.add(context, media.media_id, status=status, request_key=key)

    return _run(create())


def test_lookup_returns_collection_state_for_requested_media_ids(
    owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    library = LibraryService(sqlite_repositories)
    first = _collect(library, context, title="Owned Anime", status="in_progress", key="lookup-1")
    second = _collect(library, context, title="Planned Anime", status="planned", key="lookup-2")
    unused = _run(
        library.create_local_media(
            context,
            title="Never Collected",
            media_type="anime",
            entity_kind="work",
            request_key="lookup-unused",
        )
    )

    result = _run(
        library.lookup_media(
            context, (first.media_id, second.media_id, unused.media_id, first.media_id)
        )
    )

    by_media = {entry.media_id: entry for entry in result.items}
    assert set(by_media) == {first.media_id, second.media_id}
    assert by_media[first.media_id].library_item_id == first.library_item_id
    assert by_media[first.media_id].status == "in_progress"
    assert by_media[second.media_id].status == "planned"


def test_lookup_rejects_empty_and_oversized_batches(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    library = LibraryService(sqlite_repositories)

    with pytest.raises(ServiceError) as empty:
        _run(library.lookup_media(context, ()))
    assert empty.value.code == "invalid_arguments"

    with pytest.raises(ServiceError) as oversized:
        _run(library.lookup_media(context, tuple(f"media-{index}" for index in range(51))))
    assert oversized.value.code == "invalid_arguments"
