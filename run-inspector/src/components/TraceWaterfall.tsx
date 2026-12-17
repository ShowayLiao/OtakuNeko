/**
 * Trace waterfall (RI V2-1 / V2-7).
 *
 * One evidence-time model drives both the timeline and the text table. The main
 * axis is relative to the run start; absolute UTC times live in tooltips, row
 * details and the table. Bars are positioned by evidence time only — an untimed
 * operation has no coordinate and is rendered in its own section.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type {
  KeyboardEvent as ReactKeyboardEvent,
  MouseEvent as ReactMouseEvent,
} from "react";
import type { OperationKind } from "../api/contract";
import { OPERATION_KINDS } from "../api/contract";
import {
  formatDurationMs,
  formatUtc,
  operationKindLabel,
  operationStateLabel,
} from "../lib/format";
import type { TraceState } from "../stores/traceReducer";
import {
  buildTicks,
  buildWaterfall,
  fitRange,
  formatAxisOffset,
  rowPositionInRange,
  slowCallRange,
  sortWaterfallRows,
  zoomTimeRange,
} from "../trace/traceModel";
import type { RowPosition, SortMode, TimeRange, WaterfallRow } from "../trace/traceModel";
import "./../trace/traceV2.css";
import type { Selection } from "../types";

interface Props {
  trace: TraceState;
  selection: Selection | null;
  onSelect: (selection: Selection) => void;
  /** Accepted for compatibility; client time is never used as evidence. */
  nowMs?: number;
}

interface TraceViewState {
  mode: "timeline" | "table";
  range: TimeRange | null;
  sort: SortMode;
  kind: OperationKind | "all";
  search: string;
  slowestCursor: number;
}

type DragState =
  | { kind: "pan"; startClientX: number; startRange: TimeRange; width: number }
  | { kind: "brush"; anchorMs: number; currentMs: number };

const DEFAULT_VIEW_STATE: TraceViewState = {
  mode: "timeline",
  range: null,
  sort: "execution",
  kind: "all",
  search: "",
  slowestCursor: 0,
};

const VIEW_STATE_BY_RUN = new Map<string, TraceViewState>();

function readViewState(runId: string): TraceViewState {
  const saved = VIEW_STATE_BY_RUN.get(runId);
  return saved
    ? { ...saved, range: saved.range === null ? null : { ...saved.range } }
    : { ...DEFAULT_VIEW_STATE };
}

function writeViewState(runId: string, state: TraceViewState): void {
  VIEW_STATE_BY_RUN.set(runId, {
    ...state,
    range: state.range === null ? null : { ...state.range },
  });
}

/** Test hook: drop saved per-run range/search state. */
export function resetTraceViewState(): void {
  VIEW_STATE_BY_RUN.clear();
}

function clampFraction(value: number): number {
  return Math.min(1, Math.max(0, value));
}

function axisFraction(element: HTMLElement | null, clientX: number): number {
  if (element === null) return 0.5;
  const rect = element.getBoundingClientRect();
  const width = rect.width > 0 ? rect.width : 1000;
  const left = rect.width > 0 ? rect.left : 0;
  return clampFraction((clientX - left) / width);
}

function absoluteTime(ms: number | null): string {
  return ms === null ? "—" : formatUtc(new Date(ms).toISOString());
}

function Stat({
  label,
  value,
  partial,
}: {
  label: string;
  value: string;
  partial: boolean;
}) {
  return (
    <span className={`trace-stat${partial ? " is-partial" : ""}`}>
      <span className="trace-stat-label">{label}</span>{" "}
      <span className="trace-stat-value">
        {value}
        {partial ? " (partial)" : ""}
      </span>
    </span>
  );
}

export function TraceWaterfall({ trace, selection, onSelect }: Props) {
  const runKey = trace.runId;
  const model = useMemo(() => buildWaterfall(trace), [trace]);
  const [view, setView] = useState<TraceViewState>(() => readViewState(runKey));

  const viewRunRef = useRef(runKey);
  if (viewRunRef.current !== runKey) {
    // Restore the saved range/search for the newly selected run.
    viewRunRef.current = runKey;
    setView(readViewState(runKey));
  }

  const updateView = useCallback(
    (patch: Partial<TraceViewState>) => {
      setView((previous) => {
        const next = { ...previous, ...patch };
        writeViewState(runKey, next);
        return next;
      });
    },
    [runKey],
  );

  const fullStart = model.domainStartMs;
  const fullEnd = model.domainStartMs + model.spanMs;
  const fullSpan = Math.max(1, fullEnd - fullStart);
  const minSpan = Math.max(1, Math.min(1000, model.spanMs / 1000));
  const activeRange: TimeRange =
    view.range === null
      ? { startMs: fullStart, endMs: fullEnd }
      : fitRange(view.range.startMs, view.range.endMs, fullStart, fullEnd, minSpan);

  const plotRef = useRef<HTMLDivElement | null>(null);
  const ticksRef = useRef<HTMLDivElement | null>(null);
  const overviewRef = useRef<HTMLDivElement | null>(null);
  const activeRangeRef = useRef(activeRange);
  activeRangeRef.current = activeRange;

  const [drag, setDrag] = useState<DragState | null>(null);
  const dragRef = useRef<DragState | null>(null);
  const applyDrag = useCallback((next: DragState | null) => {
    dragRef.current = next;
    setDrag(next);
  }, []);

  const wheelHandlerRef = useRef<(clientX: number, deltaY: number) => void>(() => undefined);
  wheelHandlerRef.current = (clientX: number, deltaY: number) => {
    const fraction = axisFraction(ticksRef.current, clientX);
    const factor = deltaY < 0 ? 0.8 : 1.25;
    updateView({
      range: zoomTimeRange(activeRangeRef.current, fraction, factor, fullStart, fullEnd, minSpan),
    });
  };

  useEffect(() => {
    const plot = plotRef.current;
    if (plot === null || view.mode !== "timeline") return;
    const onWheel = (event: WheelEvent) => {
      event.preventDefault();
      wheelHandlerRef.current(event.clientX, event.deltaY);
    };
    plot.addEventListener("wheel", onWheel, { passive: false });
    return () => plot.removeEventListener("wheel", onWheel);
  }, [view.mode, model.domainStartMs, model.spanMs]);

  useEffect(() => {
    if (drag === null) return;
    const onMove = (event: MouseEvent) => {
      const current = dragRef.current;
      if (current === null) return;
      if (current.kind === "brush") {
        const fraction = axisFraction(overviewRef.current, event.clientX);
        applyDrag({ ...current, currentMs: fullStart + fullSpan * fraction });
        return;
      }
      const width = current.width > 0 ? current.width : 1000;
      const fraction = (event.clientX - current.startClientX) / width;
      const shift = -fraction * (current.startRange.endMs - current.startRange.startMs);
      updateView({
        range: fitRange(
          current.startRange.startMs + shift,
          current.startRange.endMs + shift,
          fullStart,
          fullEnd,
          minSpan,
        ),
      });
    };
    const onUp = () => {
      const current = dragRef.current;
      if (current !== null && current.kind === "brush") {
        const startMs = Math.min(current.anchorMs, current.currentMs);
        const endMs = Math.max(current.anchorMs, current.currentMs);
        if (endMs - startMs >= minSpan * 0.5) {
          updateView({ range: fitRange(startMs, endMs, fullStart, fullEnd, minSpan) });
        }
      }
      applyDrag(null);
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
    return () => {
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
    };
  }, [drag, applyDrag, updateView, fullStart, fullEnd, fullSpan, minSpan]);

  const selectRow = useCallback(
    (row: WaterfallRow) => {
      onSelect({ kind: "operation", id: row.operationId });
    },
    [onSelect],
  );

  const focusRow = useCallback(
    (row: WaterfallRow) => {
      if (row.renderStartMs === null || row.renderEndMs === null) return;
      let start = row.renderStartMs;
      let end = row.renderEndMs;
      if (end - start < minSpan) {
        const center = (start + end) / 2;
        start = center - minSpan / 2;
        end = center + minSpan / 2;
      }
      const pad = Math.max((end - start) * 0.05, 50);
      updateView({ range: fitRange(start - pad, end + pad, fullStart, fullEnd, minSpan) });
    },
    [fullStart, fullEnd, minSpan, updateView],
  );

  const filteredRows = useMemo(() => {
    const search = view.search.trim().toLowerCase();
    return model.rows.filter((row) => {
      if (view.kind !== "all" && row.kind !== view.kind) return false;
      if (search === "") return true;
      const haystack = [
        row.operationId,
        row.kind,
        row.state,
        row.interval,
        row.title,
        row.startLabel,
        row.endLabel,
        row.flags.join(" "),
      ]
        .join(" ")
        .toLowerCase();
      return haystack.includes(search);
    });
  }, [model.rows, view.kind, view.search]);

  const sortedRows = useMemo(
    () => sortWaterfallRows(filteredRows, view.sort),
    [filteredRows, view.sort],
  );
  const untimedRows = useMemo(() => sortedRows.filter((row) => row.untimed), [sortedRows]);

  const timelineRows = useMemo(() => {
    if (view.mode !== "timeline") return [];
    return sortedRows.flatMap((row) => {
      const position = rowPositionInRange(row, activeRange.startMs, activeRange.endMs);
      return position === null ? [] : [{ row, position }];
    });
  }, [sortedRows, view.mode, activeRange.startMs, activeRange.endMs]);

  const activeTicks = useMemo(
    () => buildTicks(activeRange.startMs, activeRange.endMs, model.axisOriginMs, 5),
    [activeRange.startMs, activeRange.endMs, model.axisOriginMs],
  );
  const overviewTicks = useMemo(
    () => buildTicks(fullStart, fullEnd, model.axisOriginMs, 5),
    [fullStart, fullEnd, model.axisOriginMs],
  );

  const windowLeftPercent = ((activeRange.startMs - fullStart) / fullSpan) * 100;
  const windowWidthPercent = Math.max(
    0.6,
    ((activeRange.endMs - activeRange.startMs) / fullSpan) * 100,
  );

  const brush = drag !== null && drag.kind === "brush" ? drag : null;
  const brushStartMs = brush === null ? 0 : Math.min(brush.anchorMs, brush.currentMs);
  const brushEndMs = brush === null ? 0 : Math.max(brush.anchorMs, brush.currentMs);
  const brushLeftPercent = ((brushStartMs - fullStart) / fullSpan) * 100;
  const brushWidthPercent = brush === null ? 0 : Math.max(0.5, ((brushEndMs - brushStartMs) / fullSpan) * 100);

  const slowestCandidates = useMemo(
    () =>
      model.rows
        .filter((row) => row.kind !== "run" && !row.clockSkew && row.durationMs !== null)
        .sort(
          (left, right) =>
            (right.durationMs as number) - (left.durationMs as number) ||
            left.executionIndex - right.executionIndex,
        ),
    [model.rows],
  );

  const focusSlowest = () => {
    if (slowestCandidates.length === 0) return;
    const index = view.slowestCursor % slowestCandidates.length;
    const row = slowestCandidates[index];
    onSelect({ kind: "operation", id: row.operationId });
    focusRow(row);
    updateView({ slowestCursor: index + 1 });
  };

  const applyFullPreset = () => updateView({ range: null });
  const applySlowPreset = () => {
    updateView({ range: slowCallRange(model.rows, fullStart, fullEnd) });
  };
  const applyLastTenSecondsPreset = () => {
    if (model.spanMs <= 10_000) {
      updateView({ range: null });
      return;
    }
    updateView({ range: fitRange(fullEnd - 10_000, fullEnd, fullStart, fullEnd, minSpan) });
  };

  const handleOverviewMouseDown = (event: ReactMouseEvent<HTMLDivElement>) => {
    if (event.button !== 0) return;
    event.preventDefault();
    const fraction = axisFraction(overviewRef.current, event.clientX);
    const anchorMs = fullStart + fullSpan * fraction;
    applyDrag({ kind: "brush", anchorMs, currentMs: anchorMs });
  };

  const handlePlotMouseDown = (event: ReactMouseEvent<HTMLDivElement>) => {
    if (event.button !== 0) return;
    const target = event.target as HTMLElement;
    if (target.closest("button, a, input, select, textarea")) return;
    event.preventDefault();
    const rect = ticksRef.current?.getBoundingClientRect();
    applyDrag({
      kind: "pan",
      startClientX: event.clientX,
      startRange: { ...activeRange },
      width: rect !== undefined && rect.width > 0 ? rect.width : 1000,
    });
  };

  const handlePlotDoubleClick = (event: ReactMouseEvent<HTMLDivElement>) => {
    const target = event.target as HTMLElement;
    const rowElement = target.closest("[data-operation-id]");
    if (rowElement === null) return;
    const operationId = rowElement.getAttribute("data-operation-id");
    const row = model.rows.find((candidate) => candidate.operationId === operationId);
    if (row !== undefined) focusRow(row);
  };

  const handleBarKeyDown = (
    event: ReactKeyboardEvent<HTMLButtonElement>,
    row: WaterfallRow,
  ) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      event.stopPropagation();
      selectRow(row);
    }
  };

  const renderBar = (row: WaterfallRow, position: RowPosition) => {
    const label = `${row.title}: ${row.startLabel} → ${row.endLabel}, ${row.durationLabel}, ${row.flags.join(", ")}`;
    const commonProps = {
      "data-testid": `trace-bar-${row.operationId}`,
      "aria-label": label,
      title: row.text,
      onClick: (event: ReactMouseEvent<HTMLButtonElement>) => {
        event.stopPropagation();
        selectRow(row);
      },
      onDoubleClick: (event: ReactMouseEvent<HTMLButtonElement>) => {
        event.stopPropagation();
        focusRow(row);
      },
      onKeyDown: (event: ReactKeyboardEvent<HTMLButtonElement>) => handleBarKeyDown(event, row),
    };

    if (row.milestone) {
      return (
        <button
          type="button"
          className="waterfall-milestone trace-bar-button"
          style={{ left: `${position.leftPercent}%` }}
          {...commonProps}
        />
      );
    }

    const classes = ["waterfall-bar", `kind-${row.kind}`, "trace-bar-button"];
    if (row.open) classes.push("is-open");
    if (row.incomplete) classes.push("is-incomplete");
    if (row.clockSkew) classes.push("is-skew");
    return (
      <button
        type="button"
        className={classes.join(" ")}
        style={{
          left: `${position.leftPercent}%`,
          width: `${position.visualWidthPercent}%`,
        }}
        {...commonProps}
      />
    );
  };

  const stats = model.stats;
  const longestText =
    stats.longest === null
      ? "—"
      : `${stats.longest.operationId} ${formatDurationMs(stats.longest.durationMs)}`;

  const timeline = (
    <div className="trace-timeline">
      <div className="trace-overview-row">
        <span className="trace-overview-label small">Overview</span>
        <div
          className="trace-overview"
          data-testid="trace-overview"
          ref={overviewRef}
          role="presentation"
          onMouseDown={handleOverviewMouseDown}
        >
          {model.rows.map((row) =>
            row.leftPercent === null ? null : (
              <span
                key={`overview-${row.id}`}
                className={`trace-overview-bar kind-${row.kind}`}
                style={{
                  left: `${row.leftPercent}%`,
                  width: `${Math.max(row.widthPercent ?? 0, 0.3)}%`,
                }}
                aria-hidden="true"
              />
            ),
          )}
          {overviewTicks.map((tick) => (
            <span
              key={`overview-tick-${tick.atMs}`}
              className="waterfall-grid"
              style={{ left: `${tick.leftPercent}%` }}
              aria-hidden="true"
            />
          ))}
          <span
            className="trace-overview-window"
            style={{ left: `${windowLeftPercent}%`, width: `${windowWidthPercent}%` }}
            aria-hidden="true"
          />
          {brush === null ? null : (
            <span
              className="trace-brush"
              style={{ left: `${brushLeftPercent}%`, width: `${brushWidthPercent}%` }}
              aria-hidden="true"
            />
          )}
        </div>
        <span className="trace-range mono" data-testid="trace-active-range">
          {`${formatAxisOffset(activeRange.startMs - model.axisOriginMs)} → ${formatAxisOffset(
            activeRange.endMs - model.axisOriginMs,
          )}`}
        </span>
      </div>
      <div
        className={`trace-plot${drag !== null && drag.kind === "pan" ? " is-panning" : ""}`}
        ref={plotRef}
        onMouseDown={handlePlotMouseDown}
        onDoubleClick={handlePlotDoubleClick}
      >
        <div className="trace-ticks-row">
          <span aria-hidden="true" />
          <div className="trace-ticks" ref={ticksRef}>
            {activeTicks.map((tick) => (
              <span
                key={`tick-${tick.atMs}`}
                className="trace-tick mono"
                style={{ left: `${tick.leftPercent}%` }}
                title={tick.absoluteLabel}
              >
                {tick.label}
              </span>
            ))}
          </div>
          <span aria-hidden="true" />
        </div>
        <div className="waterfall" role="list" aria-label="Operations on the run-relative evidence axis">
          {timelineRows.map(({ row, position }) => {
            const isSelected =
              selection !== null &&
              selection.kind === "operation" &&
              selection.id === row.operationId;
            return (
              <div
                key={row.id}
                role="listitem"
                data-testid={`trace-row-${row.operationId}`}
                data-operation-id={row.operationId}
                className={`waterfall-row${isSelected ? " is-selected" : ""}${
                  model.frozen && row.open ? " is-frozen" : ""
                }`}
                title={row.text}
                aria-label={row.text}
              >
                <div className="waterfall-label">
                  <button
                    type="button"
                    className="link-button"
                    onClick={() => selectRow(row)}
                    title={row.text}
                  >
                    <span className={`kind-dot kind-${row.kind}`} aria-hidden="true" />
                    <span>{row.title}</span>
                  </button>
                  <span className="trace-row-meta small">
                    {row.interval}
                    {row.durationMs === null ? "" : ` · ${row.durationLabel}`}
                    {row.milestone ? " · milestone" : ""}
                    {row.clockSkew ? " · clock skew" : ""}
                  </span>
                  {row.kind === "tool" ? (
                    <span
                      className="trace-row-latency small"
                      data-testid={`trace-latency-${row.operationId}`}
                    >
                      {`journal ${row.journalLabel}`}
                      {row.executorLatencyMs === null
                        ? ""
                        : ` · executor ${row.latencyLabel}`}
                    </span>
                  ) : null}
                </div>
                <div className="waterfall-track">
                  {activeTicks.map((tick) => (
                    <span
                      key={`grid-${row.id}-${tick.atMs}`}
                      className="waterfall-grid"
                      style={{ left: `${tick.leftPercent}%` }}
                      aria-hidden="true"
                    />
                  ))}
                  {renderBar(row, position)}
                </div>
                <div className="waterfall-times mono small">
                  <span title={row.startLabel}>{row.relativeStartLabel}</span>
                  <span aria-hidden="true">→</span>
                  <span title={row.endLabel}>{row.relativeEndLabel}</span>
                </div>
              </div>
            );
          })}
          {timelineRows.length === 0 ? (
            <p className="muted small">No timed operations in the active range.</p>
          ) : null}
        </div>
      </div>
    </div>
  );

  const table = (
    <div className="trace-table-wrap">
      <table className="data-table waterfall-table" data-testid="waterfall-table">
        <thead>
          <tr>
            <th>Operation</th>
            <th>Kind</th>
            <th>State</th>
            <th>Interval</th>
            <th>Start (UTC)</th>
            <th>End (UTC)</th>
            <th>Duration</th>
            <th>Basis</th>
            <th>Evidence IDs</th>
            <th>Flags</th>
          </tr>
        </thead>
        <tbody>
          {sortedRows.map((row) => (
            <tr key={row.id}>
              <td>
                <button
                  type="button"
                  className="link-button mono"
                  onClick={() => selectRow(row)}
                >
                  {row.operationId}
                </button>
              </td>
              <td>{operationKindLabel(row.kind)}</td>
              <td>{operationStateLabel(row.state)}</td>
              <td>{row.interval}</td>
              <td className="mono">{row.startLabel}</td>
              <td className="mono">{row.endLabel}</td>
              <td className="mono">{row.durationLabel}</td>
              <td>{row.basisLabel}</td>
              <td className="mono small">{row.evidenceIds.join(", ") || "—"}</td>
              <td className="small">{row.flags.join(", ") || "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );

  return (
    <div className="trace-view">
      <div className="view-header">
        <h2>Evidence waterfall</h2>
      </div>
      <div className="trace-toolbar">
        <div className="segmented" role="group" aria-label="Trace view mode">
          <button
            type="button"
            className={view.mode === "timeline" ? "is-active" : ""}
            aria-pressed={view.mode === "timeline"}
            onClick={() => updateView({ mode: "timeline" })}
          >
            Timeline
          </button>
          <button
            type="button"
            className={view.mode === "table" ? "is-active" : ""}
            aria-pressed={view.mode === "table"}
            onClick={() => updateView({ mode: "table" })}
          >
            Table
          </button>
        </div>
        <div className="segmented" role="group" aria-label="Time range presets">
          <button
            type="button"
            className={view.range === null ? "is-active" : ""}
            aria-pressed={view.range === null}
            onClick={applyFullPreset}
          >
            Full
          </button>
          <button type="button" onClick={applySlowPreset}>
            Slow calls
          </button>
          <button type="button" onClick={applyLastTenSecondsPreset}>
            Last 10 s
          </button>
        </div>
        <label className="trace-inline">
          Kind
          <select
            aria-label="Operation kind filter"
            value={view.kind}
            onChange={(event) =>
              updateView({ kind: event.target.value as OperationKind | "all" })
            }
          >
            <option value="all">All kinds</option>
            {OPERATION_KINDS.map((kind) => (
              <option key={kind} value={kind}>
                {operationKindLabel(kind)}
              </option>
            ))}
          </select>
        </label>
        <label className="trace-inline">
          Sort
          <select
            aria-label="Sort operations"
            value={view.sort}
            onChange={(event) => updateView({ sort: event.target.value as SortMode })}
          >
            <option value="execution">Execution order</option>
            <option value="duration">Duration</option>
          </select>
        </label>
        <label className="trace-inline">
          Search
          <input
            className="trace-search"
            type="search"
            aria-label="Search operations"
            placeholder="operation id, kind, flag"
            value={view.search}
            onChange={(event) => updateView({ search: event.target.value })}
          />
        </label>
        <button type="button" aria-label="Slowest operation" onClick={focusSlowest}>
          Slowest
        </button>
      </div>
      <div className="trace-stats-line mono small" data-testid="waterfall-stats">
        {`${stats.rowCount} rows · watermark ${absoluteTime(model.watermarkMs)} · ${
          model.frozen ? "frozen at observation watermark" : "open intervals tracked live"
        }`}
      </div>
      <div className="trace-stats" data-testid="trace-stats">
        <Stat label="Wall" value={formatDurationMs(stats.wallTimeMs)} partial={stats.wallTimePartial} />
        <Stat
          label="Model"
          value={formatDurationMs(stats.modelDurationMs)}
          partial={stats.modelDurationPartial}
        />
        <Stat
          label="Tool"
          value={formatDurationMs(stats.toolDurationMs)}
          partial={stats.toolDurationPartial}
        />
        <Stat
          label="Approval"
          value={formatDurationMs(stats.approvalWaitMs)}
          partial={stats.approvalWaitPartial}
        />
        <Stat label="Longest" value={longestText} partial={stats.longestPartial} />
        <Stat
          label="Tokens"
          value={stats.tokens.totalTokens === null ? "—" : String(stats.tokens.totalTokens)}
          partial={stats.tokens.partial}
        />
        <Stat label="Failed" value={String(stats.failedCount)} partial={false} />
        <Stat label="Untimed" value={String(stats.untimedCount)} partial={false} />
      </div>
      <div className="trace-domain" data-testid="trace-domain">
        {`axis from ${model.rangeSource}${model.rangeIncomplete ? " (incomplete)" : ""} · relative to run start ${absoluteTime(model.axisOriginMs)}`}
      </div>
      <p className="muted small waterfall-note">
        Bars use a run-relative evidence axis without wall-clock padding; absolute UTC times
        appear in the tooltip, row details and text table.
      </p>
      {view.mode === "timeline" ? timeline : table}
      {view.mode === "timeline" && untimedRows.length > 0 ? (
        <section className="trace-untimed" aria-label="Untimed operations">
          <h3>Untimed operations</h3>
          <p className="trace-section-note">
            No timing evidence — these operations have no axis coordinate.
          </p>
          <div className="trace-table-wrap">
            <table className="data-table waterfall-table" data-testid="waterfall-untimed">
              <thead>
                <tr>
                  <th>Operation</th>
                  <th>Kind</th>
                  <th>State</th>
                  <th>Flags</th>
                </tr>
              </thead>
              <tbody>
                {untimedRows.map((row) => (
                  <tr key={`untimed-${row.id}`}>
                    <td>
                      <button
                        type="button"
                        className="link-button mono"
                        onClick={() => selectRow(row)}
                      >
                        {row.operationId}
                      </button>
                    </td>
                    <td>{operationKindLabel(row.kind)}</td>
                    <td>{operationStateLabel(row.state)}</td>
                    <td className="small">{row.flags.join(", ")}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      ) : null}
      {model.anomalies.length > 0 ? (
        <section className="trace-anomalies" aria-label="Clock skew anomalies">
          <h3>Clock skew anomalies</h3>
          <p className="trace-section-note">
            Reversed endpoints are flagged and selectable; they never stretch the axis.
          </p>
          <div className="trace-table-wrap">
            <table className="data-table waterfall-table" data-testid="trace-anomalies">
              <thead>
                <tr>
                  <th>Operation</th>
                  <th>Start (UTC)</th>
                  <th>End (UTC)</th>
                  <th>Skew</th>
                </tr>
              </thead>
              <tbody>
                {model.anomalies.map((anomaly) => (
                  <tr key={anomaly.id}>
                    <td>
                      <button
                        type="button"
                        className="link-button mono"
                        onClick={() => onSelect(anomaly.selection)}
                      >
                        {anomaly.operationId}
                      </button>
                    </td>
                    <td className="mono">{absoluteTime(anomaly.startMs)}</td>
                    <td className="mono">{absoluteTime(anomaly.endMs)}</td>
                    <td className="trace-anomaly-skew mono">{formatDurationMs(anomaly.skewMs)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      ) : null}
    </div>
  );
}
