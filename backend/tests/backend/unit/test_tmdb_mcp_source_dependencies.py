"""Unit tests for the TMDB MCP Source projection and per-owner default grant."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from otakuneko_backend.http_api import (
    _agent_mcp_service_settings,
    _tmdb_mcp_source_dependencies,
)

_ATTRIBUTION = "This product uses the TMDB API but is not endorsed or certified by TMDB."


def _view(**overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "source_id": "tmdb.api",
        "provider_id": "tmdb",
        "name": "TMDB API",
        "source_name": "TMDB API",
        "registered": True,
        "enabled": True,
        "availability": "available",
        "credential_configured": True,
        "capabilities": ["lookup_search", "lookup_detail"],
        "detail_path": "/console/settings/data-sources/tmdb.api",
    }
    values.update(overrides)
    return values


def _services(*views: dict[str, Any], settings_value: Any = None) -> SimpleNamespace:
    class _Settings:
        def get_for_authorization(self, _context: Any, _key: str) -> Any:
            return settings_value

    return SimpleNamespace(
        provider_manager=SimpleNamespace(list_providers=lambda: list(views)),
        settings=_Settings(),
    )


def test_tmdb_source_dependency_reports_available_read_tools() -> None:
    payload = _tmdb_mcp_source_dependencies(_services(_view()))

    assert payload["provider_id"] == "tmdb"
    assert payload["provider_name"] == "TMDB"
    assert payload["attribution_text"] == _ATTRIBUTION

    [source] = payload["sources"]
    assert source["source_id"] == "tmdb.api"
    assert source["registered"] is True
    assert source["enabled"] is True
    assert source["available"] is True
    assert source["status"] == "available"
    assert source["reason"] is None
    assert source["detail_path"] == "/console/settings/data-sources/tmdb.api"
    assert source["attribution_text"] == _ATTRIBUTION
    assert source["capabilities"] == ["lookup_search", "lookup_detail"]

    assert [tool["tool_name"] for tool in payload["tools"]] == [
        "tmdb_search",
        "tmdb_discover",
        "tmdb_get_work",
        "tmdb_get_season",
        "tmdb_get_episode",
    ]
    for tool in payload["tools"]:
        assert tool["source_ids"] == ["tmdb.api"]
        assert tool["available_source_ids"] == ["tmdb.api"]
        assert tool["availability"] == "available"


def test_tmdb_source_dependency_maps_disabled_and_unconfigured_states() -> None:
    disabled = _tmdb_mcp_source_dependencies(
        _services(_view(enabled=False, availability="disabled"))
    )["sources"][0]
    assert disabled["available"] is False
    assert disabled["reason"] == "source_disabled"
    assert disabled["status"] == "disabled"

    unconfigured = _tmdb_mcp_source_dependencies(
        _services(
            _view(
                enabled=True,
                availability="needs_configuration",
                credential_configured=False,
            )
        )
    )["sources"][0]
    assert unconfigured["available"] is False
    assert unconfigured["reason"] == "source_needs_configuration"

    payload = _tmdb_mcp_source_dependencies(
        _services(
            _view(
                enabled=True,
                availability="needs_configuration",
                credential_configured=False,
            )
        )
    )
    assert all(tool["available_source_ids"] == [] for tool in payload["tools"])
    assert {tool["availability"] for tool in payload["tools"]} == {"unavailable"}


def test_tmdb_source_dependency_reports_unregistered_provider() -> None:
    payload = _tmdb_mcp_source_dependencies(_services())

    [source] = payload["sources"]
    assert source["registered"] is False
    assert source["enabled"] is False
    assert source["available"] is False
    assert source["status"] == "unregistered"
    assert source["reason"] == "provider_not_registered"
    assert source["attribution_text"] == _ATTRIBUTION
    assert all(tool["availability"] == "unavailable" for tool in payload["tools"])


def test_tmdb_owner_grant_defaults_to_disabled_and_legacy_surfaces_stay_enabled() -> None:
    # Stored settings written before TMDB existed carry no TMDB key at all.
    settings = _agent_mcp_service_settings(
        _services(settings_value={"otakuneko-media": True, "otakuneko-bangumi": False}),
        SimpleNamespace(),  # type: ignore[arg-type]
    )

    assert settings["otakuneko-media"] is True
    assert settings["otakuneko-bangumi"] is False
    assert settings["otakuneko-personal"] is True
    assert settings["otakuneko-tmdb"] is False

    explicit = _agent_mcp_service_settings(
        _services(settings_value={"otakuneko-tmdb": True, "otakuneko-media": False}),
        SimpleNamespace(),  # type: ignore[arg-type]
    )
    assert explicit["otakuneko-tmdb"] is True
    assert explicit["otakuneko-media"] is False

    missing = _agent_mcp_service_settings(
        _services(settings_value=None),
        SimpleNamespace(),  # type: ignore[arg-type]
    )
    assert all(enabled is False for enabled in missing.values())
