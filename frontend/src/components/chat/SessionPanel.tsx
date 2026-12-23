"use client";

import { useState } from "react";
import {
  CircleAlert,
  Clock,
  Loader2,
  MessageCircle,
  Plus,
  Search,
  Trash2,
} from "lucide-react";
import { DraggablePanel } from "@lobehub/ui";
import { NekoMascot } from "@/components/brand";
import type { Session } from "@/stores/useChatStore";
import type {
  RunExecutionStatus,
  SessionActivityMeta,
} from "@/stores/useRunExecutionStore";
import styles from "./SessionPanel.module.css";

interface SessionPanelProps {
  sessions: Session[];
  activeSessionId: string | null;
  sessionSearch: string;
  isDarkMode: boolean;
  runStatuses?: Map<string, RunExecutionStatus>;
  /** Server-derived Session activity and durable unread watermark. */
  sessionMeta?: Map<string, SessionActivityMeta>;
  onSearchChange: (value: string) => void;
  onCreateSession: () => void;
  onSwitchSession: (id: string) => void;
  onDeleteSession?: (id: string) => void;
  embedded?: boolean;
  mobileOpen?: boolean;
  onCloseMobile?: () => void;
}

const RUN_STATUS_LABELS: Record<RunExecutionStatus, string> = {
  pending: "排队中",
  running: "运行中",
  waiting_reconciliation: "等待核对结果",
  waiting_approval: "等待审批",
  waiting_input: "等待输入",
  succeeded: "已完成",
  failed: "已失败",
  cancelled: "已取消",
  timed_out: "已超时",
};

type SidebarIndicator =
  | { kind: "running"; status: RunExecutionStatus; label: string }
  | { kind: "waiting"; status: RunExecutionStatus; label: string }
  | { kind: "failed"; status: RunExecutionStatus; label: string }
  | { kind: "unread"; label: string };

const ACTIVE_SIDEBAR_STATUSES: ReadonlySet<RunExecutionStatus> = new Set([
  "pending",
  "running",
  "waiting_approval",
  "waiting_input",
]);

/**
 * Sidebar status priority: waiting for the user, then executing work, then a
 * failure, then an unread result. A succeeded Run is represented by its unread
 * dot instead of a permanent "done" marker.
 */
function resolveIndicator(
  sessionId: string,
  runStatuses: Map<string, RunExecutionStatus> | undefined,
  sessionMeta: Map<string, SessionActivityMeta> | undefined,
): SidebarIndicator | null {
  const meta = sessionMeta?.get(sessionId);
  const runStatus = runStatuses?.get(sessionId) ?? meta?.lastRunStatus ?? null;

  if (
    runStatus === "waiting_approval" ||
    runStatus === "waiting_input" ||
    runStatus === "waiting_reconciliation"
  ) {
    return {
      kind: "waiting",
      status: runStatus,
      label: RUN_STATUS_LABELS[runStatus],
    };
  }
  if (runStatus !== null && runStatus !== undefined && ACTIVE_SIDEBAR_STATUSES.has(runStatus)) {
    return { kind: "running", status: runStatus, label: RUN_STATUS_LABELS[runStatus] };
  }
  if (runStatus === "failed" || runStatus === "timed_out") {
    return {
      kind: "failed",
      status: runStatus,
      label: RUN_STATUS_LABELS[runStatus],
    };
  }
  if (meta !== undefined && meta.unreadCount > 0) {
    return { kind: "unread", label: "有新回复" };
  }
  return null;
}

function SidebarStatusIcon({ indicator }: { indicator: SidebarIndicator }) {
  if (indicator.kind === "waiting") {
    // Waiting for a human must not look like ongoing work: static icon, no spin.
    const Icon = indicator.status === "waiting_input" ? MessageCircle : Clock;
    return <Icon size={15} aria-hidden="true" />;
  }
  if (indicator.kind === "failed") {
    return <CircleAlert size={15} aria-hidden="true" />;
  }
  if (indicator.kind === "unread") {
    return <span className={styles.unreadDot} aria-hidden="true" />;
  }
  return (
    <Loader2
      size={15}
      strokeWidth={2}
      className="animate-spin motion-reduce:animate-none"
      aria-hidden="true"
    />
  );
}

function formatSessionTime(updatedAt: Session["updatedAt"]): string {
  if (updatedAt === null) return "";
  try {
    const date =
      updatedAt instanceof Date ? updatedAt : new Date(updatedAt as unknown as string);
    return Number.isNaN(date.getTime()) ? "" : date.toLocaleString();
  } catch {
    return "";
  }
}

export default function SessionPanel({
  sessions,
  activeSessionId,
  sessionSearch,
  isDarkMode,
  runStatuses,
  sessionMeta,
  onSearchChange,
  onCreateSession,
  onSwitchSession,
  onDeleteSession,
  embedded = false,
  mobileOpen = false,
  onCloseMobile,
}: SessionPanelProps) {
  const [panelExpanded, setPanelExpanded] = useState(true);
  const filteredSessions = sessionSearch
    ? sessions.filter((session) =>
        session.title.toLowerCase().includes(sessionSearch.toLowerCase()),
      )
    : sessions;

  const content = (
    <div
      className={styles.panel}
      data-session-theme={isDarkMode ? "dark" : "light"}
    >
      <div className={styles.head}>
        <h3 className={styles.title}>会话</h3>
        <button
          type="button"
          className={styles.newButton}
          aria-label="新建会话"
          title="新建会话"
          onClick={() => onCreateSession()}
        >
          <Plus size={16} />
        </button>
      </div>

      <div className={styles.searchWrap}>
        <input
          type="text"
          value={sessionSearch}
          onChange={(event) => onSearchChange(event.target.value)}
          placeholder="搜索会话..."
          className={styles.search}
        />
        <Search size={14} className={styles.searchIcon} />
      </div>

      <div className={styles.list}>
        {filteredSessions.map((session) => {
          const indicator = resolveIndicator(
            session.id,
            runStatuses,
            sessionMeta,
          );
          return (
            <div
              key={session.id}
              className={styles.item}
              data-testid="session-item"
              data-session-id={session.id}
              data-active={activeSessionId === session.id}
            >
              <button
                type="button"
                className={styles.switch}
                aria-pressed={activeSessionId === session.id}
                onClick={() => onSwitchSession(session.id)}
              >
                <div className={styles.name} title={session.title} data-testid="session-title">
                  {session.title}
                </div>
                <div className={styles.time} data-testid="session-time">
                  {formatSessionTime(session.updatedAt)}
                </div>
              </button>
              <div className={styles.trailing}>
                {onDeleteSession && (
                  <button
                    type="button"
                    className={styles.delete}
                    aria-label="删除会话"
                    title="删除会话"
                    data-testid="session-delete"
                    onClick={(event) => {
                      event.stopPropagation();
                      onDeleteSession(session.id);
                    }}
                  >
                    <Trash2 size={15} />
                  </button>
                )}
                {indicator ? (
                  <span
                    className={`${styles.runStatus} ${styles.statusTrack}`}
                    data-testid="session-run-status"
                    data-status={indicator.kind === "unread" ? "unread" : indicator.status}
                    data-kind={indicator.kind}
                    title={indicator.label}
                    role="img"
                    aria-label={indicator.label}
                  >
                    <SidebarStatusIcon indicator={indicator} />
                  </span>
                ) : null}
              </div>
            </div>
          );
        })}

        {filteredSessions.length === 0 && (
          <div className={styles.empty}>
            <NekoMascot
              action="tilt"
              play="still"
              size={44}
              decorative
              style={{ marginBottom: 8 }}
            />
            <p>暂无会话</p>
            <p className={styles.emptyHint}>点击上方按钮创建新会话</p>
          </div>
        )}
      </div>
    </div>
  );

  if (embedded) {
    return (
      <div className="h-full min-h-0 w-full overflow-hidden">{content}</div>
    );
  }

  return (
    <DraggablePanel
      className="h-full"
      classNames={{ handle: "session-history-toggle" }}
      defaultExpand
      expandable
      expand={mobileOpen || panelExpanded}
      onExpandChange={(expanded) => {
        setPanelExpanded(expanded);
        if (!expanded && mobileOpen) onCloseMobile?.();
      }}
      minWidth={200}
      mode="fixed"
      pin
      placement="left"
      showBorder
      style={{ background: "var(--surface-navigation)" }}
    >
      {content}
    </DraggablePanel>
  );
}
