/**
 * Permanent regressions for the V1.1 audit fixes.
 *
 * The independent probe in docs/frontend-qa/deepseek/audit-v1 stays untouched;
 * these cases keep the same guarantees inside the lab's own suite:
 * - cross-answer event identity and the explicit 400-pair ledger window;
 * - snapshot ids allocated from restored commits (no module clock);
 * - one draft merging independent blocks while same-source restage replaces;
 * - date selections re-validated against declared min/max on restore;
 * - partially replayed sessions keep stored selections until their block is
 *   authoritative;
 * - unknown/inherited component names degrade instead of throwing;
 * - session payloads are scoped to the mock scenario.
 */

import { beforeEach, describe, expect, it } from "vitest";
import { getScenario } from "../src/fixtures/scenarios";
import { validateBlockSpec } from "../src/spec/validate";
import {
  findBlock,
  initialChatState,
  labChatReducer,
  type LabChatAction,
  type LabChatState,
} from "../src/state/reducer";
import {
  extractSelections,
  readSession,
  writeSession,
} from "../src/storage/persistence";
import {
  materializeStream,
  type StreamMessage,
} from "../src/stream/events";

const scenario = getScenario("comparison");
const events = materializeStream(scenario.script);
const answerId = scenario.script.answerId;
const messageId = `a-${answerId}`;
const BLOCK = "compare-works";
const SECOND_BLOCK = "compare-works-2";

const replay = (state: LabChatState, messages: StreamMessage[]): LabChatState =>
  messages.reduce<LabChatState>(
    (current, message) => labChatReducer(current, { type: "chat/replay", message }),
    state,
  );

const dispatch = (state: LabChatState, action: LabChatAction): LabChatState =>
  labChatReducer(state, action);

const readyState = (): LabChatState => replay(initialChatState(), events.slice(0, 3));

const secondBlockEvents = (): StreamMessage[] => {
  const blockEvent = events[1] as Extract<StreamMessage, { kind: "block" }>;
  return [
    {
      eventId: "cmp-block-1b",
      turnId: answerId,
      kind: "block",
      blockId: SECOND_BLOCK,
      payload: blockEvent.payload,
    },
    {
      eventId: "cmp-ready-1b",
      turnId: answerId,
      kind: "block-ready",
      blockId: SECOND_BLOCK,
    },
  ];
};

const engage = (
  state: LabChatState,
  blockId: string,
  controlId: string,
  values: string[],
): LabChatState =>
  dispatch(state, { type: "block/engage", messageId, blockId, controlId, values });

const stage = (state: LabChatState, blockId: string, sources: string[]): LabChatState =>
  dispatch(state, {
    type: "draft/stage",
    request: { messageId, blockId, action: "addSelectionToComposer", sources },
  });

const textOf = (state: LabChatState): string[] =>
  state.messages
    .filter((message) => message.role === "assistant")
    .map((message) =>
      message.segments
        .filter((segment) => segment.kind === "text")
        .map((segment) => (segment.kind === "text" ? segment.text : ""))
        .join(""),
    );

describe("V1.1 · event identity and ledger", () => {
  it("same eventId in different answers renders once per answer", () => {
    const state = replay(initialChatState(), [
      { eventId: "1", turnId: "a", kind: "text", text: "甲" },
      { eventId: "1", turnId: "b", kind: "text", text: "乙" },
      { eventId: "1", turnId: "a", kind: "text", text: "重复甲" },
    ]);
    expect(state.messages).toHaveLength(2);
    expect(textOf(state)).toEqual(["甲", "乙"]);
    expect(state.appliedEventIds).toEqual([
      JSON.stringify(["msg", "a", "1"]),
      JSON.stringify(["msg", "b", "1"]),
    ]);
  });

  it("a duplicate within the same answer stays a no-op", () => {
    const first = replay(readyState(), [{ eventId: "x", turnId: answerId, kind: "text", text: "增量" }]);
    const duplicate = replay(first, [{ eventId: "x", turnId: answerId, kind: "text", text: "增量" }]);
    expect(duplicate).toBe(first);
  });
});

describe("V1.1 · snapshot ids are derived from restored commits", () => {
  it("a fresh module clock does not reuse ids after a reload", () => {
    let state = engage(readyState(), BLOCK, "works", ["ghost-1995", "cowboy-bebop"]);
    state = stage(state, BLOCK, ["works", "watch-date"]);
    state = dispatch(state, { type: "draft/commit" });
    const firstSnapshot = Object.values(state.committed)[0];
    expect(firstSnapshot).toBeTruthy();

    // Simulate a reload: new in-memory chat, the committed map is restored.
    const reloaded = { ...initialChatState(), committed: state.committed };
    let next = replay(reloaded, events);
    next = engage(next, BLOCK, "works", ["eva-tv"]);
    next = stage(next, BLOCK, ["works", "watch-date"]);
    next = dispatch(next, { type: "draft/commit" });

    const snapshots = Object.values(next.committed);
    expect(snapshots).toHaveLength(2);
    expect(new Set(snapshots.map((snapshot) => snapshot.id)).size).toBe(2);
    expect(next.committed[firstSnapshot.id]?.items).toHaveLength(3);
  });
});

describe("V1.1 · cross-block draft merge", () => {
  const bothBlocks = (): LabChatState => {
    let state = replay(initialChatState(), events.slice(0, 3));
    state = replay(state, secondBlockEvents());
    state = engage(state, BLOCK, "works", ["ghost-1995"]);
    state = engage(state, BLOCK, "watch-date", ["2026-12-21"]);
    state = engage(state, SECOND_BLOCK, "works", ["eva-tv"]);
    state = engage(state, SECOND_BLOCK, "watch-date", ["2026-12-24"]);
    return state;
  };

  it("independent blocks contribute their items to the same draft", () => {
    let state = stage(bothBlocks(), BLOCK, ["works", "watch-date"]);
    state = stage(state, SECOND_BLOCK, ["works", "watch-date"]);
    const draft = state.pendingDraft;
    expect(draft?.items.map((item) => item.value)).toEqual([
      "ghost-1995",
      "2026-12-21",
      "eva-tv",
      "2026-12-24",
    ]);
    expect(draft?.contributions).toHaveLength(2);
  });

  it("re-staging one block replaces only that block and keeps the note", () => {
    let state = stage(bothBlocks(), BLOCK, ["works", "watch-date"]);
    state = dispatch(state, { type: "draft/setNote", note: "保留我" });
    state = stage(state, SECOND_BLOCK, ["works", "watch-date"]);
    state = stage(state, BLOCK, ["works"]);
    const draft = state.pendingDraft;
    expect(draft?.note).toBe("保留我");
    expect(draft?.items.map((item) => item.value)).toEqual([
      "eva-tv",
      "2026-12-24",
      "ghost-1995",
    ]);
  });
});

describe("V1.1 · stale date values are rejected on restore", () => {
  it("restore of a date outside the declared min/max falls back to the default", () => {
    const restored = initialChatState({
      [messageId]: { [BLOCK]: { "watch-date": ["2032-07-01"] } },
    });
    const state = replay(restored, events);
    expect(findBlock(state, messageId, BLOCK)?.values["watch-date"]).toEqual([
      "2026-12-20",
    ]);
    const staged = stage(state, BLOCK, ["works", "watch-date"]);
    expect(staged.pendingDraft?.items.some((item) => item.value === "2032-07-01")).toBe(false);
  });

  it("a restored date inside the declared range is kept", () => {
    const restored = initialChatState({
      [messageId]: { [BLOCK]: { "watch-date": ["2026-12-21"] } },
    });
    const state = replay(restored, events);
    expect(findBlock(state, messageId, BLOCK)?.values["watch-date"]).toEqual([
      "2026-12-21",
    ]);
  });
});

describe("V1.1 · persistence keeps partially replayed selections", () => {
  beforeEach(() => {
    window.sessionStorage.clear();
  });

  it("blocks not replayed yet keep their stored selection on the next save", () => {
    const restored = {
      [messageId]: { [BLOCK]: { works: ["ghost-1995"], "watch-date": ["2026-12-21"] } },
    };
    const partial = replay(initialChatState(restored), events.slice(0, 1));
    const selections = extractSelections(partial, restored);
    expect(selections[messageId]?.[BLOCK]?.works).toEqual(["ghost-1995"]);
    expect(selections[messageId]?.[BLOCK]?.["watch-date"]).toEqual(["2026-12-21"]);
  });

  it("a ready block is authoritative, so an explicit clear removes the old value", () => {
    const restored = {
      [messageId]: { [BLOCK]: { works: ["ghost-1995"], "watch-date": ["2026-12-21"] } },
    };
    let state = replay(initialChatState(restored), events.slice(0, 3));
    state = engage(state, BLOCK, "works", []);
    const selections = extractSelections(state, restored);
    expect(selections[messageId]?.[BLOCK]?.works).toBeUndefined();
  });

  it("session payloads are partitioned by (session, scenario)", () => {
    const state = replay(initialChatState(), events.slice(0, 3));
    writeSession("mock-a", state, "light", "comparison");
    expect(readSession("mock-a", "comparison")).not.toBeNull();
    expect(readSession("mock-a", "experiment")).toBeNull();
    // A second scenario is stored under its own key and does not overwrite the
    // first one.
    writeSession("mock-a", state, "light", "experiment");
    expect(readSession("mock-a", "comparison")).not.toBeNull();
    expect(readSession("mock-a", "experiment")).not.toBeNull();
  });

  it("legacy payloads without scenarioId are rejected instead of guessed", () => {
    // Same key a pre-partition build could have produced, with no scenario
    // field: it must not leak into the default fixture.
    const legacyKey = "nkn:lab-genui:v1:session:mock-a";
    window.sessionStorage.setItem(
      legacyKey,
      JSON.stringify({
        version: 1,
        sessionId: "mock-a",
        theme: "light",
        selections: {},
        committed: {},
      }),
    );
    expect(readSession("mock-a", "comparison")).toBeNull();
    const scopedKey = "nkn:lab-genui:v1:session:mock-a::comparison";
    window.sessionStorage.setItem(
      scopedKey,
      JSON.stringify({
        version: 1,
        sessionId: "mock-a",
        theme: "light",
        selections: {},
        committed: {},
      }),
    );
    expect(readSession("mock-a", "comparison")).toBeNull();
  });
});

describe("V1.1 · registry lookup ignores inherited names", () => {
  it("toString is an unknown component, not a thrown TypeError", () => {
    const result = validateBlockSpec({ specVersion: 1, root: { type: "toString" } });
    expect(result.ok).toBe(false);
    if (result.ok) return;
    expect(result.errors.some((error) => /未知组件类型/.test(error.message))).toBe(true);
  });

  it("a normal block is still accepted after the own-key check", () => {
    const result = validateBlockSpec({ specVersion: 1, root: { type: "Text", text: "仍然正常" } });
    expect(result.ok).toBe(true);
  });
});
