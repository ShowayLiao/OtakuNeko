from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path

import httpx
from starlette.testclient import TestClient
from tests.backend.integration.test_http_media import _config

from otakuneko_backend.http_api import create_app
from otakuneko_backend.trial_model import (
    TRIAL_MODEL_MAX_CONTEXT_TOKENS,
    probe_managed_trial,
    trial_profile_feature_profile,
)
from otakuneko_services.library import LibraryService
from otakuneko_services.trial import TrialProfile, mint_invite_token

ORIGIN = "https://app.example.com"
PROXY_SECRET = "synthetic-cloud-proxy-secret-with-at-least-32-bytes"
INVITE_SECRET = "0123456789abcdef0123456789abcdef"
PROFILE = {
    "profile_id": "deepseek_chat",
    "display_name": "Trial DeepSeek",
    "model_name": "deepseek-chat",
    "endpoint": "https://api.deepseek.com/chat/completions",
    "upstream_api_key": "sk-http-trial-server-key-canary",
    "cache_hit_micro_per_1m": 100000,
    "cache_miss_micro_per_1m": 200000,
    "output_micro_per_1m": 300000,
    "max_output_tokens": 4096,
}


def _trial_config(tmp_path: Path):
    return replace(
        _config(tmp_path / "business.sqlite3"),
        deployment_mode="server_multi_user",
        allow_remote_registration=True,
        public_origin=ORIGIN,
        reverse_proxy_secret=PROXY_SECRET,
        local_setup_secret=None,
        trial_enabled=True,
        trial_profiles_json=json.dumps({"deepseek_chat": PROFILE}),
        invite_token_secret=INVITE_SECRET,
    )


def _client(app) -> TestClient:
    async def proxy(scope, receive, send):
        # The browser sends Secure cookies over HTTPS, then Nginx uses HTTP.
        if scope["type"] == "http":
            scope = {**scope, "scheme": "http"}
        await app(scope, receive, send)

    return TestClient(
        proxy,
        base_url=ORIGIN,
        headers={"Origin": ORIGIN, "X-Otakuneko-Proxy-Secret": PROXY_SECRET},
    )


def test_managed_trial_http_redeem_check_capabilities_and_secret_redaction(tmp_path: Path) -> None:
    recorded_probe_requests: list[dict[str, object]] = []

    def probe_handler(request: httpx.Request) -> httpx.Response:
        recorded_probe_requests.append(
            {
                "method": request.method,
                "url": str(request.url),
                "authorization": request.headers.get("authorization"),
                "body": json.loads(request.content),
            }
        )
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"role": "assistant", "content": "pong"}}],
                "usage": {
                    "prompt_tokens": 10,
                    "completion_tokens": 2,
                    "prompt_cache_hit_tokens": 0,
                    "prompt_cache_miss_tokens": 10,
                },
            },
        )

    transport = httpx.MockTransport(probe_handler)

    async def offline_trial_probe(service, context) -> None:
        await probe_managed_trial(service, context, transport=transport)

    app = create_app(
        config=_trial_config(tmp_path),
        agent_trial_model_probe=offline_trial_probe,
    )
    app.state.backend_services.trial.set_budget(
        total_micro=50_000_000,
        daily_micro=10_000_000,
    )
    with _client(app) as client:
        legal = client.get("/api/v2/auth/legal").json()
        registered = client.post(
            "/api/v2/auth/register",
            json={
                "username": "trialuser",
                "password": "CorrectHorse1",
                "legal_accepted": True,
                "terms_version": legal["terms_version"],
                "privacy_version": legal["privacy_version"],
            },
        )
        assert registered.status_code == 201, registered.text
        status = client.get("/api/v2/trial/status")
        assert status.status_code == 200
        assert status.json()["service_enabled"] is True
        assert status.json()["bound"] is False
        assert status.json()["reasoning_policy"] is None
        # Unbound check fails before touching upstream.
        unbound_check = client.post(
            "/api/v2/agent/models/check",
            json={"schema_version": "1.0", "model": {"mode": "managed_trial"}},
        )
        assert unbound_check.status_code == 403
        assert unbound_check.json()["error"]["code"] == "trial_not_bound"
        assert recorded_probe_requests == []
        invalid = client.post("/api/v2/trial/redeem", json={"code": "otk1.tampered"})
        assert invalid.status_code == 400
        assert invalid.json()["error"]["code"] == "invalid_invite_code"
        code = mint_invite_token(
            INVITE_SECRET,
            cid="inv_http_0001",
            profile="deepseek_chat",
            budget_micro=5_000_000,
        )
        redeemed = client.post("/api/v2/trial/redeem", json={"code": code})
        assert redeemed.status_code == 200, redeemed.text
        payload = redeemed.json()
        assert payload["bound"] is True
        assert payload["profile"] == "deepseek_chat"
        assert payload["model_name"] == "deepseek-chat"
        assert payload["reasoning_policy"] == "high"
        assert payload["available_micro"] == 5_000_000
        serialized = json.dumps(payload)
        assert code not in serialized
        assert PROFILE["upstream_api_key"] not in serialized
        duplicate = client.post("/api/v2/trial/redeem", json={"code": code})
        assert duplicate.status_code == 409
        assert duplicate.json()["error"]["code"] == "invite_code_already_used"
        # Managed check resolves the bound profile and executes a real minimal metered probe (U3).
        checked = client.post(
            "/api/v2/agent/models/check",
            json={"schema_version": "1.0", "model": {"mode": "managed_trial"}},
        )
        assert checked.status_code == 200, checked.text
        assert checked.json() == {"schema_version": "1.0", "status": "ok"}
        assert PROFILE["upstream_api_key"] not in checked.text
        assert len(recorded_probe_requests) == 1
        assert recorded_probe_requests[0] == {
            "method": "POST",
            "url": PROFILE["endpoint"],
            "authorization": f"Bearer {PROFILE['upstream_api_key']}",
            "body": {
                "model": "deepseek-chat",
                "messages": [{"role": "user", "content": "ping"}],
                "max_tokens": 8,
                "stream": False,
                "thinking": {"type": "enabled"},
                "reasoning_effort": "high",
            },
        }
        after_probe = client.get("/api/v2/trial/status").json()
        assert after_probe["bound"] is True
        assert after_probe["reasoning_policy"] == "high"
        assert after_probe["spent_micro"] > 0
        assert after_probe["reserved_micro"] == 0
        assert after_probe["available_micro"] == 5_000_000 - after_probe["spent_micro"]
        mixed = client.post(
            "/api/v2/agent/models/check",
            headers={"X-Model-Credential": "synthetic-byok-canary"},
            json={"schema_version": "1.0", "model": {"mode": "managed_trial"}},
        )
        assert mixed.status_code == 400
        byok_missing = client.post(
            "/api/v2/agent/models/check",
            json={
                "schema_version": "1.0",
                "model": {"name": "deepseek-chat", "endpoint": "https://api.deepseek.com/v1"},
            },
        )
        assert byok_missing.status_code == 401
        capabilities = client.post(
            "/api/v2/agent/models/capabilities",
            json={"schema_version": "1.0", "model": {"mode": "managed_trial"}},
        )
        assert capabilities.status_code == 200, capabilities.text
        assert capabilities.json()["reasoning"]["supported"] is True
        assert "high" in capabilities.json()["reasoning"]["selections"]
        app.state.backend_services.trial.pause()
        paused = client.post(
            "/api/v2/agent/models/check",
            json={"schema_version": "1.0", "model": {"mode": "managed_trial"}},
        )
        assert paused.status_code == 503
        assert paused.json()["error"]["code"] == "trial_service_paused"
        assert len(recorded_probe_requests) == 1
        report_payload = json.dumps(app.state.backend_services.trial.report())
        assert INVITE_SECRET not in report_payload
        assert PROFILE["upstream_api_key"] not in report_payload


def test_trial_capabilities_have_a_separate_bounded_rate_limit(tmp_path: Path) -> None:
    probes = []

    async def offline_trial_probe(service, context) -> None:
        probes.append(context.profile.profile_id)

    app = create_app(
        config=replace(_trial_config(tmp_path), rate_limits_enabled=True),
        agent_trial_model_probe=offline_trial_probe,
    )
    app.state.backend_services.trial.set_budget(total_micro=50_000_000, daily_micro=10_000_000)
    with _client(app) as client:
        legal = client.get("/api/v2/auth/legal").json()
        registration = client.post(
            "/api/v2/auth/register",
            json={
                "username": "rateuser",
                "password": "CorrectHorse1",
                "legal_accepted": True,
                "terms_version": legal["terms_version"],
                "privacy_version": legal["privacy_version"],
            },
        )
        assert registration.status_code == 201
        code = mint_invite_token(
            INVITE_SECRET, cid="inv_http_rate_0001", profile="deepseek_chat", budget_micro=5_000_000
        )
        assert client.post("/api/v2/trial/redeem", json={"code": code}).status_code == 200
        payload = {"schema_version": "1.0", "model": {"mode": "managed_trial"}}
        for action in ("capabilities", "check"):
            url = f"/api/v2/agent/models/{action}"
            for _ in range(6):
                assert client.post(url, json=payload).status_code == 200
            blocked = client.post(url, json=payload)
            assert blocked.status_code == 429
            assert blocked.json()["error"]["code"] == "rate_limited"
            assert 0 < int(blocked.headers["Retry-After"]) <= 60
        assert probes == ["deepseek_chat"] * 6


def test_managed_trial_probe_failure_preserves_binding_and_supports_retest(tmp_path: Path) -> None:
    outcomes: list[httpx.Response | Exception] = [
        httpx.Response(503, json={"error": {"message": "upstream-canary-503"}}),
        httpx.ReadTimeout("synthetic-timeout-canary"),
        httpx.Response(
            200,
            json={
                "choices": [{"message": {"role": "assistant", "content": "ok"}}],
                "usage": {"prompt_tokens": 8, "completion_tokens": 1},
            },
        ),
    ]
    calls = 0

    def probe_handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        outcome = outcomes[calls]
        calls += 1
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    transport = httpx.MockTransport(probe_handler)

    async def offline_trial_probe(service, context) -> None:
        await probe_managed_trial(service, context, transport=transport)

    app = create_app(
        config=_trial_config(tmp_path),
        agent_trial_model_probe=offline_trial_probe,
    )
    app.state.backend_services.trial.set_budget(
        total_micro=50_000_000,
        daily_micro=10_000_000,
    )
    with _client(app) as client:
        legal = client.get("/api/v2/auth/legal").json()
        assert (
            client.post(
                "/api/v2/auth/register",
                json={
                    "username": "retestuser",
                    "password": "CorrectHorse1",
                    "legal_accepted": True,
                    "terms_version": legal["terms_version"],
                    "privacy_version": legal["privacy_version"],
                },
            ).status_code
            == 201
        )
        code = mint_invite_token(
            INVITE_SECRET,
            cid="inv_http_retest_0001",
            profile="deepseek_chat",
            budget_micro=5_000_000,
        )
        assert client.post("/api/v2/trial/redeem", json={"code": code}).status_code == 200

        # 1st attempt: upstream 503 -> safe error, binding stays intact, reservation released.
        failed_503 = client.post(
            "/api/v2/agent/models/check",
            json={"schema_version": "1.0", "model": {"mode": "managed_trial"}},
        )
        assert failed_503.status_code == 503
        assert failed_503.json()["error"]["code"] == "provider_unavailable"
        assert "upstream-canary-503" not in failed_503.text
        assert PROFILE["upstream_api_key"] not in failed_503.text
        status_after_503 = client.get("/api/v2/trial/status").json()
        assert status_after_503["bound"] is True
        assert status_after_503["spent_micro"] == 0
        assert status_after_503["reserved_micro"] == 0

        # 2nd attempt: timeout -> safe 502, binding stays intact, reservation marked pending.
        failed_timeout = client.post(
            "/api/v2/agent/models/check",
            json={"schema_version": "1.0", "model": {"mode": "managed_trial"}},
        )
        assert failed_timeout.status_code == 502
        assert failed_timeout.json()["error"]["code"] == "provider_network_failed"
        status_after_timeout = client.get("/api/v2/trial/status").json()
        assert status_after_timeout["bound"] is True
        assert status_after_timeout["reserved_micro"] > 0

        # 3rd attempt: retest succeeds without re-redeeming and settles usage.
        retest_ok = client.post(
            "/api/v2/agent/models/check",
            json={"schema_version": "1.0", "model": {"mode": "managed_trial"}},
        )
        assert retest_ok.status_code == 200
        assert retest_ok.json() == {"schema_version": "1.0", "status": "ok"}
        status_after_ok = client.get("/api/v2/trial/status").json()
        assert status_after_ok["bound"] is True
        assert status_after_ok["spent_micro"] > 0
        assert calls == 3


def test_managed_trial_probe_fails_closed_when_global_budget_is_zero(tmp_path: Path) -> None:
    calls = 0

    def probe_handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    transport = httpx.MockTransport(probe_handler)

    async def offline_trial_probe(service, context) -> None:
        await probe_managed_trial(service, context, transport=transport)

    app = create_app(
        config=_trial_config(tmp_path),
        agent_trial_model_probe=offline_trial_probe,
    )
    with _client(app) as client:
        legal = client.get("/api/v2/auth/legal").json()
        assert (
            client.post(
                "/api/v2/auth/register",
                json={
                    "username": "nobudgetuser",
                    "password": "CorrectHorse1",
                    "legal_accepted": True,
                    "terms_version": legal["terms_version"],
                    "privacy_version": legal["privacy_version"],
                },
            ).status_code
            == 201
        )
        code = mint_invite_token(
            INVITE_SECRET,
            cid="inv_http_nobudget_0001",
            profile="deepseek_chat",
            budget_micro=5_000_000,
        )
        assert client.post("/api/v2/trial/redeem", json={"code": code}).status_code == 200

        blocked = client.post(
            "/api/v2/agent/models/check",
            json={"schema_version": "1.0", "model": {"mode": "managed_trial"}},
        )
        assert blocked.status_code == 402
        assert blocked.json()["error"]["code"] == "trial_global_budget_exhausted"
        assert calls == 0


def test_account_deletion_erases_owned_data_and_keeps_redeemed_code_spent(tmp_path: Path) -> None:
    app = create_app(config=_trial_config(tmp_path))
    with _client(app) as client:
        legal = client.get("/api/v2/auth/legal").json()
        registered = client.post(
            "/api/v2/auth/register",
            json={
                "username": "deleteme",
                "password": "CorrectHorse1",
                "legal_accepted": True,
                "terms_version": legal["terms_version"],
                "privacy_version": legal["privacy_version"],
            },
        )
        assert registered.status_code == 201, registered.text
        user = registered.json()["user"]
        code = mint_invite_token(
            INVITE_SECRET,
            cid="inv_delete_0001",
            profile="deepseek_chat",
            budget_micro=5_000_000,
        )
        assert client.post("/api/v2/trial/redeem", json={"code": code}).status_code == 200
        repositories = app.state.backend_services.repositories
        with repositories.transaction() as tx:
            row = tx.get_user_by_id(user["user_id"])
            assert row is not None
        context = app.state.backend_services.identity.context_from_session(
            client.cookies.get("otakuneko_session")
        )
        library = LibraryService(repositories)

        async def add_private_work() -> None:
            media = await library.create_local_media(
                context,
                title="Private owned record",
                media_type="book",
                entity_kind="work",
                request_key="delete-media",
            )
            await library.add_item(context, media.media_id, request_key="delete-library")

        asyncio.run(add_private_work())
        wrong = client.request(
            "DELETE",
            "/api/v2/account",
            json={"current_password": "WrongPassword1"},
        )
        assert wrong.status_code == 401
        assert wrong.json()["error"]["code"] == "invalid_credentials"
        deleted = client.request(
            "DELETE",
            "/api/v2/account",
            json={"current_password": "CorrectHorse1"},
        )
        assert deleted.status_code == 204, deleted.text
        assert client.get("/api/v2/me").status_code == 401
        with repositories.transaction() as tx:
            assert tx.get_user_by_id(user["user_id"]) is None
            counts = {
                table: tx.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]
                for table in ("library_items", "progress_records", "user_settings")
            }
            assert all(int(value) == 0 for value in counts.values())
            redemption = tx.execute(
                "SELECT user_id FROM trial_redemptions WHERE code_id=?", ("inv_delete_0001",)
            ).fetchone()
            assert redemption is not None and redemption["user_id"] is None
        second = client.post(
            "/api/v2/auth/register",
            json={
                "username": "seconduser",
                "password": "CorrectHorse1",
                "legal_accepted": True,
                "terms_version": legal["terms_version"],
                "privacy_version": legal["privacy_version"],
            },
        )
        assert second.status_code == 201, second.text
        reused = client.post("/api/v2/trial/redeem", json={"code": code})
        assert reused.status_code == 409
        assert reused.json()["error"]["code"] == "invite_code_already_used"


def test_managed_trial_http_short_code_redeem_and_user_limit_error_code(tmp_path: Path) -> None:
    app = create_app(config=_trial_config(tmp_path))
    with _client(app) as client:
        issued = app.state.backend_services.trial.issue_short_codes(
            channel="beta",
            count=2,
            profile="deepseek_chat",
            budget_micro=2_000_000,
        )
        first_code = issued["codes"][0]["code"]
        second_code = issued["codes"][1]["code"]
        assert first_code.startswith("NEKO-")

        legal = client.get("/api/v2/auth/legal").json()
        registered = client.post(
            "/api/v2/auth/register",
            json={
                "username": "shortuser",
                "password": "CorrectHorse1",
                "legal_accepted": True,
                "terms_version": legal["terms_version"],
                "privacy_version": legal["privacy_version"],
            },
        )
        assert registered.status_code == 201, registered.text

        # Case-insensitive and whitespace-tolerant redemption.
        redeemed = client.post("/api/v2/trial/redeem", json={"code": f"  {first_code.lower()}  "})
        assert redeemed.status_code == 200, redeemed.text
        payload = redeemed.json()
        assert payload["bound"] is True
        assert payload["available_micro"] == 2_000_000
        assert first_code not in json.dumps(payload)

        # Second code for the same user hits invite_code_limit_reached (HTTP 409).
        second_attempt = client.post("/api/v2/trial/redeem", json={"code": second_code})
        assert second_attempt.status_code == 409
        assert second_attempt.json()["error"]["code"] == "invite_code_limit_reached"

        # Another account cannot reuse the already redeemed short code.
        other = client.post(
            "/api/v2/auth/register",
            json={
                "username": "shortuser2",
                "password": "CorrectHorse1",
                "legal_accepted": True,
                "terms_version": legal["terms_version"],
                "privacy_version": legal["privacy_version"],
            },
        )
        assert other.status_code == 201, other.text
        reused = client.post("/api/v2/trial/redeem", json={"code": first_code})
        assert reused.status_code == 409
        assert reused.json()["error"]["code"] == "invite_code_already_used"


def test_trial_profile_feature_profile_uses_default_256k_context_window() -> None:
    assert TRIAL_MODEL_MAX_CONTEXT_TOKENS == 262_144
    profile = TrialProfile(
        profile_id=str(PROFILE["profile_id"]),
        display_name=str(PROFILE["display_name"]),
        model_name=str(PROFILE["model_name"]),
        endpoint=str(PROFILE["endpoint"]),
        upstream_api_key=str(PROFILE["upstream_api_key"]),
        cache_hit_micro_per_1m=int(PROFILE["cache_hit_micro_per_1m"]),
        cache_miss_micro_per_1m=int(PROFILE["cache_miss_micro_per_1m"]),
        output_micro_per_1m=int(PROFILE["output_micro_per_1m"]),
        max_output_tokens=int(PROFILE["max_output_tokens"]),
    )
    features = trial_profile_feature_profile(profile)
    assert features.max_context_tokens == 262_144
    assert features.capabilities.max_context_tokens == 262_144


def test_managed_trial_http_explicit_off_policy_reports_off_and_disables_reasoning(
    tmp_path: Path,
) -> None:
    recorded_probe_requests: list[dict[str, object]] = []
    off_profile = {**PROFILE, "reasoning_policy": "off"}

    def probe_handler(request: httpx.Request) -> httpx.Response:
        recorded_probe_requests.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"role": "assistant", "content": "ok"}}],
                "usage": {"prompt_tokens": 8, "completion_tokens": 1},
            },
        )

    transport = httpx.MockTransport(probe_handler)

    async def offline_trial_probe(service, context) -> None:
        await probe_managed_trial(service, context, transport=transport)

    config = replace(
        _trial_config(tmp_path),
        trial_profiles_json=json.dumps({"deepseek_chat": off_profile}),
    )
    app = create_app(config=config, agent_trial_model_probe=offline_trial_probe)
    app.state.backend_services.trial.set_budget(
        total_micro=50_000_000,
        daily_micro=10_000_000,
    )
    with _client(app) as client:
        legal = client.get("/api/v2/auth/legal").json()
        assert (
            client.post(
                "/api/v2/auth/register",
                json={
                    "username": "offpolicyuser",
                    "password": "CorrectHorse1",
                    "legal_accepted": True,
                    "terms_version": legal["terms_version"],
                    "privacy_version": legal["privacy_version"],
                },
            ).status_code
            == 201
        )
        code = mint_invite_token(
            INVITE_SECRET,
            cid="inv_http_off_0001",
            profile="deepseek_chat",
            budget_micro=5_000_000,
        )
        redeemed = client.post("/api/v2/trial/redeem", json={"code": code})
        assert redeemed.status_code == 200, redeemed.text
        assert redeemed.json()["reasoning_policy"] == "off"

        status = client.get("/api/v2/trial/status")
        assert status.status_code == 200
        assert status.json()["reasoning_policy"] == "off"

        checked = client.post(
            "/api/v2/agent/models/check",
            json={"schema_version": "1.0", "model": {"mode": "managed_trial"}},
        )
        assert checked.status_code == 200, checked.text
        assert len(recorded_probe_requests) == 1
        assert "reasoning_effort" not in recorded_probe_requests[0]
        assert "thinking" not in recorded_probe_requests[0]

        capabilities = client.post(
            "/api/v2/agent/models/capabilities",
            json={"schema_version": "1.0", "model": {"mode": "managed_trial"}},
        )
        assert capabilities.status_code == 200, capabilities.text
        assert capabilities.json()["reasoning"]["supported"] is False
