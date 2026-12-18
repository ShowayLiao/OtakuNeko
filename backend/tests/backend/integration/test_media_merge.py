from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from threading import Barrier, Event, local

import pytest
from tests.backend.support.fake_account_sync import (
    FakeConnector,
    RemoteCollectionPage,
    entry,
    setup_account_sync,
)

from otakuneko_infrastructure.media_merge_repository import MediaMergeRepository, MediaMergeStore
from otakuneko_services.contracts import ServiceError
from otakuneko_services.library import LibraryService
from otakuneko_services.media_merge import MediaMergeService, MergeChoice
from otakuneko_services.progress import EpisodicProgress, ProgressService


def _run(awaitable):
    return asyncio.run(awaitable)


def _maintain(context):
    return replace(context, scopes=context.scopes | {"catalog.maintain"})


def _media_id(repositories, external_id: str) -> str:
    with repositories.transaction() as tx:
        row = tx.execute(
            "SELECT media_id FROM media_external_refs WHERE provider='fake' "
            "AND entity_type='subject' AND external_id=?",
            (external_id,),
        ).fetchone()
    assert row is not None
    return str(row["media_id"])


def _prepare(context, repositories, remote_entries):
    connector = FakeConnector(pages=[remote_entries])
    account_sync, catalog = setup_account_sync(repositories, connector)
    external_ids = {item.ref.external_id for item in remote_entries.entries}
    for external_id in external_ids:
        _run(catalog.import_public(_maintain(context), external_id))
    binding = _run(
        account_sync.register_binding(
            context,
            provider="fake",
            credential="user-token",
            request_key="f2-test_media_merge-49-register_binding",
        )
    )
    snapshot = _run(
        account_sync.create_remote_snapshot(
            context,
            binding_id=binding.binding_id,
            credential="user-token",
            request_key="snapshot-1",
        )
    )
    return (
        account_sync,
        catalog,
        connector,
        binding,
        snapshot,
        MediaMergeService(MediaMergeStore(repositories)),
    )


def _add_library(context, repositories, media_id: str, *, rating: int = 2):
    return _run(
        LibraryService(repositories).add(
            context,
            media_id,
            status="planned",
            rating=rating,
            notes="local note",
            expected_revision=0,
            request_key=f"library-{media_id}",
        )
    )


def _selection(preview, external_id: str, field: str, choice: str) -> MergeChoice:
    row = next(
        item for item in preview.fields if item.external_id == external_id and item.field == field
    )
    return MergeChoice(item_id=row.item_id, field=field, choice=choice)


def _confirm(merge, context, preview, selections, operation_key):
    return _run(
        merge.issue_confirmation(
            context,
            preview_id=preview.preview_id,
            selection_ids=tuple(item.selection_id for item in selections),
            operation_key=operation_key,
        )
    )


def test_snapshot_and_preview_do_not_mutate_existing_library_or_progress(
    owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    remote = entry("subject-1", status="completed", rating=8, episode_progress=5)
    _, _, connector, binding, snapshot, merge = _prepare(
        context, sqlite_repositories, RemoteCollectionPage((remote,))
    )
    media_id = _media_id(sqlite_repositories, "subject-1")
    item = _add_library(context, sqlite_repositories, media_id)
    _run(
        ProgressService(sqlite_repositories).put(
            context,
            media_id,
            EpisodicProgress(watched_count=2, total_units=None),
            unit_kind="episode",
            expected_revision=0,
            request_key="local-progress",
        )
    )

    preview = _run(
        merge.create_preview(
            context, snapshot.snapshot_id, request_key="f2-test_media_merge-121-create_preview"
        )
    )

    assert snapshot.completeness == "complete"
    assert len(connector.read_requests) == 1
    assert (
        _run(LibraryService(sqlite_repositories).get(context, media_id)).revision == item.revision
    )
    progress = _run(ProgressService(sqlite_repositories).get_progress(context, media_id))
    assert progress.records[0].payload.watched_count == 2
    assert any(row.field == "rating" and row.remote_value == 8 for row in preview.fields)
    local_note = next(row for row in preview.fields if row.field == "notes")
    assert local_note.classification == "local_only"
    assert "use_remote" not in local_note.permitted_choices
    assert binding.status == "active"


def test_preview_creation_is_idempotent_and_conflicts_on_another_snapshot(
    owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    remote = entry("subject-1", rating=8)
    account_sync, _, _, binding, snapshot, merge = _prepare(
        context, sqlite_repositories, RemoteCollectionPage((remote,))
    )

    preview = _run(
        merge.create_preview(
            context,
            snapshot.snapshot_id,
            request_key="preview-create-replay",
        )
    )
    replay = _run(
        merge.create_preview(
            context,
            snapshot.snapshot_id,
            request_key="preview-create-replay",
        )
    )

    assert replay == preview
    with sqlite_repositories.transaction() as tx:
        preview_count = tx.execute(
            "SELECT COUNT(*) FROM merge_previews WHERE snapshot_id=?",
            (snapshot.snapshot_id,),
        ).fetchone()[0]
        field_count = tx.execute(
            "SELECT COUNT(*) FROM merge_preview_fields WHERE preview_id=?",
            (preview.preview_id,),
        ).fetchone()[0]
    assert preview_count == 1
    assert field_count == len(preview.fields)

    second_snapshot = _run(
        account_sync.create_remote_snapshot(
            context,
            binding_id=binding.binding_id,
            credential="user-token",
            request_key="snapshot-preview-conflict",
        )
    )
    with pytest.raises(ServiceError, match="request_key_reused"):
        _run(
            merge.create_preview(
                context,
                second_snapshot.snapshot_id,
                request_key="preview-create-replay",
            )
        )


def test_use_remote_requires_exact_confirmation_and_commits_local_receipt(
    owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    remote = entry("subject-1", status="completed", rating=8)
    _, _, _, _, snapshot, merge = _prepare(
        context,
        sqlite_repositories,
        RemoteCollectionPage((remote,)),
    )
    media_id = _media_id(sqlite_repositories, "subject-1")
    local = _add_library(context, sqlite_repositories, media_id)
    preview = _run(
        merge.create_preview(
            context, snapshot.snapshot_id, request_key="f2-test_media_merge-204-create_preview"
        )
    )
    selections = _run(
        merge.save_selection(
            context,
            preview_id=preview.preview_id,
            choices=(
                _selection(preview, "subject-1", "rating", "use_remote"),
                _selection(preview, "subject-1", "status", "use_remote"),
            ),
            request_key="select-remote",
        )
    )

    with pytest.raises(ServiceError, match="invalid_confirmation"):
        _run(
            merge.commit(
                context,
                preview_id=preview.preview_id,
                selection_ids=tuple(item.selection_id for item in selections),
                confirmation_ref="true",
                request_key="merge-1",
            )
        )
    confirmation = _confirm(merge, context, preview, selections, "merge-1")
    receipt = _run(
        merge.commit(
            context,
            preview_id=preview.preview_id,
            selection_ids=tuple(item.selection_id for item in selections),
            confirmation_ref=confirmation,
            request_key="merge-1",
        )
    )

    updated = _run(LibraryService(sqlite_repositories).get(context, media_id))
    assert updated.rating == 8
    assert updated.status == "completed"
    assert updated.revision == local.revision + 1
    assert receipt.status == "completed"
    assert len(receipt.items) == 1
    replay = _run(merge.get_receipt(context, receipt.operation_id))
    assert replay == receipt
    assert _run(merge.get_receipt_by_key(context, "merge-1")) == receipt
    with pytest.raises(ServiceError, match="invalid_confirmation"):
        _run(
            merge.commit(
                context,
                preview_id=preview.preview_id,
                selection_ids=tuple(item.selection_id for item in selections),
                confirmation_ref=confirmation,
                request_key="merge-2",
            )
        )
    with sqlite_repositories.transaction() as tx:
        tx.execute(
            "UPDATE merge_previews SET expires_at=? WHERE preview_id=?",
            ("2000-01-01T00:00:00+00:00", preview.preview_id),
        )
    with pytest.raises(ServiceError, match="stale_preview"):
        _confirm(merge, context, preview, selections, "new-operation-after-expiry")
    replay_after_expiry = _run(
        merge.commit(
            context,
            preview_id=preview.preview_id,
            selection_ids=tuple(item.selection_id for item in selections),
            confirmation_ref=confirmation,
            request_key="merge-1",
        )
    )
    assert replay_after_expiry == receipt


def test_confirmation_is_bound_to_commit_operation_key(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    remote = entry("subject-1", rating=8)
    _, _, _, _, snapshot, merge = _prepare(
        context, sqlite_repositories, RemoteCollectionPage((remote,))
    )
    media_id = _media_id(sqlite_repositories, "subject-1")
    _add_library(context, sqlite_repositories, media_id, rating=2)
    preview = _run(
        merge.create_preview(
            context, snapshot.snapshot_id, request_key="f2-test_media_merge-284-create_preview"
        )
    )
    selections = _run(
        merge.save_selection(
            context,
            preview_id=preview.preview_id,
            choices=(_selection(preview, "subject-1", "rating", "use_remote"),),
            request_key="operation-key-select",
        )
    )
    confirmation = _confirm(merge, context, preview, selections, "approved-operation")

    with pytest.raises(ServiceError, match="invalid_confirmation"):
        _run(
            merge.commit(
                context,
                preview_id=preview.preview_id,
                selection_ids=tuple(item.selection_id for item in selections),
                confirmation_ref=confirmation,
                request_key="different-operation",
            )
        )

    with sqlite_repositories.transaction() as tx:
        assert tx.execute("SELECT COUNT(*) FROM merge_operations").fetchone()[0] == 0
    assert _run(LibraryService(sqlite_repositories).get(context, media_id)).rating == 2

    receipt = _run(
        merge.commit(
            context,
            preview_id=preview.preview_id,
            selection_ids=tuple(item.selection_id for item in selections),
            confirmation_ref=confirmation,
            request_key="approved-operation",
        )
    )
    assert receipt.status == "completed"
    assert _run(LibraryService(sqlite_repositories).get(context, media_id)).rating == 8


def test_confirmation_rejects_multiple_selections_for_one_field(
    owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    remote = entry("subject-1", rating=8)
    _, _, _, _, snapshot, merge = _prepare(
        context, sqlite_repositories, RemoteCollectionPage((remote,))
    )
    media_id = _media_id(sqlite_repositories, "subject-1")
    _add_library(context, sqlite_repositories, media_id, rating=2)
    preview = _run(
        merge.create_preview(
            context, snapshot.snapshot_id, request_key="f2-test_media_merge-333-create_preview"
        )
    )
    keep_local = _run(
        merge.save_selection(
            context,
            preview_id=preview.preview_id,
            choices=(_selection(preview, "subject-1", "rating", "keep_local"),),
            request_key="first-rating-choice",
        )
    )
    use_remote = _run(
        merge.save_selection(
            context,
            preview_id=preview.preview_id,
            choices=(_selection(preview, "subject-1", "rating", "use_remote"),),
            request_key="second-rating-choice",
        )
    )

    with pytest.raises(ServiceError, match="invalid_selection"):
        _confirm(merge, context, preview, (*keep_local, *use_remote), "ambiguous-operation")

    with sqlite_repositories.transaction() as tx:
        assert tx.execute("SELECT COUNT(*) FROM merge_confirmations").fetchone()[0] == 0
    confirmation = _confirm(merge, context, preview, keep_local, "one-choice-operation")
    with pytest.raises(ServiceError, match="invalid_selection"):
        _run(
            merge.commit(
                context,
                preview_id=preview.preview_id,
                selection_ids=tuple(item.selection_id for item in (*keep_local, *use_remote)),
                confirmation_ref=confirmation,
                request_key="one-choice-operation",
            )
        )
    receipt = _run(
        merge.commit(
            context,
            preview_id=preview.preview_id,
            selection_ids=tuple(item.selection_id for item in keep_local),
            confirmation_ref=confirmation,
            request_key="one-choice-operation",
        )
    )
    assert receipt.status == "completed"


def test_concurrent_replay_processes_each_item_once(
    owner_and_context, sqlite_repositories, monkeypatch
):
    _, _, _, context = owner_and_context
    remote = entry("subject-1", rating=8)
    _, _, _, _, snapshot, merge = _prepare(
        context, sqlite_repositories, RemoteCollectionPage((remote,))
    )
    media_id = _media_id(sqlite_repositories, "subject-1")
    _add_library(context, sqlite_repositories, media_id, rating=2)
    preview = _run(
        merge.create_preview(
            context, snapshot.snapshot_id, request_key="f2-test_media_merge-389-create_preview"
        )
    )
    selections = _run(
        merge.save_selection(
            context,
            preview_id=preview.preview_id,
            choices=(_selection(preview, "subject-1", "rating", "use_remote"),),
            request_key="concurrent-select",
        )
    )
    confirmation = _confirm(merge, context, preview, selections, "concurrent-merge")
    ready = Barrier(2)
    first_item_finished = Event()
    thread_state = local()
    original_transaction = merge.store.transaction

    @contextmanager
    def synchronized_transaction():
        transaction_number = getattr(thread_state, "transaction_number", 0) + 1
        if transaction_number == 2 and thread_state.role == "second":
            assert first_item_finished.wait(timeout=10)
        with original_transaction() as tx:
            yield tx
        thread_state.transaction_number = transaction_number
        if transaction_number == 1:
            ready.wait(timeout=10)
        elif transaction_number == 2 and thread_state.role == "first":
            first_item_finished.set()

    monkeypatch.setattr(merge.store, "transaction", synchronized_transaction)

    def commit(role):
        thread_state.role = role
        return _run(
            merge.commit(
                context,
                preview_id=preview.preview_id,
                selection_ids=tuple(item.selection_id for item in selections),
                confirmation_ref=confirmation,
                request_key="concurrent-merge",
            )
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(commit, "first")
        second = pool.submit(commit, "second")
        receipts = (first.result(timeout=30), second.result(timeout=30))

    assert receipts[0] == receipts[1]
    assert all(receipt.status == "completed" for receipt in receipts)
    with sqlite_repositories.transaction() as tx:
        assert tx.execute("SELECT COUNT(*) FROM merge_decisions").fetchone()[0] == 1
        item = tx.execute(
            "SELECT status FROM merge_item_receipts WHERE operation_id=?",
            (receipts[0].operation_id,),
        ).fetchone()
        assert item["status"] == "completed"
    assert _run(LibraryService(sqlite_repositories).get(context, media_id)).rating == 8


def test_stale_preview_never_overwrites_a_later_local_edit(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    remote = entry("subject-1", rating=8)
    _, _, _, _, snapshot, merge = _prepare(
        context, sqlite_repositories, RemoteCollectionPage((remote,))
    )
    media_id = _media_id(sqlite_repositories, "subject-1")
    local = _add_library(context, sqlite_repositories, media_id)
    preview = _run(
        merge.create_preview(
            context, snapshot.snapshot_id, request_key="f2-test_media_merge-456-create_preview"
        )
    )
    selections = _run(
        merge.save_selection(
            context,
            preview_id=preview.preview_id,
            choices=(_selection(preview, "subject-1", "rating", "use_remote"),),
            request_key="select-stale",
        )
    )
    confirmation = _confirm(merge, context, preview, selections, "stale-merge")
    _run(
        LibraryService(sqlite_repositories).update_item(
            context,
            local.library_item_id,
            {"rating": 4},
            expected_revision=local.revision,
            request_key="later-local-edit",
        )
    )

    receipt = _run(
        merge.commit(
            context,
            preview_id=preview.preview_id,
            selection_ids=tuple(item.selection_id for item in selections),
            confirmation_ref=confirmation,
            request_key="stale-merge",
        )
    )

    assert receipt.status == "partial"
    assert receipt.items[0].status == "failed"
    assert receipt.items[0].error_code == "stale_preview"
    assert _run(LibraryService(sqlite_repositories).get(context, media_id)).rating == 4


def test_new_library_creation_and_initial_progress_are_explicitly_selected(
    owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    remote = entry("subject-1", status="completed", episode_progress=5)
    _, _, _, _, snapshot, merge = _prepare(
        context, sqlite_repositories, RemoteCollectionPage((remote,))
    )
    media_id = _media_id(sqlite_repositories, "subject-1")
    preview = _run(
        merge.create_preview(
            context, snapshot.snapshot_id, request_key="f2-test_media_merge-501-create_preview"
        )
    )
    item_choice = _selection(preview, "subject-1", "__library_item__", "use_remote")
    progress_choice = _selection(preview, "subject-1", "episode_progress", "use_remote")
    with pytest.raises(ServiceError, match="invalid_selection"):
        _run(
            merge.save_selection(
                context,
                preview_id=preview.preview_id,
                choices=(_selection(preview, "subject-1", "status", "use_remote"),),
                request_key="status-without-create",
            )
        )
    selections = _run(
        merge.save_selection(
            context,
            preview_id=preview.preview_id,
            choices=(
                item_choice,
                _selection(preview, "subject-1", "status", "use_remote"),
                progress_choice,
            ),
            request_key="select-new-item",
        )
    )
    confirmation = _confirm(merge, context, preview, selections, "create-local-item")

    receipt = _run(
        merge.commit(
            context,
            preview_id=preview.preview_id,
            selection_ids=tuple(item.selection_id for item in selections),
            confirmation_ref=confirmation,
            request_key="create-local-item",
        )
    )

    assert receipt.status == "completed", receipt
    library = _run(LibraryService(sqlite_repositories).get(context, media_id))
    progress = _run(ProgressService(sqlite_repositories).get_progress(context, media_id))
    assert library.status == "completed"
    assert library.source == "merge"
    assert progress.records[0].payload.watched_count == 5
    assert progress.records[0].last_source == "merge"
    assert receipt.status == "completed"


def test_batch_receipt_exposes_partial_success_and_same_key_is_idempotent(
    owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    remote_page = RemoteCollectionPage((entry("subject-1", rating=8), entry("subject-2", rating=9)))
    _, _, _, _, snapshot, merge = _prepare(context, sqlite_repositories, remote_page)
    media_1 = _media_id(sqlite_repositories, "subject-1")
    media_2 = _media_id(sqlite_repositories, "subject-2")
    _add_library(context, sqlite_repositories, media_1)
    local_2 = _add_library(context, sqlite_repositories, media_2)
    preview = _run(
        merge.create_preview(
            context, snapshot.snapshot_id, request_key="f2-test_media_merge-557-create_preview"
        )
    )
    selections = _run(
        merge.save_selection(
            context,
            preview_id=preview.preview_id,
            choices=(
                _selection(preview, "subject-1", "rating", "use_remote"),
                _selection(preview, "subject-2", "rating", "use_remote"),
            ),
            request_key="batch-select",
        )
    )
    confirmation = _confirm(merge, context, preview, selections, "batch-merge")
    _run(
        LibraryService(sqlite_repositories).update_item(
            context,
            local_2.library_item_id,
            {"rating": 4},
            expected_revision=local_2.revision,
            request_key="second-item-local-edit",
        )
    )

    receipt = _run(
        merge.commit(
            context,
            preview_id=preview.preview_id,
            selection_ids=tuple(item.selection_id for item in selections),
            confirmation_ref=confirmation,
            request_key="batch-merge",
        )
    )
    replay = _run(
        merge.commit(
            context,
            preview_id=preview.preview_id,
            selection_ids=tuple(item.selection_id for item in selections),
            confirmation_ref=confirmation,
            request_key="batch-merge",
        )
    )

    assert receipt.status == "partial"
    assert {item.status for item in receipt.items} == {"completed", "failed"}
    assert replay == receipt
    assert _run(LibraryService(sqlite_repositories).get(context, media_1)).rating == 8
    assert _run(LibraryService(sqlite_repositories).get(context, media_2)).rating == 4


def test_keep_local_records_observed_baseline_and_skip_does_not_advance_it(
    owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    remote = entry("subject-1", status="completed", rating=8)
    account_sync, _, connector, _, snapshot, merge = _prepare(
        context, sqlite_repositories, RemoteCollectionPage((remote,))
    )
    media_id = _media_id(sqlite_repositories, "subject-1")
    local = _add_library(context, sqlite_repositories, media_id, rating=2)
    preview = _run(
        merge.create_preview(
            context, snapshot.snapshot_id, request_key="f2-test_media_merge-616-create_preview"
        )
    )
    choices = (
        _selection(preview, "subject-1", "rating", "keep_local"),
        _selection(preview, "subject-1", "status", "skip"),
    )
    selections = _run(
        merge.save_selection(
            context,
            preview_id=preview.preview_id,
            choices=choices,
            request_key="local-decisions",
        )
    )
    with pytest.raises(ServiceError, match="request_key_reused"):
        _run(
            merge.save_selection(
                context,
                preview_id=preview.preview_id,
                choices=(
                    _selection(preview, "subject-1", "rating", "skip"),
                    _selection(preview, "subject-1", "status", "keep_local"),
                ),
                request_key="local-decisions",
            )
        )
    confirmation = _confirm(merge, context, preview, selections, "local-decisions-commit")
    receipt = _run(
        merge.commit(
            context,
            preview_id=preview.preview_id,
            selection_ids=tuple(item.selection_id for item in selections),
            confirmation_ref=confirmation,
            request_key="local-decisions-commit",
        )
    )

    after = _run(LibraryService(sqlite_repositories).get(context, media_id))
    assert receipt.status == "completed"
    assert after.rating == 2
    assert after.revision == local.revision
    with sqlite_repositories.transaction() as tx:
        rows = tx.execute(
            "SELECT field_name,baseline_value_json,override_value_json FROM merge_decisions "
            "WHERE operation_id=?",
            (receipt.operation_id,),
        ).fetchall()
    decisions = {row["field_name"]: row for row in rows}
    assert decisions["rating"]["baseline_value_json"] == "8"
    assert decisions["rating"]["override_value_json"] == "2"
    assert decisions["status"]["baseline_value_json"] is None

    connector.pages = [RemoteCollectionPage((entry("subject-1", status="completed", rating=8),))]
    unchanged_snapshot = _run(
        account_sync.create_remote_snapshot(
            context,
            binding_id=snapshot.binding_id,
            credential="user-token",
            request_key="snapshot-unchanged",
        )
    )
    unchanged = _run(
        merge.create_preview(
            context,
            unchanged_snapshot.snapshot_id,
            request_key="f2-test_media_merge-676-create_preview",
        )
    )
    assert (
        next(row for row in unchanged.fields if row.field == "rating").classification
        == "local_changed"
    )
    assert (
        next(row for row in unchanged.fields if row.field == "status").classification
        == "no_baseline"
    )

    connector.pages = [RemoteCollectionPage((entry("subject-1", status="completed", rating=9),))]
    changed_snapshot = _run(
        account_sync.create_remote_snapshot(
            context,
            binding_id=snapshot.binding_id,
            credential="user-token",
            request_key="snapshot-changed",
        )
    )
    changed = _run(
        merge.create_preview(
            context,
            changed_snapshot.snapshot_id,
            request_key="f2-test_media_merge-695-create_preview",
        )
    )
    assert (
        next(row for row in changed.fields if row.field == "rating").classification
        == "both_changed"
    )


def test_mapping_change_stales_confirmed_preview(owner_and_context, sqlite_repositories):
    _, _, _, context = owner_and_context
    remote = RemoteCollectionPage((entry("subject-1", rating=8), entry("subject-2", rating=9)))
    _, _, _, _, snapshot, merge = _prepare(context, sqlite_repositories, remote)
    media_1 = _media_id(sqlite_repositories, "subject-1")
    media_2 = _media_id(sqlite_repositories, "subject-2")
    _add_library(context, sqlite_repositories, media_1, rating=2)
    preview = _run(
        merge.create_preview(
            context, snapshot.snapshot_id, request_key="f2-test_media_merge-709-create_preview"
        )
    )
    selections = _run(
        merge.save_selection(
            context,
            preview_id=preview.preview_id,
            choices=(_selection(preview, "subject-1", "rating", "use_remote"),),
            request_key="mapping-select",
        )
    )
    confirmation = _confirm(merge, context, preview, selections, "mapping-commit")
    with sqlite_repositories.transaction() as tx:
        tx.execute(
            "UPDATE media_external_refs SET media_id=? WHERE provider='fake' "
            "AND entity_type='subject' AND external_id='subject-1'",
            (media_2,),
        )

    receipt = _run(
        merge.commit(
            context,
            preview_id=preview.preview_id,
            selection_ids=tuple(item.selection_id for item in selections),
            confirmation_ref=confirmation,
            request_key="mapping-commit",
        )
    )

    assert receipt.items[0].status == "failed"
    assert receipt.items[0].error_code == "stale_preview"
    assert _run(LibraryService(sqlite_repositories).get(context, media_1)).rating == 2


def test_absence_is_remote_missing_only_after_complete_snapshot(
    owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    remote = entry("subject-1", rating=8)
    account_sync, _, connector, _, initial, merge = _prepare(
        context, sqlite_repositories, RemoteCollectionPage((remote,))
    )
    media_id = _media_id(sqlite_repositories, "subject-1")
    _add_library(context, sqlite_repositories, media_id)

    connector.pages = [RemoteCollectionPage((), completeness="partial")]
    partial = _run(
        account_sync.create_remote_snapshot(
            context,
            binding_id=initial.binding_id,
            credential="user-token",
            request_key="partial-empty",
        )
    )
    partial_preview = _run(
        merge.create_preview(
            context, partial.snapshot_id, request_key="f2-test_media_merge-761-create_preview"
        )
    )
    assert partial_preview.completeness == "partial"
    assert next(row for row in partial_preview.fields if row.classification == "partial_unknown")

    connector.pages = [RemoteCollectionPage(())]
    complete = _run(
        account_sync.create_remote_snapshot(
            context,
            binding_id=initial.binding_id,
            credential="user-token",
            request_key="complete-empty",
        )
    )
    complete_preview = _run(
        merge.create_preview(
            context, complete.snapshot_id, request_key="f2-test_media_merge-774-create_preview"
        )
    )
    assert complete_preview.completeness == "complete"
    assert next(row for row in complete_preview.fields if row.classification == "remote_missing")


def test_failed_effect_and_decision_write_roll_back_as_one_item_transaction(
    owner_and_context, sqlite_repositories, monkeypatch
):
    _, _, _, context = owner_and_context
    remote = entry("subject-1", rating=8)
    _, _, _, _, snapshot, merge = _prepare(
        context, sqlite_repositories, RemoteCollectionPage((remote,))
    )
    media_id = _media_id(sqlite_repositories, "subject-1")
    _add_library(context, sqlite_repositories, media_id, rating=2)
    preview = _run(
        merge.create_preview(
            context, snapshot.snapshot_id, request_key="f2-test_media_merge-789-create_preview"
        )
    )
    selections = _run(
        merge.save_selection(
            context,
            preview_id=preview.preview_id,
            choices=(_selection(preview, "subject-1", "rating", "use_remote"),),
            request_key="atomic-select",
        )
    )
    confirmation = _confirm(merge, context, preview, selections, "atomic-commit")

    def fail_decision(*args, **kwargs):
        raise RuntimeError("simulated decision persistence fault")

    monkeypatch.setattr(MediaMergeRepository, "create_merge_decision", fail_decision)
    with pytest.raises(RuntimeError, match="simulated decision persistence fault"):
        _run(
            merge.commit(
                context,
                preview_id=preview.preview_id,
                selection_ids=tuple(item.selection_id for item in selections),
                confirmation_ref=confirmation,
                request_key="atomic-commit",
            )
        )
    monkeypatch.undo()

    assert _run(LibraryService(sqlite_repositories).get(context, media_id)).rating == 2
    with sqlite_repositories.transaction() as tx:
        assert tx.execute("SELECT COUNT(*) FROM merge_decisions").fetchone()[0] == 0
        operation = tx.execute(
            "SELECT operation_id,status FROM merge_operations WHERE request_key='atomic-commit'"
        ).fetchone()
        assert operation["status"] == "pending"
        item = tx.execute(
            "SELECT status FROM merge_item_receipts WHERE operation_id=?",
            (operation["operation_id"],),
        ).fetchone()
        assert item["status"] == "pending"
    pending_receipt = _run(merge.get_receipt_by_key(context, "atomic-commit"))
    assert pending_receipt.status == "pending"

    with sqlite_repositories.transaction() as tx:
        tx.execute(
            "UPDATE merge_previews SET expires_at=? WHERE preview_id=?",
            ("2000-01-01T00:00:00+00:00", preview.preview_id),
        )
    receipt = _run(
        merge.commit(
            context,
            preview_id=preview.preview_id,
            selection_ids=tuple(item.selection_id for item in selections),
            confirmation_ref=confirmation,
            request_key="atomic-commit",
        )
    )
    assert receipt.status == "completed"
    assert _run(LibraryService(sqlite_repositories).get(context, media_id)).rating == 8


def test_commit_request_key_reuse_with_different_selection_is_rejected(
    owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    remote = entry("subject-1", status="completed", rating=8)
    _, _, _, _, snapshot, merge = _prepare(
        context, sqlite_repositories, RemoteCollectionPage((remote,))
    )
    media_id = _media_id(sqlite_repositories, "subject-1")
    _add_library(context, sqlite_repositories, media_id, rating=2)
    preview = _run(
        merge.create_preview(
            context, snapshot.snapshot_id, request_key="f2-test_media_merge-859-create_preview"
        )
    )

    rating_selection = _run(
        merge.save_selection(
            context,
            preview_id=preview.preview_id,
            choices=(_selection(preview, "subject-1", "rating", "use_remote"),),
            request_key="first-selection",
        )
    )
    first_confirmation = _confirm(merge, context, preview, rating_selection, "one-commit-key")
    first_receipt = _run(
        merge.commit(
            context,
            preview_id=preview.preview_id,
            selection_ids=tuple(item.selection_id for item in rating_selection),
            confirmation_ref=first_confirmation,
            request_key="one-commit-key",
        )
    )

    status_selection = _run(
        merge.save_selection(
            context,
            preview_id=preview.preview_id,
            choices=(_selection(preview, "subject-1", "status", "use_remote"),),
            request_key="second-selection",
        )
    )
    second_confirmation = _confirm(merge, context, preview, status_selection, "one-commit-key")
    with pytest.raises(ServiceError, match="request_key_reused"):
        _run(
            merge.commit(
                context,
                preview_id=preview.preview_id,
                selection_ids=tuple(item.selection_id for item in status_selection),
                confirmation_ref=second_confirmation,
                request_key="one-commit-key",
            )
        )

    assert first_receipt.status == "completed"
    local = _run(LibraryService(sqlite_repositories).get(context, media_id))
    assert local.rating == 8
    assert local.status == "planned"
