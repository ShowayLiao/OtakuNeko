import { useId, useState } from "react";
import {
  Ban,
  BookOpen,
  Brain,
  CheckCircle2,
  ChevronRight,
  Circle,
  CircleHelp,
  CircleSlash,
  Clock,
  Database,
  Layers,
  Loader2,
  Search,
  ShieldQuestion,
  Timer,
  Wrench,
  XCircle,
} from "lucide-react";

import { useMobileLayout } from "@/hooks/useMobileLayout";
import {
  TERMINAL_STATUS_LABELS,
  activityDetailLines,
  activitySummary,
  formatDuration,
  hasActivityDetail,
  isSettledActivityStatus,
  type ActivityStatus,
  type ChatActivity,
} from "@/lib/activityTimeline";

const SECONDARY_COLOR = "var(--chat-text-secondary)";
const TERTIARY_COLOR = "var(--chat-text-tertiary)";
const DANGER_COLOR = "var(--chat-danger)";
const TOOL_ERROR_COLOR = "var(--chat-tool-error)";
const WARNING_COLOR = "var(--chat-warning)";

function ActivityKindIcon({ activity }: { activity: ChatActivity }) {
  const size = 13;
  const style = { color: TERTIARY_COLOR };
  if (activity.kind === "thinking") {
    return <Brain size={size} style={style} aria-hidden />;
  }
  if (activity.kind === "approval") {
    return <ShieldQuestion size={size} style={style} aria-hidden />;
  }
  if (activity.kind === "compaction") {
    return <Layers size={size} style={style} aria-hidden />;
  }
  switch (activity.family) {
    case "search":
      return <Search size={size} style={style} aria-hidden />;
    case "catalog":
      return <Database size={size} style={style} aria-hidden />;
    case "memory":
      return <BookOpen size={size} style={style} aria-hidden />;
    case "system":
      return <Clock size={size} style={style} aria-hidden />;
    default:
      return <Wrench size={size} style={style} aria-hidden />;
  }
}

function ActivityStatusIcon({ status }: { status: ActivityStatus }) {
  const size = 13;
  switch (status) {
    case "running":
      return (
        <Loader2
          className="animate-spin motion-reduce:animate-none"
          size={size}
          style={{ color: SECONDARY_COLOR }}
          aria-hidden
        />
      );
    case "pending":
      return <Circle size={size} style={{ color: TERTIARY_COLOR }} aria-hidden />;
    case "success":
      return (
        <CheckCircle2
          size={size}
          style={{ color: TERTIARY_COLOR }}
          aria-hidden
        />
      );
    case "error":
      return (
        <XCircle size={size} style={{ color: TOOL_ERROR_COLOR }} aria-hidden />
      );
    case "denied":
      return <Ban size={size} style={{ color: DANGER_COLOR }} aria-hidden />;
    case "cancelled":
      return <Ban size={size} style={{ color: TERTIARY_COLOR }} aria-hidden />;
    case "timeout":
      return (
        <Timer size={size} style={{ color: WARNING_COLOR }} aria-hidden />
      );
    case "rejected":
      return (
        <CircleSlash
          size={size}
          style={{ color: TERTIARY_COLOR }}
          aria-hidden
        />
      );
    default:
      return (
        <CircleHelp size={size} style={{ color: WARNING_COLOR }} aria-hidden />
      );
  }
}

function statusTextClass(status: ActivityStatus): string {
  switch (status) {
    case "error":
      return "text-[var(--chat-tool-error)]";
    case "denied":
      return "text-[var(--chat-danger)]";
    case "timeout":
    case "interrupted":
      return "text-[var(--chat-warning)]";
    case "cancelled":
    case "rejected":
      return "text-[var(--chat-text-tertiary)]";
    default:
      return "text-[var(--chat-text-tertiary)]";
  }
}

export default function ActivityItem({
  activity,
}: {
  activity: ChatActivity;
}) {
  const [userExpanded, setUserExpanded] = useState(false);
  const isMobile = useMobileLayout();
  const detailsId = useId();
  const summary = activitySummary(activity);
  const expandable = hasActivityDetail(activity);
  const expanded = expandable && userExpanded;
  const terminalLabel = isSettledActivityStatus(activity.status)
    ? TERMINAL_STATUS_LABELS[
        activity.status as Exclude<ActivityStatus, "pending" | "running">
      ]
    : null;
  // Success is already conveyed by the status icon; text labels are reserved
  // for states the user must not miss (failure, denial, unknown outcome).
  const showTerminalLabel =
    terminalLabel !== null && activity.status !== "success";
  const summaryClass =
    activity.status === "cancelled" || activity.status === "rejected"
      ? "text-[var(--chat-text-tertiary)]"
      : "text-[var(--chat-text)]";

  const rowContent = (
    <>
      <ActivityKindIcon activity={activity} />
      <span className="shrink-0 text-[var(--chat-text-tertiary)]">
        {activity.label}
      </span>
      <span aria-hidden className="shrink-0 text-[var(--chat-text-tertiary)]">
        ·
      </span>
      <span
        className={`min-w-0 flex-1 truncate ${summaryClass}`}
        title={summary}
      >
        {summary}
      </span>
      <span className="ml-1 flex shrink-0 items-center gap-1.5">
        {activity.durationMs !== undefined && (
          <span className="text-[10px] tabular-nums text-[var(--chat-text-tertiary)]">
            {formatDuration(activity.durationMs)}
          </span>
        )}
        {showTerminalLabel && (
          <span className={`text-[10px] ${statusTextClass(activity.status)}`}>
            {terminalLabel}
          </span>
        )}
        <ActivityStatusIcon status={activity.status} />
        {expandable && (
          <ChevronRight
            size={12}
            className="transition-transform motion-reduce:transition-none"
            style={{
              color: TERTIARY_COLOR,
              transform: expanded ? "rotate(90deg)" : undefined,
            }}
            aria-hidden
          />
        )}
      </span>
    </>
  );

  const rowClass =
    "flex w-full min-w-0 items-center gap-2 rounded-md px-1.5 py-1 text-left text-xs leading-5 transition-colors";

  return (
    <div className="min-w-0">
      {expandable ? (
        <button
          type="button"
          aria-expanded={expanded}
          aria-controls={detailsId}
          aria-label={`${activity.label} ${summary}详情`}
          onClick={() => setUserExpanded((current) => !current)}
          className={`${rowClass} hover:bg-[var(--chat-hover)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--chat-border)]`}
          style={{ minHeight: isMobile ? 40 : 26 }}
        >
          {rowContent}
        </button>
      ) : (
        <div className={rowClass} style={{ minHeight: isMobile ? 40 : 26 }}>
          {rowContent}
        </div>
      )}
      {expanded && (
        <div
          id={detailsId}
          className="ml-6 mt-0.5 rounded-md bg-[var(--chat-fill)] px-2 py-1.5 font-mono text-[11px] leading-relaxed"
        >
          {activityDetailLines(activity).map((line) => (
            <div key={line.label} className="flex min-w-0 gap-1.5">
              <span className="shrink-0 text-[var(--chat-text-tertiary)]">
                {line.label}
              </span>
              <span className="min-w-0 break-words text-[var(--chat-text-secondary)]">
                {line.value}
              </span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
