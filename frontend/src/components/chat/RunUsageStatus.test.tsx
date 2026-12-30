import { fireEvent, render, screen } from "@testing-library/react";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";

import {
  aggregateRunUsage,
  emptyRunUsage,
  type PublicModelUsage,
} from "@/lib/agentRunUsage";
import type { AgentEventEnvelope } from "@/services/agent/client";

import { RunUsageStatus } from "./RunUsageStatus";

class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}

beforeAll(() => {
  vi.stubGlobal("ResizeObserver", ResizeObserverStub);
});

afterAll(() => {
  vi.unstubAllGlobals();
});

let eventSequence = 0;

function modelEvent(
  eventType: "model.started" | "model.completed",
  payload: Record<string, unknown>,
): AgentEventEnvelope {
  eventSequence += 1;
  return {
    schema_version: "1.0",
    event_id: `usage-status-event-${eventSequence}`,
    run_id: "run-1",
    sequence: eventSequence,
    event_type: eventType,
    payload_type: "ModelEvent",
    durability: "durable_fact",
    payload,
  };
}

function started(modelCallId: string): AgentEventEnvelope {
  return modelEvent("model.started", {
    model_call_id: modelCallId,
    call_kind: "conversation",
  });
}

function completed(
  modelCallId: string,
  usage: PublicModelUsage | null,
  { latencyMs = 800 }: { latencyMs?: number | null } = {},
): AgentEventEnvelope {
  return modelEvent("model.completed", {
    model_call_id: modelCallId,
    call_kind: "conversation",
    usage: usage
      ? {
          input_tokens: usage.inputTokens,
          output_tokens: usage.outputTokens,
          total_tokens: usage.totalTokens,
          cache_read_tokens: usage.cacheReadTokens,
          cache_write_tokens: usage.cacheWriteTokens,
          cache_miss_tokens: usage.cacheMissTokens,
        }
      : null,
    latency_ms: latencyMs,
  });
}

function usage(
  inputTokens: number | null,
  outputTokens: number | null,
  totalTokens: number | null,
  cacheReadTokens: number | null = null,
  cacheWriteTokens: number | null = null,
  cacheMissTokens: number | null = null,
): PublicModelUsage {
  return {
    inputTokens,
    outputTokens,
    totalTokens,
    cacheReadTokens,
    cacheWriteTokens,
    cacheMissTokens,
  };
}

function rowValue(label: string): string | null | undefined {
  const labelNode = screen.getByText(label);
  return labelNode.parentElement?.querySelector("dd")?.textContent;
}

describe("RunUsageStatus", () => {
  it("hides the whole status bar when no Run summary exists", () => {
    const { container } = render(<RunUsageStatus summary={null} />);
    expect(container.childElementCount).toBe(0);
  });

  it("hides the status bar when the Run has no model call at all", () => {
    const summary = emptyRunUsage("run-1");
    const { container } = render(<RunUsageStatus summary={summary} terminal />);
    expect(container.childElementCount).toBe(0);
  });

  it("shows a running label and live tokens while the Run is executing", () => {
    const summary = aggregateRunUsage([
      completed("call-1", usage(100, 20, 120, 64, null, 36)),
    ]);
    render(<RunUsageStatus summary={summary} running />);

    expect(screen.getByTestId("run-usage-model-time").textContent).toContain(
      "运行中",
    );
    const trigger = screen.getByTestId("run-usage-trigger");
    expect(trigger.textContent).toContain("120 tok");
    expect(trigger.textContent).toContain("缓存命中 64%");
    expect(trigger.textContent).not.toContain("部分统计");
  });

  it("shows a running status with a dash while a call is started but not settled", () => {
    const summary = aggregateRunUsage([started("call-1")]);
    render(<RunUsageStatus summary={summary} running />);

    expect(screen.getByTestId("run-usage-model-time").textContent).toContain(
      "运行中",
    );
    expect(screen.getByTestId("run-usage-trigger").textContent).toContain("—");
    expect(screen.getByTestId("run-usage-trigger").textContent).not.toContain(
      "部分统计",
    );
  });

  it("shows the settled model time for a terminal Run", () => {
    const summary = aggregateRunUsage([
      completed("call-1", usage(100, 20, 120, 64, null, 36)),
    ]);
    render(<RunUsageStatus summary={summary} terminal />);
    expect(screen.getByTestId("run-usage-model-time").textContent).toContain(
      "800ms",
    );
  });

  it("renders compact tokens plus cache hit rate and explains them in the popover", async () => {
    const summary = aggregateRunUsage([
      completed("call-1", usage(100, 20, 120, 64, null, 36)),
    ]);
    render(<RunUsageStatus summary={summary} terminal />);

    expect(screen.getByTestId("run-usage-model-time").textContent).toContain(
      "800ms",
    );
    const trigger = screen.getByTestId("run-usage-trigger");
    expect(trigger.textContent).toContain("120 tok");
    expect(trigger.textContent).toContain("缓存命中 64%");
    expect(trigger.textContent).not.toContain("部分统计");

    fireEvent.click(trigger);
    await screen.findByText("模型用量");

    expect(screen.getByTestId("run-usage-total").textContent).toBe("120 tok");
    expect(rowValue("缓存命中率")).toBe("64.0%");
    expect(rowValue("未缓存输入")).toBe("36 tok");
    expect(rowValue("缓存读取")).toBe("64 tok");
    expect(rowValue("输出")).toBe("20 tok");
    expect(screen.queryByText("缓存写入")).toBeNull();
    expect(screen.queryByText("输入")).toBeNull();
    expect(screen.queryByText("首字延迟")).toBeNull();
    expect(screen.queryByText(/第 \d+ 次调用/)).toBeNull();
    expect(screen.queryByTestId("run-usage-note")).toBeNull();
  });

  it("shows a partial marker and a readable note when a call has no usage", async () => {
    const summary = aggregateRunUsage([
      completed("call-1", null, { latencyMs: null }),
      completed("call-2", usage(96, 12, 108, 64, null, 32), {
        latencyMs: 8,
      }),
    ]);
    render(<RunUsageStatus summary={summary} terminal />);

    expect(screen.getByTestId("run-usage-model-time").textContent).toContain(
      "8ms",
    );
    const trigger = screen.getByTestId("run-usage-trigger");
    expect(trigger.textContent).toContain("108 tok");
    expect(trigger.textContent).toContain("缓存命中 66%");
    expect(trigger.textContent).toContain("部分统计");

    fireEvent.click(trigger);
    await screen.findByText("模型用量");
    expect(screen.getByTestId("run-usage-total").textContent).toBe("108 tok");
    expect(rowValue("缓存命中率")).toBe("66.6%");
    expect(rowValue("未缓存输入")).toBe("32 tok");
    expect(rowValue("缓存读取")).toBe("64 tok");
    expect(rowValue("输出")).toBe("12 tok");
    const note = screen.getByTestId("run-usage-note").textContent ?? "";
    expect(note).toContain("1 次调用缺少完整用量");
    expect(note).toContain("缓存命中率仅覆盖 1/2 次调用");
  });

  it("omits the cache hit rate when no call reports cache statistics", async () => {
    const summary = aggregateRunUsage([
      completed("call-1", usage(100, 20, 120)),
    ]);
    render(<RunUsageStatus summary={summary} terminal />);

    const trigger = screen.getByTestId("run-usage-trigger");
    expect(trigger.textContent).toContain("120 tok");
    expect(trigger.textContent).not.toContain("缓存命中");

    fireEvent.click(trigger);
    await screen.findByText("模型用量");
    expect(screen.queryByText("缓存命中率")).toBeNull();
    expect(screen.queryByText("未缓存输入")).toBeNull();
    // 总量已知但分项无法解释时回退展示输入。
    expect(rowValue("输入")).toBe("100 tok");
    expect(rowValue("输出")).toBe("20 tok");
  });

  it("keeps unknown values as a dash instead of filling zeroes", async () => {
    const summary = aggregateRunUsage([
      completed("call-1", null, { latencyMs: 30 }),
    ]);
    render(<RunUsageStatus summary={summary} terminal />);

    expect(screen.getByTestId("run-usage-model-time").textContent).toContain(
      "30ms",
    );
    const trigger = screen.getByTestId("run-usage-trigger");
    expect(trigger.textContent).toContain("—");
    expect(trigger.textContent).toContain("部分统计");
    expect(trigger.textContent).not.toContain("0 tok");

    fireEvent.click(trigger);
    await screen.findByText("模型用量");
    expect(screen.getByTestId("run-usage-total").textContent).toBe("—");
    expect(screen.getByTestId("run-usage-note").textContent).toContain(
      "1 次调用缺少完整用量",
    );
    expect(screen.queryByText("0 tok")).toBeNull();
    expect(screen.queryByText("缓存命中率")).toBeNull();
  });

  it("never rounds a near-100% cache hit rate up to 100%", async () => {
    const summary = aggregateRunUsage([
      completed("call-1", usage(1000, 0, 1000, 996, null, 4)),
    ]);
    render(<RunUsageStatus summary={summary} terminal />);

    const trigger = screen.getByTestId("run-usage-trigger");
    expect(trigger.textContent).toContain("缓存命中 99%");
    expect(trigger.textContent).not.toContain("100%");

    fireEvent.click(trigger);
    await screen.findByText("模型用量");
    expect(rowValue("缓存命中率")).toBe("99.6%");
    expect(screen.queryByText("100%")).toBeNull();
  });

  it("renders cache write only when it is known and non-zero", async () => {
    const summary = aggregateRunUsage([
      completed("call-1", usage(100, 20, 120, 0, 30, 70)),
    ]);
    render(<RunUsageStatus summary={summary} terminal />);

    const trigger = screen.getByTestId("run-usage-trigger");
    expect(trigger.textContent).toContain("缓存命中 0%");

    fireEvent.click(trigger);
    await screen.findByText("模型用量");
    expect(rowValue("缓存命中率")).toBe("0%");
    expect(rowValue("缓存读取")).toBe("0 tok");
    expect(rowValue("未缓存输入")).toBe("70 tok");
    expect(rowValue("缓存写入")).toBe("30 tok");
  });

  it("opens on hover, closes on Escape, and pins open on click until an outside click", () => {
    const summary = aggregateRunUsage([
      completed("call-1", usage(100, 20, 120, 64, null, 36)),
    ]);
    render(<RunUsageStatus summary={summary} terminal />);
    const trigger = screen.getByTestId("run-usage-trigger");

    expect(trigger.getAttribute("aria-expanded")).toBe("false");
    fireEvent.mouseEnter(trigger);
    expect(trigger.getAttribute("aria-expanded")).toBe("true");

    fireEvent.keyDown(document, { key: "Escape" });
    expect(trigger.getAttribute("aria-expanded")).toBe("false");

    fireEvent.click(trigger);
    expect(trigger.getAttribute("aria-expanded")).toBe("true");

    fireEvent.mouseDown(document.body);
    expect(trigger.getAttribute("aria-expanded")).toBe("false");
  });

  it("shows cache hit rate separately from partial marker and renders managed trial quota", async () => {
    const summary = aggregateRunUsage([
      started("call-1"),
      completed("call-2", usage(100, 20, 120, 64, null, 36)),
    ]);
    render(
      <RunUsageStatus
        summary={summary}
        terminal
        trialQuota={{
          availableMicro: 1_234_567,
          grantedMicro: 5_000_000,
          status: "active",
        }}
      />,
    );

    const cacheRate = screen.getByTestId("run-usage-cache-rate");
    const partial = screen.getByTestId("run-usage-partial");
    expect(cacheRate.textContent).toContain("缓存命中 64%");
    expect(partial.textContent).toContain("部分统计");
    expect(cacheRate.className).not.toBe(partial.className);
    expect(screen.getByTestId("run-usage-trial-quota").textContent).toContain(
      "体验剩余 ¥1.23",
    );

    fireEvent.click(screen.getByTestId("run-usage-trigger"));
    await screen.findByText("模型用量");
    expect(rowValue("体验额度剩余")).toBe("¥1.23 / ¥5.00 (25%)");
  });

  it("shows managed trial quota even before any model call has started", () => {
    render(
      <RunUsageStatus
        summary={null}
        trialQuota={{
          availableMicro: 0,
          grantedMicro: 2_000_000,
          status: "exhausted",
        }}
      />,
    );

    expect(screen.queryByTestId("run-usage-trigger")).toBeNull();
    expect(screen.getByTestId("run-usage-trial-quota").textContent).toContain(
      "体验剩余 ¥0.00",
    );
  });
});
