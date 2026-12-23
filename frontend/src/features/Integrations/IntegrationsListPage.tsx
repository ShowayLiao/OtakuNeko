"use client";

import { PersonalTmdb } from "./PersonalTmdb";
import { useRouter } from "next/navigation";
import { Button, theme } from "antd";
import { Plus } from "lucide-react";

import { MetaTag } from "@/components/ui/MetaList";
import { ServerIcon } from "@/components/ui/ServerIcon";
import {
  ConsoleEmptyHint,
  ConsolePageHeader,
  ConsoleScrollPage,
  ConsoleSectionHeader,
} from "@/features/AIConsole/ConsolePage";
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

/** 插件与 MCP 列表页：后端运行时目录 + 用户通过控制台添加的 MCP 服务。 */
export function IntegrationsListPage() {
  const { token } = theme.useToken();
  const router = useRouter();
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
      <ConsolePageHeader
        title="插件与 MCP"
        subtitle="管理 Agent 的外部能力与工具权限。"
      />

      <PersonalTmdb />
      <div className="flex flex-col gap-8">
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
                    className="flex flex-wrap items-center gap-3"
                  >
                    <div className="min-w-0 flex-1">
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
                        className="flex flex-wrap items-center gap-3"
                      >
                        <div className="min-w-0 flex-1">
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
      </div>
    </ConsoleScrollPage>
  );
}
