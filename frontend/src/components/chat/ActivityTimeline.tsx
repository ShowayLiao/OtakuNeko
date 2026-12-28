import { useEffect, useId, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  Ban,
  CheckCircle2,
  ChevronRight,
  ChevronUp,
  CircleHelp,
  Clock,
  LoaderCircle,
} from "lucide-react";

import { useMobileLayout } from "@/hooks/useMobileLayout";
import {
  countActivities,
  formatDuration,
  groupConsecutiveTools,
  hasRunningActivity,
  processStateLabel,
  settleActivities,
  thinkingActivity,
  waitingActivity,
  type ActivityToolGroup,
  type ChatActivity,
} from "@/lib/activityTimeline";

import { isRunInspectorEnabled } from "@/lib/runInspectorVisibility";

import type { RunTerminalStatus } from "./chatDisplayTypes";
import ActivityItem from "./ActivityItem";

const LIVE_PREVIEW_LIMIT = 4;
/** Top fade distance of the live history mask; keep in sync with chat-surface.css. */
const HISTORY_FADE_DISTANCE = 48;
/** Collapsed preview heights: enough for the newest older rows to fade into view. */
const HISTORY_PEEK_HEIGHT = 68;
const HISTORY_PEEK_HEIGHT_MOBILE = 92;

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
  /** Hide the live process state suffix when the avatar header already shows it. */
  hideLiveStateLabel?: boolean;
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

function ActivityGroupRow({
  group,
  isMobile,
}: {
  group: ActivityToolGroup;
  isMobile: boolean;
}) {
  const [open, setOpen] = useState(false);
  const groupDetailsId = useId();
  return (
    <div className="min-w-0">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={groupDetailsId}
        onClick={() => setOpen((current) => !current)}
        className="flex w-full min-w-0 items-center gap-2 rounded-md px-1.5 py-1 text-left text-xs leading-5 transition-colors hover:bg-[var(--chat-hover)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--chat-border)]"
        style={{ minHeight: isMobile ? 40 : 26 }}
      >
        <CheckCircle2
          size={13}
          style={{ color: "var(--chat-text-tertiary)" }}
          aria-hidden
        />
        <span className="shrink-0 text-[var(--chat-text-tertiary)]">
          {group.label}
        </span>
        <span aria-hidden className="shrink-0 text-[var(--chat-text-tertiary)]">
          ·
        </span>
        <span className="min-w-0 truncate text-[var(--chat-text)]">
          {group.summary}
        </span>
        <span className="shrink-0 rounded-full bg-[var(--chat-fill)] px-1.5 py-0.5 text-[10px] font-medium tabular-nums text-[var(--chat-text-secondary)]">
          ×{group.items.length}
        </span>
        <span className="ml-auto flex shrink-0 items-center gap-1.5">
          {group.durationMs !== undefined && (
            <span className="text-[10px] tabular-nums text-[var(--chat-text-tertiary)]">
              {formatDuration(group.durationMs)}
            </span>
          )}
          <ChevronRight
            size={12}
            className="transition-transform motion-reduce:transition-none"
            style={{
              color: "var(--chat-text-tertiary)",
              transform: open ? "rotate(90deg)" : undefined,
            }}
            aria-hidden
          />
        </span>
      </button>
      {open && (
        <div
          id={groupDetailsId}
          className="ml-4 mt-0.5 flex flex-col gap-0.5 border-l border-[var(--chat-border)] pl-2"
        >
          {group.items.map((item) => (
            <ActivityItem key={item.id} activity={item} />
          ))}
        </div>
      )}
    </div>
  );
}

export default function ActivityTimeline({
  activities,
  isLive,
  terminalStatus = null,
  hasContent,
  hideLiveStateLabel = false,
  waitingReconciliation = false,
  onReconcile,
  reconcilePending = false,
  reconcileBlockedReason = null,
  sessionId = null,
  runId = null,
}: ActivityTimelineProps) {
  const [userExpanded, setUserExpanded] = useState<boolean | null>(null);
  const [showAllLiveRows, setShowAllLiveRows] = useState(false);
  // One-shot fade for a user-initiated expand; auto-expanded live details and
  // newly arriving events must not replay it.
  const [detailsEnter, setDetailsEnter] = useState(false);
  const [historyContentHeight, setHistoryContentHeight] = useState(0);
  const historyContentRef = useRef<HTMLDivElement | null>(null);
  const isMobile = useMobileLayout();
  const detailsId = useId();
  const historyId = useId();

  // While the run is live, running rows must keep their spinner: only a
  // finished run may settle the remaining rows to its own outcome. A parked
  // run is not progressing either, so its rows settle as "unknown".
  const live = isLive && !waitingReconciliation;
  const settled = useMemo(
    () => (live ? [...activities] : settleActivities(activities, terminalStatus)),
    [activities, live, terminalStatus],
  );
  // Tools are done but the model has not produced any text yet: this is real
  // run progress (the run is still live), not a frontend timer.
  const waiting =
    !waitingReconciliation &&
    live &&
    !hasContent &&
    settled.length > 0 &&
    !hasRunningActivity(settled);
  const rows = useMemo(
    () => (waiting ? [...settled, waitingActivity()] : settled),
    [settled, waiting],
  );
  const displayEntries = useMemo(() => groupConsecutiveTools(rows), [rows]);
  const canWindowLive =
    live && !waitingReconciliation && displayEntries.length > LIVE_PREVIEW_LIMIT;

  // Measure the full older-rows stack even while collapsed: the viewport can
  // then animate to its exact height on expand and follow new rows while live.
  useEffect(() => {
    const element = historyContentRef.current;
    if (!element) return;
    const measure = () => {
      const next = Math.round(element.getBoundingClientRect().height);
      setHistoryContentHeight((current) => (current === next ? current : next));
    };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [canWindowLive]);

  if (activities.length === 0 && !waitingReconciliation) {
    if (!isLive) return null;
    return <ActivityItem activity={thinkingActivity()} />;
  }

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
  const showStateSuffix = !(hideLiveStateLabel && live && !waitingReconciliation);
  const summary =
    rows.length === 0
      ? stateLabel
      : counts.unexecuted > 0
        ? showStateSuffix
          ? `${rows.length} 项活动 · 思考 ${counts.thinking} / 工具 ${counts.tools} / 未执行 ${counts.unexecuted} · ${stateLabel}`
          : `${rows.length} 项活动 · 思考 ${counts.thinking} / 工具 ${counts.tools} / 未执行 ${counts.unexecuted}`
        : showStateSuffix
          ? `${rows.length} 项活动 · ${stateLabel}`
          : `${rows.length} 项活动`;
  const historyEntries = canWindowLive
    ? displayEntries.slice(0, -LIVE_PREVIEW_LIMIT)
    : [];
  // The newest entries always sit outside the mask: they stay crisp and fully
  // visible while only the older rows above them fold into the gradient.
  const latestEntries = canWindowLive
    ? displayEntries.slice(-LIVE_PREVIEW_LIMIT)
    : displayEntries;
  const hiddenCount =
    canWindowLive && !showAllLiveRows
      ? historyEntries.reduce(
          (sum, entry) => sum + (entry.kind === "group" ? entry.items.length : 1),
          0,
        )
      : 0;
  const historyPeekHeight = isMobile
    ? HISTORY_PEEK_HEIGHT_MOBILE
    : HISTORY_PEEK_HEIGHT;
  const measuredHistoryHeight =
    historyContentHeight > 0 ? historyContentHeight : historyPeekHeight;
  const collapsedHistoryHeight = Math.min(
    historyPeekHeight,
    Math.max(measuredHistoryHeight, HISTORY_FADE_DISTANCE),
  );
  const historyHeight = showAllLiveRows
    ? historyContentHeight > 0
      ? historyContentHeight
      : "auto"
    : collapsedHistoryHeight;
  const reconcileBlocked = Boolean(reconcileBlockedReason);
  const showRunInspectorLink = Boolean(
    isRunInspectorEnabled() && sessionId && runId,
  );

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
        <div
          className="mt-1.5 flex flex-wrap items-center gap-3 px-3.5 py-2.5"
          style={{
            borderRadius: "var(--ds-radius-lg)",
            background: "var(--ds-surface-track)",
          }}
        >
          <div className="flex flex-col items-start gap-1">
            <button
              type="button"
              onClick={onReconcile}
              disabled={reconcilePending || reconcileBlocked}
              className="rounded-lg border border-[var(--ds-border-default)] bg-[var(--ds-surface-raised)] px-2.5 py-1 text-xs text-[var(--ds-text-primary)] transition-colors hover:bg-[var(--ds-surface-hover)] disabled:cursor-not-allowed disabled:opacity-50"
              style={{ minHeight: isMobile ? 44 : 28 }}
            >
              {reconcilePending ? "正在核对..." : "核对结果并继续"}
            </button>
            {reconcileBlockedReason && (
              <span className="text-xs text-[var(--ds-text-secondary)]">
                {reconcileBlockedReason}
              </span>
            )}
          </div>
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
          {canWindowLive && historyEntries.length > 0 && (
            <>
              <button
                type="button"
                aria-expanded={showAllLiveRows}
                aria-controls={historyId}
                onClick={() => setShowAllLiveRows((current) => !current)}
                className="chat-activity-history-toggle mb-0.5 inline-flex w-fit items-center gap-1 rounded-md px-1.5 py-0.5 text-[11px] text-[var(--chat-text-tertiary)] opacity-70 transition-[color,opacity] hover:text-[var(--chat-text-secondary)] hover:opacity-100 focus-visible:opacity-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--chat-border)]"
              >
                <ChevronUp
                  size={12}
                  aria-hidden
                  className={`shrink-0 transition-transform motion-reduce:transition-none${
                    showAllLiveRows ? " rotate-180" : ""
                  }`}
                />
                <span>
                  {showAllLiveRows
                    ? `只看最新 ${LIVE_PREVIEW_LIMIT} 条`
                    : `查看更早的 ${hiddenCount} 项活动`}
                </span>
              </button>
              <div
                id={historyId}
                data-testid="activity-history"
                data-expanded={showAllLiveRows ? "true" : "false"}
                className="chat-activity-history"
                style={{ height: historyHeight }}
                aria-hidden={showAllLiveRows ? undefined : true}
                inert={showAllLiveRows ? undefined : true}
              >
                <div
                  ref={historyContentRef}
                  className="chat-activity-history-content"
                >
                  {historyEntries.map((entry) =>
                    entry.kind === "group" ? (
                      <ActivityGroupRow
                        key={entry.id}
                        group={entry}
                        isMobile={isMobile}
                      />
                    ) : (
                      <ActivityItem
                        key={entry.activity.id}
                        activity={entry.activity}
                      />
                    ),
                  )}
                </div>
              </div>
            </>
          )}
          {latestEntries.map((entry) =>
            entry.kind === "group" ? (
              <ActivityGroupRow key={entry.id} group={entry} isMobile={isMobile} />
            ) : (
              <ActivityItem key={entry.activity.id} activity={entry.activity} />
            ),
          )}
          {showRunInspectorLink && sessionId && runId && (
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
