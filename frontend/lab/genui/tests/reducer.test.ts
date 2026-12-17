import { describe, expect, it } from "vitest";
import { getScenario } from "../src/fixtures/scenarios";
import {
  initialChatState,
  labChatReducer,
  findBlock,
  type LabChatAction,
  type LabChatState,
} from "../src/state/reducer";
import type { StreamMessage } from "../src/stream/events";
import { materializeStream } from "../src/stream/events";

const scenario = getScenario("comparison");
const events = materializeStream(scenario.script);
const answerId = scenario.script.answerId;
const messageId = `a-${answerId}`;
const BLOCK = "compare-works";

const apply = (state: LabChatState, messages: StreamMessage[]): LabChatState =>
  messages.reduce<LabChatState>(
    (current, message) => labChatReducer(current, { type: "chat/replay", message }),
    state,
  );

const dispatch = (state: LabChatState, action: LabChatAction): LabChatState =>
  labChatReducer(state, action);

/** Replay up to and including the first block-ready event. */
const readyState = (): LabChatState => {
  const upToReady = events.slice(0, 3);
  return apply(initialChatState(), upToReady);
};

const selectTwoWorks = (state: LabChatState): LabChatState =>
  dispatch(state, {
    type: "block/engage",
    messageId,
    blockId: BLOCK,
    controlId: "works",
    values: ["ghost-1995", "cowboy-bebop"],
  });

const stageDraft = (state: LabChatState, sources = ["works", "watch-date"]): LabChatState =>
  dispatch(state, {
    type: "draft/stage",
    request: { messageId, blockId: BLOCK, action: "addSelectionToComposer", sources },
  });

describe("reducer · 流式事件与去重", () => {
  it("重复 eventId 不会重复追加文本、不重置选择", () => {
    let state = apply(initialChatState(), events.slice(0, 2));
    state = selectTwoWorks(readyStateAfter(events));
    const before = apply(state, events.slice(2));
    const textBefore = textOf(before);
    const afterDuplicate = apply(before, [events[0], events[1], events[2]]);
    expect(textOf(afterDuplicate)).toBe(textBefore);
    expect(findBlock(afterDuplicate, messageId, BLOCK)?.values.works).toEqual([
      "ghost-1995",
      "cowboy-bebop",
    ]);
  });

  it("块完成前 status=pending，完成后 ready", () => {
    let state = apply(initialChatState(), events.slice(0, 2));
    const pending = findBlock(state, messageId, BLOCK);
    expect(pending?.status).toBe("pending");
    state = apply(state, [events[2]]);
    expect(findBlock(state, messageId, BLOCK)?.status).toBe("ready");
  });

  it("未知 block-ready 不产生消息（幂等）", () => {
    const state = apply(initialChatState(), [
      { eventId: "ready-x", turnId: "t", kind: "block-ready", blockId: "missing" },
    ]);
    expect(state.messages).toHaveLength(0);
    // Ledger keys are JSON-encoded (kind, answer/turn, event) tuples, so the
    // same eventId in another answer is a different identity.
    expect(state.appliedEventIds).toContain(JSON.stringify(["msg", "t", "ready-x"]));
  });

  it("后续正文追加到同一条回答，不重置已有选择", () => {
    const selected = selectTwoWorks(readyState());
    const full = apply(selected, events.slice(3));
    const message = full.messages[0];
    expect(message.role).toBe("assistant");
    if (message.role !== "assistant") return;
    expect(message.segments.filter((segment) => segment.kind === "text")).toHaveLength(3);
    expect(findBlock(full, messageId, BLOCK)?.values.works).toEqual(["ghost-1995", "cowboy-bebop"]);
  });
});

describe("reducer · 选择与草稿", () => {
  it("非法选项值被拒绝（状态引用不变）", () => {
    const state = readyState();
    const next = dispatch(state, {
      type: "block/engage",
      messageId,
      blockId: BLOCK,
      controlId: "works",
      values: ["not-declared"],
    });
    expect(next).toBe(state);
  });

  it("预置动作把已声明选择汇入草稿（含日期）", () => {
    const state = stageDraft(selectTwoWorks(readyState()));
    const draft = state.pendingDraft;
    expect(draft).not.toBeNull();
    expect(draft?.items.map((item) => item.label)).toEqual([
      "候选作品：攻壳机动队（1995）",
      "候选作品：星际牛仔",
      "观看日期：2026-12-20",
    ]);
    expect(draft?.items.map((item) => item.kind)).toEqual(["choice", "choice", "date"]);
  });

  it("没有选择时不产生草稿（只引用了没有任何值的来源）", () => {
    const state = readyState();
    const next = stageDraft(state, ["works"]);
    expect(next.pendingDraft).toBeNull();
    expect(next).toBe(state);
  });

  it("草稿移除单项；越界移除无副作用", () => {
    const staged = stageDraft(selectTwoWorks(readyState()));
    const removed = dispatch(staged, { type: "draft/removeItem", index: 2 });
    expect(removed.pendingDraft?.items).toHaveLength(2);
    expect(removed.pendingDraft?.items.map((item) => item.label)).not.toContain(
      "观看日期：2026-12-20",
    );
    expect(dispatch(removed, { type: "draft/removeItem", index: 9 })).toBe(removed);
  });

  it("备注只存在内存草稿中，确认后才产生一条消息和不可变快照", () => {
    let state = stageDraft(selectTwoWorks(readyState()));
    state = dispatch(state, { type: "draft/setNote", note: "优先看剧场版" });
    expect(state.pendingDraft?.note).toBe("优先看剧场版");
    expect(state.messages).toHaveLength(1);

    state = dispatch(state, { type: "draft/commit" });
    expect(state.pendingDraft).toBeNull();
    const snapshots = Object.values(state.committed);
    expect(snapshots).toHaveLength(1);
    expect(snapshots[0].note).toBe("优先看剧场版");
    const userMessages = state.messages.filter((message) => message.role === "user");
    expect(userMessages).toHaveLength(1);
    expect(userMessages[0].chips).toHaveLength(3);

    // 已提交快照不可变：再次改选、再次提交都不影响旧快照
    let next = selectTwoWorks(state);
    next = dispatch(next, {
      type: "block/engage",
      messageId,
      blockId: BLOCK,
      controlId: "works",
      values: ["eva-tv"],
    });
    next = stageDraft(next);
    next = dispatch(next, { type: "draft/setNote", note: "换一部" });
    next = dispatch(next, { type: "draft/commit" });
    expect(Object.values(next.committed)).toHaveLength(2);
    expect(next.committed[snapshots[0].id].note).toBe("优先看剧场版");
    expect(next.committed[snapshots[0].id].items).toHaveLength(3);
  });

  it("草稿项被移除到空时，确认发送不产生消息", () => {
    let state = stageDraft(selectTwoWorks(readyState()));
    state = dispatch(state, { type: "draft/removeItem", index: 2 });
    state = dispatch(state, { type: "draft/removeItem", index: 1 });
    state = dispatch(state, { type: "draft/removeItem", index: 0 });
    expect(state.pendingDraft?.items).toHaveLength(0);
    const committed = dispatch(state, { type: "draft/commit" });
    expect(Object.keys(committed.committed)).toHaveLength(0);
    expect(committed.messages).toHaveLength(1);
  });

  it("重新汇入同一来源时保留备注；换来源时替换未提交草稿", () => {
    let state = stageDraft(selectTwoWorks(readyState()));
    state = dispatch(state, { type: "draft/setNote", note: "保留我" });
    const reStaged = stageDraft(state);
    expect(reStaged.pendingDraft?.note).toBe("保留我");

    const otherSource = stageDraft(reStaged, ["works"]);
    expect(otherSource.pendingDraft?.sources).toEqual(["works"]);
    expect(otherSource.pendingDraft?.items).toHaveLength(2);
  });
});

describe("reducer · 恢复与重置", () => {
  it("已保存的声明选择会在重放后合并回块状态", () => {
    const restored = initialChatState({
      [messageId]: { [BLOCK]: { works: ["eva-tv"], mood: ["cyberpunk"] } },
    });
    const state = apply(restored, events);
    expect(findBlock(state, messageId, BLOCK)?.values.works).toEqual(["eva-tv"]);
    expect(findBlock(state, messageId, BLOCK)?.values.mood).toEqual(["cyberpunk"]);
    expect(findBlock(state, messageId, BLOCK)?.values["watch-date"]).toEqual(["2026-12-20"]);
  });

  it("重置清空消息、快照与事件账本", () => {
    let state = apply(initialChatState(), events);
    state = selectTwoWorks(state);
    state = stageDraft(state);
    state = dispatch(state, { type: "draft/commit" });
    const reset = dispatch(state, { type: "chat/reset" });
    expect(reset.messages).toHaveLength(0);
    expect(reset.committed).toEqual({});
    expect(reset.appliedEventIds).toHaveLength(0);
    expect(reset.pendingDraft).toBeNull();
    expect(reset.interactions.some((entry) => entry.kind === "reset")).toBe(true);
  });
});

function readyStateAfter(messages: StreamMessage[]): LabChatState {
  return apply(initialChatState(), messages.slice(0, 3));
}

function textOf(state: LabChatState): string {
  const message = state.messages[0];
  if (!message || message.role !== "assistant") return "";
  return message.segments
    .filter((segment) => segment.kind === "text")
    .map((segment) => (segment.kind === "text" ? segment.text : ""))
    .join("");
}
