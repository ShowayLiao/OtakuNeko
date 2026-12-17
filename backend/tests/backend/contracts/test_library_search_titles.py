from __future__ import annotations

import asyncio
from typing import Any
from uuid import uuid4

from otakuneko_services.contracts import utc_now
from otakuneko_services.library import LibraryService
from otakuneko_services.normalization import normalize_catalog_title


def _run[T](awaitable: Any) -> T:
    return asyncio.run(awaitable)


def _add_item(library: LibraryService, context: Any, *, title: str, request_key: str) -> str:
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


def _add_translated_title(
    repositories: Any, media_id: str, title: str, *, language: str = "zh"
) -> None:
    with repositories.transaction() as tx:
        tx.upsert_title(
            str(uuid4()),
            media_id,
            title=title,
            title_type="translated",
            language=language,
            normalized_title=normalize_catalog_title(title),
            source="test.provider",
            source_updated_at=None,
            is_primary=False,
            now=utc_now().isoformat(),
        )


def _search(context: Any, repositories: Any, query: str) -> set[str]:
    page = _run(LibraryService(repositories).list_items(context, query=query, limit=100))
    return {item.media_id for item in page.items}


def test_library_search_matches_translated_title(
    owner_and_context: Any, sqlite_repositories: Any
) -> None:
    _, _, _, context = owner_and_context
    library = LibraryService(sqlite_repositories)
    media_id = _add_item(library, context, title="月がきれい", request_key="tsuki")
    _add_translated_title(sqlite_repositories, media_id, "月色真美")

    assert _search(context, sqlite_repositories, "月色") == {media_id}
    assert _search(context, sqlite_repositories, "月色真美") == {media_id}
    assert _search(context, sqlite_repositories, "月") == {media_id}


def test_library_search_escapes_like_wildcards(
    owner_and_context: Any, sqlite_repositories: Any
) -> None:
    _, _, _, context = owner_and_context
    library = LibraryService(sqlite_repositories)
    percent_media = _add_item(library, context, title="100% Orange Juice", request_key="percent")
    _add_item(library, context, title="Plain Title", request_key="plain")

    assert _search(context, sqlite_repositories, "%") == {percent_media}
    assert _search(context, sqlite_repositories, "ORANGE") == {percent_media}
    assert _search(context, sqlite_repositories, "_") == set()
