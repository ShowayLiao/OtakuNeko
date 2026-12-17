"use client";

import { useState } from "react";
import { Check, ChevronRight, X } from "lucide-react";
import styles from "./InteractionSummary.module.css";

export type ResolvedInteraction =
  | {
      kind: "question";
      question: string;
      answer: string;
    }
  | {
      kind: "approval";
      toolName: string;
      decision: "approved" | "rejected" | "expired" | "revoked";
      approvalId?: string;
    };

export interface InteractionSummaryProps {
  summary: ResolvedInteraction;
}

const APPROVAL_DETAIL: Record<
  Extract<ResolvedInteraction, { kind: "approval" }>["decision"],
  string
> = {
  approved: "已允许本次操作",
  rejected: "已拒绝",
  expired: "审批已过期，未执行",
  revoked: "审批已撤销，未执行",
};

/**
 * Compact read-only record of an interaction the user already resolved. It
 * replaces the active form in the composer slot briefly after the decision and
 * is retracted once the resumed Run moves on; the durable transcript does not
 * yet carry these interaction records.
 */
export const InteractionSummary = ({ summary }: InteractionSummaryProps) => {
  const [open, setOpen] = useState(false);
  const isQuestion = summary.kind === "question";
  const title = isQuestion ? summary.question : summary.toolName;
  const detail = isQuestion
    ? `已回答：${summary.answer}`
    : APPROVAL_DETAIL[summary.decision];

  return (
    <section
      className={styles.summary}
      aria-label="已完成的交互"
      data-testid="interaction-summary"
    >
      <button
        type="button"
        className={styles.row}
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
      >
        <span className={styles.symbol} aria-hidden="true">
          {isQuestion ? (
            <span className={styles.questionSymbol}>◇</span>
          ) : summary.decision === "approved" ? (
            <Check size={14} strokeWidth={2.2} />
          ) : (
            <X size={14} strokeWidth={2.2} />
          )}
        </span>
        <span className={styles.text}>
          <span className={styles.title}>{title}</span>
          <span className={styles.detail}>{detail}</span>
        </span>
        <ChevronRight
          size={14}
          strokeWidth={2}
          aria-hidden="true"
          className={`${styles.chevron} ${open ? styles.chevronOpen : ""}`}
        />
      </button>
      {open && (
        <div className={styles.expanded}>
          {isQuestion ? (
            <>
              <p className={styles.expandedLabel}>问题</p>
              <p className={styles.expandedValue}>{summary.question}</p>
              <p className={styles.expandedLabel}>你的回答</p>
              <p className={styles.expandedValue}>{summary.answer}</p>
            </>
          ) : (
            <>
              <p className={styles.expandedLabel}>工具</p>
              <p className={styles.expandedValue}>{summary.toolName}</p>
              <p className={styles.expandedLabel}>结果</p>
              <p className={styles.expandedValue}>{detail}</p>
              {summary.approvalId && (
                <>
                  <p className={styles.expandedLabel}>审批 ID</p>
                  <p className={styles.expandedValue}>{summary.approvalId}</p>
                </>
              )}
            </>
          )}
        </div>
      )}
    </section>
  );
};

export default InteractionSummary;
