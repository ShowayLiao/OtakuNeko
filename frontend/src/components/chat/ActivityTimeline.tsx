import { useId, useState } from "react";
import {
  AlertTriangle,
  Ban,
  CheckCircle2,
  ChevronRight,
  CircleHelp,
  Clock,
  LoaderCircle,
} from "lucide-react";

import { useMobileLayout } from "@/hooks/useMobileLayout";
import {
  countActivities,
  hasRunningActivity,
  processStateLabel,
  settleActivities,
  thinkingActivity,
  waitingActivity,
  type ChatActivity,
} from "@/lib/activityTimeline";

import type { RunTerminalStatus } from "./chatDisplayTypes";
import ActivityItem from "./ActivityItem";

const SUCCESS_COLOR = "var(--ant-color-success, #16a34a)";
// Low-emphasis red: the failure stays readable without dominating the transcript.
const DANGER_MUTED_COLOR = "var(--chat-danger-muted)";
const WARNING_COLOR = "var(--chat-warning)";

/** One mapping for every Run state the header can present. */
type HeaderState =
  | "running"
  | "waiting_reconciliation"
  | "succeeded"
  | "failed"
  | "cancelled"
  | "uncertain";

function resolveHeaderState(
  rows: readonly ChatActivity[],
  isLive: boolean,
  terminalStatus: RunTerminalStatus | null,
  waitingReconciliation: boolean,
): HeaderState {
  // The Run is parked, not progressing: never show a spinner for it.
  if (waitingReconciliation) return "waiting_reconciliation";
  if (isLive) return "running";
  if (terminalStatus === "failed") return "failed";
  if (terminalStatus === "cancelled") return "cancelled";
  if (terminalStatus === "timeout") return "uncertain";
  if (terminalStatus === "succeeded") return "succeeded";
  // Older transcripts have no terminal status: fall back to the settled
  // activity rows, never to a frontend guess about Run recoverability.
  if (
    rows.some(
      (activity) => activity.status === "error" || activity.status === "denied",
    )
  ) {
    return "failed";
  }
  if (
    rows.some(
      (activity) =>
        activity.status === "timeout" || activity.status === "interrupted",
    )
  ) {
    return "uncertain";
  }
  return "succeeded";
}

function HeaderIcon({ state }: { state: HeaderState }) {
  const size = 13;
  switch (state) {
    case "running":
      return (
        <LoaderCircle
          className="animate-spin motion-reduce:animate-none"
          size={size}
          style={{ color: "var(--chat-text-secondary)" }}
          aria-hidden
        />
      );
    case "waiting_reconciliation":
      return (
        <Clock size={size} style={{ color: WARNING_COLOR }} aria-hidden />
      );
    case "failed":
      return (
        <AlertTriangle
          size={size}
          style={{ color: DANGER_MUTED_COLOR }}
          aria-hidden
        />
      );
    case "cancelled":
      return (
        <Ban
          size={size}
          style={{ color: "var(--chat-text-tertiary)" }}
          aria-hidden
        />
      );
    case "uncertain":
      return (
        <CircleHelp size={size} style={{ color: WARNING_COLOR }} aria-hidden />
      );
    default:
      return (
        <CheckCircle2 size={size} style={{ color: SUCCESS_COLOR }} aria-hidden />
      );
  }
}

interface ActivityTimelineProps {
  activities: ChatActivity[];
  isLive: boolean;
  terminalStatus?: RunTerminalStatus | null;
  /** The final answer has started streaming: no need to show a waiting row. */
  hasContent: boolean;
  /** The Run is parked on WAITING_RECONCILIATION (resume reconciles it). */
  waitingReconciliation?: boolean;
  /** Resume the parked Run: reconciles the unknown tool result server-side. */
  onReconcile?: () => void;
  /** A reconcile request is in flight; keep the action disabled. */
  reconcilePending?: boolean;
  /** Why reconcile is unavailable (e.g. no model credential); disables it. */
  reconcileBlockedReason?: string | null;
  /** Owns the Run; enabling the Run Inspector deep link. */
  sessionId?: string | null;
  runId?: string | null;
}

export default function ActivityTimeline({
  activities,
  isLive,
  terminalStatus = null,
  hasContent,
  waitingReconciliation = false,
  onReconcile,
  reconcilePending = false,
  reconcileBlockedReason = null,
  sessionId = null,
  runId = null,
}: ActivityTimelineProps) {
  const [userExpanded, setUserExpanded] = useState<boolean | null>(null);
  // One-shot fade for a user-initiated expand; auto-expanded live details and
  // newly arriving events must not replay it.
  const [detailsEnter, setDetailsEnter] = useState(false);
  const isMobile = useMobileLayout();
  const detailsId = useId();

  if (activities.length === 0 && !waitingReconciliation) {
    if (!isLive) return null;
    return (
      <div className="flex w-full min-w-0 flex-col gap-0.5">
        <ActivityItem activity={thinkingActivity()} />
      </div>
    );
  }

  // While the run is live, running rows must keep their spinner: only a
  // finished run may settle the remaining rows to its own outcome. A parked
  // run is not progressing either, so its rows settle as "unknown".
  const live = isLive && !waitingReconciliation;
  const settled = live
    ? [...activities]
    : settleActivities(activities, terminalStatus);
  // Tools are done but the model has not produced any text yet: this is real
  // run progress (the run is still live), not a frontend timer.
  const waiting =
    !waitingReconciliation &&
    live &&
    !hasContent &&
    settled.length > 0 &&
    !hasRunningActivity(settled);
  const rows = waiting ? [...settled, waitingActivity()] : settled;
  const running = hasRunningActivity(rows);
  const state = resolveHeaderState(rows, live, terminalStatus, waitingReconciliation);
  const expanded =
    rows.length > 0 && (userExpanded ?? (waitingReconciliation || running));
  const stateLabel = processStateLabel(
    rows,
    live,
    terminalStatus,
    hasContent,
    waitingReconciliation,
  );
  // A plain row count hides whether the budget stopped proposals from running;
  // only add the breakdown when such "未执行" rows actually exist.
  const counts = countActivities(rows);
  const summary =
    rows.length === 0
      ? stateLabel
      : counts.unexecuted > 0
        ? `${rows.length} 项活动 · 思考 ${counts.thinking} / 工具 ${counts.tools} / 未执行 ${counts.unexecuted} · ${stateLabel}`
        : `${rows.length} 项活动 · ${stateLabel}`;
  const reconcileBlocked = Boolean(reconcileBlockedReason);

  return (
    <div className="w-full min-w-0">
      <button
        type="button"
        aria-expanded={expanded}
        aria-controls={rows.length > 0 ? detailsId : undefined}
        onClick={() => {
          const nextExpanded = !(
            userExpanded ??
            (waitingReconciliation || running)
          );
          setUserExpanded(nextExpanded);
          setDetailsEnter(nextExpanded);
        }}
        className="-ml-2 flex w-fit max-w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-xs text-[var(--chat-text-secondary)] transition-colors hover:bg-[var(--chat-hover)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--chat-border)]"
        style={{ minHeight: isMobile ? 44 : 28 }}
      >
        <HeaderIcon state={state} />
        <span className="min-w-0 truncate">{summary}</span>
        <ChevronRight
          size={12}
          className="shrink-0 transition-transform motion-reduce:transition-none"
          style={{
            color: "var(--chat-text-tertiary)",
            transform: expanded ? "rotate(90deg)" : undefined,
          }}
          aria-hidden
        />
      </button>
      {waitingReconciliation && (
        <div className="mt-1 flex flex-col items-start gap-1 pl-4">
          <button
            type="button"
            onClick={onReconcile}
            disabled={reconcilePending || reconcileBlocked}
            className="rounded-lg border border-[var(--chat-border)] bg-[var(--chat-fill)] px-2.5 py-1 text-xs text-[var(--chat-text)] transition-colors hover:bg-[var(--chat-hover)] disabled:cursor-not-allowed disabled:opacity-50"
            style={{ minHeight: isMobile ? 44 : 28 }}
          >
            {reconcilePending ? "正在核对..." : "核对结果并继续"}
          </button>
          {reconcileBlockedReason && (
            <span className="text-xs text-[var(--chat-text-tertiary)]">
              {reconcileBlockedReason}
            </span>
          )}
        </div>
      )}
      {expanded && rows.length > 0 && (
        <div
          id={detailsId}
          role="group"
          aria-label="执行过程"
          className={`mt-0.5 flex flex-col gap-0.5${
            detailsEnter ? " chat-activity-details-enter" : ""
          }`}
        >
          {rows.map((activity) => (
            <ActivityItem key={activity.id} activity={activity} />
          ))}
          {sessionId && runId && (
            <a
              href={`/run-inspector/?session_id=${encodeURIComponent(sessionId)}&run_id=${encodeURIComponent(runId)}`}
              target="_blank"
              rel="noreferrer"
              className="ml-2 mt-1 w-fit rounded text-xs text-[var(--chat-text-secondary)] underline-offset-2 transition-colors hover:text-[var(--chat-text)] hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--chat-border)]"
              style={{ minHeight: isMobile ? 44 : 28 }}
            >
              在 Run Inspector 中查看
            </a>
          )}
        </div>
      )}
    </div>
  );
}
