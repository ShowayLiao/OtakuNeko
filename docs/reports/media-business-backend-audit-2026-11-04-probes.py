"""Read-only audit probes; synthetic data and MockTransport only.
Run from backend: uv run --locked python ../docs/reports/media-business-backend-audit-2026-11-04-probes.py
Exit 0 confirms observations, NOT compliance with the proposed target.
"""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND / "src"))

import httpx
from tests.backend.support.fake_account_sync import FakeConnector, entry, setup_account_sync
from tests.backend.support.fake_provider import FakeLookup, entity, fake_registration, search_item
from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_infrastructure.repository_sets import SqliteRepositorySet
from otakuneko_infrastructure.provider_registry import ProviderRegistry
from otakuneko_infrastructure.providers.bangumi.account_connector import BangumiAccountConnector
from otakuneko_services.account_sync import AccountPushRequest, CollectionPageRequest, RemoteCollectionPage
from otakuneko_services.catalog import CatalogSearchRequest, CatalogService
from otakuneko_services.contracts import ServiceError
from otakuneko_services.identity import IdentityService
from otakuneko_services.provider_contracts import ProviderEntityRef

def emit(probe, **facts):
    print(json.dumps({"probe": probe, **facts}, sort_keys=True))

def environment(path):
    repos = SqliteRepositorySet(SqliteDatabase(path))
    repos.migrate()
    identity = IdentityService(repos, local_setup_secret="synthetic-setup")
    identity.initialize_local_owner("synthetic-setup", display_name="Synthetic Owner")
    context = identity.context_from_session(identity.issue_local_session())
    return repos, context

def maint(context):
    return replace(context, scopes=context.scopes | {"catalog.maintain"})

async def prepare(path, count=1):
    repos, context = environment(path)
    connector = FakeConnector(pages=[RemoteCollectionPage(tuple(
        entry(str(i), status="completed", rating=8, notes="note") for i in range(count)
    ))])
    service, catalog = setup_account_sync(repos, connector)
    media = [await catalog.import_public(maint(context), str(i)) for i in range(count)]
    binding = await service.register_binding(context, provider="fake", credential="synthetic-A")
    await service.import_collection(maint(context), binding_id=binding.binding_id,
        credential="synthetic-A", request_key="initial", create_missing_library_items=True)
    return repos, context, service, connector, binding, media

async def refresh(service, connector, binding, context, count=1, **fields):
    connector.pages = [RemoteCollectionPage(tuple(
        entry(str(i), status="completed", rating=7, notes="note", **fields)
        for i in range(count)
    ))]
    await service.import_collection(maint(context), binding_id=binding.binding_id,
        credential="synthetic-A", request_key="refresh", create_missing_library_items=False)

async def observe(root):
    # R1: mismatch accepted on subsequent read; only initial registration verifies.
    repos, context = environment(root / "binding.sqlite")
    class IdentityConnector(FakeConnector):
        def __init__(self):
            super().__init__()
            self.verifications = 0
        async def verify_credential(self, credential):
            self.verifications += 1
            return "account-A" if credential == "synthetic-A" else "account-B"
    connector = IdentityConnector()
    service, _ = setup_account_sync(repos, connector)
    binding = await service.register_binding(context, provider="fake", credential="synthetic-A")
    await service.import_collection(context, binding_id=binding.binding_id,
        credential="synthetic-B", request_key="wrong-account")
    assert connector.verifications == 1 and len(connector.read_requests) == 1
    emit("R1", per_request_identity_reverified=False, mismatched_read_dispatched=True)

    # R2: real connector dispatch via mocked HTTP; no network.
    calls = []
    def handler(request):
        calls.append((request.method, request.url.path))
        if request.url.path == "/v0/users/-":
            return httpx.Response(200, json={"id": "account-A"})
        if request.method == "PATCH":
            return httpx.Response(200, json={})
        return httpx.Response(200, json={"data": [], "total": 0})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        bgm = BangumiAccountConnector(base_url="https://api.bgm.tv",
            user_agent="SyntheticAudit", http_client=client)
        await bgm.verify_credential("synthetic-A")
        await bgm.push_patch(AccountPushRequest("binding-A", "synthetic-B", "account-A",
            ProviderEntityRef("bangumi", "subject", "1"), {"rating": 9}, "synthetic-op"))
    assert calls == [("GET", "/v0/users/-"), ("PATCH", "/v0/users/-/collections/1")]
    emit("R2", methods_and_paths=calls, cloud_write_mocked=True,
        volume_declared_writable="volume_progress" in bgm.descriptor().writable_fields)

    # R3: cross-media same-field child idempotency collision.
    repos, ctx, svc, conn, bind, media = await prepare(root / "batch.sqlite", 2)
    await refresh(svc, conn, bind, ctx, 2)
    await svc.update_preferences(ctx, binding_id=bind.binding_id,
        expected_revision=bind.revision, pull_fields=("rating",))
    code = None
    try:
        await svc.apply_remote_changes(ctx, binding_id=bind.binding_id, request_key="batch-pull")
    except ServiceError as error:
        code = str(error)
    ratings = [(await svc.library.get(ctx, item.media_id)).rating for item in media]
    assert code == "request_key_reused" and sorted(ratings) == [7, 8]
    emit("R3", error=code, ratings=ratings, partial_local_commit=True)

    # R4: conflict ID not the persisted ID, remote resolution changes status only.
    repos, ctx, svc, conn, bind, media = await prepare(root / "conflict.sqlite")
    item = await svc.library.get(ctx, media[0].media_id)
    await svc.library.update_item(ctx, item.library_item_id, {"rating": 9},
        expected_revision=item.revision, request_key="local-edit")
    await refresh(svc, conn, bind, ctx)
    first = await svc.plan_sync(ctx, bind.binding_id)
    second = await svc.plan_sync(ctx, bind.binding_id)
    c1 = next(x for x in first.conflicts if x.field == "rating")
    c2 = next(x for x in second.conflicts if x.field == "rating")
    operation = await svc.push_fields(ctx, binding_id=bind.binding_id,
        credential="synthetic-A", media_id=media[0].media_id,
        fields=("rating",), request_key="push-after-conflict")
    assert operation.status == "delivered" and len(conn.pushes) == 1
    missing = None
    try:
        await svc.resolve_conflict(ctx, conflict_id=c2.conflict_id,
            resolution="remote", request_key="resolve-stale-id")
    except ServiceError as error:
        missing = str(error)
    resolved = await svc.resolve_conflict(ctx, conflict_id=c1.conflict_id,
        resolution="remote", request_key="resolve-real-id")
    value = (await svc.library.get(ctx, media[0].media_id)).rating
    assert c1.conflict_id != c2.conflict_id and missing == "not_found"
    assert resolved.status == "resolved_remote" and value == 9
    emit("R4", second_id_not_found=True, resolution=resolved.status,
        local_rating=value, remote_rating=7, conflicting_push_dispatched=True)

    # R5: existing Library item receives supposedly initial progress.
    repos, ctx, svc, conn, bind, media = await prepare(root / "progress.sqlite")
    conn.pages = [RemoteCollectionPage((entry("0", status="completed", rating=8,
        notes="note", episode_progress=3),))]
    result = await svc.import_collection(maint(ctx), binding_id=bind.binding_id,
        credential="synthetic-A", request_key="initial-existing",
        create_missing_library_items=False, import_initial_progress=True)
    progress = await svc.progress.get_progress(ctx, media[0].media_id)
    assert result.created_library_items == 0 and progress.records[0].payload.watched_count == 3
    emit("R5", created_library_items=0, existing_item_progress_created=3)

    # R6: error text can persist a synthetic secret and return it in OperationView.
    repos, ctx, svc, conn, bind, media = await prepare(root / "privacy.sqlite")
    canary = "AUDIT_SYNTHETIC_SECRET_CANARY"
    conn.push_error = RuntimeError("Authorization: Bearer " + canary)
    op = await svc.push_fields(ctx, binding_id=bind.binding_id, credential="synthetic-A",
        media_id=media[0].media_id, fields=("rating",), request_key="canary-operation")
    with repos.transaction() as tx:
        stored = tx.execute("SELECT result_json FROM sync_operations WHERE operation_id=?",
            (op.operation_id,)).fetchone()["result_json"]
    assert canary in stored and canary in json.dumps(op.result)
    transient_dto = CollectionPageRequest(bind.binding_id, canary, "account-A", None)
    assert canary in repr(transient_dto)
    emit("R6", raw_exception_persisted=True, secret_in_result=True,
        secret_in_request_repr=True, real_secret_used=False)

    # R7: a local edit after planning is overwritten using its newer revision.
    repos, ctx, svc, conn, bind, media = await prepare(root / "stale.sqlite")
    await refresh(svc, conn, bind, ctx)
    await svc.update_preferences(ctx, binding_id=bind.binding_id,
        expected_revision=bind.revision, pull_fields=("rating",))
    original = svc.plan_sync
    injected = False
    async def edit_after_plan(context, binding_id):
        nonlocal injected
        plan = await original(context, binding_id)
        if not injected:
            injected = True
            item = await svc.library.get(context, media[0].media_id)
            await svc.library.update_item(context, item.library_item_id, {"rating": 9},
                expected_revision=item.revision, request_key="concurrent-local-edit")
        return plan
    svc.plan_sync = edit_after_plan
    await svc.apply_remote_changes(ctx, binding_id=bind.binding_id, request_key="stale-pull")
    value = (await svc.library.get(ctx, media[0].media_id)).rating
    assert value == 7
    emit("R7", planned_local_rating=8, intervening_local_rating=9,
        committed_rating=value, stale_plan_overwrote_new_edit=True)

    # R8: local effect commits before baseline; fault after Library update.
    repos, ctx, svc, conn, bind, media = await prepare(root / "atomic.sqlite")
    await refresh(svc, conn, bind, ctx)
    await svc.update_preferences(ctx, binding_id=bind.binding_id,
        expected_revision=bind.revision, pull_fields=("rating",))
    def fail_baseline(*args, **kwargs):
        raise RuntimeError("synthetic baseline failure")
    svc._write_baseline = fail_baseline
    try:
        await svc.apply_remote_changes(ctx, binding_id=bind.binding_id, request_key="atomic-pull")
    except RuntimeError:
        pass
    with svc.store.transaction() as tx:
        baseline = tx.get_baseline(bind.binding_id, media[0].media_id, "rating")
    local_value = (await svc.library.get(ctx, media[0].media_id)).rating
    assert local_value == 7 and baseline["remote_value"] == 8
    emit("R8", local_rating=local_value, baseline_rating=baseline["remote_value"],
        split_commit_confirmed=True)

    # R9: a distinct search-only/detail provider can resolve into the same DB schema.
    repos, ctx = environment(root / "provider.sqlite")
    provider = "audit-readonly"
    obj = entity("1", provider=provider, media_type="book", entity_kind="work",
        title="Synthetic Book")
    lookup = FakeLookup(search_items=(search_item("1", provider=provider,
        media_type="book", title="Synthetic Book"),), details={obj.ref.key(): obj})
    registration = fake_registration(provider, lookup=lookup,
        capabilities=frozenset({"lookup_search", "lookup_detail"}))
    svc = CatalogService(repos, ProviderRegistry([registration],
        enabled_provider_ids=frozenset({provider})))
    result = await svc.search(ctx, CatalogSearchRequest(query="Synthetic Book"))
    assert len(result.items) == 1 and result.items[0].provider == provider
    with repos.transaction() as tx:
        before = tx.execute("SELECT COUNT(*) AS n FROM media_items").fetchone()["n"]
    saved = await svc.ensure_external_entity(maint(ctx), obj.ref)
    again = await svc.resolve_external_ref(ctx, obj.ref)
    assert before == 0 and again.media_id == saved.media_id and len(saved.media_id) == 36
    emit("R9", provider=provider, query_candidates=1, query_persisted_subjects=before,
        saved_internal_uuid=True, core_or_schema_changes=0,
        dedicated_import_preview_available=False)

    # R10: Keep Local decision is lost from subsequent comparison semantics.
    repos, ctx, svc, conn, bind, media = await prepare(root / "keep-local.sqlite")
    item = await svc.library.get(ctx, media[0].media_id)
    await svc.library.update_item(ctx, item.library_item_id, {"rating": 9},
        expected_revision=item.revision, request_key="keep-local-edit")
    await refresh(svc, conn, bind, ctx)
    plan = await svc.plan_sync(ctx, bind.binding_id)
    conflict = next(x for x in plan.conflicts if x.field == "rating")
    await svc.resolve_conflict(ctx, conflict_id=conflict.conflict_id,
        resolution="local", request_key="keep-local")
    new_plan = await svc.plan_sync(ctx, bind.binding_id)
    new_conflict = next(x for x in new_plan.conflicts if x.field == "rating")
    assert new_conflict.status == "open" and new_conflict.conflict_id != conflict.conflict_id
    emit("R10", keep_local_decision_followed_by_new_open_conflict=True,
        local_rating=(await svc.library.get(ctx, media[0].media_id)).rating)

def main():
    expected = (BACKEND / ".venv").resolve()
    assert expected in Path(sys.executable).resolve().parents, sys.executable
    assert Path.cwd().resolve() == BACKEND.resolve(), Path.cwd()
    artifacts = BACKEND / ".artifacts"
    artifacts.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="media-audit-", dir=artifacts) as tmp:
        asyncio.run(observe(Path(tmp)))
    print("OBSERVATIONS_CONFIRMED=10; TARGET_COMPLIANCE=FAIL; NETWORK_CALLS=0")

if __name__ == "__main__":
    main()
