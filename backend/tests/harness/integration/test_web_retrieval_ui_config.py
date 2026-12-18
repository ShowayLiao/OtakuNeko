"""WEB-R1 §11.6: GUI configuration projection for web retrieval.

The settings page and the chat composer both read one read-only projection
(``schema_version`` 2.0). These tests pin its fail-closed defaults, its
owner-managed deployment facts, its reason codes, and its promise that no
provider secret or endpoint ever reaches the GUI.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from otakuneko_backend.config import BackendConfig
from otakuneko_backend.web_retrieval_access import (
    WEB_RETRIEVAL_API_KEY_ENV,
    WEB_RETRIEVAL_DISABLED_CODE,
    WEB_RETRIEVAL_NOT_AUTHORIZED_CODE,
    WEB_RETRIEVAL_PAUSED_CODE,
    WEB_RETRIEVAL_UNCONFIGURED_CODE,
    web_retrieval_settings_view,
)
from otakuneko_backend.web_retrieval_deployment import (
    WebRetrievalDeploymentService,
    load_web_retrieval_cipher,
    web_retrieval_owner,
)
from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_infrastructure.repository_sets import SqliteRepositorySet
from otakuneko_services.contracts import ServiceError
from otakuneko_services.settings import SETTING_DEFAULTS, _validate

_USER = "user-1"
_DEPLOYMENT_KEYS = {
    "available",
    "unavailable_reason",
    "feature_enabled",
    "owner_managed",
    "configured",
    "key_configured",
    "enabled",
    "paused",
    "revision",
    "updated_at",
    "parameters",
    "parameter_limits",
    "max_calls_per_run",
    "max_fetch_urls_per_run",
    "max_search_results",
    "last_outcome",
    "billed_principal",
    "estimated_unit_price",
    "credential_storage",
}
_PARAMETER_LIMITS = {
    "max_calls_per_run": {"min": 1, "max": 8},
    "max_fetch_urls_per_run": {"min": 1, "max": 4},
    "default_search_results": {"min": 1, "max": 10},
    "search_timeout_seconds": {"min": 1, "max": 30},
    "fetch_timeout_seconds": {"min": 1, "max": 30},
    "max_response_bytes": {"min": 1024, "max": 1048576},
}


def _config(tmp_path: Path, **overrides: Any) -> BackendConfig:
    values: dict[str, Any] = {
        "database_backend": "sqlite",
        "sqlite_path": tmp_path / "business.sqlite3",
        "postgres_dsn": None,
        "local_setup_secret": None,
        "trusted_issuers": frozenset(),
        "allow_remote_registration": False,
        "agent_data_dir": tmp_path / "browser-agent",
    }
    values.update(overrides)
    return BackendConfig(**values)


def _deployment(
    config: BackendConfig,
) -> tuple[WebRetrievalDeploymentService, Any]:
    database = SqliteDatabase(config.sqlite_path)
    SqliteRepositorySet(database).migrate()
    service = WebRetrievalDeploymentService(
        database,
        cipher_factory=lambda: load_web_retrieval_cipher(config.agent_data_dir),
    )
    owner = web_retrieval_owner(
        tenant_id="local",
        principal_id=_USER,
        principal_kind="user",
        authorization_subject_ref=None,
        delegation_ref=None,
    )
    return service, owner


def test_settings_defaults_keep_the_legacy_keys_but_the_view_has_no_preferences() -> None:
    assert SETTING_DEFAULTS["web_retrieval"] == {
        "allow_paid_calls": False,
        "confirm_each_call": True,
    }


def test_settings_validation_accepts_only_the_two_booleans() -> None:
    _validate("web_retrieval", {"allow_paid_calls": True, "confirm_each_call": False})
    for invalid in (
        {"allow_paid_calls": True},
        {"allow_paid_calls": True, "confirm_each_call": True, "extra": True},
        {"allow_paid_calls": 1, "confirm_each_call": True},
        {"allow_paid_calls": True, "confirm_each_call": "false"},
        [],
    ):
        with pytest.raises(ServiceError, match="invalid_setting"):
            _validate("web_retrieval", invalid)


def test_create_app_uses_injected_web_retrieval_agent_dependencies(tmp_path: Path) -> None:
    from otakuneko_backend.http_api import create_app
    from otakuneko_backend.web_retrieval_settings import WebRetrievalAgentDependencies

    factories: list[Any] = []

    async def project(run_id: str) -> Any:
        return {"run_id": run_id, "citations": []}

    def factory(journal_getter: Any) -> Any:
        factories.append(journal_getter)
        return project

    dependencies = WebRetrievalAgentDependencies(citation_projector_factory=factory)
    app = create_app(
        config=_config(
            tmp_path,
            http_cursor_secret="harness-test-cursor-secret-32-bytes",
        ),
        web_retrieval_agent_dependencies=dependencies,
    )
    assert app is not None
    assert len(factories) == 1
    assert callable(factories[0])


def test_disabled_feature_projects_closed_facts_without_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(WEB_RETRIEVAL_API_KEY_ENV, "secret-provider-key")
    config = _config(tmp_path, web_retrieval_allowed=False)

    view = web_retrieval_settings_view(config, principal_id=_USER)

    assert view["schema_version"] == "2.0"
    deployment = view["deployment"]
    assert set(deployment) == _DEPLOYMENT_KEYS
    assert "preferences" not in view
    assert deployment["available"] is False
    assert deployment["unavailable_reason"] == WEB_RETRIEVAL_DISABLED_CODE
    assert deployment["feature_enabled"] is False
    assert deployment["owner_managed"] is False
    assert deployment["configured"] is False
    assert deployment["key_configured"] is False
    assert deployment["enabled"] is False
    assert deployment["paused"] is False
    assert deployment["revision"] is None
    assert deployment["updated_at"] is None
    assert deployment["credential_storage"] == "encrypted_local"
    assert deployment["parameters"] == {
        "max_calls_per_run": 5,
        "max_fetch_urls_per_run": 4,
        "default_search_results": 5,
        "search_timeout_seconds": 10,
        "fetch_timeout_seconds": 20,
        "max_response_bytes": 524288,
    }
    assert deployment["parameter_limits"] == _PARAMETER_LIMITS
    assert deployment["max_search_results"] == 10
    serialized = json.dumps(view)
    assert "secret-provider-key" not in serialized
    assert "http" not in serialized.lower()


def test_reason_codes_follow_configuration_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(WEB_RETRIEVAL_API_KEY_ENV, raising=False)
    restricted = {"web_retrieval_allowed": True, "web_retrieval_principals": frozenset({_USER})}

    unconfigured = web_retrieval_settings_view(_config(tmp_path, **restricted), principal_id=_USER)
    deployment = unconfigured["deployment"]
    assert deployment["unavailable_reason"] == WEB_RETRIEVAL_UNCONFIGURED_CODE
    assert deployment["feature_enabled"] is True
    assert deployment["owner_managed"] is False
    assert deployment["configured"] is False
    assert deployment["key_configured"] is False
    assert deployment["enabled"] is False

    monkeypatch.setenv(WEB_RETRIEVAL_API_KEY_ENV, "secret-provider-key")
    not_authorized = web_retrieval_settings_view(
        _config(
            tmp_path,
            web_retrieval_allowed=True,
            web_retrieval_principals=frozenset({"someone-else"}),
        ),
        principal_id=_USER,
    )
    assert not_authorized["deployment"]["unavailable_reason"] == WEB_RETRIEVAL_NOT_AUTHORIZED_CODE

    legacy_available = web_retrieval_settings_view(
        _config(tmp_path, **restricted, web_retrieval_max_calls_per_run=3),
        principal_id=_USER,
    )
    deployment = legacy_available["deployment"]
    assert deployment["available"] is True
    assert deployment["unavailable_reason"] is None
    assert deployment["key_configured"] is False
    assert deployment["enabled"] is False
    assert deployment["max_calls_per_run"] == 3
    assert deployment["billed_principal"] == "deployment_owner"
    assert deployment["estimated_unit_price"] is None


def test_owner_managed_deployment_projects_configured_paused_and_restored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(WEB_RETRIEVAL_API_KEY_ENV, raising=False)
    config = _config(tmp_path, web_retrieval_allowed=True)
    service, owner = _deployment(config)

    before = web_retrieval_settings_view(config, principal_id=_USER, service=service)
    deployment = before["deployment"]
    assert deployment["owner_managed"] is True
    assert deployment["available"] is False
    assert deployment["unavailable_reason"] == WEB_RETRIEVAL_UNCONFIGURED_CODE
    assert deployment["configured"] is False

    snapshot = service.configure(
        owner,
        action="save",
        api_key="sk-test-provider-key-123456",
        parameters={"max_calls_per_run": 3, "default_search_results": 4},
        expected_revision=0,
    )
    assert snapshot.revision == 1
    assert snapshot.enabled is True

    configured = web_retrieval_settings_view(config, principal_id=_USER, service=service)
    deployment = configured["deployment"]
    assert deployment["available"] is True
    assert deployment["unavailable_reason"] is None
    assert deployment["configured"] is True
    assert deployment["key_configured"] is True
    assert deployment["enabled"] is True
    assert deployment["paused"] is False
    assert deployment["revision"] == 1
    assert deployment["updated_at"] is not None
    assert deployment["parameters"]["max_calls_per_run"] == 3
    assert deployment["parameters"]["default_search_results"] == 4
    assert deployment["max_calls_per_run"] == 3
    serialized = json.dumps(configured)
    assert "sk-test-provider-key-123456" not in serialized
    assert "http" not in serialized.lower()

    paused = service.configure(owner, action="pause", expected_revision=1)
    assert paused.enabled is False
    paused_view = web_retrieval_settings_view(config, principal_id=_USER, service=service)
    deployment = paused_view["deployment"]
    assert deployment["available"] is False
    assert deployment["unavailable_reason"] == WEB_RETRIEVAL_PAUSED_CODE
    assert deployment["enabled"] is False
    assert deployment["paused"] is True
    assert deployment["key_configured"] is True
    assert deployment["revision"] == 2

    restored = service.configure(owner, action="resume", expected_revision=2)
    assert restored.enabled is True
    restored_view = web_retrieval_settings_view(config, principal_id=_USER, service=service)
    deployment = restored_view["deployment"]
    assert deployment["available"] is True
    assert deployment["paused"] is False
    assert deployment["revision"] == 3


def test_deployment_display_facts_come_from_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(WEB_RETRIEVAL_API_KEY_ENV, "secret-provider-key")
    config = _config(
        tmp_path,
        web_retrieval_allowed=True,
        web_retrieval_principals=frozenset({_USER}),
        web_retrieval_billed_principal="account:ops",
        web_retrieval_estimated_unit_price="0.02 CNY / call",
    )

    view = web_retrieval_settings_view(config, principal_id=_USER)

    assert view["schema_version"] == "2.0"
    assert view["deployment"]["billed_principal"] == "account:ops"
    assert view["deployment"]["estimated_unit_price"] == "0.02 CNY / call"
    assert "preferences" not in view
