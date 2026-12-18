from __future__ import annotations

import asyncio

import pytest

from otakuneko_services.contracts import ServiceError
from otakuneko_services.library import LibraryService
from otakuneko_services.progress import (
    CompletionProgress,
    EpisodicProgress,
    ProgressService,
    ReadingProgress,
)


def _run(awaitable):
    return asyncio.run(awaitable)


def test_local_media_library_and_typed_progress_without_provider(
    owner_and_context, sqlite_repositories
):
    _, owner, _, context = owner_and_context
    library = LibraryService(sqlite_repositories)
    media = _run(
        library.create_local_media(
            context,
            title="Locally Added Book",
            media_type="book",
            entity_kind="edition",
            request_key="media-1",
        )
    )
    item = _run(
        library.add_item(
            context,
            media.media_id,
            status="in_progress",
            expected_revision=0,
            request_key="library-1",
        )
    )

    progress = ProgressService(sqlite_repositories)
    first = _run(
        progress.set_record(
            context,
            media.media_id,
            EpisodicProgress(watched_count=3, total_units=None),
            unit_kind="chapter",
            expected_revision=0,
            request_key="progress-1",
        )
    )
    updated = _run(
        progress.put(
            context,
            media.media_id,
            EpisodicProgress(watched_count=4, total_units=None),
            unit_kind="chapter",
            expected_revision=first.revision,
            request_key="progress-2",
        )
    )

    assert item.owner_id == owner.user_id
    assert first.revision == 1
    assert updated.revision == 2
    assert updated.payload.watched_count == 4


@pytest.mark.parametrize(
    "payload,unit_kind",
    [
        (CompletionProgress(completed=True), "chapter"),
        (EpisodicProgress(watched_count=-1, total_units=None), "episode"),
        (ReadingProgress(unit="percent", position=105, total=None), ""),
    ],
)
def test_progress_rejects_invalid_kind_unit_or_values(
    owner_and_context, sqlite_repositories, payload, unit_kind
):
    _, _, _, context = owner_and_context
    library = LibraryService(sqlite_repositories)
    media = _run(
        library.create_local_media(
            context, title="A Book", media_type="book", entity_kind="edition", request_key="media-1"
        )
    )
    _run(library.add(context, media.media_id, expected_revision=0, request_key="library-1"))

    with pytest.raises(ServiceError):
        _run(
            ProgressService(sqlite_repositories).put(
                context,
                media.media_id,
                payload,
                unit_kind=unit_kind,
                expected_revision=0,
                request_key="invalid-progress",
            )
        )


def test_progress_requires_library_membership_and_does_not_create_activity(
    owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    media = _run(
        LibraryService(sqlite_repositories).create_local_media(
            context, title="Film", media_type="movie", entity_kind="work", request_key="media-1"
        )
    )

    with pytest.raises(ServiceError, match="not_found"):
        _run(
            ProgressService(sqlite_repositories).put(
                context,
                media.media_id,
                CompletionProgress(completed=True),
                unit_kind="",
                expected_revision=0,
                request_key="missing-library-progress",
            )
        )

    with sqlite_repositories.transaction() as repositories:
        count = repositories.execute(
            "SELECT count(*) AS count FROM consumption_activities"
        ).fetchone()["count"]
    assert count == 0


def test_revision_mismatch_does_not_overwrite(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    library = LibraryService(sqlite_repositories)
    media = _run(
        library.create_local_media(
            context, title="Film", media_type="movie", entity_kind="work", request_key="media-1"
        )
    )
    _run(library.add(context, media.media_id, expected_revision=0, request_key="library-1"))
    progress = ProgressService(sqlite_repositories)
    _run(
        progress.put(
            context,
            media.media_id,
            CompletionProgress(completed=False),
            unit_kind="",
            expected_revision=0,
            request_key="progress-1",
        )
    )

    with pytest.raises(ServiceError, match="revision_mismatch"):
        _run(
            progress.put(
                context,
                media.media_id,
                CompletionProgress(completed=True),
                unit_kind="",
                expected_revision=0,
                request_key="progress-2",
            )
        )


def test_library_tags_partial_update_and_keyset_pages(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    library = LibraryService(sqlite_repositories)
    first_media = _run(
        library.create_local_media(
            context, title="First", media_type="book", entity_kind="work", request_key="media-1"
        )
    )
    second_media = _run(
        library.create_local_media(
            context, title="Second", media_type="movie", entity_kind="work", request_key="media-2"
        )
    )
    first = _run(
        library.add(
            context,
            first_media.media_id,
            status="in_progress",
            tags=["Reading", "2026"],
            expected_revision=0,
            request_key="library-1",
        )
    )
    _run(
        library.add(
            context,
            second_media.media_id,
            tags=["Film"],
            expected_revision=0,
            request_key="library-2",
        )
    )

    updated = _run(
        library.update_item(
            context,
            first.library_item_id,
            {"notes": "keep going"},
            expected_revision=first.revision,
            request_key="library-update-1",
        )
    )
    first_page = _run(library.list_items(context, limit=1))
    second_page = _run(library.list_items(context, limit=1, after=first_page.next_cursor))

    assert updated.notes == "keep going"
    assert updated.tags == ("Reading", "2026")
    assert _run(library.get_item(context, first.library_item_id)) == updated
    assert first_page.next_cursor
    assert len(first_page.items) == len(second_page.items) == 1
    assert first_page.items[0].library_item_id != second_page.items[0].library_item_id
    filtered = _run(
        library.list_items(
            context,
            status="in_progress",
            tag="ＲＥＡＤＩＮＧ",
            media_type="book",
            query="first",
        )
    )
    assert [item.library_item_id for item in filtered.items] == [first.library_item_id]


def test_progress_unit_states_are_relation_checked_and_deleted_with_record(
    owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    library = LibraryService(sqlite_repositories)
    season = _run(
        library.create_local_media(
            context,
            title="Season 1",
            media_type="anime",
            entity_kind="season",
            request_key="media-1",
        )
    )
    first = _run(
        library.create_local_media(
            context,
            title="Episode 1",
            media_type="anime",
            entity_kind="episode",
            request_key="media-2",
        )
    )
    second = _run(
        library.create_local_media(
            context,
            title="Episode 2",
            media_type="anime",
            entity_kind="episode",
            request_key="media-3",
        )
    )
    _run(library.add(context, season.media_id, request_key="library-1"))
    with sqlite_repositories.transaction() as tx:
        now = "2026-10-30T00:00:00+00:00"
        tx.create_media_relation(
            "10000000-0000-4000-8000-000000000001",
            "contains",
            season.media_id,
            first.media_id,
            "fake",
            now,
        )
        tx.create_media_relation(
            "10000000-0000-4000-8000-000000000002",
            "contains",
            season.media_id,
            second.media_id,
            "fake",
            now,
        )

    progress = ProgressService(sqlite_repositories)
    record = _run(
        progress.set_unit_states(
            context,
            season.media_id,
            "episode",
            [
                {"unit_media_id": first.media_id, "state": "watched", "position": {"seconds": 90}},
                {"unit_media_id": second.media_id, "state": "skipped", "position": None},
            ],
            expected_revision=0,
            request_key="units-1",
        )
    )
    view = _run(progress.get_progress(context, season.media_id))
    assert record.payload.watched_count == 1
    assert view.episodic_episode_watched == 1
    assert len(view.unit_states) == 2

    with pytest.raises(ServiceError, match="inconsistent_progress"):
        _run(
            progress.put(
                context,
                season.media_id,
                EpisodicProgress(watched_count=0, total_units=None),
                unit_kind="episode",
                expected_revision=1,
                request_key="progress-conflict",
            )
        )

    _run(
        progress.delete_record(
            context,
            record.progress_id,
            expected_revision=record.revision,
            request_key="progress-delete",
        )
    )
    cleared = _run(progress.get_progress(context, season.media_id))
    assert not cleared.records
    assert not cleared.unit_states
    assert _run(library.get(context, season.media_id)).media_id == season.media_id


def test_reading_total_is_rejected_for_non_edition_media(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    library = LibraryService(sqlite_repositories)
    media = _run(
        library.create_local_media(
            context,
            title="Collected Manga Work",
            media_type="book",
            entity_kind="work",
            request_key="work-media",
        )
    )
    _run(library.add(context, media.media_id, expected_revision=0, request_key="work-library"))

    with pytest.raises(ServiceError, match="invalid_progress_payload"):
        _run(
            ProgressService(sqlite_repositories).put(
                context,
                media.media_id,
                ReadingProgress(unit="page", position=20, total=100),
                unit_kind="",
                expected_revision=0,
                request_key="work-reading-total",
            )
        )


def test_idempotency_reservation_is_unique_and_completed_result_replays(
    owner_and_context, sqlite_repositories
):
    from otakuneko_services.context import begin_idempotent_write, finish_idempotent_write

    _, _, _, context = owner_and_context
    args = {"media_id": "media-1", "status": "planned"}
    with sqlite_repositories.transaction() as tx:
        assert (
            begin_idempotent_write(
                tx, context, action="library.update", request_key="same-key", arguments=args
            )
            is None
        )
        with pytest.raises(ServiceError, match="request_key_reused"):
            begin_idempotent_write(
                tx,
                context,
                action="library.update",
                request_key="same-key",
                arguments={"media_id": "media-1", "status": "completed"},
            )
        with pytest.raises(ServiceError, match="request_in_progress"):
            begin_idempotent_write(
                tx, context, action="library.update", request_key="same-key", arguments=args
            )
        finish_idempotent_write(
            tx,
            context,
            action="library.update",
            request_key="same-key",
            arguments=args,
            result={"revision": 2},
        )

    with sqlite_repositories.transaction() as tx:
        assert begin_idempotent_write(
            tx, context, action="library.update", request_key="same-key", arguments=args
        ) == {"revision": 2}
