"use client";

import { theme } from "antd";

import { MetaTag } from "@/components/ui/MetaList";
import {
  ConsoleCard,
  ConsoleEmptyHint,
  ConsoleSectionHeader,
} from "@/features/AIConsole/ConsolePage";
import type { McpToolView } from "@/services/v2/mcp";

function McpToolRows({ tools }: { tools: McpToolView[] }) {
  const { token } = theme.useToken();
  return (
    <div className="flex flex-col">
      {tools.map((tool) => (
        <div
          key={tool.name}
          data-testid={`tool-row-${tool.name}`}
          className="flex flex-wrap items-start justify-between gap-2 border-b py-3 first:pt-0 last:border-b-0 last:pb-0"
          style={{ borderColor: "var(--border-subtle)" }}
        >
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-sm font-semibold" style={{ color: "var(--text-primary)" }}>
                {tool.title ?? tool.name}
              </span>
              <span className="font-mono text-xs" style={{ color: token.colorTextTertiary }}>
                {tool.name}
              </span>
            </div>
            {tool.description ? (
              <p className="mt-1 text-[13px] leading-5" style={{ color: "var(--text-secondary)" }}>
                {tool.description}
              </p>
            ) : null}
          </div>
          <MetaTag testId={`tool-read-only-${tool.name}`}>
            {tool.read_only ? "只读" : "可写"}
          </MetaTag>
        </div>
      ))}
    </div>
  );
}

/** 真实工具列表：只读展示后端发现结果，不提供启停开关。 */
export function McpToolsSection({
  serverId,
  tools,
}: {
  serverId: string;
  tools: McpToolView[] | null;
}) {
  if (tools === null) {
    return (
      <ConsoleEmptyHint testId="mcp-tools-unknown">
        工具列表未知（服务未连接或发现失败）。
      </ConsoleEmptyHint>
    );
  }
  if (tools.length === 0) {
    return <ConsoleEmptyHint testId="mcp-tools-empty">0 个工具</ConsoleEmptyHint>;
  }

  if (serverId === "otakuneko-media") {
    const groups = [
      { id: "catalog", title: "本地媒体目录", matches: (name: string) => name.startsWith("media_") },
      { id: "library", title: "个人收藏", matches: (name: string) => name.startsWith("library_") },
      { id: "progress", title: "观看进度", matches: (name: string) => name.startsWith("progress_") },
    ];
    const groupedNames = new Set<string>();
    const rows = groups.map((group) => {
      const items = tools.filter((tool) => group.matches(tool.name));
      items.forEach((tool) => groupedNames.add(tool.name));
      return { id: group.id, title: group.title, items };
    });
    const otherTools = tools.filter((tool) => !groupedNames.has(tool.name));
    if (otherTools.length > 0) rows.push({ id: "other", title: "其他本地能力", items: otherTools });
    return (
      <div className="flex flex-col gap-5" aria-label="工具列表">
        <p className="m-0 text-xs" style={{ color: "var(--text-secondary)" }} data-testid="mcp-tools-count">
          {tools.length} 个工具
        </p>
        {rows.map((group) => (
          <section key={group.id} data-testid={`mcp-tool-group-${group.id}`} aria-label={group.title}>
            <ConsoleSectionHeader title={group.title} meta={`${group.items.length} 个工具`} />
            {group.items.length > 0 ? (
              <ConsoleCard><McpToolRows tools={group.items} /></ConsoleCard>
            ) : (
              <ConsoleEmptyHint>0 个工具</ConsoleEmptyHint>
            )}
          </section>
        ))}
      </div>
    );
  }

  return (
    <section aria-label="工具列表">
      <p className="m-0 mb-2 text-xs" style={{ color: "var(--text-secondary)" }} data-testid="mcp-tools-count">
        {tools.length} 个工具
      </p>
      <ConsoleCard><McpToolRows tools={tools} /></ConsoleCard>
    </section>
  );
}
