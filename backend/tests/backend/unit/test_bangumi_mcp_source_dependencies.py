from __future__ import annotations

from types import SimpleNamespace

from otakuneko_backend.http_api import _bangumi_mcp_source_dependencies


class _ProviderManager:
    def __init__(self, views: list[dict]) -> None:
        self._views = views

    def list_providers(self) -> list[dict]:
        return list(self._views)


def _services(views: list[dict]) -> SimpleNamespace:
    return SimpleNamespace(provider_manager=_ProviderManager(views))


def _view(
    source_id: str,
    *,
    enabled: bool,
    availability: str,
    capabilities: tuple[str, ...] = ("lookup_search", "lookup_detail"),
    version: str | None = None,
) -> dict:
    return {
        "provider_id": "bangumi",
        "source_id": source_id,
        "source_name": "公开 API" if source_id == "bangumi.public" else "Archive",
        "registered": True,
        "enabled": enabled,
        "availability": availability,
        "capabilities": capabilities,
        "detail_path": f"/console/settings/data-sources/{source_id}",
        "resource": {"version": version} if version is not None else {},
    }


def test_archive_only_does_not_claim_the_online_tools_are_available() -> None:
    dependencies = _bangumi_mcp_source_dependencies(
        _services(
            [
                _view("bangumi.public", enabled=False, availability="disabled"),
                _view(
                    "bangumi.archive",
                    enabled=True,
                    availability="available",
                    version="2026-11-20",
                ),
            ]
        )
    )

    assert [source["source_id"] for source in dependencies["sources"]] == [
        "bangumi.public",
        "bangumi.archive",
    ]
    public, archive = dependencies["sources"]
    assert public["available"] is False
    assert public["reason"] == "source_disabled"
    assert archive["available"] is True
    assert archive["version"] == "2026-11-20"

    tools = {tool["tool_name"]: tool for tool in dependencies["tools"]}
    # The two migrated tools are online REST and Community HTML; Archive offline
    # search goes through the Bangumi Business API, not the MCP tool directory.
    for tool_name in ("bangumi_api", "bangumi_reviews"):
        assert tools[tool_name]["source_ids"] == ["bangumi.public"]
        assert tools[tool_name]["available_source_ids"] == []
        assert tools[tool_name]["availability"] == "unavailable"


def test_public_source_keeps_both_tools_available() -> None:
    dependencies = _bangumi_mcp_source_dependencies(
        _services(
            [
                _view("bangumi.public", enabled=True, availability="available"),
                _view(
                    "bangumi.archive",
                    enabled=True,
                    availability="available",
                    version="2026-11-20",
                ),
            ]
        )
    )

    for tool in dependencies["tools"]:
        assert tool["available_source_ids"] == ["bangumi.public"]
        assert tool["availability"] == "available"


def test_unregistered_provider_reports_sources_and_tools_as_unavailable() -> None:
    dependencies = _bangumi_mcp_source_dependencies(_services([]))

    assert dependencies["provider_id"] == "bangumi"
    assert [source["status"] for source in dependencies["sources"]] == [
        "unregistered",
        "unregistered",
    ]
    assert all(source["reason"] == "provider_not_registered" for source in dependencies["sources"])
    assert all(tool["availability"] == "unavailable" for tool in dependencies["tools"])
