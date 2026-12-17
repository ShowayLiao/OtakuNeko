"""OtakuNeko's own self-description for the built-in Media MCP server.

The Media MCP advertises its identity through the standard MCP ``initialize``
response (name/title/description/version) and its optional page extension
through the ``otakuneko://ui/manifest`` resource. Nothing here describes another
server, and no page structure is decided by the frontend.
"""

from __future__ import annotations

from typing import Any

MEDIA_MCP_SERVER_ID = "otakuneko-media"
MEDIA_MCP_NAME = "otakuneko-media"
MEDIA_MCP_TITLE = "Media MCP"
MEDIA_MCP_DESCRIPTION = "OtakuNeko 本地媒体业务 MCP：查询本地目录、读取个人收藏、放送与进度信息。"
MEDIA_MCP_VERSION = "0.2.0"
MEDIA_MCP_ICON = "/icons/media-mcp.svg"

MEDIA_PROVIDERS_URI = "otakuneko://media/providers"
PAGE_MANIFEST_URI = "otakuneko://ui/manifest"

BANGUMI_MCP_SERVER_ID = "otakuneko-bangumi"
BANGUMI_MCP_NAME = "otakuneko-bangumi"
BANGUMI_MCP_TITLE = "Bangumi MCP"
BANGUMI_MCP_DESCRIPTION = (
    "Bangumi 原生只读能力 MCP：公开 REST、社区评价，以及显式选择的在线或 Archive 查询。"
)
BANGUMI_MCP_VERSION = "1.0.0"
BANGUMI_MCP_ICON = "/icons/bangumi-mcp.svg"

TMDB_MCP_SERVER_ID = "otakuneko-tmdb"
TMDB_MCP_NAME = "otakuneko-tmdb"
TMDB_MCP_TITLE = "TMDB MCP"
TMDB_MCP_DESCRIPTION = (
    "TMDB 只读能力 MCP：检索电影与剧集，读取作品、季与单集信息；"
    "仅部署显式许可时可用，数据来自外部第三方 TMDB。"
)
TMDB_MCP_VERSION = "1.0.0"
TMDB_MCP_ICON = "/icons/tmdb-mcp.svg"

__all__ = [
    "BANGUMI_MCP_DESCRIPTION",
    "BANGUMI_MCP_ICON",
    "BANGUMI_MCP_NAME",
    "BANGUMI_MCP_SERVER_ID",
    "BANGUMI_MCP_TITLE",
    "BANGUMI_MCP_VERSION",
    "MEDIA_MCP_DESCRIPTION",
    "MEDIA_MCP_ICON",
    "MEDIA_MCP_NAME",
    "MEDIA_MCP_SERVER_ID",
    "MEDIA_MCP_TITLE",
    "MEDIA_MCP_VERSION",
    "MEDIA_PROVIDERS_URI",
    "PAGE_MANIFEST_URI",
    "TMDB_MCP_DESCRIPTION",
    "TMDB_MCP_ICON",
    "TMDB_MCP_NAME",
    "TMDB_MCP_SERVER_ID",
    "TMDB_MCP_TITLE",
    "TMDB_MCP_VERSION",
    "media_mcp_manifest",
    "tmdb_mcp_manifest",
]


def media_mcp_manifest() -> dict[str, Any]:
    """Return the OtakuNeko page extension manifest this server advertises.

    Data source management is a business setting, not a Media MCP page: the
    server still exposes the read-only ``otakuneko://media/providers`` resource for
    agents, but it no longer advertises a page section that would duplicate the
    console's data source management UI.
    """

    return {
        "schema_version": 1,
        "icon": MEDIA_MCP_ICON,
        "sections": [
            {"id": "tools", "title": "工具", "type": "mcp_tools"},
            {"id": "settings", "title": "设置", "type": "connection_settings"},
        ],
    }


def tmdb_mcp_manifest() -> dict[str, Any]:
    """Return the page extension manifest the TMDB MCP sidecar advertises.

    The sidecar is read-only and never owns credentials or local state: the page
    extension only lists its tools and, when a task surfaces them, its connection
    settings.
    """

    return {
        "schema_version": 1,
        "icon": TMDB_MCP_ICON,
        "sections": [
            {"id": "tools", "title": "工具", "type": "mcp_tools"},
            {"id": "settings", "title": "设置", "type": "connection_settings"},
        ],
    }
