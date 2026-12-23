import type { NekoActionKey, NekoPlayMode } from "@/components/brand";
import {
  toolProgressLabel,
  toolSummary,
  type ChatActivity,
} from "@/lib/activityTimeline";
import type { RunTerminalStatus, RunView } from "./chatDisplayTypes";

export interface AssistantMascotInput {
  activities: readonly ChatActivity[];
  isStreaming: boolean;
  hasContent: boolean;
  run?: RunView;
  /** Historical terminal outcome when no live RunView is attached. */
  terminalStatus?: RunTerminalStatus | null;
  isError?: boolean;
}

export interface AssistantMascotState {
  action: NekoActionKey;
  play: NekoPlayMode;
}

export interface AssistantStatusLabel {
  text: string;
  /** True only while work is actively progressing (shows animated dots). */
  active: boolean;
}

const LOOKUP_CAPABILITIES = new Set([
  "otakuneko.media_search",
  "otakuneko.library_query",
  "tmdb.search",
  "tmdb.discover",
  "bangumi.api",
  "bangumi.reviews",
  "session.conversation.search",
  "memory.search",
  "web-retrieval",
]);

const READ_CAPABILITIES = new Set([
  "otakuneko.media_get_detail",
  "otakuneko.media_batch_get",
  "otakuneko.media_get_relations",
  "otakuneko.library_list",
  "otakuneko.library_stats",
  "otakuneko.library_history",
  "tmdb.work",
  "tmdb.season",
  "tmdb.episode",
  "session.conversation.expand",
  "memory.expand",
  "tool_result.read",
]);

const STAR_CAPABILITIES = new Set([
  "otakuneko.library_add",
  "otakuneko.library_update",
  "otakuneko.library_remove",
  "otakuneko.library_collect",
  "personal.memory.propose",
]);

const SCHEDULE_EXACT_CAPABILITIES = new Set(["otakuneko.media_get_broadcasts"]);

const SCHEDULE_PREFIXES = [
  "otakuneko.plan_",
  "otakuneko.calendar_",
  "otakuneko.personal_schedule_",
  "otakuneko.personal_goal_",
  "host.",
] as const;

function isActiveStatus(status: ChatActivity["status"]): boolean {
  return status === "running" || status === "pending";
}

/**
 * Maps a real backend tool capability ID to the matching NekoMeow mascot action.
 * Never fabricates progress: only classifies the currently executing tool.
 */
export function toolMascotAction(capabilityId?: string): NekoActionKey {
  if (!capabilityId) return "execute";
  if (capabilityId === "ask_user") return "ask";
  if (LOOKUP_CAPABILITIES.has(capabilityId) || capabilityId.startsWith("bangumi.")) {
    return "lookup";
  }
  if (READ_CAPABILITIES.has(capabilityId)) return "read";
  if (capabilityId.startsWith("otakuneko.progress_")) return "watch";
  if (
    SCHEDULE_EXACT_CAPABILITIES.has(capabilityId) ||
    SCHEDULE_PREFIXES.some((prefix) => capabilityId.startsWith(prefix))
  ) {
    return "schedule";
  }
  if (capabilityId.startsWith("otakuneko.library_sync_")) return "sync";
  if (STAR_CAPABILITIES.has(capabilityId)) return "star";
  return "execute";
}

function resolveEffectiveTerminal(
  run: RunView | undefined,
  terminalStatus: RunTerminalStatus | null | undefined,
): RunTerminalStatus | null {
  if (run?.terminalStatus) return run.terminalStatus;
  if (run?.phase === "failed") return "failed";
  if (run?.phase === "cancelled") return "cancelled";
  if (run?.phase === "timeout") return "timeout";
  if (run?.phase === "completed") return "succeeded";
  return terminalStatus ?? null;
}

/**
 * Resolves the single authoritative mascot action and play mode for an assistant
 * message avatar.
 *
 * Truthfulness guarantees:
 * - Historical messages (no active Run and not streaming) are always `still`.
 * - Parked / human-wait / recovering states are always `still` (no fake spinner).
 * - Terminal states play `once` only for the active turn (timeout stays `still`
 *   on `verify` because its side-effect outcome is uncertain).
 * - Active execution loops only while the Run is genuinely live.
 */
export function resolveAssistantMascotState({
  activities,
  isStreaming,
  hasContent,
  run,
  terminalStatus = null,
  isError = false,
}: AssistantMascotInput): AssistantMascotState {
  const isActiveTurn = Boolean(run) || isStreaming;

  if (!isActiveTurn) {
    if (isError || terminalStatus === "failed") {
      return { action: "error", play: "still" };
    }
    if (terminalStatus === "cancelled") {
      return { action: "stop", play: "still" };
    }
    if (terminalStatus === "timeout") {
      return { action: "verify", play: "still" };
    }
    return { action: "tilt", play: "still" };
  }

  // Priority 1: Explicit parked / human-wait / recovering states on the active Run.
  if (run?.waitingReconciliation) {
    return { action: "verify", play: "still" };
  }
  if (run?.waitingApproval) {
    return { action: "approval", play: "still" };
  }
  if (run?.waitingInput) {
    return { action: "ask", play: "still" };
  }
  if (run?.phase === "recovering") {
    return { action: "offline", play: "still" };
  }

  // Priority 2: Confirmed terminal states on the active turn.
  const effectiveTerminal = resolveEffectiveTerminal(run, terminalStatus);
  if (isError || effectiveTerminal === "failed") {
    return { action: "error", play: "once" };
  }
  if (effectiveTerminal === "cancelled") {
    return { action: "stop", play: "once" };
  }
  if (effectiveTerminal === "timeout") {
    return { action: "verify", play: "still" };
  }
  if (effectiveTerminal === "succeeded") {
    return { action: "done", play: "once" };
  }

  // Priority 3: Live activity-driven states (latest active row wins, with
  // human-wait rows taking precedence over regular tools when wait flags are
  // not explicitly cleared by the caller).
  if (isStreaming || run) {
    const hasPendingApproval =
      run?.waitingApproval !== false &&
      activities.some(
        (activity) =>
          activity.kind === "approval" && isActiveStatus(activity.status),
      );
    if (hasPendingApproval) {
      return { action: "approval", play: "still" };
    }

    const hasPendingAskUser =
      run?.waitingInput !== false &&
      activities.some(
        (activity) =>
          activity.kind === "tool" &&
          activity.capabilityId === "ask_user" &&
          isActiveStatus(activity.status),
      );
    if (hasPendingAskUser) {
      return { action: "ask", play: "still" };
    }

    const activeActivities = activities.filter((activity) =>
      isActiveStatus(activity.status),
    );
    const activeTool = [...activeActivities]
      .reverse()
      .find((activity) => activity.kind === "tool");
    if (activeTool) {
      return { action: toolMascotAction(activeTool.capabilityId), play: "loop" };
    }

    const activeCompaction = activeActivities.some(
      (activity) => activity.kind === "compaction",
    );
    if (activeCompaction) {
      return { action: "read", play: "loop" };
    }

    // Text deltas stream while the model.started thinking row is still
    // running; once answer text exists, Compose takes over from Think.
    if (hasContent) {
      return { action: "compose", play: "loop" };
    }
    // No answer text yet (including a running model call): still Think.
    return { action: "think", play: "loop" };
  }

  return { action: "tilt", play: "still" };
}

/**
 * Resolves the action-linked status label beside the `NekoMeow` avatar header.
 * Keeps copy tied to real backend tool/wait states instead of generic
 * "等待模型输出" wording, and never shows animated dots while parked.
 */
export function resolveAssistantStatusLabel({
  activities,
  isStreaming,
  hasContent,
  run,
  terminalStatus = null,
  isError = false,
}: AssistantMascotInput): AssistantStatusLabel | null {
  if (run?.waitingReconciliation) {
    return { text: "等待核对结果", active: false };
  }

  const pendingApproval =
    run?.waitingApproval === true
      ? activities.find(
          (activity) =>
            activity.kind === "approval" && isActiveStatus(activity.status),
        )
      : run?.waitingApproval !== false && isStreaming
        ? activities.find(
            (activity) =>
              activity.kind === "approval" && isActiveStatus(activity.status),
          )
        : undefined;
  if (run?.waitingApproval === true || pendingApproval) {
    const target = pendingApproval?.capabilityId
      ? ` · ${toolSummary(pendingApproval.capabilityId)}`
      : "";
    return { text: `等待批准${target}`, active: false };
  }

  const hasPendingAskUser =
    run?.waitingInput === true ||
    (run?.waitingInput !== false &&
      isStreaming &&
      activities.some(
        (activity) =>
          activity.kind === "tool" &&
          activity.capabilityId === "ask_user" &&
          isActiveStatus(activity.status),
      ));
  if (hasPendingAskUser) {
    return { text: "等你回答问题", active: false };
  }

  if (run?.phase === "recovering") {
    return { text: "连接中断，正在重连", active: false };
  }

  const effectiveTerminal = resolveEffectiveTerminal(run, terminalStatus);
  if (isError || effectiveTerminal || !isStreaming) {
    return null;
  }

  const activeActivities = activities.filter((activity) =>
    isActiveStatus(activity.status),
  );
  const activeTool = [...activeActivities]
    .reverse()
    .find((activity) => activity.kind === "tool");
  if (activeTool) {
    return { text: toolProgressLabel(activeTool.capabilityId), active: true };
  }

  if (activeActivities.some((activity) => activity.kind === "compaction")) {
    return { text: "正在整理上下文", active: true };
  }

  if (hasContent) {
    return { text: "正在撰写回复", active: true };
  }

  const hasCompletedTool = activities.some(
    (activity) => activity.kind === "tool" && !isActiveStatus(activity.status),
  );
  return {
    text: hasCompletedTool ? "正在整理查询结果" : "正在思考",
    active: true,
  };
}
