"use client";

import { Button, theme } from "antd";
import { ChevronDown, ChevronUp } from "lucide-react";

import {
  ConsoleEmptyHint,
  ConsoleSectionHeader,
} from "@/features/AIConsole/ConsolePage";
import { MetaTag } from "@/components/ui/MetaList";
import type { McpRegisteredToolView } from "@/services/v2/mcp";

import type { ExternalMcpDetailState } from "./useExternalMcpDetail";

/** 工具条目：展示后端发现的工具与可折叠的 input_schema。 */
function ToolCard({
  tool,
  expanded,
  onToggle,
}: {
  tool: McpRegisteredToolView;
  expanded: boolean;
  onToggle: () => void;
}) {
  const { token } = theme.useToken();
  const readOnlyLabel =
    tool.read_only_hint === true
      ? "只读"
      : tool.read_only_hint === false
        ? "可写"
        : "读写未知";
  return (
    <div
      className="border-b py-4 first:pt-0 last:border-b-0 last:pb-0"
      style={{ borderColor: "var(--border-subtle)" }}
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <span
              className="text-sm font-semibold"
              style={{ color: "var(--text-primary)" }}
            >
              {tool.title ?? tool.tool_name}
            </span>
            <MetaTag>{readOnlyLabel}</MetaTag>
            <MetaTag mono>{tool.capability_version}</MetaTag>
          </div>
          <p
            className="m-0 mt-1 break-all font-mono text-xs"
            style={{ color: token.colorTextTertiary }}
          >
            {tool.tool_name}
          </p>
          {tool.description ? (
            <p
              className="m-0 mt-1 text-[13px] leading-5"
              style={{ color: "var(--text-secondary)" }}
            >
              {tool.description}
            </p>
          ) : null}
        </div>
        <Button
          size="small"
          type="text"
          data-testid={`tool-schema-toggle-${tool.tool_name}`}
          icon={
            expanded ? (
              <ChevronUp size={14} aria-hidden="true" />
            ) : (
              <ChevronDown size={14} aria-hidden="true" />
            )
          }
          onClick={onToggle}
        >
          {expanded ? "收起 Schema" : "查看 Schema"}
        </Button>
      </div>
      {expanded ? (
        <pre
          data-testid={`tool-schema-${tool.tool_name}`}
          className="m-0 mt-2 max-h-80 overflow-auto rounded-md border p-3 text-xs"
          style={{
            borderColor: "var(--border-subtle)",
            color: "var(--text-primary)",
          }}
        >
          {JSON.stringify(tool.input_schema, null, 2)}
        </pre>
      ) : null}
    </div>
  );
}

/** Discovered tools for a user-added MCP server, with per-tool schema expansion. */
export function ExternalMcpToolsSection({
  detail,
}: {
  detail: ExternalMcpDetailState;
}) {
  const { server, expandedTools, setExpandedTools } = detail;
  if (!server) return null;
  const tools = server.tools;

  return (
    <section aria-label="工具">
      <ConsoleSectionHeader
        title="工具"
        meta={`${server.tool_count} 个工具`}
      />
      <div className="flex flex-col">
        {tools.length === 0 ? (
          <ConsoleEmptyHint testId="external-tools-empty">
            该服务未声明任何工具。
          </ConsoleEmptyHint>
        ) : (
          tools.map((tool) => (
            <ToolCard
              key={tool.tool_name}
              tool={tool}
              expanded={expandedTools.includes(tool.tool_name)}
              onToggle={() =>
                setExpandedTools((names) =>
                  names.includes(tool.tool_name)
                    ? names.filter((name) => name !== tool.tool_name)
                    : [...names, tool.tool_name],
                )
              }
            />
          ))
        )}
      </div>
    </section>
  );
}
