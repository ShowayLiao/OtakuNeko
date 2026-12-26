// Typed data shapes for #59 item 11 analytics components (A–N).
// Standalone React visualization contracts; does NOT alter wire protocol v2.

import type { ChartPoint, ComparisonColumn, ComparisonRow } from "../types";

export interface AnalyticsMetaProps {
  title?: string;
  source?: string;
  dateRange?: string;
  className?: string;
  expandable?: boolean;
}

/** A — 指标卡 */
export interface MetricCardItem {
  label: string;
  value: string | number;
  unit?: string;
  /** Optional comparison/trend note supplied by caller (never fabricated). */
  delta?: string;
}

/** B / C / E — 条形图 / 柱状图 / 环形图 */
export interface SimpleSeriesChartProps extends AnalyticsMetaProps {
  series: ChartPoint[];
  unit?: string;
}

/** D / G — 折线图 / 面积图（null 表示缺测，绝不补零） */
export interface TimeSeriesPoint {
  label: string;
  value: number | null;
}

export interface MultiSeriesItem {
  key: string;
  label: string;
  points: TimeSeriesPoint[];
}

export interface MultiSeriesChartProps extends AnalyticsMetaProps {
  series: MultiSeriesItem[];
  unit?: string;
}

/** F — 数据对比表格 */
export interface ComparisonMatrixProps extends AnalyticsMetaProps {
  columns: ComparisonColumn[];
  rows: ComparisonRow[];
}

/** H — 雷达图 */
export interface RadarDimension {
  key: string;
  label: string;
}

export interface RadarSeries {
  key: string;
  label: string;
  values: Record<string, number | null>;
}

export interface RadarChartProps extends AnalyticsMetaProps {
  dimensions: RadarDimension[];
  series: RadarSeries[];
  /** Shared maximum across all dimensions (auto-derived if omitted). */
  max?: number;
  unit?: string;
}

/** I — 日历热力图（明确区分 0 与 null/undefined 未知） */
export interface CalendarHeatmapDay {
  /** YYYY-MM-DD local calendar day */
  date: string;
  /** 0 = tracked day with zero count; null/undefined = unknown / no record */
  count: number | null | undefined;
}

export interface CalendarHeatmapProps extends AnalyticsMetaProps {
  days: CalendarHeatmapDay[];
  unit?: string;
}

/** J — 观看进度条 */
export interface WatchProgressBarProps extends AnalyticsMetaProps {
  label: string;
  completed: number;
  /** Null/undefined when total episodes/works are unknown (never fabricates %). */
  total?: number | null;
  unit?: string;
}

/** K — 评分分布图 */
export interface RatingBin {
  /** Explicit bin boundary label, e.g. "0–2" or "8–10" */
  range: string;
  min?: number;
  max?: number;
  count: number;
}

export interface RatingDistributionProps extends AnalyticsMetaProps {
  bins: RatingBin[];
  unit?: string;
}

/** L — 散点图 */
export interface ScatterPoint {
  x: number;
  y: number;
  label?: string;
}

export interface ScatterSeries {
  key: string;
  label: string;
  points: ScatterPoint[];
}

export interface ScatterChartProps extends AnalyticsMetaProps {
  series: ScatterSeries[];
  xLabel: string;
  yLabel: string;
  xUnit?: string;
  yUnit?: string;
}

/** M — 标签云 */
export interface TagCloudItem {
  label: string;
  weight: number;
}

export interface TagCloudProps extends AnalyticsMetaProps {
  tags: TagCloudItem[];
  unit?: string;
  onSelectTag?: (tag: TagCloudItem) => void;
}

/** N — 个人月报 / 年报卡片 */
export interface ReportHighlight {
  label: string;
  value: string | number;
  unit?: string;
}

export interface PeriodicReportCardProps {
  period: "month" | "year";
  title: string;
  dateRange: string;
  source: string;
  summary?: string;
  metrics?: MetricCardItem[];
  /** Explicit intervals where data is missing/incomplete. */
  missingRanges?: string[];
  children?: React.ReactNode;
  className?: string;
}
