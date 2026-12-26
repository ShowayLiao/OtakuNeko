"use client";

import { Alert, Button, theme } from "antd";

import { MetaTag } from "@/components/ui/MetaList";
import { ServerIcon } from "@/components/ui/ServerIcon";
import { StatusTag } from "@/components/ui/StatusTag";
import {
  ConsoleEmptyHint,
  ConsolePageHeader,
  ConsoleScrollPage,
} from "@/features/AIConsole/ConsolePage";
import { INTEGRATIONS_PATH } from "@/features/AIConsole/nav";
import {
  isFirstPartyMcpServerId,
  type McpCatalogServerView,
  type McpPageSectionView,
} from "@/services/v2/mcp";

import { FirstPartyMcpToggle } from "./FirstPartyMcpToggle";
import { IntegrationsBackLink } from "./IntegrationsBackLink";
import { McpConnectionSettingsSection } from "./McpConnectionSettingsSection";
import { FirstPartySourceDependencies } from "./McpDependencySection";
import { McpResourceSection } from "./McpResourceSection";
import { McpToolsSection } from "./McpToolsSection";
import { PersonalBangumiAccount } from "./PersonalBangumiAccount";
import { PersonalTmdb } from "./PersonalTmdb";
import { MCP_SERVER_ORIGIN_LABELS, MCP_SERVER_STATUS_LABELS } from "./data";
import { useMcpDirectory } from "./useMcpDirectory";

function StatusBadge({ server }: { server: McpCatalogServerView }) {
  const connected = server.status === "connected";
  return (
    <StatusTag testId="mcp-detail-status" tone={connected ? "success" : "neutral"}>
      {MCP_SERVER_STATUS_LABELS[server.status]}
    </StatusTag>
  );
}

function SectionBody({
  server,
  section,
  reloadVersion,
}: {
  server: McpCatalogServerView;
  section: McpPageSectionView;
  reloadVersion: number;
}) {
  switch (section.type) {
    case "mcp_tools":
      return <McpToolsSection serverId={server.server_id} tools={server.tools} />;
    case "resource_list": {
      const resourceProps = {
        serverId: server.server_id,
        section,
        ["refreshToken"]: reloadVersion,
      };
      return <McpResourceSection {...resourceProps} />;
    }
    case "connection_settings":
      return <McpConnectionSettingsSection server={server} />;
    default:
      return (
        <ConsoleEmptyHint testId={`mcp-section-unsupported-${section.id}`}>
          暂不支持该页面区块。
        </ConsoleEmptyHint>
      );
  }
}

export interface McpDetailPageProps {
  serverId: string;
}

/**
 * 通用 MCP 服务详情页：目录数据来自后端运行时目录，Tabs 由服务自描述
 * Manifest 驱动；Manifest 缺失或无效时回退到「工具 + 设置」。
 */
export function McpDetailPage({ serverId }: McpDetailPageProps) {
  const { token } = theme.useToken();
  const {
    directory,
    loading,
    error,
    server,
    sections,
    activeSection,
    setActiveSectionId,
    refreshDirectory,
    retryDirectory,
    updateAgentEnabled,
    refreshToken,
  } = useMcpDirectory(serverId);

  const backLink = (
    <IntegrationsBackLink
      href={INTEGRATIONS_PATH}
      label="插件与 MCP"
      testId="media-back-link"
    />
  );

  if (loading) {
    return (
      <ConsoleScrollPage width="wide">
        {backLink}
        <ConsoleEmptyHint testId="mcp-detail-loading">
          正在读取后端 MCP 目录…
        </ConsoleEmptyHint>
      </ConsoleScrollPage>
    );
  }

  if (error || !server) {
    return (
      <ConsoleScrollPage width="wide">
        {backLink}
        {error ? (
          <Alert
            type="warning"
            showIcon
            data-testid="mcp-detail-error"
            message={error}
            action={
              <Button size="small" data-testid="mcp-detail-retry" onClick={retryDirectory}>
                重试
              </Button>
            }
          />
        ) : (
          <Alert
            type="warning"
            showIcon
            data-testid="mcp-detail-unregistered"
            message={`未找到服务「${serverId}」，或后端目录不可用。`}
          />
        )}
        {serverId === "otakuneko-tmdb" ||
        directory?.core.tmdb_server_id === serverId ? (
          <p
            className="m-0 mt-3 text-[13px] leading-5"
            style={{ color: "var(--text-secondary)" }}
            data-testid="mcp-tmdb-unavailable-hint"
          >
            TMDB Agent 服务未出现在后端目录：可能部署未开启 TMDB 读取许可或
            Agent 许可，或未配置 TMDB MCP 端点。
          </p>
        ) : null}
      </ConsoleScrollPage>
    );
  }

  return (
    <ConsoleScrollPage width="wide">
      {backLink}
      <ConsolePageHeader
        title={
          <span className="flex items-center gap-2">
            <span
              aria-hidden="true"
              className="flex h-9 w-9 items-center justify-center rounded-xl"
              style={{
                background: "var(--surface-hover)",
                border: "1px solid var(--border-subtle)",
                color: token.colorTextSecondary,
              }}
            >
              <ServerIcon server={server} size={20} />
            </span>
            <span>{server.name ?? server.server_id}</span>
          </span>
        }
        subtitle={
          <span className="flex flex-col gap-1">
            <span>{server.description ?? "暂无描述"}</span>
            <span className="flex flex-wrap items-center gap-1.5">
              <StatusBadge server={server} />
              <MetaTag>{MCP_SERVER_ORIGIN_LABELS[server.origin]}</MetaTag>
              {server.version ? (
                <MetaTag testId="mcp-detail-version">
                  版本 {server.version}
                </MetaTag>
              ) : null}
            </span>
          </span>
        }
        actions={
          <div className="flex flex-wrap items-center gap-3">
            {server.origin === "builtin" &&
            isFirstPartyMcpServerId(server.server_id) ? (
              <FirstPartyMcpToggle
                serverId={server.server_id}
                enabled={server.agent_enabled}
                onChanged={updateAgentEnabled}
              />
            ) : null}
            <Button
              size="small"
              data-testid="mcp-detail-refresh"
              onClick={refreshDirectory}
            >
              刷新
            </Button>
          </div>
        }
      />

      {server.manifest_invalid ? (
        <p
          className="m-0 mb-4 text-[13px]"
          style={{ color: "var(--text-secondary)" }}
          data-testid="mcp-manifest-invalid-notice"
        >
          页面扩展无效，已回退通用页面。
        </p>
      ) : null}

      {server.server_id === "otakuneko-tmdb" ? <PersonalTmdb /> : null}
      {server.server_id === "otakuneko-bangumi" ? <PersonalBangumiAccount /> : null}

      {isFirstPartyMcpServerId(server.server_id) &&
      server.server_id !== "otakuneko-media" ? (
        <FirstPartySourceDependencies
          server={server}
          tmdbConfigured={directory?.core.tmdb_mcp_configured}
          activeSectionId={activeSection?.id ?? null}
        />
      ) : null}

      <div
        role="tablist"
        aria-label={`${server.name ?? server.server_id} 详情`}
        className="flex gap-6 border-b"
        style={{ borderColor: "var(--border-subtle)" }}
      >
        {sections.map((section) => {
          const active = section.id === activeSection?.id;
          return (
            <button
              key={section.id}
              type="button"
              role="tab"
              aria-selected={active}
              data-testid={`media-tab-${section.id}`}
              onClick={() => setActiveSectionId(section.id)}
              className="-mb-px cursor-pointer border-b-2 bg-transparent pb-2.5 pt-1 text-sm transition-colors"
              style={{
                borderColor: active ? token.colorPrimary : "transparent",
                color: active ? token.colorPrimary : token.colorTextSecondary,
                fontWeight: active ? 600 : 400,
              }}
            >
              {section.title}
            </button>
          );
        })}
      </div>

      <div className="mt-5">
        {activeSection ? (
          <SectionBody
            server={server}
            section={activeSection}
            reloadVersion={refreshToken}
          />
        ) : null}
      </div>
    </ConsoleScrollPage>
  );
}
