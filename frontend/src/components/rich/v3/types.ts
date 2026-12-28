// Rich Content Output Protocol v3 — shared node model, budgets & negotiation.
//
// Aligns with approved RFC-rich-content-v3 (OQ-1 through OQ-8) and ADR-0052.
// Keeps frozen v2 (`../types.ts`, `../schema.generated.ts`) 100% intact.

import type {
  CalendarHeatmapDay,
  MetricCardItem,
  MultiSeriesItem,
  RadarDimension,
  RadarSeries,
  RatingBin,
  ScatterSeries,
  TagCloudItem,
} from "../analytics/types";
import type {
  ScheduleItemStatus,
  ScheduleProvenance,
  ScheduleStripDay,
  ScheduleStripItem,
} from "../components/ScheduleTimelineStrip";
import { RICH_LIMITS } from "../schema.generated";
import type {
  BaseNode,
  ButtonNode,
  ChartKind,
  ChoiceGroupNode,
  ComparisonTableNode,
  DatePickerNode,
  DividerNode,
  HeadingNode,
  ImageNode,
  KnowledgeCardNode,
  MediaCollectionNode,
  MediaDetailNode,
  PersonProfileNode,
  ProcessStepsNode,
  RichErrorCode,
  SplitRatio,
  TextNode,
  TimelineNode,
  DataTableNode,
} from "../types";
import type { RestrictedNavTargetName } from "@/lib/navigation/restrictedTargets";

/** Wire prefix for Rich Content v3 blocks: ASCII prefix + single space. */
export const RICH_V3_PREFIX = ":::otaku-ui-v3 " as const;
export const RICH_V3_SPEC_VERSION = 3 as const;

/** Client-supported interactive UI spec versions (highest shared version wins). */
export const RICH_V3_SUPPORTED_SPEC_VERSIONS = [1, 2, 3] as const;
export type RichV3SpecVersion = (typeof RICH_V3_SUPPORTED_SPEC_VERSIONS)[number];

/** Negotiate highest shared spec version supported by both server and v3 client. */
export function negotiateRichV3SpecVersion(
  serverVersions: readonly number[],
): RichV3SpecVersion | null {
  let best: RichV3SpecVersion | null = null;
  for (const version of serverVersions) {
    if (!RICH_V3_SUPPORTED_SPEC_VERSIONS.includes(version as RichV3SpecVersion)) {
      continue;
    }
    if (best === null || version > best) {
      best = version as RichV3SpecVersion;
    }
  }
  return best;
}

export const RICH_V3_LIMITS = {
  ...RICH_LIMITS,
  maxLineBytes: 49152,
  maxDepth: 6,
  maxNodes: 80,
} as const;

export const RICH_V3_COUNTS = {
  // ScheduleTimeline (RFC §4.1 / OQ-5)
  maxScheduleDays: 14,
  maxScheduleItemsPerDay: 20,
  maxScheduleTotalItems: 60,
  // Extended analytics (RFC §5.3 / OQ-5)
  maxAreaSeries: 6,
  maxAreaPointsPerSeries: 60,
  minRadarDimensions: 3,
  maxRadarDimensions: 12,
  maxRadarSeries: 4,
  maxHeatmapDays: 366,
  maxRatingBins: 20,
  maxScatterSeries: 6,
  maxScatterPointsPerSeries: 100,
  maxScatterTotalPoints: 200,
  maxTags: 40,
  maxReportMetrics: 8,
  maxReportMissingRanges: 12,
  maxReportChildren: 8,
} as const;

export const RICH_V3_FIELD_LIMITS = {
  // Shared analytics metadata (RFC §5.2)
  analyticsTitle: 80,
  analyticsSource: 80,
  analyticsDateRange: 64,
  analyticsUnit: 16,
  // ScheduleTimeline (RFC §4.1)
  scheduleTitle: 80,
  scheduleQueriedAt: 40,
  scheduleDayLabel: 40,
  scheduleTimeSlot: 40,
  scheduleItemTitle: 160,
  scheduleEpisode: 40,
  scheduleNote: 160,
  scheduleMinDurationMinutes: 1,
  scheduleMaxDurationMinutes: 1440,
  // Extended analytics fields (RFC §5.3)
  seriesLabel: 48,
  progressLabel: 80,
  ratingBinRange: 32,
  scatterAxisLabel: 48,
  scatterPointLabel: 64,
  tagLabel: 40,
  reportSummary: 600,
  reportMissingRange: 64,
  metricLabel: 40,
  metricValue: 32,
  metricUnit: 12,
  metricDelta: 32,
} as const;

export const RICH_V3_CHART_ORIENTATIONS = ["auto", "horizontal", "vertical"] as const;
export type ChartOrientation = (typeof RICH_V3_CHART_ORIENTATIONS)[number];

export const RICH_V3_SCHEDULE_PROVENANCES: readonly ScheduleProvenance[] = [
  "plan_preview",
  "queried",
  "committed",
] as const;

export const RICH_V3_SCHEDULE_ITEM_STATUSES: readonly ScheduleItemStatus[] = [
  "confirmed",
  "unconfirmed",
  "failed",
] as const;

export const RICH_V3_REPORT_PERIODS = ["month", "year"] as const;
export type PeriodicReportPeriod = (typeof RICH_V3_REPORT_PERIODS)[number];

// ---------------------------------------------------------------------------
// OQ-6 extended v2 nodes (v3-only optional extensions)
// ---------------------------------------------------------------------------

export interface ChartPointV3 {
  label: string;
  /** `null` is allowed for `kind === "line"` to preserve missing-data gaps (OQ-6). */
  value: number | null;
}

export interface ChartNodeV3 extends BaseNode {
  type: "Chart";
  kind: ChartKind;
  series: ChartPointV3[];
  title?: string;
  unit?: string;
  source?: string;
  orientation?: ChartOrientation;
  dateRange?: string;
  expandable?: boolean;
}

export interface StatItemV3 {
  label: string;
  value: string | number;
  unit?: string;
  delta?: string;
}

export interface StatsNodeV3 extends BaseNode {
  type: "Stats";
  items: StatItemV3[];
  title?: string;
  source?: string;
  dateRange?: string;
}

export interface ComparisonTableNodeV3 extends ComparisonTableNode {
  source?: string;
  dateRange?: string;
}

// ---------------------------------------------------------------------------
// New v3 nodes: Navigate, ScheduleTimeline, 8 Extended Analytics nodes
// ---------------------------------------------------------------------------

/** Restricted navigation intent node (OQ-3: strict ["type", "target", "params"], no `id`). */
export interface NavigateNodeV3 {
  type: "Navigate";
  target: RestrictedNavTargetName;
  params?: Readonly<Record<string, string>>;
}

/** Read-only schedule timeline strip node (RFC §4.1; wire forbids `serverVerified`). */
export interface ScheduleTimelineNodeV3 extends BaseNode {
  type: "ScheduleTimeline";
  title?: string;
  provenance: ScheduleProvenance;
  queriedAt?: string;
  showTimetableLink?: boolean;
  days: ScheduleStripDay[];
}

export type { ScheduleStripDay, ScheduleStripItem, ScheduleProvenance, ScheduleItemStatus };

export interface AreaChartNodeV3 extends BaseNode {
  type: "AreaChart";
  series: MultiSeriesItem[];
  title?: string;
  source?: string;
  dateRange?: string;
  unit?: string;
  expandable?: boolean;
}

export interface RadarChartNodeV3 extends BaseNode {
  type: "RadarChart";
  dimensions: RadarDimension[];
  series: RadarSeries[];
  max?: number;
  title?: string;
  source?: string;
  dateRange?: string;
  unit?: string;
  expandable?: boolean;
}

export interface CalendarHeatmapNodeV3 extends BaseNode {
  type: "CalendarHeatmap";
  days: CalendarHeatmapDay[];
  title?: string;
  source?: string;
  dateRange?: string;
  unit?: string;
  expandable?: boolean;
}

export interface WatchProgressBarNodeV3 extends BaseNode {
  type: "WatchProgressBar";
  label: string;
  completed: number;
  total?: number | null;
  title?: string;
  source?: string;
  dateRange?: string;
  unit?: string;
}

export interface RatingDistributionNodeV3 extends BaseNode {
  type: "RatingDistribution";
  bins: RatingBin[];
  title?: string;
  source?: string;
  dateRange?: string;
  unit?: string;
  expandable?: boolean;
}

export interface ScatterChartNodeV3 extends BaseNode {
  type: "ScatterChart";
  series: ScatterSeries[];
  xLabel: string;
  yLabel: string;
  xUnit?: string;
  yUnit?: string;
  title?: string;
  source?: string;
  dateRange?: string;
  expandable?: boolean;
}

export interface TagCloudNodeV3 extends BaseNode {
  type: "TagCloud";
  tags: TagCloudItem[];
  title?: string;
  source?: string;
  dateRange?: string;
  unit?: string;
}

export interface PeriodicReportNodeV3 extends BaseNode {
  type: "PeriodicReport";
  period: PeriodicReportPeriod;
  title: string;
  dateRange: string;
  source: string;
  summary?: string;
  metrics?: MetricCardItem[];
  missingRanges?: string[];
  children?: RichV3Node[];
}

// ---------------------------------------------------------------------------
// v3 Containers (can contain any RichV3Node)
// ---------------------------------------------------------------------------

export interface StackNodeV3 extends BaseNode {
  type: "Stack";
  children: RichV3Node[];
}

export interface RowNodeV3 extends BaseNode {
  type: "Row";
  children: RichV3Node[];
}

export interface GridNodeV3 extends BaseNode {
  type: "Grid";
  columns?: 1 | 2 | 3 | 4;
  children: RichV3Node[];
}

export interface CarouselNodeV3 extends BaseNode {
  type: "Carousel";
  label?: string;
  children: RichV3Node[];
}

export interface SplitViewNodeV3 extends BaseNode {
  type: "SplitView";
  ratio?: SplitRatio;
  children: [RichV3Node, RichV3Node];
}

export type ContainerNodeV3 =
  | StackNodeV3
  | RowNodeV3
  | GridNodeV3
  | CarouselNodeV3
  | SplitViewNodeV3;

export type RichV3AnalyticsLeafNode =
  | AreaChartNodeV3
  | RadarChartNodeV3
  | CalendarHeatmapNodeV3
  | WatchProgressBarNodeV3
  | RatingDistributionNodeV3
  | ScatterChartNodeV3
  | TagCloudNodeV3
  | PeriodicReportNodeV3;

export type RichV3LeafNode =
  | DividerNode
  | HeadingNode
  | TextNode
  | ImageNode
  | MediaCollectionNode
  | MediaDetailNode
  | ComparisonTableNodeV3
  | DataTableNode
  | ChartNodeV3
  | TimelineNode
  | ProcessStepsNode
  | PersonProfileNode
  | KnowledgeCardNode
  | StatsNodeV3
  | NavigateNodeV3
  | ScheduleTimelineNodeV3
  | RichV3AnalyticsLeafNode;

export type InteractiveNodeV3 = ChoiceGroupNode | DatePickerNode | ButtonNode;

export type RichV3Node = ContainerNodeV3 | RichV3LeafNode | InteractiveNodeV3;

export interface RichV3RootDocument {
  specVersion: 3;
  root: RichV3Node;
}

// ---------------------------------------------------------------------------
// Parser / validator results
// ---------------------------------------------------------------------------

export interface TextPartV3 {
  kind: "text";
  text: string;
}

export interface RichPartV3 {
  kind: "rich";
  /** 0-based ordinal among valid v3 blocks in the message. */
  blockIndex: number;
  root: RichV3RootDocument;
}

export interface InvalidPartV3 {
  kind: "invalid";
  error: RichErrorCode;
  reason: string;
}

export type RichV3PartItem = TextPartV3 | RichPartV3 | InvalidPartV3;

export interface ValidationV3Ok {
  ok: true;
  root: RichV3RootDocument;
}

export interface ValidationV3Error {
  ok: false;
  error: RichErrorCode;
  reason: string;
}

export type ValidationV3Result = ValidationV3Ok | ValidationV3Error;
