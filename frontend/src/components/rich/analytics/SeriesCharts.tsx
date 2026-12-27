"use client";

// D (LineTrendChart), G (AreaChart), H (RadarChart), L (ScatterChart).
// Zero external dependencies; never zero-fills missing line/area/radar points.

import { useRef, useState } from "react";

import {
  computeVisibleTickStep,
  formatChartValue,
  seriesColorVar,
  truncateByWidth,
  useContainerWidth,
} from "../components/chartUtils";
import { AnalyticsFrame } from "./AnalyticsFrame";
import type {
  MultiSeriesChartProps,
  RadarChartProps,
  ScatterChartProps,
} from "./types";

const HEIGHT = 220;
const PAD = { top: 20, right: 20, bottom: 40, left: 42 };

function toggleKey(set: ReadonlySet<string>, key: string): Set<string> {
  const next = new Set(set);
  if (next.has(key)) next.delete(key);
  else next.add(key);
  return next;
}

/** Splits a series into contiguous valid segments so nulls leave visible gaps. */
function buildLineSegments(
  points: ReadonlyArray<{ x: number; y: number | null }>,
): Array<Array<{ x: number; y: number }>> {
  const segments: Array<Array<{ x: number; y: number }>> = [];
  let current: Array<{ x: number; y: number }> = [];
  for (const pt of points) {
    if (pt.y === null || !Number.isFinite(pt.y)) {
      if (current.length > 0) {
        segments.push(current);
        current = [];
      }
    } else {
      current.push({ x: pt.x, y: pt.y });
    }
  }
  if (current.length > 0) segments.push(current);
  return segments;
}

function SharedLineAreaChart({
  series,
  title,
  unit,
  source,
  dateRange,
  className,
  expandable = true,
  filled,
  testId,
}: MultiSeriesChartProps & { filled: boolean; testId: string }) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const width = useContainerWidth(containerRef, 480);
  const [hidden, setHidden] = useState<ReadonlySet<string>>(() => new Set());
  const [tooltip, setTooltip] = useState<string | null>(null);

  const labels = Array.from(
    new Set(series.flatMap((s) => s.points.map((p) => p.label))),
  );
  const validValues = series
    .filter((s) => !hidden.has(s.key))
    .flatMap((s) =>
      s.points
        .map((p) => p.value)
        .filter((v): v is number => typeof v === "number" && Number.isFinite(v)),
    );
  const hasAnyData = series.some((s) =>
    s.points.some((p) => typeof p.value === "number" && Number.isFinite(p.value)),
  );

  const legend = series.map((s, idx) => ({
    key: s.key,
    label: s.label,
    color: seriesColorVar(idx),
    active: !hidden.has(s.key),
  }));

  const fallbackRows = labels.map((label) => [
    label,
    ...series.map((s) => {
      const pt = s.points.find((p) => p.label === label);
      return pt && typeof pt.value === "number" && Number.isFinite(pt.value)
        ? formatChartValue(pt.value, unit)
        : "缺测";
    }),
  ]);

  return (
    <AnalyticsFrame
      title={title}
      source={source}
      dateRange={dateRange}
      testId={testId}
      className={className}
      expandable={expandable}
      empty={!hasAnyData || labels.length === 0}
      emptyText={filled ? "暂无足够面积图数据" : "暂无足够趋势数据"}
      legend={series.length > 0 ? legend : undefined}
      onToggleLegend={(key) => setHidden((prev) => toggleKey(prev, key))}
      fallbackTable={
        hasAnyData
          ? {
              caption: title ?? (filled ? "面积图数据" : "折线图数据"),
              headers: ["时间", ...series.map((s) => s.label)],
              rows: fallbackRows,
            }
          : undefined
      }
    >
      {({ expanded }) => {
        const w = Math.max(300, expanded ? Math.max(width, 640) : width);
        const plotW = w - PAD.left - PAD.right;
        const plotH = HEIGHT - PAD.top - PAD.bottom;
        const min = validValues.length > 0 ? Math.min(0, ...validValues) : 0;
        const max = validValues.length > 0 ? Math.max(0, ...validValues) : 1;
        const span = max - min || 1;
        const yFor = (val: number) => HEIGHT - PAD.bottom - ((val - min) / span) * plotH;
        const baselineY = yFor(0);
        const step = labels.length > 1 ? plotW / (labels.length - 1) : 0;
        const xFor = (i: number) => (labels.length > 1 ? PAD.left + i * step : PAD.left + plotW / 2);
        const tickStep = computeVisibleTickStep(labels.length, plotW, 56);
        const maxTickUnits = Math.max(6, Math.floor((Math.max(step, 48) * tickStep - 6) / 6));

        return (
          <div ref={expanded ? undefined : containerRef} className="rich-chart__body">
            <svg
              className="rich-chart__svg"
              viewBox={`0 0 ${w} ${HEIGHT}`}
              role="img"
              aria-label={`${title ?? (filled ? "面积图" : "折线图")}，缺测点保留断口不补零`}
              onMouseLeave={() => setTooltip(null)}
            >
              {[min, (min + max) / 2, max].map((tick, idx) => (
                <g key={idx}>
                  <line
                    className="rich-chart__gridline"
                    x1={PAD.left}
                    y1={yFor(tick)}
                    x2={w - PAD.right}
                    y2={yFor(tick)}
                  />
                  <text
                    className="rich-chart__tick"
                    x={PAD.left - 6}
                    y={yFor(tick) + 3.5}
                    textAnchor="end"
                  >
                    {Number.isInteger(tick) ? tick : tick.toFixed(1)}
                  </text>
                </g>
              ))}

              <line
                className="rich-chart__axis"
                x1={PAD.left}
                y1={baselineY}
                x2={w - PAD.right}
                y2={baselineY}
              />

              {labels.map((label, idx) =>
                idx % tickStep === 0 || idx === labels.length - 1 ? (
                  <text
                    key={`${label}-${idx}`}
                    className="rich-chart__tick"
                    x={xFor(idx)}
                    y={HEIGHT - 12}
                    textAnchor="middle"
                  >
                    {truncateByWidth(label, maxTickUnits)}
                  </text>
                ) : null,
              )}

              {series.map((s, sIdx) => {
                if (hidden.has(s.key)) return null;
                const color = seriesColorVar(sIdx);
                const mapped = labels.map((label, idx) => {
                  const pt = s.points.find((p) => p.label === label);
                  const val =
                    pt && typeof pt.value === "number" && Number.isFinite(pt.value)
                      ? pt.value
                      : null;
                  return { x: xFor(idx), y: val === null ? null : yFor(val), label, val };
                });
                const segments = buildLineSegments(mapped);
                return (
                  <g key={s.key} data-series={s.key}>
                    {filled &&
                      segments.map((seg, segIdx) => {
                        if (seg.length < 2) return null;
                        const d =
                          `M ${seg[0].x} ${baselineY} ` +
                          seg.map((pt) => `L ${pt.x} ${pt.y}`).join(" ") +
                          ` L ${seg[seg.length - 1].x} ${baselineY} Z`;
                        return (
                          <path
                            key={`area-${segIdx}`}
                            className="rich-analytics__area"
                            data-testid="rich-area-segment"
                            d={d}
                            fill={color}
                          />
                        );
                      })}
                    {segments.map((seg, segIdx) =>
                      seg.length > 1 ? (
                        <polyline
                          key={`line-${segIdx}`}
                          className="rich-analytics__line"
                          data-testid={filled ? "rich-area-line" : "rich-line-segment"}
                          fill="none"
                          stroke={color}
                          strokeWidth={2.2}
                          points={seg.map((pt) => `${pt.x},${pt.y}`).join(" ")}
                        />
                      ) : null,
                    )}
                    {mapped.map((pt, pIdx) => {
                      if (pt.y === null || pt.val === null) return null;
                      const msg = `${s.label} · ${pt.label}：${formatChartValue(pt.val, unit)}`;
                      return (
                        <circle
                          key={`${s.key}-${pIdx}`}
                          cx={pt.x}
                          cy={pt.y}
                          r={3.8}
                          fill={color}
                          className="rich-chart__dot"
                          style={{ fill: color }}
                          tabIndex={0}
                          aria-label={msg}
                          onMouseEnter={() => setTooltip(msg)}
                          onFocus={() => setTooltip(msg)}
                          onBlur={() => setTooltip(null)}
                        >
                          <title>{msg}</title>
                        </circle>
                      );
                    })}
                  </g>
                );
              })}
            </svg>
            {tooltip && (
              <div className="rich-chart__tooltip" role="status" aria-live="polite">
                {tooltip}
              </div>
            )}
          </div>
        );
      }}
    </AnalyticsFrame>
  );
}

/** D — 折线图（缺测点保留断口，不补零） */
export function LineTrendChart(props: MultiSeriesChartProps) {
  return <SharedLineAreaChart {...props} filled={false} testId="rich-line-trend" />;
}

/** G — 面积图（缺测点保留断口，不补零） */
export function AreaChart(props: MultiSeriesChartProps) {
  return <SharedLineAreaChart {...props} filled testId="rich-area-chart" />;
}

/** H — 雷达图（共享刻度，不足 3 维诚实提示） */
export function RadarChart({
  dimensions,
  series,
  max,
  title,
  unit,
  source,
  dateRange,
  className,
  expandable = true,
}: RadarChartProps) {
  const [hidden, setHidden] = useState<ReadonlySet<string>>(() => new Set());
  const [tooltip, setTooltip] = useState<string | null>(null);

  const allValues = series.flatMap((s) =>
    dimensions
      .map((d) => s.values[d.key])
      .filter((v): v is number => typeof v === "number" && Number.isFinite(v) && v >= 0),
  );
  const insufficient = dimensions.length < 3 || series.length === 0 || allValues.length === 0;
  const scaleMax =
    typeof max === "number" && Number.isFinite(max) && max > 0
      ? max
      : Math.max(1, ...allValues);

  const legend = series.map((s, idx) => ({
    key: s.key,
    label: s.label,
    color: seriesColorVar(idx),
    active: !hidden.has(s.key),
  }));

  const fallbackRows = dimensions.map((dim) => [
    dim.label,
    ...series.map((s) => {
      const v = s.values[dim.key];
      return typeof v === "number" && Number.isFinite(v)
        ? formatChartValue(v, unit)
        : "缺测";
    }),
  ]);

  return (
    <AnalyticsFrame
      title={title}
      source={source}
      dateRange={dateRange}
      testId="rich-radar-chart"
      className={className}
      expandable={expandable}
      empty={insufficient}
      emptyText="雷达图至少需要 3 个有效维度数据"
      legend={series.length > 0 ? legend : undefined}
      onToggleLegend={(key) => setHidden((prev) => toggleKey(prev, key))}
      fallbackTable={
        !insufficient
          ? {
              caption: title ?? "雷达图数据",
              headers: ["维度", ...series.map((s) => s.label)],
              rows: fallbackRows,
            }
          : undefined
      }
    >
      {() => {
        const size = 280;
        const cx = size / 2;
        const cy = size / 2;
        const radius = 88;
        const angleFor = (idx: number) =>
          -Math.PI / 2 + (idx / dimensions.length) * Math.PI * 2;
        const pointAt = (idx: number, ratio: number) => ({
          x: cx + Math.cos(angleFor(idx)) * radius * ratio,
          y: cy + Math.sin(angleFor(idx)) * radius * ratio,
        });

        return (
          <div className="rich-chart__body">
            <svg
              className="rich-chart__svg rich-analytics__radar-svg"
              viewBox={`0 0 ${size} ${size}`}
              role="img"
              aria-label={`${title ?? "雷达图"}，刻度上限 ${formatChartValue(scaleMax, unit)}`}
              onMouseLeave={() => setTooltip(null)}
            >
              {[0.25, 0.5, 0.75, 1].map((level) => (
                <polygon
                  key={level}
                  className="rich-analytics__radar-ring"
                  points={dimensions
                    .map((_, idx) => {
                      const p = pointAt(idx, level);
                      return `${p.x},${p.y}`;
                    })
                    .join(" ")}
                />
              ))}

              {dimensions.map((dim, idx) => {
                const outer = pointAt(idx, 1);
                const labelPt = pointAt(idx, 1.24);
                return (
                  <g key={dim.key}>
                    <line
                      className="rich-chart__gridline"
                      x1={cx}
                      y1={cy}
                      x2={outer.x}
                      y2={outer.y}
                    />
                    <text
                      className="rich-chart__tick"
                      x={labelPt.x}
                      y={labelPt.y + 3}
                      textAnchor="middle"
                    >
                      {truncateByWidth(dim.label, 8)}
                    </text>
                  </g>
                );
              })}

              {series.map((s, sIdx) => {
                if (hidden.has(s.key)) return null;
                const color = seriesColorVar(sIdx);
                const coords = dimensions.map((dim, idx) => {
                  const v = s.values[dim.key];
                  if (typeof v !== "number" || !Number.isFinite(v) || v < 0) return null;
                  return {
                    ...pointAt(idx, Math.min(1, v / scaleMax)),
                    dim,
                    val: v,
                  };
                });
                const complete = coords.every((c) => c !== null);
                const validCoords = coords.filter((c): c is NonNullable<typeof c> => c !== null);
                return (
                  <g key={s.key} data-series={s.key}>
                    {complete && (
                      <polygon
                        className="rich-analytics__radar-poly"
                        points={validCoords.map((c) => `${c.x},${c.y}`).join(" ")}
                        fill={color}
                        stroke={color}
                      />
                    )}
                    {validCoords.map((c) => {
                      const msg = `${s.label} · ${c.dim.label}：${formatChartValue(c.val, unit)}`;
                      return (
                        <circle
                          key={`${s.key}-${c.dim.key}`}
                          cx={c.x}
                          cy={c.y}
                          r={3.5}
                          fill={color}
                          tabIndex={0}
                          aria-label={msg}
                          onMouseEnter={() => setTooltip(msg)}
                          onFocus={() => setTooltip(msg)}
                          onBlur={() => setTooltip(null)}
                        >
                          <title>{msg}</title>
                        </circle>
                      );
                    })}
                  </g>
                );
              })}
            </svg>
            {tooltip && (
              <div className="rich-chart__tooltip" role="status" aria-live="polite">
                {tooltip}
              </div>
            )}
          </div>
        );
      }}
    </AnalyticsFrame>
  );
}

/** L — 散点图（成对数值，明确横纵轴单位） */
export function ScatterChart({
  series,
  xLabel,
  yLabel,
  xUnit,
  yUnit,
  title,
  source,
  dateRange,
  className,
  expandable = true,
}: ScatterChartProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const width = useContainerWidth(containerRef, 480);
  const [hidden, setHidden] = useState<ReadonlySet<string>>(() => new Set());
  const [tooltip, setTooltip] = useState<string | null>(null);

  const allPoints = series.flatMap((s) =>
    s.points.filter((p) => Number.isFinite(p.x) && Number.isFinite(p.y)),
  );
  const empty = allPoints.length === 0;

  const legend = series.map((s, idx) => ({
    key: s.key,
    label: s.label,
    color: seriesColorVar(idx),
    active: !hidden.has(s.key),
  }));

  const fallbackRows = series.flatMap((s) =>
    s.points
      .filter((p) => Number.isFinite(p.x) && Number.isFinite(p.y))
      .map((p) => [
        p.label ?? s.label,
        formatChartValue(p.x, xUnit),
        formatChartValue(p.y, yUnit),
      ]),
  );

  return (
    <AnalyticsFrame
      title={title}
      source={source}
      dateRange={dateRange}
      testId="rich-scatter-chart"
      className={className}
      expandable={expandable}
      empty={empty}
      emptyText="暂无散点分布数据"
      legend={series.length > 0 ? legend : undefined}
      onToggleLegend={(key) => setHidden((prev) => toggleKey(prev, key))}
      fallbackTable={
        !empty
          ? {
              caption: title ?? "散点图数据",
              headers: ["项目", `${xLabel}${xUnit ? ` (${xUnit})` : ""}`, `${yLabel}${yUnit ? ` (${yUnit})` : ""}`],
              rows: fallbackRows,
            }
          : undefined
      }
    >
      {({ expanded }) => {
        const w = Math.max(300, expanded ? Math.max(width, 640) : width);
        const h = 230;
        const pad = { top: 18, right: 20, bottom: 44, left: 48 };
        const plotW = w - pad.left - pad.right;
        const plotH = h - pad.top - pad.bottom;
        const minX = Math.min(...allPoints.map((p) => p.x));
        const maxX = Math.max(...allPoints.map((p) => p.x));
        const minY = Math.min(...allPoints.map((p) => p.y));
        const maxY = Math.max(...allPoints.map((p) => p.y));
        const xSpan = maxX - minX || 1;
        const ySpan = maxY - minY || 1;
        const xFor = (val: number) =>
          maxX === minX ? pad.left + plotW / 2 : pad.left + ((val - minX) / xSpan) * plotW;
        const yFor = (val: number) =>
          maxY === minY ? pad.top + plotH / 2 : pad.top + plotH - ((val - minY) / ySpan) * plotH;

        return (
          <div ref={expanded ? undefined : containerRef} className="rich-chart__body">
            <svg
              className="rich-chart__svg"
              viewBox={`0 0 ${w} ${h}`}
              role="img"
              aria-label={`${title ?? "散点图"}，横轴 ${xLabel}，纵轴 ${yLabel}`}
              onMouseLeave={() => setTooltip(null)}
            >
              <line className="rich-chart__axis" x1={pad.left} y1={pad.top} x2={pad.left} y2={h - pad.bottom} />
              <line className="rich-chart__axis" x1={pad.left} y1={h - pad.bottom} x2={w - pad.right} y2={h - pad.bottom} />

              {[minY, maxY].map((val, i) => (
                <text key={`y-${i}`} className="rich-chart__tick" x={pad.left - 6} y={yFor(val) + 3} textAnchor="end">
                  {formatChartValue(val, yUnit)}
                </text>
              ))}
              {[minX, maxX].map((val, i) => (
                <text key={`x-${i}`} className="rich-chart__tick" x={xFor(val)} y={h - pad.bottom + 14} textAnchor="middle">
                  {formatChartValue(val, xUnit)}
                </text>
              ))}

              <text className="rich-chart__axis-label" x={pad.left + plotW / 2} y={h - 6} textAnchor="middle">
                {xLabel}{xUnit ? ` (${xUnit})` : ""}
              </text>
              <text
                className="rich-chart__axis-label"
                x={12}
                y={pad.top + plotH / 2}
                textAnchor="middle"
                transform={`rotate(-90 12 ${pad.top + plotH / 2})`}
              >
                {yLabel}{yUnit ? ` (${yUnit})` : ""}
              </text>

              {series.map((s, sIdx) => {
                if (hidden.has(s.key)) return null;
                const color = seriesColorVar(sIdx);
                return (
                  <g key={s.key} data-series={s.key}>
                    {s.points.map((pt, pIdx) => {
                      if (!Number.isFinite(pt.x) || !Number.isFinite(pt.y)) return null;
                      const msg = `${pt.label ?? s.label}：${xLabel} ${formatChartValue(pt.x, xUnit)}，${yLabel} ${formatChartValue(pt.y, yUnit)}`;
                      return (
                        <circle
                          key={`${s.key}-${pIdx}`}
                          cx={xFor(pt.x)}
                          cy={yFor(pt.y)}
                          r={4.5}
                          fill={color}
                          fillOpacity={0.82}
                          tabIndex={0}
                          aria-label={msg}
                          onMouseEnter={() => setTooltip(msg)}
                          onFocus={() => setTooltip(msg)}
                          onBlur={() => setTooltip(null)}
                        >
                          <title>{msg}</title>
                        </circle>
                      );
                    })}
                  </g>
                );
              })}
            </svg>
            {tooltip && (
              <div className="rich-chart__tooltip" role="status" aria-live="polite">
                {tooltip}
              </div>
            )}
          </div>
        );
      }}
    </AnalyticsFrame>
  );
}
