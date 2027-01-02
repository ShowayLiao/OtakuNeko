from __future__ import annotations

import asyncio
import base64
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from harness_adapters.model.credentials import use_model_credential
from harness_adapters.model.targets import use_model_target
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import SessionService
from harness_application.sessions.sqlite_transcript import SQLiteTranscript
from harness_application.sessions.transcript import (
    SessionReadState,
    TranscriptEntry,
    TranscriptSessionSummary,
)
from harness_core.contracts.context import (
    ContextMessage,
    MessageRole,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.models import ModelRequest
from harness_core.contracts.reasoning import ProviderContinuation
from harness_host.model_injection import DEEPSEEK_THINKING_PROTOCOL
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
    with pytest.raises(ValueError, match="OTAKUNEKO_ACCOUNT_CREDENTIAL_KEY"):
        BackendConfig.from_env()
    key = base64.urlsafe_b64encode(b"k" * 32).decode("ascii")
    for name, value in (
        ("OTAKUNEKO_HTTP_CURSOR_SECRET", "c" * 40),
        ("OTAKUNEKO_MCP_INTERNAL_SECRET", "m" * 40),
        ("OTAKUNEKO_ALLOW_INTERNAL_MCP_HTTP", "true"),
        ("OTAKUNEKO_MCP_INTERNAL_URL", "http://mcp-media:8001/mcp"),
        ("OTAKUNEKO_ACCOUNT_CREDENTIAL_KEY", key),
        ("OTAKUNEKO_SOURCE_CREDENTIAL_KEY", key),
        ("OTAKUNEKO_WEB_RETRIEVAL_KEY", key),
        ("OTAKUNEKO_INVITE_TOKEN_SECRET", "i" * 40),
        ("OTAKUNEKO_TRIAL_MODEL_API_KEY", "sk-cloud-trial-key"),
    ):
        monkeypatch.setenv(name, value)
    for suffix in ("CLIENT_ID", "CLIENT_SECRET", "REDIRECT_URI"):
        monkeypatch.setenv(f"OTAKUNEKO_BANGUMI_{suffix}", "")
    cloud = BackendConfig.from_env()
    assert cloud.bangumi_oauth_client_id is None
    assert cloud.bangumi_oauth_client_secret is None
    assert cloud.bangumi_oauth_redirect_uri is None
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
    assert cloud.trial_model_api_key == "sk-cloud-trial-key"
    assert "sk-cloud-trial-key" not in repr(cloud)
    assert "r" * 32 not in repr(cloud)
    monkeypatch.setenv("OTAKUNEKO_TRIAL_ENABLED", "false")
    for name in ("INVITE_TOKEN_SECRET", "TRIAL_MODEL_API_KEY", "WEB_RETRIEVAL_KEY"):
        monkeypatch.delenv("OTAKUNEKO_" + name)
    assert BackendConfig.from_env().trial_enabled is False
    with monkeypatch.context() as scoped:
        scoped.setenv("OTAKUNEKO_WEB_RETRIEVAL_KEY", "invalid")
        with pytest.raises(ValueError, match="WEB_RETRIEVAL_KEY"):
            BackendConfig.from_env()
    with monkeypatch.context() as scoped:
        scoped.delenv("OTAKUNEKO_REVERSE_PROXY_SECRET")
        scoped.delenv("OTAKUNEKO_HTTP_CURSOR_SECRET")
        scoped.delenv("OTAKUNEKO_HTTP_HOST", raising=False)
        assert BackendConfig.from_env(personal_sidecar=True).trial_enabled is False
        with pytest.raises(ValueError, match="REVERSE_PROXY_SECRET"):
            BackendConfig.from_env()
    monkeypatch.setenv("OTAKUNEKO_MAX_CONCURRENT_RUNS_GLOBAL", "7")
    assert BackendConfig.from_env().max_concurrent_runs_global == 7
    monkeypatch.setenv("OTAKUNEKO_HARNESS_DB_BACKEND", "postgresql")
    with pytest.raises(ValueError, match="HARNESS_POSTGRES_DSN"):
        BackendConfig.from_env()


@pytest.mark.parametrize(
    "missing",
    [
        "OTAKUNEKO_HTTP_CURSOR_SECRET",
        "OTAKUNEKO_MCP_INTERNAL_SECRET",
        "OTAKUNEKO_ACCOUNT_CREDENTIAL_KEY",
        "OTAKUNEKO_INVITE_TOKEN_SECRET",
        "OTAKUNEKO_TRIAL_MODEL_API_KEY",
        "OTAKUNEKO_POSTGRES_DSN",
    ],
)
def test_cloud_config_fails_closed_when_any_required_secret_is_missing(
    monkeypatch, tmp_path, missing
):
    import os

    for key in list(os.environ):
        if key.startswith("OTAKUNEKO_") or key.startswith("HARNESS_MODEL_"):
            monkeypatch.delenv(key, raising=False)
    key = base64.urlsafe_b64encode(b"k" * 32).decode("ascii")
    environment = {
        "OTAKUNEKO_DB_BACKEND": "postgresql",
        "OTAKUNEKO_POSTGRES_DSN": "postgresql://user:pass@db:5432/otakuneko",
        "OTAKUNEKO_DEPLOYMENT_MODE": "server_multi_user",
        "OTAKUNEKO_PUBLIC_ORIGIN": "https://app.example.com",
        "OTAKUNEKO_REVERSE_PROXY_SECRET": "r" * 32,
        "OTAKUNEKO_HTTP_CURSOR_SECRET": "c" * 40,
        "OTAKUNEKO_MCP_INTERNAL_SECRET": "m" * 40,
        "OTAKUNEKO_ALLOW_INTERNAL_MCP_HTTP": "true",
        "OTAKUNEKO_MCP_INTERNAL_URL": "http://mcp-media:8001/mcp",
        "OTAKUNEKO_ACCOUNT_CREDENTIAL_KEY": key,
        "OTAKUNEKO_WEB_RETRIEVAL_KEY": key,
        "OTAKUNEKO_INVITE_TOKEN_SECRET": "i" * 40,
        "OTAKUNEKO_TRIAL_MODEL_API_KEY": "sk-cloud-trial-key",
        "OTAKUNEKO_AGENT_DATA_DIR": str(tmp_path / "agent"),
        "OTAKUNEKO_ATTACHMENT_DATA_DIR": str(tmp_path / "attachments"),
    }
    environment["OTAKUNEKO_TRIAL_ENABLED"] = "true"
    environment.pop(missing)
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    with pytest.raises(ValueError):
        BackendConfig.from_env()


def test_cloud_preview_allows_only_explicit_loopback_https(monkeypatch, tmp_path):
    import os

    for key in list(os.environ):
        if key.startswith("OTAKUNEKO_") or key.startswith("HARNESS_MODEL_"):
            monkeypatch.delenv(key, raising=False)
    key = base64.urlsafe_b64encode(b"k" * 32).decode("ascii")
    for name, value in {
        "OTAKUNEKO_DB_BACKEND": "postgresql",
        "OTAKUNEKO_POSTGRES_DSN": "postgresql://user:pass@postgres:5432/otakuneko",
        "OTAKUNEKO_DEPLOYMENT_MODE": "server_multi_user",
        "OTAKUNEKO_CLOUD_PREVIEW": "true",
        "OTAKUNEKO_PUBLIC_ORIGIN": "https://localhost:8443",
        "OTAKUNEKO_REVERSE_PROXY_SECRET": "r" * 32,
        "OTAKUNEKO_HTTP_CURSOR_SECRET": "c" * 40,
        "OTAKUNEKO_MCP_INTERNAL_SECRET": "m" * 40,
        "OTAKUNEKO_ALLOW_INTERNAL_MCP_HTTP": "true",
        "OTAKUNEKO_MCP_INTERNAL_URL": "http://mcp-media:8001/mcp",
        "OTAKUNEKO_ACCOUNT_CREDENTIAL_KEY": key,
        "OTAKUNEKO_WEB_RETRIEVAL_KEY": key,
        "OTAKUNEKO_INVITE_TOKEN_SECRET": "i" * 40,
        "OTAKUNEKO_TRIAL_MODEL_API_KEY": "sk-cloud-trial-key",
    }.items():
        monkeypatch.setenv(name, value)
    preview = BackendConfig.from_env()
    assert preview.cloud_preview_enabled is True
    assert preview.deployment_mode == "server_multi_user"
    assert preview.allow_local_auth_via_proxy is False
    assert preview.debug_capture_allowed is True
    monkeypatch.setenv("OTAKUNEKO_PUBLIC_ORIGIN", "https://cloud.example.com")
    with pytest.raises(ValueError, match="CLOUD_PREVIEW"):
        BackendConfig.from_env()


def test_cloud_preview_debug_capture_requires_opt_in_and_stays_disabled_in_prod() -> None:
    repo_root = Path(__file__).resolve().parents[4]
    cloud_compose = (repo_root / "compose.cloud.yml").read_text(encoding="utf-8")
    preview_compose = (repo_root / "compose.cloud-preview.yml").read_text(encoding="utf-8")

    assert "OTAKUNEKO_DEBUG_CAPTURE" not in cloud_compose
    assert 'OTAKUNEKO_DEBUG_CAPTURE: "${OTAKUNEKO_PREVIEW_DEBUG_CAPTURE:-false}"' in preview_compose


def test_trial_profiles_accept_external_upstream_key_injection():
    from otakuneko_services.trial import load_trial_profiles

    raw = {
        "deepseek_chat": {
            "display_name": "Trial",
            "model_name": "deepseek-chat",
            "endpoint": "https://api.deepseek.com/chat/completions",
            "cache_hit_micro_per_1m": 1,
            "cache_miss_micro_per_1m": 2,
            "output_micro_per_1m": 3,
            "max_output_tokens": 100,
        }
    }
    profiles = load_trial_profiles(raw, default_upstream_api_key="sk-external-only")
    assert profiles["deepseek_chat"].upstream_api_key == "sk-external-only"
    assert "sk-external-only" not in repr(profiles["deepseek_chat"])
    with pytest.raises(ValueError, match="upstream_api_key"):
        load_trial_profiles(raw)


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
    first = guard.acquire(tenant_id="tenant-1", owner_ref="alice")
    with pytest.raises(CloudConcurrencyExceeded) as denied:
        guard.acquire(tenant_id="tenant-1", owner_ref="alice")
    assert denied.value.reason == "per_user_limit"
    second = guard.acquire(tenant_id="tenant-1", owner_ref="bob")
    with pytest.raises(CloudConcurrencyExceeded) as global_denied:
        guard.acquire(tenant_id="tenant-1", owner_ref="carol")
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


def test_session_listing_and_summaries_check_owner_expiry_and_read_state_once():
    class _Transcript:
        def __init__(self) -> None:
            self.last_activity_calls: list[str] = []
            self.owner_calls: list[str] = []
            self.read_state_calls: list[str] = []

        def list_sessions(self, *, owner_ref: str, tenant_id: str):
            assert (owner_ref, tenant_id) == ("user-1", "tenant-1")
            return (
                TranscriptSessionSummary(
                    session_id="active", owner_ref=owner_ref, created_at="2026-01-20T00:00:00+00:00"
                ),
                TranscriptSessionSummary(
                    session_id="expired",
                    owner_ref=owner_ref,
                    created_at="2026-01-01T00:00:00+00:00",
                ),
            )

        def last_activity_at(self, session_id: str) -> str:
            self.last_activity_calls.append(session_id)
            return (
                "2026-01-20T00:00:00+00:00"
                if session_id == "active"
                else "2026-01-01T00:00:00+00:00"
            )

        def owner(self, session_id: str):
            self.owner_calls.append(session_id)
            return ("user-1", "tenant-1")

        def read_state(self, session_id: str, *, tenant_id: str, principal_id: str):
            assert (tenant_id, principal_id) == ("tenant-1", "user-1")
            self.read_state_calls.append(session_id)
            return SessionReadState(
                session_id=session_id,
                read_position=0,
                max_position=1,
                unread_count=1,
                unread_run_id="run-1",
            )

    transcript = _Transcript()
    service = object.__new__(SessionService)
    service._transcript = transcript
    service._conversation_retention_days = 14
    service._retention_clock = lambda: datetime(2026, 1, 24, tzinfo=UTC)
    service._run_projections = None
    identity = AuthenticatedIdentity(
        principal_id="user-1",
        principal_kind="user",
        tenant_id="tenant-1",
        roles=frozenset(),
        scopes=frozenset({"session:read"}),
        capability_allowlist=frozenset(),
        policy_version="test",
    )

    visible = asyncio.run(service.list_sessions(identity))
    assert [item.session_id for item in visible] == ["active"]
    assert transcript.last_activity_calls == ["active", "expired"]
    assert transcript.owner_calls == ["active"]

    transcript.last_activity_calls.clear()
    transcript.owner_calls.clear()
    summaries = asyncio.run(service.list_session_summaries(identity))
    assert [item.session_id for item in summaries] == ["active"]
    assert summaries[0].read_state.unread_run_id == "run-1"
    assert transcript.last_activity_calls == ["active", "expired"]
    assert transcript.owner_calls == ["active"]
    assert transcript.read_state_calls == ["active"]


@pytest.mark.parametrize("policy", ["legacy", "off_chat", "off", "low", "high", "max"])
def test_managed_trial_gateway_reserves_settles_usage_and_marks_missing_usage_pending(
    tmp_path: Path,
    policy: str,
):
    repositories = SqliteRepositorySet(SqliteDatabase(tmp_path / "business.sqlite3"))
    repositories.migrate()
    identity = IdentityService(repositories, local_setup_secret="local-owner-secret")
    owner = identity.initialize_local_owner("local-owner-secret", display_name="Owner")
    profile = _profile()
    if policy == "off_chat":
        profile = replace(profile, reasoning_policy="off")
    elif policy != "legacy":
        profile = replace(profile, reasoning_policy=policy, model_name="deepseek-flash")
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
            assert gateway.capabilities.reasoning.supported == (profile.reasoning_policy != "off")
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
    for body in seen_requests:
        assert body["model"] == profile.model_name
        if policy == "legacy":
            assert body["thinking"] == {"type": "enabled"}
            assert body["reasoning_effort"] == "high"
        elif policy == "off_chat":
            assert "thinking" not in body and "reasoning_effort" not in body
        elif policy == "off":
            assert body["thinking"] == {"type": "disabled"}
            assert "reasoning_effort" not in body
        else:
            assert body["thinking"] == {"type": "enabled"}
            assert body["reasoning_effort"] == policy
    assert all("sk-trial-server-only-canary" not in json.dumps(body) for body in seen_requests)
    assert all(body["max_tokens"] == 100 for body in seen_requests)
    serialized = json.dumps(result)
    assert "sk-trial-server-only-canary" not in serialized
    assert code not in serialized


def test_trial_reserve_counts_only_matching_replayed_reasoning():
    profile = replace(_profile(), model_name="deepseek-flash", reasoning_policy="max")
    request = _request()
    assistant = replace(request.messages[0], role=MessageRole.ASSISTANT, continuation_ref="prior")
    request = replace(request, messages=(assistant, *request.messages))

    async def scenario():
        async with httpx.AsyncClient() as client:
            gateway = ManagedTrialModelGateway(_BaseGateway(), trial=None, client=client)
            with use_trial_context(TrialCallContext(user_id="owner", profile=profile)):
                item = ProviderContinuation(
                    ref="prior",
                    provider_id=gateway.provider_id,
                    protocol=DEEPSEEK_THINKING_PROTOCOL,
                    payload={
                        "content": assistant.content,
                        "reasoning_content": "token " * 1024,
                        "tool_calls": [],
                    },
                )
                baseline = gateway._estimate_input_tokens(request)
                for mismatch in (
                    replace(item, ref="other", payload_digest=None),
                    replace(item, provider_id="other", payload_digest=None),
                ):
                    other = replace(request, continuations=(mismatch,))
                    assert gateway._estimate_input_tokens(other) == baseline
                replay = replace(request, continuations=(item,))
                assert gateway._estimate_input_tokens(replay) > baseline + 500

    asyncio.run(scenario())
