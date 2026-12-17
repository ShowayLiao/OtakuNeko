"""Projection of the deployment provider registry for MCP surfaces.

The provider management views are the only source of truth for media sources. The
HTTP console and the Media MCP ``otakuneko://media/providers`` resource are derived
from the same views, so a new source never requires a static list.
"""

from __future__ import annotations

from typing import Any

_MAX_ITEMS = 50
_MAX_DETAILS = 8

__all__ = [
    "data_sources_resource_payload",
    "provider_directory",
    "provider_views_directory",
]


def provider_directory(registry: Any) -> list[dict[str, Any]]:
    """Describe the enabled providers and sources for the read-only MCP directory."""

    directory: list[dict[str, Any]] = []
    for descriptor in registry.enabled_descriptors():
        sources = registry.enabled_sources(provider_ids=(descriptor.provider_id,))
        directory.append(
            {
                "provider": descriptor.provider_id,
                "version": descriptor.provider_version,
                "enabled": True,
                "capabilities": sorted(descriptor.capabilities),
                "sources": [
                    {
                        "source_id": source.source_id,
                        "label": source.label or source.source_id,
                        "kind": source.kind,
                        "capabilities": sorted(source.capabilities),
                        "priority": source.priority,
                        "default_ttl_seconds": source.default_ttl_seconds,
                    }
                    for source in sources
                ],
            }
        )
    return directory


_SOURCE_KIND_LABELS: dict[str, str] = {
    "local_archive": "内置离线数据集",
    "online_api": "在线数据源",
}
_AVAILABILITY_LABELS: dict[str, str] = {
    "available": "可用",
    "not_ready": "未就绪",
    "needs_configuration": "需要配置",
    "unavailable": "不可用",
    "error": "异常",
}


def provider_views_directory(manager: Any) -> list[dict[str, Any]]:
    """Project the managed provider views onto the page-resource item shape."""

    items: list[dict[str, Any]] = []
    for view in manager.list_providers():
        details = [
            {
                "label": "类型",
                "value": _SOURCE_KIND_LABELS.get(str(view["kind"]), str(view["kind"]))[:48],
            },
            {
                "label": "状态",
                "value": _AVAILABILITY_LABELS.get(
                    str(view["availability"]), str(view["availability"])
                )[:48],
            },
        ]
        resource = view.get("resource")
        if isinstance(resource, dict) and resource.get("version"):
            details.append({"label": "版本", "value": str(resource["version"])[:160]})
        item: dict[str, Any] = {
            "id": str(view["id"])[:128],
            "title": str(view["name"])[:120],
            "status": "enabled" if view.get("enabled") else "disabled",
            "details": details[:_MAX_DETAILS],
            "description": str(view.get("summary") or "")[:240],
        }
        detail_path = view.get("detail_path")
        if isinstance(detail_path, str) and detail_path:
            item["href"] = detail_path
        items.append(item)
    return items


def data_sources_resource_payload(manager: Any) -> dict[str, Any]:
    """Build the ``otakuneko://media/providers`` payload from provider management."""

    return {
        "schema_version": 1,
        "items": provider_views_directory(manager)[:_MAX_ITEMS],
    }
