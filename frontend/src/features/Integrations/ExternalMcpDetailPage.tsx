"use client";

import { useParams, useRouter } from "next/navigation";
import { Alert, Button } from "antd";
import { RefreshCw } from "lucide-react";

import {
  ConsoleEmptyHint,
  ConsolePageHeader,
  ConsoleScrollPage,
} from "@/features/AIConsole/ConsolePage";
import { INTEGRATIONS_PATH } from "@/features/AIConsole/nav";

import { ExternalMcpConnectionCard } from "./ExternalMcpConnectionCard";
import { ExternalMcpEditCard } from "./ExternalMcpEditCard";
import { ExternalMcpToolsSection } from "./ExternalMcpToolsSection";
import { IntegrationsBackLink } from "./IntegrationsBackLink";
import { MCP_AUTH_LABELS, MCP_SERVER_TRANSPORT_LABELS } from "./data";
import { useExternalMcpDetail } from "./useExternalMcpDetail";

/**
 * 用户添加的 MCP 服务详情：完全由 ServerView 驱动。
 *
 * 工具增减由后端发现结果决定，前端无需发版；页面可见时每 15 秒只读轮询
 * 一次状态，不会触发上游探测。编辑保存走 PATCH，删除/刷新走注册 API。
 *
 * 状态与 I/O 全部在 `useExternalMcpDetail`，三个 section 组件分别负责
 * 连接状态、编辑表单与工具列表，本页只做加载/错误分支和页头动作。
 */
export function ExternalMcpDetailPage() {
  const params = useParams<{ id: string }>();
  const serverId = params?.id ?? "";
  const router = useRouter();
  const detail = useExternalMcpDetail(serverId);

  if (detail.loading) {
    return (
      <ConsoleScrollPage>
        <IntegrationsBackLink
          href={INTEGRATIONS_PATH}
          label="插件与 MCP"
          testId="external-back-link"
        />
        <ConsolePageHeader title="MCP 服务" subtitle="用户添加的 MCP 服务" />
        <ConsoleEmptyHint testId="external-loading">
          正在读取 MCP 服务…
        </ConsoleEmptyHint>
      </ConsoleScrollPage>
    );
  }

  if (detail.loadError || !detail.server) {
    return (
      <ConsoleScrollPage>
        <IntegrationsBackLink
          href={INTEGRATIONS_PATH}
          label="插件与 MCP"
          testId="external-back-link"
        />
        <ConsolePageHeader title="MCP 服务" subtitle="用户添加的 MCP 服务" />
        <Alert
          type="warning"
          showIcon
          data-testid="external-load-error"
          message={detail.loadError ?? "未找到该 MCP 服务，可能已被删除。"}
          action={
            <Button
              size="small"
              data-testid="external-load-retry"
              onClick={() => detail.reload(true)}
            >
              重试
            </Button>
          }
        />
        <Button
          className="mt-4"
          data-testid="external-back-button"
          onClick={() => router.push(INTEGRATIONS_PATH)}
        >
          返回插件与 MCP
        </Button>
      </ConsoleScrollPage>
    );
  }

  const server = detail.server;

  return (
    <ConsoleScrollPage>
      <IntegrationsBackLink
        href={INTEGRATIONS_PATH}
        label="插件与 MCP"
        testId="external-back-link"
      />
      <ConsolePageHeader
        title={server.display_name}
        subtitle={`${MCP_SERVER_TRANSPORT_LABELS["streamable_http"]} · ${
          MCP_AUTH_LABELS[server.auth_type]
        } · 用户添加`}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Button
              data-testid="external-refresh-button"
              icon={<RefreshCw size={14} aria-hidden="true" />}
              loading={detail.refreshing}
              onClick={detail.handleRefresh}
            >
              刷新
            </Button>
            {detail.isOAuth ? (
              detail.oauthAuthorized ? (
                <Button
                  data-testid="external-revoke-button"
                  loading={detail.oauthBusy}
                  onClick={detail.handleRevoke}
                >
                  取消授权
                </Button>
              ) : (
                <Button
                  type="primary"
                  data-testid="external-authorize-button"
                  loading={detail.oauthBusy}
                  onClick={detail.handleAuthorize}
                >
                  {server.auth_status === "reauth_required"
                    ? "重新授权"
                    : "授权"}
                </Button>
              )
            ) : null}
            {detail.editing ? (
              <Button
                data-testid="external-cancel-edit-button"
                onClick={detail.cancelEditing}
              >
                取消编辑
              </Button>
            ) : (
              <Button
                data-testid="external-edit-button"
                onClick={() => detail.startEditing(server)}
              >
                编辑
              </Button>
            )}
            <Button
              danger
              data-testid="external-delete-button"
              loading={detail.deleting}
              onClick={detail.handleDelete}
            >
              删除
            </Button>
          </div>
        }
      />

      <div className="flex flex-col gap-6">
        <ExternalMcpConnectionCard detail={detail} />
        {detail.editing ? <ExternalMcpEditCard detail={detail} /> : null}
        <ExternalMcpToolsSection detail={detail} />
      </div>
    </ConsoleScrollPage>
  );
}
