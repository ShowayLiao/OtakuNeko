from __future__ import annotations

import asyncio
import importlib
from dataclasses import replace
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from starlette.testclient import TestClient
from tests.backend.support.fake_account_sync import (
    FakeConnector,
    RemoteCollectionPage,
    entry,
    maintain,
    setup_account_sync,
)
from tests.backend.support.fake_provider import FakeImporter, fake_registration

from otakuneko_backend import http_api
from otakuneko_backend.bangumi_oauth import BangumiOAuthFlow
from otakuneko_backend.composition import build_services
from otakuneko_backend.config import BackendConfig
from otakuneko_backend.http_api import create_app
from otakuneko_infrastructure.account_credential_store import AccountCredentialStore
from otakuneko_infrastructure.account_sync_repository import AccountSyncStore
from otakuneko_infrastructure.credential_cipher import CredentialCipher
from otakuneko_infrastructure.media_merge_repository import MediaMergeStore
from otakuneko_infrastructure.provider_registry import ProviderRegistry
from otakuneko_services.account_sync import AccountSyncService, ConnectorDescriptor
from otakuneko_services.media_merge import MediaMergeService


class _BangumiConnector(FakeConnector):
    """Fake connector reporting the Bangumi provider descriptor."""

    def descriptor(self) -> ConnectorDescriptor:
        return replace(super().descriptor(), provider="bangumi")


def _config(database_path: Path) -> BackendConfig:
    return BackendConfig(
        database_backend="sqlite",
        sqlite_path=database_path,
        postgres_dsn=None,
        local_setup_secret="test-only-setup-secret",
        trusted_issuers=frozenset(),
        allow_remote_registration=False,
        http_cursor_secret="test-only-http-cursor-secret-with-32-bytes",
    )


def _client(
    app,
    *,
    address: tuple[str, int] = ("127.0.0.1", 43120),
    base_url: str = "http://127.0.0.1",
) -> TestClient:
    parsed = urlsplit(base_url)
    return TestClient(
        app,
        client=address,
        base_url=base_url,
        headers={"Origin": f"{parsed.scheme}://{parsed.netloc}"},
    )


def test_page_cursor_remains_valid_after_backend_restart() -> None:
    secret = "stable-http-cursor-secret-with-at-least-32-bytes"
    first_key = http_api._cursor_signing_key(secret)
    cursor = http_api._page_cursor("items", "snapshot-1", 1, signing_key=first_key)

    restarted_http_api = importlib.reload(http_api)
    second_key = restarted_http_api._cursor_signing_key(secret)

    assert (
        restarted_http_api._page_start(
            cursor,
            "items",
            "snapshot-1",
            2,
            signing_key=second_key,
        )
        == 1
    )


def test_create_app_requires_a_stable_cursor_secret(tmp_path: Path) -> None:
    config = replace(_config(tmp_path / "missing-cursor-secret.sqlite3"), http_cursor_secret=None)

    with pytest.raises(ValueError, match="OTAKUNEKO_HTTP_CURSOR_SECRET"):
        create_app(config=config)


def test_local_setup_authenticates_http_services_and_keeps_state_local(tmp_path: Path) -> None:
    app = create_app(config=_config(tmp_path / "business.sqlite3"))
    with _client(app) as client:
        assert client.get("/api/v2/me").status_code == 401

        setup = client.post(
            "/api/v2/auth/setup",
            headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
            json={"display_name": "Local Owner"},
        )
        assert setup.status_code == 201
        assert "session_token" not in setup.json()
        assert "test-only-setup-secret" not in setup.text
        auth: dict[str, str] = {}

        current_user = client.get("/api/v2/me", headers=auth)
        assert current_user.status_code == 200
        assert current_user.json()["display_name"] == "Local Owner"
        assert "principal_id" not in current_user.json()
        readiness = client.get("/readyz")
        assert readiness.status_code == 200
        assert readiness.json()["local"]["status"] == "ready"
        assert readiness.json()["external_source_configuration"]["bangumi"] == "disabled"

        media = client.post(
            "/api/v2/library/media",
            headers={**auth, "Idempotency-Key": "create-local-media-1"},
            json={"title": "Local Series", "media_type": "anime", "entity_kind": "series"},
        )
        assert media.status_code == 201
        media_id = media.json()["media_id"]
        assert media.json()["owner_id"] == current_user.json()["user_id"]

        item = client.post(
            "/api/v2/library/items",
            headers={**auth, "Idempotency-Key": "add-library-item-1"},
            json={"media_id": media_id, "status": "planned", "tags": ["favorite"]},
        )
        assert item.status_code == 201
        assert item.json()["source"] == "local"

        progress = client.put(
            f"/api/v2/progress/{media_id}",
            headers={**auth, "Idempotency-Key": "set-progress-1"},
            json={
                "kind": "episodic",
                "unit_kind": "episode",
                "payload": {"watched_count": 2, "total_units": 12},
                "expected_revision": 0,
            },
        )
        assert progress.status_code == 200
        assert progress.json()["payload"]["watched_count"] == 2

        settings = client.get("/api/v2/settings", headers=auth)
        assert settings.status_code == 200
        assert settings.json()["settings"]["timezone"] == "Asia/Shanghai"

        library = client.get("/api/v2/library/items", headers=auth)
        assert library.status_code == 200
        assert library.json()["items"][0]["media_id"] == media_id

        updated_settings = client.patch(
            "/api/v2/settings",
            headers={**auth, "Idempotency-Key": "settings-update-1"},
            json={"settings": {"theme": "dark"}},
        )
        assert updated_settings.status_code == 200
        assert updated_settings.json()["theme"] == "dark"


def test_local_catalog_search_and_first_party_mcp_toggle_use_v2_business_routes(
    tmp_path: Path,
) -> None:
    app = create_app(config=_config(tmp_path / "local-search.sqlite3"))
    with _client(app) as client:
        setup = client.post(
            "/api/v2/auth/setup",
            headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
            json={"display_name": "Local Search Owner"},
        )
        assert setup.status_code == 201, setup.text

        created = client.post(
            "/api/v2/library/media",
            headers={"Idempotency-Key": "create-local-search-synthetic"},
            json={
                "title": "Local Search Synthetic",
                "media_type": "anime",
                "entity_kind": "work",
            },
        )
        assert created.status_code == 201, created.text
        media_id = created.json()["media_id"]

        searched = client.get(
            "/api/v2/catalog/local-search", params={"query": "Local Search", "limit": 10}
        )
        assert searched.status_code == 200, searched.text
        assert [item["media_id"] for item in searched.json()["items"]] == [media_id]
        assert searched.json()["policy"] == "local_only"
        assert searched.json()["queried_sources"] == []
        projected = searched.json()["items"][0]
        assert projected["cover_url"] is None
        assert projected["display_title"] is None
        assert projected["community_rating"] is None
        assert projected["bangumi_id"] is None

        retired = client.get(
            "/api/v2/catalog/search", params={"query": "Local Search", "limit": 10}
        )
        assert retired.status_code == 404

        disabled = client.patch(
            "/api/v2/mcp/servers/otakuneko-bangumi/agent",
            headers={"Idempotency-Key": "disable-bangumi-agent-service"},
            json={"enabled": False},
        )
        assert disabled.status_code == 200, disabled.text
        assert disabled.json() == {
            "server_id": "otakuneko-bangumi",
            "agent_enabled": False,
        }
        settings = client.get("/api/v2/settings")
        assert settings.status_code == 200, settings.text
        assert settings.json()["settings"]["agent_mcp_services"] == {
            "otakuneko-media": True,
            "otakuneko-bangumi": False,
            "otakuneko-personal": True,
            "otakuneko-tmdb": False,
        }

        unknown = client.patch("/api/v2/mcp/servers/third-party/agent", json={"enabled": False})
        assert unknown.status_code == 404


def test_library_lookup_and_external_ref_materialize_use_v2_business_routes(
    tmp_path: Path,
) -> None:
    app = create_app(config=_config(tmp_path / "lookup.sqlite3"))
    with _client(app) as client:
        setup = client.post(
            "/api/v2/auth/setup",
            headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
            json={"display_name": "Lookup Owner"},
        )
        assert setup.status_code == 201, setup.text

        created = client.post(
            "/api/v2/library/media",
            headers={"Idempotency-Key": "create-lookup-media-1"},
            json={"title": "Lookup Media", "media_type": "anime", "entity_kind": "work"},
        )
        assert created.status_code == 201, created.text
        media_id = created.json()["media_id"]

        collected = client.post(
            "/api/v2/library/items",
            headers={"Idempotency-Key": "add-lookup-media-1"},
            json={"media_id": media_id, "status": "in_progress"},
        )
        assert collected.status_code == 201, collected.text
        library_item_id = collected.json()["library_item_id"]

        lookup = client.post(
            "/api/v2/library/lookup",
            json={"media_ids": [media_id, "media-not-collected"]},
        )
        assert lookup.status_code == 200, lookup.text
        assert lookup.json()["items"] == [
            {
                "media_id": media_id,
                "library_item_id": library_item_id,
                "status": "in_progress",
            }
        ]

        empty = client.post("/api/v2/library/lookup", json={"media_ids": []})
        assert empty.status_code == 400
        assert empty.json()["error"]["code"] == "invalid_arguments"

        unknown_provider = client.post(
            "/api/v2/catalog/external-refs/materialize",
            json={
                "provider": "not-a-provider",
                "entity_type": "subject",
                "external_id": "1",
            },
        )
        assert unknown_provider.status_code == 400
        assert unknown_provider.json()["error"]["code"] == "unknown_provider"

        unexpected = client.post(
            "/api/v2/catalog/external-refs/materialize",
            json={
                "provider": "bangumi",
                "entity_type": "subject",
                "external_id": "1",
                "title": "client supplied",
            },
        )
        assert unexpected.status_code == 400
        assert unexpected.json()["error"]["code"] == "invalid_arguments"


def test_local_setup_is_loopback_only_and_one_time(tmp_path: Path) -> None:
    app = create_app(config=_config(tmp_path / "business.sqlite3"))
    with _client(app, address=("192.0.2.10", 43120)) as remote_client:
        denied = remote_client.post(
            "/api/v2/auth/setup",
            headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
            json={"display_name": "Remote Owner"},
        )
    assert denied.status_code == 403

    with _client(app) as local_client:
        setup = local_client.post(
            "/api/v2/auth/setup",
            headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
            json={"display_name": "Local Owner"},
        )
        assert setup.status_code == 201
        repeated = local_client.post(
            "/api/v2/auth/setup",
            headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
            json={"display_name": "Second Owner"},
        )
        assert repeated.status_code == 409
        assert repeated.json()["error"]["code"] == "setup_already_completed"


def test_http_browser_session_uses_httponly_cookie_and_rejects_cross_origin_writes(
    tmp_path: Path,
) -> None:
    app = create_app(config=_config(tmp_path / "business.sqlite3"))
    with _client(app) as client:
        setup = client.post(
            "/api/v2/auth/setup",
            headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
            json={"display_name": "Local Owner"},
        )
        assert setup.status_code == 201
        assert "session_token" not in setup.json()
        cookie = setup.headers["set-cookie"].lower()
        assert "httponly" in cookie
        assert "samesite=lax" in cookie
        assert client.get("/api/v2/me").status_code == 200
        bearer = client.get("/api/v2/me", headers={"Authorization": "Bearer arbitrary-token"})
        assert bearer.status_code == 401

        cross_origin = client.patch(
            "/api/v2/settings",
            headers={
                "Origin": "https://attacker.example",
                "Idempotency-Key": "cross-origin-settings",
            },
            json={"settings": {"theme": "dark"}},
        )
        assert cross_origin.status_code == 403
        assert cross_origin.json()["error"]["code"] == "csrf_rejected"

        same_origin = client.patch(
            "/api/v2/settings",
            headers={"Idempotency-Key": "same-origin-settings"},
            json={"settings": {"theme": "dark"}},
        )
        assert same_origin.status_code == 200

    secure_app = create_app(config=_config(tmp_path / "secure.sqlite3"))
    with _client(secure_app, base_url="https://127.0.0.1") as secure_client:
        secure_setup = secure_client.post(
            "/api/v2/auth/setup",
            headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
            json={"display_name": "Secure Local Owner"},
        )
        assert secure_setup.status_code == 201
        assert "secure" in secure_setup.headers["set-cookie"].lower()


def test_http_rejects_untrusted_host_even_with_matching_origin(tmp_path: Path) -> None:
    app = create_app(config=_config(tmp_path / "business.sqlite3"))
    with _client(app) as local_client:
        setup = local_client.post(
            "/api/v2/auth/setup",
            headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
            json={"display_name": "Local Owner"},
        )
        assert setup.status_code == 201

    with _client(app, base_url="http://attacker.example") as attacker_client:
        response = attacker_client.post("/api/v2/auth/sessions/local")

    assert response.status_code == 400
    assert "set-cookie" not in response.headers


def test_http_does_not_accept_identity_fields_or_tokens_from_query(tmp_path: Path) -> None:
    app = create_app(config=_config(tmp_path / "business.sqlite3"))
    with _client(app) as client:
        response = client.get(
            "/api/v2/me?user_id=someone-else&access_token=untrusted",
        )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "authentication_required"


def test_http_rejects_client_owner_and_insecure_provider_credentials(tmp_path: Path) -> None:
    app = create_app(config=_config(tmp_path / "business.sqlite3"))
    with _client(app) as local_client:
        setup = local_client.post(
            "/api/v2/auth/setup",
            headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
            json={"display_name": "Local Owner"},
        )
        assert setup.status_code == 201
        auth: dict[str, str] = {}
        forged = local_client.post(
            "/api/v2/library/media",
            headers={**auth, "Idempotency-Key": "forged-owner"},
            json={
                "title": "Private",
                "media_type": "anime",
                "entity_kind": "work",
                "owner_id": "someone-else",
            },
        )
        assert forged.status_code == 400
        unsupported_binding = local_client.post(
            "/api/v2/account-bindings",
            headers={
                **auth,
                "X-Provider-Credential": "private-provider-token",
                "Idempotency-Key": "unsupported-provider-binding",
            },
            json={"provider": "bangumi"},
        )
        assert unsupported_binding.status_code >= 400
        assert "private-provider-token" not in unsupported_binding.text

    with _client(app, address=("192.0.2.10", 43120)) as remote_client:
        denied = remote_client.post(
            "/api/v2/account-bindings",
            headers={"X-Provider-Credential": "private-provider-token"},
            json={"provider": "bangumi"},
        )
    assert denied.status_code == 403
    assert "private-provider-token" not in denied.text


def test_http_unexpected_errors_hide_sensitive_values(tmp_path: Path, caplog) -> None:
    app = create_app(config=_config(tmp_path / "business.sqlite3"))
    with _client(app) as client:
        setup = client.post(
            "/api/v2/auth/setup",
            headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
            json={"display_name": "Local Owner"},
        )
        assert setup.status_code == 201
        auth: dict[str, str] = {}

        def fail(_context):
            raise RuntimeError("sensitive-provider-payload")

        app.state.backend_services.users.get_me = fail
        response = client.get("/api/v2/me", headers=auth)

    assert response.status_code == 500
    assert response.json() == {"error": {"code": "internal_error"}}
    assert "sensitive-provider-payload" not in caplog.text


def test_http_plan_calendar_activity_and_logout_use_business_services(tmp_path: Path) -> None:
    app = create_app(config=_config(tmp_path / "business.sqlite3"))
    with _client(app) as client:
        setup = client.post(
            "/api/v2/auth/setup",
            headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
            json={"display_name": "Local Owner"},
        )
        assert setup.status_code == 201
        auth: dict[str, str] = {}
        media = client.post(
            "/api/v2/library/media",
            headers={**auth, "Idempotency-Key": "plan-media"},
            json={"title": "Planned Work", "media_type": "book", "entity_kind": "work"},
        ).json()
        media_id = media["media_id"]

        plan = client.post(
            "/api/v2/plans",
            headers={**auth, "Idempotency-Key": "plan-create"},
            json={"media_id": media_id, "plan_kind": "reading", "payload": {"weekly": 2}},
        )
        assert plan.status_code == 201
        plan_id = plan.json()["plan_id"]
        update_plan = client.patch(
            f"/api/v2/plans/{plan_id}",
            headers={**auth, "Idempotency-Key": "plan-update"},
            json={"status": "active", "expected_revision": 1},
        )
        assert update_plan.status_code == 200
        assert update_plan.json()["status"] == "active"

        scheduled = client.post(
            "/api/v2/plans",
            headers={**auth, "Idempotency-Key": "plan-scheduled"},
            json={
                "media_id": media_id,
                "plan_kind": "watch",
                "payload": {"scheduled_date": "2026-11-23", "period": "evening"},
            },
        )
        assert scheduled.status_code == 201
        scheduled_id = scheduled.json()["plan_id"]
        filtered = client.get(
            "/api/v2/plans?plan_kind=watch&scheduled_from=2026-11-23&scheduled_to=2026-11-23",
            headers=auth,
        )
        assert filtered.status_code == 200
        assert [plan["plan_id"] for plan in filtered.json()] == [scheduled_id]
        reading = client.get("/api/v2/plans?plan_kind=reading", headers=auth)
        assert reading.status_code == 200
        assert [item["plan_id"] for item in reading.json()] == [plan_id]
        invalid_range = client.get(
            "/api/v2/plans?scheduled_from=2026-11-30&scheduled_to=2026-11-23", headers=auth
        )
        assert invalid_range.status_code == 400
        assert invalid_range.json()["error"]["code"] == "invalid_media_plan"

        event = client.post(
            "/api/v2/calendar/entries",
            headers={**auth, "Idempotency-Key": "calendar-create"},
            json={
                "event_kind": "user_event",
                "title": "Reading time",
                "starts_at": "2026-11-07T12:00:00Z",
                "timezone": "UTC",
                "media_id": media_id,
            },
        )
        assert event.status_code == 201
        listing = client.get(
            "/api/v2/calendar/entries?starts_at=2026-11-07T00%3A00%3A00Z&ends_at=2026-11-08T00%3A00%3A00Z",
            headers=auth,
        )
        assert listing.status_code == 200
        assert listing.json()[0]["entry_id"] == event.json()["entry_id"]

        activity = client.post(
            "/api/v2/activities",
            headers={**auth, "Idempotency-Key": "activity-create"},
            json={
                "media_id": media_id,
                "activity_kind": "read",
                "occurred_at": "2026-11-07T12:00:00Z",
                "quantity": 1,
                "unit": "chapter",
            },
        )
        assert activity.status_code == 201
        assert (
            client.get(f"/api/v2/media/{media_id}/activities", headers=auth).json()[0][
                "activity_id"
            ]
            == activity.json()["activity_id"]
        )

        assert client.delete("/api/v2/auth/session", headers=auth).status_code == 204
        assert client.get("/api/v2/me", headers=auth).status_code == 401


def test_http_bangumi_oauth_callback_binds_account_and_returns_to_console(
    tmp_path: Path,
) -> None:
    calls: list[httpx.Request] = []

    def exchange(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(
            200,
            json={
                "access_token": "volatile-access-token",
                "refresh_token": "discard-this-token",
                "expires_in": 604800,
                "unused": "discard-this-field",
            },
        )

    http_client = httpx.AsyncClient(transport=httpx.MockTransport(exchange))
    config = replace(
        _config(tmp_path / "business.sqlite3"),
        bangumi_oauth_client_id="test-client",
        bangumi_oauth_client_secret="test-secret",
        bangumi_oauth_redirect_uri="http://127.0.0.1:8000/api/v2/auth/bangumi/callback",
        bangumi_enabled=True,
    )
    services = build_services(config)
    connector = _BangumiConnector(external_account_id="bangumi-42")
    account_sync = AccountSyncService(
        AccountSyncStore(services.repositories),
        providers=ProviderRegistry(
            [
                fake_registration(
                    "bangumi",
                    importer=FakeImporter([]),
                    account_connector=connector,
                )
            ],
            enabled_provider_ids=frozenset({"bangumi"}),
        ),
    )
    services = replace(
        services,
        account_sync=account_sync,
        bangumi_oauth=BangumiOAuthFlow(
            client_id="test-client",
            client_secret="test-secret",
            redirect_uri=config.bangumi_oauth_redirect_uri,
            http_client=http_client,
        ),
    )
    app = create_app(config=config, services=services)
    with _client(app) as client:
        setup = client.post(
            "/api/v2/auth/setup",
            headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
            json={"display_name": "Local Owner"},
        )
        assert setup.status_code == 201
        views = {
            item["id"]: item for item in client.get("/api/v2/catalog/providers").json()["items"]
        }
        before = views["bangumi.public"]
        # Public lookup never depends on the account binding (P4.1).
        assert before["configured"] is True
        assert before["availability"] == "available"
        assert "authorize" not in before["available_actions"]

        started = client.post("/api/v2/auth/bangumi/start")
        assert started.status_code == 200
        authorization_url = started.json()["authorization_url"]
        query = parse_qs(urlsplit(authorization_url).query)
        assert authorization_url.startswith("https://bgm.tv/oauth/authorize?")
        assert query["redirect_uri"] == ["http://127.0.0.1:8000/api/v2/auth/bangumi/callback"]

        callback = client.get(
            "/api/v2/auth/bangumi/callback",
            params={"state": query["state"][0], "code": "one-time-code"},
            follow_redirects=False,
        )
        assert callback.status_code == 302
        assert callback.headers["cache-control"] == "no-store"
        assert callback.headers["referrer-policy"] == "no-referrer"
        location = callback.headers["location"]
        assert location.startswith(
            "http://127.0.0.1/console/settings/data-sources/bangumi.account"
            "?provider_authorization=success"
        )
        assert "volatile-access-token" not in callback.text
        assert "discard-this-token" not in callback.text

        views = {
            item["id"]: item for item in client.get("/api/v2/catalog/providers").json()["items"]
        }
        after = views["bangumi.public"]
        assert after["configured"] is True
        assert after["availability"] == "available"
        assert "authorize" not in after["available_actions"]

        bindings = client.get("/api/v2/account-bindings").json()
        assert [(item["provider"], item["external_account_id"]) for item in bindings] == [
            ("bangumi", "bangumi-42")
        ]

        repeated = client.get(
            "/api/v2/auth/bangumi/callback",
            params={"state": query["state"][0], "code": "one-time-code"},
            follow_redirects=False,
        )
        assert repeated.status_code == 302
        assert "error_code=invalid_oauth_state" in repeated.headers["location"]
    assert len(calls) == 1
    assert connector.credential_checks == ["volatile-access-token"]
    asyncio.run(http_client.aclose())


def test_http_snapshot_preview_selection_confirmation_and_local_commit(tmp_path: Path) -> None:
    config = _config(tmp_path / "business.sqlite3")
    services = build_services(config)
    connector = FakeConnector(
        pages=[RemoteCollectionPage((entry("subject-1", status="completed", rating=8),))]
    )
    account_sync, test_catalog = setup_account_sync(services.repositories, connector)
    services = replace(
        services,
        account_sync=account_sync,
        catalog=test_catalog.catalog,
        media_merge=MediaMergeService(MediaMergeStore(services.repositories)),
    )
    app = create_app(config=config, services=services)

    with _client(app) as client:
        setup = client.post(
            "/api/v2/auth/setup",
            headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
            json={"display_name": "Local Owner"},
        )
        assert setup.status_code == 201
        auth: dict[str, str] = {}
        session_cookie = client.cookies.get("otakuneko_session")
        assert session_cookie
        context = services.identity.context_from_session(session_cookie)
        media = asyncio.run(
            test_catalog.import_public(maintain(context), "subject-1", title="Tracked Media")
        )
        added = client.post(
            "/api/v2/library/items",
            headers={**auth, "Idempotency-Key": "library-entry"},
            json={"media_id": media.media_id, "rating": 2, "status": "planned"},
        )
        assert added.status_code == 201

        binding = client.post(
            "/api/v2/account-bindings",
            headers={
                **auth,
                "X-Provider-Credential": "volatile-provider-token",
                "Idempotency-Key": "http-binding-create",
            },
            json={"provider": "fake"},
        )
        assert binding.status_code == 201
        snapshot = client.post(
            f"/api/v2/account-bindings/{binding.json()['binding_id']}/snapshots",
            headers={
                **auth,
                "X-Provider-Credential": "volatile-provider-token",
                "Idempotency-Key": "snapshot-1",
            },
        )
        assert snapshot.status_code == 201
        assert snapshot.json()["entry_count"] == 1
        assert "volatile-provider-token" not in snapshot.text

        preview = client.post(
            "/api/v2/merge-previews",
            headers={**auth, "Idempotency-Key": "http-preview-create"},
            json={"snapshot_id": snapshot.json()["snapshot_id"]},
        )
        assert preview.status_code == 201
        rating = next(field for field in preview.json()["fields"] if field["field"] == "rating")
        selected = client.put(
            f"/api/v2/merge-previews/{preview.json()['preview_id']}/selections",
            headers={**auth, "Idempotency-Key": "selection-1"},
            json={
                "choices": [
                    {"item_id": rating["item_id"], "field": "rating", "choice": "use_remote"}
                ]
            },
        )
        assert selected.status_code == 200
        selection_ids = [item["selection_id"] for item in selected.json()]
        operation_key = "merge-operation-1"
        confirmation = client.post(
            f"/api/v2/merge-previews/{preview.json()['preview_id']}/confirmations",
            headers={**auth, "Idempotency-Key": operation_key},
            json={"selection_ids": selection_ids},
        )
        assert confirmation.status_code == 200
        committed = client.post(
            f"/api/v2/merge-previews/{preview.json()['preview_id']}/commit",
            headers={
                **auth,
                "Idempotency-Key": operation_key,
                "X-Merge-Confirmation": confirmation.json()["confirmation_ref"],
            },
            json={"selection_ids": selection_ids},
        )
        assert committed.status_code == 200
        assert committed.json()["status"] == "completed"
        library = client.get("/api/v2/library/items", headers=auth)
        assert library.json()["items"][0]["rating"] == 8
        assert connector.pushes == []
        assert len(connector.read_requests) == 1


def test_large_snapshot_and_preview_are_bounded_and_pageable(tmp_path: Path) -> None:
    entries = [
        entry(f"subject-{index}", status="completed", notes="x" * 512) for index in range(800)
    ]
    pages = [
        RemoteCollectionPage(
            tuple(entries[start : start + 50]),
            str(start // 50 + 1) if start + 50 < len(entries) else None,
        )
        for start in range(0, len(entries), 50)
    ]
    config = _config(tmp_path / "large-business.sqlite3")
    services = build_services(config)
    connector = FakeConnector(pages=pages)
    account_sync, test_catalog = setup_account_sync(services.repositories, connector)
    services = replace(
        services,
        account_sync=account_sync,
        catalog=test_catalog.catalog,
        media_merge=MediaMergeService(MediaMergeStore(services.repositories)),
    )
    app = create_app(config=config, services=services)
    with _client(app) as client:
        assert (
            client.post(
                "/api/v2/auth/setup",
                headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
                json={"display_name": "Local Owner"},
            ).status_code
            == 201
        )
        binding = client.post(
            "/api/v2/account-bindings",
            headers={
                "X-Provider-Credential": "volatile-provider-token",
                "Idempotency-Key": "large-binding-create",
            },
            json={"provider": "fake"},
        )
        assert binding.status_code == 201
        snapshot = client.post(
            f"/api/v2/account-bindings/{binding.json()['binding_id']}/snapshots?limit=100",
            headers={
                "X-Provider-Credential": "volatile-provider-token",
                "Idempotency-Key": "large-snapshot",
            },
        )
        assert snapshot.status_code == 201
        snapshot_id = snapshot.json()["snapshot_id"]
        snapshot_items = list(snapshot.json()["items"])
        cursor = snapshot.json()["next_cursor"]
        while cursor:
            response = client.get(
                f"/api/v2/snapshots/{snapshot_id}", params={"limit": 100, "cursor": cursor}
            )
            assert response.status_code == 200
            snapshot_items.extend(response.json()["items"])
            cursor = response.json()["next_cursor"]
        assert len(snapshot_items) == 800
        assert len({item["snapshot_item_id"] for item in snapshot_items}) == 800
        assert (
            client.get(
                f"/api/v2/snapshots/{snapshot_id}", params={"cursor": "tampered"}
            ).status_code
            == 400
        )

        preview = client.post(
            "/api/v2/merge-previews?limit=100",
            headers={"Idempotency-Key": "large-preview-create"},
            json={"snapshot_id": snapshot_id},
        )
        assert preview.status_code == 201
        preview_id = preview.json()["preview_id"]
        preview_fields = list(preview.json()["fields"])
        cursor = preview.json()["next_cursor"]
        while cursor:
            response = client.get(
                f"/api/v2/merge-previews/{preview_id}",
                params={"limit": 100, "cursor": cursor},
            )
            assert response.status_code == 200
            preview_fields.extend(response.json()["fields"])
            cursor = response.json()["next_cursor"]
        assert len(preview_fields) == 800
        assert len({field["item_id"] for field in preview_fields}) == 800
        assert all(field["classification"] == "mapping_missing" for field in preview_fields)
        with _client(app) as stranger:
            assert stranger.get(f"/api/v2/merge-previews/{preview_id}").status_code == 401


def test_http_snapshot_pull_uses_the_stored_oauth_credential(tmp_path: Path) -> None:
    """After OAuth the snapshot pull no longer needs a pasted token (P4.4)."""

    def exchange(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "access_token": "stored-access-token",
                "refresh_token": "stored-refresh-token",
                "expires_in": 604800,
            },
        )

    http_client = httpx.AsyncClient(transport=httpx.MockTransport(exchange))
    config = replace(
        _config(tmp_path / "business.sqlite3"),
        bangumi_oauth_client_id="test-client",
        bangumi_oauth_client_secret="test-secret",
        bangumi_oauth_redirect_uri="http://127.0.0.1:8000/api/v2/auth/bangumi/callback",
        bangumi_enabled=True,
    )
    services = build_services(config)
    connector = _BangumiConnector(external_account_id="bangumi-42")
    vault = AccountCredentialStore(
        services.repositories.database, CredentialCipher(key=b"\x03" * 32)
    )
    account_sync = AccountSyncService(
        AccountSyncStore(services.repositories),
        providers=ProviderRegistry(
            [
                fake_registration(
                    "bangumi",
                    importer=FakeImporter([]),
                    account_connector=connector,
                )
            ],
            enabled_provider_ids=frozenset({"bangumi"}),
        ),
        credentials=vault,
    )
    services = replace(
        services,
        account_sync=account_sync,
        bangumi_oauth=BangumiOAuthFlow(
            client_id="test-client",
            client_secret="test-secret",
            redirect_uri=config.bangumi_oauth_redirect_uri,
            http_client=http_client,
        ),
    )
    app = create_app(config=config, services=services)
    with _client(app) as client:
        assert (
            client.post(
                "/api/v2/auth/setup",
                headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
                json={"display_name": "Local Owner"},
            ).status_code
            == 201
        )
        started = client.post("/api/v2/auth/bangumi/start")
        assert started.status_code == 200
        query = parse_qs(urlsplit(started.json()["authorization_url"]).query)
        callback = client.get(
            "/api/v2/auth/bangumi/callback",
            params={"state": query["state"][0], "code": "one-time-code"},
            follow_redirects=False,
        )
        assert callback.status_code == 302

        bindings = client.get("/api/v2/account-bindings").json()
        assert len(bindings) == 1
        binding = bindings[0]
        assert binding["authorization_status"] == "authorized"
        assert binding["status"] == "active"
        assert "stored-access-token" not in str(bindings)
        assert "stored-refresh-token" not in str(bindings)

        # No ``X-Provider-Credential`` header: the backend uses the stored credential.
        snapshot = client.post(
            f"/api/v2/account-bindings/{binding['binding_id']}/snapshots",
            headers={"Idempotency-Key": "stored-credential-snapshot"},
        )
        assert snapshot.status_code == 201
        assert connector.read_requests[-1].credential == "stored-access-token"
        assert set(connector.credential_checks) == {"stored-access-token"}

    with services.repositories.transaction() as tx:
        ciphertext = tx.execute("SELECT ciphertext FROM account_credentials").fetchone()[0]
    assert "stored-access-token" not in ciphertext
    asyncio.run(http_client.aclose())


def test_library_items_and_catalog_details_expose_cover_and_progress(tmp_path: Path) -> None:
    app = create_app(config=_config(tmp_path / "media-projection.sqlite3"))
    with _client(app) as client:
        setup = client.post(
            "/api/v2/auth/setup",
            headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
            json={"display_name": "Projection Owner"},
        )
        assert setup.status_code == 201
        auth: dict[str, str] = {}

        media = client.post(
            "/api/v2/library/media",
            headers={**auth, "Idempotency-Key": "projection-media-1"},
            json={"title": "Projection Series", "media_type": "anime", "entity_kind": "series"},
        )
        assert media.status_code == 201
        media_id = media.json()["media_id"]

        item = client.post(
            "/api/v2/library/items",
            headers={**auth, "Idempotency-Key": "projection-item-1"},
            json={"media_id": media_id, "status": "in_progress", "tags": ["favorite"]},
        )
        assert item.status_code == 201
        library_item_id = item.json()["library_item_id"]

        progress = client.put(
            f"/api/v2/progress/{media_id}",
            headers={**auth, "Idempotency-Key": "projection-progress-1"},
            json={
                "kind": "episodic",
                "unit_kind": "episode",
                "payload": {"watched_count": 2, "total_units": 12},
                "expected_revision": 0,
            },
        )
        assert progress.status_code == 200

        library = client.get("/api/v2/library/items", headers=auth)
        assert library.status_code == 200
        row = library.json()["items"][0]
        assert row["media_id"] == media_id
        assert row["cover_url"] is None
        assert row["progress"] == {
            "kind": "episodic",
            "unit_kind": "episode",
            "current": 2,
            "total": 12,
        }

        detail = client.get(f"/api/v2/catalog/media/{media_id}", headers=auth)
        assert detail.status_code == 200
        detail_body = detail.json()
        assert detail_body["cover_url"] is None
        assert detail_body["library_item_id"] == library_item_id
        assert detail_body["library_item"]["library_item_id"] == library_item_id
        assert detail_body["library_item"]["progress"] == {
            "kind": "episodic",
            "unit_kind": "episode",
            "current": 2,
            "total": 12,
        }

        other = client.post(
            "/api/v2/library/media",
            headers={**auth, "Idempotency-Key": "projection-media-2"},
            json={"title": "No Cover", "media_type": "anime", "entity_kind": "work"},
        )
        assert other.status_code == 201
        other_detail = client.get(f"/api/v2/catalog/media/{other.json()['media_id']}", headers=auth)
        assert other_detail.status_code == 200
        assert other_detail.json()["cover_url"] is None
        assert other_detail.json()["library_item"] is None
        assert other_detail.json()["library_item_id"] is None


def test_library_item_pinned_round_trip_and_validation(tmp_path: Path) -> None:
    app = create_app(config=_config(tmp_path / "library-pinned.sqlite3"))
    with _client(app) as client:
        setup = client.post(
            "/api/v2/auth/setup",
            headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
            json={"display_name": "Pinned Owner"},
        )
        assert setup.status_code == 201
        auth: dict[str, str] = {}

        media = client.post(
            "/api/v2/library/media",
            headers={**auth, "Idempotency-Key": "pinned-media-1"},
            json={"title": "Pinned Series", "media_type": "anime", "entity_kind": "series"},
        )
        assert media.status_code == 201
        media_id = media.json()["media_id"]

        item = client.post(
            "/api/v2/library/items",
            headers={**auth, "Idempotency-Key": "pinned-item-1"},
            json={"media_id": media_id, "status": "planned"},
        )
        assert item.status_code == 201
        added = item.json()
        assert added["pinned"] is False
        library_item_id = added["library_item_id"]
        pinned_revision = added["revision"] + 1

        patched = client.patch(
            f"/api/v2/library/items/{library_item_id}",
            headers={"Idempotency-Key": "pinned-update-1"},
            json={"pinned": True, "expected_revision": added["revision"]},
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["pinned"] is True
        assert patched.json()["revision"] == pinned_revision

        replayed = client.patch(
            f"/api/v2/library/items/{library_item_id}",
            headers={"Idempotency-Key": "pinned-update-1"},
            json={"pinned": True, "expected_revision": added["revision"]},
        )
        assert replayed.status_code == 200, replayed.text
        assert replayed.json()["pinned"] is True
        assert replayed.json()["revision"] == pinned_revision

        library = client.get("/api/v2/library/items", headers=auth)
        assert library.status_code == 200
        row = next(
            entry
            for entry in library.json()["items"]
            if entry["library_item_id"] == library_item_id
        )
        assert row["pinned"] is True
        assert row["revision"] == pinned_revision

        detail = client.get(f"/api/v2/catalog/media/{media_id}", headers=auth)
        assert detail.status_code == 200
        assert detail.json()["library_item"]["pinned"] is True

        invalid = client.patch(
            f"/api/v2/library/items/{library_item_id}",
            headers={"Idempotency-Key": "pinned-update-invalid"},
            json={"pinned": "yes", "expected_revision": pinned_revision},
        )
        assert invalid.status_code == 400
        assert invalid.json()["error"]["code"] == "invalid_library_item"


def test_cover_backfill_endpoint_requires_auth_and_validates_limit(tmp_path: Path) -> None:
    app = create_app(config=_config(tmp_path / "backfill.sqlite3"))
    with _client(app) as client:
        anonymous = client.post("/api/v2/catalog/covers/backfill", json={"limit": 5})
        assert anonymous.status_code == 401
        assert anonymous.json()["error"]["code"] == "authentication_required"

        setup = client.post(
            "/api/v2/auth/setup",
            headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
            json={"display_name": "Local Owner"},
        )
        assert setup.status_code == 201
        auth: dict[str, str] = {}

        media = client.post(
            "/api/v2/library/media",
            headers={**auth, "Idempotency-Key": "backfill-media-1"},
            json={"title": "Local Only", "media_type": "anime", "entity_kind": "work"},
        )
        assert media.status_code == 201
        assert (
            client.post(
                "/api/v2/library/items",
                headers={**auth, "Idempotency-Key": "backfill-item-1"},
                json={"media_id": media.json()["media_id"], "status": "planned"},
            ).status_code
            == 201
        )

        result = client.post(
            "/api/v2/catalog/covers/backfill",
            headers=auth,
            json={"limit": 5},
        )
        assert result.status_code == 200
        assert result.json() == {"checked": 0, "refreshed": 0, "failed": 0, "remaining": 0}

        invalid = client.post(
            "/api/v2/catalog/covers/backfill",
            headers=auth,
            json={"limit": 0},
        )
        assert invalid.status_code == 400
        assert invalid.json()["error"]["code"] == "invalid_arguments"
