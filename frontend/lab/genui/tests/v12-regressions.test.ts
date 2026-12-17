/**
 * Permanent regressions for the V1.2 audit fixes.
 *
 * The independent probes in docs/frontend-qa/deepseek/audit-v11 stay untouched;
 * these cases keep the same guarantees inside the lab's own suite:
 * - scenario-scoped persistence: a scenario round trip never drops the other
 *   fixture's selections or committed snapshots;
 * - non-default scenario restore after a reload, and scenario/session
 *   interleaving without cross-contamination;
 * - explicit reset drops every scenario partition of that mock session;
 * - legacy payloads without `scenarioId` are rejected, not guessed;
 * - clearing a source and re-staging removes only that source's contribution
 *   (an empty draft cannot be committed);
 * - restored/engaged single-select controls keep at most one value;
 * - event identity is an unambiguous tuple, so delimiter-bearing ids do not
 *   collide and ignored events keep a separate namespace.
 */

import { screen } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import { getScenario } from "../src/fixtures/scenarios";
import {
  findBlock,
  initialChatState,
  labChatReducer,
  streamEventKey,
  type LabChatState,
} from "../src/state/reducer";
import { materializeStream, type StreamMessage } from "../src/stream/events";
import {
  clickButton,
  clickOption,
  optionChecked,
  renderLab,
  stepAll,
  stepEvents,
  storageKeys,
  storagePayload,
  streamProgress,
} from "./helpers";

const scenario = getScenario("comparison");
const events = materializeStream(scenario.script);
const answerId = scenario.script.answerId;
const messageId = `a-${answerId}`;
const BLOCK = "compare-works";

const replay = (state: LabChatState, messages: StreamMessage[]): LabChatState =>
  messages.reduce<LabChatState>(
    (current, message) => labChatReducer(current, { type: "chat/replay", message }),
    state,
  );

const engage = (
  state: LabChatState,
  blockId: string,
  controlId: string,
  values: string[],
): LabChatState =>
  labChatReducer(state, {
    type: "block/engage",
    messageId,
    blockId,
    controlId,
    values,
  });

const stage = (state: LabChatState, blockId: string, sources: string[]): LabChatState =>
  labChatReducer(state, {
    type: "draft/stage",
    request: { messageId, blockId, action: "addSelectionToComposer", sources },
  });

const seedComparisonCommit = () => {
  stepAll();
  clickOption(/攻壳机动队（1995）/);
  clickButton("把作品与日期汇入草稿");
  clickButton("发送（本地模拟）");
};

beforeEach(() => {
  window.sessionStorage.clear();
});

describe("V1.2 · scenario-scoped persistence", () => {
  it("a scenario round trip keeps the comparison snapshot", () => {
    renderLab();
    seedComparisonCommit();
    expect(screen.getByText("已提交快照（1）")).toBeTruthy();

    clickButton("实验工况");
    stepAll();
    expect(screen.getByText("已提交快照（0）")).toBeTruthy();
    expect(storagePayload("mock-a", "comparison")).not.toBeNull();

    clickButton("作品比较");
    stepAll();
    expect(screen.getByText("已提交快照（1）")).toBeTruthy();
    expect(optionChecked(/攻壳机动队（1995）/)).toBe(true);
  });

  it("a non-default scenario selection survives unmount and reload", () => {
    const view = renderLab();
    clickButton("实验工况");
    stepAll();
    clickOption(/高温低湿/);
    expect(optionChecked(/高温低湿/)).toBe(true);
    view.unmount();

    renderLab();
    // A fresh mount starts on the comparison fixture; switching to the
    // experiment fixture must restore its own partition.
    clickButton("实验工况");
    stepAll();
    expect(optionChecked(/高温低湿/)).toBe(true);
  });

  it("scenario and session switches do not contaminate each other", () => {
    renderLab();
    seedComparisonCommit();

    clickButton("实验工况");
    stepAll();
    clickOption(/高温低湿/);

    clickButton("模拟会话 B");
    stepAll();
    expect(optionChecked(/高温低湿/)).toBe(false);
    expect(screen.getByText("已提交快照（0）")).toBeTruthy();

    clickButton("模拟会话 A");
    stepAll();
    expect(optionChecked(/高温低湿/)).toBe(true);
    expect(screen.getByText("已提交快照（0）")).toBeTruthy();

    clickButton("作品比较");
    stepAll();
    expect(optionChecked(/攻壳机动队（1995）/)).toBe(true);
    expect(screen.getByText("已提交快照（1）")).toBeTruthy();
  });

  it("switching away during a partial replay keeps the saved partition", () => {
    renderLab();
    seedComparisonCommit();
    clickButton("实验工况");
    stepEvents(2);
    clickButton("作品比较");
    stepAll();
    expect(optionChecked(/攻壳机动队（1995）/)).toBe(true);
    expect(screen.getByText("已提交快照（1）")).toBeTruthy();
  });

  it("reset drops every scenario partition of the current session only", () => {
    renderLab();
    seedComparisonCommit();
    clickButton("实验工况");
    stepAll();
    clickOption(/高温低湿/);
    expect(storagePayload("mock-a", "comparison")).not.toBeNull();
    expect(storagePayload("mock-a", "experiment")).not.toBeNull();

    clickButton("重置本次会话");
    expect(storageKeys().filter((key) => key.includes("session:mock-a::"))).toHaveLength(0);
    expect(streamProgress().done).toBe(0);

    clickButton("作品比较");
    stepAll();
    expect(optionChecked(/攻壳机动队（1995）/)).toBe(false);
    expect(screen.getByText("已提交快照（0）")).toBeTruthy();
  });

  it("legacy payloads without scenarioId are ignored on mount", () => {
    window.sessionStorage.setItem(
      "nkn:lab-genui:v1:session:mock-a",
      JSON.stringify({
        version: 1,
        sessionId: "mock-a",
        theme: "light",
        selections: {},
        committed: {},
      }),
    );
    renderLab();
    stepAll();
    expect(screen.getByText("已提交快照（0）")).toBeTruthy();
    expect(optionChecked(/攻壳机动队（1995）/)).toBe(false);
  });
});

describe("V1.2 · clearing a source then re-staging", () => {
  const singleSourcePayload = {
    specVersion: 1,
    root: {
      type: "Stack",
      children: [
        {
          type: "ChoiceGroup",
          id: "work",
          multiple: true,
          options: [
            { value: "x", label: "X" },
            { value: "y", label: "Y" },
          ],
        },
        {
          type: "Button",
          label: "加入",
          action: "addSelectionToComposer",
          sources: ["work"],
        },
      ],
    },
  };

  const readySingleSource = (): LabChatState => {
    const state = replay(initialChatState(), [
      {
        kind: "block",
        eventId: "e1",
        turnId: "q",
        blockId: "b",
        payload: singleSourcePayload,
      } as StreamMessage,
      { kind: "block-ready", eventId: "e2", turnId: "q", blockId: "b" } as StreamMessage,
    ]);
    return state;
  };

  it("an emptied source cannot resurrect its previous value on confirm", () => {
    let state = readySingleSource();
    state = labChatReducer(state, {
      type: "block/engage",
      messageId: "a-q",
      blockId: "b",
      controlId: "work",
      values: ["x"],
    });
    const stageRequest = {
      type: "draft/stage" as const,
      request: {
        messageId: "a-q",
        blockId: "b",
        action: "addSelectionToComposer" as const,
        sources: ["work"],
      },
    };
    state = labChatReducer(state, stageRequest);
    expect(state.pendingDraft?.items.map((item) => item.value)).toEqual(["x"]);

    state = labChatReducer(state, {
      type: "block/engage",
      messageId: "a-q",
      blockId: "b",
      controlId: "work",
      values: [],
    });
    state = labChatReducer(state, stageRequest);
    state = labChatReducer(state, { type: "draft/commit" });
    expect(Object.keys(state.committed)).toHaveLength(0);
  });

  it("clearing one merged source keeps the other block's items", () => {
    let state = replay(initialChatState(), events);
    state = replay(state, [
      {
        eventId: "cmp-block-1b",
        turnId: answerId,
        kind: "block",
        blockId: "compare-works-2",
        payload: (events[1] as Extract<StreamMessage, { kind: "block" }>).payload,
      },
      {
        eventId: "cmp-ready-1b",
        turnId: answerId,
        kind: "block-ready",
        blockId: "compare-works-2",
      },
    ]);
    state = engage(state, BLOCK, "works", ["ghost-1995"]);
    state = engage(state, "compare-works-2", "works", ["eva-tv"]);
    state = stage(state, BLOCK, ["works"]);
    state = stage(state, "compare-works-2", ["works"]);
    expect(state.pendingDraft?.items.map((item) => item.value)).toEqual([
      "ghost-1995",
      "eva-tv",
    ]);

    state = engage(state, BLOCK, "works", []);
    state = stage(state, BLOCK, ["works"]);
    expect(state.pendingDraft?.items.map((item) => item.value)).toEqual(["eva-tv"]);
    expect(state.pendingDraft?.contributions).toHaveLength(1);
  });

  it("an invalid source is refused and leaves the current draft intact", () => {
    let state = replay(initialChatState(), events);
    state = engage(state, BLOCK, "works", ["ghost-1995"]);
    state = stage(state, BLOCK, ["works"]);
    const before = state.pendingDraft;
    state = stage(state, BLOCK, ["not-a-control"]);
    expect(state.pendingDraft).toBe(before);
  });
});

describe("V1.2 · single-select restoration", () => {
  it("restored radio values fall back to the single/default value", () => {
    const restored = initialChatState({
      [messageId]: { [BLOCK]: { mood: ["cyberpunk", "space-opera"] } },
    });
    const state = replay(restored, events);
    const mood = findBlock(state, messageId, BLOCK)?.values.mood ?? [];
    expect(mood.length).toBeLessThanOrEqual(1);
    // And a manual multi-value engage is rejected by the same rule.
    const engaged = engage(state, BLOCK, "mood", ["cyberpunk", "space-opera"]);
    expect((findBlock(engaged, messageId, BLOCK)?.values.mood ?? []).length).toBeLessThanOrEqual(1);
  });

  it("a valid single restored radio value is kept", () => {
    const restored = initialChatState({
      [messageId]: { [BLOCK]: { mood: ["space-opera"] } },
    });
    const state = replay(restored, events);
    expect(findBlock(state, messageId, BLOCK)?.values.mood).toEqual(["space-opera"]);
  });
});

describe("V1.2 · unambiguous event identity", () => {
  it("delimiter-bearing answer/event pairs do not collide", () => {
    const first = { kind: "text", turnId: "r:1", eventId: "2", text: "甲" } as StreamMessage;
    const second = { kind: "text", turnId: "r", eventId: "1:2", text: "乙" } as StreamMessage;
    expect(streamEventKey(first)).not.toBe(streamEventKey(second));

    let state = replay(initialChatState(), [first, second]);
    expect(state.messages).toHaveLength(2);
    const before = state;
    state = replay(state, [first]);
    expect(state).toBe(before);
  });

  it("ignored events keep their own namespace", () => {
    const ignored = {
      kind: "ignored",
      eventId: "ignored",
      label: "未知事件",
    } as StreamMessage;
    const rendered = {
      kind: "text",
      turnId: "ignored",
      eventId: "x",
      text: "正文",
    } as StreamMessage;
    expect(streamEventKey(ignored)).not.toBe(streamEventKey(rendered));
  });
});

describe("V1.2 · committed snapshots stay scoped", () => {
  it("switching fixtures does not move the committed snapshot", () => {
    renderLab();
    seedComparisonCommit();
    clickButton("实验工况");
    stepAll();
    const experiment = storagePayload("mock-a", "experiment") as {
      committed: Record<string, unknown>;
    };
    expect(Object.keys(experiment.committed)).toHaveLength(0);
    const comparison = storagePayload("mock-a", "comparison") as {
      committed: Record<string, unknown>;
    };
    expect(Object.keys(comparison.committed)).toHaveLength(1);
  });
});


