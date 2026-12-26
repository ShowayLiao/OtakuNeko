"use client";

import { useEffect, useState } from "react";

import { SETTINGS_REGISTRY } from "@/features/Settings/registry";

import { DATA_SOURCES_PATH } from "./dataSourceData";

/**
 * MCP 工具管理页 ↔ 数据源详情页之间的安全返回定位工具（#60 + RFC-67 §7）。
 *
 * 安全不变量（fail-closed）：
 * - 仅接受本应用已登记的站内路径（`SETTINGS_REGISTRY` 静态路由与内置/已登记 MCP 详情路由）；
 * - 严拒外部 URL、`//` 协议相对地址、`javascript:`/`data:`、反斜杠、路径穿越（`..`）、
 *   控制字符、未登记路径及未登记 query 参数；
 * - 返回链接文案完全由客户端白名单生成，绝不透传 URL 参数中的不可信文本。
 */

export const DATA_SOURCE_RETURN_PARAM = "from";
export const MCP_DEPENDENCIES_ANCHOR = "mcp-source-dependencies";

const SAFE_SEGMENT_PATTERN = /^[a-z0-9][a-z0-9._-]{0,63}$/i;
const SAFE_SECTION_PATTERN = /^[a-z0-9_-]{1,64}$/i;
const ALLOWED_HASHES = new Set([MCP_DEPENDENCIES_ANCHOR]);

const REGISTERED_STATIC_ROUTES: ReadonlyMap<string, string> = new Map(
  SETTINGS_REGISTRY.filter(
    (entry) =>
      typeof entry.route === "string" &&
      entry.route.startsWith("/") &&
      !entry.route.includes("["),
  ).map((entry) => [entry.route!, entry.label]),
);

const BUILTIN_MCP_LABELS: Readonly<Record<string, string>> = {
  "otakuneko-bangumi": "Bangumi MCP",
  "otakuneko-tmdb": "TMDB MCP",
  "otakuneko-media": "Media MCP",
};

export interface DataSourceReturnTarget {
  readonly href: string;
  readonly label: string;
}

export const DEFAULT_DATA_SOURCE_BACK_TARGET: DataSourceReturnTarget = Object.freeze({
  href: DATA_SOURCES_PATH,
  label: "数据源",
});

function hasUnsafeRawChars(raw: string): boolean {
  if (!raw || raw.length > 256) return true;
  if (!raw.startsWith("/") || raw.startsWith("//")) return true;
  if (raw.includes("\\") || /[\u0000-\u001f\u007f\s]/.test(raw)) return true;
  // Reject encoded path traversal / slashes / backslashes before URL parsing.
  if (/%2e|%2f|%5c/i.test(raw)) return true;
  return false;
}

function resolveAllowedReturnLabel(pathname: string): string | null {
  if (pathname === "/console/integrations/mcp/media") {
    return "返回 Media MCP";
  }

  const serverMatch = /^\/console\/integrations\/mcp\/server\/([^/]+)$/.exec(pathname);
  if (serverMatch) {
    const serverId = serverMatch[1];
    if (!SAFE_SEGMENT_PATTERN.test(serverId) || serverId === "." || serverId === "..") {
      return null;
    }
    const knownLabel = BUILTIN_MCP_LABELS[serverId];
    return knownLabel ? `返回 ${knownLabel}` : "返回 MCP 服务";
  }

  const externalMcpMatch = /^\/console\/integrations\/mcp\/([^/]+)$/.exec(pathname);
  if (externalMcpMatch) {
    const id = externalMcpMatch[1];
    if (!SAFE_SEGMENT_PATTERN.test(id) || id === "." || id === "..") {
      return null;
    }
    return "返回 MCP 服务";
  }

  const staticLabel = REGISTERED_STATIC_ROUTES.get(pathname);
  if (staticLabel) {
    return `返回${staticLabel}`;
  }

  return null;
}

/**
 * 校验并解析数据源详情页的返回来源定位。
 * 非法、外部或未登记路径一律返回 `null`，调用方回退到默认「数据源」列表页。
 */
export function resolveSafeDataSourceReturnTarget(
  rawFrom: string | null | undefined,
): DataSourceReturnTarget | null {
  if (typeof rawFrom !== "string") return null;
  const trimmed = rawFrom.trim();
  if (hasUnsafeRawChars(trimmed)) return null;

  let parsed: URL;
  try {
    parsed = new URL(trimmed, "http://otakuneko.local");
  } catch {
    return null;
  }

  if (parsed.origin !== "http://otakuneko.local") return null;
  // Reject any path normalization change (e.g. `/a/../b`).
  const rawPath = trimmed.split(/[?#]/, 1)[0];
  if (parsed.pathname !== rawPath) return null;

  const label = resolveAllowedReturnLabel(parsed.pathname);
  if (!label) return null;

  // Query allowlist: only optional `section` on MCP detail routes.
  let sanitizedSearch = "";
  const queryEntries = [...parsed.searchParams.entries()];
  if (queryEntries.length > 0) {
    const isMcpRoute = parsed.pathname.startsWith("/console/integrations/mcp/");
    if (!isMcpRoute || queryEntries.length !== 1 || queryEntries[0][0] !== "section") {
      return null;
    }
    const section = queryEntries[0][1];
    if (!SAFE_SECTION_PATTERN.test(section)) return null;
    sanitizedSearch = `?section=${encodeURIComponent(section)}`;
  }

  // Hash allowlist: only known section anchors.
  let sanitizedHash = "";
  if (parsed.hash) {
    const fragment = parsed.hash.slice(1);
    if (!ALLOWED_HASHES.has(fragment)) return null;
    sanitizedHash = `#${fragment}`;
  }

  return {
    href: `${parsed.pathname}${sanitizedSearch}${sanitizedHash}`,
    label,
  };
}

/**
 * 构造 MCP 服务详情页的标准返回路径（可选携带当前页签与数据源依赖锚点）。
 */
export function buildMcpReturnPath(
  serverId: string,
  options?: { sectionId?: string | null; anchor?: boolean },
): string | null {
  if (!SAFE_SEGMENT_PATTERN.test(serverId) || serverId === "." || serverId === "..") {
    return null;
  }
  const base = `/console/integrations/mcp/server/${serverId}`;
  const section =
    options?.sectionId && SAFE_SECTION_PATTERN.test(options.sectionId)
      ? `?section=${encodeURIComponent(options.sectionId)}`
      : "";
  const hash = options?.anchor === false ? "" : `#${MCP_DEPENDENCIES_ANCHOR}`;
  const candidate = `${base}${section}${hash}`;
  return resolveSafeDataSourceReturnTarget(candidate)?.href ?? null;
}

/**
 * 构造「前往数据源配置」直达链接，仅接受站内 `/console/settings/data-sources/<id>`
 * 与经白名单校验的 `from` 返回定位。
 */
export function buildDataSourceConfigHref(
  detailPath: string,
  returnFrom?: string | null,
): string | null {
  const detailMatch = /^\/console\/settings\/data-sources\/([^/?#]+)$/.exec(detailPath);
  if (!detailMatch) return null;
  const sourceSegment = detailMatch[1];
  if (!SAFE_SEGMENT_PATTERN.test(sourceSegment) || sourceSegment === "." || sourceSegment === "..") {
    return null;
  }
  const safeReturn = resolveSafeDataSourceReturnTarget(returnFrom);
  if (!safeReturn) return detailPath;
  return `${detailPath}?${DATA_SOURCE_RETURN_PARAM}=${encodeURIComponent(safeReturn.href)}`;
}

/** 从当前浏览器 URL 读取经校验的 MCP `section` 参数。 */
export function readSafeMcpSectionFromWindow(): string | null {
  if (typeof window === "undefined") return null;
  const section = new URLSearchParams(window.location.search).get("section");
  if (!section || !SAFE_SECTION_PATTERN.test(section)) return null;
  return section;
}

function readReturnFromWindow(): string | null {
  if (typeof window === "undefined") return null;
  return new URLSearchParams(window.location.search).get(DATA_SOURCE_RETURN_PARAM);
}

/**
 * 在数据源详情页解析返回目标：优先使用显式 `explicitFrom`，否则读取当前 URL 的 `from`
 * 参数；任何非法或未登记目标均安全回退为默认「数据源」列表页。
 */
export function useDataSourceReturnTarget(
  explicitFrom?: string | null,
): DataSourceReturnTarget {
  const [target, setTarget] = useState<DataSourceReturnTarget>(() => {
    if (explicitFrom !== undefined) {
      return resolveSafeDataSourceReturnTarget(explicitFrom) ?? DEFAULT_DATA_SOURCE_BACK_TARGET;
    }
    return DEFAULT_DATA_SOURCE_BACK_TARGET;
  });

  useEffect(() => {
    const sync = () => {
      const raw = explicitFrom !== undefined ? explicitFrom : readReturnFromWindow();
      setTarget(resolveSafeDataSourceReturnTarget(raw) ?? DEFAULT_DATA_SOURCE_BACK_TARGET);
    };
    sync();
    window.addEventListener("popstate", sync);
    return () => window.removeEventListener("popstate", sync);
  }, [explicitFrom]);

  return target;
}
