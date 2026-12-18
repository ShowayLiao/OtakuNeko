/**
 * Read-only debug panel: makes the local simulation auditable — which scripted
 * events were applied or deduplicated, what the user did, which snapshots were
 * committed and what is currently stored in sessionStorage.
 */

import type {
  CommittedDraft,
  InteractionLogEntry,
  InteractionKind,
} from "../state/reducer";

export interface StreamLogEntry {
  seq: number;
  eventId: string;
  kind: "text" | "block" | "block-ready" | "ignored";
  label: string;
  duplicate: boolean;
}

const KIND_LABEL: Record<InteractionKind, string> = {
  "block-engage": "选择",
  "draft-stage": "汇入草稿",
  "draft-remove": "移除草稿项",
  "draft-note": "备注",
  "draft-commit": "确认发送",
  "draft-clear": "清空草稿",
  "zoom-open": "放大",
  "zoom-close": "收起",
  reset: "重置",
};

export interface StreamDebugPanelProps {
  log: StreamLogEntry[];
  cursor: number;
  total: number;
  interactions: InteractionLogEntry[];
  committed: Array<CommittedDraft & { key: string }>;
  selections: Array<{ messageId: string; blocks: number }>;
  sessionId: string;
  scenarioTitle: string;
  streamErrors: string[];
  storageKeys: string[];
}

export function StreamDebugPanel({
  log,
  cursor,
  total,
  interactions,
  committed,
  selections,
  sessionId,
  scenarioTitle,
  streamErrors,
  storageKeys,
}: StreamDebugPanelProps) {
  const recentLog = log.slice(-10).reverse();
  return (
    <aside className="lab-debug" aria-label="本地模拟审计面板">
      <h2 className="lab-debug__title">本地模拟审计</h2>
      <p className="lab-debug__meta">
        会话 {sessionId} · 场景「{scenarioTitle}」· 事件 {cursor}/{total}
      </p>

      {streamErrors.length > 0 ? (
        <div className="lab-debug__section" role="alert">
          <h3 className="lab-debug__section-title">脚本错误</h3>
          <ul className="lab-debug__list">
            {streamErrors.map((error) => (
              <li key={error} className="lab-debug__list-item">
                {error}
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      <section className="lab-debug__section">
        <h3 className="lab-debug__section-title">事件流模拟</h3>
        <ul className="lab-debug__list" data-testid="stream-log">
          {recentLog.length === 0 ? (
            <li className="lab-debug__list-item lab-debug__empty">尚未投递事件</li>
          ) : (
            recentLog.map((entry) => (
              <li key={entry.seq} className="lab-debug__list-item" data-duplicate={entry.duplicate}>
                <span className="lab-debug__event-type">{entry.kind}</span>
                <span className="lab-debug__event-label">{entry.label}</span>
                {entry.duplicate ? (
                  <span className="lab-debug__tag">重复事件，已去重</span>
                ) : null}
              </li>
            ))
          )}
        </ul>
      </section>

      <section className="lab-debug__section">
        <h3 className="lab-debug__section-title">交互记录（{interactions.length}）</h3>
        <ul className="lab-debug__list" data-testid="interaction-log">
          {interactions.length === 0 ? (
            <li className="lab-debug__list-item lab-debug__empty">还没有交互</li>
          ) : (
            interactions
              .slice(-8)
              .reverse()
              .map((entry) => (
                <li key={entry.id} className="lab-debug__list-item">
                  <span className="lab-debug__event-type">{KIND_LABEL[entry.kind]}</span>
                  <span className="lab-debug__event-label">{entry.detail}</span>
                </li>
              ))
          )}
        </ul>
      </section>

      <section className="lab-debug__section">
        <h3 className="lab-debug__section-title">已提交快照（{committed.length}）</h3>
        <ul className="lab-debug__list" data-testid="committed-snapshots">
          {committed.length === 0 ? (
            <li className="lab-debug__list-item lab-debug__empty">尚未提交任何本地消息</li>
          ) : (
            committed.map((snapshot) => (
              <li key={snapshot.key} className="lab-debug__list-item">
                <span className="lab-debug__event-type">快照 {snapshot.committedAt}</span>
                <span className="lab-debug__event-label">
                  {snapshot.items.map((item) => item.label).join(" / ")}
                </span>
              </li>
            ))
          )}
        </ul>
      </section>

      <section className="lab-debug__section">
        <h3 className="lab-debug__section-title">sessionStorage</h3>
        <p className="lab-debug__hint">
          命名空间 <code>nkn:lab-genui:v1:</code>；自由备注文本从不写入。
        </p>
        <ul className="lab-debug__list" data-testid="storage-keys">
          {storageKeys.length === 0 ? (
            <li className="lab-debug__list-item lab-debug__empty">本会话尚未写入</li>
          ) : (
            storageKeys.map((key) => (
              <li key={key} className="lab-debug__list-item">
                <span className="lab-debug__event-label">{key}</span>
              </li>
            ))
          )}
        </ul>
        <p className="lab-debug__hint">已声明选择：{selections.length} 条消息</p>
      </section>
    </aside>
  );
}
