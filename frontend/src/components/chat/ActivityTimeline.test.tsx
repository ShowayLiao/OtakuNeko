import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  activitiesFromEvents,
  COMPACTION_ACTIVITY_ID_PREFIX,
  type ChatActivity,
} from "@/lib/activityTimeline";
import type { AgentEventEnvelope } from "@/services/agent/client";

import ActivityTimeline from "./ActivityTimeline";
import AgentMessageRenderer from "./AgentMessageRenderer";

const OPERATION_ID = "cmp:run-1:llm-summary-v1:fact-7";

function compactionActivity(
  overrides: Partial<ChatActivity> = {},
): ChatActivity {
  return {
    id: `${COMPACTION_ACTIVITY_ID_PREFIX}${OPERATION_ID}`,
    kind: "compaction",
    status: "success",
    label: "上下文",
    summary: "上下文压缩完成 · 128K → 47K",
    family: "compaction",
    tokensBefore: 128_000,
    tokensAfter: 47_000,
    entryCount: 12,
    ...overrides,
  };
}

function agentEvent(
  event_type: string,
  payload: Record<string, unknown>,
): AgentEventEnvelope {
  return {
    schema_version: "1.0",
    event_id: `event-${event_type}`,
    run_id: "run-1",
    sequence: 1,
    event_type,
    payload_type: "TestPayload",
    durability: "durable_fact",
    payload,
  };
}

function expandTimeline(): void {
  fireEvent.click(screen.getByRole("button", { name: /项活动/ }));
}

describe("ActivityTimeline Personal memory rows", () => {
  const tool = {
    invocation_id: "memory-invocation",
    capability_id: "personal.memory.propose",
    action_id: "propose",
  };
  const intent = agentEvent("tool.intent", tool);

  it("shows a pending memory approval without claiming the write has started", () => {
    render(
      <ActivityTimeline
        activities={activitiesFromEvents([
          agentEvent("approval.requested", { ...tool, approval_id: "approval-1" }),
        ])}
        isLive
        hasContent={false}
      />,
    );

    expect(screen.getByText("等待批准 · 记忆偏好")).toBeTruthy();
    expect(screen.queryByText("正在记忆偏好")).toBeNull();
  });

  it("shows the write in progress, then confirms the save from its tool result", () => {
    const { rerender } = render(
      <ActivityTimeline
        activities={activitiesFromEvents([
          agentEvent("model.started", { model_call_id: "model-1" }),
          intent,
        ])}
        isLive
        hasContent={false}
      />,
    );

    expect(screen.getByText("正在记忆偏好")).toBeTruthy();
    expect(screen.getByRole("button", { name: /项活动 · 正在记忆偏好/ })).toBeTruthy();
    expect(screen.queryByText("已保存记忆")).toBeNull();

    rerender(
      <ActivityTimeline
        activities={activitiesFromEvents([
          intent,
          agentEvent("tool.completed", { invocation_id: tool.invocation_id }),
          intent,
        ])}
        isLive={false}
        terminalStatus="succeeded"
        hasContent
      />,
    );
    expandTimeline();
    expect(screen.getAllByText("已保存记忆")).toHaveLength(1);
    expect(screen.queryByText("正在记忆偏好")).toBeNull();
  });

  it.each([
    { result: "tool.failed", label: "失败" },
    { result: "tool.unknown_outcome", label: "结果未知" },
    { result: undefined, label: "结果未知" },
  ])("never claims a save without a successful tool event ($result)", ({ result, label }) => {
    render(
      <ActivityTimeline
        activities={activitiesFromEvents(
          result ? [intent, agentEvent(result, tool)] : [intent],
        )}
        isLive={false}
        terminalStatus="succeeded"
        hasContent
      />,
    );

    expandTimeline();
    expect(screen.getByText(label)).toBeTruthy();
    expect(screen.queryByText("已保存记忆")).toBeNull();
    expect(screen.queryByText("正在记忆偏好")).toBeNull();
  });
});

describe("ActivityTimeline context compaction rows", () => {
  it("keeps a completed compaction collapsed until the timeline is expanded", () => {
    render(
      <ActivityTimeline
        activities={[compactionActivity()]}
        isLive={false}
        terminalStatus="succeeded"
        hasContent
      />,
    );

    expect(screen.getByText(/1 项活动 · 已完成/)).toBeTruthy();
    expect(screen.queryByText("上下文压缩完成 · 128K → 47K")).toBeNull();

    expandTimeline();
    expect(screen.getByText("上下文")).toBeTruthy();
    expect(screen.getByText("上下文压缩完成 · 128K → 47K")).toBeTruthy();
  });

  it("shows a running compaction row while the summary is being generated", () => {
    render(
      <ActivityTimeline
        activities={[
          compactionActivity({
            status: "running",
            summary: "正在生成上下文摘要",
            tokensAfter: undefined,
          }),
        ]}
        isLive
        hasContent={false}
      />,
    );

    expect(screen.getByText(/正在整理上下文/)).toBeTruthy();
    expect(screen.getByText("正在生成上下文摘要")).toBeTruthy();
  });

  it("surfaces a failed compaction with its safe error code in the details", () => {
    render(
      <ActivityTimeline
        activities={[
          compactionActivity({
            status: "error",
            summary: "上下文压缩失败",
            tokensAfter: undefined,
            errorCode: "context_summary_failed",
          }),
        ]}
        isLive={false}
        terminalStatus="failed"
        hasContent
      />,
    );

    expandTimeline();
    expect(screen.getByText("上下文压缩失败")).toBeTruthy();
    expect(screen.getByText("失败")).toBeTruthy();

    fireEvent.click(
      screen.getByRole("button", { name: "上下文 上下文压缩失败详情" }),
    );
    expect(screen.getByText("错误")).toBeTruthy();
    expect(screen.getByText("context_summary_failed")).toBeTruthy();
    expect(screen.getByText("状态")).toBeTruthy();
  });

  it("renders nothing (no crash) for an unknown event type from a newer backend", () => {
    const unknown = agentEvent("context.compaction.recovered", {
      operation_id: OPERATION_ID,
      strategy: "llm-summary-v1",
    });
    const activities = activitiesFromEvents([unknown]);
    expect(activities).toEqual([]);

    const { container } = render(
      <ActivityTimeline
        activities={activities}
        isLive={false}
        terminalStatus="succeeded"
        hasContent
      />,
    );
    expect(container.innerHTML).toBe("");
  });

  it("still renders existing model and tool activities", () => {
    const events = [
      agentEvent("model.started", { model_call_id: "model-1" }),
      agentEvent("tool.intent", {
        invocation_id: "inv-1",
        capability_id: "session.conversation.search",
      }),
    ];
    const activities = activitiesFromEvents(events);
    render(
      <ActivityTimeline
        activities={activities}
        isLive={false}
        terminalStatus="succeeded"
        hasContent
      />,
    );
    expect(screen.getByText(/2 项活动 · 已完成/)).toBeTruthy();
    expandTimeline();
    expect(screen.getByText("思考")).toBeTruthy();
    expect(screen.getByText("工具")).toBeTruthy();
    expect(screen.getByText("搜索会话历史")).toBeTruthy();
  });

  it("renders a single settled compaction row after a duplicated durable replay", () => {
    const events = [
      agentEvent("context.compaction.started", {
        operation_id: OPERATION_ID,
        strategy: "llm-summary-v1",
        ordinal: 1,
        phase: "preparing",
      }),
      agentEvent("context.compaction.progress", {
        operation_id: OPERATION_ID,
        strategy: "llm-summary-v1",
        ordinal: 1,
        phase: "summarizing",
        model_call_id: "model-2",
      }),
      agentEvent("context.compaction.completed", {
        operation_id: OPERATION_ID,
        strategy: "llm-summary-v1",
        ordinal: 1,
        estimated_tokens_before: 128_000,
        estimated_tokens_after: 47_000,
        duration_ms: 812,
        entry_count: 12,
      }),
    ];
    const replayed = activitiesFromEvents([...events, ...events]);
    expect(replayed).toHaveLength(1);

    render(
      <ActivityTimeline
        activities={replayed}
        isLive={false}
        terminalStatus="succeeded"
        hasContent
      />,
    );

    expect(screen.getByText(/1 项活动 · 已完成/)).toBeTruthy();
    expandTimeline();
    expect(screen.getAllByText("上下文摘要已生成")).toHaveLength(1);
    expect(screen.queryByText(/128K → 47K/)).toBeNull();
  });

  it("shows the failed row instead of a spinner after started then failed replay", () => {
    const events = [
      agentEvent("context.compaction.started", {
        operation_id: OPERATION_ID,
        strategy: "llm-summary-v1",
        ordinal: 1,
        phase: "preparing",
      }),
      agentEvent("context.compaction.failed", {
        operation_id: OPERATION_ID,
        strategy: "llm-summary-v1",
        ordinal: 1,
        error_code: "run_interrupted",
      }),
    ];
    const replayed = activitiesFromEvents([...events, ...events]);

    render(
      <ActivityTimeline
        activities={replayed}
        isLive={false}
        terminalStatus="failed"
        hasContent
      />,
    );

    expandTimeline();
    expect(screen.getByText("上下文摘要生成失败")).toBeTruthy();
    expect(screen.queryByText("正在生成上下文摘要")).toBeNull();
  });
});

describe("ActivityTimeline waiting reconciliation", () => {
  const intent = agentEvent("tool.intent", {
    invocation_id: "reconcile-invocation",
    capability_id: "media.library",
    action_id: "list",
  });

  it("shows the parked state without a synthetic waiting-for-model row", () => {
    render(
      <ActivityTimeline
        activities={activitiesFromEvents([intent])}
        isLive
        hasContent={false}
        waitingReconciliation
      />,
    );

    expect(
      screen.getByRole("button", { name: /1 项活动 · 等待核对结果/ }),
    ).toBeTruthy();
    expect(screen.queryByText("等待模型响应")).toBeNull();
    expect(screen.queryByText("正在执行")).toBeNull();
  });

  it("offers the reconcile action and disables it while pending or unconfigured", () => {
    let reconciled = 0;
    const renderTimeline = (overrides: Record<string, unknown> = {}) => (
      <ActivityTimeline
        activities={activitiesFromEvents([intent])}
        isLive={false}
        hasContent={false}
        waitingReconciliation
        onReconcile={() => {
          reconciled += 1;
        }}
        {...overrides}
      />
    );

    const { rerender } = render(renderTimeline());
    fireEvent.click(screen.getByRole("button", { name: "核对结果并继续" }));
    expect(reconciled).toBe(1);

    rerender(renderTimeline({ reconcilePending: true }));
    expect(
      (screen.getByRole("button", { name: "正在核对..." }) as HTMLButtonElement)
        .disabled,
    ).toBe(true);

    rerender(
      renderTimeline({ reconcileBlockedReason: "请先在 API 设置中选择聊天模型。" }),
    );
    expect(
      (screen.getByRole("button", { name: "核对结果并继续" }) as HTMLButtonElement)
        .disabled,
    ).toBe(true);
    expect(screen.getByText("请先在 API 设置中选择聊天模型。")).toBeTruthy();
  });

  it("keeps the action reachable after a restore that replayed no activity", () => {
    render(
      <ActivityTimeline
        activities={[]}
        isLive={false}
        hasContent={false}
        waitingReconciliation
        onReconcile={() => {}}
      />,
    );

    expect(
      screen.getByRole("button", { name: /等待核对结果/ }),
    ).toBeTruthy();
    expect(screen.getByRole("button", { name: "核对结果并继续" })).toBeTruthy();
  });
});

describe("ActivityTimeline expand motion", () => {
  const activity = compactionActivity();

  it("does not animate the auto-expanded live details", () => {
    render(<ActivityTimeline activities={[activity]} isLive hasContent={false} />);

    expect(
      screen.getByRole("group", { name: "执行过程" }).className,
    ).not.toContain("chat-activity-details-enter");
  });

  it("adds the one-shot entrance class on a user-initiated expand", () => {
    render(<ActivityTimeline activities={[activity]} isLive hasContent={false} />);
    const toggle = screen.getByRole("button", { name: /项活动/ });

    fireEvent.click(toggle);
    expect(screen.queryByRole("group", { name: "执行过程" })).toBeNull();

    fireEvent.click(toggle);
    expect(
      screen.getByRole("group", { name: "执行过程" }).className,
    ).toContain("chat-activity-details-enter");
  });
});

describe("ActivityTimeline live preview window and tool grouping", () => {
  function bangumiTool(index: number, status: ChatActivity["status"] = "success"): ChatActivity {
    return {
      id: `bgm-${index}`,
      kind: "tool",
      status,
      label: "工具",
      summary: "Bangumi 资料查询",
      family: "catalog",
      capabilityId: "bangumi.api",
      actionId: "query",
      durationMs: 100,
    };
  }

  it("groups consecutive succeeded tool calls into one expandable row without hiding failures", () => {
    render(
      <ActivityTimeline
        activities={[
          bangumiTool(1),
          bangumiTool(2),
          bangumiTool(3),
          bangumiTool(4, "error"),
          bangumiTool(5),
        ]}
        isLive={false}
        terminalStatus="failed"
        hasContent={false}
      />,
    );

    // Header keeps the real total activity count.
    const toggle = screen.getByRole("button", { name: /5 项活动/ });
    fireEvent.click(toggle);

    expect(screen.getByText("×3")).toBeTruthy();
    expect(screen.getByText("失败")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: /Bangumi 资料查询.*×3/ }));
    expect(screen.getAllByText("100ms").length).toBeGreaterThanOrEqual(4);
  });

  it("folds older live activities into a gradient-masked history while keeping the latest rows clear", () => {
    const activities: ChatActivity[] = [
      { id: "m1", kind: "thinking", status: "success", label: "思考", summary: "步骤一", family: "thinking" },
      { id: "t1", kind: "tool", status: "success", label: "工具", summary: "步骤二", family: "system", capabilityId: "host.clock" },
      { id: "m2", kind: "thinking", status: "success", label: "思考", summary: "步骤三", family: "thinking" },
      { id: "t2", kind: "tool", status: "success", label: "工具", summary: "步骤四", family: "catalog", capabilityId: "otakuneko.media_search" },
      { id: "m3", kind: "thinking", status: "success", label: "思考", summary: "步骤五", family: "thinking" },
      { id: "m4", kind: "thinking", status: "running", label: "思考", summary: "最新思考", family: "thinking" },
    ];

    render(<ActivityTimeline activities={activities} isLive hasContent={false} />);

    const history = screen.getByTestId("activity-history");
    const toggle = screen.getByRole("button", { name: "查看更早的 2 项活动" });
    expect(history.getAttribute("data-expanded")).toBe("false");
    expect(history.getAttribute("aria-hidden")).toBe("true");
    expect(history.hasAttribute("inert")).toBe(true);
    expect(history.style.height).toBe("68px");
    // Older rows stay mounted under the mask so collapse can fade/clip them
    // instead of deleting them abruptly; they are inert until expanded.
    expect(history.contains(screen.getByText("步骤一"))).toBe(true);
    expect(history.contains(screen.getByText("步骤二"))).toBe(true);
    for (const latest of ["步骤三", "步骤四", "步骤五", "最新思考"]) {
      expect(history.contains(screen.getByText(latest))).toBe(false);
    }
    expect(toggle.className).toContain("chat-activity-history-toggle");
    expect(toggle.className).not.toContain("chat-activity-fade-bar");
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(toggle.getAttribute("aria-controls")).toBe(history.id);

    fireEvent.click(toggle);
    expect(history.getAttribute("data-expanded")).toBe("true");
    expect(history.getAttribute("aria-hidden")).toBeNull();
    expect(history.hasAttribute("inert")).toBe(false);
    expect(screen.getByText("步骤一")).toBeTruthy();
    expect(screen.getByText("步骤二")).toBeTruthy();
    expect(screen.getByText("最新思考")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "只看最新 4 条" }));
    expect(history.getAttribute("data-expanded")).toBe("false");
    expect(history.hasAttribute("inert")).toBe(true);
    // Rows remain mounted while the viewport animates back to the peek height.
    expect(screen.getByText("步骤一")).toBeTruthy();
    expect(screen.getByText("步骤二")).toBeTruthy();
    for (const latest of ["步骤三", "步骤四", "步骤五", "最新思考"]) {
      expect(history.contains(screen.getByText(latest))).toBe(false);
    }
  });
});

describe("ActivityTimeline Run Inspector visibility", () => {
  const sampleActivities: ChatActivity[] = [
    {
      id: "m1",
      kind: "thinking",
      status: "success",
      label: "思考",
      summary: "分析问题",
      family: "thinking",
    },
    {
      id: "t1",
      kind: "tool",
      status: "success",
      label: "工具",
      summary: "查询资料",
      family: "catalog",
      durationMs: 320,
    },
  ];

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("shows the Run Inspector deep link in dev/test mode", () => {
    vi.stubEnv("NODE_ENV", "development");
    render(
      <ActivityTimeline
        activities={sampleActivities}
        isLive={false}
        terminalStatus="succeeded"
        hasContent
        sessionId="session-1"
        runId="run-1"
      />,
    );

    expandTimeline();
    const link = screen.getByRole("link", { name: "在 Run Inspector 中查看" });
    expect(link.getAttribute("href")).toBe(
      "/run-inspector/?session_id=session-1&run_id=run-1",
    );
  });

  it("hides the Run Inspector link in production while keeping thinking, tools, progress, and duration visible", () => {
    vi.stubEnv("NODE_ENV", "production");
    render(
      <AgentMessageRenderer
        activities={sampleActivities}
        isStreaming={false}
        terminalStatus="succeeded"
        hasContent
        sessionId="session-1"
        runId="run-1"
      >
        <p>完成回答</p>
      </AgentMessageRenderer>,
    );

    expandTimeline();
    expect(screen.queryByRole("link", { name: "在 Run Inspector 中查看" })).toBeNull();
    expect(screen.getByText("思考")).toBeTruthy();
    expect(screen.getByText("分析问题")).toBeTruthy();
    expect(screen.getByText("工具")).toBeTruthy();
    expect(screen.getByText("查询资料")).toBeTruthy();
    expect(screen.getByText("320ms")).toBeTruthy();
    expect(screen.getByText("完成回答")).toBeTruthy();
  });

  it("allows explicit opt-in via NEXT_PUBLIC_ENABLE_RUN_INSPECTOR in production", () => {
    vi.stubEnv("NODE_ENV", "production");
    vi.stubEnv("NEXT_PUBLIC_ENABLE_RUN_INSPECTOR", "true");
    render(
      <ActivityTimeline
        activities={sampleActivities}
        isLive={false}
        terminalStatus="succeeded"
        hasContent
        sessionId="session-1"
        runId="run-1"
      />,
    );

    expandTimeline();
    expect(screen.getByRole("link", { name: "在 Run Inspector 中查看" })).toBeTruthy();
  });
});
