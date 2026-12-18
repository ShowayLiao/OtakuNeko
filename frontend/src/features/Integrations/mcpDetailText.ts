import { ApiError } from "@/services/v2/http";
import { TMDB_ATTRIBUTION } from "@/services/v2/tmdb";
import type {
  McpCatalogServerView,
  McpPageSectionView,
  McpSourceDependenciesView,
} from "@/services/v2/mcp";

/** 无 Manifest 或 Manifest 无效时使用的通用页面结构。 */
export const DEFAULT_SECTIONS: readonly McpPageSectionView[] = [
  { id: "tools", title: "工具", type: "mcp_tools" },
  { id: "settings", title: "设置", type: "connection_settings" },
];

export function resolveSections(
  server: McpCatalogServerView,
): McpPageSectionView[] {
  if (server.manifest_invalid) return [...DEFAULT_SECTIONS];
  const sections = server.sections;
  if (!sections || sections.length === 0) return [...DEFAULT_SECTIONS];
  return sections;
}

/** 同源相对路径才作为站内链接渲染，避免把后端数据当作任意跳转目标。 */
export function isInternalHref(href: string | undefined): href is string {
  return typeof href === "string" && href.startsWith("/") && !href.startsWith("//");
}

export function dependencyReason(
  source: McpSourceDependenciesView["sources"][number],
): string {
  if (!source.registered) return "未注册";
  if (!source.enabled) return "已停用";
  switch (source.reason) {
    case "archive_not_imported":
      return "数据集未导入";
    case "source_needs_configuration":
      return "需要配置";
    case "provider_not_registered":
      return "未注册";
    default:
      return source.status;
  }
}

/** TMDB 来源状态：区分未注册、未启用、缺 Token 与可用。 */
export function tmdbSourceStateLabel(
  source: McpSourceDependenciesView["sources"][number],
): string {
  if (source.available) return "可用";
  if (!source.registered) return "未注册";
  if (!source.enabled) return "未启用";
  if (source.reason === "source_needs_configuration") return "缺少 API Token";
  return "不可用";
}

export function tmdbSourceHint(
  source: McpSourceDependenciesView["sources"][number] | null,
): string {
  if (!source) return "TMDB 数据源状态未知。";
  if (source.available) return "TMDB 可用：Agent 可读取 TMDB 搜索结果与作品详情。";
  if (!source.registered) return "TMDB 数据源未注册，Agent 暂时无法读取 TMDB。";
  if (!source.enabled) return "TMDB 数据源未启用：请在「数据源 → TMDB」中启用。";
  if (source.reason === "source_needs_configuration") {
    return "TMDB 缺少 API Token：请在「数据源 → TMDB」中填写。";
  }
  return "TMDB 数据源暂不可用，请稍后重试。";
}

export function tmdbDeploymentText(configured: boolean | undefined): string {
  if (configured === true) return "部署已允许 Agent 访问 TMDB。";
  if (configured === false) return "部署未开启 Agent 许可。";
  return "许可状态未知（以内置 TMDB 服务是否出现在目录中为准）。";
}

export const TMDB_FALLBACK_ATTRIBUTION = TMDB_ATTRIBUTION;

/** 资源读取失败：按后端稳定错误码给出可行动的文案，未知错误回退通用文案。 */
export function resourceErrorCopy(error: unknown): string {
  if (error instanceof ApiError) {
    switch (error.code) {
      case "resource_not_declared":
        return "该服务未声明这个数据源。";
      case "unknown_server":
        return "该服务已不在后端运行时目录中。";
      case "catalog_unavailable":
        return "后端 MCP 目录不可用，请确认本地服务正在运行。";
      case "upstream_unavailable":
      case "discovery_timeout":
        return "服务暂时不可用，请稍后重试。";
      case "authentication_required":
        return "登录状态已失效，请重新登录后重试。";
      default:
        break;
    }
  }
  return "无法读取该数据源，请稍后重试。";
}
