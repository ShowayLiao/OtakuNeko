from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from harness_adapters.model.credentials import use_model_credential
from harness_adapters.model.targets import use_model_target
from harness_application.sessions.service import SessionService
from harness_application.sessions.sqlite_transcript import SQLiteTranscript
from harness_application.sessions.transcript import TranscriptEntry
from harness_core.contracts.context import (
    ContextMessage,
    MessageRole,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.models import ModelRequest
from otakuneko_backend.cloud_guard import (
    CloudConcurrencyExceeded,
    RateLimiter,
    RunConcurrencyGuard,
    conversation_expired,
    retention_cutoff,
)
from otakuneko_backend.config import BackendConfig
from otakuneko_backend.trial_model import (
    ManagedTrialModelGateway,
    TrialCallContext,
    use_trial_context,
)
from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_infrastructure.repository_sets import SqliteRepositorySet
from otakuneko_infrastructure.trial_repository import TrialRepository
from otakuneko_services.identity import IdentityService
from otakuneko_services.trial import (
    AeadInviteCodeVerifier,
    TrialProfile,
    TrialService,
    TrialSettings,
)

SECRET = "0123456789abcdef0123456789abcdef"


def _request(call_id: str = "mcall-1") -> ModelRequest:
    return ModelRequest(
        model_call_id=call_id,
        run_id="run-1",
        trace_id="trace-1",
        messages=(
            ContextMessage(
                role=MessageRole.USER,
                content="hello",
                trust=TrustLabel.UNTRUSTED_DATA,
                source=SourceRef(kind=SourceKind.USER_INPUT, ref_id="input-1"),
            ),
        ),
        output_reserve_tokens=4096,
    )


class _BaseGateway:
    provider_id = "byok-base"
    capabilities = object()

    async def infer(self, request: ModelRequest):
        raise AssertionError("managed trial must not reach BYOK base")

    async def stream_control(self, request: ModelRequest):
        raise AssertionError("managed trial must not reach BYOK base")
        yield  # pragma: no cover

    async def stream(self, request: ModelRequest):
        raise AssertionError("managed trial must not reach BYOK base")
        yield  # pragma: no cover


def _profile() -> TrialProfile:
    return TrialProfile(
        profile_id="deepseek_chat",
        display_name="Trial DeepSeek",
        model_name="deepseek-chat",
        endpoint="https://api.deepseek.com/chat/completions",
        upstream_api_key="sk-trial-server-only-canary",
        cache_hit_micro_per_1m=100_000,
        cache_miss_micro_per_1m=200_000,
        output_micro_per_1m=300_000,
        max_output_tokens=100,
    )


def test_cloud_config_defaults_preserve_local_and_fail_closed_server(monkeypatch, tmp_path):
    for key in list(__import__("os").environ):
        if key.startswith("OTAKUNEKO_") or key.startswith("HARNESS_MODEL_"):
            monkeypatch.delenv(key, raising=False)
    sqlite_path = tmp_path / "business.sqlite3"
    monkeypatch.setenv("OTAKUNEKO_DB_BACKEND", "sqlite")
    monkeypatch.setenv("OTAKUNEKO_SQLITE_PATH", str(sqlite_path))
    local = BackendConfig.from_env()
    assert local.deployment_mode == "local_single_user"
    assert local.agent_budget_mode == "unbounded"
    assert local.conversation_retention_days == 0
    assert local.mcp_dynamic_registration_enabled is True
    assert local.personal_background_learning_enabled is True
    assert local.rate_limits_enabled is False
    assert local.max_concurrent_runs_per_user is None
    assert local.attachment_max_bytes == 20 * 1024 * 1024
    assert local.attachment_global_quota_bytes is None
    assert local.harness_db_backend == "sqlite"
    monkeypatch.setenv("OTAKUNEKO_DEPLOYMENT_MODE", "server_multi_user")
    with pytest.raises(ValueError, match="REVERSE_PROXY_SECRET"):
        BackendConfig.from_env()
    monkeypatch.setenv("OTAKUNEKO_REVERSE_PROXY_SECRET", "r" * 32)
    with pytest.raises(ValueError, match="PUBLIC_ORIGIN"):
        BackendConfig.from_env()
    monkeypatch.setenv("OTAKUNEKO_PUBLIC_ORIGIN", "http://app.example.com")
    with pytest.raises(ValueError, match="HTTPS"):
        BackendConfig.from_env()
    monkeypatch.setenv("OTAKUNEKO_PUBLIC_ORIGIN", "https://app.example.com")
    cloud = BackendConfig.from_env()
    assert cloud.deployment_mode == "server_multi_user"
    assert cloud.agent_budget_mode == "bounded"
    assert cloud.conversation_retention_days == 14
    assert cloud.mcp_dynamic_registration_enabled is False
    assert cloud.personal_background_learning_enabled is False
    assert cloud.rate_limits_enabled is True
    assert cloud.max_concurrent_runs_per_user == 1
    assert cloud.max_concurrent_runs_global == 30
    assert cloud.attachment_max_bytes == 5 * 1024 * 1024
    assert cloud.attachment_quota_bytes == 20 * 1024 * 1024
    assert cloud.attachment_global_quota_bytes == 5 * 1024 * 1024 * 1024
    assert cloud.debug_capture_allowed is False
    assert cloud.reverse_proxy_secret == "r" * 32
    assert cloud.trial_enabled is False
    assert "r" * 32 not in repr(cloud)
    monkeypatch.setenv("OTAKUNEKO_MAX_CONCURRENT_RUNS_GLOBAL", "7")
    assert BackendConfig.from_env().max_concurrent_runs_global == 7
    monkeypatch.setenv("OTAKUNEKO_HARNESS_DB_BACKEND", "postgresql")
    with pytest.raises(ValueError, match="HARNESS_POSTGRES_DSN"):
        BackendConfig.from_env()


def test_rate_limiter_isolated_buckets_and_retry_after():
    now = [100.0]
    limiter = RateLimiter(clock=lambda: now[0])
    for _ in range(2):
        assert limiter.check("agent_byok", "alice", limit=2).allowed
    denied = limiter.check("agent_byok", "alice", limit=2)
    assert denied.allowed is False
    assert denied.retry_after_seconds == 60
    assert limiter.check("agent_trial", "alice", limit=2).allowed
    assert limiter.check("agent_byok", "bob", limit=2).allowed
    now[0] += 30
    mid = limiter.check("agent_byok", "alice", limit=2)
    assert mid.allowed is False and mid.retry_after_seconds == 30
    now[0] += 30.1
    assert limiter.check("agent_byok", "alice", limit=2).allowed


def test_concurrency_guard_per_user_global_release_and_ttl():
    now = [10.0]
    guard = RunConcurrencyGuard(
        max_per_user=1, max_global=2, clock=lambda: now[0], lease_ttl_seconds=30.0
    )
    first = guard.acquire("alice")
    with pytest.raises(CloudConcurrencyExceeded) as denied:
        guard.acquire("alice")
    assert denied.value.reason == "per_user_limit"
    second = guard.acquire("bob")
    with pytest.raises(CloudConcurrencyExceeded) as global_denied:
        guard.acquire("carol")
    assert global_denied.value.reason == "global_limit"
    guard.release(first)
    guard.release(first)
    assert guard.active_count == 1
    now[0] += 31
    assert guard.active_count == 0
    guard.release(second)
    assert guard.active_count == 0


def test_ttl_boundary_and_zero_disables():
    now = datetime(2026, 12, 22, tzinfo=UTC)
    assert conversation_expired(now - timedelta(days=14), now, 14) is True
    assert conversation_expired(now - timedelta(days=14) + timedelta(seconds=1), now, 14) is False
    assert conversation_expired(now - timedelta(days=999), now, 0) is False
    assert retention_cutoff(now, 0) is None
    assert retention_cutoff(now, 14) == now - timedelta(days=14)


def test_sqlite_transcript_last_activity_drives_session_retention(tmp_path: Path):
    store = SQLiteTranscript(tmp_path / "transcript.sqlite3")
    try:
        store.create_session(
            "session-1",
            owner_ref="user-1",
            tenant_id="tenant-1",
            created_at="2026-01-01T00:00:00+00:00",
        )
        assert store.last_activity_at("session-1") == "2026-01-01T00:00:00+00:00"
        store.append_committed(
            "session-1",
            TranscriptEntry(
                entry_id="run-1:user",
                run_id="run-1",
                role=MessageRole.USER,
                content="hello",
            ),
            committed_at="2026-01-10T00:00:00+00:00",
            ensure_title_job=True,
        )
        assert store.last_activity_at("session-1") == "2026-01-10T00:00:00+00:00"
        service = object.__new__(SessionService)
        service._transcript = store
        service._conversation_retention_days = 14
        service._retention_clock = lambda: datetime(2026, 1, 20, tzinfo=UTC)
        assert service._session_expired("session-1") is False
        service._retention_clock = lambda: datetime(2026, 1, 24, tzinfo=UTC)
        assert service._session_expired("session-1") is True
    finally:
        store.close()


def test_managed_trial_gateway_reserves_settles_usage_and_marks_missing_usage_pending(
    tmp_path: Path,
):
    repositories = SqliteRepositorySet(SqliteDatabase(tmp_path / "business.sqlite3"))
    repositories.migrate()
    identity = IdentityService(repositories, local_setup_secret="local-owner-secret")
    owner = identity.initialize_local_owner("local-owner-secret", display_name="Owner")
    profile = _profile()
    verifier = AeadInviteCodeVerifier(SECRET)
    service = TrialService(
        repositories,
        TrialRepository,
        verifier=verifier,
        profiles={profile.profile_id: profile},
        settings=TrialSettings(),
    )
    code = verifier.mint(cid="inv_test_0001", profile=profile.profile_id, budget_micro=1_000_000)
    redeemed = service.redeem(owner.user_id, code)
    assert redeemed["bound"] is True and redeemed["available_micro"] == 1_000_000
    service.set_budget(10_000_000, 10_000_000)

    seen_requests: list[dict] = []
    responses = iter(
        [
            {
                "id": "chatcmpl-1",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "hi"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 100,
                    "completion_tokens": 20,
                    "prompt_cache_hit_tokens": 40,
                    "prompt_cache_miss_tokens": 60,
                },
            },
            {
                "id": "chatcmpl-2",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "no usage"},
                        "finish_reason": "stop",
                    }
                ],
            },
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen_requests.append(body)
        return httpx.Response(200, json=next(responses))

    async def scenario() -> dict:
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        gateway = ManagedTrialModelGateway(_BaseGateway(), trial=service, client=client)
        context = TrialCallContext(user_id=owner.user_id, profile=profile)
        with use_trial_context(context), use_model_credential(None), use_model_target(None):
            assert gateway.capabilities.reasoning.supported is False
            response = await gateway.infer(_request("mcall-1"))
            assert response.usage is not None
            first_status = service.status(owner.user_id)
            assert first_status["spent_micro"] == 22
            assert first_status["reserved_micro"] == 0
            assert first_status["available_micro"] == 1_000_000 - 22
            await gateway.infer(_request("mcall-2"))
            second_status = service.status(owner.user_id)
        await gateway.aclose()
        return {"first": first_status, "second": second_status}

    result = asyncio.run(scenario())
    assert result["second"]["spent_micro"] == 22
    assert result["second"]["reserved_micro"] > 0
    report = service.report()
    assert report["ledger"]["settled"] == 1
    assert report["ledger"]["pending_reconciliation"] == 1
    assert all(body["model"] == "deepseek-chat" for body in seen_requests)
    assert all("sk-trial-server-only-canary" not in json.dumps(body) for body in seen_requests)
    assert all("reasoning_effort" not in body for body in seen_requests)
    assert all(body["max_tokens"] == 100 for body in seen_requests)
    serialized = json.dumps(result)
    assert "sk-trial-server-only-canary" not in serialized
    assert code not in serialized
