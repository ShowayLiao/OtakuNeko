from __future__ import annotations

from dataclasses import fields
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from urllib.parse import urlsplit

import pytest
from starlette.testclient import TestClient

from otakuneko_backend.config import BackendConfig
from otakuneko_backend.http_api import create_app
from otakuneko_services.media_merge import MergePreview

_SETUP_SECRET = "test-only-setup-secret"
_PROXY_SECRET = "test-only-frontend-proxy-secret-with-32-bytes"


def _config(database_path: Path) -> BackendConfig:
    return BackendConfig(
        database_backend="sqlite",
        sqlite_path=database_path,
        postgres_dsn=None,
        local_setup_secret=_SETUP_SECRET,
        trusted_issuers=frozenset(),
        allow_remote_registration=False,
        http_cursor_secret="test-only-http-cursor-secret-with-32-bytes",
    )


def _proxy_config(
    database_path: Path,
    public_origin: str = "http://localhost:3000",
    *,
    allow_local_auth: bool = True,
) -> BackendConfig:
    config = _config(database_path)
    values = {item.name: getattr(config, item.name) for item in fields(config)}
    values.update(
        http_host="0.0.0.0",
        public_origin=public_origin,
        frontend_proxy_secret=_PROXY_SECRET,
        allow_local_auth_via_proxy=allow_local_auth,
    )
    return cast(BackendConfig, SimpleNamespace(**values))


def _proxy_client(
    app,
    *,
    origin: str = "http://localhost:3000",
    include_proxy_secret: bool = True,
    proxy_secret: str = _PROXY_SECRET,
) -> TestClient:
    parsed = urlsplit(origin)
    headers = {"Origin": origin, "Host": parsed.netloc}
    if include_proxy_secret:
        headers["X-OtakuNeko-Frontend-Proxy-Secret"] = proxy_secret
    return TestClient(
        app,
        client=("172.24.0.2", 43120),
        base_url="http://backend:8000",
        headers=headers,
    )


def test_local_setup_and_session_work_through_trusted_compose_frontend(tmp_path: Path) -> None:
    app = create_app(config=_proxy_config(tmp_path / "business.sqlite3"))
    with _proxy_client(app) as client:
        setup = client.post(
            "/api/v2/auth/setup",
            headers={"X-Local-Setup-Secret": _SETUP_SECRET},
            json={"display_name": "Local Owner"},
        )
        assert setup.status_code == 201
        assert "secure" not in setup.headers["set-cookie"].lower()

        current_user = client.get("/api/v2/me")
        assert current_user.status_code == 200
        assert current_user.json()["display_name"] == "Local Owner"

        first_logout = client.delete("/api/v2/auth/session")
        assert first_logout.status_code == 204
        login = client.post("/api/v2/auth/sessions/local")
        assert login.status_code == 200
        assert "secure" not in login.headers["set-cookie"].lower()
        assert client.get("/api/v2/me").status_code == 200
        assert client.delete("/api/v2/auth/session").status_code == 204
        assert client.get("/api/v2/me").status_code == 401


def test_business_api_requires_the_frontend_proxy_secret(tmp_path: Path) -> None:
    app = create_app(config=_proxy_config(tmp_path / "business.sqlite3"))
    with _proxy_client(app, include_proxy_secret=False) as client:
        denied = client.get("/api/v2/me")
        readiness = client.get("/readyz")

    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "frontend_proxy_untrusted"
    assert readiness.status_code == 200

    with _proxy_client(app, proxy_secret="incorrect-frontend-proxy-secret") as client:
        invalid = client.get("/api/v2/me")
    assert invalid.status_code == 403
    assert invalid.json()["error"]["code"] == "frontend_proxy_untrusted"


def test_local_auth_via_proxy_requires_explicit_enablement(tmp_path: Path) -> None:
    app = create_app(
        config=_proxy_config(
            tmp_path / "disabled.sqlite3",
            allow_local_auth=False,
        )
    )
    with _proxy_client(app) as client:
        response = client.post(
            "/api/v2/auth/setup",
            headers={"X-Local-Setup-Secret": _SETUP_SECRET},
            json={"display_name": "Local Owner"},
        )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "local_setup_loopback_only"


def test_local_auth_requires_exact_configured_host_and_origin(tmp_path: Path) -> None:
    app = create_app(config=_proxy_config(tmp_path / "mismatch.sqlite3"))
    with _proxy_client(app) as client:
        response = client.post(
            "/api/v2/auth/setup",
            headers={
                "Host": "localhost:3000",
                "Origin": "http://127.0.0.1:3000",
                "X-Local-Setup-Secret": _SETUP_SECRET,
            },
            json={"display_name": "Local Owner"},
        )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "csrf_rejected"


def test_local_auth_stays_blocked_for_non_loopback_public_origin(tmp_path: Path) -> None:
    app = create_app(config=_proxy_config(tmp_path / "remote.sqlite3", "https://app.example"))
    with _proxy_client(app, origin="https://app.example") as client:
        response = client.post(
            "/api/v2/auth/setup",
            headers={"X-Local-Setup-Secret": _SETUP_SECRET},
            json={"display_name": "Remote Owner"},
        )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "local_setup_loopback_only"


def test_local_https_public_origin_sets_secure_cookie_and_ignores_forwarded_proto(
    tmp_path: Path,
) -> None:
    app = create_app(config=_proxy_config(tmp_path / "secure.sqlite3", "https://localhost"))
    with _proxy_client(app, origin="https://localhost") as client:
        setup = client.post(
            "/api/v2/auth/setup",
            headers={
                "Host": "localhost",
                "X-Local-Setup-Secret": _SETUP_SECRET,
                "X-Forwarded-Proto": "http",
            },
            json={"display_name": "Local Owner"},
        )

    assert setup.status_code == 201
    assert "secure" in setup.headers["set-cookie"].lower()


def test_http_public_origin_does_not_trust_a_forged_forwarded_proto(tmp_path: Path) -> None:
    app = create_app(config=_proxy_config(tmp_path / "plain.sqlite3"))
    with _proxy_client(app) as client:
        setup = client.post(
            "/api/v2/auth/setup",
            headers={
                "X-Local-Setup-Secret": _SETUP_SECRET,
                "X-Forwarded-Proto": "https",
            },
            json={"display_name": "Local Owner"},
        )

    assert setup.status_code == 201
    assert "secure" not in setup.headers["set-cookie"].lower()


def test_provider_credential_channel_accepts_trusted_local_compose_request(
    tmp_path: Path,
) -> None:
    app = create_app(config=_proxy_config(tmp_path / "business.sqlite3"))

    async def fake_register_binding(*_args, **_kwargs):
        return {"binding_id": "binding-1"}

    app.state.backend_services.account_sync.register_binding = fake_register_binding
    with _proxy_client(app) as client:
        setup = client.post(
            "/api/v2/auth/setup",
            headers={"X-Local-Setup-Secret": _SETUP_SECRET},
            json={"display_name": "Local Owner"},
        )
        assert setup.status_code == 201

        binding = client.post(
            "/api/v2/account-bindings",
            headers={
                "X-Provider-Credential": "synthetic-provider-token",
                "Idempotency-Key": "binding-create-1",
            },
            json={"provider": "fake"},
        )

    assert binding.status_code == 201
    assert binding.json()["binding_id"] == "binding-1"


def test_binding_and_preview_writes_require_idempotency_keys(tmp_path: Path) -> None:
    app = create_app(config=_proxy_config(tmp_path / "business.sqlite3"))
    service_calls: list[tuple[str, str]] = []

    async def fake_register_binding(*_args, **_kwargs):
        service_calls.append(("binding_create", _kwargs["request_key"]))
        return {"binding_id": "binding-1"}

    async def fake_revoke_binding(*_args, **_kwargs):
        service_calls.append(("binding_revoke", _kwargs["request_key"]))
        return {"binding_id": "binding-1"}

    async def fake_create_preview(*_args, **_kwargs):
        service_calls.append(("merge_preview", _kwargs["request_key"]))
        return MergePreview(
            "preview-1",
            "digest-1",
            "snapshot-1",
            "snapshot-digest-1",
            "binding-1",
            "mapping-v1",
            "complete",
            "2026-11-18T00:00:00+00:00",
            "2026-11-18T00:30:00+00:00",
            (),
        )

    app.state.backend_services.account_sync.register_binding = fake_register_binding
    app.state.backend_services.account_sync.revoke_binding = fake_revoke_binding
    app.state.backend_services.media_merge.create_preview = fake_create_preview
    with _proxy_client(app) as client:
        setup = client.post(
            "/api/v2/auth/setup",
            headers={"X-Local-Setup-Secret": _SETUP_SECRET},
            json={"display_name": "Local Owner"},
        )
        assert setup.status_code == 201
        binding_create = client.post(
            "/api/v2/account-bindings",
            headers={"X-Provider-Credential": "synthetic-provider-token"},
            json={"provider": "fake"},
        )
        binding_revoke = client.post("/api/v2/account-bindings/binding-1/revoke")
        merge_preview = client.post(
            "/api/v2/merge-previews",
            json={"snapshot_id": "snapshot-1"},
        )
        assert [
            binding_create.status_code,
            binding_revoke.status_code,
            merge_preview.status_code,
        ] == [400, 400, 400]
        assert service_calls == []

        binding_create = client.post(
            "/api/v2/account-bindings",
            headers={
                "X-Provider-Credential": "synthetic-provider-token",
                "Idempotency-Key": "http-binding-create-key",
            },
            json={"provider": "fake"},
        )
        binding_revoke = client.post(
            "/api/v2/account-bindings/binding-1/revoke",
            headers={"Idempotency-Key": "http-binding-revoke-key"},
        )
        merge_preview = client.post(
            "/api/v2/merge-previews",
            headers={"Idempotency-Key": "http-merge-preview-key"},
            json={"snapshot_id": "snapshot-1"},
        )

    assert [binding_create.status_code, binding_revoke.status_code, merge_preview.status_code] == [
        201,
        200,
        201,
    ]
    assert service_calls == [
        ("binding_create", "http-binding-create-key"),
        ("binding_revoke", "http-binding-revoke-key"),
        ("merge_preview", "http-merge-preview-key"),
    ]


def test_cleartext_provider_credentials_are_rejected_for_non_loopback_origin(
    tmp_path: Path,
) -> None:
    app = create_app(config=_proxy_config(tmp_path / "business.sqlite3", "http://app.example"))
    with _proxy_client(app, origin="http://app.example") as client:
        response = client.post(
            "/api/v2/account-bindings",
            headers={"X-Provider-Credential": "synthetic-provider-token"},
            json={"provider": "fake"},
        )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "secure_transport_required"


def test_from_env_allows_container_bind_only_with_trusted_frontend(
    monkeypatch, tmp_path: Path
) -> None:
    for name in (
        "OTAKUNEKO_LOCAL_SETUP_SECRET",
        "OTAKUNEKO_TRUSTED_ISSUERS",
        "OTAKUNEKO_TRUSTED_SYSTEM_PRINCIPALS",
        "OTAKUNEKO_ALLOW_REMOTE_REGISTRATION",
        "OTAKUNEKO_BANGUMI_ENABLED",
        "OTAKUNEKO_HTTP_TLS_CERTFILE",
        "OTAKUNEKO_HTTP_TLS_KEYFILE",
        "OTAKUNEKO_BANGUMI_CLIENT_ID",
        "OTAKUNEKO_BANGUMI_CLIENT_SECRET",
        "OTAKUNEKO_BANGUMI_REDIRECT_URI",
        "OTAKUNEKO_FRONTEND_PROXY_SECRET",
        "OTAKUNEKO_PUBLIC_ORIGIN",
        "OTAKUNEKO_ALLOW_LOCAL_AUTH_VIA_PROXY",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("OTAKUNEKO_DB_BACKEND", "sqlite")
    monkeypatch.setenv("OTAKUNEKO_SQLITE_PATH", str(tmp_path / "business.sqlite3"))
    monkeypatch.setenv("OTAKUNEKO_HTTP_HOST", "0.0.0.0")
    monkeypatch.setenv("OTAKUNEKO_HTTP_CURSOR_SECRET", "test-only-http-cursor-secret-with-32-bytes")
    monkeypatch.setenv("OTAKUNEKO_FRONTEND_PROXY_SECRET", _PROXY_SECRET)
    monkeypatch.setenv("OTAKUNEKO_PUBLIC_ORIGIN", "http://localhost:3000")
    monkeypatch.setenv("OTAKUNEKO_ALLOW_LOCAL_AUTH_VIA_PROXY", "true")

    config = BackendConfig.from_env()

    assert config.http_host == "0.0.0.0"
    assert config.public_origin == "http://localhost:3000"
    assert config.frontend_proxy_secret == _PROXY_SECRET
    assert config.allow_local_auth_via_proxy


def test_from_env_rejects_proxy_secret_without_public_origin(monkeypatch, tmp_path: Path) -> None:
    for name in (
        "OTAKUNEKO_LOCAL_SETUP_SECRET",
        "OTAKUNEKO_TRUSTED_ISSUERS",
        "OTAKUNEKO_TRUSTED_SYSTEM_PRINCIPALS",
        "OTAKUNEKO_ALLOW_REMOTE_REGISTRATION",
        "OTAKUNEKO_BANGUMI_ENABLED",
        "OTAKUNEKO_HTTP_TLS_CERTFILE",
        "OTAKUNEKO_HTTP_TLS_KEYFILE",
        "OTAKUNEKO_BANGUMI_CLIENT_ID",
        "OTAKUNEKO_BANGUMI_CLIENT_SECRET",
        "OTAKUNEKO_BANGUMI_REDIRECT_URI",
        "OTAKUNEKO_PUBLIC_ORIGIN",
        "OTAKUNEKO_ALLOW_LOCAL_AUTH_VIA_PROXY",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("OTAKUNEKO_DB_BACKEND", "sqlite")
    monkeypatch.setenv("OTAKUNEKO_SQLITE_PATH", str(tmp_path / "business.sqlite3"))
    monkeypatch.setenv("OTAKUNEKO_HTTP_HOST", "0.0.0.0")
    monkeypatch.setenv("OTAKUNEKO_HTTP_CURSOR_SECRET", "test-only-http-cursor-secret-with-32-bytes")
    monkeypatch.setenv("OTAKUNEKO_FRONTEND_PROXY_SECRET", _PROXY_SECRET)

    with pytest.raises(ValueError, match="OTAKUNEKO_PUBLIC_ORIGIN"):
        BackendConfig.from_env()


def test_from_env_rejects_non_ascii_frontend_proxy_secret(monkeypatch, tmp_path: Path) -> None:
    for name in (
        "OTAKUNEKO_LOCAL_SETUP_SECRET",
        "OTAKUNEKO_TRUSTED_ISSUERS",
        "OTAKUNEKO_TRUSTED_SYSTEM_PRINCIPALS",
        "OTAKUNEKO_ALLOW_REMOTE_REGISTRATION",
        "OTAKUNEKO_BANGUMI_ENABLED",
        "OTAKUNEKO_HTTP_TLS_CERTFILE",
        "OTAKUNEKO_HTTP_TLS_KEYFILE",
        "OTAKUNEKO_BANGUMI_CLIENT_ID",
        "OTAKUNEKO_BANGUMI_CLIENT_SECRET",
        "OTAKUNEKO_BANGUMI_REDIRECT_URI",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("OTAKUNEKO_DB_BACKEND", "sqlite")
    monkeypatch.setenv("OTAKUNEKO_SQLITE_PATH", str(tmp_path / "business.sqlite3"))
    monkeypatch.setenv("OTAKUNEKO_FRONTEND_PROXY_SECRET", "密" * 16)
    monkeypatch.setenv("OTAKUNEKO_PUBLIC_ORIGIN", "http://localhost:3000")

    with pytest.raises(ValueError, match="must be ASCII"):
        BackendConfig.from_env()


def test_from_env_rejects_short_frontend_proxy_secret(monkeypatch, tmp_path: Path) -> None:
    for name in (
        "OTAKUNEKO_LOCAL_SETUP_SECRET",
        "OTAKUNEKO_TRUSTED_ISSUERS",
        "OTAKUNEKO_TRUSTED_SYSTEM_PRINCIPALS",
        "OTAKUNEKO_ALLOW_REMOTE_REGISTRATION",
        "OTAKUNEKO_BANGUMI_ENABLED",
        "OTAKUNEKO_HTTP_TLS_CERTFILE",
        "OTAKUNEKO_HTTP_TLS_KEYFILE",
        "OTAKUNEKO_BANGUMI_CLIENT_ID",
        "OTAKUNEKO_BANGUMI_CLIENT_SECRET",
        "OTAKUNEKO_BANGUMI_REDIRECT_URI",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("OTAKUNEKO_DB_BACKEND", "sqlite")
    monkeypatch.setenv("OTAKUNEKO_SQLITE_PATH", str(tmp_path / "business.sqlite3"))
    monkeypatch.setenv("OTAKUNEKO_HTTP_HOST", "0.0.0.0")
    monkeypatch.setenv("OTAKUNEKO_HTTP_CURSOR_SECRET", "test-only-http-cursor-secret-with-32-bytes")
    monkeypatch.setenv("OTAKUNEKO_FRONTEND_PROXY_SECRET", "short")
    monkeypatch.setenv("OTAKUNEKO_PUBLIC_ORIGIN", "http://localhost:3000")
    monkeypatch.setenv("OTAKUNEKO_ALLOW_LOCAL_AUTH_VIA_PROXY", "true")

    with pytest.raises(ValueError, match="OTAKUNEKO_FRONTEND_PROXY_SECRET"):
        BackendConfig.from_env()


def test_trusted_host_guard_skips_the_internal_business_api(tmp_path: Path) -> None:
    """The Media MCP sidecar dials the loopback bind, so its Host is not the public origin."""

    app = create_app(config=_proxy_config(tmp_path / "business.sqlite3"))
    with TestClient(
        app,
        client=("127.0.0.1", 51234),
        base_url="http://127.0.0.1:18000",
    ) as client:
        browser = client.get("/healthz")
        internal = client.get("/internal/v1/library/stats")

    assert browser.status_code == 400
    assert browser.json()["error"]["code"] == "invalid_host"
    # Without a shared Media MCP secret the internal routes are absent, but the
    # host guard must not have rejected the request before routing.
    assert internal.status_code == 404
