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
import { useFeatureStore } from "@/stores/useFeatureStore";

import {
  TMDB_FALLBACK_ATTRIBUTION,
  dependencyReason,
  isInternalHref,
  tmdbDeploymentText,
  tmdbSourceHint,
  tmdbSourceStateLabel,
} from "./mcpDetailText";

/** 内置服务的数据源依赖与 TMDB 许可说明（只读；云端个人凭据在工具内管理）。 */
export function FirstPartySourceDependencies({
  server,
  tmdbConfigured,
}: {
  server: McpCatalogServerView;
  tmdbConfigured?: boolean;
}) {
  const { token } = theme.useToken();
  const snapshot = useFeatureStore((state) => state.snapshot);
  // A stale snapshot is explicitly not an authorization source. Until a fresh
  // one is available, treat both deployment mode and permissions as unknown.
  const snapshotFresh = snapshot !== null && !snapshot.stale;
  const capabilities = snapshotFresh ? snapshot.capabilities : null;
  const deploymentMode = capabilities?.deployment_mode ?? null;
  const dataSourcesAccess = snapshotFresh
    ? (snapshot.byId.get("data_sources")?.access ?? null)
    : null;
  const personalTmdb = capabilities?.personal_tmdb === true;
  const personalBangumi = capabilities?.personal_bangumi === true;
  const dependencies = server.source_dependencies;
  const actualTools = server.tools;
  const isTmdb = server.server_id === "otakuneko-tmdb";
  const isBangumi = !isTmdb && server.server_id === "otakuneko-bangumi";
  const isCloud = deploymentMode === "server_multi_user";
  const isLocal = deploymentMode === "local_single_user";
  // Only the local owner with an actually available data_sources feature may use
  // the legacy data-source pages. Cloud accounts never fall back to them merely
  // because a personal capability is off or its snapshot has not arrived yet.
  const canManageLocalSources = isLocal && dataSourcesAccess === "available";
  const usesPersonalTmdb = isTmdb && isCloud && personalTmdb;
  const usesPersonalBangumi = isBangumi && isCloud && personalBangumi;
  const personalUnavailable =
    isCloud && ((isTmdb && !personalTmdb) || (isBangumi && !personalBangumi));
  const allowManagementLinks =
    canManageLocalSources && !usesPersonalTmdb && !usesPersonalBangumi;
  const unavailableText = isTmdb
    ? "当前部署未开放个人 TMDB 凭据配置，当前账号也无权管理数据源；因此无法在此保存或更换 TMDB Token。请联系部署管理员。"
    : "当前部署未开放个人 Bangumi 账户绑定，当前账号也无权管理数据源；因此无法在此连接、测试或同步个人 Bangumi 账户。请联系部署管理员。";
  const dependencyMeta = usesPersonalTmdb
    ? "只读说明；个人凭据在上方工具配置中管理"
    : usesPersonalBangumi
      ? "只读状态；个人账户在上方工具配置中管理"
      : personalUnavailable
        ? "不可用；当前部署未开放个人凭据配置"
        : canManageLocalSources
          ? "只读状态；账户授权在数据源页面管理"
          : deploymentMode === null
            ? "只读状态；正在确认数据源管理权限"
            : "只读状态；当前账号无权管理数据源";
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
      <ConsoleSectionHeader
        title="数据源依赖"
        meta={dependencyMeta}
      />
      <ConsoleCard>
        {personalUnavailable ? (
          <div className="flex flex-col gap-2">
            <p
              className="m-0 text-[13px]"
              style={{ color: "var(--text-primary)" }}
              data-testid="mcp-personal-credential-unavailable"
            >
              {unavailableText}
            </p>
            {isTmdb ? (
              <p
                className="m-0 text-xs"
                style={{ color: token.colorTextTertiary }}
                data-testid="mcp-tmdb-attribution"
              >
                {tmdbSource?.attribution_text ?? TMDB_FALLBACK_ATTRIBUTION}
              </p>
            ) : null}
          </div>
        ) : usesPersonalTmdb ? (
          <div className="flex flex-col gap-2">
            <p
              className="m-0 text-[13px]"
              style={{ color: "var(--text-primary)" }}
              data-testid="mcp-tmdb-personal-credential-note"
            >
              当前部署使用云端多账号模式：TMDB 工具仅使用你在上方「个人检索凭据」中保存的
              API Read Access Token，按账号加密隔离，不会读取部署级 Token
              或其他账号的凭据。数据源管理页的 tmdb.api 记录不适用于此模式。
            </p>
            <p
              className="m-0 text-xs"
              style={{ color: token.colorTextTertiary }}
              data-testid="mcp-tmdb-attribution"
            >
              {tmdbSource?.attribution_text ?? TMDB_FALLBACK_ATTRIBUTION}
            </p>
          </div>
        ) : !dependencies ? (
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
                  {allowManagementLinks &&
                  isInternalHref(source.detail_path ?? undefined) ? (
                    <Link
                      href={source.detail_path!}
                      className="shrink-0 text-sm font-medium"
                      style={{ color: token.colorPrimaryText }}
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
        {isTmdb && canManageLocalSources && !usesPersonalTmdb ? (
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
