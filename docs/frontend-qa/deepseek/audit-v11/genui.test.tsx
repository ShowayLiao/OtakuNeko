import { it, expect } from "vitest";
import { screen } from "@testing-library/react";
import {
  renderLab,
  stepAll,
  clickButton,
  clickOption,
  optionChecked,
} from "../../lab/genui/tests/helpers";
import {
  initialChatState,
  labChatReducer as reduce,
  findBlock,
} from "../../lab/genui/src/state/reducer";
import { materializeStream } from "../../lab/genui/src/stream/events";
import { getScenario } from "../../lab/genui/src/fixtures/scenarios";

it("comparison snapshot survives a scenario round trip", () => {
  renderLab();
  stepAll();
  clickOption(/攻壳机动队（1995）/);
  clickButton("把作品与日期汇入草稿");
  clickButton("发送（本地模拟）");
  expect(screen.getByText("已提交快照（1）")).toBeTruthy();
  clickButton("实验工况");
  stepAll();
  expect(screen.getByText("已提交快照（0）")).toBeTruthy();
  clickButton("作品比较");
  stepAll();
  expect(screen.queryByText("已提交快照（1）")).not.toBeNull();
});

it("experiment selection survives reload and return to its scenario", () => {
  const v = renderLab();
  clickButton("实验工况");
  stepAll();
  clickOption(/高温低湿/);
  expect(optionChecked(/高温低湿/)).toBe(true);
  v.unmount();
  renderLab();
  stepAll();
  clickButton("实验工况");
  stepAll();
  expect(optionChecked(/高温低湿/)).toBe(true);
});

it("restored radio does not accept two valid but mutually exclusive choices", () => {
  const t = "a-comparison-answer",
    b = "compare-works";
  let s = initialChatState({
    [t]: { [b]: { mood: ["cyberpunk", "space-opera"] } },
  });
  for (const message of materializeStream(getScenario("comparison").script))
    s = reduce(s, { type: "chat/replay", message });
  const block = findBlock(s, t, b);
  expect(block?.status).toBe("ready");
  expect(block?.values.mood?.length ?? 0).toBeLessThanOrEqual(1);
});

it("clearing a source then explicitly re-staging cannot submit its previous value", () => {
  let s = initialChatState();
  const target = { messageId: "a-q", blockId: "b" };
  const payload = {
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
  s = reduce(s, {
    type: "chat/replay",
    message: {
      kind: "block",
      eventId: "e1",
      turnId: "q",
      blockId: "b",
      payload,
    },
  });
  s = reduce(s, {
    type: "chat/replay",
    message: { kind: "block-ready", eventId: "e2", turnId: "q", blockId: "b" },
  });
  const stage = {
    type: "draft/stage" as const,
    request: {
      ...target,
      action: "addSelectionToComposer" as const,
      sources: ["work"],
    },
  };
  s = reduce(s, {
    type: "block/engage",
    ...target,
    controlId: "work",
    values: ["x"],
  });
  s = reduce(s, stage);
  expect(s.pendingDraft?.items[0].value).toBe("x");
  s = reduce(s, {
    type: "block/engage",
    ...target,
    controlId: "work",
    values: [],
  });
  s = reduce(s, stage);
  s = reduce(s, { type: "draft/commit" });
  expect(Object.keys(s.committed)).toHaveLength(0);
});

it("distinct valid answer and event pairs containing delimiters do not collide", () => {
  let s = initialChatState();
  for (const [turnId, eventId] of [
    ["r:1", "2"],
    ["r", "1:2"],
  ]) {
    const messages = materializeStream({
      id: "comparison",
      answerId: turnId,
      tickMs: 420,
      entries: [{ kind: "text", eventId, text: "text" }],
    });
    for (const message of messages)
      s = reduce(s, { type: "chat/replay", message });
  }
  expect(s.messages).toHaveLength(2);
});
