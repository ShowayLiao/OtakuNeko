"use client";

import { ConsoleCard } from "@/features/AIConsole/ConsolePage";
import type { McpCatalogServerView } from "@/services/v2/mcp";

import { MCP_SERVER_ORIGIN_LABELS, MCP_SERVER_STATUS_LABELS } from "./data";

/** `connection_settings` 区块：只展示通用连接信息，不输出任何密钥或内部地址。 */
export function McpConnectionSettingsSection({
  server,
}: {
  server: McpCatalogServerView;
}) {
  const rows: { key: string; label: string; value: string }[] = [
    { key: "server-id", label: "服务标识", value: server.server_id },
    {
      key: "origin",
      label: "服务来源",
      value: MCP_SERVER_ORIGIN_LABELS[server.origin],
    },
    { key: "status", label: "连接状态", value: MCP_SERVER_STATUS_LABELS[server.status] },
    { key: "transport", label: "传输方式", value: "streamable-http" },
    { key: "auth", label: "认证方式", value: "internal_harness" },
    { key: "error-code", label: "错误码", value: server.error_code ?? "—" },
    {
      key: "last-success-at",
      label: "最近成功",
      value: server.last_success_at ?? "—",
    },
  ];

  return (
    <section aria-label="连接设置">
      <ConsoleCard>
        <dl className="m-0 flex flex-col gap-2.5">
          {rows.map((row) => (
            <div
              key={row.key}
              className="flex flex-wrap items-baseline justify-between gap-2 text-sm"
              data-testid={`setting-row-${row.key}`}
            >
              <dt style={{ color: "var(--text-secondary)" }}>{row.label}</dt>
              <dd
                className="m-0 break-all font-mono text-xs"
                style={{ color: "var(--text-primary)" }}
              >
                {row.value}
              </dd>
            </div>
          ))}
        </dl>
      </ConsoleCard>
    </section>
  );
}
