from __future__ import annotations

import logging
import os
from dataclasses import replace
from pathlib import Path

import pytest
from tests.backend.integration.test_cloud_trial_http import _client, _trial_config
from tests.backend.integration.test_http_tmdb import _Upstream

from otakuneko_backend.composition import build_services
from otakuneko_backend.http_api import create_app

CREDENTIAL_PATH = "/api/v2/tmdb/credential"
SEARCH_PATH = "/api/v2/tmdb/search"
DEPLOYMENT_TOKEN = "synthetic-cloud-deployment-token-must-be-ignored"
PERSONAL_A = "synthetic-personal-tmdb-token-account-a"
PERSONAL_A_NEW = "synthetic-personal-tmdb-token-account-a-rotated"
PERSONAL_B = "synthetic-personal-tmdb-token-account-b"


def _register(client, username: str) -> str:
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


def _save(client, token: str):
    saved = client.put(CREDENTIAL_PATH, json={"token": token})
    assert saved.status_code == 200, saved.text
    assert saved.json() == {"configured": True}
    assert token not in saved.text
    return saved


def _search(client):
    return client.get(SEARCH_PATH, params={"query": "Dune", "media_type": "all"})


def test_cloud_tmdb_is_personal_byok_only_and_ignores_deployment_token(
    tmp_path: Path, caplog: logging.LogRecord
) -> None:
    config = replace(
        _trial_config(tmp_path),
        tmdb_read_allowed=True,
        tmdb_read_access_token=DEPLOYMENT_TOKEN,
    )
    upstream = _Upstream()
    with caplog.at_level(logging.WARNING):
        services = build_services(config, provider_http_client=upstream.client())
    app = create_app(config=config, services=services)
    warnings = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert any(
        "OTAKUNEKO_TMDB_READ_ACCESS_TOKEN is ignored in server_multi_user" in m for m in warnings
    )
    assert all(DEPLOYMENT_TOKEN not in m for m in warnings)

    with _client(app) as alice, _client(app) as bob:
        alice_id = _register(alice, "alice_tmdb")
        bob_id = _register(bob, "bob_tmdb")
        assert alice_id != bob_id
        for client in (alice, bob):
            view = client.get(CREDENTIAL_PATH)
            assert view.status_code == 200
            assert view.json() == {"configured": False}

        # Deployment token is non-empty, yet neither account is configured and no
        # upstream request is made.
        for client in (alice, bob):
            denied = _search(client)
            assert denied.status_code == 503, denied.text
            assert denied.json()["error"]["code"] == "source_needs_configuration"
        assert upstream.requests == []

        _save(alice, PERSONAL_A)
        alice_first = _search(alice)
        assert alice_first.status_code == 200, alice_first.text
        assert alice_first.headers["cache-control"] == "no-store"
        assert PERSONAL_A not in alice_first.text
        assert upstream.requests[-1].headers["authorization"] == f"Bearer {PERSONAL_A}"
        assert all(DEPLOYMENT_TOKEN not in str(r.headers) for r in upstream.requests)

        # A's credential never enables B or leaks across accounts.
        bob_denied = _search(bob)
        assert bob_denied.status_code == 503
        assert bob_denied.json()["error"]["code"] == "source_needs_configuration"
        count_after_alice = len(upstream.requests)
        assert bob_denied is not None

        _save(bob, PERSONAL_B)
        bob_ok = _search(bob)
        assert bob_ok.status_code == 200, bob_ok.text
        assert upstream.requests[-1].headers["authorization"] == f"Bearer {PERSONAL_B}"
        alice_again = _search(alice)
        assert alice_again.status_code == 200
        assert upstream.requests[-1].headers["authorization"] == f"Bearer {PERSONAL_A}"
        assert len(upstream.requests) == count_after_alice + 2

        # Replace rotates only A's credential.
        _save(alice, PERSONAL_A_NEW)
        alice_rotated = _search(alice)
        assert alice_rotated.status_code == 200
        assert upstream.requests[-1].headers["authorization"] == f"Bearer {PERSONAL_A_NEW}"
        bob_check = _search(bob)
        assert bob_check.status_code == 200
        assert upstream.requests[-1].headers["authorization"] == f"Bearer {PERSONAL_B}"

        # Remove revokes A's own credential; B remains independent.
        removed = alice.delete(CREDENTIAL_PATH)
        assert removed.status_code == 200, removed.text
        assert removed.json() == {"configured": False}
        count_before_removed_search = len(upstream.requests)
        after_remove = _search(alice)
        assert after_remove.status_code == 503
        assert after_remove.json()["error"]["code"] == "source_needs_configuration"
        assert len(upstream.requests) == count_before_removed_search
        assert bob.get(CREDENTIAL_PATH).json() == {"configured": True}
        assert _search(bob).status_code == 200

        all_responses = " ".join(
            response.text
            for response in (
                alice_first,
                denied,
                bob_denied,
                bob_ok,
                alice_again,
                alice_rotated,
                bob_check,
                removed,
                after_remove,
            )
        )
        for secret in (DEPLOYMENT_TOKEN, PERSONAL_A, PERSONAL_A_NEW, PERSONAL_B):
            assert secret not in all_responses


def test_cloud_tmdb_does_not_store_local_owner_tmdb_api_record(tmp_path: Path) -> None:
    config = replace(_trial_config(tmp_path), tmdb_read_allowed=True, tmdb_read_access_token=None)
    upstream = _Upstream()
    services = build_services(config, provider_http_client=upstream.client())
    assert services.source_credentials is not None
    # Even if a legacy local-owner style record exists in the shared store, Cloud
    # personal resolution never reads it.
    services.source_credentials.save("tmdb.api", "synthetic-local-owner-orphan-token")
    app = create_app(config=config, services=services)
    with _client(app) as alice:
        _register(alice, "orphan_tmdb")
        denied = _search(alice)
        assert denied.status_code == 503
        assert denied.json()["error"]["code"] == "source_needs_configuration"
        assert alice.get(CREDENTIAL_PATH).json() == {"configured": False}
        assert upstream.requests == []


@pytest.mark.skipif(
    not os.environ.get("OTAKUNEKO_TEST_POSTGRES_DSN"),
    reason="real PostgreSQL not configured",
)
def test_postgres_cloud_tmdb_is_personal_byok_only(tmp_path: Path) -> None:
    dsn = os.environ["OTAKUNEKO_TEST_POSTGRES_DSN"]
    config = replace(
        _trial_config(tmp_path),
        tmdb_read_allowed=True,
        tmdb_read_access_token=DEPLOYMENT_TOKEN,
        database_backend="postgresql",
        sqlite_path=None,
        postgres_dsn=dsn,
        harness_db_backend="postgresql",
        harness_postgres_dsn=dsn,
        agent_data_dir=tmp_path / "agent-data",
    )
    upstream = _Upstream()
    services = build_services(config, provider_http_client=upstream.client())
    app = create_app(config=config, services=services)
    with _client(app) as alice, _client(app) as bob:
        _register(alice, "alice_pg_tmdb")
        _register(bob, "bob_pg_tmdb")
        for client in (alice, bob):
            denied = _search(client)
            assert denied.status_code == 503
            assert denied.json()["error"]["code"] == "source_needs_configuration"
        assert upstream.requests == []
        _save(alice, PERSONAL_A)
        ok_a = _search(alice)
        assert ok_a.status_code == 200, ok_a.text
        assert upstream.requests[-1].headers["authorization"] == f"Bearer {PERSONAL_A}"
        denied_b = _search(bob)
        assert denied_b.status_code == 503
        assert len(upstream.requests) == 1
        _save(bob, PERSONAL_B)
        ok_b = _search(bob)
        assert ok_b.status_code == 200
        assert upstream.requests[-1].headers["authorization"] == f"Bearer {PERSONAL_B}"
        assert alice.delete(CREDENTIAL_PATH).status_code == 200
        assert _search(alice).status_code == 503
        assert _search(bob).status_code == 200
        for response in (ok_a, ok_b, denied, denied_b):
            for secret in (DEPLOYMENT_TOKEN, PERSONAL_A, PERSONAL_B):
                assert secret not in response.text
