"use client";

/**
 * L2 declarative-UI lab root.
 *
 * Everything here is local: a scripted event queue replaces the model stream,
 * the composer is a mock that never sends anything, and all persistence is a
 * namespaced sessionStorage sandbox. See README.md for the contract differences
 * that remain open for the real F6 work.
 */

import { App as AntApp, ConfigProvider, Modal } from "antd";
import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from "react";
import {
  DEFAULT_SESSION_ID,
  MOCK_SESSIONS,
  SCENARIOS,
  getScenario,
  getSession,
  type ScenarioId,
} from "../fixtures/scenarios";
import { MarkdownText } from "../render/markdown";
import type { ActionName, Theme, ViewportMode } from "../spec/schema";
import { createScreen, labScreenReducer } from "../state/screen";
import {
  findBlock,
  streamEventKey,
  type LabAssistantMessage,
  type LabUserMessage,
} from "../state/reducer";
import {
  STORAGE_NAMESPACE,
  THEME_KEY,
  clearAll,
  clearSession,
  extractSelections,
  listStorageKeys,
  readSession,
  readTheme,
  writeSession,
  writeTheme,
} from "../storage/persistence";
import { validateStreamScript, type StreamMessage } from "../stream/events";
import { applyThemeToDocument, buildThemeConfig } from "../theme/theme";
import { ComposerPanel } from "./ComposerPanel";
import { GenuiBlockCard } from "./GenuiBlockCard";
import { StreamDebugPanel, type StreamLogEntry } from "./StreamDebugPanel";

export interface LabAppProps {
  initialSessionId?: string;
  initialTheme?: Theme;
  /** Tests drive the deterministic stream by clicking 「单步」. */
  autoPlay?: boolean;
  tickMs?: number;
}

const labelFor = (message: StreamMessage): string => {
  switch (message.kind) {
    case "text": {
      const preview = message.text.replace(/\s+/g, " ").slice(0, 26);
      return `文本 +${message.text.length} 字：${preview}${message.text.length > 26 ? "…" : ""}`;
    }
    case "block":
      return `组件块 ${message.blockId}（校验 + 骨架占位）`;
    case "block-ready":
      return `块完成 ${message.blockId}（转为可交互）`;
    case "ignored":
      return message.label;
    default:
      return "未知事件";
  }
};

const ToggleGroup = ({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: string;
  options: ReadonlyArray<{ value: string; label: string }>;
  onChange: (value: string) => void;
}) => (
  <div className="lab-toolbar__group">
    <span className="lab-toolbar__label">{label}</span>
    <div className="lab-toolbar__segments" role="group" aria-label={label}>
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          className="lab-toggle"
          aria-pressed={value === option.value}
          onClick={() => onChange(option.value)}
        >
          {option.label}
        </button>
      ))}
    </div>
  </div>
);

function UserMessageView({ message }: { message: LabUserMessage }) {
  return (
    <article className="lab-message lab-message--user" data-role="user" aria-label="本地模拟用户消息">
      <span className="lab-message__role">你（本地模拟）</span>
      <div className="lab-message__body">
        <div className="lab-committed-chips">
          {message.chips.map((chip) => (
            <span className="lab-chip" data-kind={chip.kind} key={`${chip.controlId}-${chip.value}`}>
              <span className="lab-chip__kind">{chip.kind === "date" ? "日期" : "选项"}</span>
              <span className="lab-chip__text">{chip.label}</span>
            </span>
          ))}
        </div>
        {message.text ? (
          <p className="lab-message__text">{message.text}</p>
        ) : (
          <p className="lab-message__text lab-text--secondary">（未附言，仅提交快照）</p>
        )}
        <span className="lab-chip-source">已提交快照 · {message.committedDraftId}</span>
      </div>
    </article>
  );
}

export function LabApp({
  initialSessionId = DEFAULT_SESSION_ID,
  initialTheme,
  autoPlay = true,
  tickMs,
}: LabAppProps) {
  const [screen, dispatch] = useReducer(
    labScreenReducer,
    undefined,
    (): ReturnType<typeof createScreen> =>
      createScreen({
        sessionId: initialSessionId,
        theme: initialTheme ?? "light",
      }),
  );
  const [scenarioId, setScenarioId] = useState<ScenarioId>("comparison");
  const scenario = useMemo(() => getScenario(scenarioId), [scenarioId]);
  const scriptValidation = useMemo(() => validateStreamScript(scenario.script), [scenario]);
  const events = scriptValidation.messages;
  const [cursor, setCursor] = useState(0);
  const [playing, setPlaying] = useState(autoPlay);
  const [log, setLog] = useState<StreamLogEntry[]>([]);
  const logSeq = useRef(0);
  const appliedRef = useRef<Set<string>>(new Set());
  const transcriptRef = useRef<HTMLDivElement | null>(null);

  // Restore from sessionStorage after mount (avoids SSR/hydration mismatch).
  useEffect(() => {
    const theme = readTheme() ?? initialTheme ?? "light";
    const restored = readSession(initialSessionId, scenarioId);
    if (theme !== screen.theme || restored) {
      dispatch({
        type: "screen/replace",
        screen: createScreen({
          sessionId: initialSessionId,
          theme,
          restoredSelections: restored?.selections,
          restoredCommitted: restored?.committed ?? {},
        }),
      });
    }
    // Intentionally mount-only: later session switches go through handleSessionSwitch.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Theme + persistence boundary. Only declared selections / snapshots / theme
  // are written; free-form notes never leave memory. Selections for blocks the
  // current replay has not reached yet are preserved by persistence.ts instead
  // of being overwritten with an empty map.
  useEffect(() => {
    applyThemeToDocument(screen.theme);
    writeTheme(screen.theme);
    if (screen.chat.messages.length > 0 || Object.keys(screen.chat.committed).length > 0) {
      writeSession(screen.sessionId, screen.chat, screen.theme, scenarioId);
    }
  }, [screen, scenarioId]);

  useEffect(() => {
    const element = transcriptRef.current;
    if (element) element.scrollTop = element.scrollHeight;
  }, [screen.chat.scrollTick]);

  const dispatchOne = useCallback(
    (message: StreamMessage) => {
      // Identity is (answer, event), matching the reducer ledger: two answers
      // may legitimately emit the same eventId and both must render.
      const key = streamEventKey(message);
      const duplicate = appliedRef.current.has(key);
      dispatch({ type: "chat/replay", message });
      if (!duplicate) appliedRef.current.add(key);
      logSeq.current += 1;
      const entry: StreamLogEntry = {
        seq: logSeq.current,
        eventId: message.eventId,
        kind: message.kind,
        label: labelFor(message),
        duplicate,
      };
      setLog((previous) => [...previous, entry].slice(-40));
    },
    [],
  );

  // Auto-play: one event per tick, fully local and deterministic.
  useEffect(() => {
    if (!playing || cursor >= events.length) return;
    const delay = Math.min(tickMs ?? scenario.script.tickMs, 5000);
    const timer = window.setTimeout(() => {
      dispatchOne(events[cursor]);
      setCursor((value) => value + 1);
    }, delay);
    return () => window.clearTimeout(timer);
  }, [playing, cursor, events, scenario, tickMs, dispatchOne]);

  const handleStep = useCallback(() => {
    if (cursor >= events.length) return;
    dispatchOne(events[cursor]);
    setCursor((value) => value + 1);
  }, [cursor, events, dispatchOne]);

  const resetLocalStream = useCallback(() => {
    appliedRef.current = new Set();
    // Reset is the user's explicit "start over": the stored payload for this
    // session must be cleared too, otherwise a reload replays the old state.
    clearSession(screen.sessionId);
    dispatch({ type: "chat/reset" });
    setCursor(0);
    setLog([]);
    logSeq.current = 0;
    setPlaying(false);
  }, [screen.sessionId]);

  const handleScenarioChange = (next: ScenarioId) => {
    if (next === scenarioId) return;
    // Switching fixtures saves the outgoing (session, scenario) pair under its
    // own key, then loads the target pair. This is a view switch, not a
    // storage reset: each fixture keeps its declared selections and committed
    // snapshots, and the old state is never written into the new key.
    writeSession(screen.sessionId, screen.chat, screen.theme, scenarioId);
    const restored = readSession(screen.sessionId, next);
    setScenarioId(next);
    dispatch({
      type: "screen/replace",
      screen: createScreen({
        sessionId: screen.sessionId,
        theme: screen.theme,
        restoredSelections: restored?.selections,
        restoredCommitted: restored?.committed ?? {},
      }),
    });
    appliedRef.current = new Set();
    setCursor(0);
    setLog([]);
    logSeq.current = 0;
    setPlaying(autoPlay);
  };

  const handleSessionSwitch = (nextSessionId: string) => {
    if (nextSessionId === screen.sessionId) return;
    // Persist the outgoing session immediately (state may never re-render while
    // another session is displayed). The restored-selection base survives a
    // switch even when this session has only been partially replayed.
    writeSession(screen.sessionId, screen.chat, screen.theme, scenarioId);
    const restored = readSession(nextSessionId, scenarioId);
    dispatch({
      type: "screen/replace",
      screen: createScreen({
        sessionId: nextSessionId,
        theme: screen.theme,
        restoredSelections: restored?.selections,
        restoredCommitted: restored?.committed ?? {},
      }),
    });
    appliedRef.current = new Set();
    setCursor(0);
    setLog([]);
    logSeq.current = 0;
    setPlaying(autoPlay);
  };

  const handleDuplicateReplay = () => {
    setPlaying(false);
    for (const message of events) dispatchOne(message);
  };

  const handleResetStorage = () => {
    clearAll();
    resetLocalStream();
    dispatch({ type: "theme/set", theme: "light" });
  };

  const handleThemeChange = (theme: Theme) => {
    dispatch({ type: "theme/set", theme });
  };

  const handleViewportChange = (viewport: ViewportMode) => {
    dispatch({ type: "viewport/set", viewport });
  };

  const pendingDraft = screen.chat.pendingDraft;
  const committedEntries = useMemo(
    () =>
      Object.entries(screen.chat.committed).map(([key, snapshot]) => ({ ...snapshot, key })),
    [screen.chat.committed],
  );
  const selections = useMemo(() => extractSelections(screen.chat), [screen.chat]);
  const storageKeys = listStorageKeys();
  const zoomed = screen.zoomedBlock;
  const zoomedBlock = zoomed ? findBlock(screen.chat, zoomed.messageId, zoomed.blockId) : undefined;

  const renderAssistantMessage = (message: LabAssistantMessage) => (
    <article
      className="lab-message lab-message--assistant"
      data-role="assistant"
      aria-label="本地脚本模拟回答"
      key={message.id}
    >
      <span className="lab-message__role">本地脚本 · 模拟回答</span>
      <div className="lab-message__body">
        {message.segments.map((segment, index) =>
          segment.kind === "text" ? (
            <div className="lab-message__text" key={`text-${index}`}>
              <MarkdownText text={segment.text} />
            </div>
          ) : (
            <GenuiBlockCard
              key={`block-${segment.blockId}`}
              messageId={message.id}
              blockId={segment.blockId}
              block={segment.block}
              onValueChange={(controlId, values) =>
                dispatch({
                  type: "block/engage",
                  messageId: message.id,
                  blockId: segment.blockId,
                  controlId,
                  values,
                })
              }
              onAction={(action: ActionName, sources: readonly string[]) =>
                dispatch({
                  type: "draft/stage",
                  request: {
                    messageId: message.id,
                    blockId: segment.blockId,
                    action,
                    sources: [...sources],
                  },
                })
              }
              onZoom={() =>
                dispatch({ type: "zoom/open", messageId: message.id, blockId: segment.blockId })
              }
            />
          ),
        )}
      </div>
    </article>
  );

  const session = getSession(screen.sessionId);

  return (
    <ConfigProvider theme={buildThemeConfig(screen.theme)}>
      <AntApp>
        <div
          className="lab-shell"
          data-theme={screen.theme}
          data-viewport={screen.viewport}
          data-session={screen.sessionId}
          data-testid="lab-shell"
        >
          <header className="lab-header">
            <div className="lab-header__title-row">
              <h1 className="lab-header__title">L2 声明式界面 · 本地实验室</h1>
              <span className="lab-toolbar__label">genui lab · v1</span>
            </div>
            <p className="lab-header__subtitle">
              纯数据驱动的声明式 spec → React 渲染；流式模拟、草稿与持久化全部在本地完成。
            </p>
          </header>

          <div className="lab-demo-banner" role="note" data-testid="local-banner">
            <strong>本地演示，不发送给 Agent</strong>
            <span className="lab-demo-banner__hint">
              没有模型、没有 SSE、没有后端请求；所有数据是本地 mock。
            </span>
          </div>

          <div className="lab-toolbar">
            <ToggleGroup
              label="场景"
              value={scenarioId}
              options={SCENARIOS.map((item) => ({ value: item.id, label: item.title }))}
              onChange={(value) => handleScenarioChange(value as ScenarioId)}
            />
            <ToggleGroup
              label="模拟会话"
              value={screen.sessionId}
              options={MOCK_SESSIONS.map((item) => ({ value: item.id, label: item.title }))}
              onChange={handleSessionSwitch}
            />
            <div className="lab-toolbar__group">
              <span className="lab-toolbar__label">事件流</span>
              <div className="lab-toolbar__segments">
                <button
                  type="button"
                  className="lab-toggle"
                  onClick={() => setPlaying((value) => !value)}
                >
                  {playing ? "暂停" : "播放"}
                </button>
                <button
                  type="button"
                  className="lab-toggle"
                  disabled={playing || cursor >= events.length}
                  onClick={handleStep}
                >
                  单步
                </button>
                <button
                  type="button"
                  className="lab-toggle"
                  disabled={playing || cursor < events.length}
                  onClick={handleDuplicateReplay}
                >
                  重复投递全部事件
                </button>
                <button type="button" className="lab-toggle" onClick={resetLocalStream}>
                  重置本次会话
                </button>
              </div>
              <span className="lab-toolbar__label" data-testid="stream-progress">
                事件 {cursor} / {events.length}
              </span>
              <span className="lab-toolbar__label" data-testid="stream-scenario">
                {scenario.description}
              </span>
            </div>
            <ToggleGroup
              label="主题"
              value={screen.theme}
              options={[
                { value: "light", label: "浅色" },
                { value: "dark", label: "深色" },
              ]}
              onChange={(value) => handleThemeChange(value as Theme)}
            />
            <ToggleGroup
              label="视口"
              value={screen.viewport}
              options={[
                { value: "desktop", label: "桌面宽屏" },
                { value: "narrow", label: "窄屏 390" },
              ]}
              onChange={(value) => handleViewportChange(value as ViewportMode)}
            />
            <div className="lab-toolbar__spacer" />
            <div className="lab-toolbar__group">
              <button type="button" className="lab-toggle" onClick={handleResetStorage}>
                清空本地存储
              </button>
            </div>
          </div>

          <main className="lab-main">
            <section className="lab-chat" aria-label="模拟聊天">
              <header className="lab-chat__header">
                <div>
                  <h2 className="lab-chat__title">{session.title}</h2>
                  <p className="lab-chat__meta">
                    {session.subtitle} · 已声明选择 {Object.keys(selections).length} 条消息 · 已提交快照{" "}
                    {committedEntries.length} 条
                  </p>
                </div>
                <span className="lab-chat__meta">只读历史：已提交消息不可修改</span>
              </header>

              <div className="lab-transcript" data-testid="lab-transcript" ref={transcriptRef}>
                <div className="lab-reading-column">
                  {screen.chat.messages.length === 0 ? (
                    <p className="lab-status-line" data-testid="transcript-empty">
                      尚未开始：点击工具栏「播放」或「单步」投递本地脚本事件。
                    </p>
                  ) : null}
                  {screen.chat.messages.map((message) =>
                    message.role === "user" ? (
                      <UserMessageView key={message.id} message={message} />
                    ) : (
                      renderAssistantMessage(message)
                    ),
                  )}
                </div>
              </div>

              <ComposerPanel
                pendingDraft={pendingDraft}
                onRemoveItem={(index) => dispatch({ type: "draft/removeItem", index })}
                onNoteChange={(note) => dispatch({ type: "draft/setNote", note })}
                onClear={() => dispatch({ type: "draft/clear" })}
                onCommit={() => dispatch({ type: "draft/commit" })}
              />
            </section>

            <StreamDebugPanel
              log={log}
              cursor={cursor}
              total={events.length}
              interactions={screen.chat.interactions}
              committed={committedEntries}
              selections={Object.entries(selections).map(([messageId, blocks]) => ({
                messageId,
                blocks: Object.keys(blocks).length,
              }))}
              sessionId={screen.sessionId}
              scenarioTitle={scenario.title}
              streamErrors={scriptValidation.errors}
              storageKeys={storageKeys}
            />
          </main>

          <Modal
            open={Boolean(zoomed && zoomedBlock && zoomedBlock.status === "ready")}
            title={`放大查看 · ${zoomed?.blockId ?? ""}`}
            footer={null}
            width={720}
            destroyOnHidden
            onCancel={() => dispatch({ type: "zoom/close" })}
          >
            {zoomed && zoomedBlock ? (
              <>
                <p className="lab-zoom__note">
                  当前选择状态与卡片共享：放大、修改、收起后卡片同步更新，不会重置。
                </p>
                <GenuiBlockCard
                  inModal
                  messageId={zoomed.messageId}
                  blockId={zoomed.blockId}
                  block={zoomedBlock}
                  onValueChange={(controlId, values) =>
                    dispatch({
                      type: "block/engage",
                      messageId: zoomed.messageId,
                      blockId: zoomed.blockId,
                      controlId,
                      values,
                    })
                  }
                  onAction={(action: ActionName, sources: readonly string[]) =>
                    dispatch({
                      type: "draft/stage",
                      request: {
                        messageId: zoomed.messageId,
                        blockId: zoomed.blockId,
                        action,
                        sources: [...sources],
                      },
                    })
                  }
                />
              </>
            ) : null}
          </Modal>

          <footer className="lab-status-line" data-testid="storage-footer">
            持久化命名空间 <code>{STORAGE_NAMESPACE}</code> · 会话键{" "}
            <code>nkn:lab-genui:v1:session:&lt;会话&gt;::&lt;场景&gt;</code> · 主题键{" "}
            <code>{THEME_KEY}</code> · 不写入任何自由文本；无场景字段的旧存档拒绝读取
          </footer>
        </div>
      </AntApp>
    </ConfigProvider>
  );
}
