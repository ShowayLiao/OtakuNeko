from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from starlette.testclient import TestClient
from tests.backend.integration.test_http_media import _config

from otakuneko_backend.composition import build_services
from otakuneko_backend.http_api import create_app

_ORIGIN = "https://app.example.com"
_PROXY_SECRET = "synthetic-cloud-proxy-secret-with-at-least-32-bytes"


def _cloud_config(tmp_path: Path):
    return replace(
        _config(tmp_path / "business.sqlite3"),
        deployment_mode="server_multi_user",
        allow_remote_registration=True,
        public_origin=_ORIGIN,
        reverse_proxy_secret=_PROXY_SECRET,
        local_setup_secret=None,
    )


def _proxy_client(app: TestClient | object, *, secret: str | None = _PROXY_SECRET) -> TestClient:
    headers = {"Origin": _ORIGIN}
    if secret is not None:
        headers["X-Otakuneko-Proxy-Secret"] = secret
    return TestClient(app, base_url="http://app.example.com", headers=headers)


def test_cloud_public_readiness_only_reports_status(tmp_path: Path):
    config = _cloud_config(tmp_path)
    # Keep the transaction offline while simulating the PostgreSQL deployment.
    app = create_app(
        config=replace(config, database_backend="postgresql"),
        services=build_services(config),
    )
    with _proxy_client(app) as client:
        response = client.get("/readyz")
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}
        assert response.headers["cache-control"] == "no-store"


def _legal(client: TestClient) -> dict[str, object]:
    response = client.get("/api/v2/auth/legal")
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def _legal_payload(client: TestClient) -> dict[str, object]:
    legal = _legal(client)
    return {
        "legal_accepted": True,
        "terms_version": legal["terms_version"],
        "privacy_version": legal["privacy_version"],
    }


def _register(
    client: TestClient, username: str, password: str = "CorrectHorse1"
) -> tuple[str, str]:
    response = client.post(
        "/api/v2/auth/register",
        json={
            "username": username,
            "password": password,
            "display_name": "Cloud User",
            **_legal_payload(client),
        },
    )
    assert response.status_code == 201, response.text
    token = response.cookies.get("otakuneko_session")
    assert token
    return token, response.json()["recovery_code"]


def test_local_mode_bootstrap_and_cloud_routes_remain_unavailable(tmp_path: Path) -> None:
    app = create_app(config=_config(tmp_path / "business.sqlite3"))
    with TestClient(
        app,
        client=("127.0.0.1", 43120),
        base_url="http://127.0.0.1",
        headers={"Origin": "http://127.0.0.1"},
    ) as client:
        bootstrap = client.get("/api/v2/auth/bootstrap")
        assert bootstrap.status_code == 200
        assert bootstrap.headers["cache-control"] == "no-store"
        assert bootstrap.json() == {"mode": "local_single_user", "owner_initialized": False}
        for method, path in (
            ("post", "/api/v2/auth/register"),
            ("post", "/api/v2/auth/login"),
            ("post", "/api/v2/auth/password/change"),
            ("post", "/api/v2/auth/password/recover"),
            ("delete", "/api/v2/auth/sessions"),
        ):
            response = (
                client.delete(path)
                if method == "delete"
                else getattr(client, method)(path, json={})
            )
            assert response.status_code == 404
        setup = client.post(
            "/api/v2/auth/setup",
            headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
            json={"display_name": "Local Owner"},
        )
        assert setup.status_code == 201
        assert client.get("/api/v2/auth/bootstrap").json()["owner_initialized"] is True
        local_legal = client.get("/api/v2/auth/legal")
        assert local_legal.status_code == 200
        assert local_legal.headers["cache-control"] == "no-store"
        assert local_legal.json()["mode"] == "local_single_user"
        assert local_legal.json()["required"] is False
        assert local_legal.json()["terms_version"] is None
        assert local_legal.json()["privacy_version"] is None


def test_cloud_reverse_proxy_boundary_rejects_untrusted_or_cross_origin(tmp_path: Path) -> None:
    app = create_app(config=_cloud_config(tmp_path))
    with _proxy_client(app, secret=None) as client:
        register = client.post(
            "/api/v2/auth/register",
            json={"username": "alice", "password": "CorrectHorse1"},
        )
        assert register.status_code == 403
        assert register.json()["error"]["code"] == "secure_transport_required"
        for path in ("/api/v2/auth/setup", "/api/v2/auth/sessions/local"):
            assert client.post(path, json={"display_name": "Intruder"}).status_code == 404
        bootstrap = client.get("/api/v2/auth/bootstrap")
        assert bootstrap.json()["mode"] == "server_multi_user"
        assert bootstrap.json()["registration_open"] is True
        assert bootstrap.headers["cache-control"] == "no-store"
    with _proxy_client(app, secret="wrong-secret-value-that-is-long-enough-000") as client:
        wrong_secret = client.post(
            "/api/v2/auth/register",
            json={"username": "alice", "password": "CorrectHorse1"},
        )
        assert wrong_secret.status_code == 403
    with _proxy_client(app) as client:
        cross_site = client.post(
            "/api/v2/auth/register",
            headers={"Origin": "https://evil.example"},
            json={"username": "alice", "password": "CorrectHorse1"},
        )
        assert cross_site.status_code == 403
        assert cross_site.json()["error"]["code"] == "csrf_rejected"
        token, _ = _register(client, "alice")
        client.cookies.clear()
        # A browser cannot inject the proxy secret; a forged client-IP header
        # without it must never authenticate or override address provenance.
        direct = TestClient(
            app,
            base_url="http://app.example.com",
            headers={"Origin": _ORIGIN},
        )
        forged = direct.get(
            "/api/v2/me",
            headers={
                "Cookie": f"otakuneko_session={token}",
                "X-Otakuneko-Client-Ip": "203.0.113.9",
            },
        )
        assert forged.status_code == 403
        direct.close()


def test_cloud_password_lifecycle_cookies_sessions_change_and_recovery(tmp_path: Path) -> None:
    app = create_app(config=_cloud_config(tmp_path))
    with _proxy_client(app) as client:
        assert client.get("/api/v2/auth/bootstrap").status_code == 200
        token_one, recovery = _register(client, "Alice")
        legal_fields = _legal_payload(client)
        set_cookie = client.post(
            "/api/v2/auth/register",
            json={"username": "Alice", "password": "CorrectHorse1", **legal_fields},
        )
        assert set_cookie.status_code == 409
        assert set_cookie.json()["error"]["code"] == "username_already_taken"
        # Re-register response is duplicate, inspect a fresh login cookie instead.
        login = client.post(
            "/api/v2/auth/login",
            json={"username": "alice", "password": "CorrectHorse1", **legal_fields},
        )
        assert login.status_code == 200
        cookie = login.headers["set-cookie"].lower()
        for attribute in ("httponly", "secure", "samesite=lax", "path=/", "max-age=604800"):
            assert attribute in cookie
        token_two = login.cookies.get("otakuneko_session")
        assert token_two and token_two != token_one
        client.cookies.clear()
        bad_login = client.post(
            "/api/v2/auth/login",
            json={"username": "alice", "password": "WrongPassword1", **legal_fields},
        )
        assert bad_login.status_code == 401
        assert bad_login.json()["error"]["code"] == "invalid_credentials"
        assert (
            client.get(
                "/api/v2/me", headers={"Cookie": f"otakuneko_session={token_one}"}
            ).status_code
            == 200
        )
        changed = client.post(
            "/api/v2/auth/password/change",
            headers={"Cookie": f"otakuneko_session={token_one}"},
            json={"current_password": "CorrectHorse1", "new_password": "NewCorrectHorse2"},
        )
        assert changed.status_code == 204
        assert (
            client.get(
                "/api/v2/me", headers={"Cookie": f"otakuneko_session={token_one}"}
            ).status_code
            == 200
        )
        assert (
            client.get(
                "/api/v2/me", headers={"Cookie": f"otakuneko_session={token_two}"}
            ).status_code
            == 401
        )
        assert (
            client.post(
                "/api/v2/auth/login",
                json={"username": "alice", "password": "CorrectHorse1", **legal_fields},
            ).status_code
            == 401
        )
        recovered = client.post(
            "/api/v2/auth/password/recover",
            json={
                "username": "alice",
                "recovery_code": recovery,
                "new_password": "RecoveredHorse3",
            },
        )
        assert recovered.status_code == 200
        assert recovered.json()["recovery_code"] != recovery
        assert (
            client.get(
                "/api/v2/me", headers={"Cookie": f"otakuneko_session={token_one}"}
            ).status_code
            == 401
        )
        assert (
            client.post(
                "/api/v2/auth/password/recover",
                json={
                    "username": "alice",
                    "recovery_code": recovery,
                    "new_password": "AnotherHorse4",
                },
            ).status_code
            == 401
        )
        third = client.post(
            "/api/v2/auth/login",
            json={"username": "alice", "password": "RecoveredHorse3", **legal_fields},
        )
        assert third.status_code == 200
        token_three = third.cookies.get("otakuneko_session")
        fourth = client.post(
            "/api/v2/auth/login",
            json={"username": "alice", "password": "RecoveredHorse3", **legal_fields},
        )
        token_four = fourth.cookies.get("otakuneko_session")
        assert token_four and token_four != token_three
        logout = client.delete(
            "/api/v2/auth/sessions",
            headers={"Cookie": f"otakuneko_session={token_three}"},
        )
        assert logout.status_code == 204
        assert (
            client.get(
                "/api/v2/me", headers={"Cookie": f"otakuneko_session={token_three}"}
            ).status_code
            == 401
        )
        assert (
            client.get(
                "/api/v2/me", headers={"Cookie": f"otakuneko_session={token_four}"}
            ).status_code
            == 401
        )


def test_cloud_single_device_logout_and_disabled_user_immediate_rejection(tmp_path: Path) -> None:
    app = create_app(config=_cloud_config(tmp_path))
    with _proxy_client(app) as client:
        token_one, _ = _register(client, "bob")
        login = client.post(
            "/api/v2/auth/login",
            json={"username": "bob", "password": "CorrectHorse1", **_legal_payload(client)},
        )
        token_two = login.cookies.get("otakuneko_session")
        client.cookies.clear()
        logged_out = client.delete(
            "/api/v2/auth/session",
            headers={"Cookie": f"otakuneko_session={token_one}"},
        )
        assert logged_out.status_code == 204
        assert (
            client.get(
                "/api/v2/me", headers={"Cookie": f"otakuneko_session={token_one}"}
            ).status_code
            == 401
        )
        assert (
            client.get(
                "/api/v2/me", headers={"Cookie": f"otakuneko_session={token_two}"}
            ).status_code
            == 200
        )
        repositories = app.state.backend_services.repositories
        with repositories.transaction() as tx:
            row = tx.get_auth_session_by_digest(
                __import__("hashlib").sha256(token_two.encode()).hexdigest()
            )
            assert row is not None
            tx.disable_user(str(row["tenant_id"]), str(row["user_id"]), "2026-12-22T00:00:00+00:00")
        assert (
            client.get(
                "/api/v2/me", headers={"Cookie": f"otakuneko_session={token_two}"}
            ).status_code
            == 401
        )


def test_cloud_tmdb_personal_token_isolation(tmp_path: Path) -> None:
    from tests.backend.integration.test_http_tmdb import _Upstream

    config = replace(_cloud_config(tmp_path), tmdb_read_allowed=True)
    upstream = _Upstream()
    services = build_services(config, provider_http_client=upstream.client())
    app = create_app(config=config, services=services)
    path = "/api/v2/tmdb/credential"
    with _proxy_client(app) as client:
        session, _ = _register(client, "firstviewer")
        client.headers["Cookie"] = f"otakuneko_session={session}"
        assert client.put(path, json={"token": "synthetic-first"}).json() == {"configured": True}
        assert client.get("/api/v2/tmdb/search?query=Dune").status_code == 200
        assert upstream.requests[-1].headers["authorization"] == "Bearer synthetic-first"
        before = len(upstream.requests)
        client.cookies.clear()
        del client.headers["Cookie"]
        session, _ = _register(client, "secondviewer")
        client.headers["Cookie"] = f"otakuneko_session={session}"
        assert client.get(path).json() == {"configured": False}
        assert client.get("/api/v2/tmdb/search?query=Dune").status_code != 200
        assert len(upstream.requests) == before


def test_cloud_legal_metadata_validation_and_consent_persistence(tmp_path: Path) -> None:
    config = replace(
        _cloud_config(tmp_path),
        legal_terms_version="2026-12-25.t2",
        legal_privacy_version="2026-12-25.p2",
        legal_operator_name="Synthetic Operator",
        legal_contact_email="legal@example.test",
        conversation_retention_days=0,
    )
    app = create_app(config=config)
    with _proxy_client(app) as client:
        legal = _legal(client)
        assert legal == {
            "mode": "server_multi_user",
            "required": True,
            "terms_version": "2026-12-25.t2",
            "privacy_version": "2026-12-25.p2",
            "operator_name": "Synthetic Operator",
            "contact_email": "legal@example.test",
            "conversation_retention": {"status": "disabled", "days": 0},
        }
        bootstrap = client.get("/api/v2/auth/bootstrap").json()
        assert bootstrap["legal"] == {
            "required": True,
            "terms_version": "2026-12-25.t2",
            "privacy_version": "2026-12-25.p2",
        }

        # Missing/false/non-bool consent or missing versions fail with 400 and create nothing.
        for bad_fields in (
            {},
            {
                "legal_accepted": False,
                "terms_version": "2026-12-25.t2",
                "privacy_version": "2026-12-25.p2",
            },
            {
                "legal_accepted": "true",
                "terms_version": "2026-12-25.t2",
                "privacy_version": "2026-12-25.p2",
            },
            {"legal_accepted": True, "terms_version": "2026-12-25.t2"},
            {"legal_accepted": True, "privacy_version": "2026-12-25.p2"},
        ):
            reg = client.post(
                "/api/v2/auth/register",
                json={"username": "noconsent", "password": "CorrectHorse1", **bad_fields},
            )
            assert reg.status_code == 400, reg.text
            assert reg.json()["error"]["code"] == "legal_consent_required"
            assert client.cookies.get("otakuneko_session") is None

        # Outdated versions fail with 409 before creating user or session.
        for stale_fields in (
            {
                "legal_accepted": True,
                "terms_version": "2026-01-01.old",
                "privacy_version": "2026-12-25.p2",
            },
            {
                "legal_accepted": True,
                "terms_version": "2026-12-25.t2",
                "privacy_version": "2026-01-01.old",
            },
        ):
            stale_reg = client.post(
                "/api/v2/auth/register",
                json={"username": "staleuser", "password": "CorrectHorse1", **stale_fields},
            )
            assert stale_reg.status_code == 409, stale_reg.text
            assert stale_reg.json()["error"]["code"] == "legal_version_outdated"

        repositories = app.state.backend_services.repositories
        with repositories.transaction() as tx:
            assert tx.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"] == 0
            assert tx.execute("SELECT COUNT(*) AS n FROM legal_consents").fetchone()["n"] == 0

        # Valid registration persists consent row and establishes session immediately.
        valid_fields = {
            "legal_accepted": True,
            "terms_version": "2026-12-25.t2",
            "privacy_version": "2026-12-25.p2",
        }
        created = client.post(
            "/api/v2/auth/register",
            json={"username": "legalalice", "password": "CorrectHorse1", **valid_fields},
        )
        assert created.status_code == 201, created.text
        user_id = created.json()["user"]["user_id"]
        assert client.cookies.get("otakuneko_session")

        # Duplicate registration and wrong-password login must not add consent rows.
        dup = client.post(
            "/api/v2/auth/register",
            json={"username": "legalalice", "password": "CorrectHorse1", **valid_fields},
        )
        assert dup.status_code == 409
        wrong_pw = client.post(
            "/api/v2/auth/login",
            json={"username": "legalalice", "password": "WrongPassword1", **valid_fields},
        )
        assert wrong_pw.status_code == 401
        stale_login = client.post(
            "/api/v2/auth/login",
            json={
                "username": "legalalice",
                "password": "CorrectHorse1",
                "legal_accepted": True,
                "terms_version": "old",
                "privacy_version": "2026-12-25.p2",
            },
        )
        assert stale_login.status_code == 409
        assert stale_login.json()["error"]["code"] == "legal_version_outdated"
        with repositories.transaction() as tx:
            consents_after_reg = tx.list_legal_consents(user_id)
        assert len(consents_after_reg) == 1
        assert consents_after_reg[0]["scene"] == "register"
        assert consents_after_reg[0]["terms_version"] == "2026-12-25.t2"
        assert consents_after_reg[0]["privacy_version"] == "2026-12-25.p2"
        assert consents_after_reg[0]["accepted_at"]

        # Valid login adds a separate consent row with scene='login'.
        logged_in = client.post(
            "/api/v2/auth/login",
            json={"username": "legalalice", "password": "CorrectHorse1", **valid_fields},
        )
        assert logged_in.status_code == 200, logged_in.text
        with repositories.transaction() as tx:
            consents_after_login = tx.list_legal_consents(user_id)
        assert len(consents_after_login) == 2
        assert {row["scene"] for row in consents_after_login} == {"register", "login"}

        # Account deletion cascades legal consent rows.
        session_token = logged_in.cookies.get("otakuneko_session")
        assert session_token
        deleted = client.request(
            "DELETE",
            "/api/v2/account",
            headers={"Cookie": f"otakuneko_session={session_token}"},
            json={"current_password": "CorrectHorse1"},
        )
        assert deleted.status_code == 204
        with repositories.transaction() as tx:
            assert tx.list_legal_consents(user_id) == []


def test_cloud_legal_reports_enabled_retention_days(tmp_path: Path) -> None:
    config = replace(_cloud_config(tmp_path), conversation_retention_days=14)
    app = create_app(config=config)
    with _proxy_client(app) as client:
        legal = _legal(client)
        assert legal["conversation_retention"] == {"status": "enabled", "days": 14}
        assert legal["contact_email"] is None
