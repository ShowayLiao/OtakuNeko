from __future__ import annotations

from pathlib import Path

from tests.backend.integration.test_http_media import _client, _config

from otakuneko_backend.http_api import create_app

PROVIDERS_PATH = "/api/v2/catalog/providers"


def _app(tmp_path: Path):
    return create_app(config=_config(tmp_path / "business.sqlite3"))


def _setup_owner(client) -> None:
    response = client.post(
        "/api/v2/auth/setup",
        headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
        json={"display_name": "Synthetic Owner"},
    )
    assert response.status_code == 201, response.text


def test_providers_api_lists_registered_sources_with_real_state(tmp_path: Path) -> None:
    app = _app(tmp_path)
    with _client(app) as client:
        _setup_owner(client)
        response = client.get(PROVIDERS_PATH)
        assert response.status_code == 200, response.text
        items = response.json()["items"]
        # Every registered source is listed, even while the deployment default
        # disables it: registered != enabled. Online sources come first (by
        # priority), and the offline archive is projected last.
        assert [item["id"] for item in items] == [
            "bangumi.public",
            "tmdb.api",
            "bangumi.account",
            "bangumi.archive",
        ]
        archive = items[-1]
        assert archive["builtin"] is True
        assert archive["kind"] == "local_archive"
        assert archive["availability"] == "disabled"
        assert archive["available_actions"] == []
        # A schema-bearing source always exposes ``apply`` so its configuration
        # (e.g. archive URL) can be prepared before the source is enabled.
        assert archive["actions"] == ["enable", "apply"]
        assert archive["registered"] is True
        assert archive["enabled"] is False

        online = items[0]
        assert online["id"] == "bangumi.public"
        assert online["provider_id"] == "bangumi"
        assert online["source_id"] == "bangumi.public"
        assert online["enabled"] is False
        assert online["availability"] == "disabled"

        # The read-only TMDB source is registered but deployment-locked unless
        # OTAKUNEKO_TMDB_READ_ALLOWED is set; its token field is write-only.
        tmdb = items[1]
        assert tmdb["id"] == "tmdb.api"
        assert tmdb["provider_id"] == "tmdb"
        assert tmdb["name"] == "TMDB API"
        assert tmdb["enabled"] is False
        assert tmdb["availability"] == "disabled"
        assert tmdb["credential_configured"] is False
        assert "apply" in tmdb["actions"]
        schema = {field["key"]: field for field in tmdb["configuration_schema"]}
        assert schema["access_token"]["secret"] is True
        assert "value" not in schema["access_token"]
        assert schema["language"]["default"] == "zh-CN"

        detail = client.get(f"{PROVIDERS_PATH}/bangumi.archive")
        assert detail.status_code == 200
        assert detail.json()["name"] == "Bangumi Archive"

        configuration = client.get(f"{PROVIDERS_PATH}/bangumi.archive/configuration")
        assert configuration.status_code == 200
        config = configuration.json()["configuration"]
        assert config["type"] == "archive_resource"
        assert config["actions"] == []
        assert config["revision"] == 0

        missing = client.get(f"{PROVIDERS_PATH}/missing.provider")
        assert missing.status_code == 404
        assert missing.json()["error"]["code"] == "not_found"


def test_provider_actions_are_validated(tmp_path: Path) -> None:
    app = _app(tmp_path)
    with _client(app) as client:
        _setup_owner(client)

        import_action = client.post(f"{PROVIDERS_PATH}/bangumi.archive/actions/import", json={})
        assert import_action.status_code == 409
        assert import_action.json()["error"]["code"] == "action_unavailable"

        unknown_field = client.post(
            f"{PROVIDERS_PATH}/bangumi.archive/actions/download",
            json={"archive_path": "/tmp/evil.zip"},
        )
        assert unknown_field.status_code == 400
        assert unknown_field.json()["error"]["code"] == "invalid_request"

        bad_content_type = client.post(
            f"{PROVIDERS_PATH}/bangumi.archive/actions/download",
            content=b'{"version":"v1"}',
            headers={"content-type": "text/plain"},
        )
        assert bad_content_type.status_code == 400


def test_dataset_and_provider_routes_share_trusted_owner_context(tmp_path: Path) -> None:
    app = _app(tmp_path)
    with _client(app) as client:
        _setup_owner(client)
        sources = client.get("/api/v2/catalog/sources")
        assert sources.status_code == 200, sources.text
        assert sources.json()["sources"][0]["source_id"] == "bangumi.archive"

        providers = client.get(PROVIDERS_PATH)
        assert providers.status_code == 200, providers.text
        assert "registered_servers" not in providers.json()

        directory = client.get("/api/v2/mcp/servers")
        assert directory.status_code == 200
        payload = directory.json()
        assert payload["dynamic_registration"]["available"] is True
        assert payload["registered_servers"] == []
