import { describe, expect, it } from "vitest";
import type { ChatActivity } from "@/lib/activityTimeline";
import type { RunView } from "./chatDisplayTypes";
import {
  resolveAssistantMascotState,
  resolveAssistantStatusLabel,
  toolMascotAction,
} from "./assistantMascotState";

function makeRun(overrides: Partial<RunView> = {}): RunView {
  return {
    runId: "run-1",
    lastSequence: 1,
    durable: true,
    phase: "thinking",
    terminalStatus: null,
    ...overrides,
  };
}

function makeActivity(overrides: Partial<ChatActivity> = {}): ChatActivity {
  return {
    id: "act-1",
    kind: "tool",
    status: "running",
    label: "工具",
    summary: "工具调用",
    family: "generic",
    ...overrides,
  };
}

describe("toolMascotAction", () => {
  it.each([
    ["otakuneko.media_search", "lookup"],
    ["otakuneko.library_query", "lookup"],
    ["tmdb.search", "lookup"],
    ["tmdb.discover", "lookup"],
    ["bangumi.api", "lookup"],
    ["bangumi.reviews", "lookup"],
    ["session.conversation.search", "lookup"],
    ["memory.search", "lookup"],
    ["web-retrieval", "lookup"],
    ["otakuneko.media_get_detail", "read"],
    ["otakuneko.media_batch_get", "read"],
    ["otakuneko.media_get_relations", "read"],
    ["otakuneko.library_list", "read"],
    ["otakuneko.library_stats", "read"],
    ["otakuneko.library_history", "read"],
    ["tmdb.work", "read"],
    ["tmdb.season", "read"],
    ["tmdb.episode", "read"],
    ["session.conversation.expand", "read"],
    ["memory.expand", "read"],
    ["tool_result.read", "read"],
    ["otakuneko.progress_get", "watch"],
    ["otakuneko.progress_record", "watch"],
    ["otakuneko.progress_set_units", "watch"],
    ["otakuneko.progress_delete", "watch"],
    ["otakuneko.media_get_broadcasts", "schedule"],
    ["otakuneko.plan_create", "schedule"],
    ["otakuneko.calendar_create", "schedule"],
    ["otakuneko.personal_schedule_upcoming", "schedule"],
    ["otakuneko.personal_goal_list", "schedule"],
    ["host.clock", "schedule"],
    ["host.user_timezone", "schedule"],
    ["otakuneko.library_sync_preview", "sync"],
    ["otakuneko.library_sync_apply", "sync"],
    ["otakuneko.library_add", "star"],
    ["otakuneko.library_collect", "star"],
    ["personal.memory.propose", "star"],
    ["ask_user", "ask"],
    ["mcp_notion_search", "execute"],
    ["mcp.server.custom", "execute"],
    ["harness.delegate", "execute"],
    [undefined, "execute"],
  ] as const)("maps %s to %s", (capabilityId, expected) => {
    expect(toolMascotAction(capabilityId)).toBe(expected);
  });
});

describe("resolveAssistantMascotState", () => {
  it("always keeps historical messages static", () => {
    expect(
      resolveAssistantMascotState({
        activities: [],
        isStreaming: false,
        hasContent: true,
      }),
    ).toEqual({ action: "tilt", play: "still" });

    expect(
      resolveAssistantMascotState({
        activities: [],
        isStreaming: false,
        hasContent: true,
        terminalStatus: "succeeded",
      }),
    ).toEqual({ action: "tilt", play: "still" });

    expect(
      resolveAssistantMascotState({
        activities: [],
        isStreaming: false,
        hasContent: false,
        terminalStatus: "failed",
      }),
    ).toEqual({ action: "error", play: "still" });

    expect(
      resolveAssistantMascotState({
        activities: [],
        isStreaming: false,
        hasContent: false,
        terminalStatus: "cancelled",
      }),
    ).toEqual({ action: "stop", play: "still" });

    expect(
      resolveAssistantMascotState({
        activities: [],
        isStreaming: false,
        hasContent: false,
        terminalStatus: "timeout",
      }),
    ).toEqual({ action: "verify", play: "still" });
  });

  it("keeps parked human-wait and recovering states strictly still", () => {
    expect(
      resolveAssistantMascotState({
        activities: [makeActivity({ capabilityId: "otakuneko.media_search" })],
        isStreaming: true,
        hasContent: false,
        run: makeRun({ waitingApproval: true }),
      }),
    ).toEqual({ action: "approval", play: "still" });

    expect(
      resolveAssistantMascotState({
        activities: [],
        isStreaming: true,
        hasContent: false,
        run: makeRun({ waitingInput: true }),
      }),
    ).toEqual({ action: "ask", play: "still" });

    expect(
      resolveAssistantMascotState({
        activities: [],
        isStreaming: true,
        hasContent: false,
        run: makeRun({ waitingReconciliation: true }),
      }),
    ).toEqual({ action: "verify", play: "still" });

    expect(
      resolveAssistantMascotState({
        activities: [],
        isStreaming: true,
        hasContent: false,
        run: makeRun({ phase: "recovering" }),
      }),
    ).toEqual({ action: "offline", play: "still" });
  });

  it("prioritizes pending approval activity over running tools", () => {
    expect(
      resolveAssistantMascotState({
        activities: [
          makeActivity({ id: "t1", capabilityId: "web-retrieval", status: "running" }),
          makeActivity({
            id: "a1",
            kind: "approval",
            status: "pending",
            capabilityId: "web-retrieval",
          }),
        ],
        isStreaming: true,
        hasContent: false,
        run: makeRun({ phase: "executing" }),
      }),
    ).toEqual({ action: "approval", play: "still" });
  });

  it("clears approval mascot immediately when waitingApproval is explicitly false even before SSE settles the row", () => {
    expect(
      resolveAssistantMascotState({
        activities: [
          makeActivity({
            id: "a1",
            kind: "approval",
            status: "pending",
            capabilityId: "otakuneko.library_collect",
          }),
          makeActivity({
            id: "t1",
            kind: "tool",
            status: "running",
            capabilityId: "otakuneko.library_collect",
          }),
        ],
        isStreaming: true,
        hasContent: false,
        run: makeRun({ phase: "executing", waitingApproval: false }),
      }),
    ).toEqual({ action: "star", play: "loop" });
  });

  it("switches loop actions according to active tool, compaction, streamed text, and thinking", () => {
    expect(
      resolveAssistantMascotState({
        activities: [
          makeActivity({ id: "t1", capabilityId: "otakuneko.media_search", status: "success" }),
          makeActivity({ id: "t2", capabilityId: "otakuneko.progress_record", status: "running" }),
        ],
        isStreaming: true,
        hasContent: false,
        run: makeRun({ phase: "executing" }),
      }),
    ).toEqual({ action: "watch", play: "loop" });

    expect(
      resolveAssistantMascotState({
        activities: [makeActivity({ id: "c1", kind: "compaction", status: "running" })],
        isStreaming: true,
        hasContent: false,
        run: makeRun({ phase: "thinking" }),
      }),
    ).toEqual({ action: "read", play: "loop" });

    expect(
      resolveAssistantMascotState({
        activities: [makeActivity({ id: "m1", kind: "thinking", status: "running" })],
        isStreaming: true,
        hasContent: false,
        run: makeRun({ phase: "thinking" }),
      }),
    ).toEqual({ action: "think", play: "loop" });

    expect(
      resolveAssistantMascotState({
        activities: [makeActivity({ id: "t1", status: "success" })],
        isStreaming: true,
        hasContent: true,
        run: makeRun({ phase: "responding" }),
      }),
    ).toEqual({ action: "compose", play: "loop" });
  });

  it("shows Compose while answer text streams during a still-running model call", () => {
    // Backend order: durable model.started -> ephemeral text deltas ->
    // durable model.completed. The running thinking row must not mask Compose.
    expect(
      resolveAssistantMascotState({
        activities: [makeActivity({ id: "m1", kind: "thinking", status: "running" })],
        isStreaming: true,
        hasContent: true,
        run: makeRun({ phase: "thinking" }),
      }),
    ).toEqual({ action: "compose", play: "loop" });
  });

  it("plays terminal states once for the active turn (and keeps timeout still on verify)", () => {
    expect(
      resolveAssistantMascotState({
        activities: [],
        isStreaming: false,
        hasContent: true,
        run: makeRun({ phase: "completed", terminalStatus: "succeeded" }),
      }),
    ).toEqual({ action: "done", play: "once" });

    expect(
      resolveAssistantMascotState({
        activities: [],
        isStreaming: false,
        hasContent: false,
        run: makeRun({ phase: "failed", terminalStatus: "failed" }),
      }),
    ).toEqual({ action: "error", play: "once" });

    expect(
      resolveAssistantMascotState({
        activities: [],
        isStreaming: false,
        hasContent: false,
        run: makeRun({ phase: "cancelled", terminalStatus: "cancelled" }),
      }),
    ).toEqual({ action: "stop", play: "once" });

    expect(
      resolveAssistantMascotState({
        activities: [],
        isStreaming: false,
        hasContent: false,
        run: makeRun({ phase: "timeout", terminalStatus: "timeout" }),
      }),
    ).toEqual({ action: "verify", play: "still" });
  });
});

describe("resolveAssistantStatusLabel", () => {
  it("links live labels to the active tool, prior tool result, compaction, and streaming text", () => {
    expect(
      resolveAssistantStatusLabel({
        activities: [makeActivity({ capabilityId: "bangumi.api", status: "running" })],
        isStreaming: true,
        hasContent: false,
        run: makeRun({ phase: "executing" }),
      }),
    ).toEqual({ text: "正在查询 Bangumi 资料", active: true });

    expect(
      resolveAssistantStatusLabel({
        activities: [makeActivity({ capabilityId: "bangumi.api", status: "success" })],
        isStreaming: true,
        hasContent: false,
        run: makeRun({ phase: "thinking" }),
      }),
    ).toEqual({ text: "正在整理查询结果", active: true });

    expect(
      resolveAssistantStatusLabel({
        activities: [makeActivity({ kind: "compaction", status: "running" })],
        isStreaming: true,
        hasContent: false,
        run: makeRun({ phase: "thinking" }),
      }),
    ).toEqual({ text: "正在整理上下文", active: true });

    expect(
      resolveAssistantStatusLabel({
        activities: [],
        isStreaming: true,
        hasContent: true,
        run: makeRun({ phase: "responding" }),
      }),
    ).toEqual({ text: "正在撰写回复", active: true });
  });

  it("shows non-animated human-wait labels and clears approval labels immediately when waitingApproval is false", () => {
    expect(
      resolveAssistantStatusLabel({
        activities: [
          makeActivity({
            id: "a1",
            kind: "approval",
            status: "pending",
            capabilityId: "otakuneko.library_collect",
          }),
        ],
        isStreaming: true,
        hasContent: false,
        run: makeRun({ waitingApproval: true }),
      }),
    ).toEqual({ text: "等待批准 · 收藏作品", active: false });

    expect(
      resolveAssistantStatusLabel({
        activities: [
          makeActivity({
            id: "a1",
            kind: "approval",
            status: "pending",
            capabilityId: "otakuneko.library_collect",
          }),
          makeActivity({
            id: "t1",
            kind: "tool",
            status: "running",
            capabilityId: "otakuneko.library_collect",
          }),
        ],
        isStreaming: true,
        hasContent: false,
        run: makeRun({ waitingApproval: false }),
      }),
    ).toEqual({ text: "正在收藏作品", active: true });

    expect(
      resolveAssistantStatusLabel({
        activities: [],
        isStreaming: true,
        hasContent: false,
        run: makeRun({ waitingInput: true }),
      }),
    ).toEqual({ text: "等你回答问题", active: false });
  });

  it("returns null for completed or historical messages", () => {
    expect(
      resolveAssistantStatusLabel({
        activities: [],
        isStreaming: false,
        hasContent: true,
        run: makeRun({ phase: "completed", terminalStatus: "succeeded" }),
      }),
    ).toBeNull();
  });
});
