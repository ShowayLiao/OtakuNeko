from __future__ import annotations

import json
from types import SimpleNamespace

from harness_adapters.business.manifest import parse_resource_list
from otakuneko_backend.provider_directory import (
    data_sources_resource_payload,
    provider_directory,
    provider_views_directory,
)


class _Registry:
    def __init__(self, descriptors, sources) -> None:
        self._descriptors = tuple(descriptors)
        self._sources = tuple(sources)

    def enabled_descriptors(self):
        return self._descriptors

    def enabled_sources(self, *, provider_ids):
        return tuple(source for source in self._sources if source.provider_id in provider_ids)


def _descriptor(provider_id: str, version: str = "1.0.0"):
    return SimpleNamespace(
        provider_id=provider_id,
        provider_version=version,
        capabilities=frozenset({"catalog.read"}),
    )


def _source(provider_id: str, source_id: str, kind: str = "remote_api"):
    return SimpleNamespace(
        provider_id=provider_id,
        source_id=source_id,
        label=source_id,
        kind=kind,
        capabilities=frozenset({"catalog.read"}),
        priority=10,
        default_ttl_seconds=300,
    )


def _registry(*providers: str) -> _Registry:
    descriptors = [_descriptor(provider) for provider in providers]
    sources = [_source(provider, f"{provider}.api") for provider in providers]
    return _Registry(descriptors, sources)


def test_provider_directory_projects_the_registry() -> None:
    directory = provider_directory(_registry("bangumi"))

    assert [entry["provider"] for entry in directory] == ["bangumi"]
    assert directory[0]["version"] == "1.0.0"
    assert directory[0]["enabled"] is True
    assert [source["source_id"] for source in directory[0]["sources"]] == ["bangumi.api"]


class _Manager:
    def __init__(self, views) -> None:
        self._views = list(views)

    def list_providers(self):
        return list(self._views)


def _archive_view(status: str = "not_ready", *, version=None) -> dict:
    return {
        "id": "bangumi.archive",
        "name": "Bangumi Archive",
        "kind": "local_archive",
        "builtin": True,
        "registered": True,
        "enabled": True,
        "configured": True,
        "availability": status,
        "summary": "下载并导入后可用于本地作品检索。",
        "capabilities": ["dataset_manage", "local_search"],
        "available_actions": ["download"],
        "resource": {"installed": version is not None, "imported": False, "version": version},
        "job": None,
        "detail_path": "/console/integrations/sources/bangumi.archive",
    }


def test_provider_views_directory_projects_managed_views() -> None:
    payload = data_sources_resource_payload(_Manager([_archive_view("available", version="v1")]))

    parsed = parse_resource_list(json.dumps(payload, ensure_ascii=False))
    item = parsed.items[0]
    assert item.id == "bangumi.archive"
    assert item.title == "Bangumi Archive"
    assert item.status == "enabled"
    assert item.href == "/console/integrations/sources/bangumi.archive"
    labels = {detail.label: detail.value for detail in item.details}
    assert labels["类型"] == "内置离线数据集"
    assert labels["状态"] == "可用"
    assert labels["版本"] == "v1"


def test_provider_views_directory_disables_unknown_providers() -> None:
    views = [_archive_view("not_ready")]
    views.append(
        {
            "id": "online",
            "name": "Online API",
            "kind": "online_api",
            "builtin": False,
            "registered": True,
            "enabled": False,
            "configured": False,
            "availability": "needs_configuration",
            "summary": "在线数据源",
            "capabilities": ["lookup_search"],
            "available_actions": [],
            "resource": None,
            "job": None,
            "detail_path": "/console/integrations/sources/online",
        }
    )
    directory = provider_views_directory(_Manager(views))

    assert [item["id"] for item in directory] == ["bangumi.archive", "online"]
    assert directory[1]["status"] == "disabled"
    details = {detail["label"]: detail["value"] for detail in directory[1]["details"]}
    assert details["类型"] == "在线数据源"
    assert details["状态"] == "需要配置"
