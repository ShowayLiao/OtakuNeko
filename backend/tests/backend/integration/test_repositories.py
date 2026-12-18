from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from time import perf_counter

import pytest

from otakuneko_services.contracts import ServiceError
from otakuneko_services.identity import IdentityService
from otakuneko_services.library import LibraryService
from otakuneko_services.progress import CompletionProgress, ProgressService


def _run(awaitable):
    return asyncio.run(awaitable)


def test_sqlite_empty_database_migrates_and_rolls_back_transaction(sqlite_repositories):
    identity = IdentityService(sqlite_repositories)
    owner = IdentityService(
        sqlite_repositories, local_setup_secret="one-time-setup-secret"
    ).initialize_local_owner("one-time-setup-secret", display_name="Owner")
    token = identity.issue_local_session()
    context = identity.context_from_session(token)
    library = LibraryService(sqlite_repositories)
    media = _run(
        library.create_local_media(
            context, title="Work", media_type="movie", entity_kind="work", request_key="media-1"
        )
    )

    try:
        with sqlite_repositories.transaction() as repositories:
            repositories.create_library_item(
                "7e6cc20f-8d31-4f38-a5d1-2e5aa95d3fc0",
                context.tenant_id,
                owner.user_id,
                media.media_id,
                "planned",
                None,
                None,
                "local",
                "2026-10-30T00:00:00+00:00",
            )
            raise RuntimeError("rollback")
    except RuntimeError:
        pass

    with pytest.raises(ServiceError, match="not_found"):
        _run(library.get(context, media.media_id))


@pytest.mark.parametrize("writer_count", [1, 2])
def test_sqlite_file_handles_concurrent_setting_writes_and_reads(
    owner_and_context, sqlite_repositories, writer_count
):
    _, owner, _, context = owner_and_context
    keys = [f"concurrency-{index}" for index in range(writer_count)]
    with sqlite_repositories.transaction() as tx:
        for key in keys:
            tx.save_setting(
                context.tenant_id,
                owner.user_id,
                key,
                {"version": 0},
                "1",
                "2026-10-30T00:00:00+00:00",
            )

    worker_count = writer_count + 5
    start = Barrier(worker_count)

    def write(key: str) -> None:
        start.wait()
        for version in range(1, 41):
            with sqlite_repositories.transaction() as tx:
                tx.save_setting(
                    context.tenant_id,
                    owner.user_id,
                    key,
                    {"version": version},
                    "1",
                    "2026-10-30T00:00:00+00:00",
                )

    def read() -> None:
        start.wait()
        for _ in range(40):
            with sqlite_repositories.transaction() as tx:
                for key in keys:
                    value = tx.get_setting(context.tenant_id, owner.user_id, key)
                    assert value is not None
                    assert isinstance(value["value"]["version"], int)

    with ThreadPoolExecutor(max_workers=worker_count) as pool:
        futures = [pool.submit(write, key) for key in keys]
        futures.extend(pool.submit(read) for _ in range(5))
        for future in futures:
            future.result()

    with sqlite_repositories.transaction() as tx:
        for key in keys:
            value = tx.get_setting(context.tenant_id, owner.user_id, key)
            assert value is not None
            assert value["value"] == {"version": 40}


def test_sqlite_file_holds_ten_thousand_indexed_settings(owner_and_context, sqlite_repositories):
    _, owner, _, context = owner_and_context
    with sqlite_repositories.transaction() as tx:
        for index in range(10_000):
            tx.save_setting(
                context.tenant_id,
                owner.user_id,
                f"capacity-{index:05d}",
                {"index": index},
                "1",
                "2026-10-30T00:00:00+00:00",
            )

    with sqlite_repositories.transaction() as tx:
        count = tx.execute(
            "SELECT count(*) AS count FROM user_settings WHERE tenant_id=? AND owner_id=?",
            (context.tenant_id, owner.user_id),
        ).fetchone()["count"]
        samples = []
        for _ in range(100):
            started = perf_counter()
            result = tx.get_setting(context.tenant_id, owner.user_id, "capacity-05000")
            samples.append(perf_counter() - started)

    assert count == 10_000
    assert result is not None
    assert result["value"] == {"index": 5000}
    assert sorted(samples)[94] < 0.3


def test_postgres_migration_opens_empty_schema_and_supports_service_slice(
    postgres_repository_set, fake_identity_verifier
):
    import uuid

    from otakuneko_infrastructure.auth import VerifiedExternalIdentity

    identity = IdentityService(
        postgres_repository_set,
        trusted_issuers={"https://id.example"},
        allow_remote_registration=True,
        identity_verifier=fake_identity_verifier,
    )
    claim = VerifiedExternalIdentity("https://id.example", f"pg-user-{uuid.uuid4()}", "oidc")
    credential = f"pg-user-proof-{uuid.uuid4()}"
    fake_identity_verifier.add(credential, claim)
    owner = identity.register_external_user(
        credential, tenant_id=f"tenant-{uuid.uuid4()}", display_name="Postgres User"
    )
    context = identity.context_from_session(identity.issue_session_for_identity(credential))
    library = LibraryService(postgres_repository_set)
    media = _run(
        library.create_local_media(
            context,
            title="Postgres Work",
            media_type="movie",
            entity_kind="work",
            request_key="media-1",
        )
    )
    _run(library.add(context, media.media_id, expected_revision=0, request_key="library-1"))
    _run(
        ProgressService(postgres_repository_set).put(
            context,
            media.media_id,
            CompletionProgress(completed=True),
            unit_kind="",
            expected_revision=0,
            request_key="progress-1",
        )
    )

    assert _run(library.get(context, media.media_id)).owner_id == owner.user_id
