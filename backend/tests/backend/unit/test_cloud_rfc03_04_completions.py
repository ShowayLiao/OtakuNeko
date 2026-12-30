from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from starlette.testclient import TestClient
from tests.backend.integration.test_http_media import _config

from harness_adapters.state.sqlite import SQLiteRunJournal
from harness_application.sessions.sqlite_transcript import SQLiteTranscript
from harness_application.sessions.transcript import TranscriptEntry
from harness_core.contracts.context import MessageRole
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelCompleted,
    ModelDecision,
    ModelRequest,
    ModelResponse,
    ModelStreamFact,
    ModelStreamFailed,
    ModelUsage,
    ProviderCapabilities,
    UsageAvailability,
)
from harness_core.ports.models import ModelCapabilityError, ModelRejectedError
from harness_host.catalog_guard import RunCatalogStore
from otakuneko_backend.assist_store import AssistStore
from otakuneko_backend.cloud_guard import RunConcurrencyGuard
from otakuneko_backend.http_api import create_app
from otakuneko_backend.retention_cleanup import SessionRetentionCleaner
from otakuneko_backend.trial_model import (
    ManagedTrialModelGateway,
    TrialCallContext,
    TrialDisconnectWatcher,
    probe_managed_trial,
    trial_preflight,
    use_trial_context,
)
from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_infrastructure.repository_sets import SqliteRepositorySet
from otakuneko_infrastructure.trial_repository import TrialRepository
from otakuneko_services.library import LibraryService
from otakuneko_services.trial import (
    AeadInviteCodeVerifier,
    TrialProfile,
    TrialService,
    TrialSettings,
    mint_invite_token,
)

ORIGIN = "https://app.example.com"
PROXY_SECRET = "synthetic-cloud-proxy-secret-with-at-least-32-bytes"
INVITE_SECRET = "0123456789abcdef0123456789abcdef"
PROFILE_DICT = {
    "profile_id": "deepseek_chat",
    "display_name": "Trial DeepSeek",
    "model_name": "deepseek-chat",
    "endpoint": "https://api.deepseek.com/chat/completions",
    "upstream_api_key": "sk-unit-trial-key-canary",
    "cache_hit_micro_per_1m": 100_000,
    "cache_miss_micro_per_1m": 200_000,
    "output_micro_per_1m": 300_000,
    "max_output_tokens": 4096,
}


def _make_trial_service(
    tmp_path: Path, *, endpoint: str = "https://api.deepseek.com/chat/completions"
) -> tuple[TrialService, SqliteDatabase, str]:
    db_path = tmp_path / "trial.sqlite3"
    db = SqliteDatabase(db_path)
    repos = SqliteRepositorySet(db)
    repos.migrate()
    user_id = "00000000-0000-0000-0000-0000000000aa"
    tenant_id = "00000000-0000-0000-0000-0000000000bb"
    with db.transaction() as tx:
        tx.execute(
            "INSERT INTO users(user_id, tenant_id, display_name, status, created_at, updated_at) "
            "VALUES (?, ?, 'tester', 'active', '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z')",
            (user_id, tenant_id),
        )
    profile = TrialProfile(
        profile_id="deepseek_chat",
        display_name="Trial DeepSeek",
        model_name="deepseek-chat",
        endpoint=endpoint,
        upstream_api_key="sk-unit-trial-key-canary",
        cache_hit_micro_per_1m=100_000,
        cache_miss_micro_per_1m=200_000,
        output_micro_per_1m=300_000,
        max_output_tokens=4096,
    )
    settings = TrialSettings(max_codes_per_user=1)
    service = TrialService(
        repos,
        TrialRepository,
        verifier=AeadInviteCodeVerifier(INVITE_SECRET),
        profiles=[profile],
        settings=settings,
        enabled=True,
    )
    service.set_budget(100_000_000, 50_000_000)
    code = mint_invite_token(
        INVITE_SECRET,
        cid="inv_stream_0001",
        profile="deepseek_chat",
        budget_micro=5_000_000,
    )
    service.redeem(user_id, code)
    return service, db, user_id


def _sample_request(call_id: str) -> ModelRequest:
    from harness_core.contracts.context import ContextMessage, SourceKind, SourceRef, TrustLabel
    from harness_core.contracts.tools import ToolDefinitionProjection

    return ModelRequest(
        run_id="run-stream-1",
        trace_id="trace-stream-1",
        model_call_id=call_id,
        messages=(
            ContextMessage(
                role=MessageRole.USER,
                content="hello world",
                trust=TrustLabel.AUTHORIZED_DATA,
                source=SourceRef(kind=SourceKind.USER_INPUT, ref_id="u1"),
            ),
        ),
        tool_definitions=(
            ToolDefinitionProjection(
                capability_id="otakuneko.media",
                capability_version="1.0.0",
                action_id="search_library",
                description="Search library items",
                input_schema={"type": "object", "properties": {"query": {"type": "string"}}},
            ),
        ),
        output_reserve_tokens=1024,
        stream=True,
    )


class _StubGateway:
    def __init__(self, facts: list[ModelStreamFact], error: Exception | None = None) -> None:
        self._facts = facts
        self._error = error
        self.provider_id = "stub"
        self.capabilities = ProviderCapabilities(
            supports_tools=True,
            supports_stream=True,
            supports_structured_output=True,
            supports_parallel_tool_calls=True,
            usage_availability=UsageAvailability.AVAILABLE,
        )

    async def infer(self, request: ModelRequest) -> ModelResponse:
        del request
        raise AssertionError("not used")

    async def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
        del request
        for fact in self._facts:
            yield fact
        if self._error is not None:
            raise self._error

    async def stream(self, request: ModelRequest) -> AsyncIterator[Any]:
        del request
        if False:
            yield None


def _completed_fact(call_id: str, usage: ModelUsage | None) -> ModelCompleted:
    return ModelCompleted(
        model_call_id=call_id,
        ordered_offset=0,
        response=ModelResponse(
            model_call_id=call_id,
            provider_id="managed-trial:deepseek_chat",
            model_id="deepseek-chat",
            decision=ModelDecision(
                kind=DecisionKind.FINAL,
                final=FinalAnswer(disposition=Disposition.ANSWERED, content="ok"),
            ),
            finish_reason=FinishReason.STOP,
            usage=usage,
        ),
    )


def test_model_rejected_error_sanitizes_code() -> None:
    err = ModelRejectedError("trial_quota_exhausted")
    assert err.safe_error_code == "trial_quota_exhausted"
    assert err.safe_code == "trial_quota_exhausted"
    bad = ModelRejectedError("secret sk-12345!")
    assert bad.safe_error_code == "model_error"


@pytest.mark.parametrize(
    ("configured", "expected"),
    [
        ("https://api.deepseek.com", "https://api.deepseek.com/chat/completions"),
        ("https://api.deepseek.com/", "https://api.deepseek.com/chat/completions"),
        ("https://api.deepseek.com/chat/completions", "https://api.deepseek.com/chat/completions"),
        ("https://example.org/v1", "https://example.org/v1/chat/completions"),
        (
            "https://example.org/prefix/chat/completions/",
            "https://example.org/prefix/chat/completions",
        ),
    ],
)
def test_trial_probe_and_stream_use_same_chat_endpoint(
    tmp_path: Path, configured: str, expected: str
) -> None:
    service, _db, user_id = _make_trial_service(tmp_path, endpoint=configured)
    urls = []

    def respond(request: httpx.Request) -> httpx.Response:
        urls.append(str(request.url))
        if str(request.url) != expected:
            return httpx.Response(404)
        if json.loads(request.content).get("stream"):
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                text='data: {"id":"test","choices":[{"index":0,"delta":{"content":"OK"},'
                '"finish_reason":"stop"}],"usage":{"prompt_tokens":5,"completion_tokens":1,'
                '"total_tokens":6}}\n\ndata: [DONE]\n\n',
            )
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"role": "assistant", "content": "OK"}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 1},
            },
        )

    async def scenario() -> None:
        context = await trial_preflight(service, user_id)
        await probe_managed_trial(service, context, transport=httpx.MockTransport(respond))
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            gateway = ManagedTrialModelGateway(_StubGateway([]), trial=service, client=client)
            with use_trial_context(context):
                facts = [f async for f in gateway.stream_control(_sample_request("mc-route"))]
        assert urls == [expected, expected]
        assert isinstance(facts[-1], ModelCompleted)

    asyncio.run(scenario())


def test_trial_stream_reports_upstream_404_without_retry_or_body(tmp_path: Path) -> None:
    service, _db, user_id = _make_trial_service(tmp_path)
    profile = service.profiles["deepseek_chat"]
    requests = []

    def reject(request: httpx.Request) -> httpx.Response:
        requests.append((str(request.url), json.loads(request.content)["model"]))
        return httpx.Response(404, text="private upstream detail")

    async def scenario() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(reject)) as client:
            gateway = ManagedTrialModelGateway(_StubGateway([]), trial=service, client=client)
            with use_trial_context(TrialCallContext(user_id=user_id, profile=profile)):
                facts = [fact async for fact in gateway.stream_control(_sample_request("mc-404"))]
        assert requests == [(profile.endpoint, profile.model_name)]
        assert len(facts) == 1 and isinstance(facts[0], ModelStreamFailed)
        assert facts[0].error_code == "provider_http_404"
        assert "private upstream detail" not in repr(facts)

    asyncio.run(scenario())


def test_managed_trial_streaming_settlement_pending_and_release(tmp_path: Path) -> None:
    service, _db, user_id = _make_trial_service(tmp_path)
    profile = service.profiles["deepseek_chat"]
    base = _StubGateway([])
    gateway = ManagedTrialModelGateway(base, trial=service)

    async def _run() -> None:
        ctx = TrialCallContext(user_id=user_id, profile=profile)
        with use_trial_context(ctx):
            # 1. Completed with DeepSeek cache_read/cache_miss/output settles exact micro-units.
            usage = ModelUsage(
                input_tokens=1_000,
                output_tokens=1_000,
                cache_read_tokens=400,
                cache_miss_tokens=600,
            )
            gateway._gateways["deepseek_chat"] = _StubGateway([_completed_fact("mc-1", usage)])
            facts = [f async for f in gateway.stream_control(_sample_request("mc-1"))]
            assert len(facts) == 1
            # (400 * 100k + 600 * 200k + 1000 * 300k) / 1M = 460 micro-units
            status = service.status(user_id)
            assert status["spent_micro"] == 460
            assert status["reserved_micro"] == 0

            # 2. Missing usage keeps reservation in pending_reconciliation.
            gateway._gateways["deepseek_chat"] = _StubGateway([_completed_fact("mc-2", None)])
            _ = [f async for f in gateway.stream_control(_sample_request("mc-2"))]
            assert service.status(user_id)["reserved_micro"] > 0

            # 3. ModelStreamFailed keeps reservation pending.
            before_reserved = service.status(user_id)["reserved_micro"]
            gateway._gateways["deepseek_chat"] = _StubGateway(
                [
                    ModelStreamFailed(
                        model_call_id="mc-3",
                        error_code="provider_http_502",
                        ordered_offset=0,
                    )
                ]
            )
            _ = [f async for f in gateway.stream_control(_sample_request("mc-3"))]
            assert service.status(user_id)["reserved_micro"] > before_reserved

            # 4. Pre-yield ModelCapabilityError releases reservation.
            before_cap = service.status(user_id)["reserved_micro"]
            gateway._gateways["deepseek_chat"] = _StubGateway(
                [], error=ModelCapabilityError("unsupported")
            )
            with pytest.raises(ModelCapabilityError):
                _ = [f async for f in gateway.stream_control(_sample_request("mc-4"))]
            assert service.status(user_id)["reserved_micro"] == before_cap

            # 5. Paused service fails closed with ModelRejectedError before upstream call.
            service.pause()
            with pytest.raises(ModelRejectedError) as exc_info:
                _ = [f async for f in gateway.stream_control(_sample_request("mc-5"))]
            assert exc_info.value.safe_error_code == "trial_service_paused"

    asyncio.run(_run())


def test_trial_disconnect_watcher_grace_and_reconnect() -> None:
    cancelled: list[tuple[str, str]] = []

    async def _cancel(_actor: Any, session_id: str, run_id: str) -> None:
        cancelled.append((session_id, run_id))

    async def _run() -> None:
        watcher = TrialDisconnectWatcher(grace_seconds=0.05, cancel_callback=_cancel)
        # Never-subscribed run cancels after grace.
        watcher.register("actor", "s1", "r1")
        await asyncio.sleep(0.08)
        assert ("s1", "r1") in cancelled

        # Subscribing cancels timer; disconnecting restarts it.
        watcher.register("actor", "s2", "r2")
        with watcher.subscribe("r2"):
            await asyncio.sleep(0.08)
            assert ("s2", "r2") not in cancelled
        await asyncio.sleep(0.08)
        assert ("s2", "r2") in cancelled

        # Shutdown cancels pending timers without firing cancel callback.
        watcher.register("actor", "s3", "r3")
        await watcher.aclose()
        await asyncio.sleep(0.08)
        assert ("s3", "r3") not in cancelled

    asyncio.run(_run())


def test_run_concurrency_guard_reconciles_only_target_user() -> None:
    guard = RunConcurrencyGuard(max_per_user=2, max_global=4)
    lease_a = guard.acquire(tenant_id="tenant-1", owner_ref="user-a")
    lease_b = guard.acquire(tenant_id="tenant-1", owner_ref="user-b")
    guard.bind_run("run-a", lease_a)
    guard.bind_run("run-b", lease_b)
    assert guard.active_count == 2
    # Reconciling user-a with empty active set must NOT drop user-b's lease.
    released = guard.reconcile_owner_runs(
        tenant_id="tenant-1", owner_ref="user-a", active_run_ids=set()
    )
    assert released == 1
    assert guard.active_for_owner(tenant_id="tenant-1", owner_ref="user-a") == 0
    assert guard.active_for_owner(tenant_id="tenant-1", owner_ref="user-b") == 1


def test_managed_trial_estimate_tokens_serializes_tool_definitions_and_calls(
    tmp_path: Path,
) -> None:
    from harness_core.contracts.context import (
        AssistantToolCall,
        ContextMessage,
        SourceKind,
        SourceRef,
        TrustLabel,
    )
    from harness_core.contracts.tools import ToolDefinitionProjection

    service, _db, _user_id = _make_trial_service(tmp_path)
    gateway = ManagedTrialModelGateway(_StubGateway([]), trial=service)
    tool_def = ToolDefinitionProjection(
        capability_id="media.search",
        capability_version="1.0.0",
        action_id="search",
        description="Search media catalog",
        input_schema={"type": "object", "properties": {"query": {"type": "string"}}},
    )
    call = AssistantToolCall(call_id="tc-1", capability_id="media.search")
    base_request = _sample_request("mc-est-1")
    rich_request = replace(
        base_request,
        model_call_id="mc-est-2",
        messages=(
            *base_request.messages,
            ContextMessage(
                role=MessageRole.ASSISTANT,
                content="",
                trust=TrustLabel.UNTRUSTED_DATA,
                source=SourceRef(kind=SourceKind.MODEL_OUTPUT, ref_id="m1"),
                assistant_tool_calls=(call,),
            ),
        ),
        tool_definitions=(tool_def,),
    )
    base_tokens = gateway._estimate_input_tokens(base_request)
    rich_tokens = gateway._estimate_input_tokens(rich_request)
    assert rich_tokens > base_tokens


def test_session_retention_cleaner_purges_expired_and_preserves_business_and_trial(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "business.sqlite3"
    db = SqliteDatabase(db_path)
    repos = SqliteRepositorySet(db)
    repos.migrate()
    user_id = "00000000-0000-0000-0000-0000000000cc"
    tenant_id = "00000000-0000-0000-0000-0000000000dd"
    with db.transaction() as tx:
        tx.execute(
            "INSERT INTO users(user_id, tenant_id, display_name, status, created_at, updated_at) "
            "VALUES (?, ?, 'ttluser', 'active', '2026-11-01T00:00:00Z', '2026-11-01T00:00:00Z')",
            (user_id, tenant_id),
        )
        tx.execute(
            """INSERT INTO trial_redemptions(code_id, user_id, model_profile, granted_micro,
                   redeemed_at)
               VALUES ('inv_keep', ?, 'deepseek_chat', 1000, '2026-11-01T00:00:00Z')""",
            (user_id,),
        )
        tx.execute(
            """INSERT INTO personal_sources(source_ref_id, tenant_id, subject_ref, owner_service,
                   source_kind, source_id, source_version, access_scope, observed_at, audit_ref,
                   schema_version)
               VALUES ('src-exp', ?, ?, 'session', 'conversation', 's-expired', 'v1', 'read',
                       '2026-11-01T00:00:00Z', 'audit', '1.0')""",
            (tenant_id, user_id),
        )

    now = datetime(2026, 12, 22, 0, 0, tzinfo=UTC)
    old_ts = (now - timedelta(days=20)).isoformat().replace("+00:00", "Z")
    fresh_ts = (now - timedelta(days=2)).isoformat().replace("+00:00", "Z")

    journal = SQLiteRunJournal(tmp_path / "journal.sqlite3")
    transcript = SQLiteTranscript(tmp_path / "transcript.sqlite3")
    catalog = RunCatalogStore(tmp_path / "catalog.sqlite3")
    catalog.open()
    assist = AssistStore(tmp_path / "assist.sqlite3")

    transcript.create_session(
        "s-expired", owner_ref=user_id, tenant_id=tenant_id, created_at=old_ts
    )
    transcript.append_committed(
        "s-expired",
        TranscriptEntry(
            entry_id="e-old",
            run_id="r-old",
            role=MessageRole.USER,
            content="old message",
        ),
        committed_at=old_ts,
    )
    transcript.create_session(
        "s-fresh", owner_ref=user_id, tenant_id=tenant_id, created_at=fresh_ts
    )

    async def _run() -> None:
        await assist.reserve(
            invocation_id="ai-old",
            scope_key="scope-old",
            purpose_id="media.summary",
            purpose_version="1",
            request_digest="d1",
            model_name="deepseek-chat",
            model_endpoint="https://api.deepseek.com/chat/completions",
            now=old_ts,
        )
        await assist.complete("ai-old", status="succeeded", output={"summary": "old"}, now=old_ts)

        class _FakeSessions:
            async def delete_session(self, _actor: Any, session_id: str) -> None:
                transcript.delete_session(session_id)

        cleaner = SessionRetentionCleaner(
            retention_days=14,
            sessions=_FakeSessions(),
            transcript=transcript,
            journal=journal,
            catalog_store=catalog,
            assist_store=assist,
            business_database=db,
            clock=lambda: now,
        )
        result = await cleaner.run_once()
        assert result.sessions_deleted == 1
        assert result.assist_invocations_deleted == 1
        assert result.personal_sources_invalidated == 1
        assert transcript.owner("s-expired") is None
        assert transcript.owner("s-fresh") is not None
        # Redemption row and user remain completely untouched.
        with db.transaction() as tx:
            assert tx.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1
            assert tx.execute("SELECT COUNT(*) FROM trial_redemptions").fetchone()[0] == 1
            assert (
                tx.execute(
                    "SELECT COUNT(*) FROM personal_sources WHERE source_id = 's-expired'"
                ).fetchone()[0]
                == 0
            )

    try:
        asyncio.run(_run())
    finally:
        assist.close()
        transcript.close()
        journal.close()
        del repos


def test_managed_trial_task_rejects_mixed_key_and_unbound_user(tmp_path: Path) -> None:
    cfg = replace(
        _config(tmp_path / "business.sqlite3"),
        deployment_mode="server_multi_user",
        allow_remote_registration=True,
        public_origin=ORIGIN,
        reverse_proxy_secret=PROXY_SECRET,
        local_setup_secret=None,
        trial_enabled=True,
        trial_profiles_json=json.dumps({"deepseek_chat": PROFILE_DICT}),
        invite_token_secret=INVITE_SECRET,
    )
    app = create_app(config=cfg)
    with TestClient(
        app,
        base_url=ORIGIN,
        headers={"Origin": ORIGIN, "X-Otakuneko-Proxy-Secret": PROXY_SECRET},
    ) as client:
        legal = client.get("/api/v2/auth/legal").json()
        reg = client.post(
            "/api/v2/auth/register",
            json={
                "username": "taskuser",
                "password": "CorrectHorse1",
                "legal_accepted": True,
                "terms_version": legal["terms_version"],
                "privacy_version": legal["privacy_version"],
            },
        )
        assert reg.status_code == 201
        mixed = client.post(
            "/api/v2/agent/tasks",
            headers={"Idempotency-Key": "tk-mixed", "X-Model-Credential": "sk-byok"},
            json={
                "schema_version": "1.0",
                "purpose": "media.summary.gather",
                "input": {"media_id": "m1"},
                "model": {"mode": "managed_trial"},
            },
        )
        assert mixed.status_code in {400, 503}
        unbound = client.post(
            "/api/v2/agent/tasks",
            headers={"Idempotency-Key": "tk-unbound"},
            json={
                "schema_version": "1.0",
                "purpose": "media.summary.gather",
                "input": {"media_id": "m1"},
                "model": {"mode": "managed_trial"},
                "tool_capability_ids": [],
            },
        )
        assert unbound.status_code in {400, 403, 503}
        # Confirm LibraryService still works independently.
        ctx = app.state.backend_services.identity.context_from_session(
            client.cookies.get("otakuneko_session")
        )
        page = asyncio.run(LibraryService(app.state.backend_services.repositories).list_items(ctx))
        assert page.items == ()
