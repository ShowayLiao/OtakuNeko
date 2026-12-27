"use client";

// Shared accessible frame & modal zoom for rich charts and analytics (A–N).
// Reuses the portal dialog focus-trap/restore pattern from MediaDetailPanel.

import { Maximize2, X } from "lucide-react";
import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";

import { cx } from "../components/mediaUtils";

export interface AnalyticsLegendItem {
  key: string;
  label: string;
  color: string;
  active: boolean;
}

export interface AnalyticsFallbackTable {
  caption?: string;
  headers: readonly string[];
  rows: ReadonlyArray<readonly string[]>;
}

export interface AnalyticsFrameProps {
  title?: string;
  source?: string;
  dateRange?: string;
  testId?: string;
  className?: string;
  expandable?: boolean;
  empty?: boolean;
  emptyText?: string;
  legend?: AnalyticsLegendItem[];
  onToggleLegend?: (key: string) => void;
  fallbackTable?: AnalyticsFallbackTable;
  children: (ctx: { expanded: boolean }) => ReactNode;
}

const FOCUSABLE_SELECTOR = [
  "a[href]",
  "button:not([disabled])",
  "input:not([disabled])",
  "select:not([disabled])",
  "textarea:not([disabled])",
  '[tabindex]:not([tabindex="-1"])',
].join(",");

function trapFocus(event: KeyboardEvent, container: HTMLElement | null): void {
  if (!container) return;
  const focusables = Array.from(
    container.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR),
  ).filter((el) => el.getAttribute("aria-hidden") !== "true");
  if (focusables.length === 0) {
    event.preventDefault();
    return;
  }
  const first = focusables[0];
  const last = focusables[focusables.length - 1];
  const active = document.activeElement;
  if (event.shiftKey && (active === first || active === container)) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && active === last) {
    event.preventDefault();
    first.focus();
  }
}

function ExpandDialog({
  title,
  source,
  dateRange,
  onClose,
  children,
}: {
  title?: string;
  source?: string;
  dateRange?: string;
  onClose: () => void;
  children: ReactNode;
}) {
  const panelRef = useRef<HTMLDivElement | null>(null);
  const closeRef = useRef<HTMLButtonElement | null>(null);
  const returnFocusRef = useRef<HTMLElement | null>(null);
  const onCloseRef = useRef(onClose);
  const headingId = useId();

  useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  useEffect(() => {
    if (typeof document === "undefined") return;
    const active = document.activeElement;
    returnFocusRef.current =
      active instanceof HTMLElement && typeof active.focus === "function" ? active : null;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    closeRef.current?.focus();

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        onCloseRef.current();
        return;
      }
      if (event.key === "Tab") trapFocus(event, panelRef.current);
    };
    document.addEventListener("keydown", onKeyDown, true);
    return () => {
      document.removeEventListener("keydown", onKeyDown, true);
      document.body.style.overflow = previousOverflow;
      returnFocusRef.current?.focus();
    };
  }, []);

  if (typeof document === "undefined") return null;

  return createPortal(
    <div
      className="rich-detail-overlay"
      data-testid="rich-chart-zoom-overlay"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div
        ref={panelRef}
        className="rich-detail-panel rich-chart-zoom-panel"
        role="dialog"
        aria-modal="true"
        aria-labelledby={title ? headingId : undefined}
        aria-label={title ? undefined : "图表放大查看"}
        data-testid="rich-chart-zoom-dialog"
      >
        <div className="rich-chart-zoom-panel__head">
          <div className="rich-chart-zoom-panel__meta">
            {title && (
              <h3 id={headingId} className="rich-chart__title">
                {title}
              </h3>
            )}
            {(source || dateRange) && (
              <span className="rich-chart__source">
                {[dateRange, source ? `来源 ${source}` : ""].filter(Boolean).join(" · ")}
              </span>
            )}
          </div>
          <button
            ref={closeRef}
            type="button"
            className="rich-chart-zoom-panel__close"
            aria-label="关闭放大视图"
            data-testid="rich-chart-zoom-close"
            onClick={onClose}
          >
            <X size={16} aria-hidden="true" />
          </button>
        </div>
        <div className="rich-chart-zoom-panel__body">{children}</div>
      </div>
    </div>,
    document.body,
  );
}

export function AnalyticsFrame({
  title,
  source,
  dateRange,
  testId = "rich-analytics-card",
  className,
  expandable = true,
  empty = false,
  emptyText = "暂无足够数据",
  legend,
  onToggleLegend,
  fallbackTable,
  children,
}: AnalyticsFrameProps) {
  const [expanded, setExpanded] = useState(false);
  const close = useCallback(() => setExpanded(false), []);

  const hasHeader = Boolean(title || source || dateRange || (expandable && !empty));

  return (
    <figure className={cx("rich-chart", "rich-analytics", className)} data-testid={testId}>
      {hasHeader && (
        <figcaption
          className={cx(
            "rich-chart__caption",
            expandable && !empty && "rich-chart__caption--with-action",
          )}
        >
          <div className="rich-chart__heading-group">
            {title && <span className="rich-chart__title">{title}</span>}
            {(dateRange || source) && (
              <span className="rich-chart__meta-group">
                {dateRange && <span className="rich-chart__daterange">{dateRange}</span>}
                {source && <span className="rich-chart__source">来源 {source}</span>}
              </span>
            )}
          </div>
        </figcaption>
      )}

      {legend && legend.length > 0 && !empty && (
        <div className="rich-analytics-legend" role="group" aria-label="图例切换">
          {legend.map((entry) =>
            onToggleLegend ? (
              <button
                key={entry.key}
                type="button"
                className={cx(
                  "rich-analytics-legend__item",
                  !entry.active && "rich-analytics-legend__item--muted",
                )}
                aria-pressed={entry.active}
                onClick={() => onToggleLegend(entry.key)}
              >
                <span
                  className="rich-analytics-legend__swatch"
                  style={{ backgroundColor: entry.color }}
                  aria-hidden="true"
                />
                <span>{entry.label}</span>
              </button>
            ) : (
              <span key={entry.key} className="rich-analytics-legend__item">
                <span
                  className="rich-analytics-legend__swatch"
                  style={{ backgroundColor: entry.color }}
                  aria-hidden="true"
                />
                <span>{entry.label}</span>
              </span>
            ),
          )}
        </div>
      )}

      {empty ? (
        <div className="rich-analytics__empty" role="status" data-testid="rich-analytics-empty">
          {emptyText}
        </div>
      ) : (
        <div className="rich-analytics__body">{children({ expanded: false })}</div>
      )}

      {expandable && !empty && (
        <button
          type="button"
          className="rich-chart__expand-btn"
          aria-label={title ? `放大查看 ${title}` : "放大查看图表"}
          data-testid="rich-chart-expand"
          onClick={() => setExpanded(true)}
        >
          <Maximize2 size={13} aria-hidden="true" />
        </button>
      )}

      {fallbackTable && fallbackTable.rows.length > 0 && (
        <table className="rich-sr-only">
          {fallbackTable.caption && <caption>{fallbackTable.caption}</caption>}
          <thead>
            <tr>
              {fallbackTable.headers.map((header, idx) => (
                <th key={idx} scope="col">
                  {header}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {fallbackTable.rows.map((row, rowIdx) => (
              <tr key={rowIdx}>
                {row.map((cell, cellIdx) =>
                  cellIdx === 0 ? (
                    <th key={cellIdx} scope="row">
                      {cell}
                    </th>
                  ) : (
                    <td key={cellIdx}>{cell}</td>
                  ),
                )}
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {expanded && (
        <ExpandDialog title={title} source={source} dateRange={dateRange} onClose={close}>
          {children({ expanded: true })}
        </ExpandDialog>
      )}
    </figure>
  );
}
