"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { Button, theme } from "antd";
import { Plus } from "lucide-react";

import { MetaTag } from "@/components/ui/MetaList";
import { ServerIcon } from "@/components/ui/ServerIcon";
import {
  ConsoleEmptyHint,
  ConsoleScrollPage,
  ConsoleSectionHeader,
} from "@/features/AIConsole/ConsolePage";
import { SettingsPageTitle } from "@/features/Settings/components/SettingsPrimitives";
import { SettingsTopicHelpButton } from "@/features/Settings/components/SettingsTopicHelp";
import { HELP_TOPIC_IDS } from "@/features/Settings/helpContent";
import { isFirstPartyMcpServerId } from "@/services/v2/mcp";

import { FirstPartyMcpToggle } from "./FirstPartyMcpToggle";
import {
  BuiltinStatusTag,
  DiagnosticCard,
  IntegrationCard,
  RegisteredServerCard,
} from "./IntegrationsCards";
import {
  DYNAMIC_REGISTRATION_UNAVAILABLE_HINT,
  INTEGRATIONS_ADD_PATH,
  MCP_SERVER_ORIGIN_LABELS,
  REGISTERED_SERVERS_EMPTY_HINT,
} from "./data";
import {
  manageTestId,
  serverCardTestId,
  serverDetailHref,
  toolCountLabel,
} from "./integrationsServers";
import { useIntegrationsDirectory } from "./useIntegrationsDirectory";

type IntegrationsTab = "all" | "plugins" | "mcp";

const INTEGRATIONS_TABS: ReadonlyArray<{ id: IntegrationsTab; label: string }> = [
  { id: "all", label: "全部" },
  { id: "plugins", label: "插件" },
  { id: "mcp", label: "MCP 服务" },
];

/** 插件与 MCP 列表页：后端运行时目录 + 用户通过控制台添加的 MCP 服务。 */
export function IntegrationsListPage() {
  const { token } = theme.useToken();
  const router = useRouter();
  const [activeTab, setActiveTab] = useState<IntegrationsTab>("all");
  const showPlugins = activeTab === "all" || activeTab === "plugins";
  const showMcp = activeTab === "all" || activeTab === "mcp";
  const {
    directory,
    directoryLoading,
    directoryError,
    refreshingIds,
    availableServers,
    unavailableServers,
    registeredServers,
    dynamicAvailable,
    addDisabled,
    coreUnavailable,
    coreNote,
    loadDirectory,
    retryDirectory,
    handleRefreshServer,
    handleDeleteServer,
    updateAgentEnabled,
  } = useIntegrationsDirectory();

  return (
    <ConsoleScrollPage width="standard">
      <header className="mb-6">
        <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <SettingsPageTitle lead="插件与 " accent="MCP" />
              <SettingsTopicHelpButton
                topicId={HELP_TOPIC_IDS.INTEGRATIONS}
                ariaLabel="查看插件与 MCP 帮助说明"
              />
            </div>
            <p
              className="mt-1.5 max-w-[64ch] text-[13px] leading-5"
              style={{ color: "var(--ds-text-secondary)" }}
            >
              管理 Agent 的外部能力与工具权限。
            </p>
          </div>
        </div>
      </header>

      <div
        role="tablist"
        aria-label="插件与 MCP 筛选"
        className="mb-6 flex gap-6 border-b"
        style={{ borderColor: "var(--border-subtle)" }}
      >
        {INTEGRATIONS_TABS.map((tab) => {
          const active = tab.id === activeTab;
          return (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={active}
              data-testid={`integrations-tab-${tab.id}`}
              onClick={() => setActiveTab(tab.id)}
              className="-mb-px cursor-pointer border-b-2 bg-transparent pb-2.5 pt-1 text-sm transition-colors focus-visible:outline-2 focus-visible:outline-offset-2"
              style={{
                borderColor: active ? "var(--ds-accent)" : "transparent",
                color: active
                  ? "var(--ds-accent-text)"
                  : "var(--ds-text-secondary)",
                fontWeight: active ? 600 : 400,
              }}
            >
              {tab.label}
            </button>
          );
        })}
      </div>

      <div className="flex flex-col gap-8">
        {showPlugins && (
        <section aria-label="内置服务">
          <ConsoleSectionHeader
            title="内置服务"
            meta="由后端运行时目录发现"
            extra={
              <Button
                size="small"
                type="text"
                data-testid="mcp-directory-refresh"
                onClick={() => loadDirectory()}
              >
                刷新
              </Button>
            }
          />
          <div className="flex flex-col gap-3">
            {directoryLoading ? (
              <ConsoleEmptyHint testId="mcp-directory-loading">
                正在读取后端 MCP 目录…
              </ConsoleEmptyHint>
            ) : directoryError ? (
              <div
                className="flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-2"
                style={{ borderColor: "var(--border-subtle)" }}
                data-testid="mcp-directory-error"
              >
                <span
                  className="min-w-0 text-[13px]"
                  style={{ color: "var(--text-secondary)" }}
                >
                  {directoryError}
                </span>
                <Button
                  size="small"
                  data-testid="mcp-directory-retry"
                  onClick={retryDirectory}
                >
                  重试
                </Button>
              </div>
            ) : directory ? (
              <>
                {coreUnavailable && (
                  <p
                    className="m-0 text-[13px] leading-5"
                    style={{ color: "var(--text-secondary)" }}
                    data-testid="mcp-core-unavailable"
                  >
                    {coreNote}
                  </p>
                )}
                {directory.core.available &&
                directory.core.tmdb_mcp_configured === false ? (
                  <p
                    className="m-0 text-[13px] leading-5"
                    style={{ color: "var(--text-secondary)" }}
                    data-testid="mcp-tmdb-unconfigured"
                  >
                    TMDB Agent 访问未开启：部署未同时开启 TMDB 读取许可与 Agent
                    许可，或未配置 TMDB MCP 端点。
                  </p>
                ) : null}
                {availableServers.map((server) => (
                  <div
                    key={server.server_id}
                    className="flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:items-center sm:gap-3"
                  >
                    <div className="w-full min-w-0 sm:flex-1">
                      <IntegrationCard
                        href={serverDetailHref(server)}
                        testId={serverCardTestId(server)}
                        icon={<ServerIcon server={server} />}
                        name={server.name ?? server.server_id}
                        description={server.description ?? "暂无描述"}
                        meta={
                          <>
                            <MetaTag>
                              {MCP_SERVER_ORIGIN_LABELS[server.origin]}
                            </MetaTag>
                            <MetaTag testId={`mcp-tool-count-${server.server_id}`}>
                              {toolCountLabel(server)}
                            </MetaTag>
                            <BuiltinStatusTag server={server} />
                          </>
                        }
                        manageTestId={manageTestId(server)}
                      />
                    </div>
                    {server.origin === "builtin" &&
                    isFirstPartyMcpServerId(server.server_id) ? (
                      <FirstPartyMcpToggle
                        serverId={server.server_id}
                        enabled={server.agent_enabled}
                        onChanged={(enabled) =>
                          updateAgentEnabled(server.server_id, enabled)
                        }
                      />
                    ) : null}
                    {server.server_id === "otakuneko-tmdb" &&
                    server.agent_enabled === false ? (
                      <p
                        className="m-0 w-full text-[13px] leading-5"
                        style={{ color: "var(--text-secondary)" }}
                        data-testid="mcp-agent-disabled-hint"
                      >
                        TMDB Agent 已关闭：关闭期间 Agent 无法读取 TMDB 数据。
                      </p>
                    ) : null}
                  </div>
                ))}
                {!coreUnavailable && availableServers.length === 0 && (
                  <ConsoleEmptyHint testId="mcp-no-servers">
                    后端目录尚未注册可用的服务。
                  </ConsoleEmptyHint>
                )}
                {unavailableServers.length > 0 && (
                  <>
                    <div className="mt-2 flex flex-wrap items-baseline justify-between gap-2">
                      <h3
                        className="m-0 text-sm font-semibold"
                        style={{ color: "var(--text-primary)" }}
                      >
                        不可用服务
                      </h3>
                      <span
                        className="text-xs"
                        style={{ color: token.colorTextTertiary }}
                      >
                        已注册但当前未连接，配置信息保留在此处
                      </span>
                    </div>
                    {unavailableServers.map((server) => (
                      <div
                        key={server.server_id}
                        className="flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:items-center sm:gap-3"
                      >
                        <div className="w-full min-w-0 sm:flex-1">
                          <DiagnosticCard server={server} />
                        </div>
                        {server.origin === "builtin" &&
                        isFirstPartyMcpServerId(server.server_id) ? (
                          <FirstPartyMcpToggle
                            serverId={server.server_id}
                            enabled={server.agent_enabled}
                            onChanged={(enabled) =>
                              updateAgentEnabled(server.server_id, enabled)
                            }
                          />
                        ) : null}
                      </div>
                    ))}
                  </>
                )}
              </>
            ) : null}
          </div>
        </section>
        )}

        {showMcp && (
        <section aria-label="已添加的服务">
          <ConsoleSectionHeader
            title="已添加的服务"
            meta="用户通过控制台添加"
            extra={
              <Button
                type="primary"
                data-testid="integrations-add-button"
                icon={<Plus size={16} aria-hidden="true" />}
                disabled={addDisabled}
                onClick={() => router.push(INTEGRATIONS_ADD_PATH)}
              >
                添加 MCP
              </Button>
            }
          />
          <div className="flex flex-col gap-3">
            {directory !== null && !dynamicAvailable ? (
              <p
                className="m-0 text-[13px] leading-5"
                style={{ color: "var(--text-secondary)" }}
                data-testid="mcp-dynamic-unavailable"
              >
                {DYNAMIC_REGISTRATION_UNAVAILABLE_HINT}
              </p>
            ) : null}
            {registeredServers.length === 0 ? (
              <ConsoleEmptyHint testId="registered-servers-empty">
                {REGISTERED_SERVERS_EMPTY_HINT}
              </ConsoleEmptyHint>
            ) : (
              registeredServers.map((server) => (
                <RegisteredServerCard
                  key={server.server_id}
                  server={server}
                  busy={refreshingIds.includes(server.server_id)}
                  onRefresh={() => handleRefreshServer(server.server_id)}
                  onDelete={() => handleDeleteServer(server)}
                />
              ))
            )}
          </div>
        </section>
        )}
      </div>
    </ConsoleScrollPage>
  );
}
