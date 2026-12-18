"use client";

import Link from "next/link";
import { theme } from "antd";

import { MetaTag } from "@/components/ui/MetaList";
import {
  ConsoleCard,
  ConsoleEmptyHint,
  ConsoleSectionHeader,
} from "@/features/AIConsole/ConsolePage";
import type { McpCatalogServerView } from "@/services/v2/mcp";

import {
  TMDB_FALLBACK_ATTRIBUTION,
  dependencyReason,
  isInternalHref,
  tmdbDeploymentText,
  tmdbSourceHint,
  tmdbSourceStateLabel,
} from "./mcpDetailText";

/** 内置服务的数据源依赖与 TMDB 许可说明（只读，链接到数据源页面管理）。 */
export function FirstPartySourceDependencies({
  server,
  tmdbConfigured,
}: {
  server: McpCatalogServerView;
  tmdbConfigured?: boolean;
}) {
  const { token } = theme.useToken();
  const dependencies = server.source_dependencies;
  const actualTools = server.tools;
  const isTmdb = server.server_id === "otakuneko-tmdb";
  const tmdbSource = isTmdb
    ? ((dependencies?.sources ?? []).find((source) => source.source_id === "tmdb.api") ??
      null)
    : null;
  const sourceById = new Map(
    (dependencies?.sources ?? []).map((source) => [source.source_id, source]),
  );
  const supportByTool = new Map(
    (dependencies?.tools ?? []).map((tool) => [tool.tool_name, tool]),
  );

  return (
    <section className="mb-6 flex flex-col gap-3" aria-label="数据源依赖">
      <ConsoleSectionHeader title="数据源依赖" meta="只读状态；账户授权在数据源页面管理" />
      <ConsoleCard>
        {!dependencies ? (
          <ConsoleEmptyHint testId="mcp-dependencies-unknown">
            数据源依赖未知。
          </ConsoleEmptyHint>
        ) : (
          <div className="flex flex-col gap-5">
            <div className="flex flex-col gap-3">
              {dependencies.sources.map((source) => (
                <div
                  key={source.source_id}
                  className="flex flex-wrap items-start justify-between gap-3 border-b pb-3 last:border-b-0 last:pb-0"
                  style={{ borderColor: "var(--border-subtle)" }}
                  data-testid={`mcp-source-dependency-${source.source_id}`}
                >
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <strong className="text-sm" style={{ color: "var(--text-primary)" }}>
                        {source.name}
                      </strong>
                      <MetaTag>
                        {isTmdb && source.source_id === "tmdb.api"
                          ? tmdbSourceStateLabel(source)
                          : source.available
                            ? "可用"
                            : dependencyReason(source)}
                      </MetaTag>
                      <span className="font-mono text-xs" style={{ color: token.colorTextTertiary }}>
                        {source.source_id}
                      </span>
                    </div>
                    {source.source_id === "bangumi.archive" && source.available ? (
                      <p className="m-0 mt-1 text-xs" style={{ color: "var(--text-secondary)" }}>
                        离线查询{source.version ? ` · 版本 ${source.version}` : ""}
                      </p>
                    ) : null}
                    {!source.available &&
                    source.reason &&
                    !(isTmdb && source.source_id === "tmdb.api") ? (
                      <p className="m-0 mt-1 text-xs" style={{ color: "var(--text-secondary)" }}>
                        {dependencyReason(source)}
                      </p>
                    ) : null}
                  </div>
                  {isInternalHref(source.detail_path ?? undefined) ? (
                    <Link
                      href={source.detail_path!}
                      className="shrink-0 text-sm font-medium"
                      style={{ color: token.colorPrimary }}
                      data-testid={`mcp-source-manage-${source.source_id}`}
                    >
                      管理数据源 →
                    </Link>
                  ) : null}
                </div>
              ))}
            </div>

            <div className="border-t pt-4" style={{ borderColor: "var(--border-subtle)" }}>
              <p className="m-0 mb-2 text-xs" style={{ color: token.colorTextTertiary }}>
                按当前实际 MCP 工具目录显示来源支持情况
              </p>
              {actualTools === null ? (
                <ConsoleEmptyHint testId="mcp-dependency-tools-unknown">
                  工具依赖状态未知（目录发现失败）。
                </ConsoleEmptyHint>
              ) : actualTools.length === 0 ? (
                <ConsoleEmptyHint testId="mcp-dependency-tools-empty">0 个工具</ConsoleEmptyHint>
              ) : (
                <div className="flex flex-col gap-2">
                  {actualTools.map((tool) => {
                    const support = supportByTool.get(tool.name);
                    const supportedNames = (support?.available_source_ids ?? [])
                      .map((sourceId) => sourceById.get(sourceId)?.name ?? sourceId);
                    const status = support?.availability === "available"
                      ? `可用 · ${supportedNames.join("、")}`
                      : support?.availability === "partial"
                        ? `部分可用 · ${supportedNames.join("、")}`
                        : support?.availability === "unavailable"
                          ? "不可用：依赖数据源未就绪"
                          : "依赖状态未知";
                    return (
                      <div
                        key={tool.name}
                        className="flex flex-wrap justify-between gap-2 text-xs"
                        data-testid={`mcp-tool-source-support-${tool.name}`}
                      >
                        <span className="font-mono" style={{ color: "var(--text-secondary)" }}>
                          {tool.name}
                        </span>
                        <span style={{ color: "var(--text-primary)" }}>{status}</span>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>

          </div>
        )}
        {isTmdb ? (
          <div
            className="mt-4 flex flex-col gap-2 border-t pt-4"
            style={{ borderColor: "var(--border-subtle)" }}
          >
            <p
              className="m-0 text-xs"
              style={{ color: token.colorTextTertiary }}
              data-testid="mcp-tmdb-deployment"
            >
              部署许可：{tmdbDeploymentText(tmdbConfigured)}
            </p>
            <p
              className="m-0 text-[13px]"
              style={{ color: "var(--text-primary)" }}
              data-testid="mcp-tmdb-source-hint"
            >
              {tmdbSourceHint(tmdbSource)}
            </p>
            <p
              className="m-0 text-[13px]"
              style={{ color: "var(--text-secondary)" }}
              data-testid="mcp-tmdb-token-hint"
            >
              若 TMDB 来源缺少 Token：请在「数据源 → TMDB → API Token 与语言」中直接
              填写 API Read Access Token（仅加密保存在本机，不会在此回显）。
            </p>
            <p
              className="m-0 text-xs"
              style={{ color: token.colorTextTertiary }}
              data-testid="mcp-tmdb-attribution"
            >
              {tmdbSource?.attribution_text ?? TMDB_FALLBACK_ATTRIBUTION}
            </p>
          </div>
        ) : null}
      </ConsoleCard>
    </section>
  );
}
