"use client";

import { useEffect, useRef, useState } from "react";
import { Popover } from "antd";
import { Coins, Timer } from "lucide-react";

import {
  formatCacheHitRate,
  formatModelTime,
  formatTokenCountCompact,
  type RunUsageSummary as RunUsageSummaryData,
} from "@/lib/agentRunUsage";
import { formatMicroCny } from "@/stores/useTrialStore";

import { RunUsageSummary, type TrialQuotaSummary } from "./RunUsageSummary";
import styles from "./RunUsageStatus.module.css";

export type { TrialQuotaSummary };

interface RunUsageStatusProps {
  /** 当前选中 Run 的公开用量摘要；null 或从未有模型调用时隐藏用量入口。 */
  summary: RunUsageSummaryData | null;
  /** Run 仍在执行模型调用/审批/等待输入；状态栏显示「运行中」。 */
  running?: boolean;
  terminal?: boolean;
  /** 体验模型已绑定时的剩余额度摘要；有值时在状态栏独立展示。 */
  trialQuota?: TrialQuotaSummary | null;
}

/**
 * 输入框（对话框）下方独立一行的 Agent 模型用量摘要。
 *
 * 左侧是模型耗时，中间是可点击的用量入口（含缓存命中率），使用体验模型时
 * 附带剩余额度。桌面 hover 预览、click 固定；移动端 click 打开；Esc 或点击
 * 外部关闭。默认关闭时不渲染 Popover 内容，避免宽屏下多出不可见节点。
 */
export function RunUsageStatus({
  summary,
  running = false,
  terminal = false,
  trialQuota = null,
}: RunUsageStatusProps) {
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const [hovered, setHovered] = useState(false);
  const [pinned, setPinned] = useState(false);
  const open = hovered || pinned;

  useEffect(() => {
    if (!open) return;
    const close = () => {
      setHovered(false);
      setPinned(false);
    };
    const onPointerDown = (event: MouseEvent) => {
      const target = event.target as Node | null;
      if (target === null) return;
      if (triggerRef.current?.contains(target)) return;
      if (
        target instanceof Element &&
        target.closest(".ant-popover") !== null
      ) {
        return;
      }
      close();
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") close();
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  const hasUsage =
    summary !== null &&
    (summary.calls.length > 0 || summary.pendingStarts > 0);
  // 从未发生过模型调用且无体验额度信息时整栏隐藏。
  if (!hasUsage && trialQuota === null) {
    return null;
  }

  const quotaLow =
    trialQuota !== null &&
    (trialQuota.status === "exhausted" || trialQuota.availableMicro <= 0);

  return (
    <div
      className={styles.status}
      data-testid="run-usage-status"
      data-run-state={running ? "running" : terminal ? "terminal" : "idle"}
    >
      {hasUsage && summary ? (
        <>
          <span className={styles.time} data-testid="run-usage-model-time">
            <Timer size={13} strokeWidth={2} aria-hidden="true" />
            {running ? "运行中" : formatModelTime(summary.latencyMs)}
          </span>
          <Popover
            open={open}
            trigger={[]}
            placement="top"
            autoAdjustOverflow
            content={<RunUsageSummary summary={summary} trialQuota={trialQuota} />}
          >
            <button
              ref={triggerRef}
              type="button"
              className={styles.trigger}
              data-testid="run-usage-trigger"
              aria-label="查看模型用量"
              aria-haspopup="dialog"
              aria-expanded={open}
              onMouseEnter={() => setHovered(true)}
              onMouseLeave={() => setHovered(false)}
              onClick={() => setPinned((value) => !value)}
            >
              <Coins size={13} strokeWidth={2} aria-hidden="true" />
              <span className={styles.value}>
                {formatTokenCountCompact(summary.totalTokens)}
              </span>
              {summary.cacheHitRate !== null ? (
                <span
                  className={styles.cacheRate}
                  data-testid="run-usage-cache-rate"
                >
                  · 缓存命中 {formatCacheHitRate(summary.cacheHitRate, "compact")}
                </span>
              ) : null}
              {!running && summary.completeness === "partial" ? (
                <span className={styles.partial} data-testid="run-usage-partial">
                  · 部分统计
                </span>
              ) : null}
            </button>
          </Popover>
        </>
      ) : null}
      {trialQuota ? (
        <span
          className={`${styles.trialQuota}${quotaLow ? ` ${styles.trialQuotaLow}` : ""}`}
          data-testid="run-usage-trial-quota"
        >
          体验剩余 {formatMicroCny(trialQuota.availableMicro)}
        </span>
      ) : null}
    </div>
  );
}
