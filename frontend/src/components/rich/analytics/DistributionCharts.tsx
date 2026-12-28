"use client";

// I (CalendarHeatmap), J (WatchProgressBar), K (RatingDistributionChart),
// M (TagCloud). Zero external dependencies, honest unknown vs zero states.

import { useState } from "react";

import { formatChartValue } from "../components/chartUtils";
import { cx } from "../components/mediaUtils";
import { AnalyticsFrame } from "./AnalyticsFrame";
import type {
  CalendarHeatmapProps,
  RatingDistributionProps,
  TagCloudProps,
  WatchProgressBarProps,
} from "./types";

function heatLevel(count: number | null | undefined, maxCount: number): "unknown" | 0 | 1 | 2 | 3 | 4 {
  if (count === null || count === undefined || !Number.isFinite(count) || count < 0) {
    return "unknown";
  }
  if (count === 0) return 0;
  if (maxCount <= 0) return 1;
  const ratio = count / maxCount;
  if (ratio <= 0.25) return 1;
  if (ratio <= 0.5) return 2;
  if (ratio <= 0.75) return 3;
  return 4;
}

/** I — 日历热力图（明确区分 0 与未知） */
export function CalendarHeatmap({
  days,
  unit = "集",
  title,
  source,
  dateRange,
  className,
  expandable = true,
}: CalendarHeatmapProps) {
  const [tooltip, setTooltip] = useState<string | null>(null);
  const empty = days.length === 0;
  const maxCount = days.reduce((max, day) => {
    if (typeof day.count === "number" && Number.isFinite(day.count) && day.count > max) {
      return day.count;
    }
    return max;
  }, 0);

  return (
    <AnalyticsFrame
      title={title}
      source={source}
      dateRange={dateRange}
      testId="rich-calendar-heatmap"
      className={className}
      expandable={expandable}
      empty={empty}
      emptyText="暂无日历活跃记录"
      fallbackTable={
        !empty
          ? {
              caption: title ?? "日历热力图数据",
              headers: ["日期", "记录"],
              rows: days.map((d) => [
                d.date,
                d.count === null || d.count === undefined || !Number.isFinite(d.count)
                  ? "未知"
                  : formatChartValue(d.count, unit),
              ]),
            }
          : undefined
      }
    >
      {() => (
        <div className="rich-heatmap">
          <div className="rich-heatmap__grid" role="grid" aria-label={title ?? "日历热力图"}>
            {days.map((day) => {
              const level = heatLevel(day.count, maxCount);
              const label =
                level === "unknown"
                  ? `${day.date}：未知（无记录）`
                  : `${day.date}：${formatChartValue(day.count as number, unit)}`;
              return (
                <button
                  key={day.date}
                  type="button"
                  className={cx("rich-heatmap__cell", `rich-heatmap__cell--${level}`)}
                  data-date={day.date}
                  data-level={String(level)}
                  aria-label={label}
                  title={label}
                  onMouseEnter={() => setTooltip(label)}
                  onFocus={() => setTooltip(label)}
                  onMouseLeave={() => setTooltip(null)}
                  onBlur={() => setTooltip(null)}
                />
              );
            })}
          </div>
          <div className="rich-heatmap__legend" aria-hidden="true">
            <span className="rich-heatmap__legend-item">
              <span className="rich-heatmap__swatch rich-heatmap__cell--unknown" />
              未知
            </span>
            <span className="rich-heatmap__legend-item">
              <span className="rich-heatmap__swatch rich-heatmap__cell--0" />
              0
            </span>
            <span className="rich-heatmap__legend-item">
              <span className="rich-heatmap__swatch rich-heatmap__cell--1" />
              <span className="rich-heatmap__swatch rich-heatmap__cell--2" />
              <span className="rich-heatmap__swatch rich-heatmap__cell--3" />
              <span className="rich-heatmap__swatch rich-heatmap__cell--4" />
              多
            </span>
          </div>
          {tooltip && (
            <div className="rich-chart__tooltip" role="status" aria-live="polite">
              {tooltip}
            </div>
          )}
        </div>
      )}
    </AnalyticsFrame>
  );
}

/** J — 观看进度条（总量未知时仅显示已完成量，不伪造百分比） */
export function WatchProgressBar({
  label,
  completed,
  total,
  unit = "集",
  title,
  source,
  dateRange,
  className,
}: WatchProgressBarProps) {
  const safeCompleted = Number.isFinite(completed) && completed >= 0 ? completed : 0;
  const hasTotal = typeof total === "number" && Number.isFinite(total) && total > 0;
  const percent = hasTotal ? Math.min(100, Math.round((safeCompleted / total) * 100)) : null;

  return (
    <AnalyticsFrame
      title={title}
      source={source}
      dateRange={dateRange}
      testId="rich-watch-progress"
      className={className}
      expandable={false}
      fallbackTable={{
        caption: title ?? label,
        headers: ["项目", "已完成", "总量", "进度"],
        rows: [
          [
            label,
            formatChartValue(safeCompleted, unit),
            hasTotal ? formatChartValue(total, unit) : "未知",
            percent !== null ? `${percent}%` : "总量未知",
          ],
        ],
      }}
    >
      {() => (
        <div className="rich-progress">
          <div className="rich-progress__head">
            <span className="rich-progress__label">{label}</span>
            <span className="rich-progress__value" data-testid="rich-progress-value">
              {hasTotal
                ? `${formatChartValue(safeCompleted, unit)} / ${formatChartValue(total, unit)}（${percent}%）`
                : `已完成 ${formatChartValue(safeCompleted, unit)}（总量未知）`}
            </span>
          </div>
          {hasTotal && percent !== null && (
            <div
              className="rich-progress__track"
              role="progressbar"
              aria-label={label}
              aria-valuenow={safeCompleted}
              aria-valuemin={0}
              aria-valuemax={total}
            >
              <div className="rich-progress__fill" style={{ width: `${percent}%` }} />
            </div>
          )}
        </div>
      )}
    </AnalyticsFrame>
  );
}

/** K — 评分分布图（显式分箱边界，避免歧义） */
export function RatingDistributionChart({
  bins,
  unit = "部",
  title,
  source,
  dateRange,
  className,
  expandable = true,
}: RatingDistributionProps) {
  const [tooltip, setTooltip] = useState<string | null>(null);
  const validBins = bins.filter((b) => Number.isFinite(b.count) && b.count >= 0);
  const total = validBins.reduce((sum, b) => sum + b.count, 0);
  const maxCount = validBins.reduce((max, b) => Math.max(max, b.count), 0);
  const empty = validBins.length === 0 || total === 0;

  return (
    <AnalyticsFrame
      title={title}
      source={source}
      dateRange={dateRange}
      testId="rich-rating-distribution"
      className={className}
      expandable={expandable}
      empty={empty}
      emptyText="暂无评分分布数据"
      fallbackTable={
        !empty
          ? {
              caption: title ?? "评分分布",
              headers: ["评分区间", "数量", "占比"],
              rows: validBins.map((b) => [
                b.range,
                formatChartValue(b.count, unit),
                `${Math.round((b.count / total) * 100)}%`,
              ]),
            }
          : undefined
      }
    >
      {() => (
        <div className="rich-rating-dist">
          {validBins.map((bin, idx) => {
            const pct = maxCount > 0 ? Math.round((bin.count / maxCount) * 100) : 0;
            const share = total > 0 ? Math.round((bin.count / total) * 100) : 0;
            const msg = `区间 ${bin.range}：${formatChartValue(bin.count, unit)}（${share}%）`;
            return (
              <div
                className="rich-rating-dist__row"
                key={`${bin.range}-${idx}`}
                tabIndex={0}
                aria-label={msg}
                onMouseEnter={() => setTooltip(msg)}
                onFocus={() => setTooltip(msg)}
                onMouseLeave={() => setTooltip(null)}
                onBlur={() => setTooltip(null)}
              >
                <span className="rich-rating-dist__range">{bin.range}</span>
                <div className="rich-rating-dist__track">
                  <div className="rich-rating-dist__bar" style={{ width: `${pct}%` }} />
                </div>
                <span className="rich-rating-dist__count">{formatChartValue(bin.count, unit)}</span>
              </div>
            );
          })}
          {tooltip && (
            <div className="rich-chart__tooltip" role="status" aria-live="polite">
              {tooltip}
            </div>
          )}
        </div>
      )}
    </AnalyticsFrame>
  );
}

/** M — 标签云（基于真实正权重缩放，附完整文本权重表） */
export function TagCloud({
  tags,
  unit = "次",
  title,
  source,
  dateRange,
  className,
  onSelectTag,
}: TagCloudProps) {
  const valid = tags.filter((t) => t.label.trim().length > 0 && Number.isFinite(t.weight) && t.weight > 0);
  const empty = valid.length === 0;
  const minW = valid.reduce((min, t) => Math.min(min, t.weight), Infinity);
  const maxW = valid.reduce((max, t) => Math.max(max, t.weight), 0);
  const span = maxW - minW;

  const fontSizeFor = (weight: number): string => {
    const ratio = span > 0 ? (weight - minW) / span : 0.5;
    const rem = 0.78 + ratio * 0.58;
    return `${rem.toFixed(2)}rem`;
  };

  return (
    <AnalyticsFrame
      title={title}
      source={source}
      dateRange={dateRange}
      testId="rich-tag-cloud"
      className={className}
      expandable={false}
      empty={empty}
      emptyText="暂无标签权重数据"
      fallbackTable={
        !empty
          ? {
              caption: title ?? "标签权重",
              headers: ["标签", "权重"],
              rows: valid.map((t) => [t.label, formatChartValue(t.weight, unit)]),
            }
          : undefined
      }
    >
      {() => (
        <ul className="rich-tag-cloud" aria-label={title ?? "标签云"}>
          {valid.map((tag, idx) => {
            const label = `${tag.label}：${formatChartValue(tag.weight, unit)}`;
            return (
              <li key={`${tag.label}-${idx}`} className="rich-tag-cloud__item">
                {onSelectTag ? (
                  <button
                    type="button"
                    className="rich-tag-cloud__tag rich-tag-cloud__tag--btn"
                    style={{ fontSize: fontSizeFor(tag.weight) }}
                    aria-label={label}
                    title={label}
                    onClick={() => onSelectTag(tag)}
                  >
                    {tag.label}
                    <span className="rich-tag-cloud__weight">{tag.weight}</span>
                  </button>
                ) : (
                  <span
                    className="rich-tag-cloud__tag"
                    style={{ fontSize: fontSizeFor(tag.weight) }}
                    title={label}
                  >
                    {tag.label}
                    <span className="rich-tag-cloud__weight">{tag.weight}</span>
                  </span>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </AnalyticsFrame>
  );
}
