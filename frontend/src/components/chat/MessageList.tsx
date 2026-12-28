"use client";

import { memo, useCallback, useEffect, useMemo, useState } from "react";
import { createPortal } from "react-dom";
import type { Message } from "@/stores/useChatStore";
import { Copy, ExternalLink } from "lucide-react";
import AgentMessageRenderer from "./AgentMessageRenderer";
import ChatWelcomeStage from "./ChatWelcomeStage";
import MessageSources from "./MessageSources";
import ReferenceChipList, { referenceDetailDomId } from "./ReferenceChipList";
import ReferenceDetail from "./ReferenceDetail";
import type { RunView } from "./chatDisplayTypes";
import {
  historyReferenceViews,
  quoteReferenceFromSelection,
  quoteSourceLabel,
  type ComposerReference,
  type ReferenceView,
} from "./references";
import { openMediaDetail } from "@/services/media/detailController";
import { NekoMascot, NekoWordmark } from "@/components/brand";
import {
  resolveAssistantMascotState,
  resolveAssistantStatusLabel,
} from "./assistantMascotState";
import GenuiAnswerParts from "@/components/genui/GenuiParts";
import RichParts from "@/components/rich/RichParts";
import { hasProtocolLine } from "./protocolLine";
import { isRunInspectorEnabled } from "@/lib/runInspectorVisibility";
import {
  createNavReturnContext,
  type ResolvedRestrictedNavTarget,
  type RestrictedNavReturnContext,
} from "@/lib/navigation/restrictedTargets";

/** Message shape accepted by MessageList (compatible with v1/v2 store Message + v3). */
export type MessageListMessage = Omit<Message, "interactiveUi"> & {
  interactiveUi?: 1 | 2 | 3;
  /** Out-of-band server verification receipt for v3 ScheduleTimeline blocks. */
  richServerVerified?: boolean;
};

/** Terminal run states where already-shown interactive blocks become read-only. */
const GENUI_READ_ONLY_TERMINAL_STATUSES = new Set([
  "failed",
  "cancelled",
  "canceled",
  "interrupted",
  "aborted",
  "timeout",
  "timed_out",
]);

interface MessageListProps {
  messages: MessageListMessage[];
  loading: boolean;
  activeRun?: RunView;
  /** Only called for the latest message of a failed Run. */
  onRetry?: () => void;
  /** The retried request is in flight; keep the retry button disabled. */
  retryPending?: boolean;
  /** Resume the active Run parked on WAITING_RECONCILIATION. */
  onReconcile?: () => void;
  /** A reconcile request is in flight. */
  reconcilePending?: boolean;
  /** Why reconcile is unavailable; disables the action and shows the hint. */
  reconcileBlockedReason?: string | null;
  /** Put a quote reference (from a selection) back into the Composer. */
  onQuoteReference?: (reference: ComposerReference) => void;
  /** Prefill the Composer with the interactive-card prompt (never sends). */
  onComposeGenuiDraft?: () => void;
  /** Prefill the Composer with a starter prompt from the welcome stage (never sends). */
  onPrefillDraft?: (text: string) => void;
  /**
   * Whether the current model/deployment currently negotiates GenUI.
   * False degrades historical v1/v2/v3 answers to readable text (no cards, no JSON).
   */
  genuiAvailable?: boolean;
  /** Owns these Runs; enabling the Run Inspector deep link. */
  sessionId?: string | null;
  /** When true, forces historical/read-only presentation (disables v3 Navigate & controls). */
  readOnly?: boolean;
  /** Restricted navigation handler for settled v3 Navigate nodes. */
  onNavigate?: (
    resolved: ResolvedRestrictedNavTarget,
    returnContext?: RestrictedNavReturnContext,
  ) => void;
}

interface SelectionMenuState {
  x: number;
  y: number;
  placement: "above" | "below";
  selectedText: string;
  reference: ComposerReference | null;
  hint?: string;
}

interface ExpandedReference {
  messageId: string;
  referenceId: string;
}

function CopyMessageButton({
  content,
  className,
}: {
  content: string;
  className: string;
}) {
  return (
    <button
      type="button"
      aria-label="复制消息"
      title="复制消息"
      className={`inline-flex items-center justify-center rounded-md text-[var(--chat-text-tertiary)] transition-colors hover:bg-[var(--chat-hover)] hover:text-[var(--chat-text-secondary)] focus-visible:opacity-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--chat-border)] ${className}`}
      onClick={() => void navigator.clipboard.writeText(content)}
    >
      <Copy size={15} aria-hidden="true" />
    </button>
  );
}

function closestElement(node: Node | null): Element | null {
  if (!node) return null;
  return node.nodeType === Node.ELEMENT_NODE
    ? (node as Element)
    : node.parentElement;
}

function countOccurrences(text: string, needle: string): number {
  if (!needle) return 0;
  let count = 0;
  let index = text.indexOf(needle);
  while (index >= 0) {
    count += 1;
    index = text.indexOf(needle, index + 1);
  }
  return count;
}

interface MessageRowProps {
  message: MessageListMessage;
  /** Live Run view; only the message owned by the active Run receives it. */
  run?: RunView;
  isStreaming: boolean;
  /** Only provided for the latest assistant message of a failed Run. */
  onRetry?: () => void;
  retryPending?: boolean;
  onReconcile?: () => void;
  reconcilePending?: boolean;
  reconcileBlockedReason?: string | null;
  sessionId?: string | null;
  /** Current model/deployment GenUI availability; defaults to true for tests. */
  genuiAvailable: boolean;
  /** True for read-only/historical replay surfaces (forces v3 Navigate/controls inert). */
  readOnly: boolean;
  /** Optional restricted navigation handler for settled v3 Navigate buttons. */
  onNavigate?: (
    resolved: ResolvedRestrictedNavTarget,
    returnContext?: RestrictedNavReturnContext,
  ) => void;
  /** Entry role lookup for quote source labels (identity stays stable per delta). */
  roleByEntryId: ReadonlyMap<string, "user" | "assistant">;
  /** Reference expanded for this message, or null. */
  expandedReferenceId: string | null;
  highlighted: boolean;
  onToggleReference: (messageId: string, referenceId: string) => void;
  onViewSource: (reference: ReferenceView) => void;
  onCollapseReference: () => void;
}

/**
 * 单条消息行。流式输出期间历史 Message 对象保持同一身份，memo 让未变化的
 * 历史行（含 Markdown）跳过重新渲染；只传入真正影响该行的值。
 */
const MessageRow = memo(function MessageRow({
  message,
  run,
  isStreaming,
  onRetry,
  retryPending,
  onReconcile,
  reconcilePending,
  reconcileBlockedReason,
  sessionId,
  genuiAvailable,
  readOnly,
  onNavigate,
  roleByEntryId,
  expandedReferenceId,
  highlighted,
  onToggleReference,
  onViewSource,
  onCollapseReference,
}: MessageRowProps) {
  const isAssistant = message.role === "assistant";
  const isUser = message.role === "user";
  const activities = message.activities ?? [];
  const isError = message.content.startsWith("Error:");
  const hasContent = message.content.trim().length > 0;
  const citations = isAssistant ? (message.citations ?? []) : [];
  const unresolvedCitationCount = isAssistant
    ? (message.unresolvedCitationCount ?? 0)
    : 0;
  // Citations are a server projection of persisted content: never show them
  // for a live stream or for a message without a source version. An answer
  // whose citations all failed verification still has evidence to surface.
  const showSources =
    isAssistant &&
    !isStreaming &&
    Boolean(message.sourceVersion) &&
    (citations.length > 0 || unresolvedCitationCount > 0);
  const messageStatus = isError ? "error" : undefined;
  const waitingReconciliation = Boolean(run?.waitingReconciliation);
  const statusInput = isAssistant
    ? {
        activities,
        isStreaming,
        hasContent,
        run,
        terminalStatus: run ? undefined : (message.activityTerminalStatus ?? null),
        isError,
      }
    : null;
  const mascotState = statusInput
    ? resolveAssistantMascotState(statusInput)
    : null;
  const statusLabel = statusInput
    ? resolveAssistantStatusLabel(statusInput)
    : null;
  const isLiveSticky =
    isAssistant &&
    (isStreaming || (Boolean(run) && !run?.terminalStatus));
  const historyReferences = isUser
    ? historyReferenceViews(
        message.extra?.referenceDisplay,
        message.extra?.references,
        roleByEntryId,
      )
    : [];
  const expandedForMessage = historyReferences.find(
    (reference) => reference.id === expandedReferenceId,
  );
  // Interactive UI blocks are read-only once their Run ends abnormally
  // (failed/cancelled/timeout); normally settled answers stay interactive.
  const terminalForGenui = run
    ? run.terminalStatus
    : (message.activityTerminalStatus ?? null);
  const abnormalTerminal = GENUI_READ_ONLY_TERMINAL_STATUSES.has(
    terminalForGenui ?? "",
  );
  // v1 cards, v2 rich content, and v3 rich content use strictly isolated parsers;
  // the spec version negotiated by the Run decides which renderer may parse it.
  const interactiveUi = message.interactiveUi;
  const genuiEnabled =
    interactiveUi === 1 || interactiveUi === 2 || interactiveUi === 3;
  const genuiInteractive =
    !readOnly && genuiEnabled && genuiAvailable && !abnormalTerminal;
  const v3Committed =
    !isStreaming && Boolean(message.sourceVersion) && !abnormalTerminal;
  const v3ReadOnly = readOnly || !genuiInteractive;
  const navReturnContext = useMemo(
    () => (sessionId ? createNavReturnContext({ sessionId }) : undefined),
    [sessionId],
  );

  return (
    <article
      data-message-id={message.id}
      data-message-role={message.role}
      data-entry-id={message.entryId}
      className={`chat-message relative flex min-w-0 flex-col gap-1.5 ${
        isUser
          ? "ml-auto w-fit max-w-[80%] items-end sm:max-w-[85%]"
          : "mr-auto w-full"
      } ${highlighted ? "rounded-xl ring-2 ring-[var(--chat-border)]" : ""}`}
    >
      {isAssistant && mascotState && (
        <div
          className={`flex items-center gap-2.5${
            isLiveSticky ? " chat-avatar-sticky -mx-2 rounded-lg px-2 py-1.5" : ""
          }`}
        >
          <NekoMascot
            action={mascotState.action}
            play={mascotState.play}
            size={32}
            decorative
            testId="assistant-avatar-mascot"
            className="shrink-0"
          />
          <div className="flex min-h-5 flex-wrap items-center gap-2 text-xs text-[var(--chat-text-tertiary)]">
            <NekoWordmark
              height={16}
              variant="orbit"
              play={statusLabel?.active ? "loop" : "still"}
              label="NekoMeow"
              testId="assistant-header-wordmark"
            />
            {statusLabel && (
              <span
                role="status"
                aria-live="polite"
                className="text-[var(--chat-text-secondary)]"
              >
                {statusLabel.text}
              </span>
            )}
            {isError && (
              <span role="alert" className="text-[var(--chat-danger)]">
                回复失败
              </span>
            )}
          </div>
        </div>
      )}

      {isAssistant ? (
        <AgentMessageRenderer
          activities={activities}
          isStreaming={isStreaming}
          hasContent={hasContent}
          run={run}
          terminalStatus={
            run ? undefined : (message.activityTerminalStatus ?? null)
          }
          messageStatus={messageStatus}
          onRetry={onRetry}
          retryPending={retryPending}
          waitingReconciliation={waitingReconciliation}
          onReconcile={waitingReconciliation ? onReconcile : undefined}
          reconcilePending={reconcilePending}
          reconcileBlockedReason={reconcileBlockedReason}
          sessionId={sessionId}
          runId={run?.runId ?? message.runId ?? null}
        >
          {message.content && (
            <div data-message-content className="min-w-0">
              {interactiveUi === 3 ? (
                <RichParts
                  specVersion={3}
                  messageId={message.id}
                  revisionId={message.sourceVersion ?? null}
                  content={message.content}
                  enabled
                  streaming={isStreaming}
                  interactive={genuiInteractive}
                  available={genuiAvailable}
                  committed={v3Committed}
                  readOnly={v3ReadOnly}
                  serverVerified={message.richServerVerified === true}
                  returnContext={navReturnContext}
                  onNavigate={onNavigate}
                />
              ) : interactiveUi === 2 ||
                (interactiveUi !== 1 && hasProtocolLine(message.content, isStreaming)) ? (
                <RichParts
                  messageId={message.id}
                  revisionId={message.sourceVersion ?? null}
                  content={message.content}
                  enabled={interactiveUi === 2}
                  streaming={isStreaming}
                  interactive={genuiInteractive}
                  available={genuiAvailable}
                />
              ) : (
                <GenuiAnswerParts
                  messageId={message.id}
                  revisionId={message.sourceVersion ?? null}
                  content={message.content}
                  enabled={interactiveUi === 1}
                  streaming={isStreaming}
                  interactive={genuiInteractive}
                  available={genuiAvailable}
                />
              )}
            </div>
          )}
          {showSources && (
            <MessageSources
              citations={citations}
              unresolvedCount={unresolvedCitationCount}
            />
          )}
        </AgentMessageRenderer>
      ) : (
        <div
          data-message-content
          className="min-w-0 max-w-full whitespace-pre-wrap break-words rounded-2xl rounded-br-md bg-[var(--chat-user-bubble)] px-3.5 py-2 text-[15px] leading-[1.65] text-[var(--chat-text)]"
        >
          {message.content}
        </div>
      )}

      {isUser && historyReferences.length > 0 && (
        <div className="flex w-full flex-col items-end gap-2">
          {expandedForMessage && (
            <div className="w-full max-w-[560px] text-left">
              <ReferenceDetail
                key={expandedForMessage.id}
                id={referenceDetailDomId(
                  `history-${message.id}`,
                  expandedForMessage.id,
                )}
                reference={expandedForMessage}
                mode="readonly"
                onViewSource={onViewSource}
                onCollapse={onCollapseReference}
              />
            </div>
          )}
          <ReferenceChipList
            references={historyReferences}
            expandedId={expandedReferenceId}
            detailIdPrefix={`history-${message.id}`}
            onToggle={(referenceId) =>
              onToggleReference(message.id, referenceId)
            }
          />
        </div>
      )}

      {isUser &&
        Array.isArray(message.extra?.contextItems) &&
        message.extra.contextItems.length > 0 && (
          <ul className="flex max-w-full flex-wrap justify-end gap-2">
            {message.extra.contextItems.map(
              (item: { id: string; title: string }) => (
                <li
                  key={item.id}
                  className="max-w-full truncate rounded-full border border-[var(--chat-border)] bg-[var(--chat-fill)] px-2.5 py-1 text-xs text-[var(--chat-text-secondary)]"
                  title={item.title}
                >
                  {item.title}
                </li>
              ),
            )}
          </ul>
        )}

      {message.content && (
        <div
          className={
            isUser
              ? "chat-message-actions absolute bottom-0 right-full mr-1 flex"
              : "chat-message-actions mt-0.5 flex"
          }
        >
          <CopyMessageButton
            content={message.content}
            className="h-11 w-11 sm:h-8 sm:w-8"
          />
        </div>
      )}
    </article>
  );
});

export default function MessageList({
  messages,
  loading,
  activeRun,
  onRetry,
  retryPending,
  onReconcile,
  reconcilePending,
  reconcileBlockedReason,
  onQuoteReference,
  onComposeGenuiDraft,
  onPrefillDraft,
  sessionId = null,
  genuiAvailable = true,
  readOnly = false,
  onNavigate,
}: MessageListProps) {
  const [expandedReference, setExpandedReference] =
    useState<ExpandedReference | null>(null);
  const [selectionMenu, setSelectionMenu] = useState<SelectionMenuState | null>(
    null,
  );
  const [sourceHint, setSourceHint] = useState<string | null>(null);
  const [highlightedEntryId, setHighlightedEntryId] = useState<string | null>(
    null,
  );
  const inspectorEnabled = isRunInspectorEnabled();

  const latestMessageId = messages.at(-1)?.id;
  // Retry belongs to the newest turn only; older failures are history.
  const lastAssistantId =
    [...messages].reverse().find((message) => message.role === "assistant")
      ?.id ?? null;
  const retryActive =
    Boolean(onRetry) && activeRun?.terminalStatus === "failed";

  // 历史引用的来源说明需要被引用消息的作者角色（display 快照不含 role）。
  // 流式增量只改变正文，不改变条目集合与角色，因此用内容签名做 memo 依赖，
  // 让 roleByEntryId 在增量渲染之间保持同一身份，避免历史行因此失效。
  const roleSignature = messages
    .map((message) => (message.entryId ? `${message.role}:${message.entryId}` : ""))
    .join("|");
  const roleByEntryId = useMemo(() => {
    const roles = new Map<string, "user" | "assistant">();
    for (const message of messages) {
      if (message.entryId) {
        roles.set(message.entryId, message.role === "user" ? "user" : "assistant");
      }
    }
    return roles;
    // roleSignature 是 messages 中条目与角色的完整投影，增量只改正文时无需重建。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [roleSignature]);

  useEffect(() => {
    if (!selectionMenu) return;
    const dismiss = (event: MouseEvent) => {
      const target = event.target as Element | null;
      if (target?.closest?.("[data-selection-menu]")) return;
      setSelectionMenu(null);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setSelectionMenu(null);
    };
    document.addEventListener("mousedown", dismiss);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", dismiss);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [selectionMenu]);

  useEffect(() => {
    if (!sourceHint) return;
    const timer = window.setTimeout(() => setSourceHint(null), 4000);
    return () => window.clearTimeout(timer);
  }, [sourceHint]);

  useEffect(() => {
    if (!highlightedEntryId) return;
    const timer = window.setTimeout(() => setHighlightedEntryId(null), 2000);
    return () => window.clearTimeout(timer);
  }, [highlightedEntryId]);

  const copySelectedText = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      // 剪贴板不可用时保持菜单，用户可手动选择复制。
    }
    setSelectionMenu(null);
    window.getSelection()?.removeAllRanges();
  };

  const quoteSelectedText = (reference: ComposerReference) => {
    onQuoteReference?.(reference);
    setSelectionMenu(null);
    window.getSelection()?.removeAllRanges();
  };

  const handleSelectionEnd = () => {
    const canQuote = Boolean(onQuoteReference);
    const selection = window.getSelection();
    if (!selection || selection.isCollapsed || selection.rangeCount === 0) {
      setSelectionMenu(null);
      return;
    }
    const range = selection.getRangeAt(0);
    const selectedText = selection.toString();
    if (!selectedText.trim()) {
      setSelectionMenu(null);
      return;
    }
    const startArticle = closestElement(range.startContainer)?.closest(
      "article[data-message-id]",
    );
    const endArticle = closestElement(range.endContainer)?.closest(
      "article[data-message-id]",
    );
    const rect = range.getBoundingClientRect();
    const x = Math.min(Math.max(rect.left + rect.width / 2, 96), window.innerWidth - 96);
    // Keep the menu next to the selection without leaving the viewport: above it by
    // default, below it near the top edge.
    const placement: SelectionMenuState["placement"] = rect.top < 56 ? "below" : "above";
    const y =
      placement === "above"
        ? Math.max(rect.top - 8, 8)
        : Math.min(rect.bottom + 8, window.innerHeight - 8);

    if (!canQuote) {
      setSelectionMenu({
        x,
        y,
        placement,
        selectedText,
        reference: null,
        hint: "当前场景仅支持复制",
      });
      return;
    }

    if (!startArticle || !endArticle || startArticle !== endArticle) {
      setSelectionMenu({
        x,
        y,
        placement,
        selectedText,
        reference: null,
        hint: "跨消息选区仅支持复制",
      });
      return;
    }

    const messageId = startArticle.getAttribute("data-message-id");
    const message = messages.find((item) => item.id === messageId);
    const container =
      startArticle.querySelector<HTMLElement>("[data-message-content]");
    if (!message || !container) {
      setSelectionMenu({
        x,
        y,
        placement,
        selectedText,
        reference: null,
        hint: "该选区仅支持复制",
      });
      return;
    }
    const containsSelection =
      container.contains(range.startContainer) &&
      container.contains(range.endContainer);
    if (!containsSelection) {
      setSelectionMenu({
        x,
        y,
        placement,
        selectedText,
        reference: null,
        hint: "跨区域选区仅支持复制",
      });
      return;
    }

    const isStreaming =
      loading && message.role === "assistant" && message.id === latestMessageId;
    if (!message.entryId || !message.sourceVersion || isStreaming) {
      setSelectionMenu({
        x,
        y,
        placement,
        selectedText,
        reference: null,
        hint: isStreaming ? "生成中仅支持复制" : "该消息尚未持久化，仅支持复制",
      });
      return;
    }

    // DOM Selection(UTF-16) → 原文码点区间：按渲染文本中已出现的次数定位原文切片。
    const containerText = container.textContent ?? "";
    const prefixRange = document.createRange();
    prefixRange.setStart(container, 0);
    prefixRange.setEnd(range.startContainer, range.startOffset);
    const utf16Start = prefixRange.toString().length;
    const occurrence = countOccurrences(
      containerText.slice(0, utf16Start),
      selectedText,
    );
    const reference = quoteReferenceFromSelection({
      messageId: message.entryId,
      revisionId: message.sourceVersion,
      content: message.content,
      selectedText,
      occurrence,
      renderedText: containerText,
      renderedStart: utf16Start,
    });
    if (reference) {
      reference.sourceLabel = quoteSourceLabel(
        message.role === "user" ? "user" : "assistant",
      );
    }
    setSelectionMenu({
      x,
      y,
      placement,
      selectedText,
      reference,
      hint: reference ? undefined : "该选区无法确定映射到原文，仅支持复制",
    });
  };

  const handleViewSource = useCallback((reference: ReferenceView) => {
    if (!reference.available) return;
    const target = reference.target;
    if (reference.type === "media" && target) {
      if ("kind" in target && target.kind === "local") {
        openMediaDetail(target.media_id);
        return;
      }
      setSourceHint("外部媒体暂无本地详情页");
      return;
    }
    if (reference.type === "quote" && target && "message_id" in target) {
      const sourceArticle = Array.from(
        document.querySelectorAll<HTMLElement>("article[data-entry-id]"),
      ).find((item) => item.getAttribute("data-entry-id") === target.message_id);
      if (!sourceArticle) {
        setSourceHint("来源消息不在当前加载范围内");
        return;
      }
      sourceArticle.scrollIntoView({ block: "center", behavior: "smooth" });
      setHighlightedEntryId(target.message_id);
      return;
    }
    setSourceHint("该引用暂无可用来源页");
  }, []);

  const toggleReference = useCallback(
    (messageId: string, referenceId: string) => {
      setExpandedReference((current) =>
        current?.messageId === messageId &&
        current.referenceId === referenceId
          ? null
          : { messageId, referenceId },
      );
    },
    [],
  );

  const collapseReference = useCallback(() => setExpandedReference(null), []);

  if (messages.length === 0) {
    return (
      <ChatWelcomeStage
        onComposeGenuiDraft={onComposeGenuiDraft}
        onPrefillDraft={onPrefillDraft}
      />
    );
  }

  return (
    <div
      className="chat-surface flex w-full flex-col gap-6"
      onMouseUp={handleSelectionEnd}
      onKeyUp={(event) => {
        if (event.key === "Shift" || event.shiftKey) handleSelectionEnd();
      }}
    >
      {messages.map((message) => {
        const isAssistant = message.role === "assistant";
        const isStreaming =
          loading && isAssistant && message.id === latestMessageId;
        const messageRun =
          isAssistant && activeRun?.runId === message.runId
            ? activeRun
            : undefined;
        // Retry belongs to the newest turn only; older failures are history.
        const retryForMessage =
          retryActive &&
          message.id === lastAssistantId &&
          message.runId === activeRun?.runId
            ? onRetry
            : undefined;
        return (
          <MessageRow
            key={message.id}
            message={message}
            run={messageRun}
            isStreaming={isStreaming}
            onRetry={retryForMessage}
            retryPending={retryPending}
            onReconcile={
              messageRun?.waitingReconciliation ? onReconcile : undefined
            }
            genuiAvailable={genuiAvailable}
            readOnly={readOnly}
            onNavigate={onNavigate}
            reconcilePending={reconcilePending}
            reconcileBlockedReason={reconcileBlockedReason}
            sessionId={inspectorEnabled ? sessionId : null}
            roleByEntryId={roleByEntryId}
            expandedReferenceId={
              expandedReference?.messageId === message.id
                ? expandedReference.referenceId
                : null
            }
            highlighted={
              Boolean(message.entryId) &&
              highlightedEntryId === message.entryId
            }
            onToggleReference={toggleReference}
            onViewSource={handleViewSource}
            onCollapseReference={collapseReference}
          />
        );
      })}

      {sourceHint && (
        <div role="status" className="text-xs text-[var(--chat-text-tertiary)]">
          {sourceHint}
        </div>
      )}

      {selectionMenu &&
        typeof document !== "undefined" &&
        createPortal(
          <div
            data-selection-menu
            role="menu"
            aria-label="选中文字操作"
            className="chat-surface fixed z-[1000] flex items-center gap-1 rounded-lg border border-[var(--chat-border)] px-1 py-1 shadow-lg"
            style={{
              left: selectionMenu.x,
              top: selectionMenu.y,
              transform:
                selectionMenu.placement === "above"
                  ? "translate(-50%, -100%)"
                  : "translate(-50%, 0)",
              background: "var(--ant-color-bg-container, #ffffff)",
            }}
          >
            {selectionMenu.reference && (
              <button
                type="button"
                role="menuitem"
                className="inline-flex items-center gap-1 rounded px-2 py-1 text-xs text-[var(--chat-text)] hover:bg-[var(--chat-hover)]"
                onClick={() =>
                  quoteSelectedText(selectionMenu.reference as ComposerReference)
                }
              >
                <ExternalLink size={13} aria-hidden="true" />
                引用
              </button>
            )}
            <button
              type="button"
              role="menuitem"
              className="inline-flex items-center gap-1 rounded px-2 py-1 text-xs text-[var(--chat-text)] hover:bg-[var(--chat-hover)]"
              onClick={() => void copySelectedText(selectionMenu.selectedText)}
            >
              <Copy size={13} aria-hidden="true" />
              复制
            </button>
            {selectionMenu.hint && (
              <span className="px-1 text-xs text-[var(--chat-text-tertiary)]">
                {selectionMenu.hint}
              </span>
            )}
          </div>,
          document.body,
        )}
    </div>
  );
}
