"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Button, Tag, theme } from "antd";

import { MetaTag } from "@/components/ui/MetaList";
import {
  ConsoleCard,
  ConsoleEmptyHint,
  ConsoleSectionHeader,
} from "@/features/AIConsole/ConsolePage";
import { bangumiAccountService } from "@/services/v2/bangumiAccount";
import { request } from "@/services/v2/http";
import type { McpCatalogServerView } from "@/services/v2/mcp";
import { useAuthStore } from "@/stores/useAuthStore";
import { useFeatureStore } from "@/stores/useFeatureStore";

import {
  BANGUMI_ACCOUNT_PATH,
  DATA_SOURCES_PATH,
  TMDB_CREDENTIAL_PATH,
  TMDB_PERSONAL_PATH,
} from "./dataSourceData";
import {
  MCP_DEPENDENCIES_ANCHOR,
  buildDataSourceConfigHref,
  buildMcpReturnPath,
} from "./dataSourceReturnNav";
import {
  TMDB_FALLBACK_ATTRIBUTION,
  dependencyReason,
  isInternalHref,
  tmdbDeploymentText,
  tmdbSourceHint,
  tmdbSourceStateLabel,
} from "./mcpDetailText";

interface PersonalStatusView {
  phase: "loading" | "ready" | "error";
  configured: boolean;
  username: string | null;
}

function CloudPersonalSourceStatus({
  kind,
  authReady,
}: {
  kind: "tmdb" | "bangumi";
  authReady: boolean;
}) {
  const { token } = theme.useToken();
  const [attempt, setAttempt] = useState(0);
  const [status, setStatus] = useState<PersonalStatusView>({
    phase: "loading",
    configured: false,
    username: null,
  });

  useEffect(() => {
    if (!authReady) return;
    const controller = new AbortController();
    const load =
      kind === "tmdb"
        ? request<{ configured: boolean }>(TMDB_CREDENTIAL_PATH, {
            signal: controller.signal,
          }).then((result) => ({
            configured: Boolean(result.configured),
            username: null,
          }))
        : bangumiAccountService.get(controller.signal).then((account) => ({
            configured: account.auth.status === "connected",
            username: account.auth.identity?.username ?? null,
          }));

    load
      .then((next) => {
        if (!controller.signal.aborted) {
          setStatus({ phase: "ready", ...next });
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          setStatus({ phase: "error", configured: false, username: null });
        }
      });

    return () => controller.abort();
  }, [authReady, kind, attempt]);

  const effectivePhase = !authReady ? "loading" : status.phase;
  const tagLabel =
    effectivePhase === "loading"
      ? "读取中…"
      : effectivePhase === "error"
        ? "状态未知"
        : status.configured
          ? "已配置"
          : "未配置";

  const title = kind === "tmdb" ? "TMDB 个人检索凭据" : "Bangumi 个人账户";
  const note =
    kind === "tmdb"
      ? "当前部署使用云端多账号模式：TMDB 个人检索凭据按账号加密隔离，不会读取部署级 Token 或其他账号的凭据。"
      : "当前部署使用云端多账号模式：Bangumi 个人账户、Token 与收藏同步按账号加密隔离，统一在「数据源」页面管理。";

  return (
    <div className="flex flex-col gap-2" data-testid="mcp-personal-source-status">
      <div className="flex flex-wrap items-center gap-2">
        <strong className="text-sm" style={{ color: "var(--text-primary)" }}>
          {title}
        </strong>
        <Tag
          color={effectivePhase === "ready" && status.configured ? "green" : "default"}
          className="m-0"
          data-testid="mcp-personal-source-state"
        >
          {tagLabel}
        </Tag>
        {effectivePhase === "ready" && status.configured && status.username ? (
          <span
            className="text-xs"
            style={{ color: token.colorTextSecondary }}
            data-testid="mcp-personal-source-meta"
          >
            @{status.username}
          </span>
        ) : null}
      </div>
      <p
        className="m-0 text-[13px]"
        style={{ color: "var(--text-secondary)" }}
        data-testid={
          kind === "tmdb"
            ? "mcp-tmdb-personal-credential-note"
            : "mcp-bangumi-personal-account-note"
        }
      >
        {note}
      </p>
      {effectivePhase === "error" ? (
        <div className="flex flex-wrap items-center gap-2">
          <span
            className="text-xs"
            style={{ color: token.colorErrorText }}
            data-testid="mcp-personal-source-error"
          >
            暂时无法读取当前账号的配置状态，请稍后重试。
          </span>
          <Button
            size="small"
            onClick={() => {
              setStatus({ phase: "loading", configured: false, username: null });
              setAttempt((value) => value + 1);
            }}
          >
            重试
          </Button>
        </div>
      ) : null}
    </div>
  );
}

/** 内置服务的数据源依赖与 TMDB 许可说明（只读；所有配置表单统一收敛到「数据源」页面）。 */
export function FirstPartySourceDependencies({
  server,
  tmdbConfigured,
  activeSectionId,
}: {
  server: McpCatalogServerView;
  tmdbConfigured?: boolean;
  activeSectionId?: string | null;
}) {
  const { token } = theme.useToken();
  const snapshot = useFeatureStore((state) => state.snapshot);
  const authStatus = useAuthStore((state) => state.status);
  const identityEpoch = useAuthStore((state) => state.identityEpoch);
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
  // the legacy admin data-source pages. Cloud accounts only navigate to their
  // own personal source detail pages when the capability is explicitly enabled.
  const canManageLocalSources = isLocal && dataSourcesAccess === "available";
  const usesPersonalTmdb = isTmdb && isCloud && personalTmdb;
  const usesPersonalBangumi = isBangumi && isCloud && personalBangumi;
  const usesPersonalCloud = usesPersonalTmdb || usesPersonalBangumi;
  const personalUnavailable =
    isCloud && ((isTmdb && !personalTmdb) || (isBangumi && !personalBangumi));
  const allowLocalManagementLinks = canManageLocalSources && !usesPersonalCloud;
  const unavailableText = isTmdb
    ? "当前部署未开放个人 TMDB 凭据配置，当前账号也无权管理数据源；因此无法在此保存或更换 TMDB Token。请联系部署管理员。"
    : "当前部署未开放个人 Bangumi 账户绑定，当前账号也无权管理数据源；因此无法在此连接、测试或同步个人 Bangumi 账户。请联系部署管理员。";
  const dependencyMeta = usesPersonalTmdb
    ? "只读状态；个人凭据在「数据源」页面管理"
    : usesPersonalBangumi
      ? "只读状态；个人账户在「数据源」页面管理"
      : personalUnavailable
        ? "不可用；当前部署未开放个人凭据配置"
        : canManageLocalSources
          ? "只读状态；账户授权与凭据在数据源页面管理"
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
  const targetDataSourcePath = usesPersonalTmdb
    ? TMDB_PERSONAL_PATH
    : usesPersonalBangumi
      ? BANGUMI_ACCOUNT_PATH
      : allowLocalManagementLinks
        ? isBangumi
          ? BANGUMI_ACCOUNT_PATH
          : isTmdb
            ? `${DATA_SOURCES_PATH}/tmdb.api`
            : null
        : null;
  const returnFromPath = buildMcpReturnPath(server.server_id, {
    sectionId: activeSectionId,
    anchor: true,
  });
  const gotoDataSourceHref = targetDataSourcePath
    ? buildDataSourceConfigHref(targetDataSourcePath, returnFromPath)
    : null;
  const gotoLabel = usesPersonalCloud ? "前往数据源处管理 →" : "前往数据源配置 →";
  const permissionScopeText = isCloud
    ? "个人权限与公共资源权限分离：云端多账号模式下，个人账户与个人检索凭据按账号加密隔离，普通账号无权修改部署级公共数据源。"
    : isLocal
      ? "个人权限与公共资源权限分离：公共数据源（公开 API / Archive）与个人账户凭据在「数据与服务 → 数据源」中分项管理，互不越权。"
      : "个人权限与公共资源权限边界：正在确认部署模式与数据源管理权限。";

  return (
    <section
      id={MCP_DEPENDENCIES_ANCHOR}
      className="mb-6 flex flex-col gap-3"
      aria-label="数据源依赖"
    >
      <ConsoleSectionHeader
        title="数据源依赖"
        meta={dependencyMeta}
        extra={
          gotoDataSourceHref ? (
            <Link
              href={gotoDataSourceHref}
              data-testid="mcp-goto-data-source-config"
              className="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-medium transition-colors hover:bg-[var(--surface-hover)]"
              style={{
                borderColor: "var(--border-subtle)",
                color: token.colorPrimaryText,
              }}
            >
              {gotoLabel}
            </Link>
          ) : null
        }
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
        ) : usesPersonalCloud ? (
          <div className="flex flex-col gap-2">
            <CloudPersonalSourceStatus
              key={`${usesPersonalTmdb ? "tmdb" : "bangumi"}:${identityEpoch}:${authStatus}`}
              kind={usesPersonalTmdb ? "tmdb" : "bangumi"}
              authReady={authStatus === "authenticated"}
            />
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
                  {allowLocalManagementLinks &&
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
        <div
          className="mt-4 flex flex-col gap-1 border-t pt-3 text-xs leading-5"
          style={{
            borderColor: "var(--border-subtle)",
            color: "var(--text-secondary)",
          }}
          data-testid="mcp-source-permission-boundary"
        >
          <p className="m-0">
            配置数据源不会自动授权 AI 调用对应 MCP 工具，AI 调用权限由上方「Agent 启用」开关单独控制。
          </p>
          <p className="m-0">
            关闭插件或停用 Agent 启用会保留已保存的数据源配置、凭据与本地收藏，不会删除绑定记录。
          </p>
          <p className="m-0">{permissionScopeText}</p>
        </div>
      </ConsoleCard>
    </section>
  );
}
