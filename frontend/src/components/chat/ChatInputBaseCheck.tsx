"use client";

import {
  useEffect,
  useRef,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from "react";
import {
  ArrowUp,
  Calendar,
  MoreHorizontal,
  Paperclip,
  Plus,
  Search,
  Square,
  X,
} from "lucide-react";
import { Button, Input, Popover } from "antd";
import type { PermissionMode } from "@/services/agent/client";
import type { RunUsageSummary as RunUsageSummaryData } from "@/lib/agentRunUsage";
import { ModelSelector } from "./ModelSelector";
import { PermissionSelector } from "./PermissionSelector";
import { ReasoningSelector } from "./ReasoningSelector";
import { RoleSelector } from "./RoleSelector";
import SearchTrigger, { type SearchResultItem } from "./SearchBar";
import ConnectionStatus from "./ConnectionStatus";
import ReferenceChipList, { referenceDetailDomId } from "./ReferenceChipList";
import ReferenceDetail from "./ReferenceDetail";
import { UsageIndicator, type ChatUsage } from "./UsageIndicator";
import { RunUsageStatus } from "./RunUsageStatus";
import {
  EMPTY_CHAT_DRAFT,
  readChatDraft,
  rememberChatDraft,
} from "./sessionResume";
import {
  MEDIA_REFERENCE_EVENT,
  consumeMediaChatPrompt,
  consumeQueuedMediaChatReference,
  readMediaChatReferenceEvent,
} from "@/features/MediaAssist/chatReference";
import {
  COMPOSER_REFERENCE_EVENT,
  consumeQueuedComposerReferences,
  readComposerReferenceEvent,
} from "./composerReferenceQueue";
import {
  MAX_REFERENCES,
  clampAnnotation,
  composerReferenceView,
  mediaReferenceFromChatReference,
  mediaReferenceFromSearchItem,
  normalizeAnnotation,
  referenceTargetKey,
  type ComposerReference,
} from "./references";
import styles from "./Composer.module.css";

const subscribeHydration = () => () => {};
const clientReady = () => true;
const serverReady = () => false;
const getViewportHeight = () =>
  window.visualViewport?.height ?? window.innerHeight;
const getServerHeight = () => 900;
const subscribeViewportHeight = (onChange: () => void) => {
  window.addEventListener("resize", onChange);
  window.visualViewport?.addEventListener("resize", onChange);
  return () => {
    window.removeEventListener("resize", onChange);
    window.visualViewport?.removeEventListener("resize", onChange);
  };
};

/** 发送确定失败后由聊天页交还的输入快照；仅在 Composer 仍为空时恢复。 */
export interface ChatDraftRestore {
  token: string;
  text: string;
  references: ComposerReference[];
}

interface ChatInputProps {
  usage?: ChatUsage;
  onSend: (text: string, references: ComposerReference[]) => void;
  onStop: () => void;
  loading: boolean;
  ready?: boolean;
  cancelling?: boolean;
  selectedModel: string;
  selectedProvider: string;
  onModelChange: (modelId: string, provider: string) => void;
  onOpenSettings: () => void;
  selectedRole: string;
  onRoleChange: (roleId: string) => void;
  connectionStatus?: "connected" | "connecting" | "disconnected";
  editText?: string | null;
  onEditCancel?: () => void;
  agentMode?: boolean;
  /** 权限模式：下一次发送时生效；Run 进行中也允许修改，只影响下一轮。 */
  permissionMode?: PermissionMode;
  onPermissionModeChange?: (mode: PermissionMode) => void;
  topSlot?: ReactNode;
  /** Agent 当前 Run 的公开模型用量摘要（状态栏，位于模型选择器与发送按钮之间）。 */
  runUsage?: RunUsageSummaryData | null;
  runUsageRunning?: boolean;
  runUsageTerminal?: boolean;
  /** Status-aware placeholder; falls back to the loading/idle defaults. */
  placeholder?: string;
  sendPaused?: boolean;
  /** 草稿作用域（当前身份 + Session）；提供时草稿可在页面往返中恢复。 */
  draftScope?: string;
  /** 发送确定失败时的输入快照（不覆盖用户较新的编辑）。 */
  restoreDraft?: ChatDraftRestore | null;
}

const TOP_SLOT_ANIMATION_MS = 220;
const TOP_SLOT_UNMOUNT_DELAY_MS = TOP_SLOT_ANIMATION_MS + 40;

/**
 * The composer's top slot swaps one panel for another (approval card -> read-only
 * summary) or removes it entirely. Rendering it conditionally made the composer
 * height jump in a single frame, so the wrapper keeps the last content mounted
 * while its measured height animates to the next value.
 */
function ComposerTopSlot({ slot }: { slot: ReactNode }) {
  const [rendered, setRendered] = useState<ReactNode>(slot ?? null);
  const [height, setHeight] = useState(0);
  const contentRef = useRef<HTMLDivElement | null>(null);
  const open = slot != null;
  const hasContent = rendered != null;

  useEffect(() => {
    // Mirror the latest slot into state so the last panel stays mounted while
    // the wrapper animates closed.
    // eslint-disable-next-line react-hooks/set-state-in-effect -- exit animation needs the previous prop after it turns null
    if (slot != null) setRendered(slot);
  }, [slot]);

  useEffect(() => {
    const element = contentRef.current;
    if (!element) return;
    const measure = () => {
      setHeight(element.getBoundingClientRect().height);
    };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [hasContent]);

  useEffect(() => {
    if (open || rendered == null) return;
    const timer = window.setTimeout(() => {
      setRendered(null);
    }, TOP_SLOT_UNMOUNT_DELAY_MS);
    return () => window.clearTimeout(timer);
  }, [open, rendered]);

  return (
    <div
      className={styles.topSlot}
      data-open={open ? "true" : "false"}
      style={{ height: open ? height : 0 }}
      aria-hidden={open ? undefined : true}
      inert={open ? undefined : true}
    >
      {hasContent ? (
        <div ref={contentRef} className={styles.topSlotContent}>
          {slot ?? rendered}
        </div>
      ) : null}
    </div>
  );
}

export const ChatInput = ({
  onSend,
  onStop,
  loading,
  ready = true,
  cancelling = false,
  selectedModel,
  onModelChange,
  onOpenSettings,
  selectedRole,
  onRoleChange,
  connectionStatus,
  editText,
  onEditCancel,
  usage,
  agentMode = false,
  permissionMode = "manual",
  onPermissionModeChange,
  topSlot,
  runUsage,
  runUsageRunning = false,
  runUsageTerminal = false,
  placeholder,
  sendPaused = false,
  draftScope,
  restoreDraft,
}: ChatInputProps) => {
  const hydrated = useSyncExternalStore(
    subscribeHydration,
    clientReady,
    serverReady,
  );
  const viewportHeight = useSyncExternalStore(
    subscribeViewportHeight,
    getViewportHeight,
    getServerHeight,
  );
  // Keep configuration and actions reachable when the visual viewport shrinks.
  const maxInputRows = Math.max(
    1,
    Math.min(6, Math.floor((viewportHeight - 240) / 24)),
  );
  const composing = useRef(false);
  const [moreOpen, setMoreOpen] = useState(false);
  const [addOpen, setAddOpen] = useState(false);
  const [searchOpen, setSearchOpen] = useState(false);
  // 恢复进入设置页前未发送的草稿；编辑已有消息时不覆盖草稿。
  const [initialDraft] = useState(() =>
    editText != null || !draftScope
      ? EMPTY_CHAT_DRAFT
      : readChatDraft(draftScope),
  );
  const [text, setText] = useState(editText ?? initialDraft.text);
  const [references, setReferences] = useState<ComposerReference[]>(
    editText == null ? initialDraft.references : [],
  );
  const [expandedReferenceId, setExpandedReferenceId] = useState<string | null>(
    null,
  );
  // 通过“引用”动作新加入的引用自动展开；只有这类展开会聚焦评论框。
  const [autoFocusAnnotationId, setAutoFocusAnnotationId] = useState<
    string | null
  >(null);

  // 按身份 + Session 作用域持久化 {text, references}；编辑消息时不改写草稿。
  useEffect(() => {
    if (editText != null || !draftScope) return;
    rememberChatDraft(draftScope, { text, references });
  }, [draftScope, editText, text, references]);

  // 发送确定失败后恢复快照，但不覆盖用户已经输入的新内容。
  const restoreToken = restoreDraft?.token;
  useEffect(() => {
    if (!restoreDraft) return;
    setText((current) => (current.length === 0 ? restoreDraft.text : current));
    setReferences((current) =>
      current.length === 0 ? restoreDraft.references : current,
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [restoreToken]);

  const appendReferences = (items: ComposerReference[]) => {
    if (items.length === 0) return;
    setReferences((current) => [...current, ...items].slice(0, MAX_REFERENCES));
  };

  // 引用刚加入时直接展开详情，用户可立刻写评论并按 Enter 完成。
  const revealReference = (reference: ComposerReference) => {
    setExpandedReferenceId(reference.id);
    setAutoFocusAnnotationId(reference.id);
  };

  // 从作品卡片/详情弹窗带入的作品引用；以及选区引用（quote）桥。
  useEffect(() => {
    const applyPrompt = (prompt: string) => setText(prompt);
    const consumeComposerQueue = () => {
      const queued = consumeQueuedComposerReferences();
      appendReferences(queued);
      const latest = queued[queued.length - 1];
      if (latest) revealReference(latest);
    };
    consumeComposerQueue();
    const queued = consumeQueuedMediaChatReference();
    if (queued) appendReferences([mediaReferenceFromChatReference(queued)]);
    const queuedPrompt = consumeMediaChatPrompt();
    if (queuedPrompt) applyPrompt(queuedPrompt);
    const handleMedia = (event: Event) => {
      consumeQueuedMediaChatReference();
      const reference = readMediaChatReferenceEvent(event);
      if (reference)
        appendReferences([mediaReferenceFromChatReference(reference)]);
      const prompt = consumeMediaChatPrompt();
      if (prompt) applyPrompt(prompt);
    };
    const handleComposerReference = (event: Event) => {
      consumeQueuedComposerReferences();
      const reference = readComposerReferenceEvent(event);
      if (reference) {
        appendReferences([reference]);
        revealReference(reference);
      }
    };
    window.addEventListener(MEDIA_REFERENCE_EVENT, handleMedia);
    window.addEventListener(COMPOSER_REFERENCE_EVENT, handleComposerReference);
    return () => {
      window.removeEventListener(MEDIA_REFERENCE_EVENT, handleMedia);
      window.removeEventListener(
        COMPOSER_REFERENCE_EVENT,
        handleComposerReference,
      );
    };
  }, [draftScope]);

  const handleSearchSelect = (item: SearchResultItem) => {
    // 搜索入口重复选择同一媒体时不重复加卡；桥接入口仍支持同对象多实例。
    const next = mediaReferenceFromSearchItem(item);
    const nextKey = referenceTargetKey(next);
    setReferences((current) =>
      current.some((reference) => referenceTargetKey(reference) === nextKey)
        ? current
        : [...current, next].slice(0, MAX_REFERENCES),
    );
  };

  const updateAnnotation = (id: string, value: string) => {
    const annotation = normalizeAnnotation(clampAnnotation(value));
    setReferences((items) =>
      items.map((item) => {
        if (item.id !== id) return item;
        if (!annotation) {
          const rest = { ...item };
          delete rest.annotation;
          return rest;
        }
        return { ...item, annotation };
      }),
    );
  };

  const removeReference = (id: string) => {
    setReferences((items) => items.filter((item) => item.id !== id));
    setExpandedReferenceId((current) => (current === id ? null : current));
    setAutoFocusAnnotationId((current) => (current === id ? null : current));
  };

  const handleSend = () => {
    if (!ready || loading || cancelling || sendPaused) return;
    if (!text.trim() && references.length === 0) return;
    // 不可变快照：发送后清空 Composer 不会改变在途请求的输入。
    const snapshot = JSON.parse(
      JSON.stringify(references),
    ) as ComposerReference[];
    onSend(text, snapshot);
    setText("");
    setReferences([]);
    setExpandedReferenceId(null);
    setAutoFocusAnnotationId(null);
    if (draftScope) rememberChatDraft(draftScope, EMPTY_CHAT_DRAFT);
  };

  const expandedReference = references.find(
    (item) => item.id === expandedReferenceId,
  );

  const addMenu = (
    <div className={styles.addMenu} role="menu" aria-label="添加内容或工具">
      <button
        type="button"
        role="menuitem"
        disabled
        className={styles.addMenuItem}
        title="上传文件（即将支持）"
      >
        <Paperclip size={16} aria-hidden="true" />
        <span className={styles.addMenuLabel}>上传文件</span>
        <span className={styles.addMenuHint}>即将支持</span>
      </button>
      <button
        type="button"
        role="menuitem"
        className={styles.addMenuItem}
        onClick={() => {
          setAddOpen(false);
          setSearchOpen(true);
        }}
      >
        <Search size={16} aria-hidden="true" />
        <span className={styles.addMenuLabel}>搜索动画</span>
        <span className={styles.addMenuHint}>媒体库</span>
      </button>
      <button
        type="button"
        role="menuitem"
        disabled
        className={styles.addMenuItem}
        title="日程工具（即将支持）"
      >
        <Calendar size={16} aria-hidden="true" />
        <span className={styles.addMenuLabel}>日程工具</span>
        <span className={styles.addMenuHint}>即将支持</span>
      </button>
      <button
        type="button"
        role="menuitem"
        disabled
        className={styles.addMenuItem}
        title="更多工具（即将支持）"
      >
        <MoreHorizontal size={16} aria-hidden="true" />
        <span className={styles.addMenuLabel}>更多工具</span>
        <span className={styles.addMenuHint}>即将支持</span>
      </button>
    </div>
  );

  return (
    <div data-testid="chat-composer" className={styles.composer}>
      <ComposerTopSlot slot={topSlot} />
      {editText && (
        <div className={styles.notice}>
          <span>正在编辑消息</span>
          <Button
            type="text"
            aria-label="取消编辑"
            title="取消编辑"
            icon={<X size={16} />}
            onClick={onEditCancel}
          />
        </div>
      )}
      {/* 生成/停止状态不再额外占用一行：占位文案与执行按钮共同表达运行状态，
          输入框高度在等待输入与生成中保持一致，避免布局跳动。 */}
      <div data-testid="composer-card" className={styles.card}>
        {!agentMode && (
          <div data-testid="composer-config" className={styles.config}>
            <div className={styles.modelSlot}>
              <ModelSelector
                value={selectedModel}
                onChange={onModelChange}
                onOpenSettings={onOpenSettings}
              />
            </div>
            <div className={styles.roleSlot}>
              <RoleSelector
                compact
                value={selectedRole}
                onChange={onRoleChange}
              />
            </div>
          </div>
        )}
        <div className={styles.scrollRegion}>
          {expandedReference && (
            <ReferenceDetail
              key={expandedReference.id}
              id={referenceDetailDomId("composer", expandedReference.id)}
              reference={composerReferenceView(expandedReference)}
              mode="edit"
              autoFocusAnnotation={
                autoFocusAnnotationId === expandedReference.id
              }
              onAnnotationChange={(value) =>
                updateAnnotation(expandedReference.id, value)
              }
              onCollapse={() => setExpandedReferenceId(null)}
            />
          )}
          <ReferenceChipList
            references={references.map(composerReferenceView)}
            expandedId={expandedReferenceId}
            detailIdPrefix="composer"
            onToggle={(id) => {
              setExpandedReferenceId((current) => (current === id ? null : id));
              // 手动点开 chip 时不抢评论框焦点。
              setAutoFocusAnnotationId(null);
            }}
            onRemove={removeReference}
          />
          <div data-testid="composer-input" className={styles.inputRegion}>
            <Input.TextArea
              aria-label="消息内容"
              disabled={!hydrated}
              value={text}
              onChange={(event) => setText(event.target.value)}
              placeholder={
                cancelling
                  ? "正在停止生成..."
                  : (placeholder ??
                    (loading ? "正在生成回复..." : "输入消息..."))
              }
              autoSize={{
                minRows: 1,
                maxRows: maxInputRows,
              }}
              style={{ fontSize: 16, lineHeight: "24px" }}
              variant="borderless"
              className={styles.textarea}
              onCompositionStart={() => {
                composing.current = true;
              }}
              onCompositionEnd={() => {
                composing.current = false;
              }}
              onPressEnter={(event) => {
                if (
                  composing.current ||
                  event.nativeEvent.isComposing ||
                  event.keyCode === 229
                )
                  return;
                const phoneKeyboard = /mobi|android|iphone/i.test(
                  navigator.userAgent,
                );
                if (
                  (!phoneKeyboard && !event.shiftKey) ||
                  (phoneKeyboard && event.shiftKey)
                ) {
                  event.preventDefault();
                  handleSend();
                }
              }}
            />
          </div>
        </div>
        <div data-testid="composer-actions" className={styles.toolbarRow}>
          <div className={styles.tools} role="group" aria-label="聊天工具">
            {agentMode && (
              <span className={styles.secondaryTool}>
                <Popover
                  trigger="click"
                  placement="topLeft"
                  arrow={false}
                  autoAdjustOverflow
                  open={addOpen}
                  onOpenChange={setAddOpen}
                  content={addMenu}
                >
                  <button
                    type="button"
                    className={`${styles.iconButton} ${
                      addOpen ? styles.iconButtonActive : ""
                    }`}
                    aria-label="添加内容或工具"
                    aria-haspopup="menu"
                    aria-expanded={addOpen}
                    title="添加内容或工具"
                  >
                    <Plus size={18} strokeWidth={2} aria-hidden="true" />
                  </button>
                </Popover>
              </span>
            )}
            <SearchTrigger
              open={searchOpen}
              onOpenChange={setSearchOpen}
              onSelect={handleSearchSelect}
            />
            {!agentMode && <UsageIndicator usage={usage} compact />}
            {!agentMode && connectionStatus && (
              <>
                <div className={styles.directConnection}>
                  <ConnectionStatus status={connectionStatus} />
                </div>
                <Popover
                  trigger="click"
                  placement="top"
                  autoAdjustOverflow
                  open={moreOpen}
                  onOpenChange={setMoreOpen}
                  content={
                    <div className={styles.moreTools}>
                      <span>连接状态</span>
                      <ConnectionStatus status={connectionStatus} />
                    </div>
                  }
                >
                  <Button
                    type="text"
                    className={styles.more}
                    aria-label="更多聊天工具"
                    aria-expanded={moreOpen}
                    title="更多聊天工具"
                    icon={<MoreHorizontal size={16} strokeWidth={2} />}
                  />
                </Popover>
              </>
            )}
          </div>
          <div className={styles.controls}>
            {agentMode && (
              <>
                <PermissionSelector
                  value={permissionMode}
                  onChange={onPermissionModeChange ?? (() => {})}
                />
                <ModelSelector
                  value={selectedModel}
                  onChange={onModelChange}
                  onOpenSettings={onOpenSettings}
                />
                <span className={styles.secondaryTool}>
                  <ReasoningSelector />
                </span>
              </>
            )}
            <Button
              type="primary"
              className={styles.send}
              disabled={
                cancelling
                  ? true
                  : loading
                    ? false
                    : !hydrated || !ready || sendPaused
              }
              aria-label={loading || cancelling ? "Stop" : "Send"}
              title={
                cancelling
                  ? "正在停止生成…"
                  : loading
                    ? "停止生成"
                    : "发送消息（Enter；手机 Shift+Enter）"
              }
              onClick={loading || cancelling ? onStop : handleSend}
              icon={
                loading || cancelling ? (
                  <Square size={14} strokeWidth={0} fill="currentColor" />
                ) : (
                  <ArrowUp size={18} strokeWidth={2} />
                )
              }
            />
          </div>
        </div>
      </div>
      {/* 用量摘要固定在对话框下方，作为独立一行，不占用工具栏宽度。 */}
      {agentMode ? (
        <RunUsageStatus
          summary={runUsage ?? null}
          running={runUsageRunning}
          terminal={runUsageTerminal}
        />
      ) : null}
    </div>
  );
};
