import { describe, expect, it } from "vitest";
import { MOCK_SESSIONS, SCENARIOS, getScenario, getSession } from "../src/fixtures/scenarios";
import { initialChatState, labChatReducer } from "../src/state/reducer";
import { materializeStream, validateStreamScript } from "../src/stream/events";
import { validateBlockSpec } from "../src/spec/validate";

const replay = (scenarioId: "comparison" | "experiment" | "robustness") => {
  const scenario = getScenario(scenarioId);
  let state = initialChatState();
  for (const message of materializeStream(scenario.script)) {
    state = labChatReducer(state, { type: "chat/replay", message });
  }
  return state;
};

describe("fixtures · 两份可演示数据 + 一份鲁棒性数据", () => {
  it("场景与控制项齐全，且脚本结构合法", () => {
    expect(SCENARIOS.map((scenario) => scenario.id)).toEqual([
      "comparison",
      "experiment",
      "robustness",
    ]);
    for (const scenario of SCENARIOS) {
      const validation = validateStreamScript(scenario.script);
      expect(validation.ok, `${scenario.id}: ${validation.errors.join("；")}`).toBe(true);
    }
  });

  it("两个正式 fixture 使用不同数据与布局，但共享同一 registry", () => {
    const comparison = getScenario("comparison").script.entries.find(
      (entry) => entry.kind === "block" && entry.blockId === "compare-works",
    );
    const experiment = getScenario("experiment").script.entries.find(
      (entry) => entry.kind === "block" && entry.blockId === "exp-setup",
    );
    expect(comparison?.kind).toBe("block");
    expect(experiment?.kind).toBe("block");
    if (comparison?.kind !== "block" || experiment?.kind !== "block") return;

    const comparisonResult = validateBlockSpec(comparison.payload);
    const experimentResult = validateBlockSpec(experiment.payload);
    expect(comparisonResult.ok).toBe(true);
    expect(experimentResult.ok).toBe(true);
    if (!comparisonResult.ok || !experimentResult.ok) return;

    expect(comparisonResult.controls.map((control) => control.id)).toEqual([
      "works",
      "mood",
      "watch-date",
    ]);
    expect(experimentResult.controls.map((control) => control.id)).toEqual([
      "condition",
      "material",
      "run-date",
      "repeat",
    ]);
    // 不同布局：比较卡是两列 Grid；工况卡是 Row + 三列 Grid
    const serializedComparison = JSON.stringify(comparisonResult.root);
    const serializedExperiment = JSON.stringify(experimentResult.root);
    expect(serializedComparison).toContain('"Grid","columns":2');
    expect(serializedExperiment).toContain('"Row"');
    expect(serializedExperiment).toContain('"Grid","columns":3');
    expect(serializedComparison).not.toBe(serializedExperiment);
  });

  it("两个 fixture 都包含多选、日期与预置动作，动作来源可解析", () => {
    for (const scenarioId of ["comparison", "experiment"] as const) {
      const state = replay(scenarioId);
      const message = state.messages[0];
      if (!message || message.role !== "assistant") throw new Error("缺少模拟回答");
      const blocks = message.segments.filter((segment) => segment.kind === "block");
      expect(blocks.length).toBeGreaterThanOrEqual(2);
      const controlBlocks = blocks.filter(
        (segment) => segment.kind === "block" && segment.block.controls.length > 0,
      );
      expect(controlBlocks).toHaveLength(1);
      const block = controlBlocks[0];
      if (block.kind !== "block") return;
      expect(block.block.status).toBe("ready");
      const kinds = block.block.controls.map((control) => control.kind).sort();
      expect(kinds).toContain("choice");
      expect(kinds).toContain("date");
      const actionSources = JSON.stringify(block.block.payload);
      expect(actionSources).toContain("addSelectionToComposer");
    }
  });

  it("鲁棒性 fixture 覆盖五类坏块外加一个恢复块", () => {
    const state = replay("robustness");
    const message = state.messages[0];
    if (!message || message.role !== "assistant") throw new Error("缺少模拟回答");
    const statuses = message.segments
      .filter((segment) => segment.kind === "block")
      .map((segment) => (segment.kind === "block" ? segment.block.status : "?"));
    expect(statuses.filter((status) => status === "error")).toHaveLength(5);
    expect(statuses.filter((status) => status === "ready")).toHaveLength(1);
    const errors = message.segments
      .filter((segment) => segment.kind === "block" && segment.block.status === "error")
      .flatMap((segment) =>
        segment.kind === "block" ? segment.block.errors.map((error) => error.message) : [],
      )
      .join(" | ");
    expect(errors).toMatch(/未知组件类型/);
    expect(errors).toMatch(/禁止的属性「className」/);
    expect(errors).toMatch(/禁止的属性「dangerouslySetInnerHTML」/);
    expect(errors).toMatch(/取值不在允许范围内/);
    expect(errors).toMatch(/嵌套深度超过上限/);
    expect(errors).toMatch(/specVersion/);
  });

  it("两个 mock session 有独立标题与 id", () => {
    expect(MOCK_SESSIONS).toHaveLength(2);
    expect(new Set(MOCK_SESSIONS.map((session) => session.id)).size).toBe(2);
    expect(getSession("mock-b").title).toBe("模拟会话 B");
    expect(getSession("unknown").id).toBe("mock-a");
  });
});
