/**
 * Evidence-time waterfall model for the Harness Run Inspector (RI V2-1 / V2-7).
 *
 * The model is a pure projection of the visible fact set (`TraceState`). It never
 * reads the client wall clock: a row is positioned only from operation timing
 * evidence, the run's evidenced boundaries, the server-confirmed observation
 * watermark, or nothing at all. That makes a historical run's axis independent of
 * when it is read.
 *
 * Interval kinds:
 * - `closed`     both endpoints evidenced
 * - `open`       start evidenced, end not yet confirmed (clamped at watermark)
 * - `milestone`  end evidenced, start missing (a real point, not an interval)
 * - `incomplete` terminal operation missing an endpoint, or reversed (clock skew);
 *                never extended to observation time
 * - `untimed`    no timing evidence at all → no axis coordinate (separate section)
 */
import type {
  OperationKind,
  OperationState,
  TimingBasis,
  TraceOperation,
} from "../api/contract";
import {
  compareStrings,
  formatDurationMs,
  formatUtc,
  formatUtcClock,
  operationKindLabel,
  operationStateLabel,
  timingBasisLabel,
} from "../lib/format";
import type { TracePhase, TraceState } from "../stores/traceReducer";

export type IntervalKind = "closed" | "open" | "milestone" | "incomplete" | "untimed";
export type DomainSource = "run" | "visible-facts" | "empty";
export type SortMode = "execution" | "duration";

/** Minimum visual width (percent of the full domain) for a single real point. */
export const MIN_VISUAL_WIDTH_PERCENT = 0.4;

const TERMINAL_RUN_STATES = new Set([
  "succeeded",
  "failed",
  "cancelled",
  "timed_out",
  "interrupted",
  // Legacy projection alias, still used by older fixtures.
  "completed",
]);
const TERMINAL_OPERATION_STATES = new Set([
  "completed",
  "failed",
  "cancelled",
  "timed_out",
  "rejected",
  "resolved",
  "interrupted",
  "unknown_outcome",
]);
const FAILED_OPERATION_STATES = new Set([
  "failed",
  "timed_out",
  "rejected",
  "cancelled",
  "interrupted",
  "unknown_outcome",
]);

export interface OperationTokenUsage {
  inputTokens: number | null;
  outputTokens: number | null;
  totalTokens: number | null;
  cacheReadTokens: number | null;
  cacheWriteTokens: number | null;
  cacheMissTokens: number | null;
  reasoningTokens: number | null;
  /** Derived `cache_read / input`; null unless both are known and input > 0. */
  cacheHitRate: number | null;
  /** Preferred reported cache-miss count, else `input - cache_read - cache_write` when non-negative. */
  uncachedInputTokens: number | null;
}

export interface WaterfallRow {
  id: string;
  operationId: string;
  kind: OperationKind;
  state: OperationState;
  interval: IntervalKind;
  /** Stable position in execution (start) order; used for ties and slowest navigation. */
  executionIndex: number;
  /** Evidenced raw endpoints (ms epoch), exactly as contracted. */
  startMs: number | null;
  endMs: number | null;
  /** Endpoints used for positioning: open ends are clamped, points are zero-width. */
  renderStartMs: number | null;
  renderEndMs: number | null;
  /** Reported duration — never stretched by the visual minimum width. */
  durationMs: number | null;
  journalSpanMs: number | null;
  executorLatencyMs: number | null;
  basis: TimingBasis;
  evidenceIds: string[];
  payloadSlotIds: string[];
  tokenUsage: OperationTokenUsage | null;
  open: boolean;
  frozen: boolean;
  missingStart: boolean;
  missingEnd: boolean;
  milestone: boolean;
  incomplete: boolean;
  untimed: boolean;
  clockSkew: boolean;
  clockSkewMs: number | null;
  /** Percentages on the full model domain (null only for untimed rows). */
  leftPercent: number | null;
  widthPercent: number | null;
  visualWidthPercent: number | null;
  relativeStartLabel: string;
  relativeEndLabel: string;
  /** Absolute UTC labels (tooltip / details / text table). */
  startLabel: string;
  endLabel: string;
  durationLabel: string;
  journalLabel: string;
  latencyLabel: string;
  basisLabel: string;
  flags: string[];
  title: string;
  text: string;
}

export interface ClockSkewAnomaly {
  id: string;
  operationId: string;
  selection: { kind: "operation" | "run"; id: string };
  startMs: number;
  endMs: number;
  skewMs: number;
  leftPercent: number;
  text: string;
}

export interface WaterfallTick {
  atMs: number;
  leftPercent: number;
  label: string;
  absoluteLabel: string;
}

export type PartialStat =
  | "wallTime"
  | "modelDuration"
  | "toolDuration"
  | "approvalWait"
  | "longest"
  | "tokens";

export interface WaterfallTokenSummary {
  inputTokens: number | null;
  outputTokens: number | null;
  totalTokens: number | null;
  source: "run" | "operations" | "none";
  partial: boolean;
}

export interface WaterfallStats {
  rowCount: number;
  openCount: number;
  incompleteCount: number;
  milestoneCount: number;
  untimedCount: number;
  clockSkewCount: number;
  wallTimeMs: number | null;
  wallTimePartial: boolean;
  modelDurationMs: number;
  modelDurationPartial: boolean;
  toolDurationMs: number;
  toolDurationPartial: boolean;
  approvalWaitMs: number;
  approvalWaitPartial: boolean;
  longest: { operationId: string; kind: OperationKind; durationMs: number; startMs: number | null } | null;
  longestPartial: boolean;
  tokens: WaterfallTokenSummary;
  failedCount: number;
  partial: boolean;
  partialFields: PartialStat[];
}

export interface WaterfallModel {
  rows: WaterfallRow[];
  anomalies: ClockSkewAnomaly[];
  domainStartMs: number;
  domainEndMs: number;
  spanMs: number;
  /** Relative-axis origin: the evidenced run start, else the domain start. */
  axisOriginMs: number;
  rangeSource: DomainSource;
  rangeIncomplete: boolean;
  /** Server-confirmed visible watermark (never client wall clock). */
  watermarkMs: number | null;
  /** Clamp applied to open intervals (run end for terminal runs). */
  clampMs: number | null;
  frozen: boolean;
  phase: TracePhase;
  ticks: WaterfallTick[];
  textRows: string[];
  stats: WaterfallStats;
}

export interface RowPosition {
  leftPercent: number;
  widthPercent: number;
  visualWidthPercent: number;
}

interface OperationDraft {
  operation: TraceOperation;
  startMs: number | null;
  endMs: number | null;
  measuredMs: number | null;
  interval: IntervalKind;
  renderStartMs: number | null;
  renderEndMs: number | null;
  durationMs: number | null;
  journalSpanMs: number | null;
  executorLatencyMs: number | null;
  tokenUsage: OperationTokenUsage | null;
  reversed: boolean;
  clockSkewMs: number | null;
}

function parseTime(iso: string | null | undefined): number | null {
  if (!iso) return null;
  const value = Date.parse(iso);
  return Number.isFinite(value) ? value : null;
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

function numeric(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function recordOf(value: unknown): Record<string, unknown> | null {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function factNumber(facts: Record<string, unknown>, key: string): number | null {
  return numeric(facts[key]);
}

function tokenUsageFrom(usage: Record<string, unknown> | null): OperationTokenUsage | null {
  if (usage === null) return null;
  const inputTokens = numeric(usage.input_tokens);
  const outputTokens = numeric(usage.output_tokens);
  const totalTokens = numeric(usage.total_tokens);
  const cacheReadTokens = numeric(usage.cache_read_tokens);
  const cacheWriteTokens = numeric(usage.cache_write_tokens);
  const cacheMissTokens = numeric(usage.cache_miss_tokens);
  const reasoningTokens = numeric(usage.reasoning_tokens);
  if (
    inputTokens === null &&
    outputTokens === null &&
    totalTokens === null &&
    cacheReadTokens === null &&
    cacheWriteTokens === null &&
    cacheMissTokens === null &&
    reasoningTokens === null
  ) {
    return null;
  }
  const cacheHitRate =
    inputTokens !== null && cacheReadTokens !== null && inputTokens > 0
      ? cacheReadTokens / inputTokens
      : null;
  let uncachedInputTokens = cacheMissTokens;
  if (
    uncachedInputTokens === null &&
    inputTokens !== null &&
    (cacheReadTokens !== null || cacheWriteTokens !== null)
  ) {
    const derived = inputTokens - (cacheReadTokens ?? 0) - (cacheWriteTokens ?? 0);
    if (derived >= 0) uncachedInputTokens = derived;
  }
  return {
    inputTokens,
    outputTokens,
    totalTokens,
    cacheReadTokens,
    cacheWriteTokens,
    cacheMissTokens,
    reasoningTokens,
    cacheHitRate,
    uncachedInputTokens,
  };
}

function usageOfFacts(operation: TraceOperation): OperationTokenUsage | null {
  const facts: Record<string, unknown> = operation.facts ?? {};
  return tokenUsageFrom(recordOf(facts.usage));
}

function usageOfRun(run: TraceState["run"]): OperationTokenUsage | null {
  const usage = run?.usage;
  if (!usage) return null;
  const inputTokens = numeric(usage.input_tokens);
  const outputTokens = numeric(usage.output_tokens);
  const totalTokens = numeric(usage.total_tokens);
  if (inputTokens === null && outputTokens === null && totalTokens === null) return null;
  return {
    inputTokens,
    outputTokens,
    totalTokens,
    cacheReadTokens: null,
    cacheWriteTokens: null,
    cacheMissTokens: null,
    reasoningTokens: null,
    cacheHitRate: null,
    uncachedInputTokens: null,
  };
}

/** Token usage facts of one projected operation (model calls carry these). */
export function tokenUsageOfOperation(operation: TraceOperation): OperationTokenUsage | null {
  return usageOfFacts(operation);
}

/**
 * Raw provider usage counters of one model operation, as the server projected
 * them (flat dotted allow-listed token keys), deterministically sorted.
 */
export function providerUsageOfOperation(
  operation: TraceOperation,
): ReadonlyArray<readonly [string, number]> {
  const raw = recordOf(operation.facts?.provider_usage ?? null);
  if (raw === null) return [];
  const entries: Array<readonly [string, number]> = [];
  for (const [key, value] of Object.entries(raw)) {
    const count = numeric(value);
    if (count === null || count < 0) continue;
    entries.push([key, count]);
  }
  return entries.sort((a, b) => compareStrings(a[0], b[0]));
}

function dedupeOperations(operations: readonly TraceOperation[]): TraceOperation[] {
  const seen = new Map<string, TraceOperation>();
  for (const operation of operations) {
    if (!seen.has(operation.operation_id)) seen.set(operation.operation_id, operation);
  }
  return [...seen.values()];
}

function absoluteLabel(ms: number | null): string {
  return ms === null ? "—" : formatUtc(new Date(ms).toISOString());
}

function clockLabel(ms: number | null): string {
  return ms === null ? "—" : formatUtcClock(new Date(ms).toISOString());
}

/** Relative axis label, e.g. "+12.50 s". */
export function formatAxisOffset(offsetMs: number): string {
  const seconds = offsetMs / 1000;
  const sign = seconds < 0 ? "-" : "+";
  return `${sign}${Math.abs(seconds).toFixed(2)} s`;
}

/** Evenly spaced ticks; labels are relative to `axisOriginMs`, tooltips absolute UTC. */
export function buildTicks(
  axisStartMs: number,
  axisEndMs: number,
  axisOriginMs: number,
  count = 5,
): WaterfallTick[] {
  if (!Number.isFinite(axisStartMs) || !Number.isFinite(axisEndMs)) return [];
  const span = axisEndMs - axisStartMs;
  if (span <= 0 || count <= 0) {
    return [
      {
        atMs: axisStartMs,
        leftPercent: 0,
        label: formatAxisOffset(axisStartMs - axisOriginMs),
        absoluteLabel: absoluteLabel(axisStartMs),
      },
    ];
  }
  const ticks: WaterfallTick[] = [];
  for (let index = 0; index <= count; index += 1) {
    const atMs = axisStartMs + (span * index) / count;
    ticks.push({
      atMs,
      leftPercent: (index / count) * 100,
      label: formatAxisOffset(atMs - axisOriginMs),
      absoluteLabel: absoluteLabel(Math.round(atMs)),
    });
  }
  return ticks;
}

function operationDrafts(
  operations: readonly TraceOperation[],
  clampMs: number | null,
): OperationDraft[] {
  return operations.map((operation) => {
    const startMs = parseTime(operation.timing.start_at);
    const endMs = parseTime(operation.timing.end_at);
    const measured = numeric(operation.timing.duration_ms);
    const measuredMs = measured === null ? null : Math.max(0, measured);
    const reversed = startMs !== null && endMs !== null && endMs < startMs;
    const state = operation.execution_state;

    let interval: IntervalKind;
    if (startMs === null && endMs === null) {
      interval = "untimed";
    } else if (reversed) {
      interval = "incomplete";
    } else if (startMs === null) {
      interval = "milestone";
    } else if (endMs === null) {
      interval = TERMINAL_OPERATION_STATES.has(state) ? "incomplete" : "open";
    } else {
      interval = "closed";
    }

    let renderStartMs: number | null = null;
    let renderEndMs: number | null = null;
    if (interval === "closed") {
      renderStartMs = startMs;
      renderEndMs = endMs;
    } else if (interval === "milestone") {
      renderStartMs = endMs;
      renderEndMs = endMs;
    } else if (interval === "open") {
      renderStartMs = startMs;
      // Clamp at the server-confirmed position only; if the watermark is not
      // known yet the open row collapses to its evidenced start (still a fact).
      renderEndMs = clampMs === null ? startMs : Math.max(clampMs, startMs as number);
    } else if (interval === "incomplete") {
      const anchor = startMs ?? endMs;
      renderStartMs = anchor;
      renderEndMs = anchor;
    }

    const journalSpanMs =
      interval === "closed" && startMs !== null && endMs !== null ? endMs - startMs : null;
    const durationMs = measuredMs ?? (interval === "closed" && journalSpanMs !== null ? journalSpanMs : null);
    const facts: Record<string, unknown> = operation.facts ?? {};
    const executorLatencyMs = operation.kind === "tool" ? factNumber(facts, "latency_ms") : null;

    return {
      operation,
      startMs,
      endMs,
      measuredMs,
      interval,
      renderStartMs,
      renderEndMs,
      durationMs,
      journalSpanMs,
      executorLatencyMs,
      tokenUsage: usageOfFacts(operation),
      reversed,
      clockSkewMs: reversed ? (startMs as number) - (endMs as number) : null,
    };
  });
}

function buildRow(
  draft: OperationDraft,
  domainStartMs: number,
  spanMs: number,
  axisOriginMs: number,
  frozen: boolean,
): WaterfallRow {
  const operation = draft.operation;
  const state = operation.execution_state;
  const kind = operation.kind;
  const missingStart = draft.startMs === null;
  const missingEnd = draft.endMs === null;
  const open = draft.interval === "open";
  const milestone = draft.interval === "milestone";
  const untimed = draft.interval === "untimed";
  const incomplete = draft.interval === "incomplete";
  const clockSkew = draft.reversed;

  let leftPercent: number | null = null;
  let widthPercent: number | null = null;
  let visualWidthPercent: number | null = null;
  if (draft.renderStartMs !== null && draft.renderEndMs !== null) {
    leftPercent = clamp(((draft.renderStartMs - domainStartMs) / spanMs) * 100, 0, 100);
    const rawWidth = ((draft.renderEndMs - draft.renderStartMs) / spanMs) * 100;
    widthPercent = Math.max(0, Math.min(rawWidth, 100 - leftPercent));
    visualWidthPercent = Math.max(
      widthPercent,
      Math.min(MIN_VISUAL_WIDTH_PERCENT, 100 - leftPercent),
    );
  }

  let endLabel: string;
  if (open) {
    endLabel = `${frozen ? "frozen" : "open"} @ ${clockLabel(draft.renderEndMs)}`;
  } else if (milestone) {
    endLabel = absoluteLabel(draft.endMs);
  } else if (clockSkew) {
    endLabel = `${absoluteLabel(draft.endMs)} (skew)`;
  } else if (draft.endMs === null) {
    endLabel = "—";
  } else {
    endLabel = absoluteLabel(draft.endMs);
  }

  const flags: string[] = [];
  if (open) {
    flags.push(frozen ? "open, frozen" : "open");
    flags.push("missing end");
  } else if (milestone) {
    flags.push("milestone", "missing start");
  } else if (untimed) {
    flags.push("untimed");
  } else if (clockSkew) {
    flags.push("clock skew", "incomplete interval");
  } else if (incomplete) {
    flags.push("incomplete interval", "missing end");
  }
  if (draft.measuredMs !== null && draft.interval !== "closed") {
    flags.push("measured duration only");
  }

  const durationLabel = formatDurationMs(draft.durationMs);
  const journalLabel =
    draft.journalSpanMs === null ? "—" : formatDurationMs(draft.journalSpanMs);
  const latencyLabel =
    draft.executorLatencyMs === null ? "—" : formatDurationMs(draft.executorLatencyMs);
  const basisLabel = timingBasisLabel(operation.timing.basis);
  const startLabel = absoluteLabel(draft.startMs);
  const evidenceIds = operation.evidence
    .filter((item) => item.source === "journal_event")
    .map((item) => item.event_id);
  const payloadSlotIds = operation.payload_slots.map((slot) =>
    typeof slot === "string" ? slot : slot.slot_id,
  );

  const title = `${operationKindLabel(kind)} ${operation.operation_id}`;
  const text = [
    `operation ${operation.operation_id}`,
    `kind=${kind} (${operationKindLabel(kind)})`,
    `state=${state} (${operationStateLabel(state)})`,
    `interval=${draft.interval}`,
    `start=${startLabel}`,
    `end=${endLabel}`,
    `duration=${durationLabel}`,
    `axis-start=${draft.renderStartMs === null ? "—" : formatAxisOffset(draft.renderStartMs - axisOriginMs)}`,
    `axis-end=${draft.renderEndMs === null ? "—" : formatAxisOffset(draft.renderEndMs - axisOriginMs)}`,
    `journal=${journalLabel}`,
    `executor=${latencyLabel}`,
    `basis=${operation.timing.basis} (${basisLabel})`,
    `evidence=${evidenceIds.join(",") || "—"}`,
    `payloads=${payloadSlotIds.join(",") || "—"}`,
    `flags=${flags.join(", ") || "—"}`,
  ].join(" · ");

  const relativeStartLabel =
    draft.renderStartMs === null ? "—" : formatAxisOffset(draft.renderStartMs - axisOriginMs);
  const relativeEndLabel =
    draft.renderEndMs === null ? "—" : formatAxisOffset(draft.renderEndMs - axisOriginMs);

  return {
    id: operation.operation_id,
    operationId: operation.operation_id,
    kind,
    state,
    interval: draft.interval,
    executionIndex: 0,
    startMs: draft.startMs,
    endMs: draft.endMs,
    renderStartMs: draft.renderStartMs,
    renderEndMs: draft.renderEndMs,
    durationMs: draft.durationMs,
    journalSpanMs: draft.journalSpanMs,
    executorLatencyMs: draft.executorLatencyMs,
    basis: operation.timing.basis,
    evidenceIds,
    payloadSlotIds,
    tokenUsage: draft.tokenUsage,
    open,
    frozen: open && frozen,
    missingStart,
    missingEnd,
    milestone,
    incomplete,
    untimed,
    clockSkew,
    clockSkewMs: draft.clockSkewMs,
    leftPercent,
    widthPercent,
    visualWidthPercent,
    relativeStartLabel,
    relativeEndLabel,
    startLabel,
    endLabel,
    durationLabel,
    journalLabel,
    latencyLabel,
    basisLabel,
    flags,
    title,
    text,
  };
}

function sumDurations(rows: readonly WaterfallRow[]): { sum: number; partial: boolean } {
  let sum = 0;
  let partial = false;
  for (const row of rows) {
    if (row.clockSkew) {
      partial = true;
      continue;
    }
    if (row.durationMs === null) {
      partial = true;
      continue;
    }
    sum += row.durationMs;
  }
  return { sum, partial };
}

function computeTokenSummary(
  trace: TraceState,
  modelRows: readonly WaterfallRow[],
): WaterfallTokenSummary {
  const runUsage = usageOfRun(trace.run);
  if (runUsage !== null) {
    const total =
      runUsage.totalTokens ??
      (runUsage.inputTokens !== null && runUsage.outputTokens !== null
        ? runUsage.inputTokens + runUsage.outputTokens
        : null);
    return {
      inputTokens: runUsage.inputTokens,
      outputTokens: runUsage.outputTokens,
      totalTokens: total,
      source: "run",
      partial: total === null,
    };
  }

  let inputSum = 0;
  let outputSum = 0;
  let totalSum = 0;
  let counted = 0;
  let inputComplete = true;
  let outputComplete = true;
  let totalComplete = true;
  for (const row of modelRows) {
    const usage = row.tokenUsage;
    if (usage === null) continue;
    counted += 1;
    if (usage.inputTokens === null) inputComplete = false;
    else inputSum += usage.inputTokens;
    if (usage.outputTokens === null) outputComplete = false;
    else outputSum += usage.outputTokens;
    if (usage.totalTokens === null) totalComplete = false;
    else totalSum += usage.totalTokens;
  }

  if (counted === 0) {
    return {
      inputTokens: null,
      outputTokens: null,
      totalTokens: null,
      source: "none",
      partial: modelRows.length > 0,
    };
  }

  const total = totalComplete
    ? totalSum
    : inputComplete && outputComplete
      ? inputSum + outputSum
      : null;
  return {
    inputTokens: inputComplete ? inputSum : null,
    outputTokens: outputComplete ? outputSum : null,
    totalTokens: total,
    source: "operations",
    partial: counted < modelRows.length || total === null,
  };
}

function computeStats(
  rows: readonly WaterfallRow[],
  modelRows: readonly WaterfallRow[],
  toolRows: readonly WaterfallRow[],
  approvalRows: readonly WaterfallRow[],
  trace: TraceState,
  wallTime: { value: number | null; partial: boolean },
): WaterfallStats {
  const model = sumDurations(modelRows);
  const tool = sumDurations(toolRows);
  const approval = sumDurations(approvalRows);

  // Longest excludes the run root span. Reversed / untimed rows cannot win.
  let longest: WaterfallStats["longest"] = null;
  let longestExecutionIndex = Number.POSITIVE_INFINITY;
  let longestPartial = false;
  for (const row of rows) {
    if (row.kind === "run") continue;
    if (row.clockSkew || row.durationMs === null) {
      longestPartial = true;
      continue;
    }
    const durationMs = row.durationMs;
    const better =
      longest === null ||
      durationMs > longest.durationMs ||
      (durationMs === longest.durationMs && row.executionIndex < longestExecutionIndex);
    if (better) {
      longest = {
        operationId: row.operationId,
        kind: row.kind,
        durationMs,
        startMs: row.renderStartMs,
      };
      longestExecutionIndex = row.executionIndex;
    }
  }

  const tokens = computeTokenSummary(trace, modelRows);
  const failedCount = rows.filter((row) => FAILED_OPERATION_STATES.has(row.state)).length;
  const untimedCount = rows.filter((row) => row.untimed).length;

  const partialFields: PartialStat[] = [];
  if (wallTime.partial) partialFields.push("wallTime");
  if (model.partial) partialFields.push("modelDuration");
  if (tool.partial) partialFields.push("toolDuration");
  if (approval.partial) partialFields.push("approvalWait");
  if (longestPartial) partialFields.push("longest");
  if (tokens.partial) partialFields.push("tokens");

  return {
    rowCount: rows.length,
    openCount: rows.filter((row) => row.open).length,
    incompleteCount: rows.filter((row) => row.incomplete).length,
    milestoneCount: rows.filter((row) => row.milestone).length,
    untimedCount,
    clockSkewCount: rows.filter((row) => row.clockSkew).length,
    wallTimeMs: wallTime.value,
    wallTimePartial: wallTime.partial,
    modelDurationMs: model.sum,
    modelDurationPartial: model.partial,
    toolDurationMs: tool.sum,
    toolDurationPartial: tool.partial,
    approvalWaitMs: approval.sum,
    approvalWaitPartial: approval.partial,
    longest,
    longestPartial,
    tokens,
    failedCount,
    partial: partialFields.length > 0,
    partialFields,
  };
}

function wallTimeOf(
  runStartMs: number | null,
  runEndMs: number | null,
  clampMs: number | null,
  domainStartMs: number,
  domainEndMs: number,
  rangeSource: DomainSource,
): { value: number | null; partial: boolean } {
  if (runStartMs !== null && runEndMs !== null && runEndMs >= runStartMs) {
    return { value: runEndMs - runStartMs, partial: false };
  }
  if (runStartMs !== null && clampMs !== null && clampMs >= runStartMs) {
    return { value: clampMs - runStartMs, partial: true };
  }
  if (rangeSource === "visible-facts" && domainEndMs > domainStartMs) {
    return { value: domainEndMs - domainStartMs, partial: true };
  }
  return { value: null, partial: true };
}

/**
 * Build the single Trace model from the visible fact set.
 *
 * `_nowMs` is accepted for API compatibility and deliberately ignored: client
 * time is never evidence, so reading a historical run later cannot move its axis.
 */
export function buildWaterfall(trace: TraceState, _nowMs?: number): WaterfallModel {
  const operations = dedupeOperations(trace.operations);
  const run = trace.run;
  const runId = run?.run_id ?? trace.runId;
  const runStartMs = parseTime(run?.started_at);
  const runEndMs = parseTime(run?.ended_at);
  const runState = run?.execution_state ?? "unknown";
  const terminalRun = runEndMs !== null || TERMINAL_RUN_STATES.has(runState);
  const runBoundsReversed =
    runStartMs !== null && runEndMs !== null && runEndMs < runStartMs;

  // Visible prefix: the server-confirmed watermark, optionally narrowed by replay.
  const confirmed = trace.confirmedThrough;
  const playback = trace.playbackThrough;
  const prefixCap =
    playback !== null ? (confirmed > 0 ? Math.min(confirmed, playback) : playback) : confirmed;
  const inPrefix = (sequence: number): boolean => prefixCap <= 0 || sequence <= prefixCap;
  const confirmedEvents = prefixCap > 0 ? trace.events.filter((event) => inPrefix(event.sequence)) : trace.events;

  let lastEventMs: number | null = null;
  for (const event of confirmedEvents) {
    const occurredAt = parseTime(event.occurred_at);
    if (occurredAt !== null && (lastEventMs === null || occurredAt > lastEventMs)) {
      lastEventMs = occurredAt;
    }
  }
  const healthVisible = trace.health !== null && inPrefix(trace.health.through_sequence);
  const healthMs = healthVisible ? parseTime(trace.health?.checked_at) : null;
  const confirmedWatermark =
    lastEventMs === null ? healthMs : healthMs === null ? lastEventMs : Math.max(lastEventMs, healthMs);

  // Terminal runs freeze open intervals at the run's evidenced end. Non-terminal
  // runs clamp at the server-confirmed position only (never client time).
  const clampMs = terminalRun && runEndMs !== null ? runEndMs : confirmedWatermark;
  const frozen =
    trace.phase === "stale" || trace.phase === "replay" || trace.phase === "unobservable";

  const drafts = operationDrafts(operations, clampMs);

  const anchors: number[] = [];
  if (runStartMs !== null && !runBoundsReversed) anchors.push(runStartMs);
  if (runEndMs !== null && !runBoundsReversed) anchors.push(runEndMs);
  for (const event of trace.events) {
    const occurredAt = parseTime(event.occurred_at);
    if (occurredAt !== null) anchors.push(occurredAt);
  }
  for (const draft of drafts) {
    if (draft.reversed) continue;
    if (draft.startMs !== null) anchors.push(draft.startMs);
    if (draft.endMs !== null) anchors.push(draft.endMs);
  }
  if (clampMs !== null) anchors.push(clampMs);

  let domainStartMs: number;
  let domainEndMs: number;
  let rangeSource: DomainSource;
  let rangeIncomplete: boolean;
  if (runStartMs !== null && runEndMs !== null && !runBoundsReversed) {
    domainStartMs = runStartMs;
    domainEndMs = runEndMs;
    rangeSource = "run";
    rangeIncomplete = false;
  } else if (anchors.length > 0) {
    domainStartMs = Math.min(...anchors);
    domainEndMs = Math.max(...anchors);
    rangeSource = "visible-facts";
    rangeIncomplete = true;
  } else {
    domainStartMs = 0;
    domainEndMs = 0;
    rangeSource = "empty";
    rangeIncomplete = true;
  }
  const spanMs = Math.max(1, domainEndMs - domainStartMs);
  const axisOriginMs = runStartMs !== null ? runStartMs : domainStartMs;

  const rows = drafts
    .map((draft) => buildRow(draft, domainStartMs, spanMs, axisOriginMs, frozen))
    .sort((a, b) => {
      const aStart = a.renderStartMs ?? Number.POSITIVE_INFINITY;
      const bStart = b.renderStartMs ?? Number.POSITIVE_INFINITY;
      if (aStart !== bStart) return aStart - bStart;
      return compareStrings(a.operationId, b.operationId);
    });
  rows.forEach((row, index) => {
    row.executionIndex = index;
  });

  const anomalies: ClockSkewAnomaly[] = drafts
    .filter((draft) => draft.reversed)
    .map((draft) => {
      const skewMs = draft.clockSkewMs as number;
      const startMs = draft.startMs as number;
      const endMs = draft.endMs as number;
      return {
        id: `clock-skew:${draft.operation.operation_id}`,
        operationId: draft.operation.operation_id,
        selection: { kind: "operation" as const, id: draft.operation.operation_id },
        startMs,
        endMs,
        skewMs,
        leftPercent: clamp(((startMs - domainStartMs) / spanMs) * 100, 0, 100),
        text: `clock skew: end ${absoluteLabel(endMs)} precedes start ${absoluteLabel(startMs)} by ${formatDurationMs(skewMs)} (operation ${draft.operation.operation_id})`,
      };
    });
  if (runBoundsReversed && runStartMs !== null && runEndMs !== null) {
    anomalies.push({
      id: "clock-skew:run",
      operationId: runId,
      selection: { kind: "run", id: runId },
      startMs: runStartMs,
      endMs: runEndMs,
      skewMs: runStartMs - runEndMs,
      leftPercent: 0,
      text: `clock skew: run ended_at ${absoluteLabel(runEndMs)} precedes started_at ${absoluteLabel(runStartMs)} by ${formatDurationMs(runStartMs - runEndMs)}`,
    });
  }

  const wallTime = wallTimeOf(
    runStartMs,
    runEndMs,
    clampMs,
    domainStartMs,
    domainEndMs,
    rangeSource,
  );
  const modelRows = rows.filter((row) => row.kind === "model");
  const toolRows = rows.filter((row) => row.kind === "tool");
  const approvalRows = rows.filter((row) => row.kind === "approval_wait");
  const stats = computeStats(rows, modelRows, toolRows, approvalRows, trace, wallTime);

  return {
    rows,
    anomalies,
    domainStartMs,
    domainEndMs,
    spanMs,
    axisOriginMs,
    rangeSource,
    rangeIncomplete,
    watermarkMs: confirmedWatermark,
    clampMs,
    frozen,
    phase: trace.phase,
    ticks: buildTicks(domainStartMs, domainStartMs + spanMs, axisOriginMs, 5),
    textRows: rows.map((row) => row.text),
    stats,
  };
}

/** Stable sort for the waterfall / table. Duration mode keeps untimed rows last. */
export function sortWaterfallRows(rows: readonly WaterfallRow[], mode: SortMode): WaterfallRow[] {
  const sorted = [...rows];
  if (mode === "duration") {
    sorted.sort((left, right) => {
      if (left.durationMs === null && right.durationMs === null) {
        return left.executionIndex - right.executionIndex;
      }
      if (left.durationMs === null) return 1;
      if (right.durationMs === null) return -1;
      if (right.durationMs !== left.durationMs) return right.durationMs - left.durationMs;
      return left.executionIndex - right.executionIndex;
    });
    return sorted;
  }
  sorted.sort(
    (left, right) =>
      left.executionIndex - right.executionIndex ||
      compareStrings(left.operationId, right.operationId),
  );
  return sorted;
}

export interface TimeRange {
  startMs: number;
  endMs: number;
}

/** Clamp a range into the domain, enforcing a minimum (and maximum) span. */
export function fitRange(
  startMs: number,
  endMs: number,
  fullStartMs: number,
  fullEndMs: number,
  minSpanMs: number,
): TimeRange {
  const fullSpan = fullEndMs - fullStartMs;
  if (fullSpan <= 0) return { startMs: fullStartMs, endMs: fullEndMs };
  const minSpan = Math.max(1, Math.min(fullSpan, minSpanMs));
  const requested = Math.abs(endMs - startMs);
  const span = Math.min(fullSpan, Math.max(minSpan, requested));
  if (span >= fullSpan) return { startMs: fullStartMs, endMs: fullEndMs };
  const center = (startMs + endMs) / 2;
  let start = center - span / 2;
  if (start + span > fullEndMs) start = fullEndMs - span;
  if (start < fullStartMs) start = fullStartMs;
  return { startMs: start, endMs: start + span };
}

/** Zoom around an axis fraction; used by wheel zoom and range presets. */
export function zoomTimeRange(
  range: TimeRange,
  fraction: number,
  factor: number,
  fullStartMs: number,
  fullEndMs: number,
  minSpanMs: number,
): TimeRange {
  const fullSpan = Math.max(1, fullEndMs - fullStartMs);
  const span = Math.max(1, range.endMs - range.startMs);
  const anchorFraction = clamp(fraction, 0, 1);
  const cursorMs = range.startMs + span * anchorFraction;
  const minSpan = Math.max(1, Math.min(fullSpan, minSpanMs));
  const nextSpan = Math.min(fullSpan, Math.max(minSpan, span * factor));
  return fitRange(
    cursorMs - nextSpan * anchorFraction,
    cursorMs + nextSpan * (1 - anchorFraction),
    fullStartMs,
    fullEndMs,
    minSpan,
  );
}

/** The "slow calls" preset: range covering non-root operations above a threshold. */
export function slowCallRange(
  rows: readonly WaterfallRow[],
  fullStartMs: number,
  fullEndMs: number,
): TimeRange | null {
  const fullSpan = Math.max(1, fullEndMs - fullStartMs);
  const threshold = Math.max(1000, fullSpan * 0.05);
  const slow = rows.filter(
    (row) =>
      row.kind !== "run" &&
      !row.clockSkew &&
      row.durationMs !== null &&
      row.durationMs >= threshold &&
      row.renderStartMs !== null &&
      row.renderEndMs !== null,
  );
  if (slow.length === 0) return null;
  let start = Number.POSITIVE_INFINITY;
  let end = Number.NEGATIVE_INFINITY;
  for (const row of slow) {
    const rowStart = row.renderStartMs as number;
    const rowEnd = row.renderEndMs as number;
    if (rowStart < start) start = rowStart;
    if (rowEnd > end) end = rowEnd;
  }
  if (!(end > start)) end = start + 1;
  const pad = Math.max((end - start) * 0.05, 200);
  return fitRange(
    start - pad,
    end + pad,
    fullStartMs,
    fullEndMs,
    Math.max(1, Math.min(1000, fullSpan / 1000)),
  );
}

/**
 * Position of a row inside an active (zoomed) range. Returns null when the row is
 * outside the range. Point rows keep a minimum visual width; widthPercent stays
 * the true proportion so duration is never distorted.
 */
export function rowPositionInRange(
  row: WaterfallRow,
  rangeStartMs: number,
  rangeEndMs: number,
): RowPosition | null {
  if (row.renderStartMs === null || row.renderEndMs === null) return null;
  const span = Math.max(1, rangeEndMs - rangeStartMs);
  const start = row.renderStartMs;
  const end = row.renderEndMs;
  if (end < rangeStartMs || start > rangeEndMs) return null;

  let leftPercent = clamp(((start - rangeStartMs) / span) * 100, 0, 100);
  if (end === start) {
    leftPercent = clamp(leftPercent, 0, 100 - MIN_VISUAL_WIDTH_PERCENT);
  }
  const rightPercent = clamp(((end - rangeStartMs) / span) * 100, 0, 100);
  const widthPercent = Math.max(0, rightPercent - leftPercent);
  const visualWidthPercent = Math.max(
    widthPercent,
    Math.min(MIN_VISUAL_WIDTH_PERCENT, 100 - leftPercent),
  );
  return { leftPercent, widthPercent, visualWidthPercent };
}
