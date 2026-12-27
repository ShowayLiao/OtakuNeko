// Shared pure layout & formatting helpers for rich charts (#59 item 08 / 11).
// Zero external dependencies; deterministic in SSR and jsdom.

import { useEffect, useState, type RefObject } from "react";

export const DEFAULT_CHART_WIDTH = 480;

/**
 * Estimates visual column width for mixed CJK/ASCII labels.
 * Fullwidth/CJK code points count as 2 units; ASCII/narrow chars count as 1.
 */
export function displayWidth(text: string): number {
  let width = 0;
  for (const ch of Array.from(text)) {
    const code = ch.codePointAt(0) ?? 0;
    if (
      (code >= 0x1100 && code <= 0x115f) ||
      (code >= 0x2e80 && code <= 0xa4cf) ||
      (code >= 0xac00 && code <= 0xd7a3) ||
      (code >= 0xf900 && code <= 0xfaff) ||
      (code >= 0xfe10 && code <= 0xfe6f) ||
      (code >= 0xff00 && code <= 0xff60) ||
      (code >= 0xffe0 && code <= 0xffe6) ||
      (code >= 0x20000 && code <= 0x2fffd) ||
      (code >= 0x30000 && code <= 0x3fffd)
    ) {
      width += 2;
    } else {
      width += 1;
    }
  }
  return width;
}

/**
 * Truncates text by visual display width and appends an ellipsis if needed.
 * Always preserves full text separately via `<title>`, tooltip, and fallback table.
 */
export function truncateByWidth(text: string, maxUnits: number): string {
  if (maxUnits <= 1) return text.length > 0 ? "…" : "";
  if (displayWidth(text) <= maxUnits) return text;
  let used = 0;
  const out: string[] = [];
  for (const ch of Array.from(text)) {
    const w = displayWidth(ch);
    if (used + w > maxUnits - 1) break;
    out.push(ch);
    used += w;
  }
  return `${out.join("")}…`;
}

/**
 * Wraps a label into at most `maxLines` lines fitting `maxUnitsPerLine`,
 * ellipsizing only the final line when still overflowing.
 */
export function wrapLabelByWidth(
  text: string,
  maxUnitsPerLine: number,
  maxLines = 2,
): string[] {
  const safeMax = Math.max(4, maxUnitsPerLine);
  const chars = Array.from(text);
  if (chars.length === 0) return [""];
  if (maxLines <= 1) return [truncateByWidth(text, safeMax)];

  const lines: string[] = [];
  let cursor = 0;
  while (cursor < chars.length && lines.length < maxLines) {
    if (lines.length === maxLines - 1) {
      const rest = chars.slice(cursor).join("");
      lines.push(truncateByWidth(rest, safeMax));
      break;
    }
    let used = 0;
    let end = cursor;
    let lastSpace = -1;
    while (end < chars.length) {
      const w = displayWidth(chars[end]);
      if (used + w > safeMax) break;
      if (chars[end] === " " || chars[end] === "·" || chars[end] === "-" || chars[end] === "：") {
        lastSpace = end;
      }
      used += w;
      end += 1;
    }
    if (end === chars.length) {
      lines.push(chars.slice(cursor).join(""));
      break;
    }
    if (lastSpace > cursor && lastSpace - cursor >= Math.floor((end - cursor) * 0.4)) {
      lines.push(chars.slice(cursor, lastSpace + 1).join("").trimEnd());
      cursor = lastSpace + 1;
      while (cursor < chars.length && chars[cursor] === " ") cursor += 1;
    } else {
      lines.push(chars.slice(cursor, Math.max(cursor + 1, end)).join(""));
      cursor = Math.max(cursor + 1, end);
    }
  }
  return lines.filter((line) => line.length > 0);
}

/**
 * Decides whether a bar chart should prefer horizontal layout to avoid
 * overlapping axis labels (especially long CJK anime titles or Top-10 lists).
 */
export function shouldUseHorizontalBar(
  labels: readonly string[],
  containerWidth = DEFAULT_CHART_WIDTH,
): boolean {
  if (labels.length === 0) return false;
  const maxWidth = labels.reduce((m, label) => Math.max(m, displayWidth(label)), 0);
  if (maxWidth > 10) return true;
  if (labels.length >= 7) return true;
  const avgSlotPx = Math.max(containerWidth - 48, 120) / labels.length;
  const neededPx = maxWidth * 6.5 + 12;
  return neededPx > avgSlotPx;
}

/**
 * Computes which tick indices remain visible on a horizontal X axis so adjacent
 * labels never collide at 320px / 768px / 1280px widths.
 */
export function computeVisibleTickStep(
  count: number,
  plotWidth: number,
  minSpacingPx = 54,
): number {
  if (count <= 1) return 1;
  const maxTicks = Math.max(2, Math.floor(plotWidth / minSpacingPx));
  if (count <= maxTicks) return 1;
  return Math.ceil((count - 1) / (maxTicks - 1));
}

export function formatChartValue(value: number, unit?: string): string {
  const num = Number.isFinite(value) ? value.toLocaleString("zh-CN") : String(value);
  return `${num}${unit ?? ""}`;
}

export function estimateTextPx(text: string, fontSizePx = 11): number {
  return Math.ceil(displayWidth(text) * (fontSizePx * 0.56));
}

/**
 * Tracks a chart container's rendered width via ResizeObserver when available.
 * Falls back cleanly to `fallbackWidth` in SSR and jsdom.
 */
export function useContainerWidth(
  ref: RefObject<HTMLElement | null>,
  fallbackWidth = DEFAULT_CHART_WIDTH,
): number {
  const [width, setWidth] = useState(fallbackWidth);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const measure = () => {
      const next = Math.round(el.getBoundingClientRect().width || el.clientWidth || 0);
      if (next > 0) setWidth(next);
    };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver((entries) => {
      const entry = entries[0];
      const next = Math.round(entry?.contentRect.width ?? 0);
      if (next > 0) setWidth(next);
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, [ref]);

  return width;
}

/** Palette classes mapped to theme-aware CSS custom properties. */
export const CHART_SERIES_COUNT = 6;

export function seriesColorVar(index: number): string {
  return `var(--rich-chart-series-${((index % CHART_SERIES_COUNT) + CHART_SERIES_COUNT) % CHART_SERIES_COUNT})`;
}
