from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient
from tests.backend.integration.test_http_media import _config

from otakuneko_backend.http_api import create_app
from otakuneko_backend.web_retrieval_deployment import web_retrieval_owner

ORIGIN = "https://app.example.com"
PROXY_SECRET = "synthetic-cloud-proxy-secret-with-at-least-32-bytes"
CONFIG_PATH = "/api/v2/agent/web-retrieval/config"
KEY_A = "sk-synthetic-cloud-web-a-000000000001"
KEY_A_NEW = "sk-synthetic-cloud-web-a-000000000002"
KEY_B = "sk-synthetic-cloud-web-b-000000000001"


def _cloud_config(tmp_path: Path, **overrides: Any):
    values: dict[str, Any] = {
        "deployment_mode": "server_multi_user",
        "allow_remote_registration": True,
        "public_origin": ORIGIN,
        "reverse_proxy_secret": PROXY_SECRET,
        "local_setup_secret": None,
        "web_retrieval_allowed": True,
        "web_retrieval_principals": frozenset(),
    }
    values.update(overrides)
    return replace(_config(tmp_path / "business.sqlite3"), **values)


def _client(app: Any) -> TestClient:
    async def proxy(scope, receive, send):
        # Browser calls arrive through the trusted TLS-terminating proxy.
        if scope["type"] == "http":
            scope = {**scope, "scheme": "http"}
        await app(scope, receive, send)

    return TestClient(
        proxy,
        base_url=ORIGIN,
        headers={"Origin": ORIGIN, "X-Otakuneko-Proxy-Secret": PROXY_SECRET},
    )


def _register(client: TestClient, username: str) -> str:
    legal = client.get("/api/v2/auth/legal").json()
    response = client.post(
        "/api/v2/auth/register",
        json={
            "username": username,
            "password": "CorrectHorse1",
            "legal_accepted": True,
            "terms_version": legal["terms_version"],
            "privacy_version": legal["privacy_version"],
        },
    )
    assert response.status_code == 201, response.text
    return str(response.json()["user"]["user_id"])


def _patch(client: TestClient, payload: dict[str, Any]):
    return client.patch(CONFIG_PATH, json=payload)


def test_cloud_users_manage_only_their_own_encrypted_web_retrieval_config(tmp_path: Path) -> None:
    app = create_app(config=_cloud_config(tmp_path))
    with _client(app) as alice, _client(app) as bob:
        alice_id = _register(alice, "aliceweb")
        bob_id = _register(bob, "bobweb")
        assert alice_id != bob_id

        before = alice.get(CONFIG_PATH)
        assert before.status_code == 200, before.text
        deployment = before.json()["deployment"]
        assert deployment["owner_managed"] is True
        assert deployment["configured"] is False
        assert deployment["available"] is False
        assert deployment["unavailable_reason"] == "web_retrieval_unconfigured"

        saved = _patch(
            alice,
            {
                "expected_revision": 0,
                "action": "save",
                "api_key": KEY_A,
                "parameters": {"max_calls_per_run": 3},
            },
        )
        assert saved.status_code == 200, saved.text
        assert saved.json()["deployment"]["configured"] is True
        assert saved.json()["deployment"]["enabled"] is True
        assert saved.json()["deployment"]["available"] is True
        assert saved.json()["deployment"]["revision"] == 1

        # Bob starts unconfigured and cannot operate, observe, or guess Alice's revision.
        bob_view = bob.get(CONFIG_PATH)
        assert bob_view.status_code == 200
        assert bob_view.json()["deployment"]["configured"] is False
        assert bob_view.json()["deployment"]["revision"] is None
        bob_pause = _patch(bob, {"expected_revision": 1, "action": "pause"})
        assert bob_pause.status_code == 409
        assert bob_pause.json()["error"]["code"] == "revision_mismatch"
        assert bob_pause.json()["error"]["current_revision"] == 0
        bob_pause_unconfigured = _patch(bob, {"expected_revision": 0, "action": "pause"})
        assert bob_pause_unconfigured.status_code == 409
        assert bob_pause_unconfigured.json()["error"]["code"] == "web_retrieval_unconfigured"
        bob_remove = _patch(bob, {"expected_revision": 1, "action": "remove"})
        assert bob_remove.status_code == 409
        assert bob_remove.json()["error"]["code"] == "revision_mismatch"

        # Bob's own save is isolated and does not overwrite Alice's revision.
        bob_saved = _patch(bob, {"expected_revision": 0, "action": "save", "api_key": KEY_B})
        assert bob_saved.status_code == 200, bob_saved.text
        assert bob_saved.json()["deployment"]["revision"] == 1
        alice_after_bob = alice.get(CONFIG_PATH).json()["deployment"]
        assert alice_after_bob["revision"] == 1
        assert alice_after_bob["configured"] is True

        # Replacing the key rotates only Alice's credential and is visible immediately.
        replaced = _patch(
            alice,
            {"expected_revision": 1, "action": "replace_key", "api_key": KEY_A_NEW},
        )
        assert replaced.status_code == 200, replaced.text
        assert replaced.json()["deployment"]["revision"] == 2
        service = app.state.backend_services.web_retrieval_deployments
        assert service is not None
        # Tenant id is server-assigned; get it from a trusted session context.
        alice_context = app.state.backend_services.identity.context_from_session(
            alice.cookies.get("otakuneko_session")
        )
        alice_owner = web_retrieval_owner(
            tenant_id=alice_context.tenant_id,
            principal_id=alice_context.principal_id,
            principal_kind="user",
            authorization_subject_ref=alice_context.authorization_subject_ref,
            delegation_ref=alice_context.delegation_ref,
        )
        snapshot = service.state(alice_owner)
        assert snapshot is not None
        assert snapshot.revision == 2
        assert snapshot.credential_id is not None
        # The raw replacement key is available only at the trusted send boundary.
        assert service.resolve_api_key(snapshot) == KEY_A_NEW
        bob_context = app.state.backend_services.identity.context_from_session(
            bob.cookies.get("otakuneko_session")
        )
        bob_owner = web_retrieval_owner(
            tenant_id=bob_context.tenant_id,
            principal_id=bob_context.principal_id,
            principal_kind="user",
            authorization_subject_ref=None,
            delegation_ref=None,
        )
        bob_snapshot = service.state(bob_owner)
        assert bob_snapshot is not None and bob_snapshot.revision == 1
        assert service.resolve_api_key(bob_snapshot) == KEY_B

        # Paused accounts keep the encrypted credential but cannot run yet.
        paused = _patch(alice, {"expected_revision": 2, "action": "pause"})
        assert paused.status_code == 200, paused.text
        assert paused.json()["deployment"]["paused"] is True
        assert paused.json()["deployment"]["available"] is False
        blocked_save = _patch(
            alice,
            {"expected_revision": 3, "action": "save", "api_key": KEY_A_NEW},
        )
        assert blocked_save.status_code == 409
        assert blocked_save.json()["error"]["code"] == "web_retrieval_paused"

        resumed = _patch(alice, {"expected_revision": 3, "action": "resume"})
        assert resumed.status_code == 200, resumed.text
        assert resumed.json()["deployment"]["enabled"] is True
        removed = _patch(alice, {"expected_revision": 4, "action": "remove"})
        assert removed.status_code == 200, removed.text
        assert removed.json()["deployment"]["configured"] is False
        assert removed.json()["deployment"]["available"] is False
        assert removed.json()["deployment"]["revision"] == 5
        removed_snapshot = service.state(alice_owner)
        assert removed_snapshot is not None
        assert removed_snapshot.credential_id is None
        assert service.resolve_api_key(removed_snapshot) is None
        # Bob remains intact after Alice removes her own credential.
        assert bob.get(CONFIG_PATH).json()["deployment"]["configured"] is True

        for response in (before, saved, bob_view, bob_saved, replaced, paused, resumed, removed):
            serialized = response.text
            assert KEY_A not in serialized
            assert KEY_A_NEW not in serialized
            assert KEY_B not in serialized
            assert "sk-synthetic" not in serialized


def test_cloud_web_retrieval_respects_principal_allowlist(tmp_path: Path) -> None:
    app = create_app(
        config=_cloud_config(tmp_path, web_retrieval_principals=frozenset({"someone-else"}))
    )
    with _client(app) as client:
        _register(client, "deniedweb")
        view = client.get(CONFIG_PATH)
        assert view.status_code == 200
        deployment = view.json()["deployment"]
        assert deployment["feature_enabled"] is True
        assert deployment["unavailable_reason"] == "web_retrieval_not_authorized"
        assert deployment["available"] is False
        denied = _patch(client, {"expected_revision": 0, "action": "save", "api_key": KEY_A})
        assert denied.status_code == 403
        assert denied.json()["error"]["code"] == "web_retrieval_not_authorized"
        assert KEY_A not in denied.text


def _pg_cloud_config(tmp_path: Path):
    dsn = os.environ["OTAKUNEKO_TEST_POSTGRES_DSN"]
    return replace(
        _cloud_config(tmp_path),
        database_backend="postgresql",
        sqlite_path=None,
        postgres_dsn=dsn,
        harness_db_backend="postgresql",
        harness_postgres_dsn=dsn,
        agent_data_dir=tmp_path / "agent-data",
    )


@pytest.mark.skipif(
    not os.environ.get("OTAKUNEKO_TEST_POSTGRES_DSN"),
    reason="real PostgreSQL not configured",
)
def test_postgres_cloud_web_retrieval_credentials_are_owner_isolated(tmp_path: Path) -> None:
    app = create_app(config=_pg_cloud_config(tmp_path))
    token_a = "sk-synthetic-pg-web-account-a-000000001"
    token_b = "sk-synthetic-pg-web-account-b-000000001"
    with _client(app) as alice, _client(app) as bob:
        _register(alice, "alicepgweb")
        _register(bob, "bobpgweb")
        assert alice.get(CONFIG_PATH).json()["deployment"]["configured"] is False
        saved_a = _patch(alice, {"expected_revision": 0, "action": "save", "api_key": token_a})
        assert saved_a.status_code == 200, saved_a.text
        assert saved_a.json()["deployment"]["configured"] is True
        assert saved_a.json()["deployment"]["available"] is True
        assert bob.get(CONFIG_PATH).json()["deployment"]["configured"] is False
        denied_b = _patch(bob, {"expected_revision": 1, "action": "pause"})
        assert denied_b.status_code == 409
        saved_b = _patch(bob, {"expected_revision": 0, "action": "save", "api_key": token_b})
        assert saved_b.status_code == 200, saved_b.text
        assert saved_b.json()["deployment"]["revision"] == 1
        assert alice.get(CONFIG_PATH).json()["deployment"]["revision"] == 1
        rotated = _patch(
            alice,
            {"expected_revision": 1, "action": "replace_key", "api_key": token_a + "-rotated"},
        )
        assert rotated.status_code == 200, rotated.text
        assert rotated.json()["deployment"]["revision"] == 2
        assert bob.get(CONFIG_PATH).json()["deployment"]["revision"] == 1
        removed = _patch(alice, {"expected_revision": 2, "action": "remove"})
        assert removed.status_code == 200
        assert removed.json()["deployment"]["configured"] is False
        assert bob.get(CONFIG_PATH).json()["deployment"]["configured"] is True
        for response in (saved_a, saved_b, rotated, removed):
            assert token_a not in response.text and token_b not in response.text
