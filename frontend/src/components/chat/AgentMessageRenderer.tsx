"use client";

import type { ChatActivity } from "@/lib/activityTimeline";
import { isRunInspectorEnabled } from "@/lib/runInspectorVisibility";

import ActivityTimeline from "./ActivityTimeline";
import FinalAnswerBlock from "./FinalAnswerBlock";
import type {
  MessageStatus,
  RunTerminalStatus,
  RunView,
} from "./chatDisplayTypes";

export type AgentStatus =
  | "idle"
  | "thinking"
  | "executing"
  | "responding"
  | "recovering"
  | "done"
  | "failed"
  | "cancelled"
  | "timeout";

interface AgentMessageRendererProps {
  activities: ChatActivity[];
  isStreaming: boolean;
  hasContent: boolean;
  run?: RunView;
  /** Terminal outcome restored for a historical message (no live RunView). */
  terminalStatus?: RunTerminalStatus | null;
  messageStatus?: MessageStatus;
  /** Retry a failed Run by sending the same request again. */
  onRetry?: () => void;
  /** The retried request is in flight; keep the retry button disabled. */
  retryPending?: boolean;
  /** The Run is parked until a manual resume reconciles the unknown result. */
  waitingReconciliation?: boolean;
  /** Resume the parked Run. */
  onReconcile?: () => void;
  /** A reconcile request is in flight. */
  reconcilePending?: boolean;
  /** Why reconcile is unavailable; disables the action and shows the hint. */
  reconcileBlockedReason?: string | null;
  /** Owns the Run; enabling the Run Inspector deep link. */
  sessionId?: string | null;
  /** Historical Run id when no live RunView is available. */
  runId?: string | null;
  children: React.ReactNode;
  actions?: React.ReactNode;
}

function isRunningStatus(status: ChatActivity["status"]): boolean {
  return status === "running" || status === "pending";
}

export function deriveStatus(
  hasContent: boolean,
  activities: ChatActivity[],
  isStreaming: boolean,
  run?: RunView,
  messageStatus?: MessageStatus,
): AgentStatus {
  if (run?.terminalStatus === "cancelled" || messageStatus === "cancelled")
    return "cancelled";
  if (run?.terminalStatus === "timeout" || messageStatus === "timeout")
    return "timeout";
  if (
    run?.terminalStatus === "failed" ||
    messageStatus === "failed" ||
    messageStatus === "error"
  )
    return "failed";
  if (run?.phase === "recovering" || messageStatus === "recovering")
    return "recovering";
  if (run?.terminalStatus === "succeeded") return "done";
  if (!isStreaming) return "done";

  const hasRunning = activities.some((activity) =>
    isRunningStatus(activity.status),
  );
  if (
    hasRunning &&
    activities.some(
      (activity) =>
        activity.kind !== "thinking" && isRunningStatus(activity.status),
    )
  ) {
    return "executing";
  }
  if (hasRunning) return "thinking";

  if (hasContent) return "responding";

  if (!hasContent && activities.length === 0) return "thinking";

  return "idle";
}

function resolveTerminalStatus(
  run: RunView | undefined,
  override: RunTerminalStatus | null | undefined,
): RunTerminalStatus | null {
  if (override !== undefined) return override;
  if (run?.terminalStatus) return run.terminalStatus;
  if (run?.phase === "failed") return "failed";
  if (run?.phase === "cancelled") return "cancelled";
  if (run?.phase === "timeout") return "timeout";
  return null;
}

export default function AgentMessageRenderer({
  activities,
  isStreaming,
  hasContent,
  children,
  actions,
  run,
  terminalStatus,
  messageStatus,
  onRetry,
  retryPending,
  waitingReconciliation,
  onReconcile,
  reconcilePending,
  reconcileBlockedReason,
  sessionId = null,
  runId = null,
}: AgentMessageRendererProps) {
  const resolvedTerminalStatus = resolveTerminalStatus(run, terminalStatus);
  const inspectorEnabled = isRunInspectorEnabled();

  return (
    <div className="flex flex-col gap-2">
      <ActivityTimeline
        activities={activities}
        isLive={isStreaming}
        terminalStatus={resolvedTerminalStatus}
        hasContent={hasContent}
        hideLiveStateLabel
        waitingReconciliation={waitingReconciliation}
        onReconcile={onReconcile}
        reconcilePending={reconcilePending}
        reconcileBlockedReason={reconcileBlockedReason}
        sessionId={inspectorEnabled ? sessionId : null}
        runId={inspectorEnabled ? (run?.runId ?? runId) : null}
      />

      <FinalAnswerBlock
        isStreaming={isStreaming}
        hasContent={hasContent}
        terminalStatus={resolvedTerminalStatus}
        safeErrorCode={run?.safeErrorCode}
        budgetDimension={run?.budgetDimension}
        recovering={
          run?.phase === "recovering" || messageStatus === "recovering"
        }
        onRetry={onRetry}
        retryPending={retryPending}
      >
        {children}
      </FinalAnswerBlock>
      {actions}
    </div>
  );
}
