import type { RunTerminalStatus } from "@/components/chat/chatDisplayTypes";
import type { AgentEventEnvelope } from "@/services/agent/client";

import {
  BUDGET_EXHAUSTED_CODE,
  REJECTED_UNEXECUTED_REASON,
} from "./runFailure";

/**
 * Display projection for the Agent execution process.
 *
 * The Harness publishes durable facts only: model calls (model.started /
 * model.completed / model.failed), tool invocations (tool.intent / tool.completed
 * / tool.failed / tool.unknown_outcome) and approvals (approval.requested /
 * approval.resolved). Tool arguments and outputs are not part of the public
 * contract, so this projection never fabricates them: a row only shows the
 * structured fields the events actually carry.
 */

export type ActivityKind =
  | "thinking"
  | "tool"
  | "approval"
  | "compaction";

export type ActivityFamily =
  | "thinking"
  | "search"
  | "catalog"
  | "memory"
  | "system"
  | "approval"
  | "compaction"
  | "generic";

export type ActivityStatus =
  | "pending"
  | "running"
  | "success"
  | "error"
  | "denied"
  | "cancelled"
  | "timeout"
  | "interrupted"
  /** Proposal rejected before execution because the Run budget was exhausted. */
  | "rejected";

export interface ChatActivity {
  /** Stable identity: model_call_id, invocation_id or approval_id. */
  id: string;
  kind: ActivityKind;
  status: ActivityStatus;
  /** Activity type label, e.g. 思考 / 工具 / 审批. */
  label: string;
  /** One-line description, e.g. 搜索会话历史. */
  summary: string;
  family: ActivityFamily;
  capabilityId?: string;
  actionId?: string;
  durationMs?: number;
  errorCode?: string;
  sequence?: number;
  /** Context compaction: token estimates only when the backend fact carries them. */
  tokensBefore?: number;
  tokensAfter?: number;
  entryCount?: number;
}

export const WAITING_ACTIVITY_ID = "activity-waiting-for-model";
export const THINKING_ACTIVITY_ID = "activity-thinking";

const PERSONAL_MEMORY_PROPOSAL = "personal.memory.propose";
const MEMORY_WRITE_IN_PROGRESS = "正在记忆偏好";

const TOOL_SUMMARIES: Record<string, string> = {
  [PERSONAL_MEMORY_PROPOSAL]: "记忆偏好",
  "session.conversation.search": "搜索会话历史",
  "bangumi.api": "Bangumi 资料查询",
  "bangumi.reviews": "Bangumi 观众评价",
  "otakuneko.media_search": "搜索作品",
  "otakuneko.media_get_detail": "查看作品详情",
  "otakuneko.library_list": "查看我的收藏",
  "otakuneko.progress_get": "查看观看进度",
  "host.clock": "获取当前时间",
  "host.user_timezone": "获取用户时区",
  "web-retrieval": "网页检索",
};

const TOOL_FAMILIES: ReadonlyArray<readonly [string, ActivityFamily]> = [
  ["session.", "search"],
  ["bangumi.", "catalog"],
  ["otakuneko.media", "catalog"],
  ["otakuneko.library", "catalog"],
  ["otakuneko.progress", "catalog"],
  ["host.", "system"],
  ["memory.", "memory"],
  ["personal.", "memory"],
];

const THINKING_DONE_SUMMARIES: Record<string, string> = {
  invoke: "决定调用工具",
  final: "整理最终回复",
  context_summary: "整理对话上下文",
};

export const COMPACTION_ACTIVITY_ID_PREFIX = "activity-compaction-";

const COMPACTION_LABEL = "上下文";
const COMPACTION_RUNNING_SUMMARY = "正在生成上下文摘要";
const COMPACTION_ONGOING_SUMMARY = "正在整理上下文";
const COMPACTION_DONE_SUMMARY = "上下文压缩完成";
const COMPACTION_FAILED_SUMMARY = "上下文压缩失败";

const APPROVAL_DONE: Record<
  string,
  { status: ActivityStatus; summary: string }
> = {
  approved: { status: "success", summary: "已批准" },
  consumed: { status: "success", summary: "已批准" },
  rejected: { status: "denied", summary: "已拒绝" },
  expired: { status: "timeout", summary: "审批已过期" },
  revoked: { status: "cancelled", summary: "审批已撤销" },
};

export const TERMINAL_STATUS_LABELS: Record<
  Exclude<ActivityStatus, "pending" | "running">,
  string
> = {
  success: "成功",
  error: "失败",
  denied: "已拒绝",
  cancelled: "已取消",
  timeout: "超时",
  interrupted: "结果未知",
  rejected: "未执行",
};

export function isSettledActivityStatus(status: ActivityStatus): boolean {
  return status !== "pending" && status !== "running";
}

export function toolSummary(capabilityId: unknown): string {
  if (typeof capabilityId !== "string" || capabilityId.length === 0) {
    return "工具调用";
  }
  return TOOL_SUMMARIES[capabilityId] ?? capabilityId;
}

function isPersonalMemoryWrite(activity: ChatActivity): boolean {
  return activity.kind === "tool" && activity.capabilityId === PERSONAL_MEMORY_PROPOSAL;
}

export function activitySummary(activity: ChatActivity): string {
  if (isPersonalMemoryWrite(activity)) {
    if (activity.status === "running") return MEMORY_WRITE_IN_PROGRESS;
    if (activity.status === "success") return "已保存记忆";
  }
  return activity.summary;
}

export function toolFamily(capabilityId: unknown): ActivityFamily {
  if (typeof capabilityId !== "string") return "generic";
  const match = TOOL_FAMILIES.find(([prefix]) =>
    capabilityId.startsWith(prefix),
  );
  return match?.[1] ?? "generic";
}

function stringField(
  payload: Record<string, unknown>,
  key: string,
): string | undefined {
  const value = payload[key];
  return typeof value === "string" && value.length > 0 ? value : undefined;
}

function numberField(
  payload: Record<string, unknown>,
  key: string,
): number | undefined {
  const value = payload[key];
  return typeof value === "number" && Number.isFinite(value)
    ? value
    : undefined;
}

function thinkingSummary(decision: string | undefined): string {
  if (!decision) return "分析完成";
  return THINKING_DONE_SUMMARIES[decision] ?? "分析完成";
}

function toolResultPatch(
  eventType: string,
  payload: Record<string, unknown>,
): Pick<ChatActivity, "status" | "errorCode" | "durationMs"> | null {
  if (eventType === "tool.completed") {
    return {
      status: "success",
      durationMs: numberField(payload, "latency_ms"),
    };
  }
  if (eventType === "tool.failed") {
    const errorCode =
      stringField(payload, "error_code") ??
      stringField(payload, "error_category");
    // A budget stop rejects the proposal before it runs: the row must not be
    // rendered as a red failure, because no tool ever ran and nothing failed.
    if (payload.status === "rejected" && errorCode === BUDGET_EXHAUSTED_CODE) {
      return { status: "rejected", errorCode };
    }
    return {
      status: "error",
      durationMs: numberField(payload, "latency_ms"),
      errorCode,
    };
  }
  if (eventType === "tool.unknown_outcome") {
    return { status: "interrupted" };
  }
  return null;
}

function compactionSummary(strategy: string | undefined): string {
  return strategy === "extractive-v1"
    ? COMPACTION_ONGOING_SUMMARY
    : COMPACTION_RUNNING_SUMMARY;
}

function activityFromEvent(
  event: AgentEventEnvelope,
): ChatActivity | null {
  const payload = event.payload;
  const sequence = event.sequence ?? undefined;
  switch (event.event_type) {
    case "model.started": {
      const modelCallId = stringField(payload, "model_call_id");
      if (!modelCallId) return null;
      return {
        id: modelCallId,
        kind: "thinking",
        status: "running",
        label: "思考",
        summary: "正在分析下一步",
        family: "thinking",
        sequence,
      };
    }
    case "model.completed": {
      const modelCallId = stringField(payload, "model_call_id");
      if (!modelCallId) return null;
      return {
        id: modelCallId,
        kind: "thinking",
        status: "success",
        label: "思考",
        summary: thinkingSummary(stringField(payload, "decision")),
        family: "thinking",
        durationMs: numberField(payload, "latency_ms"),
        sequence,
      };
    }
    case "model.failed": {
      const modelCallId = stringField(payload, "model_call_id");
      if (!modelCallId) return null;
      return {
        id: modelCallId,
        kind: "thinking",
        status: "error",
        label: "思考",
        summary: "模型调用失败",
        family: "thinking",
        errorCode: stringField(payload, "error_code"),
        sequence,
      };
    }
    case "tool.intent": {
      const invocationId = stringField(payload, "invocation_id");
      if (!invocationId) return null;
      const capabilityId = stringField(payload, "capability_id");
      return {
        id: invocationId,
        kind: "tool",
        status: "running",
        label: "工具",
        summary: toolSummary(capabilityId),
        family: toolFamily(capabilityId),
        capabilityId,
        actionId: stringField(payload, "action_id"),
        sequence,
      };
    }
    case "tool.completed":
    case "tool.failed":
    case "tool.unknown_outcome": {
      const invocationId = stringField(payload, "invocation_id");
      const patch = toolResultPatch(event.event_type, payload);
      if (!invocationId || !patch) return null;
      const capabilityId = stringField(payload, "capability_id");
      return {
        id: invocationId,
        kind: "tool",
        status: patch.status,
        label: "工具",
        summary: capabilityId ? toolSummary(capabilityId) : "",
        family: toolFamily(capabilityId),
        capabilityId,
        actionId: stringField(payload, "action_id"),
        durationMs: patch.durationMs,
        errorCode: patch.errorCode,
        sequence,
      };
    }
    case "approval.requested": {
      const approvalId = stringField(payload, "approval_id");
      if (!approvalId) return null;
      const capabilityId = stringField(payload, "capability_id");
      return {
        id: approvalId,
        kind: "approval",
        status: "pending",
        label: "审批",
        summary: `等待批准 · ${toolSummary(capabilityId)}`,
        family: "approval",
        capabilityId,
        actionId: stringField(payload, "action_id"),
        sequence,
      };
    }
    case "approval.resolved": {
      const approvalId = stringField(payload, "approval_id");
      if (!approvalId) return null;
      const resolved = APPROVAL_DONE[stringField(payload, "status") ?? ""];
      if (!resolved) return null;
      const capabilityId = stringField(payload, "capability_id");
      return {
        id: approvalId,
        kind: "approval",
        status: resolved.status,
        label: "审批",
        summary: resolved.summary,
        family: "approval",
        capabilityId,
        actionId: stringField(payload, "action_id"),
        sequence,
      };
    }
    case "context.compaction.started":
    case "context.compaction.progress": {
      const operationId = stringField(payload, "operation_id");
      if (!operationId) return null;
      const strategy = stringField(payload, "strategy");
      // Deterministic truncation is synchronous and short-lived. A spinner for
      // it can only flash, so only its durable completed row is displayed.
      if (strategy === "extractive-v1") return null;
      return {
        id: COMPACTION_ACTIVITY_ID_PREFIX + operationId,
        kind: "compaction",
        status: "running",
        label: COMPACTION_LABEL,
        summary: compactionSummary(strategy),
        family: "compaction",
        tokensBefore: numberField(payload, "estimated_tokens_before"),
        entryCount: numberField(payload, "entry_count"),
        sequence,
      };
    }
    case "context.compaction.completed": {
      const operationId = stringField(payload, "operation_id");
      if (!operationId) return null;
      const tokensBefore = numberField(payload, "estimated_tokens_before");
      const tokensAfter = numberField(payload, "estimated_tokens_after");
      // Only backend-supplied estimates are shown; never a fabricated range.
      const range =
        tokensBefore !== undefined && tokensAfter !== undefined
          ? ` · ${formatTokenCount(tokensBefore)} → ${formatTokenCount(tokensAfter)}`
          : "";
      return {
        id: COMPACTION_ACTIVITY_ID_PREFIX + operationId,
        kind: "compaction",
        status: "success",
        label: COMPACTION_LABEL,
        summary: COMPACTION_DONE_SUMMARY + range,
        family: "compaction",
        durationMs: numberField(payload, "duration_ms"),
        tokensBefore,
        tokensAfter,
        entryCount: numberField(payload, "entry_count"),
        sequence,
      };
    }
    case "context.compaction.failed": {
      const operationId = stringField(payload, "operation_id");
      if (!operationId) return null;
      return {
        id: COMPACTION_ACTIVITY_ID_PREFIX + operationId,
        kind: "compaction",
        status: "error",
        label: COMPACTION_LABEL,
        summary: COMPACTION_FAILED_SUMMARY,
        family: "compaction",
        durationMs: numberField(payload, "duration_ms"),
        errorCode: stringField(payload, "error_code"),
        sequence,
      };
    }
    default:
      return null;
  }
}

function mergeActivity(
  existing: ChatActivity,
  incoming: ChatActivity,
): ChatActivity {
  const status =
    isSettledActivityStatus(existing.status) &&
    !isSettledActivityStatus(incoming.status)
      ? existing.status
      : incoming.status;
  return {
    ...existing,
    ...incoming,
    status,
    summary: incoming.summary || existing.summary,
    capabilityId: incoming.capabilityId ?? existing.capabilityId,
    family: incoming.kind === "tool" && incoming.capabilityId === undefined
      ? existing.family
      : incoming.family,
    actionId: incoming.actionId ?? existing.actionId,
    durationMs: incoming.durationMs ?? existing.durationMs,
    errorCode: incoming.errorCode ?? existing.errorCode,
    sequence: existing.sequence ?? incoming.sequence,
    tokensBefore: incoming.tokensBefore ?? existing.tokensBefore,
    tokensAfter: incoming.tokensAfter ?? existing.tokensAfter,
    entryCount: incoming.entryCount ?? existing.entryCount,
  };
}

/**
 * Apply one public event to the activity list. Returns null when the event is
 * not part of the execution process (message deltas, run lifecycle, ...).
 * Repeated or out-of-order events only update the existing row by identity, so
 * a settled row can never be flipped back to running by a stale duplicate.
 */
export function applyActivityEvent(
  activities: readonly ChatActivity[],
  event: AgentEventEnvelope,
): ChatActivity[] | null {
  if (event.durability !== "durable_fact") return null;
  const activity = activityFromEvent(event);
  if (!activity) return null;
  const index = activities.findIndex((item) => item.id === activity.id);
  if (index < 0) return [...activities, activity];
  const merged = mergeActivity(activities[index], activity);
  return activities.map((item, itemIndex) =>
    itemIndex === index ? merged : item,
  );
}

export function activitiesFromEvents(
  events: readonly AgentEventEnvelope[],
): ChatActivity[] {
  let activities: ChatActivity[] = [];
  for (const event of events) {
    const next = applyActivityEvent(activities, event);
    if (next) activities = next;
  }
  return activities;
}

/**
 * Once a run is no longer live, no row may keep a spinner. Rows that never
 * reached a terminal event inherit the run outcome (or "unknown" when the run
 * outcome itself is unknown, e.g. an interrupted stream).
 */
export function settleActivities(
  activities: readonly ChatActivity[],
  terminalStatus: RunTerminalStatus | null,
): ChatActivity[] {
  const settledStatus: ActivityStatus =
    terminalStatus === "cancelled"
      ? "cancelled"
      : terminalStatus === "timeout"
        ? "timeout"
        : terminalStatus === "failed"
          ? "error"
          : terminalStatus === "succeeded"
            ? "success"
            : "interrupted";
  return activities.map((activity) =>
    isSettledActivityStatus(activity.status)
      ? activity
      : {
          ...activity,
          status:
            settledStatus === "success" && isPersonalMemoryWrite(activity)
              ? "interrupted"
              : settledStatus,
        },
  );
}

export function hasRunningActivity(
  activities: readonly ChatActivity[],
): boolean {
  return activities.some(
    (activity) =>
      activity.status === "running" || activity.status === "pending",
  );
}

/**
 * A Run parked on WAITING_RECONCILIATION is still alive: it is waiting for a
 * manual resume that reconciles the unknown tool side effect, so it must not be
 * presented as a spinning "waiting for model response" state.
 */
export const WAITING_RECONCILIATION_LABEL = "等待核对结果";

export function waitingActivity(): ChatActivity {
  return {
    id: WAITING_ACTIVITY_ID,
    kind: "thinking",
    status: "running",
    label: "思考",
    summary: "等待模型响应",
    family: "thinking",
  };
}

export function thinkingActivity(): ChatActivity {
  return {
    id: THINKING_ACTIVITY_ID,
    kind: "thinking",
    status: "running",
    label: "思考",
    summary: "正在思考",
    family: "thinking",
  };
}

export function formatDuration(durationMs: number): string {
  if (durationMs < 1000) return `${Math.round(durationMs)}ms`;
  return `${(durationMs / 1000).toFixed(1)}s`;
}

export function formatTokenCount(tokens: number): string {
  if (tokens < 1000) return `${Math.round(tokens)}`;
  if (tokens < 10_000) {
    return `${(tokens / 1000).toFixed(1).replace(/\.0$/, "")}K`;
  }
  if (tokens < 1_000_000) return `${Math.round(tokens / 1000)}K`;
  return `${(tokens / 1_000_000).toFixed(1).replace(/\.0$/, "")}M`;
}

export function hasActivityDetail(activity: ChatActivity): boolean {
  return (
    activity.status === "rejected" ||
    activity.capabilityId !== undefined ||
    activity.actionId !== undefined ||
    activity.durationMs !== undefined ||
    activity.errorCode !== undefined ||
    activity.tokensBefore !== undefined ||
    activity.tokensAfter !== undefined ||
    activity.entryCount !== undefined ||
    (activity.kind === "approval" && isSettledActivityStatus(activity.status))
  );
}

export interface ActivityCounts {
  thinking: number;
  tools: number;
  /** Proposals rejected before execution because the Run budget ran out. */
  unexecuted: number;
}

export function countActivities(
  activities: readonly ChatActivity[],
): ActivityCounts {
  let thinking = 0;
  let tools = 0;
  let unexecuted = 0;
  for (const activity of activities) {
    if (activity.status === "rejected") {
      unexecuted += 1;
    } else if (activity.kind === "thinking") {
      thinking += 1;
    } else if (activity.kind === "tool") {
      tools += 1;
    }
  }
  return { thinking, tools, unexecuted };
}

export function activityDetailLines(
  activity: ChatActivity,
): Array<{ label: string; value: string }> {
  const lines: Array<{ label: string; value: string }> = [];
  if (activity.status === "rejected") {
    if (activity.capabilityId) {
      lines.push({ label: "工具", value: activity.capabilityId });
    }
    if (activity.actionId) {
      lines.push({ label: "操作", value: activity.actionId });
    }
    lines.push({ label: "状态", value: TERMINAL_STATUS_LABELS.rejected });
    lines.push({ label: "原因", value: REJECTED_UNEXECUTED_REASON });
    return lines;
  }
  if (activity.kind === "compaction") {
    if (activity.tokensBefore !== undefined) {
      lines.push({
        label: "压缩前",
        value: `${formatTokenCount(activity.tokensBefore)} tokens`,
      });
    }
    if (activity.tokensAfter !== undefined) {
      lines.push({
        label: "压缩后",
        value: `${formatTokenCount(activity.tokensAfter)} tokens`,
      });
    }
    if (activity.entryCount !== undefined) {
      lines.push({ label: "条目", value: `${activity.entryCount}` });
    }
  }
  if (activity.capabilityId) {
    lines.push({ label: "工具", value: activity.capabilityId });
  }
  if (activity.actionId) {
    lines.push({ label: "操作", value: activity.actionId });
  }
  if (activity.durationMs !== undefined) {
    lines.push({ label: "耗时", value: formatDuration(activity.durationMs) });
  }
  if (activity.errorCode) {
    lines.push({ label: "错误", value: activity.errorCode });
  }
  if (isSettledActivityStatus(activity.status)) {
    lines.push({
      label: "状态",
      value: TERMINAL_STATUS_LABELS[
        activity.status as Exclude<ActivityStatus, "pending" | "running">
      ],
    });
  }
  return lines;
}

/**
 * Header state for the whole process. Only trusted run/activity state is used:
 * there is no frontend timer that could fake progress.
 */
export function processStateLabel(
  activities: readonly ChatActivity[],
  isLive: boolean,
  terminalStatus: RunTerminalStatus | null,
  hasContent = false,
  waitingReconciliation = false,
): string {
  if (waitingReconciliation) return WAITING_RECONCILIATION_LABEL;
  if (isLive) {
    if (
      activities.some(
        (activity) => activity.status === "running" && isPersonalMemoryWrite(activity),
      )
    ) {
      return MEMORY_WRITE_IN_PROGRESS;
    }
    const running = activities.find(
      (activity) =>
        activity.status === "running" || activity.status === "pending",
    );
    if (running) {
      if (running.kind === "compaction") return "正在整理上下文";
      return running.kind === "thinking" && running.id !== WAITING_ACTIVITY_ID
        ? "正在思考"
        : "正在执行";
    }
    return hasContent ? "正在生成回复" : "等待模型响应";
  }
  if (terminalStatus === "failed") return "执行未完成";
  if (terminalStatus === "cancelled") return "已取消";
  if (terminalStatus === "timeout") return "执行超时";
  if (terminalStatus === "succeeded") return "已完成";
  if (activities.some((activity) => activity.status === "error")) {
    return "执行未完成";
  }
  if (activities.some((activity) => activity.status === "interrupted")) {
    return "部分结果未知";
  }
  return "已完成";
}
