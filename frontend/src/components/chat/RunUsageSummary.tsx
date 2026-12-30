"use client";

import { Coins } from "lucide-react";

import {
  formatCacheHitRate,
  formatTokenCountFull,
  type RunUsageSummary as RunUsageSummaryData,
} from "@/lib/agentRunUsage";
import { formatMicroCny, trialRemainingPercent } from "@/stores/useTrialStore";

import styles from "./RunUsageSummary.module.css";

export interface TrialQuotaSummary {
  availableMicro: number;
  grantedMicro: number;
  status: "unbound" | "active" | "exhausted" | "suspended";
}

interface UsageRow {
  label: string;
  value: string;
  testId: string;
}

/**
 * Popover 正文只保留能解释 token 总量的分项。逐次调用、首字延迟与逐调用
 * latency 属于事件层细节，不再在 Popover 重复展示。
 */
function usageRows(summary: RunUsageSummaryData): UsageRow[] {
  const rows: UsageRow[] = [];

  if (summary.cacheHitRate !== null) {
    rows.push({
      label: "缓存命中率",
      value: formatCacheHitRate(summary.cacheHitRate, "full"),
      testId: "usage-row-cache-hit-rate",
    });
  }
  if (summary.uncachedInputTokens !== null) {
    rows.push({
      label: "未缓存输入",
      value: formatTokenCountFull(summary.uncachedInputTokens),
      testId: "usage-row-uncached-input",
    });
  }
  if (summary.cacheReadTokens !== null) {
    rows.push({
      label: "缓存读取",
      value: formatTokenCountFull(summary.cacheReadTokens),
      testId: "usage-row-cache-read",
    });
  }
  if (summary.outputTokens !== null) {
    rows.push({
      label: "输出",
      value: formatTokenCountFull(summary.outputTokens),
      testId: "usage-row-output",
    });
  }
  if (summary.cacheWriteTokens !== null && summary.cacheWriteTokens > 0) {
    rows.push({
      label: "缓存写入",
      value: formatTokenCountFull(summary.cacheWriteTokens),
      testId: "usage-row-cache-write",
    });
  }

  // 输入只在分项无法解释总量时回退展示，避免与「缓存读取 + 未缓存输入」重复。
  const breakdownTotal =
    summary.cacheReadTokens !== null &&
    summary.uncachedInputTokens !== null &&
    summary.outputTokens !== null
      ? summary.cacheReadTokens +
        summary.uncachedInputTokens +
        (summary.cacheWriteTokens ?? 0) +
        summary.outputTokens
      : null;
  const breakdownExplainsTotal =
    breakdownTotal !== null &&
    summary.totalTokens !== null &&
    breakdownTotal === summary.totalTokens;
  if (!breakdownExplainsTotal && summary.inputTokens !== null) {
    rows.push({
      label: "输入",
      value: formatTokenCountFull(summary.inputTokens),
      testId: "usage-row-input",
    });
  }

  return rows;
}

/** 仅在不完整时展示的可读说明：未结算、失败与缺字段分别给出计数。 */
function completenessNote(summary: RunUsageSummaryData): string | null {
  if (summary.completeness !== "partial") return null;

  const parts: string[] = [];
  if (summary.pendingStarts > 0) {
    parts.push(`另有 ${summary.pendingStarts} 次调用尚未结算`);
  }
  const failedCalls = summary.calls.filter(
    (call) => call.status === "failed",
  ).length;
  if (failedCalls > 0) {
    parts.push(`${failedCalls} 次调用失败`);
  }
  const missingUsageCalls = summary.calls.filter(
    (call) => call.status === "succeeded" && !call.usageComplete,
  ).length;
  if (missingUsageCalls > 0) {
    parts.push(`${missingUsageCalls} 次调用缺少完整用量`);
  }
  const { coveredCalls, settledCalls } = summary.cacheHitCoverage;
  if (coveredCalls > 0 && coveredCalls < settledCalls) {
    parts.push(`缓存命中率仅覆盖 ${coveredCalls}/${settledCalls} 次调用`);
  }
  if (parts.length === 0) {
    parts.push("部分调用缺少完整统计");
  }
  return `统计不完整：${parts.join("；")}。`;
}

export function RunUsageSummary({
  summary,
  trialQuota = null,
}: {
  summary: RunUsageSummaryData;
  trialQuota?: TrialQuotaSummary | null;
}) {
  const rows = usageRows(summary);
  const note = completenessNote(summary);

  return (
    <div className={styles.panel} data-testid="run-usage-popover">
      <div className={styles.header}>
        <span className={styles.headerTitle}>
          <Coins size={14} strokeWidth={2} aria-hidden="true" />
          模型用量
        </span>
        <span className={styles.total} data-testid="run-usage-total">
          {formatTokenCountFull(summary.totalTokens)}
        </span>
      </div>

      {rows.length > 0 || trialQuota ? (
        <dl className={styles.rows}>
          {rows.map((row) => (
            <div
              key={row.label}
              className={styles.row}
              data-testid={row.testId}
            >
              <dt>{row.label}</dt>
              <dd>{row.value}</dd>
            </div>
          ))}
          {trialQuota ? (
            <div
              className={styles.row}
              data-testid="usage-row-trial-quota"
            >
              <dt>体验额度剩余</dt>
              <dd>
                {formatMicroCny(trialQuota.availableMicro)}
                {trialQuota.grantedMicro > 0
                  ? ` / ${formatMicroCny(trialQuota.grantedMicro)} (${trialRemainingPercent({
                      granted_micro: trialQuota.grantedMicro,
                      available_micro: trialQuota.availableMicro,
                    })}%)`
                  : ""}
              </dd>
            </div>
          ) : null}
        </dl>
      ) : (
        <p className={styles.empty} data-testid="run-usage-empty">
          暂无可用用量明细
        </p>
      )}

      {note ? (
        <p className={styles.note} data-testid="run-usage-note">
          {note}
        </p>
      ) : null}
    </div>
  );
}
