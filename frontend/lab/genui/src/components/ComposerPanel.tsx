/**
 * The simulated composer.
 *
 * A preset action stages the current selections here as structured chips; the
 * user can preview, remove one chip, add free text (in memory only) and only
 * then confirm — confirmation creates one local mock message with an immutable
 * snapshot of the chips.
 */

import { Button } from "antd";
import type { PendingDraft } from "../state/reducer";
import { DRAFT_NOTE_LIMIT } from "../state/reducer";

export interface ComposerPanelProps {
  pendingDraft: PendingDraft | null;
  onRemoveItem: (index: number) => void;
  onNoteChange: (note: string) => void;
  onClear: () => void;
  onCommit: () => void;
}

export function ComposerPanel({
  pendingDraft,
  onRemoveItem,
  onNoteChange,
  onClear,
  onCommit,
}: ComposerPanelProps) {
  const commitDisabled = !pendingDraft || pendingDraft.items.length === 0;
  return (
    <section className="lab-composer" aria-label="模拟输入框（本地草稿）" data-testid="composer">
      <header className="lab-composer__header">
        <span className="lab-composer__title">模拟输入框</span>
        <span className="lab-composer__badge">本地草稿 · 不发送给 Agent</span>
      </header>

      {pendingDraft ? (
        <>
          <div className="lab-composer__chips" data-testid="draft-chips">
            {pendingDraft.items.map((item, index) => (
              <span className="lab-chip" data-kind={item.kind} key={`${item.controlId}-${item.value}`}>
                <span className="lab-chip__kind">{item.kind === "date" ? "日期" : "选项"}</span>
                <span className="lab-chip__text">{item.label}</span>
                <button
                  type="button"
                  className="lab-chip__remove"
                  aria-label={`移除 ${item.label}`}
                  onClick={() => onRemoveItem(index)}
                >
                  ×
                </button>
              </span>
            ))}
          </div>
          <textarea
            className="lab-composer__input"
            aria-label="补充文字（仅保存在内存）"
            placeholder="补充一句话（不会写入 sessionStorage）"
            rows={2}
            maxLength={DRAFT_NOTE_LIMIT}
            value={pendingDraft.note}
            onChange={(event) => onNoteChange(event.target.value)}
          />
          <footer className="lab-composer__footer">
            <span className="lab-composer__source">
              来源：{pendingDraft.sourceMessageId} / {pendingDraft.blockId}
            </span>
            <span className="lab-composer__count">{pendingDraft.items.length} 项已声明选择</span>
            <Button onClick={onClear}>清空草稿</Button>
            <Button type="primary" disabled={commitDisabled} onClick={onCommit}>
              发送（本地模拟）
            </Button>
          </footer>
        </>
      ) : (
        <>
          <p className="lab-composer__empty" data-testid="composer-empty">
            在卡片里选择两项并确认日期后，点击卡片底部「把选择汇入草稿」。确认发送前不会产生任何消息。
          </p>
          <footer className="lab-composer__footer">
            <span className="lab-composer__source">尚未形成草稿</span>
            <Button type="primary" disabled>
              发送（本地模拟）
            </Button>
          </footer>
        </>
      )}
    </section>
  );
}
