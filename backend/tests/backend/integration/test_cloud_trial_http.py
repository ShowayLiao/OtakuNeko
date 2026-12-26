from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path

from starlette.testclient import TestClient
from tests.backend.integration.test_http_media import _config

from otakuneko_backend.http_api import create_app
from otakuneko_services.library import LibraryService
from otakuneko_services.trial import mint_invite_token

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
    app = create_app(config=_trial_config(tmp_path))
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
        assert payload["available_micro"] == 5_000_000
        serialized = json.dumps(payload)
        assert code not in serialized
        assert PROFILE["upstream_api_key"] not in serialized
        duplicate = client.post("/api/v2/trial/redeem", json={"code": code})
        assert duplicate.status_code == 409
        assert duplicate.json()["error"]["code"] == "invite_code_already_used"
        # Managed check validates the local binding without any upstream probe.
        checked = client.post(
            "/api/v2/agent/models/check",
            json={"schema_version": "1.0", "model": {"mode": "managed_trial"}},
        )
        assert checked.status_code == 200, checked.text
        assert checked.json()["status"] == "ok"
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
        assert capabilities.json()["reasoning"]["supported"] is False
        app.state.backend_services.trial.pause()
        paused = client.post(
            "/api/v2/agent/models/check",
            json={"schema_version": "1.0", "model": {"mode": "managed_trial"}},
        )
        assert paused.status_code == 503
        assert paused.json()["error"]["code"] == "trial_service_paused"
        report_payload = json.dumps(app.state.backend_services.trial.report())
        assert INVITE_SECRET not in report_payload
        assert PROFILE["upstream_api_key"] not in report_payload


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
