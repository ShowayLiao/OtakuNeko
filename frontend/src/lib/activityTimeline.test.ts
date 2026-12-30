import { describe, expect, it } from "vitest";

import type { AgentEventEnvelope } from "@/services/agent/client";

import {
  activitiesFromEvents,
  activityDetailLines,
  applyActivityEvent,
  formatTokenCount,
  hasActivityDetail,
  hasRunningActivity,
  isSettledActivityStatus,
  processStateLabel,
  settleActivities,
  toolFamily,
  toolProgressLabel,
  toolSummary,
  type ChatActivity,
} from "./activityTimeline";

let sequence = 0;

function agentEvent(
  event_type: string,
  payload: Record<string, unknown>,
  overrides: Partial<AgentEventEnvelope> = {},
): AgentEventEnvelope {
  sequence += 1;
  return {
    schema_version: "1.0",
    event_id: `event-${sequence}`,
    run_id: "run-1",
    sequence,
    event_type,
    payload_type: "TestPayload",
    durability: "durable_fact",
    payload,
    ...overrides,
  };
}

const OPERATION_ID = "cmp:run-1:llm-summary-v1:fact-7";

function llmCompaction(eventType: string, payload: Record<string, unknown>) {
  return agentEvent(eventType, {
    operation_id: OPERATION_ID,
    strategy: "llm-summary-v1",
    ordinal: 1,
    summary_version: 2,
    ...payload,
  });
}

function extractiveCompaction(payload: Record<string, unknown>) {
  return agentEvent("context.compaction.completed", {
    operation_id: "cmp:run-1:extractive-v1:model-3",
    strategy: "extractive-v1",
    ordinal: 1,
    ...payload,
  });
}

describe("context compaction activities", () => {
  it("shows a running row while the LLM summary is being generated", () => {
    const started = llmCompaction("context.compaction.started", {
      phase: "preparing",
      estimated_tokens_before: 128_000,
      entry_count: 12,
    });
    const activities = activitiesFromEvents([started]);
    expect(activities).toHaveLength(1);
    expect(activities[0]).toMatchObject({
      id: `activity-compaction-${OPERATION_ID}`,
      kind: "compaction",
      family: "compaction",
      label: "上下文",
      status: "running",
      summary: "正在生成上下文摘要",
      tokensBefore: 128_000,
      entryCount: 12,
    });
  });

  it("keeps the row running after the progress event, then settles on completion", () => {
    const progress = llmCompaction("context.compaction.progress", {
      phase: "summarizing",
      model_call_id: "model-9",
    });
    const completed = llmCompaction("context.compaction.completed", {
      estimated_tokens_before: 128_000,
      estimated_tokens_after: 47_000,
      duration_ms: 812,
      entry_count: 12,
    });

    const running = activitiesFromEvents([progress]);
    expect(running[0]).toMatchObject({
      status: "running",
      summary: "正在生成上下文摘要",
    });

    const settled = activitiesFromEvents([progress, completed]);
    expect(settled).toHaveLength(1);
    expect(settled[0]).toMatchObject({
      id: `activity-compaction-${OPERATION_ID}`,
      status: "success",
      summary: "上下文摘要已生成",
      durationMs: 812,
      tokensBefore: 128_000,
      tokensAfter: 47_000,
      entryCount: 12,
    });
  });

  it("shows comparable estimates only for deterministic compaction", () => {
    const [local, summary] = activitiesFromEvents([
      extractiveCompaction({
        estimated_tokens_before: 128_000,
        estimated_tokens_after: 47_000,
      }),
      llmCompaction("context.compaction.completed", {
        estimated_tokens_after: 500,
      }),
    ]);
    expect(local.summary).toBe("上下文压缩完成 · 128K → 47K");
    expect(activityDetailLines(summary)).toEqual([
      { label: "摘要正文（估算）", value: "500 tokens" },
      { label: "状态", value: "成功" },
    ]);
  });

  it("omits the token range when the backend did not provide both estimates", () => {
    const activities = activitiesFromEvents([
      extractiveCompaction({
        estimated_tokens_after: 52_000,
        entry_count: 9,
      }),
    ]);
    expect(activities).toHaveLength(1);
    expect(activities[0].summary).toBe("上下文压缩完成");
    expect(activities[0].tokensAfter).toBe(52_000);
    expect(activities[0].tokensBefore).toBeUndefined();
  });

  it("does not render a spinner for synchronous extractive truncation", () => {
    const started = agentEvent("context.compaction.started", {
      operation_id: "cmp:run-1:extractive-v1:model-3",
      strategy: "extractive-v1",
      ordinal: 1,
      phase: "preparing",
    });
    expect(activitiesFromEvents([started])).toEqual([]);
  });

  it("renders a failed operation with its safe error code", () => {
    const failed = llmCompaction("context.compaction.failed", {
      error_code: "context_summary_failed",
      duration_ms: 640,
    });
    const [activity] = activitiesFromEvents([failed]);
    expect(activity).toMatchObject({
      status: "error",
      summary: "上下文摘要生成失败",
      errorCode: "context_summary_failed",
      durationMs: 640,
    });
    expect(activityDetailLines(activity)).toEqual(
      expect.arrayContaining([
        { label: "耗时", value: "640ms" },
        { label: "错误", value: "context_summary_failed" },
        { label: "状态", value: "失败" },
      ]),
    );
  });

  it("dedupes replayed durable events and never flips a settled row back to running", () => {
    const started = llmCompaction("context.compaction.started", {
      phase: "preparing",
    });
    const completed = llmCompaction("context.compaction.completed", {
      estimated_tokens_before: 128_000,
      estimated_tokens_after: 47_000,
    });
    const replay = activitiesFromEvents([started, completed, started]);
    expect(replay).toHaveLength(1);
    expect(replay[0].status).toBe("success");
    expect(replay[0].summary).toBe("上下文摘要已生成");
  });

  it("settles an unfinished compaction row when the run is no longer live", () => {
    const running = activitiesFromEvents([
      llmCompaction("context.compaction.started", { phase: "preparing" }),
    ]).map((activity) => ({ ...activity }));
    for (const terminal of ["failed", "cancelled", "timeout", "succeeded"] as const) {
      const settled = settleActivities(running, terminal);
      expect(isSettledActivityStatus(settled[0].status)).toBe(true);
    }
    expect(settleActivities(running, "failed")[0].status).toBe("error");
    expect(settleActivities(running, "cancelled")[0].status).toBe("cancelled");
    expect(settleActivities(running, "timeout")[0].status).toBe("timeout");
    expect(settleActivities(running, "succeeded")[0].status).toBe("success");
    // 旧 transcript 没有 terminal status 时也不能永久 Loading。
    expect(settleActivities(running, null)[0].status).toBe("interrupted");
  });

  it("shows the compaction header while a deterministic operation is running", () => {
    const running = activitiesFromEvents([
      llmCompaction("context.compaction.progress", {
        phase: "summarizing",
        model_call_id: "model-9",
      }),
    ]);
    expect(processStateLabel(running, true, null)).toBe("正在整理上下文");
  });

  it("labels a parked run as waiting for reconciliation instead of the model", () => {
    const running = activitiesFromEvents([
      llmCompaction("context.compaction.progress", {
        phase: "summarizing",
        model_call_id: "model-9",
      }),
    ]);
    // Neither a live nor an idle projection may claim the model is responding.
    expect(processStateLabel(running, true, null, false, true)).toBe(
      "等待核对结果",
    );
    expect(processStateLabel([], false, null, false, true)).toBe(
      "等待核对结果",
    );
  });

  it("ignores unknown and ephemeral events without touching existing rows", () => {
    const known = llmCompaction("context.compaction.completed", {
      estimated_tokens_before: 128_000,
      estimated_tokens_after: 47_000,
    });
    const unknown = agentEvent("context.compaction.recovered", {
      operation_id: OPERATION_ID,
      strategy: "llm-summary-v1",
    });
    const ephemeral = agentEvent(
      "context.compaction.started",
      { operation_id: "cmp:run-1:extractive-v1:model-4", strategy: "extractive-v1" },
      { durability: "ephemeral_delta", sequence: null },
    );
    expect(applyActivityEvent([], unknown)).toBeNull();
    expect(applyActivityEvent([], ephemeral)).toBeNull();
    expect(activitiesFromEvents([known, unknown, ephemeral])).toHaveLength(1);
  });

  it("keeps model.* and tool.* activity projections unchanged", () => {
    const events = [
      agentEvent("model.started", { model_call_id: "model-1" }),
      agentEvent("model.completed", {
        model_call_id: "model-1",
        decision: "invoke",
        latency_ms: 120,
      }),
      agentEvent("tool.intent", {
        invocation_id: "inv-1",
        capability_id: "session.conversation.search",
        action_id: "search",
      }),
      agentEvent("tool.completed", {
        invocation_id: "inv-1",
        capability_id: "session.conversation.search",
        action_id: "search",
        status: "succeeded",
        latency_ms: 40,
      }),
    ];
    const activities = activitiesFromEvents(events);
    expect(activities).toHaveLength(2);
    expect(activities[0]).toMatchObject({
      kind: "thinking",
      status: "success",
      summary: "决定调用工具",
    });
    expect(activities[1]).toMatchObject({
      kind: "tool",
      family: "search",
      status: "success",
      summary: "搜索会话历史",
    });
  });

  it("maps settings.open and settings.edit to friendly Chinese summaries instead of raw capability IDs", () => {
    expect(toolSummary("settings.open")).toBe("打开设置");
    expect(toolSummary("settings.edit")).toBe("调整设置草稿");
    expect(toolProgressLabel("settings.open")).toBe("正在打开设置");
    expect(toolProgressLabel("settings.edit")).toBe("正在调整设置草稿");
    expect(toolFamily("settings.open")).toBe("system");
    expect(toolFamily("settings.edit")).toBe("system");

    const activities = activitiesFromEvents([
      agentEvent("tool.intent", {
        invocation_id: "inv-settings-open",
        capability_id: "settings.open",
      }),
      agentEvent("tool.completed", {
        invocation_id: "inv-settings-open",
        capability_id: "settings.open",
        latency_ms: 12,
      }),
      agentEvent("tool.intent", {
        invocation_id: "inv-settings-edit",
        capability_id: "settings.edit",
      }),
      agentEvent("tool.completed", {
        invocation_id: "inv-settings-edit",
        capability_id: "settings.edit",
        latency_ms: 18,
      }),
    ]);

    expect(activities).toHaveLength(2);
    expect(activities[0]).toMatchObject({
      kind: "tool",
      family: "system",
      status: "success",
      summary: "打开设置",
    });
    expect(activities[1]).toMatchObject({
      kind: "tool",
      family: "system",
      status: "success",
      summary: "调整设置草稿",
    });
  });
});

describe("compaction display helpers", () => {
  it("formats token estimates compactly", () => {
    expect(formatTokenCount(950)).toBe("950");
    expect(formatTokenCount(1280)).toBe("1.3K");
    expect(formatTokenCount(47_000)).toBe("47K");
    expect(formatTokenCount(128_000)).toBe("128K");
    expect(formatTokenCount(1_000_000)).toBe("1M");
    expect(formatTokenCount(1_250_000)).toBe("1.3M");
  });

  it("exposes compaction details only when the backend supplied them", () => {
    const [completed] = activitiesFromEvents([
      llmCompaction("context.compaction.completed", {
        estimated_tokens_before: 128_000,
        estimated_tokens_after: 47_000,
        entry_count: 12,
      }),
    ]);
    expect(hasActivityDetail(completed)).toBe(true);
    expect(activityDetailLines(completed)).toEqual([
      { label: "摘要请求输入（估算）", value: "128K tokens" },
      { label: "摘要正文（估算）", value: "47K tokens" },
      { label: "条目", value: "12" },
      { label: "状态", value: "成功" },
    ]);

    const bare: ChatActivity = {
      id: "activity-compaction-bare",
      kind: "compaction",
      status: "success",
      label: "上下文",
      summary: "上下文压缩完成",
      family: "compaction",
    };
    expect(hasActivityDetail(bare)).toBe(false);
    expect(activityDetailLines(bare)).toEqual([{ label: "状态", value: "成功" }]);
  });
});

describe("reconnect and replay convergence", () => {
  function applyEvents(
    initial: ChatActivity[],
    events: AgentEventEnvelope[],
  ): ChatActivity[] {
    return events.reduce(
      (activities, event) => applyActivityEvent(activities, event) ?? activities,
      initial,
    );
  }

  function runEvents(): AgentEventEnvelope[] {
    return [
      agentEvent("run.started", { status: "running" }),
      agentEvent("model.started", { model_call_id: "model-1" }),
      agentEvent("model.completed", {
        model_call_id: "model-1",
        decision: "invoke",
        latency_ms: 120,
      }),
      llmCompaction("context.compaction.started", {
        phase: "preparing",
        entry_count: 12,
      }),
      llmCompaction("context.compaction.progress", {
        phase: "summarizing",
        model_call_id: "model-2",
        estimated_tokens_before: 128_000,
        entry_count: 12,
      }),
      llmCompaction("context.compaction.completed", {
        estimated_tokens_before: 128_000,
        estimated_tokens_after: 47_000,
        duration_ms: 812,
        entry_count: 12,
        model_call_id: "model-2",
      }),
      agentEvent("tool.intent", {
        invocation_id: "inv-1",
        capability_id: "session.conversation.search",
        action_id: "search",
      }),
      agentEvent("tool.completed", {
        invocation_id: "inv-1",
        capability_id: "session.conversation.search",
        action_id: "search",
        status: "succeeded",
        latency_ms: 40,
      }),
    ];
  }

  it("delivers the same durable stream twice without duplicating rows", () => {
    const events = runEvents();
    const once = activitiesFromEvents(events);
    const twice = activitiesFromEvents([...events, ...events]);

    expect(once).toHaveLength(3);
    expect(twice).toEqual(once);
    expect(twice.map((activity) => activity.kind)).toEqual([
      "thinking",
      "compaction",
      "tool",
    ]);
    expect(hasRunningActivity(twice)).toBe(false);
  });

  it("reconnects from a sequence cursor and converges to the full replay", () => {
    const events = runEvents();
    const full = activitiesFromEvents(events);

    // 断线前已收到前 3 条；重连后 SSE 只补发 sequence 更大的事件。
    const prior = activitiesFromEvents(events.slice(0, 3));
    const reconnected = applyEvents(prior, events.slice(3));
    expect(reconnected).toEqual(full);

    // 页面刷新重新从 sequence 0 全量回放，已存在的行按 id 合并而不是追加。
    expect(applyEvents(reconnected, events)).toEqual(full);
  });

  it("never leaves a loading compaction row after started then failed", () => {
    const started = llmCompaction("context.compaction.started", {
      phase: "preparing",
    });
    const failed = llmCompaction("context.compaction.failed", {
      error_code: "budget_exhausted",
    });

    const activities = activitiesFromEvents([started, failed, started, failed]);
    expect(activities).toHaveLength(1);
    expect(activities[0]).toMatchObject({
      status: "error",
      summary: "上下文摘要生成失败",
      errorCode: "budget_exhausted",
    });
    expect(hasRunningActivity(activities)).toBe(false);
  });

  it("settles the compaction row after started, progress and completed are replayed", () => {
    const events = runEvents().filter((event) =>
      event.event_type.startsWith("context.compaction."),
    );
    const activities = activitiesFromEvents([...events, ...events]);

    expect(activities).toHaveLength(1);
    expect(activities[0]).toMatchObject({
      status: "success",
      summary: "上下文摘要已生成",
    });
    expect(hasRunningActivity(activities)).toBe(false);
  });

  it("ignores an unknown durable event inside a replayed stream", () => {
    const events = runEvents();
    const unknown = agentEvent("context.compaction.recovered", {
      operation_id: OPERATION_ID,
      strategy: "llm-summary-v1",
    });

    const expected = activitiesFromEvents(events);
    expect(activitiesFromEvents([...events, unknown, ...events])).toEqual(
      expected,
    );
  });

  it("projects auto-approval review lifecycle events without leaking raw text", () => {
    const approved = activitiesFromEvents([
      agentEvent("approval.review.started", {
        review_id: "rev-1",
        invocation_id: "inv-1",
      }),
      agentEvent("approval.review.resolved", {
        review_id: "rev-1",
        invocation_id: "inv-1",
        elapsed_ms: 420,
      }),
      agentEvent("approval.review.applied", {
        review_id: "rev-1",
        invocation_id: "inv-1",
        decision: "approved",
      }),
    ]);
    expect(approved).toHaveLength(1);
    expect(approved[0]).toMatchObject({
      id: "rev-1",
      kind: "approval",
      status: "success",
      summary: "自动审批已通过",
      durationMs: 420,
    });
    expect(hasRunningActivity(approved)).toBe(false);

    const escalated = activitiesFromEvents([
      agentEvent("approval.review.started", {
        review_id: "rev-2",
        invocation_id: "inv-2",
      }),
      agentEvent("approval.review.applied", {
        review_id: "rev-2",
        invocation_id: "inv-2",
        decision: "escalated",
      }),
    ]);
    expect(escalated).toHaveLength(1);
    expect(escalated[0]).toMatchObject({
      id: "rev-2",
      kind: "approval",
      status: "success",
      summary: "自动审批已转为人工确认",
    });
  });
});
