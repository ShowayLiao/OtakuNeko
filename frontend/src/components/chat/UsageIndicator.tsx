"use client";

import { Popover } from "antd";
import { Gauge } from "lucide-react";

import styles from "./UsageIndicator.module.css";

export interface ChatUsage {
  inputTokens?: number | null;
  outputTokens?: number | null;
  contextTokens?: number | null;
  contextLimit?: number | null;
}

interface UsageIndicatorProps {
  usage?: ChatUsage;
  compact?: boolean;
}

function isValidTokenCount(value: number | null | undefined): value is number {
  return (
    typeof value === "number" &&
    Number.isFinite(value) &&
    Number.isInteger(value) &&
    value >= 0
  );
}

function formatPercentage(value: number): string {
  return `${Number(value.toFixed(1))}%`;
}

export function UsageIndicator({
  usage,
  compact = false,
}: UsageIndicatorProps) {
  const inputTokens = isValidTokenCount(usage?.inputTokens)
    ? usage.inputTokens
    : null;
  const outputTokens = isValidTokenCount(usage?.outputTokens)
    ? usage.outputTokens
    : null;
  const contextTokens = isValidTokenCount(usage?.contextTokens)
    ? usage.contextTokens
    : null;
  const contextLimit =
    isValidTokenCount(usage?.contextLimit) && usage.contextLimit > 0
      ? usage.contextLimit
      : null;
  const contextIsKnown = contextTokens !== null && contextLimit !== null;
  const contextPercentage =
    contextTokens !== null && contextLimit !== null
      ? (contextTokens / contextLimit) * 100
      : null;
  const progressValue =
    contextPercentage === null ? null : Math.min(contextPercentage, 100);

  const content = (
    <div className={styles.panel}>
      <dl className={styles.tokenMetrics}>
        <div className={styles.metricRow}>
          <dt>输入 Token</dt>
          <dd>{inputTokens ?? "待接入"}</dd>
        </div>
        <div className={styles.metricRow}>
          <dt>输出 Token</dt>
          <dd>{outputTokens ?? "待接入"}</dd>
        </div>
      </dl>

      <section className={styles.contextSection} aria-label="上下文使用情况">
        <div className={styles.contextHeading}>
          <span>上下文</span>
          <span>
            {contextIsKnown && contextTokens !== null && contextLimit !== null
              ? `${contextTokens} / ${contextLimit}`
              : "待接入"}
          </span>
        </div>
        {contextPercentage !== null && progressValue !== null && (
          <>
            <div
              className={styles.progressTrack}
              role="progressbar"
              aria-label="上下文用量"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={progressValue}
              aria-valuetext={formatPercentage(contextPercentage)}
            >
              <span
                className={styles.progressFill}
                style={{ width: `${progressValue}%` }}
              />
            </div>
            <span className={styles.percentage}>
              {formatPercentage(contextPercentage)}
            </span>
          </>
        )}
      </section>

      <p className={styles.note}>仅展示已提供的用量数据，不估算费用。</p>
    </div>
  );

  return (
    <Popover
      title={<h3 className={styles.title}>用量与上下文</h3>}
      content={content}
      trigger="click"
      placement="top"
      autoAdjustOverflow
    >
      <button
        className={[styles.trigger, compact ? styles.compact : ""].join(" ")}
        type="button"
        aria-label="查看用量"
      >
        <Gauge aria-hidden="true" size={16} strokeWidth={2} />
        {!compact && <span>用量</span>}
      </button>
    </Popover>
  );
}
