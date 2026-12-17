// Independent acceptance probes, intentionally outside the normal test suite.
// Run via run.mjs, which stages this file in frontend/.tmp/<run>/.
import { it, expect, vi } from "vitest";
import {
  renderLab,
  stepAll,
  clickButton,
  clickOption,
  optionChecked,
  stepEvents,
  storagePayload,
} from "../../lab/genui/tests/helpers";
import { validateBlockSpec } from "../../lab/genui/src/spec/validate";
import {
  labChatReducer,
  initialChatState,
} from "../../lab/genui/src/state/reducer";
import { getScenario } from "../../lab/genui/src/fixtures/scenarios";
import { materializeStream } from "../../lab/genui/src/stream/events";
const seed = () => {
  const app = renderLab();
  stepAll();
  clickOption(/攻壳机动队（1995）/);
  clickButton("把作品与日期汇入草稿");
  clickButton("发送（本地模拟）");
  return app;
};
it("reset must stay cleared after reload", () => {
  const app = seed();
  clickButton("重置本次会话");
  app.unmount();
  renderLab();
  stepAll();
  expect(optionChecked(/攻壳机动队（1995）/)).toBe(false);
  expect(Object.keys(storagePayload("mock-a")?.committed ?? {})).toHaveLength(
    0,
  );
});
it("saved choice survives fast A B A B A", () => {
  seed();
  for (const name of ["B", "A", "B", "A"]) clickButton("模拟会话 " + name);
  stepAll();
  expect(optionChecked(/攻壳机动队（1995）/)).toBe(true);
});
it("reload while stream is still replaying", () => {
  seed().unmount();
  const second = renderLab();
  stepEvents(1);
  second.unmount();
  renderLab();
  stepAll();
  expect(optionChecked(/攻壳机动队（1995）/)).toBe(true);
});
it("unrecognized inherited component name degrades", () => {
  expect(
    validateBlockSpec({ specVersion: 1, root: { type: "toString" } }).ok,
  ).toBe(false);
});
it("same event id in different answers", () => {
  let s = initialChatState();
  for (const turnId of ["a", "b"])
    s = labChatReducer(s, {
      type: "chat/replay",
      message: { kind: "text", text: "Hi", turnId, eventId: "1" },
    });
  expect(s.messages.length).toBe(2);
});
it("separate blocks contribute to the same draft", () => {
  let s = initialChatState();
  const send = (a: any) => {
    s = labChatReducer(s, a);
  };
  for (const blockId of ["compare-works", "compare-again"]) {
    for (const msg of materializeStream(getScenario("comparison").script).slice(
      0,
      3,
    )) {
      send({
        type: "chat/replay",
        message: { ...msg, eventId: msg.eventId + blockId, blockId },
      });
    }
    send({
      type: "block/engage",
      messageId: "a-comparison-answer",
      blockId,
      controlId: "watch-date",
      values: [blockId === "compare-again" ? "2026-12-24" : "2026-12-21"],
    });
    send({
      type: "draft/stage",
      request: {
        messageId: "a-comparison-answer",
        blockId,
        sources: ["works", "watch-date"],
        action: "addSelectionToComposer",
      },
    });
  }
  expect(s.pendingDraft?.items.map((i) => i.value)).toEqual([
    "2026-12-21",
    "2026-12-24",
  ]);
});
it("snapshot IDs persist across a fresh module clock", async () => {
  async function run(committed: any, work: string) {
    vi.resetModules();
    const { labChatReducer: r, initialChatState } = await import(
      "../../lab/genui/src/state/reducer"
    );
    let s = { ...initialChatState(), committed };
    function send(a: any) {
      s = r(s, a);
    }
    for (const message of materializeStream(getScenario("comparison").script))
      send({ type: "chat/replay", message });
    const target = {
      messageId: "a-comparison-answer",
      blockId: "compare-works",
    };
    send({
      type: "block/engage",
      ...target,
      controlId: "works",
      values: [work],
    });
    send({
      type: "draft/stage",
      request: {
        ...target,
        action: "addSelectionToComposer",
        sources: ["works", "watch-date"],
      },
    });
    send({ type: "draft/commit" });
    return s.committed;
  }
  const first = await run({}, "ghost-1995");
  const next = await run(first, "eva-tv");
  expect(Object.keys(next)).toHaveLength(2);
});
it("restore skips date outside declared constraints", () => {
  const t = "a-comparison-answer",
    block = "compare-works";
  let state = initialChatState({
    [t]: { [block]: { "watch-date": ["2032-07-01"] } },
  });
  for (const message of materializeStream(getScenario("comparison").script))
    state = labChatReducer(state, { type: "chat/replay", message });
  state = labChatReducer(state, {
    type: "draft/stage",
    request: {
      messageId: t,
      blockId: block,
      sources: ["works", "watch-date"],
      action: "addSelectionToComposer",
    },
  });
  expect(
    state.pendingDraft?.items.some((item) => item.value === "2032-07-01") ??
      false,
  ).toBe(false);
});
