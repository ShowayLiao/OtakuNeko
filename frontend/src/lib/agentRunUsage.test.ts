import { describe, expect, it } from "vitest";

import type { AgentEventEnvelope } from "@/services/agent/client";

import {
  aggregateRunUsage,
  applyModelCallEvent,
  deriveCacheHitRate,
  deriveUncachedInputTokens,
  emptyRunUsage,
  formatCacheHitRate,
  formatModelTime,
  formatTokenCountCompact,
  formatTokenCountFull,
  formatUsageMetric,
} from "./agentRunUsage";

let sequence = 0;

function agentEvent(
  event_type: string,
  payload: Record<string, unknown>,
  overrides: Partial<AgentEventEnvelope> = {},
): AgentEventEnvelope {
  sequence += 1;
  return {
    schema_version: "1.0",
    event_id: `usage-event-${sequence}`,
    run_id: "run-1",
    sequence,
    event_type,
    payload_type: "TestPayload",
    durability: "durable_fact",
    payload,
    ...overrides,
  };
}

function completed(
  model_call_id: string,
  usage: Record<string, unknown> | null,
  extra: Record<string, unknown> = {},
  overrides: Partial<AgentEventEnvelope> = {},
): AgentEventEnvelope {
  return agentEvent(
    "model.completed",
    { model_call_id, usage, ...extra },
    overrides,
  );
}

function started(
  model_call_id: string,
  extra: Record<string, unknown> = {},
): AgentEventEnvelope {
  return agentEvent("model.started", { model_call_id, ...extra });
}

describe("agentRunUsage", () => {
  it("空事件聚合返回全空 unknown 摘要", () => {
    const summary = emptyRunUsage("run-9");
    expect(summary.calls).toEqual([]);
    expect(summary.pendingStarts).toBe(0);
    expect(summary.inputTokens).toBeNull();
    expect(summary.outputTokens).toBeNull();
    expect(summary.totalTokens).toBeNull();
    expect(summary.cacheReadTokens).toBeNull();
    expect(summary.cacheWriteTokens).toBeNull();
    expect(summary.cacheMissTokens).toBeNull();
    expect(summary.ttftMs).toBeNull();
    expect(summary.latencyMs).toBeNull();
    expect(summary.completeness).toBe("unavailable");

    const aggregated = aggregateRunUsage([]);
    expect(aggregated.runId).toBe("");
    expect(aggregated.calls).toEqual([]);
    expect(aggregated.completeness).toBe("unavailable");
  });

  it("单次完整结算聚合数值且用量完整", () => {
    const summary = aggregateRunUsage([
      completed(
        "call-1",
        {
          input_tokens: 100,
          output_tokens: 20,
          cache_read_tokens: 64,
          cache_miss_tokens: 36,
          cache_write_tokens: null,
        },
        {
          latency_ms: 800,
          first_token_latency_ms: 120,
          call_kind: "conversation",
          usage_source: "provider",
        },
      ),
    ]);

    expect(summary.calls).toHaveLength(1);
    expect(summary.calls[0].status).toBe("succeeded");
    expect(summary.calls[0].purpose).toBe("conversation");
    expect(summary.calls[0].startedSequence).toBeNull();
    expect(summary.calls[0].usage.totalTokens).toBe(120);
    expect(summary.inputTokens).toBe(100);
    expect(summary.outputTokens).toBe(20);
    expect(summary.totalTokens).toBe(120);
    expect(summary.cacheReadTokens).toBe(64);
    expect(summary.cacheWriteTokens).toBeNull();
    expect(summary.cacheMissTokens).toBe(36);
    expect(summary.ttftMs).toBe(120);
    expect(summary.latencyMs).toBe(800);
    expect(summary.pendingStarts).toBe(0);
    expect(summary.completeness).toBe("complete");
  });

  it("usage 为 null 的调用不产生数值且不污染其他调用", () => {
    const summary = aggregateRunUsage([
      completed("call-1", null, { latency_ms: 200 }),
      completed(
        "call-2",
        { input_tokens: 50, output_tokens: 5 },
        {
          latency_ms: 300,
        },
      ),
    ]);

    expect(summary.calls).toHaveLength(2);
    expect(summary.calls[0].usage).toEqual({
      inputTokens: null,
      outputTokens: null,
      totalTokens: null,
      cacheReadTokens: null,
      cacheWriteTokens: null,
      cacheMissTokens: null,
    });
    expect(summary.inputTokens).toBe(50);
    expect(summary.outputTokens).toBe(5);
    expect(summary.totalTokens).toBe(55);
    expect(summary.completeness).toBe("partial");
  });

  it("缓存读取与未命中的真实 0 保留为 0 并显示 0", () => {
    const summary = aggregateRunUsage([
      completed(
        "call-1",
        {
          input_tokens: 10,
          output_tokens: 2,
          cache_read_tokens: 0,
          cache_miss_tokens: 0,
        },
        { latency_ms: 100 },
      ),
    ]);

    expect(summary.cacheReadTokens).toBe(0);
    expect(summary.cacheMissTokens).toBe(0);
    expect(summary.completeness).toBe("complete");
    expect(formatUsageMetric(summary.cacheReadTokens)).toBe("0");
  });

  it("同 model_call_id 重复 completed 只计一次", () => {
    const usage = { input_tokens: 100, output_tokens: 20 };
    const summary = aggregateRunUsage([
      completed("call-1", usage, { latency_ms: 800 }),
      completed("call-1", usage, { latency_ms: 800 }),
    ]);

    expect(summary.calls).toHaveLength(1);
    expect(summary.inputTokens).toBe(100);
    expect(summary.outputTokens).toBe(20);
    expect(summary.latencyMs).toBe(800);
  });

  it("同 id 后到事件补齐字段时取非空并集且不重复累加", () => {
    const summary = aggregateRunUsage([
      completed("call-1", { input_tokens: 100 }),
      completed("call-1", { output_tokens: 20, cache_read_tokens: 5 }),
    ]);

    expect(summary.calls).toHaveLength(1);
    expect(summary.calls[0].usage).toEqual({
      inputTokens: 100,
      outputTokens: 20,
      totalTokens: 120,
      cacheReadTokens: 5,
      cacheWriteTokens: null,
      cacheMissTokens: null,
    });
    expect(summary.inputTokens).toBe(100);
    expect(summary.outputTokens).toBe(20);
    expect(summary.calls[0].usageComplete).toBe(true);
  });

  it("乱序到达的调用按提交序号排序", () => {
    const summary = aggregateRunUsage([
      completed("call-1", null, {}, { sequence: 5 }),
      completed("call-2", null, {}, { sequence: 3 }),
    ]);

    expect(summary.calls.map((call) => call.modelCallId)).toEqual([
      "call-2",
      "call-1",
    ]);
    expect(summary.calls.map((call) => call.sequence)).toEqual([3, 5]);
  });

  it("工具调用前后两次结算：无 usage 的一次不拉低已有 token 值", () => {
    const summary = aggregateRunUsage([
      completed("call-1", null, { call_kind: "conversation" }),
      completed(
        "call-2",
        { input_tokens: 96, output_tokens: 12 },
        {
          latency_ms: 500,
        },
      ),
    ]);

    expect(summary.calls).toHaveLength(2);
    expect(summary.inputTokens).toBe(96);
    expect(summary.outputTokens).toBe(12);
    expect(summary.completeness).toBe("partial");
  });

  it("TTFT 一次有效一次为 null 时取有效值", () => {
    const summary = aggregateRunUsage([
      completed("call-1", null, { first_token_latency_ms: null }),
      completed("call-2", null, { first_token_latency_ms: 120 }),
    ]);

    expect(summary.ttftMs).toBe(120);
  });

  it("多次有效 TTFT 取提交序号最大的一次", () => {
    const summary = aggregateRunUsage([
      // 序号更大的事件先到，聚合仍按序号决定展示值。
      completed(
        "call-2",
        null,
        { first_token_latency_ms: 240 },
        { sequence: 9 },
      ),
      completed(
        "call-1",
        null,
        { first_token_latency_ms: 120 },
        { sequence: 4 },
      ),
    ]);

    expect(summary.calls.map((call) => call.modelCallId)).toEqual([
      "call-1",
      "call-2",
    ]);
    expect(summary.ttftMs).toBe(240);
  });

  it("latency 对已知值求和，单条缺失时标记不完整", () => {
    const complete = aggregateRunUsage([
      completed("call-1", null, { latency_ms: 800 }),
      completed("call-2", null, { latency_ms: 900 }),
    ]);
    expect(complete.latencyMs).toBe(1700);

    const missing = aggregateRunUsage([
      completed("call-1", null, { latency_ms: 800 }),
      completed("call-2", null),
    ]);
    expect(missing.latencyMs).toBe(800);
    expect(missing.completeness).toBe("partial");
  });

  it("model.failed 计入调用状态并降级完整性", () => {
    const start = started("call-1", { call_kind: "conversation" });
    const failed = agentEvent("model.failed", {
      model_call_id: "call-1",
      error_code: "provider_timeout",
    });
    const summary = aggregateRunUsage([start, failed]);

    expect(summary.calls).toHaveLength(1);
    expect(summary.calls[0].status).toBe("failed");
    expect(summary.calls[0].startedSequence).toBe(start.sequence);
    expect(summary.pendingStarts).toBe(0);
    expect(summary.inputTokens).toBeNull();
    expect(summary.completeness).toBe("partial");
  });

  it("只有 model.started 时 pendingStarts 计数并标记不完整", () => {
    const summary = aggregateRunUsage([started("call-1")]);

    expect(summary.calls).toEqual([]);
    expect(summary.pendingStarts).toBe(1);
    expect(summary.completeness).toBe("partial");

    const settled = aggregateRunUsage([
      started("call-1"),
      completed(
        "call-1",
        { input_tokens: 8, output_tokens: 2 },
        {
          latency_ms: 100,
        },
      ),
    ]);
    expect(settled.pendingStarts).toBe(0);
    expect(settled.calls[0].startedSequence).not.toBeNull();
  });

  it("缺少 model_call_id 的事件被忽略且不崩溃", () => {
    const summary = emptyRunUsage("run-1");
    const event = agentEvent("model.completed", {
      usage: { input_tokens: 100 },
    });

    expect(applyModelCallEvent(summary, event)).toBe(summary);
    expect(aggregateRunUsage([event]).calls).toEqual([]);
  });

  it("ephemeral_delta 事件被忽略", () => {
    const summary = emptyRunUsage("run-1");
    const event = completed(
      "call-1",
      { input_tokens: 100 },
      {},
      {
        durability: "ephemeral_delta",
      },
    );

    expect(applyModelCallEvent(summary, event)).toBe(summary);
    expect(aggregateRunUsage([event]).calls).toEqual([]);
  });

  it("其他 Run 的事件不计入当前 Run", () => {
    const summary = emptyRunUsage("run-1");
    const otherRun = completed(
      "call-2",
      { input_tokens: 999 },
      {},
      {
        run_id: "run-2",
      },
    );

    expect(applyModelCallEvent(summary, otherRun)).toBe(summary);
    const aggregated = aggregateRunUsage([
      completed("call-1", { input_tokens: 100, output_tokens: 20 }),
      otherRun,
    ]);
    expect(aggregated.runId).toBe("run-1");
    expect(aggregated.calls).toHaveLength(1);
    expect(aggregated.inputTokens).toBe(100);
  });

  it("total 缺失时由 input+output 推导，有上报 total 时优先上报值", () => {
    const summary = aggregateRunUsage([
      completed("call-1", { input_tokens: 100, output_tokens: 20 }),
      completed("call-2", {
        input_tokens: 100,
        output_tokens: 50,
        total_tokens: 200,
      }),
    ]);

    expect(summary.calls[0].usage.totalTokens).toBe(120);
    expect(summary.calls[1].usage.totalTokens).toBe(200);
    expect(summary.totalTokens).toBe(320);
  });

  it("formatUsageMetric 对 null、真实值和缩写格式正确", () => {
    expect(formatUsageMetric(null)).toBe("—");
    expect(formatUsageMetric(0)).toBe("0");
    expect(formatUsageMetric(64)).toBe("64");
    expect(formatUsageMetric(1500)).toBe("1.5K");
    expect(formatUsageMetric(2_000_000)).toBe("2M");
  });

  it("重复 started 不重复累计 pendingStarts", () => {
    const summary = aggregateRunUsage([started("call-1"), started("call-1")]);

    expect(summary.calls).toEqual([]);
    expect(summary.pendingStarts).toBe(1);
  });
});

describe("token usage 归一化与聚合口径", () => {
  it("单次命中率 = cache_read / input，未缓存输入取上报 cache_miss", () => {
    const summary = aggregateRunUsage([
      completed(
        "call-1",
        {
          input_tokens: 100,
          output_tokens: 20,
          cache_read_tokens: 64,
          cache_miss_tokens: 36,
        },
        { latency_ms: 500 },
      ),
    ]);

    expect(summary.calls[0].cacheHitRate).toBeCloseTo(0.64);
    expect(summary.calls[0].uncachedInputTokens).toBe(36);
    expect(summary.cacheHitRate).toBeCloseTo(0.64);
    expect(summary.uncachedInputTokens).toBe(36);
    expect(summary.cacheHitCoverage).toEqual({
      coveredCalls: 1,
      settledCalls: 1,
    });
  });

  it("全部命中显示 100%，命中 0 保留 0%", () => {
    const full = aggregateRunUsage([
      completed("call-1", {
        input_tokens: 1000,
        cache_read_tokens: 1000,
        cache_miss_tokens: 0,
      }),
    ]);
    expect(full.cacheHitRate).toBe(1);
    expect(formatCacheHitRate(full.cacheHitRate)).toBe("100%");
    expect(formatCacheHitRate(full.cacheHitRate, "full")).toBe("100%");
    expect(formatCacheHitRate(full.calls[0].cacheHitRate)).toBe("100%");

    const miss = aggregateRunUsage([
      completed("call-1", {
        input_tokens: 500,
        cache_read_tokens: 0,
        cache_miss_tokens: 500,
      }),
    ]);
    expect(miss.cacheHitRate).toBe(0);
    expect(formatCacheHitRate(miss.cacheHitRate)).toBe("0%");
    expect(formatCacheHitRate(miss.cacheHitRate, "full")).toBe("0%");
  });

  it("Provider 未提供缓存统计时命中率为 null，不伪造 0", () => {
    const summary = aggregateRunUsage([
      completed(
        "call-1",
        { input_tokens: 300, output_tokens: 10 },
        { latency_ms: 200 },
      ),
    ]);

    expect(summary.cacheReadTokens).toBeNull();
    expect(summary.cacheHitRate).toBeNull();
    expect(formatCacheHitRate(summary.cacheHitRate)).toBe("—");
    // 缓存是可选统计，缺少缓存字段本身不算 usage 不完整。
    expect(summary.completeness).toBe("complete");
  });

  it("input 为 0 时不产生除零错误", () => {
    const summary = aggregateRunUsage([
      completed("call-1", {
        input_tokens: 0,
        output_tokens: 1,
        cache_read_tokens: 0,
      }),
    ]);

    expect(summary.cacheHitRate).toBeNull();
    expect(summary.calls[0].cacheHitRate).toBeNull();
  });

  it("多次调用按输入加权计算，不是算术平均", () => {
    const summary = aggregateRunUsage([
      completed("call-1", {
        input_tokens: 12_000,
        cache_read_tokens: 6_400,
        cache_miss_tokens: 5_600,
      }),
      completed("call-2", {
        input_tokens: 15_000,
        cache_read_tokens: 12_000,
        cache_miss_tokens: 3_000,
      }),
      completed("call-3", {
        input_tokens: 17_000,
        cache_read_tokens: 15_000,
        cache_miss_tokens: 2_000,
      }),
    ]);

    // Σcache_read / Σinput = 33,400 / 44,000 ≈ 0.75909
    expect(summary.cacheHitRate).toBeCloseTo(33_400 / 44_000, 6);
    expect(formatCacheHitRate(summary.cacheHitRate)).toBe("75%");
    expect(formatCacheHitRate(summary.cacheHitRate, "full")).toBe("75.9%");
  });

  it("部分调用缺缓存统计时只按已知调用加权并标记覆盖范围", () => {
    const summary = aggregateRunUsage([
      completed("call-1", {
        input_tokens: 1000,
        cache_read_tokens: 500,
        cache_miss_tokens: 500,
      }),
      completed("call-2", {
        input_tokens: 1000,
        cache_read_tokens: 900,
        cache_miss_tokens: 100,
      }),
      completed("call-3", { input_tokens: 1000, output_tokens: 5 }),
    ]);

    expect(summary.cacheHitRate).toBeCloseTo(1400 / 2000, 6);
    expect(summary.cacheHitCoverage).toEqual({
      coveredCalls: 2,
      settledCalls: 3,
    });
    // call-3 缺 output 之外也缺 usage 完整度，因此整体不完整。
    expect(summary.completeness).toBe("partial");
  });

  it("接近 100% 的命中率不会被显示成 100%", () => {
    expect(formatCacheHitRate(0.996)).toBe("99%");
    expect(formatCacheHitRate(0.996, "full")).toBe("99.6%");
    expect(formatCacheHitRate(0.85714)).toBe("85%");
    expect(formatCacheHitRate(0.85714, "full")).toBe("85.7%");
    expect(formatCacheHitRate(1)).toBe("100%");
  });

  it("未缓存输入优先 provider 的 cache_miss，否则由 input-read-write 推导", () => {
    expect(
      deriveUncachedInputTokens({
        inputTokens: 100,
        outputTokens: 5,
        totalTokens: 105,
        cacheReadTokens: 64,
        cacheWriteTokens: null,
        cacheMissTokens: 36,
      }),
    ).toBe(36);

    expect(
      deriveUncachedInputTokens({
        inputTokens: 100,
        outputTokens: 5,
        totalTokens: 105,
        cacheReadTokens: 64,
        cacheWriteTokens: null,
        cacheMissTokens: null,
      }),
    ).toBe(36);

    expect(
      deriveUncachedInputTokens({
        inputTokens: 100,
        outputTokens: 5,
        totalTokens: 105,
        cacheReadTokens: 64,
        cacheWriteTokens: 10,
        cacheMissTokens: null,
      }),
    ).toBe(26);

    // 缺少 input 或 cache_read 时无法可靠推导。
    expect(
      deriveUncachedInputTokens({
        inputTokens: null,
        outputTokens: 5,
        totalTokens: null,
        cacheReadTokens: 64,
        cacheWriteTokens: null,
        cacheMissTokens: null,
      }),
    ).toBeNull();
  });

  it("deriveCacheHitRate 拒绝越界与非法值", () => {
    expect(deriveCacheHitRate(100, 64)).toBeCloseTo(0.64);
    expect(deriveCacheHitRate(null, 64)).toBeNull();
    expect(deriveCacheHitRate(100, null)).toBeNull();
    expect(deriveCacheHitRate(0, 0)).toBeNull();
    expect(deriveCacheHitRate(10, 11)).toBeNull();
  });

  it("失败调用保留已知消耗且不参与成功累计", () => {
    const summary = aggregateRunUsage([
      agentEvent("model.started", {
        model_call_id: "call-1",
        call_kind: "conversation",
      }),
      agentEvent("model.failed", {
        model_call_id: "call-1",
        error_code: "provider_stream_incomplete",
        usage: { input_tokens: 400, output_tokens: 12, cache_read_tokens: 300 },
        usage_source: "provider",
        usage_complete: false,
      }),
    ]);

    expect(summary.calls).toHaveLength(1);
    expect(summary.calls[0].status).toBe("failed");
    expect(summary.inputTokens).toBe(400);
    expect(summary.outputTokens).toBe(12);
    expect(summary.cacheReadTokens).toBe(300);
    expect(summary.completeness).toBe("partial");
  });

  it("状态栏与 Popover 使用统一的紧凑/完整格式化", () => {
    expect(formatTokenCountCompact(null)).toBe("—");
    expect(formatTokenCountCompact(0)).toBe("0 tok");
    expect(formatTokenCountCompact(405)).toBe("405 tok");
    expect(formatTokenCountCompact(4_800)).toBe("4.8K tok");
    expect(formatTokenCountCompact(88_800)).toBe("89K tok");
    expect(formatTokenCountCompact(19_378_604)).toBe("19.4M tok");

    expect(formatTokenCountFull(null)).toBe("—");
    expect(formatTokenCountFull(4_800)).toBe("4,800 tok");
    expect(formatTokenCountFull(88_800)).toBe("88,800 tok");
    expect(formatTokenCountFull(19_378_604)).toBe("19,378,604 tok");
  });

  it("模型耗时格式复用秒/毫秒规则", () => {
    expect(formatModelTime(null)).toBe("—");
    expect(formatModelTime(800)).toBe("800ms");
    expect(formatModelTime(22_600)).toBe("22.6s");
    expect(formatModelTime(12_300)).toBe("12.3s");
  });
});
