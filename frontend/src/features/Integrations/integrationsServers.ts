import { INTEGRATIONS_PATH } from "@/features/AIConsole/nav";
import type { McpCatalogServerView } from "@/services/v2/mcp";

import { MEDIA_MCP_PATH } from "./data";

export const DIRECTORY_ERROR_MESSAGE =
  "无法读取后端 MCP 目录，请确认本地服务已登录并运行。";
export const REGISTERED_SERVER_DETAIL_PATH = `${INTEGRATIONS_PATH}/mcp`;

/** 目录里的内置服务统一走通用详情页；Media MCP 保留既有路径。 */
export function serverDetailHref(server: McpCatalogServerView): string {
  return server.server_id === "otakuneko-media"
    ? MEDIA_MCP_PATH
    : `${INTEGRATIONS_PATH}/mcp/server/${encodeURIComponent(server.server_id)}`;
}

export function serverCardTestId(server: McpCatalogServerView): string {
  return server.server_id === "otakuneko-media"
    ? "mcp-media-card"
    : `mcp-server-card-${server.server_id}`;
}

export function manageTestId(server: McpCatalogServerView): string {
  return server.server_id === "otakuneko-media"
    ? "mcp-media-manage-button"
    : `mcp-server-manage-${server.server_id}`;
}

/** 工具数来自后端目录：null 表示未知，不能用 0 或静态数顶替。 */
export function toolCountLabel(server: McpCatalogServerView): string {
  return server.tool_count === null
    ? "工具数未知"
    : `${server.tool_count} 个工具`;
}
