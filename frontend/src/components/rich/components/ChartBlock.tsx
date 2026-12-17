"use client";

// GENUI-R3 rich content — chart leaf (bar / line / pie-donut).
//
// Deliberately dependency-free SVG: recharts is already a project dependency but
// pulls a layout engine that is slow and fragile inside the virtualized chat
// list and jsdom tests, while these three shapes are simple geometry. Every chart
// ships a text summary for screen readers and an sr-only value list, so the data
// is never colour-only.

import { DataTableBlock } from "./DataTableBlock";
import type { ChartNode, LeafComponentProps } from "../types";

const VIEW_WIDTH = 480;
const VIEW_HEIGHT = 220;
const PADDING = { top: 26, right: 24, bottom: 40, left: 24 };
const SERIES_CLASS_COUNT = 6;

function shortLabel(label: string): string {
  const chars = Array.from(label);
  return chars.length > 7 ? chars.slice(0, 6).join("") + "…" : label;
}

const formatValue = (value: number, unit?: string): string =>
  `${Number.isFinite(value) ? value.toLocaleString("zh-CN") : value}${unit ?? ""}`;

function chartSummary(node: ChartNode): string {
  const values = node.series.map((point) => `${point.label} ${formatValue(point.value, node.unit)}`);
  const head = node.title ? `${node.title}：` : "";
  const source = node.source ? `，来源 ${node.source}` : "";
  return `${head}${node.kind === "pie" ? "占比图" : node.kind === "line" ? "趋势图" : "柱状图"}，${values.join("，")}${source}`;
}

export function ChartBlock({ node }: LeafComponentProps<ChartNode>) {
  const series = node.series.filter((point) => Number.isFinite(point.value));
  if (series.length === 0) return null;

  if (node.kind === "pie" && series.some(point => point.value < 0)) {
    return (
      <figure className="rich-chart" data-rich-type="Chart" data-testid="rich-chart">
        <figcaption className="rich-chart__caption">
          {node.title && <span>{node.title}</span>}
          <span>数据含负数，改用表格展示</span>
          {node.source && <span>来源 {node.source}</span>}
        </figcaption>
        <DataTableBlock node={{
          type: "DataTable",
          columns: [{ key: "label", label: "项目" }, { key: "value", label: "数值" }],
          rows: series.map(point => ({ cells: [point.label, formatValue(point.value, node.unit)] })),
        }} />
      </figure>
    );
  }

  const summary = chartSummary(node);
  const legend = node.kind === "pie" ? <PieLegend series={series} unit={node.unit} /> : null;

  return (
    <figure className="rich-chart" data-rich-type="Chart" data-testid="rich-chart">
      {(node.title || node.source) && (
        <figcaption className="rich-chart__caption">
          {node.title && <span className="rich-chart__title">{node.title}</span>}
          {node.source && <span className="rich-chart__source">来源 {node.source}</span>}
        </figcaption>
      )}
      <div className={node.kind === "pie" ? "rich-chart__body rich-chart__body--pie" : "rich-chart__body"}>
        <svg
          className="rich-chart__svg"
          viewBox={`0 0 ${VIEW_WIDTH} ${VIEW_HEIGHT}`}
          role="img"
          aria-label={summary}
          preserveAspectRatio="xMidYMid meet"
        >
          {node.kind === "bar" && <BarChart series={series} unit={node.unit} />}
          {node.kind === "line" && <LineChart series={series} unit={node.unit} />}
          {node.kind === "pie" && <PieChart series={series} unit={node.unit} />}
        </svg>
        {legend}
      </div>
      <ul className="rich-sr-only">
        {series.map((point, index) => (
          <li key={`${point.label}-${index}`}>
            {point.label}：{formatValue(point.value, node.unit)}
          </li>
        ))}
      </ul>
    </figure>
  );
}

interface SeriesProps {
  series: ChartNode["series"];
  unit?: string;
}

function chartScale(series: SeriesProps["series"]) {
  const values = series.map(point => point.value);
  const min = Math.min(0, ...values);
  const max = Math.max(0, ...values);
  const height = VIEW_HEIGHT - PADDING.top - PADDING.bottom;
  const y = (value: number) =>
    VIEW_HEIGHT - PADDING.bottom - ((value - min) / (max - min || 1)) * height;
  return { max, baseline: y(0), y };
}

function BarChart({ series, unit }: SeriesProps) {
  const scale = chartScale(series);
  const { baseline } = scale;
  const plotWidth = VIEW_WIDTH - PADDING.left - PADDING.right;
  const slot = plotWidth / series.length;
  const barWidth = Math.min(slot * 0.58, 56);

  return (
    <g>
      <line
        className="rich-chart__axis"
        x1={PADDING.left}
        y1={baseline}
        x2={VIEW_WIDTH - PADDING.right}
        y2={baseline}
      />
      {series.map((point, index) => {
        const end = scale.y(point.value);
        const height = Math.abs(end - baseline);
        const x = PADDING.left + slot * index + (slot - barWidth) / 2;
        const y = Math.min(baseline, end);
        const isMax = point.value === scale.max;
        return (
          <g key={`${point.label}-${index}`}>
            <rect
              className={isMax ? "rich-chart__bar rich-chart__bar--max" : "rich-chart__bar"}
              x={x}
              y={y}
              width={barWidth}
              height={height}
              rx={4}
            />
            {series.length <= 6 && (
              <text className="rich-chart__value" x={x + barWidth / 2} y={point.value < 0 ? end + 12 : end - 6} textAnchor="middle">
                {formatValue(point.value, unit)}
              </text>
            )}
            <text
              className="rich-chart__tick"
              x={PADDING.left + slot * index + slot / 2}
              y={VIEW_HEIGHT - 10}
              textAnchor="middle"
            >
              {shortLabel(point.label)}
            </text>
          </g>
        );
      })}
    </g>
  );
}

function LineChart({ series, unit }: SeriesProps) {
  const scale = chartScale(series);
  const { baseline } = scale;
  const plotWidth = VIEW_WIDTH - PADDING.left - PADDING.right;
  const step = series.length > 1 ? plotWidth / (series.length - 1) : 0;
  const points = series.map((point, index) => ({
    x: series.length > 1 ? PADDING.left + step * index : VIEW_WIDTH / 2,
    y: scale.y(point.value),
    point,
  }));
  const path = points.map(({ x, y }) => `${x},${y}`).join(" ");

  return (
    <g>
      <line
        className="rich-chart__axis"
        x1={PADDING.left}
        y1={baseline}
        x2={VIEW_WIDTH - PADDING.right}
        y2={baseline}
      />
      {points.length > 1 && <polyline className="rich-chart__line" points={path} />}
      {points.map(({ x, y, point }, index) => (
        <g key={`${point.label}-${index}`}>
          <circle className="rich-chart__dot" cx={x} cy={y} r={4} />
          <text className="rich-chart__value" x={x} y={point.value < 0 ? y + 12 : y - 10} textAnchor="middle">
            {formatValue(point.value, unit)}
          </text>
          <text className="rich-chart__tick" x={x} y={VIEW_HEIGHT - 10} textAnchor="middle">
            {shortLabel(point.label)}
          </text>
        </g>
      ))}
    </g>
  );
}

function PieChart({ series, unit }: SeriesProps) {
  const total = series.reduce((sum, point) => sum + Math.max(point.value, 0), 0);
  const cx = 90;
  const cy = 110;
  const outer = 78;
  const inner = 46;
  const startAngle = (index: number): number =>
    -Math.PI / 2 +
    (series.slice(0, index).reduce((sum, point) => sum + Math.max(point.value, 0), 0) / total) *
      Math.PI *
      2;

  if (total <= 0) {
    return (
      <g>
        <circle className="rich-chart__donut-empty" cx={cx} cy={cy} r={(outer + inner) / 2} />
      </g>
    );
  }

  return (
    <g>
      {series.map((point, index) => {
        const angle = (Math.max(point.value, 0) / total) * Math.PI * 2;
        const start = startAngle(index);
        const largeArc = angle > Math.PI ? 1 : 0;
        const x1 = cx + outer * Math.cos(start);
        const y1 = cy + outer * Math.sin(start);
        const x2 = cx + outer * Math.cos(start + angle);
        const y2 = cy + outer * Math.sin(start + angle);
        const x3 = cx + inner * Math.cos(start + angle);
        const y3 = cy + inner * Math.sin(start + angle);
        const x4 = cx + inner * Math.cos(start);
        const y4 = cy + inner * Math.sin(start);
        const slice = index % SERIES_CLASS_COUNT;
        const path =
          angle >= Math.PI * 2 - 0.0001
            ? `M ${cx} ${cy - outer} A ${outer} ${outer} 0 1 1 ${cx} ${cy + outer} A ${outer} ${outer} 0 1 1 ${cx} ${cy - outer} Z`
            : `M ${x1} ${y1} A ${outer} ${outer} 0 ${largeArc} 1 ${x2} ${y2} L ${x3} ${y3} A ${inner} ${inner} 0 ${largeArc} 0 ${x4} ${y4} Z`;
        return (
          <path
            key={`${point.label}-${index}`}
            className={`rich-chart__slice rich-chart__slice--${slice}`}
            d={path}
          >
            <title>{`${point.label} ${formatValue(point.value, unit)}`}</title>
          </path>
        );
      })}
    </g>
  );
}

function PieLegend({ series, unit }: SeriesProps) {
  const total = series.reduce((sum, point) => sum + Math.max(point.value, 0), 0);
  return (
    <ul className="rich-chart__legend">
      {series.map((point, index) => {
        const percent = total > 0 ? Math.round((Math.max(point.value, 0) / total) * 100) : 0;
        return (
          <li className="rich-chart__legend-item" key={`${point.label}-${index}`}>
            <span
              className={`rich-chart__swatch rich-chart__slice--${index % SERIES_CLASS_COUNT}`}
              aria-hidden="true"
            />
            <span className="rich-chart__legend-label">{point.label}</span>
            <span className="rich-chart__legend-value">
              {formatValue(point.value, unit)} · {percent}%
            </span>
          </li>
        );
      })}
    </ul>
  );
}
