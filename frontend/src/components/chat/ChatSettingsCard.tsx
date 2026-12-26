"use client";

import { Button } from "antd";
import { ChevronDown, SlidersHorizontal } from "lucide-react";
import { useId, useState, type ReactNode } from "react";

import { InteractionPanel } from "./InteractionPanel";
import styles from "./ChatSettingsCard.module.css";

/**
 * Explicit contract marker: `ChatSettingsCard` is non-blocking and MUST NEVER
 * pause `ChatInput` (`sendPaused`), unlike `AskUserPanel` / `ApprovalPanel`.
 */
export const CHAT_SETTINGS_CARD_BLOCKS_COMPOSER = false as const;

export type ChatSettingsCardStatus = "manual" | "ai_editing" | "read_only";

const STATUS_LABELS: Readonly<Record<ChatSettingsCardStatus, string>> = {
  manual: "手动",
  ai_editing: "AI 调整中 · 尚未应用",
  read_only: "历史只读",
};

export interface ChatSettingsCardProps {
  /** Stable identifier bound by the caller to `(owner_ref, session_id, card_id)`. */
  cardId: string;
  /** Registered `target_id` metadata (display/test binding only; never authorization). */
  targetId: string;
  title: string;
  /** Current interaction state. Forced to `"read_only"` when `readOnly` is true. */
  status?: ChatSettingsCardStatus;
  /**
   * Historical replay mode. When true:
   * - forces badge to `"历史只读"`,
   * - omits all interactive buttons (including help/collapse/actions),
   * - never restores grants or replays requests.
   */
  readOnly?: boolean;
  /** Optional supplementary icon; defaults to a neutral sliders glyph. */
  icon?: ReactNode;
  /** Help button slot (e.g. `?` popover trigger). Suppressed in `readOnly` mode. */
  helpSlot?: ReactNode;
  /** Draft diff summary slot (rendered in the panel context region). */
  diffSummary?: ReactNode;
  /** Optional historical summary shown in place of editable children in `readOnly` mode. */
  readOnlySummary?: ReactNode;
  /** Inline validation or submission error. */
  error?: string | null;
  busy?: boolean;
  /** Default collapsed state for uncontrolled usage. */
  defaultCollapsed?: boolean;
  /** Controlled collapsed state. */
  collapsed?: boolean;
  onCollapsedChange?: (collapsed: boolean) => void;
  /** Optional custom footer-right action slot. Suppressed in `readOnly` mode. */
  actions?: ReactNode;
  /** Request temporary AI draft editing (`SettingsEditGrant` flow). */
  onRequestAiEdit?: () => void;
  requestAiEditLabel?: string;
  /** Revert the latest draft change without writing saved config. */
  onUndo?: () => void;
  undoLabel?: string;
  canUndo?: boolean;
  /** Cancel/close draft assistance and discard unapplied preview. */
  onCancel?: () => void;
  cancelLabel?: string;
  /** Explicit user confirmation to persist the draft through the trusted UI path. */
  onConfirmApply?: () => void;
  confirmApplyLabel?: string;
  canConfirmApply?: boolean;
  testId?: string;
  /** Editable control content. Kept mounted via `hidden` when collapsed to preserve draft state. */
  children?: ReactNode;
}

/**
 * Non-blocking settings card shell shared by `#58` (onboarding) and `#62`
 * (settings toolization).
 *
 * Reuses `InteractionPanel` strictly as a visual shell while keeping complete
 * protocol isolation from `AskUserPanel` and `ApprovalPanel`:
 * - never sets `sendPaused` and never blocks `ChatInput`;
 * - stays mounted while collapsed so follow-up questions never wipe draft state;
 * - renders zero interactive controls in `readOnly` historical replay mode.
 */
export const ChatSettingsCard = ({
  cardId,
  targetId,
  title,
  status = "manual",
  readOnly = false,
  icon,
  helpSlot,
  diffSummary,
  readOnlySummary,
  error,
  busy = false,
  defaultCollapsed = false,
  collapsed,
  onCollapsedChange,
  actions,
  onRequestAiEdit,
  requestAiEditLabel = "让 AI 帮我调整",
  onUndo,
  undoLabel = "撤销",
  canUndo = true,
  onCancel,
  cancelLabel = "取消",
  onConfirmApply,
  confirmApplyLabel = "确认应用",
  canConfirmApply = true,
  testId,
  children,
}: ChatSettingsCardProps) => {
  const [internalCollapsed, setInternalCollapsed] = useState(defaultCollapsed);
  const contentId = useId();

  const isControlled = collapsed !== undefined;
  const effectiveStatus: ChatSettingsCardStatus = readOnly ? "read_only" : status;
  const isCollapsed = readOnly
    ? false
    : isControlled
      ? collapsed
      : internalCollapsed;

  const badgeClassName =
    effectiveStatus === "ai_editing"
      ? `${styles.badge} ${styles.badgeAiEditing}`
      : effectiveStatus === "read_only"
        ? `${styles.badge} ${styles.badgeReadOnly}`
        : styles.badge;

  const toggleCollapsed = () => {
    if (readOnly) return;
    const next = !isCollapsed;
    if (!isControlled) setInternalCollapsed(next);
    onCollapsedChange?.(next);
  };

  const guardAction = (handler: (() => void) | undefined) => () => {
    if (readOnly || busy || !handler) return;
    handler();
  };

  const hasDefaultActions =
    !readOnly &&
    Boolean(onRequestAiEdit || onUndo || onCancel || onConfirmApply);

  const footerLeft =
    !readOnly && onRequestAiEdit ? (
      <Button
        className={styles.secondary}
        autoInsertSpace={false}
        disabled={busy}
        data-testid="chat-settings-request-ai-edit"
        onClick={guardAction(onRequestAiEdit)}
      >
        {requestAiEditLabel}
      </Button>
    ) : undefined;

  const footerRight = readOnly ? undefined : actions ? (
    actions
  ) : hasDefaultActions ? (
    <div className={styles.actionGroup}>
      {onUndo && (
        <Button
          className={styles.secondary}
          autoInsertSpace={false}
          disabled={busy || !canUndo}
          data-testid="chat-settings-undo"
          onClick={guardAction(onUndo)}
        >
          {undoLabel}
        </Button>
      )}
      {onCancel && (
        <Button
          className={styles.secondary}
          autoInsertSpace={false}
          disabled={busy}
          data-testid="chat-settings-cancel"
          onClick={guardAction(onCancel)}
        >
          {cancelLabel}
        </Button>
      )}
      {onConfirmApply && (
        <Button
          type="primary"
          className={styles.primary}
          autoInsertSpace={false}
          loading={busy}
          disabled={busy || !canConfirmApply}
          data-testid="chat-settings-confirm-apply"
          onClick={guardAction(onConfirmApply)}
        >
          {confirmApplyLabel}
        </Button>
      )}
    </div>
  ) : undefined;

  return (
    <div
      data-testid={testId ?? "chat-settings-card"}
      data-card-id={cardId}
      data-target-id={targetId}
      data-status={effectiveStatus}
      data-readonly={readOnly ? "true" : "false"}
      data-collapsed={isCollapsed ? "true" : "false"}
      data-blocks-composer="false"
    >
      <InteractionPanel
        ariaLabel={title}
        icon={icon ?? <SlidersHorizontal size={18} strokeWidth={2} />}
        title={title}
        busy={busy && !readOnly}
        headerAside={
          <span className={styles.headerAside}>
            <span className={badgeClassName} data-testid="chat-settings-status">
              {STATUS_LABELS[effectiveStatus]}
            </span>
            {!readOnly && helpSlot}
            {!readOnly && (
              <button
                type="button"
                className={styles.collapseToggle}
                aria-expanded={!isCollapsed}
                aria-controls={contentId}
                aria-label={isCollapsed ? "展开设置卡片" : "收起设置卡片"}
                data-testid="chat-settings-collapse-toggle"
                onClick={toggleCollapsed}
              >
                <ChevronDown
                  size={15}
                  strokeWidth={2}
                  aria-hidden="true"
                  className={
                    isCollapsed
                      ? styles.chevron
                      : `${styles.chevron} ${styles.chevronExpanded}`
                  }
                />
              </button>
            )}
          </span>
        }
        context={
          !isCollapsed && diffSummary ? (
            <div className={styles.diffSummary} data-testid="chat-settings-diff">
              {diffSummary}
            </div>
          ) : undefined
        }
        footerLeft={!isCollapsed ? footerLeft : undefined}
        footerRight={!isCollapsed ? footerRight : undefined}
      >
        {isCollapsed && (
          <p className={styles.collapsedHint} data-testid="chat-settings-collapsed-hint">
            已收起，草稿已保留；你可以继续提问或展开继续编辑。
          </p>
        )}
        {/* Keep children mounted via `hidden` so collapsing during follow-ups never drops draft state. */}
        <div
          id={contentId}
          className={styles.bodyContent}
          hidden={isCollapsed}
          aria-hidden={isCollapsed || undefined}
        >
          {readOnly ? readOnlySummary ?? children : children}
          {readOnly && (
            <p className={styles.readOnlyNote} data-testid="chat-settings-readonly-note">
              历史回放仅展示当时允许保存的只读结果，不会恢复授权或重放请求。
            </p>
          )}
          {!readOnly && error && (
            <p className={styles.error} role="alert">
              {error}
            </p>
          )}
        </div>
      </InteractionPanel>
    </div>
  );
};

export default ChatSettingsCard;
