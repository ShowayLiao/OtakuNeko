import type { AgentEventEnvelope } from "@/services/agent/client";

import { formatTokenCount } from "./activityTimeline";

/**
 * 公开 SSE 投影中一次模型调用可用的 token 用量。缺失一律保持 `null`，不用 0
 * 顶替未知值；真实上报的 0（例如缓存未命中）保留为 0。
 */
export interface PublicModelUsage {
  inputTokens: number | null;
  outputTokens: number | null;
  totalTokens: number | null;
  cacheReadTokens: number | null;
  cacheWriteTokens: number | null;
  cacheMissTokens: number | null;
}

/** 模型调用用途，来自公开事件 `call_kind`；无法识别时归为 unknown。 */
export type ModelCallPurpose =
  | "conversation"
  | "summarization"
  | "subagent"
  | "background"
  | "unknown";

export type ModelCallStatus = "succeeded" | "failed";

/**
 * complete：所有已结算调用字段齐全、无失败、无未结算；
 * partial：存在失败/未结算/缺字段；unavailable：Run 尚无任何结算。
 */
export type RunUsageCompleteness = "complete" | "partial" | "unavailable";

/** 单次调用与 Run 累计的派生口径；未知一律 `null`。 */
export interface UsageDerivedMetrics {
  /** cache_read / input，输入未知或非正时为 null。 */
  cacheHitRate: number | null;
  /** 未命中缓存的输入：优先 provider 上报的 cache_miss，其次 input-read-write。 */
  uncachedInputTokens: number | null;
}

export interface ModelCallUsage extends UsageDerivedMetrics {
  modelCallId: string;
  purpose: ModelCallPurpose;
  status: ModelCallStatus;
  /** 结算事件（completed/failed）的提交序号；列表按它排序。 */
  sequence: number;
  /** 对应 model.started 的提交序号；started 先于 completed 到达时才有值。 */
  startedSequence: number | null;
  usage: PublicModelUsage;
  ttftMs: number | null;
  latencyMs: number | null;
  usageSource: "provider" | "unknown" | "mixed" | null;
  usageComplete: boolean;
}

/**
 * 加权缓存命中率的统计覆盖：只有 input 与 cache_read 均已知的调用才进入分母。
 * coveredCalls 少于 settledCalls 时，命中率只能算「部分统计」。
 */
export interface CacheHitCoverage {
  coveredCalls: number;
  settledCalls: number;
}

/** 当前选中 Run 的公开模型用量摘要（纯前端投影，不复制事件流）。 */
export interface RunUsageSummary extends UsageDerivedMetrics {
  runId: string;
  calls: ModelCallUsage[];
  /**
   * 已开始、尚未结算的调用账本（model_call_id → 开始事件序号）。
   * 用于同 id 重复 started 的幂等计数；渲染只关心 pendingStarts。
   */
  startedCalls: Record<string, number>;
  pendingStarts: number;
  inputTokens: number | null;
  outputTokens: number | null;
  totalTokens: number | null;
  cacheReadTokens: number | null;
  cacheWriteTokens: number | null;
  cacheMissTokens: number | null;
  /** 加权口径：Σ cache_read / Σ input（仅在两者均已知的调用上求和）。 */
  cacheHitCoverage: CacheHitCoverage;
  ttftMs: number | null;
  latencyMs: number | null;
  completeness: RunUsageCompleteness;
}

const CALL_PURPOSES: readonly ModelCallPurpose[] = [
  "conversation",
  "summarization",
  "subagent",
  "background",
];

const USAGE_SOURCES = ["provider", "unknown", "mixed"] as const;

function emptyUsage(): PublicModelUsage {
  return {
    inputTokens: null,
    outputTokens: null,
    totalTokens: null,
    cacheReadTokens: null,
    cacheWriteTokens: null,
    cacheMissTokens: null,
  };
}

function deriveUsageMetrics(usage: PublicModelUsage): UsageDerivedMetrics {
  return {
    cacheHitRate: deriveCacheHitRate(usage.inputTokens, usage.cacheReadTokens),
    uncachedInputTokens: deriveUncachedInputTokens(usage),
  };
}

/**
 * 单次调用的缓存命中率。input 未知、非正或 cache_read 越界时返回 null，
 * 避免除零与伪造命中率；已知的 0 会得到 0。
 */
export function deriveCacheHitRate(
  inputTokens: number | null,
  cacheReadTokens: number | null,
): number | null {
  if (inputTokens === null || cacheReadTokens === null) return null;
  if (inputTokens <= 0 || cacheReadTokens < 0) return null;
  if (cacheReadTokens > inputTokens) return null;
  return cacheReadTokens / inputTokens;
}

/**
 * 未缓存输入。优先使用 provider 明确上报的 cache_miss；否则在 input 与
 * cache_read 已知时用 input - cache_read - cache_write 推导（cache_write 未知
 * 时按 0 处理，OpenAI/DeepSeek 口径没有缓存写入），结果非负才采用。
 */
export function deriveUncachedInputTokens(
  usage: PublicModelUsage,
): number | null {
  if (usage.cacheMissTokens !== null) {
    return usage.cacheMissTokens >= 0 ? usage.cacheMissTokens : null;
  }
  const { inputTokens, cacheReadTokens, cacheWriteTokens } = usage;
  if (inputTokens === null || cacheReadTokens === null) return null;
  const uncached = inputTokens - cacheReadTokens - (cacheWriteTokens ?? 0);
  return uncached >= 0 ? uncached : null;
}

export function emptyRunUsage(runId: string): RunUsageSummary {
  return {
    runId,
    calls: [],
    startedCalls: {},
    pendingStarts: 0,
    inputTokens: null,
    outputTokens: null,
    totalTokens: null,
    cacheReadTokens: null,
    cacheWriteTokens: null,
    cacheMissTokens: null,
    cacheHitRate: null,
    uncachedInputTokens: null,
    cacheHitCoverage: { coveredCalls: 0, settledCalls: 0 },
    ttftMs: null,
    latencyMs: null,
    completeness: "unavailable",
  };
}

function asRecord(value: unknown): Record<string, unknown> | null {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    return null;
  }
  return value as Record<string, unknown>;
}

function numberField(
  source: Record<string, unknown>,
  key: string,
): number | null {
  const value = source[key];
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function stringField(
  source: Record<string, unknown>,
  key: string,
): string | null {
  const value = source[key];
  return typeof value === "string" && value.length > 0 ? value : null;
}

function parsePurpose(payload: Record<string, unknown>): ModelCallPurpose {
  const value = stringField(payload, "call_kind");
  const match = CALL_PURPOSES.find((purpose) => purpose === value);
  return match ?? "unknown";
}

function parseUsageSource(
  payload: Record<string, unknown>,
): ModelCallUsage["usageSource"] {
  const value = stringField(payload, "usage_source");
  const match = USAGE_SOURCES.find((source) => source === value);
  return match ?? null;
}

function parsePublicUsage(payload: Record<string, unknown>): {
  usage: PublicModelUsage;
  complete: boolean;
} {
  const raw = asRecord(payload.usage);
  if (!raw) return { usage: emptyUsage(), complete: false };
  const inputTokens = numberField(raw, "input_tokens");
  const outputTokens = numberField(raw, "output_tokens");
  const reportedTotal = numberField(raw, "total_tokens");
  const usage: PublicModelUsage = {
    inputTokens,
    outputTokens,
    // 已上报总量优先；协议保证 input/output 两项实报时才允许相加推导。
    totalTokens:
      reportedTotal ??
      (inputTokens !== null && outputTokens !== null
        ? inputTokens + outputTokens
        : null),
    cacheReadTokens: numberField(raw, "cache_read_tokens"),
    cacheWriteTokens: numberField(raw, "cache_write_tokens"),
    cacheMissTokens: numberField(raw, "cache_miss_tokens"),
  };
  // 后端 P1.1 会给出 usage_complete；事件未携带时按「输入与输出均实报」保守判断。
  const reportedComplete = payload.usage_complete;
  const complete =
    typeof reportedComplete === "boolean"
      ? reportedComplete
      : usage.inputTokens !== null && usage.outputTokens !== null;
  return { usage, complete };
}

function readModelCall(
  payload: Record<string, unknown>,
  modelCallId: string,
  status: ModelCallStatus,
  sequence: number,
  startedSequence: number | null,
): ModelCallUsage {
  const parsed = parsePublicUsage(payload);
  return {
    modelCallId,
    purpose: parsePurpose(payload),
    status,
    sequence,
    startedSequence,
    usage: parsed.usage,
    ttftMs: numberField(payload, "first_token_latency_ms"),
    latencyMs: numberField(payload, "latency_ms"),
    usageSource: parseUsageSource(payload),
    usageComplete: parsed.complete,
    ...deriveUsageMetrics(parsed.usage),
  };
}

/**
 * 同一 model_call_id 的重复投影合并：序号大的事件优先决定状态与序号，其余字段
 * 取非空并集，避免重复累加；合并后总量再按 input/output 补齐，派生指标重算。
 */
function mergeModelCall(
  previous: ModelCallUsage,
  incoming: ModelCallUsage,
): ModelCallUsage {
  const base = incoming.sequence >= previous.sequence ? incoming : previous;
  const other = base === incoming ? previous : incoming;
  const inputTokens = base.usage.inputTokens ?? other.usage.inputTokens;
  const outputTokens = base.usage.outputTokens ?? other.usage.outputTokens;
  const reportedTotal = base.usage.totalTokens ?? other.usage.totalTokens;
  const usage: PublicModelUsage = {
    inputTokens,
    outputTokens,
    totalTokens:
      reportedTotal ??
      (inputTokens !== null && outputTokens !== null
        ? inputTokens + outputTokens
        : null),
    cacheReadTokens: base.usage.cacheReadTokens ?? other.usage.cacheReadTokens,
    cacheWriteTokens:
      base.usage.cacheWriteTokens ?? other.usage.cacheWriteTokens,
    cacheMissTokens: base.usage.cacheMissTokens ?? other.usage.cacheMissTokens,
  };
  return {
    modelCallId: base.modelCallId,
    purpose: base.purpose !== "unknown" ? base.purpose : other.purpose,
    status: base.status,
    sequence: Math.max(previous.sequence, incoming.sequence),
    startedSequence: base.startedSequence ?? other.startedSequence,
    usage,
    ttftMs: base.ttftMs ?? other.ttftMs,
    latencyMs: base.latencyMs ?? other.latencyMs,
    usageSource: base.usageSource ?? other.usageSource,
    usageComplete:
      base.usageComplete ||
      other.usageComplete ||
      (inputTokens !== null && outputTokens !== null),
    ...deriveUsageMetrics(usage),
  };
}

/** 已知值求和；全部未知时为 null，真实 0 参与求和且不会被当作缺失。 */
function sumKnown(values: ReadonlyArray<number | null>): number | null {
  let sum: number | null = null;
  for (const value of values) {
    if (value === null) continue;
    sum = (sum ?? 0) + value;
  }
  return sum;
}

/**
 * 加权缓存命中率。禁止对各次调用的命中率取算术平均：这里只对 input 与
 * cache_read 均已知的调用求 Σcache_read / Σinput。部分调用缺少缓存统计时
 * 仍返回已知调用的加权值，并由 cacheHitCoverage 标记覆盖范围。
 */
export function aggregateCacheHitRate(calls: ReadonlyArray<ModelCallUsage>): {
  cacheHitRate: number | null;
  cacheHitCoverage: CacheHitCoverage;
} {
  let readSum = 0;
  let inputSum = 0;
  let coveredCalls = 0;
  for (const call of calls) {
    const { inputTokens, cacheReadTokens } = call.usage;
    if (inputTokens === null || cacheReadTokens === null) continue;
    if (inputTokens <= 0 || cacheReadTokens < 0 || cacheReadTokens > inputTokens) {
      continue;
    }
    coveredCalls += 1;
    inputSum += inputTokens;
    readSum += cacheReadTokens;
  }
  const rate =
    coveredCalls > 0 && inputSum > 0
      ? Math.min(1, Math.max(0, readSum / inputSum))
      : null;
  return {
    cacheHitRate: rate,
    cacheHitCoverage: { coveredCalls, settledCalls: calls.length },
  };
}

function summarizeCompleteness(
  calls: ModelCallUsage[],
  pendingStarts: number,
): RunUsageCompleteness {
  if (calls.length === 0) {
    return pendingStarts > 0 ? "partial" : "unavailable";
  }
  if (pendingStarts > 0) return "partial";
  const degraded = calls.some(
    (call) =>
      call.status === "failed" ||
      !call.usageComplete ||
      call.latencyMs === null,
  );
  return degraded ? "partial" : "complete";
}

function buildRunUsage(
  runId: string,
  calls: ModelCallUsage[],
  startedCalls: Record<string, number>,
): RunUsageSummary {
  const sorted = [...calls].sort(
    (left, right) => left.sequence - right.sequence,
  );
  const pendingStarts = Object.keys(startedCalls).length;
  // TTFT 取提交序号最大的有效值：多调用聚合展示「最近一次有首字延迟的调用」。
  let ttftMs: number | null = null;
  let ttftSequence = Number.NEGATIVE_INFINITY;
  for (const call of sorted) {
    if (call.ttftMs !== null && call.sequence >= ttftSequence) {
      ttftMs = call.ttftMs;
      ttftSequence = call.sequence;
    }
  }
  const { cacheHitRate, cacheHitCoverage } = aggregateCacheHitRate(sorted);
  return {
    runId,
    calls: sorted,
    startedCalls,
    pendingStarts,
    inputTokens: sumKnown(sorted.map((call) => call.usage.inputTokens)),
    outputTokens: sumKnown(sorted.map((call) => call.usage.outputTokens)),
    totalTokens: sumKnown(sorted.map((call) => call.usage.totalTokens)),
    cacheReadTokens: sumKnown(sorted.map((call) => call.usage.cacheReadTokens)),
    cacheWriteTokens: sumKnown(
      sorted.map((call) => call.usage.cacheWriteTokens),
    ),
    cacheMissTokens: sumKnown(sorted.map((call) => call.usage.cacheMissTokens)),
    cacheHitRate,
    cacheHitCoverage,
    uncachedInputTokens: sumKnown(
      sorted.map((call) => call.uncachedInputTokens),
    ),
    ttftMs,
    // 当前 Run 的模型调用是串行的，因此累计已知 latency 即为该 Run 的模型总耗时。
    latencyMs: sumKnown(sorted.map((call) => call.latencyMs)),
    completeness: summarizeCompleteness(sorted, pendingStarts),
  };
}

/**
 * 把一条公开模型调用事件合并进摘要。只接受 durable_fact 且 event_type 以
 * `model.` 开头的事件；同一 model_call_id 幂等，重复事件不重复累加。
 */
export function applyModelCallEvent(
  summary: RunUsageSummary,
  event: AgentEventEnvelope,
): RunUsageSummary {
  if (event.durability !== "durable_fact") return summary;
  if (summary.runId.length > 0 && event.run_id !== summary.runId) {
    return summary;
  }
  if (!event.event_type.startsWith("model.")) return summary;
  const payload = asRecord(event.payload);
  if (!payload) return summary;
  const modelCallId = stringField(payload, "model_call_id");
  if (!modelCallId) return summary;
  const sequence = event.sequence ?? 0;

  if (event.event_type === "model.started") {
    const settledCall = summary.calls.find(
      (call) => call.modelCallId === modelCallId,
    );
    if (settledCall) {
      if (settledCall.startedSequence !== null) return summary;
      const calls = summary.calls.map((call) =>
        call.modelCallId === modelCallId
          ? { ...call, startedSequence: sequence }
          : call,
      );
      return buildRunUsage(summary.runId, calls, summary.startedCalls);
    }
    const knownStart = summary.startedCalls[modelCallId];
    if (knownStart !== undefined && knownStart >= sequence) return summary;
    return buildRunUsage(summary.runId, summary.calls, {
      ...summary.startedCalls,
      [modelCallId]: sequence,
    });
  }

  if (
    event.event_type !== "model.completed" &&
    event.event_type !== "model.failed"
  ) {
    return summary;
  }

  const startedCalls = { ...summary.startedCalls };
  const startedSequence = startedCalls[modelCallId] ?? null;
  delete startedCalls[modelCallId];
  const incoming = readModelCall(
    payload,
    modelCallId,
    event.event_type === "model.failed" ? "failed" : "succeeded",
    sequence,
    startedSequence,
  );
  const existingIndex = summary.calls.findIndex(
    (call) => call.modelCallId === modelCallId,
  );
  const calls =
    existingIndex >= 0
      ? summary.calls.map((call, index) =>
          index === existingIndex ? mergeModelCall(call, incoming) : call,
        )
      : [...summary.calls, incoming];
  return buildRunUsage(summary.runId, calls, startedCalls);
}

/**
 * 从已收到的事件（例如 durable 重放）重建摘要；runId 省略时取首个事件的 Run。
 */
export function aggregateRunUsage(
  events: readonly AgentEventEnvelope[],
  runId?: string,
): RunUsageSummary {
  const targetRunId =
    runId ?? events.find((event) => Boolean(event.run_id))?.run_id ?? "";
  return events.reduce(
    (summary, event) => applyModelCallEvent(summary, event),
    emptyRunUsage(targetRunId),
  );
}

/**
 * 底部状态栏使用的紧凑 token 格式（`89K tok`）；Popover 使用
 * `formatTokenCountFull`（`88,800 tok`）。缺失显示「—」。
 */
export function formatTokenCountCompact(value: number | null): string {
  return value === null ? "—" : `${formatTokenCount(value)} tok`;
}

/** Popover 使用的完整 token 格式（千分位、无缩写）。 */
export function formatTokenCountFull(value: number | null): string {
  return value === null ? "—" : `${value.toLocaleString("en-US")} tok`;
}

/**
 * 缓存命中率格式。紧凑模式取整，Popover 保留 1 位小数；接近 100% 但未达到
 * 100% 时绝不显示为 100%（例如 0.996 → 99% / 99.6%）。
 */
export function formatCacheHitRate(
  rate: number | null,
  precision: "compact" | "full" = "compact",
): string {
  if (rate === null) return "—";
  if (rate >= 1) return "100%";
  if (rate <= 0) return "0%";
  if (precision === "full") {
    return `${(Math.floor(rate * 1000) / 10).toFixed(1)}%`;
  }
  return `${Math.floor(rate * 100)}%`;
}

/** 状态栏模型耗时；未知显示「—」。 */
export function formatModelTime(valueMs: number | null): string {
  if (valueMs === null) return "—";
  if (valueMs < 1000) return `${Math.round(valueMs)}ms`;
  return `${(valueMs / 1000).toFixed(1)}s`;
}

/** 用量数值格式化：缺失显示「—」，真实值复用活动时间线的 token 缩写。 */
export function formatUsageMetric(value: number | null): string {
  return value === null ? "—" : formatTokenCount(value);
}
