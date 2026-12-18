/**
 * GENUI-R3 rich content protocol v2 — layout tree.
 *
 * Turns the validated node tree into a render-ready layout:
 * - purely presentational single-child wrappers collapse;
 * - interactive nodes are lifted out of the flow and rendered once at the end of
 *   the block (contract §3.4 / §5.2), so a ChoiceGroup inside a Grid never gets
 *   squeezed into a grid cell;
 * - Grid columns degrade responsively (4 -> 2 on narrow chat columns, CSS takes
 *   it down to 1 on very narrow screens) and SplitView folds below 768px;
 * - Carousel stays a scroll-snap row, Row wraps, Stack stays vertical.
 *
 * Pure function: viewport knowledge arrives as `mobile`, so tests can assert the
 * tree without a DOM.
 */

import type { GenuiPreferences } from "./preferences";
import type {
  ButtonNode,
  ChoiceGroupNode,
  ContainerNode,
  DatePickerNode,
  DividerNode,
  GapToken,
  GridNode,
  RichLeafNode,
  RichNode,
  SplitRatio,
} from "./types";

export type RichLayoutControl = ChoiceGroupNode | DatePickerNode;

export type RichLayoutNode =
  | { kind: "leaf"; node: RichLeafNode }
  | {
      kind: "container";
      type: Exclude<ContainerNode["type"], "SplitView">;
      gap?: GapToken;
      label?: string;
      columns?: 1 | 2 | 3 | 4;
      children: RichLayoutNode[];
    }
  | {
      kind: "split";
      gap?: GapToken;
      ratio: SplitRatio;
      /** SplitView folds into a vertical stack below 768px. */
      stacked: boolean;
      children: [RichLayoutNode, RichLayoutNode];
    };

export interface RichLayout {
  nodes: RichLayoutNode[];
  /** ChoiceGroups / DatePickers in document order (rendered at the block tail). */
  controls: RichLayoutControl[];
  buttons: ButtonNode[];
  interactive: boolean;
}

export interface RichLayoutOptions {
  /** True below 768px (useMobileLayout). */
  mobile: boolean;
  preferences: Pick<GenuiPreferences, "defaultLayout">;
}

interface CollectResult {
  nodes: RichLayoutNode[];
  controls: RichLayoutControl[];
  buttons: ButtonNode[];
}

const EMPTY_RESULT = (): CollectResult => ({ nodes: [], controls: [], buttons: [] });

function merge(target: CollectResult, source: CollectResult): CollectResult {
  target.nodes.push(...source.nodes);
  target.controls.push(...source.controls);
  target.buttons.push(...source.buttons);
  return target;
}

/** 4 -> 2 on narrow chat columns; 1/2 columns never grow. CSS drops 2 -> 1 at 480px. */
export function resolveGridColumns(
  requested: GridNode["columns"],
  mobile: boolean,
): 1 | 2 | 3 | 4 {
  if (!mobile) return requested ?? 2;
  if (requested === undefined) return 1;
  return requested >= 3 ? 2 : requested;
}

function collect(nodes: readonly RichNode[], options: RichLayoutOptions): CollectResult {
  const result = EMPTY_RESULT();
  for (const node of nodes) merge(result, collectNode(node, options));
  return result;
}

function collectNode(node: RichNode, options: RichLayoutOptions): CollectResult {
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
        // Purely presentational wrapper around a single child: collapse it.
        result.nodes.push(children.nodes[0]);
      } else {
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
      } else {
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
      } else {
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
      const leftNode =
        left.nodes.length === 1
          ? left.nodes[0]
          : ({ kind: "container", type: "Stack", children: left.nodes } as RichLayoutNode);
      const rightNode =
        right.nodes.length === 1
          ? right.nodes[0]
          : ({ kind: "container", type: "Stack", children: right.nodes } as RichLayoutNode);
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
    default: {
      // Remaining content blocks are display leaves rendered by LEAF_COMPONENTS.
      result.nodes.push({ kind: "leaf", node: node as RichLeafNode });
      return result;
    }
  }
}

/**
 * Build the render-ready layout for one validated v2 root.
 *
 * `preferences.defaultLayout` currently only influences MediaCollection and is
 * resolved inside that leaf (resolveCollectionLayout), kept in the signature so
 * future container defaults stay in one place.
 */
export function buildRichLayout(
  root: RichNode,
  options: RichLayoutOptions,
): RichLayout {
  const collected = collectNode(root, options);
  return {
    nodes: collected.nodes,
    controls: collected.controls,
    buttons: collected.buttons,
    interactive: collected.controls.length > 0 || collected.buttons.length > 0,
  };
}

/** 块级可读摘要（displayMode=text / 关闭富内容 / 历史纯文本投影）。 */
export function summarizeRichBlock(root: RichNode): string {
  const parts: string[] = [];
  const visit = (node: RichNode): void => {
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
        parts.push((node.label ?? (node.multiple ? "多选" : "单选")) + "：" +
          node.options.map(o => [o.label, o.description].filter(Boolean).join(" · ")).join("、"));
        return;
      case "DatePicker":
        parts.push([node.label ?? "选择日期", node.min && "最早 " + node.min,
          node.max && "最晚 " + node.max, node.defaultValue && "默认 " + node.defaultValue]
          .filter(Boolean).join(" · "));
        return;
      case "Button":
        parts.push("[按钮] " + node.label);
        return;
      case "ComparisonTable":
      case "DataTable":
        parts.push(node.title ?? (node.type === "DataTable" ? "[数据表]" : "[对比表]"),
          node.rows.map(row => row.cells.map((cell, i) =>
            node.columns[i].label + "：" + cell).join("，")).join("；"));
        return;
      case "Chart":
        parts.push(node.title ?? "[图表]", node.series.map(point =>
          point.label + "：" + point.value + (node.unit ?? "")).join("；"), node.source ?? "");
        return;
      case "Timeline":
        parts.push(node.title ?? "[时间线]", node.items.map(item =>
          [item.date, item.title, item.description].filter(Boolean).join(" · ")).join("；"));
        return;
      case "ProcessSteps":
        parts.push(node.title ?? "[步骤]", node.steps.map((step, i) =>
          (i + 1) + ". " + [step.title, step.description].filter(Boolean).join(" · ")).join("；"));
        return;
      case "PersonProfile":
        parts.push(`[人物] ${node.name}${node.role ? `（${node.role}）` : ""}`);
        return;
      case "KnowledgeCard":
        parts.push(node.title, node.summary ?? "", ...(node.points ?? []));
        return;
      case "Stats": {
        const stats = node.items
          .map((item) => `${item.label}:${item.value}${item.unit ?? ""}`)
          .join("；");
        parts.push(`[数据] ${stats}`);
        return;
      }
      default:
        return;
    }
  };
  visit(root);
  return parts.filter((part) => part.length > 0).join(" ");
}
