"use client";

// N — 个人月报 / 年报卡片。
// Composes A–M visualizations honestly with explicit period, dateRange, source,
// and missingRanges notice so incomplete periods are never masked as zero.

import { cx } from "../components/mediaUtils";
import { MetricCard } from "./BasicWrappers";
import type { PeriodicReportCardProps } from "./types";

export function PeriodicReportCard({
  period,
  title,
  dateRange,
  source,
  summary,
  metrics = [],
  missingRanges = [],
  children,
  className,
}: PeriodicReportCardProps) {
  const badge = period === "year" ? "年度报告" : "月度报告";

  return (
    <article
      className={cx("rich-report-card", `rich-report-card--${period}`, className)}
      data-testid="rich-report-card"
      data-period={period}
    >
      <header className="rich-report-card__header">
        <div className="rich-report-card__title-row">
          <span className="rich-report-card__badge">{badge}</span>
          <h3 className="rich-report-card__title">{title}</h3>
        </div>
        <div className="rich-report-card__meta">
          <span className="rich-report-card__daterange">统计区间：{dateRange}</span>
          <span className="rich-report-card__source">来源：{source}</span>
        </div>
      </header>

      {summary && <p className="rich-report-card__summary">{summary}</p>}

      {missingRanges.length > 0 && (
        <div
          className="rich-report-card__missing"
          role="note"
          data-testid="rich-report-missing"
        >
          缺失区间：{missingRanges.join("、")}（未计为零）
        </div>
      )}

      {metrics.length > 0 && (
        <MetricCard items={metrics} expandable={false} />
      )}

      {children && <div className="rich-report-card__body">{children}</div>}
    </article>
  );
}
