"use client";

import { Button, theme } from "antd";
import { ChevronDown, ChevronUp } from "lucide-react";

import {
  ConsoleCard,
  ConsoleSectionHeader,
} from "@/features/AIConsole/ConsolePage";
import { MetaRow } from "@/components/ui/MetaList";

import {
  MCP_AUTH_LABELS,
  MCP_AUTH_STATUS_LABELS,
  MCP_REGISTERED_STATUS_LABELS,
  MCP_SERVER_TRANSPORT_LABELS,
} from "./data";
import type { ExternalMcpDetailState } from "./useExternalMcpDetail";

export function TransportLabel({ transport }: { transport: string }) {
  return (
    <>
      {MCP_SERVER_TRANSPORT_LABELS[
        transport as keyof typeof MCP_SERVER_TRANSPORT_LABELS
      ] ?? transport}
    </>
  );
}

/** Connection status + server metadata; read-only projection of the detail hook. */
export function ExternalMcpConnectionCard({
  detail,
}: {
  detail: ExternalMcpDetailState;
}) {
  const { token } = theme.useToken();
  const {
    server,
    errorExpanded,
    isOAuth,
    oauthAuthorized,
    setErrorExpanded,
  } = detail;
  if (!server) return null;
  const serverStatusBad = server.status === "degraded"
    || server.status === "error"
    || server.status === "reauth_required";

  return (
    <section aria-label="连接状态">
      <ConsoleSectionHeader title="连接状态" meta="由后端定期探测更新" />
      <ConsoleCard>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2">
            <span
              data-testid="external-status"
              className="inline-flex items-center gap-1.5 rounded-md px-2 py-0.5 text-xs leading-5"
              style={{
                background: "var(--surface-hover)",
                color:
                  server.status === "available"
                    ? token.colorSuccess
                    : serverStatusBad
                      ? token.colorError
                      : "var(--text-secondary)",
              }}
            >
              <span
                aria-hidden="true"
                className="h-1.5 w-1.5 rounded-full"
                style={{
                  background:
                    server.status === "available"
                      ? token.colorSuccess
                      : serverStatusBad
                        ? token.colorError
                        : token.colorTextTertiary,
                }}
              />
              {MCP_REGISTERED_STATUS_LABELS[server.status]}
            </span>
            <span
              className="text-xs"
              style={{ color: token.colorTextTertiary }}
            >
              {server.enabled ? "已启用" : "已停用"}
            </span>
          </div>
          {server.last_error_code ? (
            <Button
              size="small"
              type="text"
              data-testid="external-error-toggle"
              icon={
                errorExpanded ? (
                  <ChevronUp size={14} aria-hidden="true" />
                ) : (
                  <ChevronDown size={14} aria-hidden="true" />
                )
              }
              onClick={() => setErrorExpanded((value) => !value)}
            >
              错误详情
            </Button>
          ) : null}
        </div>

        {server.last_error_code && errorExpanded ? (
          <dl
            className="m-0 mt-3 grid grid-cols-1 gap-x-6 gap-y-1.5 border-t pt-3 text-sm sm:grid-cols-2"
            style={{ borderColor: "var(--border-subtle)" }}
            data-testid="external-error-details"
          >
            <MetaRow label="错误码" value={server.last_error_code} />
            <MetaRow label="最近检查" value={server.last_checked_at ?? "—"} />
            <MetaRow label="最近成功" value={server.last_success_at ?? "—"} />
          </dl>
        ) : null}

        {isOAuth && !oauthAuthorized ? (
          <p
            className="m-0 mt-3 text-xs leading-5"
            style={{ color: "var(--text-secondary)" }}
            data-testid="external-oauth-hint"
          >
            该服务使用 OAuth 授权：点击「授权」完成浏览器授权流程后，工具会自动重新发现。
          </p>
        ) : null}

        <dl
          className="m-0 mt-4 grid grid-cols-1 gap-x-8 gap-y-2 border-t pt-4 text-sm sm:grid-cols-2"
          style={{ borderColor: "var(--border-subtle)" }}
        >
          <MetaRow
            label="服务器地址"
            value={
              <span className="break-all font-mono text-xs">
                {server.endpoint}
              </span>
            }
          />
          <MetaRow label="传输协议" value={<TransportLabel transport={server.transport} />} />
          <MetaRow label="认证方式" value={MCP_AUTH_LABELS[server.auth_type]} />
          <MetaRow
            label="认证状态"
            value={MCP_AUTH_STATUS_LABELS[server.auth_status]}
          />
          <MetaRow label="工具数量" value={`${server.tool_count} 个工具`} />
          <MetaRow label="最近检查" value={server.last_checked_at ?? "—"} />
          <MetaRow label="最近成功" value={server.last_success_at ?? "—"} />
        </dl>
        <details
          className="mt-4 border-t pt-3"
          style={{ borderColor: "var(--border-subtle)" }}
        >
          <summary
            className="cursor-pointer select-none text-xs"
            style={{ color: "var(--text-secondary)" }}
          >
            技术细节
          </summary>
          <dl className="m-0 mt-2 grid grid-cols-1 gap-x-8 gap-y-2 text-sm sm:grid-cols-2">
            <MetaRow label="服务标识" value={server.server_id} />
            <MetaRow
              label="配置版本"
              value={String(server.config_revision)}
            />
            <MetaRow
              label="发现版本"
              value={String(server.discovery_revision)}
            />
            <MetaRow label="创建时间" value={server.created_at} />
            <MetaRow label="更新时间" value={server.updated_at} />
          </dl>
        </details>
      </ConsoleCard>
    </section>
  );
}
