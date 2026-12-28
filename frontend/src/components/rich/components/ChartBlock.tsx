"use client";

// GENUI-R3 rich content — chart leaf (bar / line / pie-donut).
//
// Enhanced for #59 item 08 (anti-overlap) & item 11 (hover tooltip, legend
// toggle, expand/zoom modal, accessible fallback table):
// - Bar charts automatically switch to horizontal layout when labels are long
//   (especially CJK anime titles) or there are >= 7 items; callers may also force
//   `orientation="horizontal" | "vertical"`.
// - Long labels wrap/ellipsis based on measured container width; full label and
//   exact value stay accessible via `<title>`, hover/focus tooltip, and sr-only
//   data table.
// - Keeps v2 `ChartNode` wire schema untouched and dependency-free SVG.

import { useRef, useState } from "react";

import { AnalyticsFrame } from "../analytics/AnalyticsFrame";
import type { ChartNode, LeafComponentProps } from "../types";
import {
  CHART_SERIES_COUNT,
  computeVisibleTickStep,
  estimateTextPx,
  formatChartValue,
  seriesColorVar,
  shouldUseHorizontalBar,
  truncateByWidth,
  useContainerWidth,
  wrapLabelByWidth,
} from "./chartUtils";
import { DataTableBlock } from "./DataTableBlock";

const DEFAULT_WIDTH = 480;
const VERTICAL_HEIGHT = 220;
const PADDING = { top: 26, right: 24, bottom: 44, left: 24 };

export interface ChartBlockProps extends LeafComponentProps<ChartNode> {
  /** Override bar orientation; default auto-selects horizontal for long/many labels. */
  orientation?: "auto" | "horizontal" | "vertical";
  /** Optional date range label shown alongside source attribution. */
  dateRange?: string;
  /** Disable zoom button when embedded inside another modal/report card. */
  expandable?: boolean;
}

function chartSummary(node: ChartNode, horizontal: boolean): string {
  const values = node.series.map(
    (point) => `${point.label} ${formatChartValue(point.value, node.unit)}`,
  );
  const head = node.title ? `${node.title}：` : "";
  const source = node.source ? `，来源 ${node.source}` : "";
  const kindLabel =
    node.kind === "pie"
      ? "占比图"
      : node.kind === "line"
        ? "趋势图"
        : horizontal
          ? "横向条形图"
          : "柱状图";
  return `${head}${kindLabel}，${values.join("，")}${source}`;
}

export function ChartBlock({
  node,
  orientation = "auto",
  dateRange,
  expandable = true,
}: ChartBlockProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const containerWidth = useContainerWidth(containerRef, DEFAULT_WIDTH);
  const [hiddenSlices, setHiddenSlices] = useState<ReadonlySet<number>>(() => new Set());
  const [hoveredIndex, setHoveredIndex] = useState<number | null>(null);

  const series = node.series.filter((point) => Number.isFinite(point.value));
  if (series.length === 0) return null;

  if (node.kind === "pie" && series.some((point) => point.value < 0)) {
    return (
      <figure className="rich-chart" data-rich-type="Chart" data-testid="rich-chart">
        <figcaption className="rich-chart__caption">
          {node.title && <span className="rich-chart__title">{node.title}</span>}
          <span className="rich-chart__note">数据含负数，改用表格展示</span>
          {node.source && <span className="rich-chart__source">来源 {node.source}</span>}
        </figcaption>
        <DataTableBlock
          node={{
            type: "DataTable",
            columns: [
              { key: "label", label: "项目" },
              { key: "value", label: "数值" },
            ],
            rows: series.map((point) => ({
              cells: [point.label, formatChartValue(point.value, node.unit)],
            })),
          }}
        />
      </figure>
    );
  }

  const horizontal =
    node.kind === "bar" &&
    (orientation === "horizontal" ||
      (orientation === "auto" &&
        shouldUseHorizontalBar(
          series.map((p) => p.label),
          containerWidth,
        )));

  const summary = chartSummary(node, horizontal);
  const totalForPie = series.reduce((sum, point) => sum + Math.max(point.value, 0), 0);

  const toggleSlice = (index: number) => {
    setHiddenSlices((prev) => {
      const next = new Set(prev);
      if (next.has(index)) next.delete(index);
      else next.add(index);
      return next;
    });
  };

  const fallbackRows = series.map((point) => [
    point.label,
    `：${formatChartValue(point.value, node.unit)}`,
  ]);

  const activeTooltip =
    hoveredIndex !== null && series[hoveredIndex]
      ? (() => {
          const point = series[hoveredIndex];
          const valText = formatChartValue(point.value, node.unit);
          if (node.kind === "pie" && totalForPie > 0) {
            const pct = Math.round((Math.max(point.value, 0) / totalForPie) * 100);
            return `${point.label}：${valText}（${pct}%）`;
          }
          return `${point.label}：${valText}`;
        })()
      : null;

  const renderSvg = (width: number) => {
    const safeWidth = Math.max(260, Math.min(width, 920));
    if (node.kind === "bar" && horizontal) {
      return (
        <HorizontalBarChart
          series={series}
          unit={node.unit}
          width={safeWidth}
          hoveredIndex={hoveredIndex}
          onHover={setHoveredIndex}
        />
      );
    }
    if (node.kind === "bar") {
      return (
        <VerticalBarChart
          series={series}
          unit={node.unit}
          width={safeWidth}
          hoveredIndex={hoveredIndex}
          onHover={setHoveredIndex}
        />
      );
    }
    if (node.kind === "line") {
      return (
        <LineChart
          series={series}
          unit={node.unit}
          width={safeWidth}
          hoveredIndex={hoveredIndex}
          onHover={setHoveredIndex}
        />
      );
    }
    return (
      <PieChart
        series={series}
        unit={node.unit}
        hidden={hiddenSlices}
        hoveredIndex={hoveredIndex}
        onHover={setHoveredIndex}
      />
    );
  };

  return (
    <AnalyticsFrame
      title={node.title}
      source={node.source}
      dateRange={dateRange}
      testId="rich-chart"
      className={horizontal ? "rich-chart--horizontal" : undefined}
      expandable={expandable}
      fallbackTable={{
        caption: node.title ?? "图表数据",
        headers: ["项目", "数值"],
        rows: fallbackRows,
      }}
    >
      {({ expanded }) => {
        const renderWidth = expanded ? Math.max(containerWidth, 640) : containerWidth;
        const chartBody = (
          <div
            ref={expanded ? undefined : containerRef}
            className={
              node.kind === "pie" ? "rich-chart__body rich-chart__body--pie" : "rich-chart__body"
            }
            data-rich-type={expanded ? undefined : "Chart"}
            data-orientation={node.kind === "bar" ? (horizontal ? "horizontal" : "vertical") : undefined}
            data-chart-kind={node.kind}
          >
            {node.kind === "pie" ? (
              <svg
                className="rich-chart__svg"
                viewBox="0 0 180 180"
                role="img"
                aria-label={summary}
                preserveAspectRatio="xMidYMid meet"
              >
                {renderSvg(180)}
              </svg>
            ) : (
              renderSvg(renderWidth)
            )}
            {node.kind === "pie" && (
              <PieLegend
                series={series}
                unit={node.unit}
                total={totalForPie}
                hidden={hiddenSlices}
                onToggle={toggleSlice}
              />
            )}
            {activeTooltip && (
              <div className="rich-chart__tooltip" role="status" aria-live="polite">
                {activeTooltip}
              </div>
            )}
          </div>
        );
        return chartBody;
      }}
    </AnalyticsFrame>
  );
}

interface BarSeriesProps {
  series: ChartNode["series"];
  unit?: string;
  width: number;
  hoveredIndex: number | null;
  onHover: (index: number | null) => void;
}

function HorizontalBarChart({ series, unit, width, hoveredIndex, onHover }: BarSeriesProps) {
  const maxVal = Math.max(0, ...series.map((p) => p.value));
  const minVal = Math.min(0, ...series.map((p) => p.value));
  const span = maxVal - minVal || 1;
  const compact = width <= 360;

  // Reserve bounded label width on the left and value width on the right so
  // labels, bars, and annotated values never overlap at 320 / 768 / 1280px.
  const labelColWidth = compact
    ? Math.min(130, Math.round(width * 0.44))
    : Math.min(220, Math.round(width * 0.36));
  const maxUnitsPerLine = Math.max(8, Math.floor((labelColWidth - 12) / 6.2));
  const maxValuePx = series.reduce(
    (m, p) => Math.max(m, estimateTextPx(formatChartValue(p.value, unit), 10.5)),
    32,
  );
  const valueColWidth = Math.min(88, Math.max(42, maxValuePx + 10));
  const plotLeft = labelColWidth + 8;
  const plotWidth = Math.max(80, width - plotLeft - valueColWidth - 8);
  const zeroX = plotLeft + ((0 - minVal) / span) * plotWidth;
  const xFor = (val: number) => plotLeft + ((val - minVal) / span) * plotWidth;

  const topPad = 8;
  const bottomPad = 12;
  const rowOffsets = series.reduce<
    Array<{ point: ChartNode["series"][number]; lines: string[]; rowHeight: number; rowY: number }>
  >((acc, point) => {
    const lines = wrapLabelByWidth(point.label, maxUnitsPerLine, 2);
    const rowHeight = lines.length > 1 ? 36 : 26;
    const prev = acc[acc.length - 1];
    const rowY = prev ? prev.rowY + prev.rowHeight : topPad;
    acc.push({ point, lines, rowHeight, rowY });
    return acc;
  }, []);
  const totalHeight =
    topPad + bottomPad + rowOffsets.reduce((sum, row) => sum + row.rowHeight, 0);

  return (
    <svg
      className="rich-chart__svg rich-chart__svg--horizontal"
      viewBox={`0 0 ${width} ${totalHeight}`}
      role="img"
      aria-label={`横向条形图，${series.map((p) => `${p.label} ${formatChartValue(p.value, unit)}`).join("，")}`}
      preserveAspectRatio="xMidYMid meet"
      onMouseLeave={() => onHover(null)}
    >
      <line
        className="rich-chart__axis"
        x1={zeroX}
        y1={topPad}
        x2={zeroX}
        y2={totalHeight - bottomPad}
      />
      {rowOffsets.map(({ point, lines, rowHeight, rowY }, index) => {
        const barHeight = Math.min(14, rowHeight - 10);
        const barY = rowY + (rowHeight - barHeight) / 2;
        const endX = xFor(point.value);
        const x = Math.min(zeroX, endX);
        const barW = Math.max(point.value === 0 ? 0 : 2, Math.abs(endX - zeroX));
        const isMax = point.value === maxVal && maxVal > 0;
        const isHovered = hoveredIndex === index;
        const valueLabel = formatChartValue(point.value, unit);
        const valueX = point.value < 0 ? x - 5 : x + barW + 5;
        const valueAnchor = point.value < 0 ? "end" : "start";
        const labelBaseY =
          lines.length > 1 ? rowY + rowHeight / 2 - 3 : rowY + rowHeight / 2 + 3.5;

        return (
          <g
            key={`${point.label}-${index}`}
            className="rich-chart__hbar-row"
            tabIndex={0}
            aria-label={`${point.label}：${valueLabel}`}
            onMouseEnter={() => onHover(index)}
            onFocus={() => onHover(index)}
            onBlur={() => onHover(null)}
          >
            <title>{`${point.label}：${valueLabel}`}</title>
            <rect
              className="rich-chart__hit"
              x={0}
              y={rowY}
              width={width}
              height={rowHeight}
              fill="transparent"
            />
            <text
              className="rich-chart__tick rich-chart__tick--left"
              x={labelColWidth}
              y={labelBaseY}
              textAnchor="end"
            >
              {lines.map((line, li) => (
                <tspan key={li} x={labelColWidth} dy={li === 0 ? 0 : 12}>
                  {line}
                </tspan>
              ))}
            </text>
            <rect
              className={
                isMax || isHovered ? "rich-chart__bar rich-chart__bar--max" : "rich-chart__bar"
              }
              x={x}
              y={barY}
              width={barW}
              height={barHeight}
              rx={3}
            />
            <text
              className="rich-chart__value"
              x={Math.min(width - 4, Math.max(plotLeft + 2, valueX))}
              y={barY + barHeight / 2 + 3.5}
              textAnchor={valueAnchor}
            >
              {valueLabel}
            </text>
          </g>
        );
      })}
    </svg>
  );
}

function chartScale(series: ChartNode["series"]) {
  const values = series.map((point) => point.value);
  const min = Math.min(0, ...values);
  const max = Math.max(0, ...values);
  const height = VERTICAL_HEIGHT - PADDING.top - PADDING.bottom;
  const y = (value: number) =>
    VERTICAL_HEIGHT - PADDING.bottom - ((value - min) / (max - min || 1)) * height;
  return { max, baseline: y(0), y };
}

function VerticalBarChart({ series, unit, width, hoveredIndex, onHover }: BarSeriesProps) {
  const viewWidth = Math.max(300, width);
  const scale = chartScale(series);
  const { baseline } = scale;
  const plotWidth = viewWidth - PADDING.left - PADDING.right;
  const slot = plotWidth / series.length;
  const barWidth = Math.min(slot * 0.58, 56);
  const tickStep = computeVisibleTickStep(series.length, plotWidth, 56);
  const maxTickUnits = Math.max(6, Math.floor((slot * tickStep - 6) / 6));

  return (
    <svg
      className="rich-chart__svg"
      viewBox={`0 0 ${viewWidth} ${VERTICAL_HEIGHT}`}
      role="img"
      aria-label={`柱状图，${series.map((p) => `${p.label} ${formatChartValue(p.value, unit)}`).join("，")}`}
      preserveAspectRatio="xMidYMid meet"
      onMouseLeave={() => onHover(null)}
    >
      <line
        className="rich-chart__axis"
        x1={PADDING.left}
        y1={baseline}
        x2={viewWidth - PADDING.right}
        y2={baseline}
      />
      {series.map((point, index) => {
        const end = scale.y(point.value);
        const height = Math.abs(end - baseline);
        const x = PADDING.left + slot * index + (slot - barWidth) / 2;
        const y = Math.min(baseline, end);
        const isMax = point.value === scale.max;
        const isHovered = hoveredIndex === index;
        const showTick = index % tickStep === 0;
        const valueLabel = formatChartValue(point.value, unit);
        return (
          <g
            key={`${point.label}-${index}`}
            tabIndex={0}
            aria-label={`${point.label}：${valueLabel}`}
            onMouseEnter={() => onHover(index)}
            onFocus={() => onHover(index)}
            onBlur={() => onHover(null)}
          >
            <title>{`${point.label}：${valueLabel}`}</title>
            <rect
              className={
                isMax || isHovered ? "rich-chart__bar rich-chart__bar--max" : "rich-chart__bar"
              }
              x={x}
              y={y}
              width={barWidth}
              height={height}
              rx={4}
            />
            {(series.length <= 6 || isHovered) && (
              <text
                className="rich-chart__value"
                x={x + barWidth / 2}
                y={point.value < 0 ? end + 12 : end - 6}
                textAnchor="middle"
              >
                {valueLabel}
              </text>
            )}
            {showTick && (
              <text
                className="rich-chart__tick"
                x={PADDING.left + slot * index + slot / 2}
                y={VERTICAL_HEIGHT - 12}
                textAnchor="middle"
              >
                {truncateByWidth(point.label, maxTickUnits)}
              </text>
            )}
          </g>
        );
      })}
    </svg>
  );
}

function LineChart({ series, unit, width, hoveredIndex, onHover }: BarSeriesProps) {
  const viewWidth = Math.max(300, width);
  const scale = chartScale(series);
  const { baseline } = scale;
  const plotWidth = viewWidth - PADDING.left - PADDING.right;
  const step = series.length > 1 ? plotWidth / (series.length - 1) : 0;
  const points = series.map((point, index) => ({
    x: series.length > 1 ? PADDING.left + step * index : viewWidth / 2,
    y: scale.y(point.value),
    point,
  }));
  const path = points.map(({ x, y }) => `${x},${y}`).join(" ");
  const tickStep = computeVisibleTickStep(series.length, plotWidth, 58);
  const maxTickUnits = Math.max(6, Math.floor((Math.max(step, 48) * tickStep - 6) / 6));

  return (
    <svg
      className="rich-chart__svg"
      viewBox={`0 0 ${viewWidth} ${VERTICAL_HEIGHT}`}
      role="img"
      aria-label={`趋势图，${series.map((p) => `${p.label} ${formatChartValue(p.value, unit)}`).join("，")}`}
      preserveAspectRatio="xMidYMid meet"
      onMouseLeave={() => onHover(null)}
    >
      <line
        className="rich-chart__axis"
        x1={PADDING.left}
        y1={baseline}
        x2={viewWidth - PADDING.right}
        y2={baseline}
      />
      {points.length > 1 && <polyline className="rich-chart__line" points={path} />}
      {points.map(({ x, y, point }, index) => {
        const valueLabel = formatChartValue(point.value, unit);
        const showTick = index % tickStep === 0 || index === points.length - 1;
        const showValue = series.length <= 8 || hoveredIndex === index;
        return (
          <g
            key={`${point.label}-${index}`}
            tabIndex={0}
            aria-label={`${point.label}：${valueLabel}`}
            onMouseEnter={() => onHover(index)}
            onFocus={() => onHover(index)}
            onBlur={() => onHover(null)}
          >
            <title>{`${point.label}：${valueLabel}`}</title>
            <circle
              className={
                hoveredIndex === index ? "rich-chart__dot rich-chart__dot--active" : "rich-chart__dot"
              }
              cx={x}
              cy={y}
              r={hoveredIndex === index ? 5.5 : 4}
            />
            {showValue && (
              <text
                className="rich-chart__value"
                x={x}
                y={point.value < 0 ? y + 14 : Math.max(12, y - 10)}
                textAnchor="middle"
              >
                {valueLabel}
              </text>
            )}
            {showTick && (
              <text
                className="rich-chart__tick"
                x={x}
                y={VERTICAL_HEIGHT - 12}
                textAnchor="middle"
              >
                {truncateByWidth(point.label, maxTickUnits)}
              </text>
            )}
          </g>
        );
      })}
    </svg>
  );
}

function PieChart({
  series,
  unit,
  hidden,
  hoveredIndex,
  onHover,
}: {
  series: ChartNode["series"];
  unit?: string;
  hidden: ReadonlySet<number>;
  hoveredIndex: number | null;
  onHover: (index: number | null) => void;
}) {
  const total = series.reduce((sum, point) => sum + Math.max(point.value, 0), 0);
  const visibleTotal = series.reduce(
    (sum, point, idx) => sum + (hidden.has(idx) ? 0 : Math.max(point.value, 0)),
    0,
  );
  const cx = 90;
  const cy = 90;
  const outer = 76;
  const inner = 44;

  if (total <= 0 || visibleTotal <= 0) {
    return (
      <g>
        <circle className="rich-chart__donut-empty" cx={cx} cy={cy} r={(outer + inner) / 2} />
      </g>
    );
  }

  const slices = series.reduce<
    Array<{
      point: ChartNode["series"][number];
      index: number;
      start: number;
      angle: number;
    }>
  >((acc, point, index) => {
    if (hidden.has(index)) return acc;
    const angle = (Math.max(point.value, 0) / visibleTotal) * Math.PI * 2;
    const prev = acc[acc.length - 1];
    const start = prev ? prev.start + prev.angle : -Math.PI / 2;
    acc.push({ point, index, start, angle });
    return acc;
  }, []);

  return (
    <g onMouseLeave={() => onHover(null)}>
      {slices.map(({ point, index, start, angle }) => {
        const largeArc = angle > Math.PI ? 1 : 0;
        const x1 = cx + outer * Math.cos(start);
        const y1 = cy + outer * Math.sin(start);
        const x2 = cx + outer * Math.cos(start + angle);
        const y2 = cy + outer * Math.sin(start + angle);
        const x3 = cx + inner * Math.cos(start + angle);
        const y3 = cy + inner * Math.sin(start + angle);
        const x4 = cx + inner * Math.cos(start);
        const y4 = cy + inner * Math.sin(start);
        const slice = index % CHART_SERIES_COUNT;
        const path =
          angle >= Math.PI * 2 - 0.0001
            ? `M ${cx} ${cy - outer} A ${outer} ${outer} 0 1 1 ${cx} ${cy + outer} A ${outer} ${outer} 0 1 1 ${cx} ${cy - outer} Z`
            : `M ${x1} ${y1} A ${outer} ${outer} 0 ${largeArc} 1 ${x2} ${y2} L ${x3} ${y3} A ${inner} ${inner} 0 ${largeArc} 0 ${x4} ${y4} Z`;
        const pct = Math.round((Math.max(point.value, 0) / total) * 100);
        return (
          <path
            key={`${point.label}-${index}`}
            className={`rich-chart__slice rich-chart__slice--${slice}`}
            style={{
              fill: seriesColorVar(index),
              opacity: hoveredIndex === null || hoveredIndex === index ? 1 : 0.45,
            }}
            d={path}
            tabIndex={0}
            aria-label={`${point.label} ${formatChartValue(point.value, unit)}，占总计 ${pct}%`}
            onMouseEnter={() => onHover(index)}
            onFocus={() => onHover(index)}
            onBlur={() => onHover(null)}
          >
            <title>{`${point.label} ${formatChartValue(point.value, unit)} (${pct}%)`}</title>
          </path>
        );
      })}
      <text className="rich-chart__donut-total" x={cx} y={cy - 2} textAnchor="middle">
        {formatChartValue(total, unit)}
      </text>
      <text className="rich-chart__donut-sub" x={cx} y={cy + 14} textAnchor="middle">
        总计
      </text>
    </g>
  );
}

function PieLegend({
  series,
  unit,
  total,
  hidden,
  onToggle,
}: {
  series: ChartNode["series"];
  unit?: string;
  total: number;
  hidden: ReadonlySet<number>;
  onToggle: (index: number) => void;
}) {
  return (
    <ul className="rich-chart__legend">
      {series.map((point, index) => {
        const percent = total > 0 ? Math.round((Math.max(point.value, 0) / total) * 100) : 0;
        const isHidden = hidden.has(index);
        return (
          <li className="rich-chart__legend-item" key={`${point.label}-${index}`}>
            <button
              type="button"
              className={
                isHidden
                  ? "rich-chart__legend-btn rich-chart__legend-btn--muted"
                  : "rich-chart__legend-btn"
              }
              aria-pressed={!isHidden}
              title={`${point.label}：${formatChartValue(point.value, unit)}（${percent}%）`}
              onClick={() => onToggle(index)}
            >
              <span
                className={`rich-chart__swatch rich-chart__slice--${index % CHART_SERIES_COUNT}`}
                style={{ backgroundColor: seriesColorVar(index) }}
                aria-hidden="true"
              />
              <span className="rich-chart__legend-label">{point.label}</span>
              <span className="rich-chart__legend-value">
                {formatChartValue(point.value, unit)} · {percent}%
              </span>
            </button>
          </li>
        );
      })}
    </ul>
  );
}
