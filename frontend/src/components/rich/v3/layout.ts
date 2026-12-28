/**
 * Rich Content Output Protocol v3 — layout tree & deterministic summarizer.
 *
 * Mirrors v2 layout rules while keeping `Navigate`, `ScheduleTimeline`, and
 * extended analytics nodes inline in document order (`Navigate` never enters
 * `InteractiveZone` / `ui_selection`).
 *
 * `summarizeRichV3Block` produces a deterministic, readable text summary for
 * GenUI-disabled / text-only / history-fallback paths with ZERO raw JSON
 * leakage and fail-closed `ScheduleTimeline` provenance labeling.
 */

import { parseRestrictedNavIntent } from "@/lib/navigation/restrictedTargets";

import {
  resolveScheduleProvenance,
  scheduleProvenanceLabel,
} from "../components/ScheduleTimelineStrip";
import { resolveGridColumns } from "../layout";
import type { GenuiPreferences } from "../preferences";
import type {
  ButtonNode,
  ChoiceGroupNode,
  DatePickerNode,
  DividerNode,
  GapToken,
  SplitRatio,
} from "../types";
import type {
  ContainerNodeV3,
  RichV3LeafNode,
  RichV3Node,
} from "./types";

export type RichV3LayoutControl = ChoiceGroupNode | DatePickerNode;

export type RichV3LayoutNode =
  | { kind: "leaf"; node: RichV3LeafNode }
  | {
      kind: "container";
      type: Exclude<ContainerNodeV3["type"], "SplitView">;
      gap?: GapToken;
      label?: string;
      columns?: 1 | 2 | 3 | 4;
      children: RichV3LayoutNode[];
    }
  | {
      kind: "split";
      gap?: GapToken;
      ratio: SplitRatio;
      stacked: boolean;
      children: [RichV3LayoutNode, RichV3LayoutNode];
    };

export interface RichV3Layout {
  nodes: RichV3LayoutNode[];
  controls: RichV3LayoutControl[];
  buttons: ButtonNode[];
  interactive: boolean;
}

export interface RichV3LayoutOptions {
  mobile: boolean;
  preferences: Pick<GenuiPreferences, "defaultLayout">;
}

interface CollectResult {
  nodes: RichV3LayoutNode[];
  controls: RichV3LayoutControl[];
  buttons: ButtonNode[];
}

const EMPTY_RESULT = (): CollectResult => ({ nodes: [], controls: [], buttons: [] });

function merge(target: CollectResult, source: CollectResult): CollectResult {
  target.nodes.push(...source.nodes);
  target.controls.push(...source.controls);
  target.buttons.push(...source.buttons);
  return target;
}

function collect(
  nodes: readonly RichV3Node[],
  options: RichV3LayoutOptions,
): CollectResult {
  const result = EMPTY_RESULT();
  for (const node of nodes) merge(result, collectNode(node, options));
  return result;
}

function collectNode(
  node: RichV3Node,
  options: RichV3LayoutOptions,
): CollectResult {
  const result = EMPTY_RESULT();
  switch (node.type) {
    case "ChoiceGroup":
    case "DatePicker":
      result.controls.push(node);
      return result;
    case "Button":
      result.buttons.push(node);
      return result;
    case "Stack":
    case "Row": {
      const children = collect(node.children, options);
      if (children.nodes.length === 1) {
        result.nodes.push(children.nodes[0]);
      } else if (children.nodes.length > 0) {
        result.nodes.push({
          kind: "container",
          type: node.type,
          ...(node.gap === undefined ? {} : { gap: node.gap }),
          children: children.nodes,
        });
      }
      result.controls = children.controls;
      result.buttons = children.buttons;
      return result;
    }
    case "Grid": {
      const children = collect(node.children, options);
      if (children.nodes.length === 1) {
        result.nodes.push(children.nodes[0]);
      } else if (children.nodes.length > 0) {
        result.nodes.push({
          kind: "container",
          type: "Grid",
          ...(node.gap === undefined ? {} : { gap: node.gap }),
          columns: resolveGridColumns(node.columns, options.mobile),
          children: children.nodes,
        });
      }
      result.controls = children.controls;
      result.buttons = children.buttons;
      return result;
    }
    case "Carousel": {
      const children = collect(node.children, options);
      if (children.nodes.length === 1) {
        result.nodes.push(children.nodes[0]);
      } else if (children.nodes.length > 0) {
        result.nodes.push({
          kind: "container",
          type: "Carousel",
          ...(node.gap === undefined ? {} : { gap: node.gap }),
          ...(node.label === undefined ? {} : { label: node.label }),
          children: children.nodes,
        });
      }
      result.controls = children.controls;
      result.buttons = children.buttons;
      return result;
    }
    case "SplitView": {
      const left = collectNode(node.children[0], options);
      const right = collectNode(node.children[1], options);
      const leftNode: RichV3LayoutNode =
        left.nodes.length === 1
          ? left.nodes[0]
          : { kind: "container", type: "Stack", children: left.nodes };
      const rightNode: RichV3LayoutNode =
        right.nodes.length === 1
          ? right.nodes[0]
          : { kind: "container", type: "Stack", children: right.nodes };
      result.nodes.push({
        kind: "split",
        ratio: node.ratio ?? "50:50",
        stacked: options.mobile,
        ...(node.gap === undefined ? {} : { gap: node.gap }),
        children: [leftNode, rightNode],
      });
      result.controls = [...left.controls, ...right.controls];
      result.buttons = [...left.buttons, ...right.buttons];
      return result;
    }
    case "Divider":
      result.nodes.push({ kind: "leaf", node: node satisfies DividerNode });
      return result;
    default:
      result.nodes.push({ kind: "leaf", node: node as RichV3LeafNode });
      return result;
  }
}

export function buildRichV3Layout(
  root: RichV3Node,
  options: RichV3LayoutOptions,
): RichV3Layout {
  const collected = collectNode(root, options);
  return {
    nodes: collected.nodes,
    controls: collected.controls,
    buttons: collected.buttons,
    interactive: collected.controls.length > 0 || collected.buttons.length > 0,
  };
}

export interface SummarizeV3Options {
  /** Trusted out-of-band server verification flag for ScheduleTimeline. */
  serverVerified?: boolean;
}

/** Deterministic readable text summary for v3 blocks (zero raw JSON leakage). */
export function summarizeRichV3Block(
  root: RichV3Node,
  options: SummarizeV3Options = {},
): string {
  const serverVerified = options.serverVerified === true;
  const parts: string[] = [];

  const visit = (node: RichV3Node): void => {
    switch (node.type) {
      case "Stack":
      case "Row":
      case "Grid":
      case "Carousel":
        node.children.forEach(visit);
        return;
      case "SplitView":
        node.children.forEach(visit);
        return;
      case "Heading":
        if (node.text) parts.push(node.text);
        return;
      case "Text":
        if (node.text) parts.push(node.text);
        return;
      case "MediaCollection": {
        const title = node.title ? `${node.title}：` : "";
        const names = node.items.map((item) => item.title).join("、");
        parts.push(`[媒体推荐] ${title}${names}`);
        return;
      }
      case "MediaDetail":
        parts.push(`[媒体详情] ${node.item.title}`);
        return;
      case "Image":
        parts.push([node.alt, node.caption].filter(Boolean).join(" · "));
        return;
      case "ChoiceGroup":
        parts.push(
          `${node.label ?? (node.multiple ? "多选" : "单选")}：` +
            node.options
              .map((o) => [o.label, o.description].filter(Boolean).join(" · "))
              .join("、"),
        );
        return;
      case "DatePicker":
        parts.push(
          [
            node.label ?? "选择日期",
            node.min && `最早 ${node.min}`,
            node.max && `最晚 ${node.max}`,
            node.defaultValue && `默认 ${node.defaultValue}`,
          ]
            .filter(Boolean)
            .join(" · "),
        );
        return;
      case "Button":
        parts.push(`[按钮] ${node.label}`);
        return;
      case "ComparisonTable":
      case "DataTable":
        parts.push(
          node.title ?? (node.type === "DataTable" ? "[数据表]" : "[对比表]"),
          node.rows
            .map((row) =>
              row.cells
                .map((cell, i) => `${node.columns[i].label}：${cell}`)
                .join("，"),
            )
            .join("；"),
        );
        return;
      case "Chart":
        parts.push(
          node.title ?? "[图表]",
          node.series
            .map(
              (point) =>
                `${point.label}：${point.value === null ? "缺测" : `${point.value}${node.unit ?? ""}`}`,
            )
            .join("；"),
          node.dateRange ?? "",
          node.source ?? "",
        );
        return;
      case "Timeline":
        parts.push(
          node.title ?? "[时间线]",
          node.items
            .map((item) =>
              [item.date, item.title, item.description].filter(Boolean).join(" · "),
            )
            .join("；"),
        );
        return;
      case "ProcessSteps":
        parts.push(
          node.title ?? "[步骤]",
          node.steps
            .map(
              (step, i) =>
                `${i + 1}. ${[step.title, step.description].filter(Boolean).join(" · ")}`,
            )
            .join("；"),
        );
        return;
      case "PersonProfile":
        parts.push(`[人物] ${node.name}${node.role ? `（${node.role}）` : ""}`);
        return;
      case "KnowledgeCard":
        parts.push(node.title, node.summary ?? "", ...(node.points ?? []));
        return;
      case "Stats": {
        const stats = node.items
          .map(
            (item) =>
              `${item.label}:${item.value}${item.unit ?? ""}${item.delta ? `(${item.delta})` : ""}`,
          )
          .join("；");
        parts.push(
          [node.title ? `[数据] ${node.title}` : "[数据]", stats, node.dateRange, node.source]
            .filter(Boolean)
            .join(" "),
        );
        return;
      }
      case "Navigate": {
        const parsed = parseRestrictedNavIntent(node);
        parts.push(parsed.ok ? `[导航] ${parsed.value.label}` : "[导航] （该导航目标不可用）");
        return;
      }
      case "ScheduleTimeline": {
        const resolved = resolveScheduleProvenance(node.provenance, serverVerified);
        const badge = scheduleProvenanceLabel(resolved);
        const daySummaries = node.days
          .map((day) => {
            const items = day.items
              .map((item) => [item.timeSlot, item.title, item.episode].filter(Boolean).join(" "))
              .join("、");
            return `${day.date}${items ? `：${items}` : "：暂无安排"}`;
          })
          .join("；");
        parts.push(
          `[日程·${badge}]`,
          node.title ?? "",
          daySummaries,
        );
        return;
      }
      case "AreaChart": {
        const seriesText = node.series
          .map(
            (s) =>
              `${s.label}（${s.points
                .map((p) => `${p.label}:${p.value === null ? "缺测" : `${p.value}${node.unit ?? ""}`}`)
                .join("，")}）`,
          )
          .join("；");
        parts.push(
          `[面积图] ${node.title ?? ""}`.trim(),
          seriesText,
          node.dateRange ?? "",
          node.source ?? "",
        );
        return;
      }
      case "RadarChart": {
        const dimLabels = new Map(node.dimensions.map((d) => [d.key, d.label]));
        const seriesText = node.series
          .map((s) => {
            const vals = node.dimensions
              .map((d) => {
                const v = s.values[d.key];
                const label = dimLabels.get(d.key) ?? d.key;
                return `${label}:${v === null || v === undefined ? "缺测" : `${v}${node.unit ?? ""}`}`;
              })
              .join("，");
            return `${s.label}（${vals}）`;
          })
          .join("；");
        parts.push(
          `[雷达图] ${node.title ?? ""}`.trim(),
          seriesText,
          node.source ?? "",
        );
        return;
      }
      case "CalendarHeatmap": {
        const known = node.days.filter((d) => typeof d.count === "number").length;
        parts.push(
          `[日历热力图] ${node.title ?? ""}`.trim(),
          `共 ${node.days.length} 天（已记录 ${known} 天）`,
          node.dateRange ?? "",
          node.source ?? "",
        );
        return;
      }
      case "WatchProgressBar": {
        const totalText =
          typeof node.total === "number" ? `/${node.total}` : "";
        parts.push(
          `[进度] ${node.label}：${node.completed}${totalText}${node.unit ?? ""}`,
          node.dateRange ?? "",
          node.source ?? "",
        );
        return;
      }
      case "RatingDistribution": {
        const binsText = node.bins
          .map((b) => `${b.range}：${b.count}${node.unit ?? ""}`)
          .join("；");
        parts.push(
          `[评分分布] ${node.title ?? ""}`.trim(),
          binsText,
          node.dateRange ?? "",
          node.source ?? "",
        );
        return;
      }
      case "ScatterChart": {
        const totalPoints = node.series.reduce((sum, s) => sum + s.points.length, 0);
        parts.push(
          `[散点图] ${node.title ?? ""}`.trim(),
          `${node.xLabel} vs ${node.yLabel}（共 ${totalPoints} 点）`,
          node.dateRange ?? "",
          node.source ?? "",
        );
        return;
      }
      case "TagCloud": {
        parts.push(
          `[标签云] ${node.title ?? ""}`.trim(),
          node.tags.map((t) => t.label).join("、"),
          node.dateRange ?? "",
          node.source ?? "",
        );
        return;
      }
      case "PeriodicReport": {
        const badge = node.period === "year" ? "年度报告" : "月度报告";
        parts.push(`[${badge}] ${node.title}（${node.dateRange}，来源：${node.source}）`);
        if (node.summary) parts.push(node.summary);
        if (node.metrics && node.metrics.length > 0) {
          parts.push(
            node.metrics
              .map(
                (m) =>
                  `${m.label}:${m.value}${m.unit ?? ""}${m.delta ? `(${m.delta})` : ""}`,
              )
              .join("；"),
          );
        }
        if (node.missingRanges && node.missingRanges.length > 0) {
          parts.push(`缺失区间：${node.missingRanges.join("、")}`);
        }
        if (node.children) {
          node.children.forEach(visit);
        }
        return;
      }
      default:
        return;
    }
  };

  visit(root);
  return parts.filter((part) => part.length > 0).join(" ");
}
