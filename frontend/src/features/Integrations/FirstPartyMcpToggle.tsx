"use client";

import { useState } from "react";
import { Alert, Switch } from "antd";

import { mcpService } from "@/services/v2/mcp";

export function FirstPartyMcpToggle({
  serverId,
  enabled,
  onChanged,
}: {
  serverId: string;
  enabled: boolean | null | undefined;
  onChanged: (enabled: boolean) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (enabled === null || enabled === undefined) {
    return (
      <span
        className="shrink-0 text-xs"
        style={{ color: "var(--text-secondary)" }}
        data-testid={`mcp-agent-state-unknown-${serverId}`}
      >
        Agent 状态未知
      </span>
    );
  }

  return (
    <div
      className="flex w-full shrink-0 flex-col items-stretch gap-1.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-main)] px-4 py-2.5 sm:w-auto sm:items-end sm:rounded-none sm:border-0 sm:bg-transparent sm:p-0"
    >
      <label
        className="flex w-full items-center justify-between gap-2 text-xs sm:w-auto sm:justify-end"
        style={{ color: "var(--text-secondary)" }}
      >
        <span>Agent 启用</span>
        <Switch
          size="small"
          checked={enabled}
          loading={busy}
          disabled={busy}
          aria-label={`${serverId} Agent 启用`}
          data-testid={`mcp-agent-toggle-${serverId}`}
          onChange={(next) => {
            setBusy(true);
            setError(null);
            void mcpService
              .setAgentEnabled(serverId, next)
              .then((result) => onChanged(result.agent_enabled))
              .catch(() => setError("无法更新 Agent 启用状态，请刷新后重试。"))
              .finally(() => setBusy(false));
          }}
        />
      </label>
      {error ? (
        <Alert
          type="error"
          showIcon
          message={error}
          data-testid={`mcp-agent-toggle-error-${serverId}`}
        />
      ) : null}
    </div>
  );
}
