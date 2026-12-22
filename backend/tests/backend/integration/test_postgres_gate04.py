from __future__ import annotations

import asyncio
import hashlib
import shutil
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from tests.backend.support.fake_account_sync import (
    FakeConnector,
    RemoteCollectionPage,
    entry,
    setup_account_sync,
)

from otakuneko_infrastructure.database import PostgresDatabase
from otakuneko_infrastructure.media_merge_repository import MediaMergeRepository, MediaMergeStore
from otakuneko_infrastructure.repository_sets import PostgresRepositorySet
from otakuneko_services.contracts import ServiceError, ServiceRequestContext
from otakuneko_services.library import LibraryService
from otakuneko_services.media_merge import MediaMergeService, MergeChoice


def _run(awaitable):
    return asyncio.run(awaitable)


def _user_context(
    repositories: PostgresRepositorySet,
    *,
    name: str = "Gate04 Owner",
    tenant_id: str | None = None,
):
    user_id = str(uuid4())
    tenant_id = tenant_id or f"tenant-{uuid4()}"
    session_id = str(uuid4())
    now = datetime.now(UTC)
    with repositories.transaction() as tx:
        tx.create_user(user_id, tenant_id, name, now.isoformat())
        tx.create_auth_session(
            session_id,
            user_id,
            hashlib.sha256(session_id.encode()).hexdigest(),
            "test",
            now.isoformat(),
            (now + timedelta(hours=1)).isoformat(),
        )
    context = ServiceRequestContext(
        principal_id=user_id,
        principal_kind="user",
        tenant_id=tenant_id,
        scopes=frozenset(
            {
                "catalog.read",
                "catalog.local.write",
                "catalog.maintain",
                "sync.read",
                "sync.write",
                "sync.authorize",
                "library.read",
                "library.write",
                "progress.read",
                "progress.write",
            }
        ),
        auth_method="test",
        session_ref=session_id,
        authorization_subject_ref=user_id,
        request_id=f"request-{uuid4()}",
    )
    return user_id, context


def _prepare_merge(
    repositories: PostgresRepositorySet,
    *,
    remote_fields: dict[str, object] | None = None,
    add_library: bool = True,
):
    owner_id, context = _user_context(repositories)
    external_id = f"subject-{uuid4()}"
    remote_entry = entry(external_id, **(remote_fields or {"rating": 8, "status": "completed"}))
    connector = FakeConnector(pages=[RemoteCollectionPage((remote_entry,))])
    account_sync, catalog = setup_account_sync(repositories, connector)
    _run(catalog.import_public(context, external_id))
    binding = _run(
        account_sync.register_binding(
            context,
            provider="fake",
            credential="test-user-token",
            request_key="f2-test_postgres_gate04-91-register_binding",
        )
    )
    snapshot = _run(
        account_sync.create_remote_snapshot(
            context,
            binding_id=binding.binding_id,
            credential="test-user-token",
            request_key=f"snapshot-{uuid4()}",
        )
    )
    with repositories.transaction() as tx:
        media_row = tx.execute(
            "SELECT media_id FROM media_external_refs WHERE provider='fake' "
            "AND entity_type='subject' AND external_id=?",
            (external_id,),
        ).fetchone()
    assert media_row is not None
    media_id = str(media_row["media_id"])
    local_item = None
    if add_library:
        local_item = _run(
            LibraryService(repositories).add(
                context,
                media_id,
                status="planned",
                rating=2,
                notes="local note",
                expected_revision=0,
                request_key=f"library-{uuid4()}",
            )
        )
    merge = MediaMergeService(MediaMergeStore(repositories))
    return owner_id, context, snapshot, merge, media_id, external_id, local_item


def _selection(preview, external_id: str, field_name: str, choice: str) -> MergeChoice:
    field = next(
        item
        for item in preview.fields
        if item.external_id == external_id and item.field == field_name
    )
    return MergeChoice(item_id=field.item_id, field=field_name, choice=choice)


def _save_selection(merge, context, preview, choice: MergeChoice, request_key: str):
    return _run(
        merge.save_selection(
            context,
            preview_id=preview.preview_id,
            choices=(choice,),
            request_key=request_key,
        )
    )


def _confirm(merge, context, preview, selections, operation_key: str) -> str:
    return _run(
        merge.issue_confirmation(
            context,
            preview_id=preview.preview_id,
            selection_ids=tuple(item.selection_id for item in selections),
            operation_key=operation_key,
        )
    )


def test_postgresql_merge_commit_rolls_back_atomically_and_replays_receipt(
    isolated_postgres_repository_set, monkeypatch
):
    repositories = isolated_postgres_repository_set
    _, context, snapshot, merge, media_id, external_id, _ = _prepare_merge(repositories)
    preview = _run(
        merge.create_preview(
            context, snapshot.snapshot_id, request_key="f2-test_postgres_gate04-162-create_preview"
        )
    )
    rating_selection = _save_selection(
        merge,
        context,
        preview,
        _selection(preview, external_id, "rating", "use_remote"),
        "select-rating",
    )
    confirmation = _confirm(merge, context, preview, rating_selection, "merge-key")
    selection_ids = tuple(item.selection_id for item in rating_selection)

    def fail_decision(*args, **kwargs):
        raise RuntimeError("simulated decision persistence fault")

    monkeypatch.setattr(MediaMergeRepository, "create_merge_decision", fail_decision)
    with pytest.raises(RuntimeError, match="simulated decision persistence fault"):
        _run(
            merge.commit(
                context,
                preview_id=preview.preview_id,
                selection_ids=selection_ids,
                confirmation_ref=confirmation,
                request_key="merge-key",
            )
        )
    monkeypatch.undo()

    assert _run(LibraryService(repositories).get(context, media_id)).rating == 2
    with repositories.transaction() as tx:
        operation = tx.execute(
            "SELECT operation_id,status FROM merge_operations WHERE request_key=?",
            ("merge-key",),
        ).fetchone()
        assert operation is not None
        operation_id = operation["operation_id"]
        assert operation["status"] == "pending"
        assert (
            tx.execute(
                "SELECT COUNT(*) AS count FROM merge_decisions WHERE operation_id=?",
                (operation_id,),
            ).fetchone()["count"]
            == 0
        )
        item_receipt = tx.execute(
            "SELECT status FROM merge_item_receipts WHERE operation_id=?",
            (operation_id,),
        ).fetchone()
        confirmation_row = tx.execute(
            "SELECT consumed_at FROM merge_confirmations WHERE preview_id=? AND operation_key=?",
            (UUID(preview.preview_id), "merge-key"),
        ).fetchone()
    assert item_receipt["status"] == "pending"
    assert confirmation_row["consumed_at"] is None

    receipt = _run(
        merge.commit(
            context,
            preview_id=preview.preview_id,
            selection_ids=selection_ids,
            confirmation_ref=confirmation,
            request_key="merge-key",
        )
    )
    replay = _run(
        merge.commit(
            context,
            preview_id=preview.preview_id,
            selection_ids=selection_ids,
            confirmation_ref=confirmation,
            request_key="merge-key",
        )
    )
    assert receipt == replay
    assert receipt.status == "completed"
    assert _run(LibraryService(repositories).get(context, media_id)).rating == 8

    status_selection = _save_selection(
        merge,
        context,
        preview,
        _selection(preview, external_id, "status", "use_remote"),
        "select-status",
    )
    status_confirmation = _confirm(merge, context, preview, status_selection, "merge-key")
    with pytest.raises(ServiceError, match="request_key_reused"):
        _run(
            merge.commit(
                context,
                preview_id=preview.preview_id,
                selection_ids=tuple(item.selection_id for item in status_selection),
                confirmation_ref=status_confirmation,
                request_key="merge-key",
            )
        )


def test_postgresql_merge_enforces_owner_acl_and_compare_and_swap(
    isolated_postgres_repository_set,
):
    repositories = isolated_postgres_repository_set
    _, context, snapshot, merge, media_id, external_id, local_item = _prepare_merge(repositories)
    _, other_context = _user_context(
        repositories,
        name="Other Gate04 Owner",
        tenant_id=context.tenant_id,
    )

    with pytest.raises(ServiceError, match="not_found"):
        _run(
            merge.create_preview(
                other_context,
                snapshot.snapshot_id,
                request_key="f2-test_postgres_gate04-270-create_preview",
            )
        )
    with pytest.raises(ServiceError, match="not_found"):
        _run(LibraryService(repositories).get(other_context, media_id))

    preview = _run(
        merge.create_preview(
            context, snapshot.snapshot_id, request_key="f2-test_postgres_gate04-274-create_preview"
        )
    )
    selections = _save_selection(
        merge,
        context,
        preview,
        _selection(preview, external_id, "rating", "use_remote"),
        "select-stale-rating",
    )
    confirmation = _confirm(merge, context, preview, selections, "stale-merge-key")
    _run(
        LibraryService(repositories).update_item(
            context,
            local_item.library_item_id,
            {"rating": 4},
            expected_revision=local_item.revision,
            request_key="local-edit-after-preview",
        )
    )
    receipt = _run(
        merge.commit(
            context,
            preview_id=preview.preview_id,
            selection_ids=tuple(item.selection_id for item in selections),
            confirmation_ref=confirmation,
            request_key="stale-merge-key",
        )
    )

    assert receipt.status == "partial"
    assert receipt.items[0].status == "failed"
    assert receipt.items[0].error_code == "stale_preview"
    assert _run(LibraryService(repositories).get(context, media_id)).rating == 4
    with pytest.raises(ServiceError, match="not_found"):
        _run(merge.get_receipt_by_key(other_context, "stale-merge-key"))


def test_postgresql_concurrent_merge_replay_applies_one_decision(isolated_postgres_repository_set):
    repositories = isolated_postgres_repository_set
    _, context, snapshot, merge, media_id, external_id, _ = _prepare_merge(repositories)
    preview = _run(
        merge.create_preview(
            context, snapshot.snapshot_id, request_key="f2-test_postgres_gate04-313-create_preview"
        )
    )
    selections = _save_selection(
        merge,
        context,
        preview,
        _selection(preview, external_id, "rating", "use_remote"),
        "select-concurrent-rating",
    )
    confirmation = _confirm(merge, context, preview, selections, "concurrent-merge-key")
    selection_ids = tuple(item.selection_id for item in selections)
    start = Barrier(3)

    def commit_same_request():
        start.wait(timeout=10)
        return _run(
            merge.commit(
                context,
                preview_id=preview.preview_id,
                selection_ids=selection_ids,
                confirmation_ref=confirmation,
                request_key="concurrent-merge-key",
            )
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(commit_same_request)
        second = pool.submit(commit_same_request)
        start.wait(timeout=10)
        receipts = (first.result(timeout=30), second.result(timeout=30))

    assert receipts[0] == receipts[1]
    assert receipts[0].status == "completed"
    with repositories.transaction() as tx:
        assert (
            tx.execute(
                "SELECT COUNT(*) AS count FROM merge_decisions WHERE operation_id=?",
                (UUID(receipts[0].operation_id),),
            ).fetchone()["count"]
            == 1
        )
        assert (
            tx.execute(
                "SELECT COUNT(*) AS count FROM merge_item_receipts WHERE operation_id=?",
                (UUID(receipts[0].operation_id),),
            ).fetchone()["count"]
            == 1
        )
    assert _run(LibraryService(repositories).get(context, media_id)).rating == 8


def test_postgresql_upgrade_preserves_populated_v4_title_and_library_rows(
    isolated_postgres_dsn, tmp_path
):
    migration_source = Path(__file__).resolve().parents[3] / "migrations" / "postgresql"
    v4_root = tmp_path / "postgresql-v4"
    v4_root.mkdir()
    prior_migrations = sorted(
        path
        for path in migration_source.glob("[0-9][0-9][0-9][0-9]_*.sql")
        if int(path.name[:4]) <= 4
    )
    assert [int(path.name[:4]) for path in prior_migrations] == [1, 2, 3, 4]
    for migration in prior_migrations:
        shutil.copyfile(migration, v4_root / migration.name)

    v4_db = PostgresDatabase(isolated_postgres_dsn)
    version_four = PostgresRepositorySet(v4_db)
    version_four._migration_root = v4_root
    version_four.migrate()

    user_id = str(uuid4())
    tenant_id = f"tenant-{uuid4()}"
    session_id = str(uuid4())
    now = datetime.now(UTC)
    with version_four.transaction() as tx:
        tx.create_user(user_id, tenant_id, "Gate04 Owner", now.isoformat())
        tx.execute(
            "INSERT INTO auth_sessions(session_id,user_id,token_digest,auth_method,"
            "issued_at,expires_at) VALUES(?,?,?,?,?,?)",
            (
                UUID(session_id),
                UUID(user_id),
                hashlib.sha256(session_id.encode()).hexdigest(),
                "test",
                now,
                now + timedelta(hours=1),
            ),
        )
    context = ServiceRequestContext(
        principal_id=user_id,
        principal_kind="user",
        tenant_id=tenant_id,
        scopes=frozenset({"library.read", "library.write"}),
        auth_method="test",
        session_ref=session_id,
        authorization_subject_ref=user_id,
        request_id=f"request-{uuid4()}",
    )
    media_id = UUID(str(uuid4()))
    media_title_id = UUID(str(uuid4()))
    library_item_id = UUID(str(uuid4()))
    canonical_title = "Existing PostgreSQL Work"
    with version_four.transaction() as tx:
        tx.execute(
            "INSERT INTO media_items(media_id,media_type,entity_kind,visibility,tenant_id,"
            "owner_id,canonical_title,lifecycle,merged_into_media_id,"
            "revision,created_at,updated_at) "
            "VALUES(?,'movie','work','public',NULL,NULL,?,'active',NULL,1,?,?)",
            (media_id, canonical_title, now, now),
        )
        tx.execute(
            "INSERT INTO media_titles(media_title_id,media_id,title,title_type,language,"
            "normalized_title,source,is_primary,created_at,updated_at) "
            "VALUES(?,?,?,'primary','en',?,'fake',TRUE,?,?)",
            (media_title_id, media_id, canonical_title, canonical_title.lower(), now, now),
        )
        tx.execute(
            "INSERT INTO library_items(library_item_id,tenant_id,owner_id,media_id,status,"
            "rating,notes,source,revision,created_at,updated_at) "
            "VALUES(?,?,?,?,'planned',6,'preserved note','local',1,?,?)",
            (library_item_id, context.tenant_id, UUID(user_id), media_id, now, now),
        )

    upgraded_db = PostgresDatabase(isolated_postgres_dsn)
    try:
        PostgresRepositorySet(upgraded_db).migrate()
        with version_four.transaction() as tx:
            media = tx.execute(
                "SELECT canonical_title,canonical_title_source FROM media_items WHERE media_id=?",
                (media_id,),
            ).fetchone()
            title = tx.execute(
                "SELECT title,source,source_updated_at FROM media_titles WHERE media_title_id=?",
                (media_title_id,),
            ).fetchone()
            library_item = tx.execute(
                "SELECT status,rating,notes,custom_title FROM library_items "
                "WHERE library_item_id=?",
                (library_item_id,),
            ).fetchone()
            applied = tx.execute("SELECT MAX(version) AS version FROM schema_migrations").fetchone()
    finally:
        upgraded_db.close()
        v4_db.close()

    assert media == {"canonical_title": canonical_title, "canonical_title_source": "fake"}
    assert title["title"] == canonical_title
    assert title["source"] == "fake"
    assert title["source_updated_at"] is None
    assert library_item == {
        "status": "planned",
        "rating": 6,
        "notes": "preserved note",
        "custom_title": None,
    }
    latest_version = max(
        int(path.name[:4]) for path in migration_source.glob("[0-9][0-9][0-9][0-9]_*.sql")
    )
    assert applied["version"] == latest_version
