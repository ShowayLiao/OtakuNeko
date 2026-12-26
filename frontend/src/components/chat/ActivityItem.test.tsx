import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { ChatActivity } from "@/lib/activityTimeline";
import ActivityItem from "./ActivityItem";

function makeToolActivity(overrides: Partial<ChatActivity> = {}): ChatActivity {
  return {
    id: "tool-1",
    kind: "tool",
    status: "error",
    label: "工具",
    summary: "Bangumi 资料查询",
    family: "catalog",
    capabilityId: "bangumi.api",
    actionId: "query",
    durationMs: 240,
    errorCode: "upstream_timeout",
    ...overrides,
  };
}

describe("ActivityItem tool failure styling", () => {
  it("renders tool failure summary in normal text color and failure label/icon in muted blue-grey", () => {
    const { container } = render(<ActivityItem activity={makeToolActivity()} />);

    const summary = screen.getByText("Bangumi 资料查询");
    expect(summary.className).toContain("text-[var(--chat-text)]");
    expect(summary.className).not.toContain("var(--chat-danger)");

    const failureLabel = screen.getByText("失败");
    expect(failureLabel.className).toContain("text-[var(--chat-tool-error)]");
    expect(failureLabel.className).not.toContain("var(--chat-danger)");

    const icons = Array.from(container.querySelectorAll("svg"));
    const xIcon = icons.find((icon) => icon.classList.contains("lucide-circle-x"));
    expect(xIcon).toBeTruthy();
    expect(xIcon?.getAttribute("style")).toContain("var(--chat-tool-error)");
    expect(xIcon?.getAttribute("style")).not.toContain("var(--chat-danger)");

    // Expandable details continue to work.
    fireEvent.click(screen.getByRole("button", { name: "工具 Bangumi 资料查询详情" }));
    expect(screen.getByText("upstream_timeout")).toBeTruthy();
  });

  it("keeps policy-denied rows visually distinct from ordinary tool failures", () => {
    const { container } = render(
      <ActivityItem
        activity={makeToolActivity({
          id: "tool-denied",
          status: "denied",
          summary: "写入收藏记录",
        })}
      />,
    );

    const deniedLabel = screen.getByText("已拒绝");
    expect(deniedLabel.className).toContain("text-[var(--chat-danger)]");

    const banIcon = Array.from(container.querySelectorAll("svg")).find((icon) =>
      icon.classList.contains("lucide-ban"),
    );
    expect(banIcon?.getAttribute("style")).toContain("var(--chat-danger)");
  });

  it("preserves duration and muted cancelled styling", () => {
    render(
      <ActivityItem
        activity={makeToolActivity({
          id: "tool-cancelled",
          status: "cancelled",
          summary: "搜索会话历史",
          durationMs: 120,
        })}
      />,
    );

    expect(screen.getByText("120ms")).toBeTruthy();
    expect(screen.getByText("搜索会话历史").className).toContain(
      "text-[var(--chat-text-tertiary)]",
    );
  });
});
