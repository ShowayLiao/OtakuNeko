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
    <div className="flex shrink-0 flex-col items-end gap-1.5">
      <label className="flex items-center gap-2 text-xs" style={{ color: "var(--text-secondary)" }}>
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
