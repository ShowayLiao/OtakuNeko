/**
 * Rich Content Output Protocol v3 — strict fail-closed payload validator.
 *
 * Aligns with RFC-rich-content-v3 (OQ-1..OQ-8) & ADR-0052:
 * - Frozen v2 (`../validate.ts`) stays untouched; unchanged v2 leaf shapes
 *   delegate directly to `validateRichPayload` for byte-for-byte parity.
 * - `Navigate` delegates directly to `parseRestrictedNavIntent` from
 *   `@/lib/navigation/restrictedTargets` (strict `["type", "target", "params"]`,
 *   6 targets, 14 `settings.section` allowlist, zero URLs/labels/generic `id`).
 * - `ScheduleTimeline` enforces 1..14 days, <=20 items/day, <=60 total items,
 *   real calendar dates, and REJECTS `serverVerified` / `timetableLinkLabel`
 *   if present in raw model wire JSON.
 * - Extended analytics (`AreaChart`, `RadarChart`, `CalendarHeatmap`,
 *   `WatchProgressBar`, `RatingDistribution`, `ScatterChart`, `TagCloud`,
 *   `PeriodicReport`) enforce OQ-5 budgets, finite numbers (no NaN/Infinity),
 *   null-not-zero gaps, positive tag weights, and OQ-8 read-only
 *   `PeriodicReport.children` (no nested `PeriodicReport`, `Navigate`, or
 *   interactive controls at any depth inside `PeriodicReport`).
 */

import {
  isRealCalendarDate,
  parseRestrictedNavIntent,
} from "@/lib/navigation/restrictedTargets";

import type {
  CalendarHeatmapDay,
  MetricCardItem,
  MultiSeriesItem,
  RadarDimension,
  RadarSeries,
  RatingBin,
  ScatterPoint,
  ScatterSeries,
  TagCloudItem,
  TimeSeriesPoint,
} from "../analytics/types";
import {
  RICH_ALLOWED_PROPS,
  RICH_BUTTON_ACTIONS,
  RICH_BUTTON_VARIANTS,
  RICH_CHART_KINDS,
  RICH_CHILD_LIMITS,
  RICH_CONTAINER_TYPES,
  RICH_CONTROL_CHARS,
  RICH_COUNTS,
  RICH_FIELD_LIMITS,
  RICH_GAPS,
  RICH_GRID_COLUMNS,
  RICH_HTML_TAG_PATTERN,
  RICH_ID_PATTERN,
  RICH_OPTION_VALUE_PATTERN,
  RICH_PROVIDER_ID_PATTERN,
  RICH_SPLIT_RATIOS,
} from "../schema";
import type {
  ButtonNode,
  ChoiceGroupNode,
  ComparisonTableNode,
  DatePickerNode,
  RichErrorCode,
  RichLeafNode,
} from "../types";
import { utf8Length, validateRichPayload } from "../validate";
import {
  RICH_V3_CHART_ORIENTATIONS,
  RICH_V3_COUNTS,
  RICH_V3_FIELD_LIMITS,
  RICH_V3_LIMITS,
  RICH_V3_PREFIX,
  RICH_V3_REPORT_PERIODS,
  RICH_V3_SCHEDULE_ITEM_STATUSES,
  RICH_V3_SCHEDULE_PROVENANCES,
  RICH_V3_SPEC_VERSION,
  type AreaChartNodeV3,
  type CalendarHeatmapNodeV3,
  type CarouselNodeV3,
  type ChartNodeV3,
  type ChartPointV3,
  type ComparisonTableNodeV3,
  type GridNodeV3,
  type NavigateNodeV3,
  type PeriodicReportNodeV3,
  type RadarChartNodeV3,
  type RatingDistributionNodeV3,
  type RichV3Node,
  type RowNodeV3,
  type ScatterChartNodeV3,
  type ScheduleStripDay,
  type ScheduleStripItem,
  type ScheduleTimelineNodeV3,
  type SplitViewNodeV3,
  type StackNodeV3,
  type StatItemV3,
  type StatsNodeV3,
  type TagCloudNodeV3,
  type ValidationV3Result,
  type WatchProgressBarNodeV3,
} from "./types";

type ControlNode = ChoiceGroupNode | DatePickerNode;

interface WalkError {
  code: RichErrorCode;
  reason: string;
}

interface Walker {
  nodes: number;
  controls: Map<string, ControlNode>;
  buttons: ButtonNode[];
  error: WalkError | null;
}

const DANGEROUS_KEYS = new Set(["__proto__", "constructor", "prototype"]);

const UNCHANGED_V2_LEAF_TYPES = new Set([
  "Divider",
  "Heading",
  "Text",
  "Image",
  "MediaCollection",
  "MediaDetail",
  "DataTable",
  "Timeline",
  "ProcessSteps",
  "PersonProfile",
  "KnowledgeCard",
]);

const FORBIDDEN_IN_PERIODIC_REPORT = new Set([
  "PeriodicReport",
  "Navigate",
  "ChoiceGroup",
  "DatePicker",
  "Button",
]);

const V3_ALLOWED_PROPS: Readonly<Record<string, readonly string[]>> = {
  ...RICH_ALLOWED_PROPS,
  // OQ-6 extensions
  Chart: [
    "type",
    "id",
    "kind",
    "series",
    "title",
    "unit",
    "source",
    "orientation",
    "dateRange",
    "expandable",
  ],
  Stats: ["type", "id", "items", "title", "source", "dateRange"],
  ComparisonTable: ["type", "id", "title", "columns", "rows", "source", "dateRange"],
  // New v3 nodes
  Navigate: ["type", "target", "params"],
  ScheduleTimeline: [
    "type",
    "id",
    "title",
    "provenance",
    "queriedAt",
    "showTimetableLink",
    "days",
  ],
  AreaChart: [
    "type",
    "id",
    "series",
    "title",
    "source",
    "dateRange",
    "unit",
    "expandable",
  ],
  RadarChart: [
    "type",
    "id",
    "dimensions",
    "series",
    "max",
    "title",
    "source",
    "dateRange",
    "unit",
    "expandable",
  ],
  CalendarHeatmap: [
    "type",
    "id",
    "days",
    "title",
    "source",
    "dateRange",
    "unit",
    "expandable",
  ],
  WatchProgressBar: [
    "type",
    "id",
    "label",
    "completed",
    "total",
    "title",
    "source",
    "dateRange",
    "unit",
  ],
  RatingDistribution: [
    "type",
    "id",
    "bins",
    "title",
    "source",
    "dateRange",
    "unit",
    "expandable",
  ],
  ScatterChart: [
    "type",
    "id",
    "series",
    "xLabel",
    "yLabel",
    "xUnit",
    "yUnit",
    "title",
    "source",
    "dateRange",
    "expandable",
  ],
  TagCloud: ["type", "id", "tags", "title", "source", "dateRange", "unit"],
  PeriodicReport: [
    "type",
    "id",
    "period",
    "title",
    "dateRange",
    "source",
    "summary",
    "metrics",
    "missingRanges",
    "children",
  ],
};

const V3_NODE_TYPE_SET = new Set(Object.keys(V3_ALLOWED_PROPS));

function createWalker(): Walker {
  return {
    nodes: 0,
    controls: new Map(),
    buttons: [],
    error: null,
  };
}

function fail(walker: Walker, code: RichErrorCode, reason: string): null {
  if (!walker.error) walker.error = { code, reason };
  return null;
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    return false;
  }
  const proto = Object.getPrototypeOf(value);
  return proto === Object.prototype || proto === null;
}

function unknownProperty(
  walker: Walker,
  object: Record<string, unknown>,
  allowed: readonly string[],
  where: string,
): boolean {
  for (const key of Object.keys(object)) {
    if (DANGEROUS_KEYS.has(key) || !allowed.includes(key)) {
      fail(walker, "field_unknown", `${where} 存在未知字段 "${key}"`);
      return true;
    }
  }
  return false;
}

function checkText(
  walker: Walker,
  raw: unknown,
  max: number,
  where: string,
  required: boolean,
): string | null | undefined {
  if (raw === undefined) {
    if (required) return fail(walker, "field_required", `${where} 为必填项`);
    return undefined;
  }
  if (typeof raw !== "string") {
    return fail(walker, "field_invalid", `${where} 必须是字符串`);
  }
  const value = raw.trim();
  if (!value) {
    return fail(walker, "field_invalid", `${where} 不能为空`);
  }
  if (RICH_CONTROL_CHARS.test(value)) {
    return fail(walker, "field_invalid", `${where} 不得包含控制字符`);
  }
  if (RICH_HTML_TAG_PATTERN.test(value)) {
    return fail(walker, "field_invalid", `${where} 不得包含 HTML 标签`);
  }
  if (value.length > max && Array.from(value).length > max) {
    return fail(walker, "field_invalid", `${where} 超过 ${max} 字符上限`);
  }
  return value;
}

function takeText(
  walker: Walker,
  object: Record<string, unknown>,
  key: string,
  max: number,
  where: string,
  required = false,
): string | undefined | null {
  return checkText(walker, object[key], max, `${where}.${key}`, required);
}

function takeId(
  walker: Walker,
  raw: unknown,
  where: string,
  required: boolean,
): string | null | undefined {
  if (raw === undefined) {
    if (required) return fail(walker, "field_required", `${where} 为必填项`);
    return undefined;
  }
  if (typeof raw !== "string" || !RICH_ID_PATTERN.test(raw)) {
    return fail(walker, "field_invalid", `${where} 必须匹配 ID_PATTERN`);
  }
  return raw;
}

function takeNodeId(
  walker: Walker,
  object: Record<string, unknown>,
  where: string,
): string | undefined | null {
  return takeId(walker, object.id, `${where}.id`, false);
}

function takeEnum<T extends string | number>(
  walker: Walker,
  raw: unknown,
  values: readonly T[],
  where: string,
  required: boolean,
): T | null | undefined {
  if (raw === undefined) {
    if (required) return fail(walker, "field_required", `${where} 为必填项`);
    return undefined;
  }
  if (!values.includes(raw as T)) {
    return fail(walker, "field_invalid", `${where} 的取值不在允许枚举内`);
  }
  return raw as T;
}

function takeNumber(
  walker: Walker,
  raw: unknown,
  where: string,
  options: {
    required: boolean;
    min?: number;
    max?: number;
    greaterThan?: number;
    integer?: boolean;
  },
): number | null | undefined {
  if (raw === undefined) {
    if (options.required) return fail(walker, "field_required", `${where} 为必填项`);
    return undefined;
  }
  if (typeof raw !== "number" || !Number.isFinite(raw)) {
    return fail(walker, "field_invalid", `${where} 必须是有限数字`);
  }
  if (options.integer && !Number.isInteger(raw)) {
    return fail(walker, "field_invalid", `${where} 必须是整数`);
  }
  if (options.greaterThan !== undefined && raw <= options.greaterThan) {
    return fail(walker, "field_invalid", `${where} 必须大于 ${options.greaterThan}`);
  }
  if (options.min !== undefined && raw < options.min) {
    return fail(walker, "field_invalid", `${where} 小于 ${options.min}`);
  }
  if (options.max !== undefined && raw > options.max) {
    return fail(walker, "field_invalid", `${where} 大于 ${options.max}`);
  }
  return raw;
}

function takeNullableNumber(
  walker: Walker,
  raw: unknown,
  where: string,
  options: {
    required: boolean;
    min?: number;
    max?: number;
    greaterThan?: number;
  },
): number | null | undefined {
  if (raw === undefined) {
    if (options.required) {
      fail(walker, "field_required", `${where} 为必填项`);
      return undefined;
    }
    return undefined;
  }
  if (raw === null) return null;
  const num = takeNumber(walker, raw, where, {
    required: true,
    min: options.min,
    max: options.max,
    greaterThan: options.greaterThan,
  });
  if (num === null) return undefined;
  return num;
}

function takeBoolean(
  walker: Walker,
  raw: unknown,
  where: string,
  required: boolean,
): boolean | null | undefined {
  if (raw === undefined) {
    if (required) return fail(walker, "field_required", `${where} 为必填项`);
    return undefined;
  }
  if (typeof raw !== "boolean") {
    return fail(walker, "field_invalid", `${where} 必须是布尔值`);
  }
  return raw;
}

function takeArray(
  walker: Walker,
  raw: unknown,
  where: string,
  options: { required: boolean; min: number; max: number },
): unknown[] | null | undefined {
  if (raw === undefined) {
    if (options.required) return fail(walker, "field_required", `${where} 为必填项`);
    return undefined;
  }
  if (!Array.isArray(raw)) {
    return fail(walker, "field_invalid", `${where} 必须是数组`);
  }
  if (raw.length < options.min) {
    return fail(walker, "field_invalid", `${where} 元素过少`);
  }
  if (raw.length > options.max) {
    return fail(walker, "limit_exceeded", `${where} 元素超过 ${options.max} 个`);
  }
  return raw;
}

function takeRealDate(
  walker: Walker,
  raw: unknown,
  where: string,
  required: boolean,
): string | null | undefined {
  if (raw === undefined) {
    if (required) return fail(walker, "field_required", `${where} 为必填项`);
    return undefined;
  }
  if (typeof raw !== "string" || !isRealCalendarDate(raw)) {
    return fail(walker, "field_invalid", `${where} 不是有效的 YYYY-MM-DD 公历日期`);
  }
  return raw;
}

function takeOptionValue(
  walker: Walker,
  raw: unknown,
  where: string,
): string | null {
  if (typeof raw !== "string" || !RICH_OPTION_VALUE_PATTERN.test(raw)) {
    return fail(walker, "field_invalid", `${where} 必须是字母或数字开头的可见标识`);
  }
  return raw;
}

// ---------------------------------------------------------------------------
// Shared analytics metadata helper
// ---------------------------------------------------------------------------

interface SharedAnalyticsMeta {
  title?: string;
  source?: string;
  dateRange?: string;
  unit?: string;
  expandable?: boolean;
}

function takeAnalyticsMeta(
  walker: Walker,
  raw: Record<string, unknown>,
  where: string,
  options: { allowUnit?: boolean; allowExpandable?: boolean } = {},
): SharedAnalyticsMeta | null {
  const title = takeText(
    walker,
    raw,
    "title",
    RICH_V3_FIELD_LIMITS.analyticsTitle,
    where,
  );
  if (title === null) return null;
  const source = takeText(
    walker,
    raw,
    "source",
    RICH_V3_FIELD_LIMITS.analyticsSource,
    where,
  );
  if (source === null) return null;
  const dateRange = takeText(
    walker,
    raw,
    "dateRange",
    RICH_V3_FIELD_LIMITS.analyticsDateRange,
    where,
  );
  if (dateRange === null) return null;
  const unit = options.allowUnit
    ? takeText(walker, raw, "unit", RICH_V3_FIELD_LIMITS.analyticsUnit, where)
    : undefined;
  if (unit === null) return null;
  const expandable = options.allowExpandable
    ? takeBoolean(walker, raw.expandable, `${where}.expandable`, false)
    : undefined;
  if (expandable === null) return null;
  return {
    ...(title === undefined ? {} : { title }),
    ...(source === undefined ? {} : { source }),
    ...(dateRange === undefined ? {} : { dateRange }),
    ...(unit === undefined ? {} : { unit }),
    ...(expandable === undefined ? {} : { expandable }),
  };
}

// ---------------------------------------------------------------------------
// v3 Node walkers
// ---------------------------------------------------------------------------

function walkNavigate(walker: Walker, raw: Record<string, unknown>): NavigateNodeV3 | null {
  const parsed = parseRestrictedNavIntent(raw);
  if (!parsed.ok) {
    const code: RichErrorCode =
      parsed.code === "extra_field" ? "field_unknown" : "field_invalid";
    return fail(walker, code, `Navigate 校验失败: ${parsed.code}`);
  }
  const resolved = parsed.value;
  const params: Record<string, string> = {};
  if (resolved.kind === "route") {
    if (resolved.section !== undefined) params.section = resolved.section;
    if (resolved.category !== undefined) params.category = resolved.category;
    if (resolved.date !== undefined) params.date = resolved.date;
  }
  return {
    type: "Navigate",
    target: resolved.target,
    ...(Object.keys(params).length > 0 ? { params } : {}),
  };
}

function walkScheduleTimeline(
  walker: Walker,
  raw: Record<string, unknown>,
  base: { id?: string },
): ScheduleTimelineNodeV3 | null {
  const where = "ScheduleTimeline";
  const title = takeText(walker, raw, "title", RICH_V3_FIELD_LIMITS.scheduleTitle, where);
  if (title === null) return null;
  const provenance = takeEnum(
    walker,
    raw.provenance,
    RICH_V3_SCHEDULE_PROVENANCES,
    `${where}.provenance`,
    true,
  );
  if (provenance === null || provenance === undefined) return null;
  const queriedAt = takeText(
    walker,
    raw,
    "queriedAt",
    RICH_V3_FIELD_LIMITS.scheduleQueriedAt,
    where,
  );
  if (queriedAt === null) return null;
  const showTimetableLink = takeBoolean(
    walker,
    raw.showTimetableLink,
    `${where}.showTimetableLink`,
    false,
  );
  if (showTimetableLink === null) return null;

  const daysRaw = takeArray(walker, raw.days, `${where}.days`, {
    required: true,
    min: 1,
    max: RICH_V3_COUNTS.maxScheduleDays,
  });
  if (!daysRaw) return null;

  let totalItems = 0;
  const days: ScheduleStripDay[] = [];
  for (let d = 0; d < daysRaw.length; d += 1) {
    const dayWhere = `${where}.days[${d}]`;
    const dayRaw = daysRaw[d];
    if (!isPlainObject(dayRaw)) {
      return fail(walker, "field_invalid", `${dayWhere} 必须是对象`);
    }
    if (unknownProperty(walker, dayRaw, ["date", "label", "items"], dayWhere)) {
      return null;
    }
    const date = takeRealDate(walker, dayRaw.date, `${dayWhere}.date`, true);
    if (!date) return null;
    const label = takeText(
      walker,
      dayRaw,
      "label",
      RICH_V3_FIELD_LIMITS.scheduleDayLabel,
      dayWhere,
    );
    if (label === null) return null;
    const itemsRaw = takeArray(walker, dayRaw.items, `${dayWhere}.items`, {
      required: true,
      min: 0,
      max: RICH_V3_COUNTS.maxScheduleItemsPerDay,
    });
    if (!itemsRaw) return null;

    totalItems += itemsRaw.length;
    if (totalItems > RICH_V3_COUNTS.maxScheduleTotalItems) {
      return fail(
        walker,
        "limit_exceeded",
        `${where} 总条目数超过 ${RICH_V3_COUNTS.maxScheduleTotalItems} 上限`,
      );
    }

    const items: ScheduleStripItem[] = [];
    for (let i = 0; i < itemsRaw.length; i += 1) {
      const itemWhere = `${dayWhere}.items[${i}]`;
      const itemRaw = itemsRaw[i];
      if (!isPlainObject(itemRaw)) {
        return fail(walker, "field_invalid", `${itemWhere} 必须是对象`);
      }
      if (
        unknownProperty(
          walker,
          itemRaw,
          ["id", "date", "timeSlot", "title", "episode", "durationMinutes", "status", "note"],
          itemWhere,
        )
      ) {
        return null;
      }
      let itemId: string | undefined;
      if (itemRaw.id !== undefined) {
        if (
          typeof itemRaw.id !== "string" ||
          !RICH_PROVIDER_ID_PATTERN.test(itemRaw.id.trim())
        ) {
          return fail(walker, "field_invalid", `${itemWhere}.id 必须是可见 ASCII 标识`);
        }
        itemId = itemRaw.id.trim();
      }
      const itemDate = takeRealDate(walker, itemRaw.date, `${itemWhere}.date`, false);
      if (itemDate === null) return null;
      const timeSlot = takeText(
        walker,
        itemRaw,
        "timeSlot",
        RICH_V3_FIELD_LIMITS.scheduleTimeSlot,
        itemWhere,
      );
      if (timeSlot === null) return null;
      const itemTitle = takeText(
        walker,
        itemRaw,
        "title",
        RICH_V3_FIELD_LIMITS.scheduleItemTitle,
        itemWhere,
        true,
      );
      if (itemTitle == null) return null;
      const episode = takeText(
        walker,
        itemRaw,
        "episode",
        RICH_V3_FIELD_LIMITS.scheduleEpisode,
        itemWhere,
      );
      if (episode === null) return null;
      const durationMinutes = takeNumber(
        walker,
        itemRaw.durationMinutes,
        `${itemWhere}.durationMinutes`,
        {
          required: false,
          min: RICH_V3_FIELD_LIMITS.scheduleMinDurationMinutes,
          max: RICH_V3_FIELD_LIMITS.scheduleMaxDurationMinutes,
        },
      );
      if (durationMinutes === null) return null;
      const status = takeEnum(
        walker,
        itemRaw.status,
        RICH_V3_SCHEDULE_ITEM_STATUSES,
        `${itemWhere}.status`,
        false,
      );
      if (status === null) return null;
      const note = takeText(
        walker,
        itemRaw,
        "note",
        RICH_V3_FIELD_LIMITS.scheduleNote,
        itemWhere,
      );
      if (note === null) return null;

      items.push({
        title: itemTitle,
        ...(itemId === undefined ? {} : { id: itemId }),
        ...(itemDate === undefined ? {} : { date: itemDate }),
        ...(timeSlot === undefined ? {} : { timeSlot }),
        ...(episode === undefined ? {} : { episode }),
        ...(durationMinutes === undefined ? {} : { durationMinutes }),
        ...(status === undefined ? {} : { status }),
        ...(note === undefined ? {} : { note }),
      });
    }

    days.push({
      date,
      ...(label === undefined ? {} : { label }),
      items,
    });
  }

  return {
    type: "ScheduleTimeline",
    provenance,
    days,
    ...(title === undefined ? {} : { title }),
    ...(queriedAt === undefined ? {} : { queriedAt }),
    ...(showTimetableLink === undefined ? {} : { showTimetableLink }),
    ...base,
  };
}

function walkChartV3(
  walker: Walker,
  raw: Record<string, unknown>,
  base: { id?: string },
): ChartNodeV3 | null {
  const where = "Chart";
  const kind = takeEnum(walker, raw.kind, RICH_CHART_KINDS, `${where}.kind`, true);
  if (kind === null || kind === undefined) return null;
  const orientation = takeEnum(
    walker,
    raw.orientation,
    RICH_V3_CHART_ORIENTATIONS,
    `${where}.orientation`,
    false,
  );
  if (orientation === null) return null;
  const meta = takeAnalyticsMeta(walker, raw, where, {
    allowUnit: true,
    allowExpandable: true,
  });
  if (!meta) return null;

  const seriesRaw = takeArray(walker, raw.series, `${where}.series`, {
    required: true,
    min: 1,
    max: RICH_COUNTS.maxChartPoints,
  });
  if (!seriesRaw) return null;

  const series: ChartPointV3[] = [];
  for (let index = 0; index < seriesRaw.length; index += 1) {
    const pointWhere = `${where}.series[${index}]`;
    const pointRaw = seriesRaw[index];
    if (!isPlainObject(pointRaw)) {
      return fail(walker, "field_invalid", `${pointWhere} 必须是对象`);
    }
    if (unknownProperty(walker, pointRaw, ["label", "value"], pointWhere)) return null;
    const label = takeText(
      walker,
      pointRaw,
      "label",
      RICH_FIELD_LIMITS.chartLabel,
      pointWhere,
      true,
    );
    if (label == null) return null;
    if (kind === "line") {
      const value = takeNullableNumber(walker, pointRaw.value, `${pointWhere}.value`, {
        required: true,
      });
      if (walker.error) return null;
      series.push({ label, value: value ?? null });
    } else {
      const value = takeNumber(walker, pointRaw.value, `${pointWhere}.value`, {
        required: true,
      });
      if (value == null) return null;
      series.push({ label, value });
    }
  }

  return {
    type: "Chart",
    kind,
    series,
    ...(orientation === undefined ? {} : { orientation }),
    ...meta,
    ...base,
  };
}

function walkMetricItem(
  walker: Walker,
  raw: unknown,
  where: string,
): MetricCardItem | null {
  if (!isPlainObject(raw)) {
    return fail(walker, "field_invalid", `${where} 必须是对象`);
  }
  if (unknownProperty(walker, raw, ["label", "value", "unit", "delta"], where)) {
    return null;
  }
  const label = takeText(
    walker,
    raw,
    "label",
    RICH_V3_FIELD_LIMITS.metricLabel,
    where,
    true,
  );
  if (label == null) return null;

  let value: string | number;
  if (raw.value === undefined) {
    return fail(walker, "field_required", `${where}.value 为必填项`);
  }
  if (typeof raw.value === "number") {
    if (!Number.isFinite(raw.value)) {
      return fail(walker, "field_invalid", `${where}.value 必须是有限数字`);
    }
    value = raw.value;
  } else {
    const textValue = takeText(
      walker,
      raw,
      "value",
      RICH_V3_FIELD_LIMITS.metricValue,
      where,
      true,
    );
    if (textValue == null) return null;
    value = textValue;
  }

  const unit = takeText(walker, raw, "unit", RICH_V3_FIELD_LIMITS.metricUnit, where);
  if (unit === null) return null;
  const delta = takeText(walker, raw, "delta", RICH_V3_FIELD_LIMITS.metricDelta, where);
  if (delta === null) return null;

  return {
    label,
    value,
    ...(unit === undefined ? {} : { unit }),
    ...(delta === undefined ? {} : { delta }),
  };
}

function walkStatsV3(
  walker: Walker,
  raw: Record<string, unknown>,
  base: { id?: string },
): StatsNodeV3 | null {
  const where = "Stats";
  const meta = takeAnalyticsMeta(walker, raw, where);
  if (!meta) return null;
  const itemsRaw = takeArray(walker, raw.items, `${where}.items`, {
    required: true,
    min: 1,
    max: RICH_COUNTS.maxStats,
  });
  if (!itemsRaw) return null;

  const items: StatItemV3[] = [];
  for (let i = 0; i < itemsRaw.length; i += 1) {
    const item = walkMetricItem(walker, itemsRaw[i], `${where}.items[${i}]`);
    if (!item) return null;
    items.push(item);
  }

  return {
    type: "Stats",
    items,
    ...meta,
    ...base,
  };
}

function walkComparisonTableV3(
  walker: Walker,
  raw: Record<string, unknown>,
): ComparisonTableNodeV3 | null {
  const where = "ComparisonTable";
  const source = takeText(
    walker,
    raw,
    "source",
    RICH_V3_FIELD_LIMITS.analyticsSource,
    where,
  );
  if (source === null) return null;
  const dateRange = takeText(
    walker,
    raw,
    "dateRange",
    RICH_V3_FIELD_LIMITS.analyticsDateRange,
    where,
  );
  if (dateRange === null) return null;

  const v2Raw: Record<string, unknown> = { ...raw };
  delete v2Raw.source;
  delete v2Raw.dateRange;
  const v2Result = validateRichPayload({ specVersion: 2, root: v2Raw });
  if (!v2Result.ok) {
    return fail(walker, v2Result.error, v2Result.reason);
  }
  const core = v2Result.root.root as ComparisonTableNode;
  return {
    ...core,
    ...(source === undefined ? {} : { source }),
    ...(dateRange === undefined ? {} : { dateRange }),
  };
}

function walkAreaChart(
  walker: Walker,
  raw: Record<string, unknown>,
  base: { id?: string },
): AreaChartNodeV3 | null {
  const where = "AreaChart";
  const meta = takeAnalyticsMeta(walker, raw, where, {
    allowUnit: true,
    allowExpandable: true,
  });
  if (!meta) return null;
  const seriesRaw = takeArray(walker, raw.series, `${where}.series`, {
    required: true,
    min: 1,
    max: RICH_V3_COUNTS.maxAreaSeries,
  });
  if (!seriesRaw) return null;

  const usedKeys = new Set<string>();
  const series: MultiSeriesItem[] = [];
  for (let s = 0; s < seriesRaw.length; s += 1) {
    const itemWhere = `${where}.series[${s}]`;
    const itemRaw = seriesRaw[s];
    if (!isPlainObject(itemRaw)) {
      return fail(walker, "field_invalid", `${itemWhere} 必须是对象`);
    }
    if (unknownProperty(walker, itemRaw, ["key", "label", "points"], itemWhere)) {
      return null;
    }
    const key = takeId(walker, itemRaw.key, `${itemWhere}.key`, true);
    if (!key) return null;
    if (usedKeys.has(key)) {
      return fail(walker, "field_invalid", `${itemWhere}.key 重复`);
    }
    usedKeys.add(key);
    const label = takeText(
      walker,
      itemRaw,
      "label",
      RICH_V3_FIELD_LIMITS.seriesLabel,
      itemWhere,
      true,
    );
    if (label == null) return null;

    const pointsRaw = takeArray(walker, itemRaw.points, `${itemWhere}.points`, {
      required: true,
      min: 1,
      max: RICH_V3_COUNTS.maxAreaPointsPerSeries,
    });
    if (!pointsRaw) return null;

    const points: TimeSeriesPoint[] = [];
    for (let p = 0; p < pointsRaw.length; p += 1) {
      const ptWhere = `${itemWhere}.points[${p}]`;
      const ptRaw = pointsRaw[p];
      if (!isPlainObject(ptRaw)) {
        return fail(walker, "field_invalid", `${ptWhere} 必须是对象`);
      }
      if (unknownProperty(walker, ptRaw, ["label", "value"], ptWhere)) return null;
      const ptLabel = takeText(
        walker,
        ptRaw,
        "label",
        RICH_V3_FIELD_LIMITS.seriesLabel,
        ptWhere,
        true,
      );
      if (ptLabel == null) return null;
      const value = takeNullableNumber(walker, ptRaw.value, `${ptWhere}.value`, {
        required: true,
      });
      if (walker.error) return null;
      points.push({ label: ptLabel, value: value ?? null });
    }
    series.push({ key, label, points });
  }

  return {
    type: "AreaChart",
    series,
    ...meta,
    ...base,
  };
}

function walkRadarChart(
  walker: Walker,
  raw: Record<string, unknown>,
  base: { id?: string },
): RadarChartNodeV3 | null {
  const where = "RadarChart";
  const meta = takeAnalyticsMeta(walker, raw, where, {
    allowUnit: true,
    allowExpandable: true,
  });
  if (!meta) return null;
  const max = takeNumber(walker, raw.max, `${where}.max`, {
    required: false,
    greaterThan: 0,
  });
  if (max === null) return null;

  const dimsRaw = takeArray(walker, raw.dimensions, `${where}.dimensions`, {
    required: true,
    min: RICH_V3_COUNTS.minRadarDimensions,
    max: RICH_V3_COUNTS.maxRadarDimensions,
  });
  if (!dimsRaw) return null;

  const dimKeys = new Set<string>();
  const dimensions: RadarDimension[] = [];
  for (let d = 0; d < dimsRaw.length; d += 1) {
    const dimWhere = `${where}.dimensions[${d}]`;
    const dimRaw = dimsRaw[d];
    if (!isPlainObject(dimRaw)) {
      return fail(walker, "field_invalid", `${dimWhere} 必须是对象`);
    }
    if (unknownProperty(walker, dimRaw, ["key", "label"], dimWhere)) return null;
    const key = takeId(walker, dimRaw.key, `${dimWhere}.key`, true);
    if (!key) return null;
    if (dimKeys.has(key)) {
      return fail(walker, "field_invalid", `${dimWhere}.key 重复`);
    }
    dimKeys.add(key);
    const label = takeText(
      walker,
      dimRaw,
      "label",
      RICH_V3_FIELD_LIMITS.seriesLabel,
      dimWhere,
      true,
    );
    if (label == null) return null;
    dimensions.push({ key, label });
  }

  const seriesRaw = takeArray(walker, raw.series, `${where}.series`, {
    required: true,
    min: 1,
    max: RICH_V3_COUNTS.maxRadarSeries,
  });
  if (!seriesRaw) return null;

  const seriesKeys = new Set<string>();
  const series: RadarSeries[] = [];
  for (let s = 0; s < seriesRaw.length; s += 1) {
    const sWhere = `${where}.series[${s}]`;
    const sRaw = seriesRaw[s];
    if (!isPlainObject(sRaw)) {
      return fail(walker, "field_invalid", `${sWhere} 必须是对象`);
    }
    if (unknownProperty(walker, sRaw, ["key", "label", "values"], sWhere)) return null;
    const key = takeId(walker, sRaw.key, `${sWhere}.key`, true);
    if (!key) return null;
    if (seriesKeys.has(key)) {
      return fail(walker, "field_invalid", `${sWhere}.key 重复`);
    }
    seriesKeys.add(key);
    const label = takeText(
      walker,
      sRaw,
      "label",
      RICH_V3_FIELD_LIMITS.seriesLabel,
      sWhere,
      true,
    );
    if (label == null) return null;

    const valuesRaw = sRaw.values;
    if (!isPlainObject(valuesRaw)) {
      return fail(walker, "field_invalid", `${sWhere}.values 必须是对象`);
    }
    const values: Record<string, number | null> = {};
    for (const vKey of Object.keys(valuesRaw)) {
      if (DANGEROUS_KEYS.has(vKey) || !dimKeys.has(vKey)) {
        return fail(
          walker,
          "field_unknown",
          `${sWhere}.values 包含未定义维度键 "${vKey}"`,
        );
      }
      const val = takeNullableNumber(
        walker,
        valuesRaw[vKey],
        `${sWhere}.values.${vKey}`,
        { required: true, min: 0 },
      );
      if (walker.error) return null;
      values[vKey] = val ?? null;
    }
    series.push({ key, label, values });
  }

  return {
    type: "RadarChart",
    dimensions,
    series,
    ...(max === undefined ? {} : { max }),
    ...meta,
    ...base,
  };
}

function walkCalendarHeatmap(
  walker: Walker,
  raw: Record<string, unknown>,
  base: { id?: string },
): CalendarHeatmapNodeV3 | null {
  const where = "CalendarHeatmap";
  const meta = takeAnalyticsMeta(walker, raw, where, {
    allowUnit: true,
    allowExpandable: true,
  });
  if (!meta) return null;
  const daysRaw = takeArray(walker, raw.days, `${where}.days`, {
    required: true,
    min: 1,
    max: RICH_V3_COUNTS.maxHeatmapDays,
  });
  if (!daysRaw) return null;

  const seenDates = new Set<string>();
  const days: CalendarHeatmapDay[] = [];
  for (let i = 0; i < daysRaw.length; i += 1) {
    const dayWhere = `${where}.days[${i}]`;
    const dayRaw = daysRaw[i];
    if (!isPlainObject(dayRaw)) {
      return fail(walker, "field_invalid", `${dayWhere} 必须是对象`);
    }
    if (unknownProperty(walker, dayRaw, ["date", "count"], dayWhere)) return null;
    const date = takeRealDate(walker, dayRaw.date, `${dayWhere}.date`, true);
    if (!date) return null;
    if (seenDates.has(date)) {
      return fail(walker, "field_invalid", `${dayWhere}.date 重复 "${date}"`);
    }
    seenDates.add(date);
    const count = takeNullableNumber(walker, dayRaw.count, `${dayWhere}.count`, {
      required: true,
      min: 0,
    });
    if (walker.error) return null;
    days.push({ date, count: count ?? null });
  }

  return {
    type: "CalendarHeatmap",
    days,
    ...meta,
    ...base,
  };
}

function walkWatchProgressBar(
  walker: Walker,
  raw: Record<string, unknown>,
  base: { id?: string },
): WatchProgressBarNodeV3 | null {
  const where = "WatchProgressBar";
  const meta = takeAnalyticsMeta(walker, raw, where, { allowUnit: true });
  if (!meta) return null;
  const label = takeText(
    walker,
    raw,
    "label",
    RICH_V3_FIELD_LIMITS.progressLabel,
    where,
    true,
  );
  if (label == null) return null;
  const completed = takeNumber(walker, raw.completed, `${where}.completed`, {
    required: true,
    min: 0,
  });
  if (completed == null) return null;
  const total = takeNullableNumber(walker, raw.total, `${where}.total`, {
    required: false,
    greaterThan: 0,
  });
  if (walker.error) return null;

  return {
    type: "WatchProgressBar",
    label,
    completed,
    ...(total === undefined ? {} : { total }),
    ...meta,
    ...base,
  };
}

function walkRatingDistribution(
  walker: Walker,
  raw: Record<string, unknown>,
  base: { id?: string },
): RatingDistributionNodeV3 | null {
  const where = "RatingDistribution";
  const meta = takeAnalyticsMeta(walker, raw, where, {
    allowUnit: true,
    allowExpandable: true,
  });
  if (!meta) return null;
  const binsRaw = takeArray(walker, raw.bins, `${where}.bins`, {
    required: true,
    min: 1,
    max: RICH_V3_COUNTS.maxRatingBins,
  });
  if (!binsRaw) return null;

  const bins: RatingBin[] = [];
  for (let i = 0; i < binsRaw.length; i += 1) {
    const binWhere = `${where}.bins[${i}]`;
    const binRaw = binsRaw[i];
    if (!isPlainObject(binRaw)) {
      return fail(walker, "field_invalid", `${binWhere} 必须是对象`);
    }
    if (unknownProperty(walker, binRaw, ["range", "count", "min", "max"], binWhere)) {
      return null;
    }
    const range = takeText(
      walker,
      binRaw,
      "range",
      RICH_V3_FIELD_LIMITS.ratingBinRange,
      binWhere,
      true,
    );
    if (range == null) return null;
    const count = takeNumber(walker, binRaw.count, `${binWhere}.count`, {
      required: true,
      min: 0,
    });
    if (count == null) return null;
    const min = takeNumber(walker, binRaw.min, `${binWhere}.min`, {
      required: false,
    });
    if (min === null) return null;
    const max = takeNumber(walker, binRaw.max, `${binWhere}.max`, {
      required: false,
    });
    if (max === null) return null;
    if (min !== undefined && max !== undefined && min > max) {
      return fail(walker, "field_invalid", `${binWhere}.min 大于 max`);
    }
    bins.push({
      range,
      count,
      ...(min === undefined ? {} : { min }),
      ...(max === undefined ? {} : { max }),
    });
  }

  return {
    type: "RatingDistribution",
    bins,
    ...meta,
    ...base,
  };
}

function walkScatterChart(
  walker: Walker,
  raw: Record<string, unknown>,
  base: { id?: string },
): ScatterChartNodeV3 | null {
  const where = "ScatterChart";
  const meta = takeAnalyticsMeta(walker, raw, where, { allowExpandable: true });
  if (!meta) return null;
  const xLabel = takeText(
    walker,
    raw,
    "xLabel",
    RICH_V3_FIELD_LIMITS.scatterAxisLabel,
    where,
    true,
  );
  if (xLabel == null) return null;
  const yLabel = takeText(
    walker,
    raw,
    "yLabel",
    RICH_V3_FIELD_LIMITS.scatterAxisLabel,
    where,
    true,
  );
  if (yLabel == null) return null;
  const xUnit = takeText(
    walker,
    raw,
    "xUnit",
    RICH_V3_FIELD_LIMITS.analyticsUnit,
    where,
  );
  if (xUnit === null) return null;
  const yUnit = takeText(
    walker,
    raw,
    "yUnit",
    RICH_V3_FIELD_LIMITS.analyticsUnit,
    where,
  );
  if (yUnit === null) return null;

  const seriesRaw = takeArray(walker, raw.series, `${where}.series`, {
    required: true,
    min: 1,
    max: RICH_V3_COUNTS.maxScatterSeries,
  });
  if (!seriesRaw) return null;

  const usedKeys = new Set<string>();
  let totalPoints = 0;
  const series: ScatterSeries[] = [];
  for (let s = 0; s < seriesRaw.length; s += 1) {
    const sWhere = `${where}.series[${s}]`;
    const sRaw = seriesRaw[s];
    if (!isPlainObject(sRaw)) {
      return fail(walker, "field_invalid", `${sWhere} 必须是对象`);
    }
    if (unknownProperty(walker, sRaw, ["key", "label", "points"], sWhere)) return null;
    const key = takeId(walker, sRaw.key, `${sWhere}.key`, true);
    if (!key) return null;
    if (usedKeys.has(key)) {
      return fail(walker, "field_invalid", `${sWhere}.key 重复`);
    }
    usedKeys.add(key);
    const label = takeText(
      walker,
      sRaw,
      "label",
      RICH_V3_FIELD_LIMITS.seriesLabel,
      sWhere,
      true,
    );
    if (label == null) return null;
    const pointsRaw = takeArray(walker, sRaw.points, `${sWhere}.points`, {
      required: true,
      min: 1,
      max: RICH_V3_COUNTS.maxScatterPointsPerSeries,
    });
    if (!pointsRaw) return null;
    totalPoints += pointsRaw.length;
    if (totalPoints > RICH_V3_COUNTS.maxScatterTotalPoints) {
      return fail(
        walker,
        "limit_exceeded",
        `${where} 总散点数超过 ${RICH_V3_COUNTS.maxScatterTotalPoints} 上限`,
      );
    }

    const points: ScatterPoint[] = [];
    for (let p = 0; p < pointsRaw.length; p += 1) {
      const ptWhere = `${sWhere}.points[${p}]`;
      const ptRaw = pointsRaw[p];
      if (!isPlainObject(ptRaw)) {
        return fail(walker, "field_invalid", `${ptWhere} 必须是对象`);
      }
      if (unknownProperty(walker, ptRaw, ["x", "y", "label"], ptWhere)) return null;
      const x = takeNumber(walker, ptRaw.x, `${ptWhere}.x`, { required: true });
      if (x == null) return null;
      const y = takeNumber(walker, ptRaw.y, `${ptWhere}.y`, { required: true });
      if (y == null) return null;
      const ptLabel = takeText(
        walker,
        ptRaw,
        "label",
        RICH_V3_FIELD_LIMITS.scatterPointLabel,
        ptWhere,
      );
      if (ptLabel === null) return null;
      points.push({ x, y, ...(ptLabel === undefined ? {} : { label: ptLabel }) });
    }
    series.push({ key, label, points });
  }

  return {
    type: "ScatterChart",
    series,
    xLabel,
    yLabel,
    ...(xUnit === undefined ? {} : { xUnit }),
    ...(yUnit === undefined ? {} : { yUnit }),
    ...meta,
    ...base,
  };
}

function walkTagCloud(
  walker: Walker,
  raw: Record<string, unknown>,
  base: { id?: string },
): TagCloudNodeV3 | null {
  const where = "TagCloud";
  const meta = takeAnalyticsMeta(walker, raw, where, { allowUnit: true });
  if (!meta) return null;
  const tagsRaw = takeArray(walker, raw.tags, `${where}.tags`, {
    required: true,
    min: 1,
    max: RICH_V3_COUNTS.maxTags,
  });
  if (!tagsRaw) return null;

  const tags: TagCloudItem[] = [];
  for (let i = 0; i < tagsRaw.length; i += 1) {
    const tagWhere = `${where}.tags[${i}]`;
    const tagRaw = tagsRaw[i];
    if (!isPlainObject(tagRaw)) {
      return fail(walker, "field_invalid", `${tagWhere} 必须是对象`);
    }
    if (unknownProperty(walker, tagRaw, ["label", "weight"], tagWhere)) return null;
    const label = takeText(
      walker,
      tagRaw,
      "label",
      RICH_V3_FIELD_LIMITS.tagLabel,
      tagWhere,
      true,
    );
    if (label == null) return null;
    const weight = takeNumber(walker, tagRaw.weight, `${tagWhere}.weight`, {
      required: true,
      greaterThan: 0,
    });
    if (weight == null) return null;
    tags.push({ label, weight });
  }

  return {
    type: "TagCloud",
    tags,
    ...meta,
    ...base,
  };
}

function walkPeriodicReport(
  walker: Walker,
  raw: Record<string, unknown>,
  depth: number,
  base: { id?: string },
): PeriodicReportNodeV3 | null {
  const where = "PeriodicReport";
  const period = takeEnum(
    walker,
    raw.period,
    RICH_V3_REPORT_PERIODS,
    `${where}.period`,
    true,
  );
  if (period === null || period === undefined) return null;
  const title = takeText(
    walker,
    raw,
    "title",
    RICH_V3_FIELD_LIMITS.analyticsTitle,
    where,
    true,
  );
  if (title == null) return null;
  const dateRange = takeText(
    walker,
    raw,
    "dateRange",
    RICH_V3_FIELD_LIMITS.analyticsDateRange,
    where,
    true,
  );
  if (dateRange == null) return null;
  const source = takeText(
    walker,
    raw,
    "source",
    RICH_V3_FIELD_LIMITS.analyticsSource,
    where,
    true,
  );
  if (source == null) return null;
  const summary = takeText(
    walker,
    raw,
    "summary",
    RICH_V3_FIELD_LIMITS.reportSummary,
    where,
  );
  if (summary === null) return null;

  let metrics: MetricCardItem[] | undefined;
  const metricsRaw = takeArray(walker, raw.metrics, `${where}.metrics`, {
    required: false,
    min: 0,
    max: RICH_V3_COUNTS.maxReportMetrics,
  });
  if (metricsRaw === null) return null;
  if (metricsRaw !== undefined) {
    metrics = [];
    for (let i = 0; i < metricsRaw.length; i += 1) {
      const item = walkMetricItem(walker, metricsRaw[i], `${where}.metrics[${i}]`);
      if (!item) return null;
      metrics.push(item);
    }
  }

  let missingRanges: string[] | undefined;
  const missingRaw = takeArray(walker, raw.missingRanges, `${where}.missingRanges`, {
    required: false,
    min: 0,
    max: RICH_V3_COUNTS.maxReportMissingRanges,
  });
  if (missingRaw === null) return null;
  if (missingRaw !== undefined) {
    missingRanges = [];
    for (let i = 0; i < missingRaw.length; i += 1) {
      const entry = checkText(
        walker,
        missingRaw[i],
        RICH_V3_FIELD_LIMITS.reportMissingRange,
        `${where}.missingRanges[${i}]`,
        true,
      );
      if (entry == null) return null;
      missingRanges.push(entry);
    }
  }

  let children: RichV3Node[] | undefined;
  const childrenRaw = takeArray(walker, raw.children, `${where}.children`, {
    required: false,
    min: 0,
    max: RICH_V3_COUNTS.maxReportChildren,
  });
  if (childrenRaw === null) return null;
  if (childrenRaw !== undefined) {
    children = [];
    for (const childRaw of childrenRaw) {
      const child = walkNodeV3(walker, childRaw, depth + 1, true);
      if (!child) return null;
      children.push(child);
    }
  }

  return {
    type: "PeriodicReport",
    period,
    title,
    dateRange,
    source,
    ...(summary === undefined ? {} : { summary }),
    ...(metrics === undefined ? {} : { metrics }),
    ...(missingRanges === undefined ? {} : { missingRanges }),
    ...(children === undefined ? {} : { children }),
    ...base,
  };
}

function walkButtonV3(walker: Walker, raw: Record<string, unknown>): ButtonNode | null {
  const where = "Button";
  const label = takeText(walker, raw, "label", RICH_FIELD_LIMITS.buttonLabel, where, true);
  if (label == null) return null;
  const action = takeEnum(
    walker,
    raw.action,
    RICH_BUTTON_ACTIONS,
    `${where}.action`,
    true,
  );
  if (action === null || action === undefined) return null;
  const sourcesRaw = takeArray(walker, raw.sources, `${where}.sources`, {
    required: true,
    min: 1,
    max: RICH_V3_LIMITS.maxSources,
  });
  if (!sourcesRaw) return null;
  const sources: string[] = [];
  for (const item of sourcesRaw) {
    const id = takeOptionValue(walker, item, `${where}.sources[]`);
    if (!id) return null;
    if (sources.includes(id)) {
      return fail(walker, "field_invalid", `${where}.sources 存在重复 id`);
    }
    sources.push(id);
  }
  const variant = takeEnum(
    walker,
    raw.variant,
    RICH_BUTTON_VARIANTS,
    `${where}.variant`,
    false,
  );
  if (variant === null) return null;
  const node: ButtonNode = {
    type: "Button",
    label,
    action,
    sources,
    ...(variant === undefined ? {} : { variant }),
  };
  walker.buttons.push(node);
  return node;
}

function walkContainerV3(
  walker: Walker,
  type: string,
  raw: Record<string, unknown>,
  depth: number,
  inPeriodicReport: boolean,
): RichV3Node | null {
  const id = takeNodeId(walker, raw, type);
  if (id === null) return null;
  const gap = takeEnum(walker, raw.gap, RICH_GAPS, `${type}.gap`, false);
  if (gap === null) return null;

  const childrenRaw = raw.children;
  if (childrenRaw === undefined) {
    return fail(walker, "field_required", `${type}.children 为必填项`);
  }
  if (!Array.isArray(childrenRaw)) {
    return fail(walker, "field_invalid", `${type}.children 必须是数组`);
  }
  if (childrenRaw.length === 0) {
    return fail(walker, "field_invalid", `${type}.children 不能为空`);
  }
  if (type === "SplitView") {
    if (childrenRaw.length !== 2) {
      return fail(walker, "field_invalid", "SplitView.children 必须恰好 2 个");
    }
  } else if (childrenRaw.length > (RICH_CHILD_LIMITS[type] ?? RICH_V3_LIMITS.maxChildren)) {
    return fail(
      walker,
      "limit_exceeded",
      `${type}.children 超过 ${RICH_CHILD_LIMITS[type] ?? RICH_V3_LIMITS.maxChildren} 个上限`,
    );
  }

  const children: RichV3Node[] = [];
  for (const child of childrenRaw) {
    const parsed = walkNodeV3(walker, child, depth + 1, inPeriodicReport);
    if (!parsed) return null;
    children.push(parsed);
  }

  const base = {
    ...(id === undefined ? {} : { id }),
    ...(gap === undefined ? {} : { gap }),
  };

  switch (type) {
    case "Stack":
      return { type: "Stack", ...base, children } as StackNodeV3;
    case "Row":
      return { type: "Row", ...base, children } as RowNodeV3;
    case "Grid": {
      const columns = takeEnum(
        walker,
        raw.columns,
        RICH_GRID_COLUMNS,
        "Grid.columns",
        false,
      );
      if (columns === null) return null;
      return {
        type: "Grid",
        ...base,
        ...(columns === undefined ? {} : { columns }),
        children,
      } as GridNodeV3;
    }
    case "Carousel": {
      const label = takeText(
        walker,
        raw,
        "label",
        RICH_FIELD_LIMITS.carouselLabel,
        "Carousel",
      );
      if (label === null) return null;
      return {
        type: "Carousel",
        ...base,
        ...(label === undefined ? {} : { label }),
        children,
      } as CarouselNodeV3;
    }
    case "SplitView": {
      const ratio = takeEnum(
        walker,
        raw.ratio,
        RICH_SPLIT_RATIOS,
        "SplitView.ratio",
        false,
      );
      if (ratio === null) return null;
      return {
        type: "SplitView",
        ...base,
        ...(ratio === undefined ? {} : { ratio }),
        children: children as [RichV3Node, RichV3Node],
      } as SplitViewNodeV3;
    }
    default:
      return fail(walker, "unknown_type", `未知容器类型 "${type}"`);
  }
}

function walkNodeV3(
  walker: Walker,
  raw: unknown,
  depth: number,
  inPeriodicReport: boolean,
): RichV3Node | null {
  if (!isPlainObject(raw)) {
    return fail(walker, "field_invalid", "节点必须是对象");
  }
  const type = raw.type;
  if (typeof type !== "string" || !V3_NODE_TYPE_SET.has(type)) {
    return fail(walker, "unknown_type", `未知节点类型 "${String(type)}"`);
  }
  const allowed = V3_ALLOWED_PROPS[type] ?? ["type"];
  if (unknownProperty(walker, raw, allowed, type)) return null;

  if (inPeriodicReport && FORBIDDEN_IN_PERIODIC_REPORT.has(type)) {
    return fail(
      walker,
      "field_invalid",
      `PeriodicReport.children 不允许嵌套 "${type}"`,
    );
  }

  if (depth > RICH_V3_LIMITS.maxDepth) {
    return fail(walker, "depth_exceeded", `嵌套超过 ${RICH_V3_LIMITS.maxDepth} 层`);
  }
  walker.nodes += 1;
  if (walker.nodes > RICH_V3_LIMITS.maxNodes) {
    return fail(walker, "limit_exceeded", `单块节点数超过 ${RICH_V3_LIMITS.maxNodes}`);
  }

  if ((RICH_CONTAINER_TYPES as readonly string[]).includes(type)) {
    return walkContainerV3(walker, type, raw, depth, inPeriodicReport);
  }

  if (type === "Navigate") {
    return walkNavigate(walker, raw);
  }

  if (type === "ChoiceGroup" || type === "DatePicker") {
    const v2Result = validateRichPayload({ specVersion: 2, root: raw });
    if (!v2Result.ok) {
      return fail(walker, v2Result.error, v2Result.reason);
    }
    const control = v2Result.root.root as ControlNode;
    if (walker.controls.has(control.id)) {
      return fail(walker, "field_invalid", `${type}.id 在块内重复`);
    }
    walker.controls.set(control.id, control);
    return control;
  }

  if (type === "Button") {
    return walkButtonV3(walker, raw);
  }

  if (UNCHANGED_V2_LEAF_TYPES.has(type)) {
    const v2Result = validateRichPayload({ specVersion: 2, root: raw });
    if (!v2Result.ok) {
      return fail(walker, v2Result.error, v2Result.reason);
    }
    return v2Result.root.root as RichLeafNode;
  }

  if (type === "ComparisonTable") {
    return walkComparisonTableV3(walker, raw);
  }

  const id = takeNodeId(walker, raw, type);
  if (id === null) return null;
  const base = id === undefined ? {} : { id };

  switch (type) {
    case "Chart":
      return walkChartV3(walker, raw, base);
    case "Stats":
      return walkStatsV3(walker, raw, base);
    case "ScheduleTimeline":
      return walkScheduleTimeline(walker, raw, base);
    case "AreaChart":
      return walkAreaChart(walker, raw, base);
    case "RadarChart":
      return walkRadarChart(walker, raw, base);
    case "CalendarHeatmap":
      return walkCalendarHeatmap(walker, raw, base);
    case "WatchProgressBar":
      return walkWatchProgressBar(walker, raw, base);
    case "RatingDistribution":
      return walkRatingDistribution(walker, raw, base);
    case "ScatterChart":
      return walkScatterChart(walker, raw, base);
    case "TagCloud":
      return walkTagCloud(walker, raw, base);
    case "PeriodicReport":
      return walkPeriodicReport(walker, raw, depth, base);
    default:
      return fail(walker, "unknown_type", `未知节点类型 "${type}"`);
  }
}

// ---------------------------------------------------------------------------
// Public entry points
// ---------------------------------------------------------------------------

/** Validate a parsed JSON payload for Rich Content v3 (`specVersion === 3`). */
export function validateRichV3Payload(payload: unknown): ValidationV3Result {
  if (!isPlainObject(payload)) {
    return { ok: false, error: "field_invalid", reason: "载荷必须是 JSON 对象" };
  }
  for (const key of Object.keys(payload)) {
    if (DANGEROUS_KEYS.has(key) || (key !== "specVersion" && key !== "root")) {
      return {
        ok: false,
        error: "field_unknown",
        reason: `顶部存在未知字段 "${key}"`,
      };
    }
  }
  if (payload.specVersion !== RICH_V3_SPEC_VERSION) {
    return {
      ok: false,
      error: "version_invalid",
      reason: "specVersion 必须为 3",
    };
  }
  if (payload.root === undefined) {
    return { ok: false, error: "field_required", reason: "root 为必填项" };
  }

  const walker = createWalker();
  const root = walkNodeV3(walker, payload.root, 1, false);
  if (walker.error || !root) {
    const error = walker.error ?? {
      code: "field_invalid" as RichErrorCode,
      reason: "节点校验失败",
    };
    return { ok: false, error: error.code, reason: error.reason };
  }

  // Mirror v2 Button.sources resolution and single-owner invariant.
  const referenced = new Map<string, ButtonNode>();
  for (const button of walker.buttons) {
    const normalized: string[] = [];
    for (const rawSource of button.sources) {
      let source = rawSource;
      if (!walker.controls.has(source)) {
        const owners: string[] = [];
        for (const [controlId, control] of walker.controls) {
          if (
            control.type === "ChoiceGroup" &&
            control.options.some((option) => option.value === rawSource)
          ) {
            owners.push(controlId);
          }
        }
        if (owners.length === 0) {
          return {
            ok: false,
            error: "source_invalid",
            reason: `Button.sources 引用了不存在的控件 "${rawSource}"`,
          };
        }
        if (owners.length > 1) {
          return {
            ok: false,
            error: "source_invalid",
            reason: `Button.sources 的 "${rawSource}" 匹配多个控件，无法唯一归一化`,
          };
        }
        source = owners[0];
      }
      if (!normalized.includes(source)) normalized.push(source);
    }
    button.sources = normalized;
    for (const source of normalized) {
      if (referenced.has(source)) {
        return {
          ok: false,
          error: "source_invalid",
          reason: `控件 "${source}" 被多个 Button 引用`,
        };
      }
      referenced.set(source, button);
    }
  }

  return { ok: true, root: { specVersion: RICH_V3_SPEC_VERSION, root } };
}

/** End index (exclusive) of the first complete closed JSON object from start. */
function firstCompleteObjectEnd(text: string): number | null {
  let depth = 0;
  let inString = false;
  let escaped = false;
  for (let index = 0; index < text.length; index += 1) {
    const char = text[index];
    if (inString) {
      if (escaped) {
        escaped = false;
      } else if (char === "\\") {
        escaped = true;
      } else if (char === '"') {
        inString = false;
      }
      continue;
    }
    if (char === '"') {
      inString = true;
    } else if (char === "{") {
      depth += 1;
    } else if (char === "}") {
      depth -= 1;
      if (depth === 0) return index + 1;
      if (depth < 0) return null;
    }
  }
  return null;
}

/** Validate a full wire line starting with `:::otaku-ui-v3 `. */
export function validateRichV3Line(line: string): ValidationV3Result {
  if (utf8Length(line) > RICH_V3_LIMITS.maxLineBytes) {
    return {
      ok: false,
      error: "limit_exceeded",
      reason: `协议行超过 ${RICH_V3_LIMITS.maxLineBytes / 1024} KiB`,
    };
  }
  if (!line.startsWith(RICH_V3_PREFIX)) {
    return { ok: false, error: "field_invalid", reason: "缺少 v3 行前缀" };
  }
  const rawPayload = line.slice(RICH_V3_PREFIX.length);
  let payload: unknown;
  try {
    const trimmed = rawPayload.trimStart();
    if (trimmed.startsWith("{")) {
      const end = firstCompleteObjectEnd(trimmed);
      if (end === null) {
        return { ok: false, error: "json_invalid", reason: "协议行不是合法 JSON" };
      }
      payload = JSON.parse(trimmed.slice(0, end));
    } else {
      payload = JSON.parse(rawPayload);
    }
  } catch {
    return { ok: false, error: "json_invalid", reason: "协议行不是合法 JSON" };
  }
  return validateRichV3Payload(payload);
}
