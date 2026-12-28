"use client";

import { useState, type ReactNode } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Button, theme } from "antd";
import { ChevronDown, ChevronRight, ChevronUp, RefreshCw, Server } from "lucide-react";

import { MetaTag } from "@/components/ui/MetaList";
import { ServerIcon } from "@/components/ui/ServerIcon";
import { StatusTag } from "@/components/ui/StatusTag";
import { ConsoleCard } from "@/features/AIConsole/ConsolePage";
import type {
  McpCatalogServerView,
  McpRegisteredServerView,
} from "@/services/v2/mcp";

import {
  MCP_AUTH_LABELS,
  MCP_ERROR_MESSAGES,
  MCP_REGISTERED_ORIGIN_LABEL,
  MCP_REGISTERED_STATUS_LABELS,
  MCP_SERVER_ORIGIN_LABELS,
  MCP_SERVER_STATUS_LABELS,
  MCP_SERVER_TRANSPORT_LABELS,
} from "./data";
import { REGISTERED_SERVER_DETAIL_PATH } from "./integrationsServers";

/** 内置服务连接状态：已连接用成功色，其余保持中性。 */
export function BuiltinStatusTag({ server }: { server: McpCatalogServerView }) {
  return (
    <StatusTag
      testId={`mcp-server-status-${server.server_id}`}
      tone={server.status === "connected" ? "success" : "neutral"}
    >
      {MCP_SERVER_STATUS_LABELS[server.status]}
    </StatusTag>
  );
}

/** 用户注册服务状态：可用成功色；异常/重授权用错误色，其余中性。 */
export function RegisteredStatusTag({
  server,
}: {
  server: McpRegisteredServerView;
}) {
  const tone =
    server.status === "available"
      ? "success"
      : server.status === "degraded" ||
          server.status === "error" ||
          server.status === "reauth_required"
        ? "error"
        : "neutral";
  return (
    <StatusTag testId={`registered-server-status-${server.server_id}`} tone={tone}>
      {MCP_REGISTERED_STATUS_LABELS[server.status]}
    </StatusTag>
  );
}

/** 卡片右侧「管理」入口：仅用主色文字与箭头，不额外增加按钮。 */
function ManageHint({ testId }: { testId?: string }) {
  const { token } = theme.useToken();
  return (
    <span
      data-testid={testId}
      className="inline-flex shrink-0 items-center gap-0.5 text-sm font-medium"
      style={{ color: token.colorPrimaryText }}
    >
      管理
      <ChevronRight size={15} aria-hidden="true" />
    </span>
  );
}

interface IntegrationCardProps {
  /** 有独立详情页时传 href；没有详情页的内置服务只展示信息。 */
  href?: string;
  testId: string;
  icon: ReactNode;
  name: string;
  description: string;
  /** URL 等长文本需要强制换行，避免窄屏溢出。 */
  breakAll?: boolean;
  meta: ReactNode;
  manageTestId?: string;
}

/** 内置服务卡片，保证与服务列表其它条目视觉一致。 */
export function IntegrationCard({
  href,
  testId,
  icon,
  name,
  description,
  breakAll = false,
  meta,
  manageTestId,
}: IntegrationCardProps) {
  const [hovered, setHovered] = useState(false);

  const body = (
    <ConsoleCard
      style={
        href
          ? {
              background: hovered
                ? "var(--surface-hover)"
                : "var(--surface-main)",
            }
          : undefined
      }
    >
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex min-w-0 flex-1 items-start gap-3 sm:items-center">
          <span
            aria-hidden="true"
            className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl sm:h-11 sm:w-11"
            style={{
              background: "var(--surface-hover)",
              border: "1px solid var(--border-subtle)",
              color: "var(--text-secondary)",
            }}
          >
            {icon}
          </span>
          <div className="min-w-0 flex-1">
            <h3
              className="text-sm font-semibold"
              style={{ color: "var(--text-primary)" }}
            >
              {name}
            </h3>
            <p
              className={`mt-1 text-[13px] leading-5 ${breakAll ? "break-all" : ""}`}
              style={{ color: "var(--text-secondary)" }}
            >
              {description}
            </p>
            <div className="mt-2 flex flex-wrap items-center gap-1.5">
              {meta}
            </div>
          </div>
        </div>
        {href ? (
          <div className="flex justify-end sm:shrink-0">
            <ManageHint testId={manageTestId} />
          </div>
        ) : null}
      </div>
    </ConsoleCard>
  );

  if (!href) {
    return <div data-testid={testId}>{body}</div>;
  }

  return (
    <Link
      href={href}
      data-testid={testId}
      className="block rounded-xl focus-visible:outline-2 focus-visible:outline-offset-2"
      onMouseEnter={() => setHovered(true)}
      onMouseLeave={() => setHovered(false)}
    >
      {body}
    </Link>
  );
}

/** 内置但未连接的服务：保留配置信息，便于用户排查而不是“消失”。 */
export function DiagnosticCard({ server }: { server: McpCatalogServerView }) {
  const { token } = theme.useToken();
  const rows = [
    { key: "server-id", label: "服务标识", value: server.server_id },
    {
      key: "status",
      label: "连接状态",
      value: MCP_SERVER_STATUS_LABELS[server.status],
    },
    { key: "error-code", label: "错误码", value: server.error_code ?? "—" },
    {
      key: "last-success-at",
      label: "最近成功",
      value: server.last_success_at ?? "—",
    },
  ];

  return (
    <div data-testid={`mcp-server-diagnostic-${server.server_id}`}>
      <ConsoleCard>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex min-w-0 items-center gap-3">
            <span
              aria-hidden="true"
              className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl"
              style={{
                background: "var(--surface-hover)",
                border: "1px solid var(--border-subtle)",
                color: "var(--text-secondary)",
              }}
            >
              <ServerIcon server={server} size={20} />
            </span>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-1.5">
                <span
                  className="text-sm font-semibold"
                  style={{ color: "var(--text-primary)" }}
                >
                  {server.name ?? server.server_id}
                </span>
                <MetaTag>{MCP_SERVER_ORIGIN_LABELS[server.origin]}</MetaTag>
                <BuiltinStatusTag server={server} />
              </div>
              {server.description ? (
                <p
                  className="mt-1 text-[13px] leading-5"
                  style={{ color: "var(--text-secondary)" }}
                >
                  {server.description}
                </p>
              ) : null}
            </div>
          </div>
        </div>
        <dl
          className="m-0 mt-3 grid grid-cols-1 gap-x-6 gap-y-1.5 border-t pt-3 text-sm sm:grid-cols-2"
          style={{ borderColor: "var(--border-subtle)" }}
        >
          {rows.map((row) => (
            <div
              key={row.key}
              className="flex flex-wrap items-baseline justify-between gap-2"
              data-testid={`diagnostic-${server.server_id}-${row.key}`}
            >
              <dt style={{ color: token.colorTextTertiary }}>{row.label}</dt>
              <dd
                className="m-0 break-all font-mono text-xs"
                style={{ color: token.colorText }}
              >
                {row.value}
              </dd>
            </div>
          ))}
        </dl>
      </ConsoleCard>
    </div>
  );
}

/** 用户添加的服务：状态/工具数来自后端，操作全部走注册 API。 */
export function RegisteredServerCard({
  server,
  busy,
  onRefresh,
  onDelete,
}: {
  server: McpRegisteredServerView;
  busy: boolean;
  onRefresh: () => void;
  onDelete: () => void;
}) {
  const { token } = theme.useToken();
  const router = useRouter();
  const [errorExpanded, setErrorExpanded] = useState(false);
  const detailHref = `${REGISTERED_SERVER_DETAIL_PATH}/${encodeURIComponent(
    server.server_id,
  )}`;
  const editHref = `${detailHref}?edit=1`;
  const hasOAuth = server.auth_type === "oauth";

  return (
    <div data-testid={`registered-server-card-${server.server_id}`}>
      <ConsoleCard>
        <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
          <div className="flex min-w-0 flex-1 items-start gap-3">
            <span
              aria-hidden="true"
              className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl"
              style={{
                background: "var(--surface-hover)",
                color: "var(--text-secondary)",
              }}
            >
              <Server size={22} aria-hidden="true" />
            </span>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-1.5">
                <span
                  className="text-sm font-semibold"
                  style={{ color: "var(--text-primary)" }}
                >
                  {server.display_name}
                </span>
                <MetaTag>{MCP_REGISTERED_ORIGIN_LABEL}</MetaTag>
                <RegisteredStatusTag server={server} />
                {!server.enabled ? <MetaTag>已停用</MetaTag> : null}
              </div>
              <p
                className="mt-1 break-all text-[13px] leading-5"
                style={{ color: "var(--text-secondary)" }}
              >
                {server.endpoint}
              </p>
              <div className="mt-2 flex flex-wrap items-center gap-1.5">
                <MetaTag>
                  {MCP_SERVER_TRANSPORT_LABELS[
                    server.transport as keyof typeof MCP_SERVER_TRANSPORT_LABELS
                  ] ?? server.transport}
                </MetaTag>
                <MetaTag>{MCP_AUTH_LABELS[server.auth_type]}</MetaTag>
                <MetaTag>{`${server.tool_count} 个工具`}</MetaTag>
              </div>
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-start gap-1 sm:justify-end">
            <Button
              size="small"
              type="text"
              data-testid={`registered-server-detail-${server.server_id}`}
              onClick={() => router.push(detailHref)}
            >
              详情
            </Button>
            <Button
              size="small"
              type="text"
              data-testid={`registered-server-edit-${server.server_id}`}
              onClick={() => router.push(editHref)}
            >
              编辑
            </Button>
            <Button
              size="small"
              type="text"
              icon={<RefreshCw size={14} aria-hidden="true" />}
              loading={busy}
              data-testid={`registered-server-refresh-${server.server_id}`}
              onClick={onRefresh}
            >
              刷新
            </Button>
            {hasOAuth ? (
              <Button
                size="small"
                type="text"
                data-testid={`registered-server-authorize-${server.server_id}`}
                onClick={() => router.push(detailHref)}
              >
                {server.auth_status === "authorized" ? "授权管理" : "授权"}
              </Button>
            ) : null}
            <Button
              size="small"
              type="text"
              danger
              data-testid={`registered-server-delete-${server.server_id}`}
              onClick={onDelete}
            >
              删除
            </Button>
          </div>
        </div>

        {server.last_error_code ? (
          <div
            className="mt-3 border-t pt-2"
            style={{ borderColor: "var(--border-subtle)" }}
          >
            <Button
              size="small"
              type="text"
              data-testid={`registered-server-error-toggle-${server.server_id}`}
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
            {errorExpanded ? (
              <dl
                className="m-0 mt-1 grid grid-cols-1 gap-x-6 gap-y-1 text-sm sm:grid-cols-2"
                data-testid={`registered-server-error-${server.server_id}`}
              >
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <dt style={{ color: token.colorTextTertiary }}>错误码</dt>
                  <dd className="m-0 break-all font-mono text-xs">
                    {server.last_error_code}
                  </dd>
                </div>
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <dt style={{ color: token.colorTextTertiary }}>错误说明</dt>
                  <dd className="m-0 text-xs">
                    {MCP_ERROR_MESSAGES[server.last_error_code] ??
                      "未知错误，请查看后端日志。"}
                  </dd>
                </div>
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <dt style={{ color: token.colorTextTertiary }}>最近检查</dt>
                  <dd className="m-0 break-all font-mono text-xs">
                    {server.last_checked_at ?? "—"}
                  </dd>
                </div>
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <dt style={{ color: token.colorTextTertiary }}>最近成功</dt>
                  <dd className="m-0 break-all font-mono text-xs">
                    {server.last_success_at ?? "—"}
                  </dd>
                </div>
              </dl>
            ) : null}
          </div>
        ) : null}
      </ConsoleCard>
    </div>
  );
}
