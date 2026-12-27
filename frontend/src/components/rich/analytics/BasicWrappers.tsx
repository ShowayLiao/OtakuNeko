"use client";

// A (MetricCard), B (HorizontalBarChart), C (VerticalBarChart), E (DonutChart),
// F (ComparisonMatrix) — reuse existing v2 rich renderers with explicit source,
// dateRange, and honest empty states.

import { ChartBlock } from "../components/ChartBlock";
import { ComparisonTableBlock } from "../components/ComparisonTableBlock";
import { cx } from "../components/mediaUtils";
import { AnalyticsFrame } from "./AnalyticsFrame";
import type {
  AnalyticsMetaProps,
  ComparisonMatrixProps,
  MetricCardItem,
  SimpleSeriesChartProps,
} from "./types";

export interface MetricCardProps extends AnalyticsMetaProps {
  items: MetricCardItem[];
}

/** A — 指标卡 */
export function MetricCard({
  items,
  title,
  source,
  dateRange,
  className,
}: MetricCardProps) {
  const empty = items.length === 0;
  return (
    <AnalyticsFrame
      title={title}
      source={source}
      dateRange={dateRange}
      testId="rich-metric-card"
      className={cx("rich-metric-frame", className)}
      expandable={false}
      empty={empty}
      emptyText="暂无指标数据"
      fallbackTable={
        empty
          ? undefined
          : {
              caption: title ?? "指标概览",
              headers: ["指标", "数值", "变化"],
              rows: items.map((item) => [
                item.label,
                `${item.value}${item.unit ?? ""}`,
                item.delta ?? "—",
              ]),
            }
      }
    >
      {() => (
        <div className="rich-stats" data-testid="rich-metric-grid">
          {items.map((item, idx) => (
            <div className="rich-stat" key={`${item.label}-${idx}`}>
              <span className="rich-stat__label">{item.label}</span>
              <span className="rich-stat__value">
                {item.value}
                {item.unit && <span className="rich-stat__unit">{item.unit}</span>}
              </span>
              {item.delta && <span className="rich-stat__delta">{item.delta}</span>}
            </div>
          ))}
        </div>
      )}
    </AnalyticsFrame>
  );
}

/** B — 横向条形图 */
export function HorizontalBarChart({
  series,
  title,
  unit,
  source,
  dateRange,
  expandable = true,
}: SimpleSeriesChartProps) {
  if (series.filter((p) => Number.isFinite(p.value)).length === 0) {
    return (
      <AnalyticsFrame
        title={title}
        source={source}
        dateRange={dateRange}
        testId="rich-horizontal-bar"
        expandable={false}
        empty
        emptyText="暂无条形图数据"
      >
        {() => null}
      </AnalyticsFrame>
    );
  }
  return (
    <ChartBlock
      node={{ type: "Chart", kind: "bar", series, title, unit, source }}
      orientation="horizontal"
      dateRange={dateRange}
      expandable={expandable}
    />
  );
}

/** C — 纵向柱状图 */
export function VerticalBarChart({
  series,
  title,
  unit,
  source,
  dateRange,
  expandable = true,
}: SimpleSeriesChartProps) {
  if (series.filter((p) => Number.isFinite(p.value)).length === 0) {
    return (
      <AnalyticsFrame
        title={title}
        source={source}
        dateRange={dateRange}
        testId="rich-vertical-bar"
        expandable={false}
        empty
        emptyText="暂无柱状图数据"
      >
        {() => null}
      </AnalyticsFrame>
    );
  }
  return (
    <ChartBlock
      node={{ type: "Chart", kind: "bar", series, title, unit, source }}
      orientation="vertical"
      dateRange={dateRange}
      expandable={expandable}
    />
  );
}

/** E — 环形图 */
export function DonutChart({
  series,
  title,
  unit,
  source,
  dateRange,
  expandable = true,
}: SimpleSeriesChartProps) {
  if (series.filter((p) => Number.isFinite(p.value)).length === 0) {
    return (
      <AnalyticsFrame
        title={title}
        source={source}
        dateRange={dateRange}
        testId="rich-donut-chart"
        expandable={false}
        empty
        emptyText="暂无占比数据"
      >
        {() => null}
      </AnalyticsFrame>
    );
  }
  return (
    <ChartBlock
      node={{ type: "Chart", kind: "pie", series, title, unit, source }}
      dateRange={dateRange}
      expandable={expandable}
    />
  );
}

/** F — 数据对比表格 */
export function ComparisonMatrix({
  columns,
  rows,
  title,
  source,
  dateRange,
  className,
}: ComparisonMatrixProps) {
  const empty = columns.length === 0 || rows.length === 0;
  return (
    <AnalyticsFrame
      title={title}
      source={source}
      dateRange={dateRange}
      testId="rich-comparison-matrix"
      className={className}
      expandable={false}
      empty={empty}
      emptyText="暂无对比数据"
    >
      {() => (
        <ComparisonTableBlock
          node={{ type: "ComparisonTable", title, columns, rows }}
        />
      )}
    </AnalyticsFrame>
  );
}
