from __future__ import annotations

from pathlib import Path

from starlette.testclient import TestClient
from tests.backend.integration.test_http_media import _client, _config

from otakuneko_backend.features import DATA_SOURCES_FEATURE_ID, FEATURE_API_PATH
from otakuneko_backend.http_api import create_app

PROVIDERS_PATH = "/api/v2/catalog/providers"
DATASETS_PATH = "/api/v2/catalog/datasets"
HEALTH_PATH = "/healthz"


def _app(
    tmp_path: Path,
    *,
    enable_data_sources: bool = True,
    database_name: str = "business.sqlite3",
):
    return create_app(
        config=_config(tmp_path / database_name),
        enable_data_sources=enable_data_sources,
    )


def _setup_owner(client: TestClient) -> None:
    response = client.post(
        "/api/v2/auth/setup",
        headers={"X-Local-Setup-Secret": "test-only-setup-secret"},
        json={"display_name": "Synthetic Owner"},
    )
    assert response.status_code == 201, response.text


def _features(client: TestClient) -> list[dict[str, object]]:
    response = client.get(FEATURE_API_PATH)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()["features"]


def test_features_api_requires_authentication_for_a_private_feature(tmp_path: Path) -> None:
    with _client(_app(tmp_path)) as client:
        assert _features(client) == [
            {
                "id": DATA_SOURCES_FEATURE_ID,
                "version": 1,
                "access": "authentication_required",
            }
        ]


def test_features_api_reports_available_after_local_owner_login(tmp_path: Path) -> None:
    with _client(_app(tmp_path)) as client:
        _setup_owner(client)

        assert _features(client) == [
            {"id": DATA_SOURCES_FEATURE_ID, "version": 1, "access": "available"}
        ]


def test_features_api_is_public_and_does_not_bypass_provider_authorization(
    tmp_path: Path,
) -> None:
    with _client(_app(tmp_path)) as client:
        # Discovery needs no session: it advertises ids and coarse access only.
        assert client.get(FEATURE_API_PATH).status_code == 200

        # The real business route still enforces its own authentication.
        providers = client.get(PROVIDERS_PATH)
        assert providers.status_code == 401
        assert providers.json()["error"]["code"] == "authentication_required"


def test_features_api_treats_invalid_session_as_anonymous(tmp_path: Path) -> None:
    with _client(_app(tmp_path)) as client:
        client.cookies.set("otakuneko_session", "not-a-valid-session")
        features = _features(client)
        assert [feature["access"] for feature in features] == ["authentication_required"]


def test_disabling_data_sources_removes_feature_and_routes(tmp_path: Path) -> None:
    with _client(_app(tmp_path, enable_data_sources=False)) as client:
        assert _features(client) == []

        # The module's HTTP surface is absent, not merely hidden.
        assert client.get(PROVIDERS_PATH).status_code == 404
        assert client.get(DATASETS_PATH).status_code == 404


def test_feature_existence_ignores_provider_runtime_state(tmp_path: Path) -> None:
    # The test deployment default disables Bangumi and has no credentials,
    # downloaded archive or reachable external API.  The assembled module must
    # still be advertised (available for the owner) and providers still listed.
    with _client(_app(tmp_path)) as client:
        _setup_owner(client)

        items = client.get(PROVIDERS_PATH).json()["items"]
        assert [item["id"] for item in items] == [
            "bangumi.public",
            "tmdb.api",
            "bangumi.account",
            "bangumi.archive",
        ]

        assert _features(client) == [
            {"id": DATA_SOURCES_FEATURE_ID, "version": 1, "access": "available"}
        ]


def test_app_exposes_feature_registry_on_state(tmp_path: Path) -> None:
    enabled_app = _app(tmp_path)
    assert enabled_app.state.features.has(DATA_SOURCES_FEATURE_ID)

    disabled_app = _app(tmp_path, enable_data_sources=False, database_name="disabled.sqlite3")
    assert disabled_app.state.features.has(DATA_SOURCES_FEATURE_ID) is False


def test_health_is_anonymous_and_exposes_stable_instance_id(tmp_path: Path) -> None:
    app = _app(tmp_path)
    with _client(app) as client:
        first = client.get(HEALTH_PATH)
        second = client.get(HEALTH_PATH)

        assert first.status_code == 200, first.text
        assert first.headers["cache-control"] == "no-store"
        assert first.json()["status"] == "ok"
        instance_id = first.json()["instance_id"]
        assert isinstance(instance_id, str) and instance_id
        assert second.json()["instance_id"] == instance_id
        assert app.state.instance_id == instance_id
        # No user identity or configuration is leaked by the liveness probe.
        assert set(first.json()) == {"status", "instance_id"}


def test_restarting_the_app_changes_the_instance_id(tmp_path: Path) -> None:
    first_app = _app(tmp_path)
    second_app = _app(tmp_path, database_name="restarted.sqlite3")
    with _client(first_app) as first_client, _client(second_app) as second_client:
        assert (
            first_client.get(HEALTH_PATH).json()["instance_id"]
            != second_client.get(HEALTH_PATH).json()["instance_id"]
        )


def test_data_sources_assembly_is_independent_of_other_business_routes(
    tmp_path: Path,
) -> None:
    # Disabling the optional data-source module must not unmount the rest of the
    # business HTTP surface, and the feature registry must stay queryable.
    with _client(_app(tmp_path, enable_data_sources=False)) as client:
        assert client.get("/api/v2/me").status_code == 401
        _setup_owner(client)
        assert client.get("/api/v2/me").status_code == 200
        assert _features(client) == []


def test_features_api_exposes_local_deployment_capabilities(tmp_path: Path) -> None:
    with _client(_app(tmp_path)) as client:
        payload = client.get(FEATURE_API_PATH).json()
        assert payload["deployment_mode"] == "local_single_user"
        assert payload["trial_model"] == {"available": False, "paused": False}
        assert payload["bangumi_sync"] == {"available": False}
        assert payload["personal_background_learning"] == {"available": True}
        assert payload["mcp_dynamic_registration"] == {"available": True}
        assert payload["web_retrieval"] == {
            "available": False,
            "billing_mode": "user_self_billed",
        }
        assert payload["conversation_retention_days"] == 0


def test_features_api_exposes_cloud_capabilities_and_trial_pause(tmp_path: Path) -> None:
    import json
    from dataclasses import replace

    origin = "https://app.example.com"
    proxy_secret = "synthetic-cloud-proxy-secret-with-at-least-32-bytes"
    invite_secret = "0123456789abcdef0123456789abcdef"
    profile = {
        "profile_id": "deepseek_chat",
        "display_name": "Trial DeepSeek",
        "model_name": "deepseek-chat",
        "endpoint": "https://api.deepseek.com/chat/completions",
        "upstream_api_key": "sk-features-test-canary",
        "cache_hit_micro_per_1m": 100000,
        "cache_miss_micro_per_1m": 200000,
        "output_micro_per_1m": 300000,
        "max_output_tokens": 4096,
    }
    config = replace(
        _config(tmp_path / "cloud.sqlite3"),
        deployment_mode="server_multi_user",
        allow_remote_registration=True,
        public_origin=origin,
        reverse_proxy_secret=proxy_secret,
        local_setup_secret=None,
        bangumi_enabled=True,
        personal_background_learning_enabled=False,
        mcp_dynamic_registration_enabled=False,
        conversation_retention_days=14,
        trial_enabled=True,
        trial_profiles_json=json.dumps({"deepseek_chat": profile}),
        invite_token_secret=invite_secret,
    )
    app = create_app(config=config)
    with TestClient(
        app,
        base_url=origin,
        headers={"Origin": origin, "X-Otakuneko-Proxy-Secret": proxy_secret},
    ) as client:
        payload = client.get(FEATURE_API_PATH).json()
        assert payload["deployment_mode"] == "server_multi_user"
        assert payload["trial_model"] == {"available": True, "paused": False}
        assert payload["bangumi_sync"] == {"available": True}
        assert payload["personal_background_learning"] == {"available": False}
        assert payload["mcp_dynamic_registration"] == {"available": False}
        assert payload["conversation_retention_days"] == 14
        assert "sk-features-test-canary" not in json.dumps(payload)

        app.state.backend_services.trial.pause()
        paused = client.get(FEATURE_API_PATH).json()
        assert paused["trial_model"] == {"available": True, "paused": True}
