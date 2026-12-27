// Barrel export for #59 item 11 analytics components (A–N).
// A: MetricCard
// B: HorizontalBarChart
// C: VerticalBarChart
// D: LineTrendChart
// E: DonutChart
// F: ComparisonMatrix
// G: AreaChart
// H: RadarChart
// I: CalendarHeatmap
// J: WatchProgressBar
// K: RatingDistributionChart
// L: ScatterChart
// M: TagCloud
// N: PeriodicReportCard

export { AnalyticsFrame } from "./AnalyticsFrame";
export type { AnalyticsFallbackTable, AnalyticsFrameProps, AnalyticsLegendItem } from "./AnalyticsFrame";
export {
  ComparisonMatrix,
  DonutChart,
  HorizontalBarChart,
  MetricCard,
  VerticalBarChart,
} from "./BasicWrappers";
export type { MetricCardProps } from "./BasicWrappers";
export {
  CalendarHeatmap,
  RatingDistributionChart,
  TagCloud,
  WatchProgressBar,
} from "./DistributionCharts";
export { PeriodicReportCard } from "./PeriodicReportCard";
export { AreaChart, LineTrendChart, RadarChart, ScatterChart } from "./SeriesCharts";
export type {
  AnalyticsMetaProps,
  CalendarHeatmapDay,
  CalendarHeatmapProps,
  ComparisonMatrixProps,
  MetricCardItem,
  MultiSeriesChartProps,
  MultiSeriesItem,
  PeriodicReportCardProps,
  RadarChartProps,
  RadarDimension,
  RadarSeries,
  RatingBin,
  RatingDistributionProps,
  ReportHighlight,
  ScatterChartProps,
  ScatterPoint,
  ScatterSeries,
  SimpleSeriesChartProps,
  TagCloudItem,
  TagCloudProps,
  TimeSeriesPoint,
  WatchProgressBarProps,
} from "./types";
