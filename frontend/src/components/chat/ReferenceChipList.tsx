"use client";

import { MessageSquare, X } from "lucide-react";
import ReferenceThumb from "./ReferenceThumb";
import type { ReferenceView } from "./references";
import styles from "./Composer.module.css";

interface ReferenceChipListProps {
  references: ReferenceView[];
  expandedId?: string | null;
  detailIdPrefix: string;
  onToggle?: (referenceId: string) => void;
  onRemove?: (referenceId: string) => void;
  /**
   * Composer-only one-shot entrance hint: ids listed here are references the
   * user has just added, so the chip may play its 140ms fade/rise once. Draft
   * restore, history replay and session restore never populate this list.
   */
  enteringIds?: readonly string[];
  /** Called once the one-shot entrance animation for a new chip has finished. */
  onEnterAnimationEnd?: (referenceId: string) => void;
}

/** 详情容器的 DOM id；卡片用 aria-controls 指向它。 */
export function referenceDetailDomId(
  prefix: string,
  referenceId: string,
): string {
  return `${prefix}-reference-detail-${referenceId}`;
}

/**
 * 引用卡片列表：默认收起为紧凑卡片，点击卡片才展开详情（详情由调用方渲染在列表上方）。
 * 卡片主体与删除按钮是独立交互区域，删除不会触发展开。
 */
export default function ReferenceChipList({
  references,
  expandedId,
  detailIdPrefix,
  onToggle,
  onRemove,
  enteringIds,
  onEnterAnimationEnd,
}: ReferenceChipListProps) {
  return (
    <ul
      data-testid="reference-chip-list"
      className={styles.referenceList}
      aria-label="引用列表"
    >
      {references.map((reference) => {
        const expanded = expandedId === reference.id;
        const detailId = referenceDetailDomId(detailIdPrefix, reference.id);
        return (
          <li
            key={reference.id}
            className={`${styles.referenceChip}${
              enteringIds?.includes(reference.id)
                ? ` ${styles.referenceChipEnter}`
                : ""
            }`}
            data-reference-id={reference.id}
            data-reference-type={reference.type}
            data-reference-available={reference.available ? "true" : "false"}
            data-reference-expanded={expanded ? "true" : "false"}
            data-entering={
              enteringIds?.includes(reference.id) ? "true" : undefined
            }
            onAnimationEnd={() => {
              if (!enteringIds?.includes(reference.id)) return;
              onEnterAnimationEnd?.(reference.id);
            }}
          >
            <button
              type="button"
              className={styles.referenceChipMain}
              aria-expanded={onToggle ? expanded : undefined}
              aria-controls={onToggle ? detailId : undefined}
              aria-label={`引用：${reference.title}`}
              title={reference.title}
              onClick={onToggle ? () => onToggle(reference.id) : undefined}
            >
              <ReferenceThumb
                type={reference.type}
                coverUrl={reference.coverUrl}
                variant="chip"
              />
              <span className={styles.referenceChipTitle}>
                {reference.title}
              </span>
              {reference.annotation && (
                <span
                  className={styles.referenceChipBadge}
                  data-testid="reference-annotation-indicator"
                  title="已添加评论"
                  aria-label="已添加评论"
                >
                  <MessageSquare size={12} aria-hidden="true" />
                </span>
              )}
            </button>
            {onRemove && (
              <button
                type="button"
                className={styles.referenceRemove}
                aria-label={`移除引用：${reference.title}`}
                title="移除引用"
                onClick={() => onRemove(reference.id)}
              >
                <X size={13} aria-hidden="true" />
              </button>
            )}
          </li>
        );
      })}
    </ul>
  );
}
