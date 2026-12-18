/**
 * One declarative block inside a streamed answer.
 *
 * pending → skeleton only (no interactive card before the block finishes);
 * error   → this block degrades to a placeholder, adjacent text keeps rendering;
 * ready   → renderer with reused antd/React primitives.
 */

import type { LabBlock } from "../state/reducer";
import { renderLabNode } from "../render/renderNode";
import type { ActionName } from "../spec/schema";

export interface GenuiBlockCardProps {
  messageId: string;
  blockId: string;
  block: LabBlock;
  onValueChange: (controlId: string, values: string[]) => void;
  onAction: (action: ActionName, sources: readonly string[]) => void;
  onZoom?: () => void;
  inModal?: boolean;
}

const STATUS_BADGE: Record<LabBlock["status"], string> = {
  pending: "生成中",
  ready: "可交互",
  error: "已降级",
};

export function GenuiBlockCard({
  messageId,
  blockId,
  block,
  onValueChange,
  onAction,
  onZoom,
  inModal = false,
}: GenuiBlockCardProps) {
  const interactive = block.status === "ready";
  return (
    <article
      className={`lab-card lab-card--${block.status}${inModal ? " lab-card--modal" : ""}`}
      data-block-id={blockId}
      data-status={block.status}
      aria-label={`声明式组件块 ${blockId}`}
    >
      <header className="lab-card__header">
        <span className="lab-card__badge" data-status={block.status}>
          {STATUS_BADGE[block.status]}
        </span>
        <span className="lab-card__id">{blockId}</span>
        {interactive && block.controls.length > 0 ? (
          <span className="lab-card__meta">{block.controls.length} 个已声明控件</span>
        ) : null}
        <span className="lab-card__spacer" />
        {interactive && onZoom ? (
          <button
            type="button"
            className="lab-card__zoom"
            onClick={onZoom}
            aria-label={`放大卡片 ${blockId}`}
          >
            放大
          </button>
        ) : null}
      </header>

      {block.status === "pending" ? (
        <div className="lab-skeleton" data-testid="block-skeleton" aria-label="组件声明接收中">
          <div className="lab-skeleton__line" style={{ width: "46%" }} />
          <div className="lab-skeleton__line" style={{ width: "84%" }} />
          <div className="lab-skeleton__line" style={{ width: "62%" }} />
          <p className="lab-skeleton__hint">组件块未完成，先显示占位；完成后才可交互。</p>
        </div>
      ) : null}

      {block.status === "error" ? (
        <div className="lab-error-placeholder" role="alert" data-testid="block-error">
          <strong className="lab-error-placeholder__title">
            该组件块已降级（{block.errors.length} 处校验失败）
          </strong>
          <p className="lab-error-placeholder__hint">
            只有这一块被替换为错误占位，相邻正文与其他卡片照常渲染。
          </p>
          <ul className="lab-error-placeholder__list">
            {block.errors.map((error, index) => (
              <li key={`${error.path}-${index}`} className="lab-error-placeholder__item">
                <span className="lab-error-placeholder__path">{error.path}</span>
                <span>{error.message}</span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {block.status === "ready" && block.root ? (
        <div className="lab-card__body">
          {renderLabNode(block.root, {
            messageId,
            blockId,
            interactive,
            values: block.values,
            onValueChange,
            onAction,
          })}
        </div>
      ) : null}
    </article>
  );
}
