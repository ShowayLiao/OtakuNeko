/**
 * Pure projections between the server's global-event facts and the single
 * frontend Run/Session projection.
 *
 * Kept free of React and UI imports so it is directly unit-testable and so the
 * mapping rules have exactly one definition.
 */
import type { AgentSessionActivity } from "@/services/agent/client";
import type { RunExecutionStatus, SessionActivityMeta } from "@/stores/useRunExecutionStore";

/**
 * Dispatched on `window` when a Session the user is currently viewing becomes
 * readable. The Chat page reloads the Transcript and acknowledges the read
 * position only after that load succeeds.
 */
export const CHAT_RESULT_READABLE_EVENT = "otakuneko:chat:result-readable";

export interface ChatResultReadableDetail {
  sessionId: string;
  runId: string;
  position: number;
}

export const TERMINAL_STATUSES: ReadonlySet<string> = new Set([
  "succeeded",
  "failed",
  "cancelled",
  "timed_out",
]);

/** Map a Journal Run status onto the UI projection status. */
export function toExecutionStatus(status: string): RunExecutionStatus | null {
  switch (status) {
    case "queued":
      return "pending";
    case "running":
    case "waiting_child":
    case "interrupted":
    case "recovering":
      return "running";
    // The Run is still alive but parked until a resume/reconcile reconciles the
    // unknown tool side effect; showing it as "running" spun forever.
    case "waiting_reconciliation":
      return "waiting_reconciliation";
    case "waiting_approval":
      return "waiting_approval";
    case "waiting_input":
      return "waiting_input";
    case "succeeded":
      return "succeeded";
    case "failed":
      return "failed";
    case "cancelled":
      return "cancelled";
    case "timed_out":
      return "timed_out";
    default:
      return null;
  }
}

export function statusIsActive(status: string): boolean {
  return !TERMINAL_STATUSES.has(status);
}

export function sessionMetaFromActivity(item: AgentSessionActivity): SessionActivityMeta {
  const lastRun = item.last_run ?? null;
  return {
    sessionId: item.session_id,
    title: item.title ?? null,
    fallbackTitle: item.fallback_title ?? null,
    createdAt: item.created_at,
    lastActivityAt: lastRun?.updated_at ?? item.created_at,
    lastRunId: lastRun?.run_id ?? null,
    lastRunStatus: lastRun ? toExecutionStatus(lastRun.status) : null,
    lastRunStateVersion: lastRun?.state_version ?? null,
    activeRunId: item.active_run_id ?? null,
    unreadCount: item.unread_count ?? 0,
    unreadRunId: item.unread_run_id ?? null,
    readPosition: item.read_position ?? 0,
    maxPosition: item.max_position ?? 0,
  };
}
