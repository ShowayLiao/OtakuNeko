import { describe, expect, it } from "vitest";
import { SCENARIOS } from "../src/fixtures/scenarios";
import { parseTextSegments } from "../src/render/markdown";
import {
  materializeStream,
  validateStreamScript,
  type StreamScript,
} from "../src/stream/events";
import { initialChatState, labChatReducer } from "../src/state/reducer";

const replay = (script: StreamScript) => {
  let state = initialChatState();
  for (const message of materializeStream(script)) {
    state = labChatReducer(state, { type: "chat/replay", message });
  }
  return state;
};

describe("stream scripts · 本地可复现事件流", () => {
  it("三个场景脚本都通过结构校验且事件数一致", () => {
    for (const scenario of SCENARIOS) {
      const result = validateStreamScript(scenario.script);
      expect(result.ok, result.errors.join("；")).toBe(true);
      expect(result.messages.length).toBe(scenario.script.entries.length);
      expect(result.messages.every((message) => message.eventId.length > 0)).toBe(true);
    }
  });

  it("重复 eventId 被脚本校验拒绝", () => {
    const script: StreamScript = {
      id: "dup",
      answerId: "dup",
      tickMs: 1,
      entries: [
        { eventId: "same", kind: "text", text: "一" },
        { eventId: "same", kind: "text", text: "二" },
      ],
    };
    const result = validateStreamScript(script);
    expect(result.ok).toBe(false);
    expect(result.errors.join("；")).toMatch(/eventId 重复/);
  });

  it("block-ready 必须先有 block 事件", () => {
    const result = validateStreamScript({
      id: "bad",
      answerId: "bad",
      tickMs: 1,
      entries: [{ eventId: "ready", kind: "block-ready", blockId: "nope" }],
    });
    expect(result.ok).toBe(false);
    expect(result.errors.join("；")).toMatch(/尚未出现/);
  });

  it("未知事件类型被校验拒绝（不会静默执行）", () => {
    const result = validateStreamScript({
      id: "unknown",
      answerId: "unknown",
      tickMs: 1,
      entries: [{ eventId: "e1", kind: "model_patch", payload: {} } as never],
    });
    expect(result.ok).toBe(false);
    expect(result.errors.join("；")).toMatch(/未知事件类型/);
  });

  it("ignored 事件只进审计日志，不产生消息", () => {
    const state = replay({
      id: "ignored",
      answerId: "ignored-answer",
      tickMs: 1,
      entries: [{ eventId: "i1", kind: "ignored", label: "未知事件（已忽略）" }],
    });
    expect(state.messages).toHaveLength(0);
    expect(state.appliedEventIds).toContain(JSON.stringify(["ignored", "i1"]));
  });

  it("比较场景重放后得到一条消息：正文 + 两个已完成的组件块", () => {
    const state = replay(SCENARIOS[0].script);
    expect(state.messages).toHaveLength(1);
    const message = state.messages[0];
    expect(message.role).toBe("assistant");
    if (message.role !== "assistant") return;
    const textSegments = message.segments.filter((segment) => segment.kind === "text");
    const blocks = message.segments.filter((segment) => segment.kind === "block");
    expect(textSegments).toHaveLength(3);
    expect(blocks).toHaveLength(2);
    expect(blocks.map((segment) => segment.kind === "block" && segment.block.status)).toEqual([
      "ready",
      "ready",
    ]);
  });

  it("鲁棒性场景：坏块降级、正常块保留、正文完整", () => {
    const state = replay(SCENARIOS[2].script);
    const message = state.messages[0];
    expect(message.role).toBe("assistant");
    if (message.role !== "assistant") return;
    const blocks = message.segments.filter((segment) => segment.kind === "block");
    expect(blocks).toHaveLength(6);
    const statuses = blocks.map((segment) => (segment.kind === "block" ? segment.block.status : "?"));
    expect(statuses).toEqual(["error", "error", "error", "error", "error", "ready"]);
    const texts = message.segments.filter((segment) => segment.kind === "text");
    expect(texts).toHaveLength(5);
  });
});

describe("markdown · 代码块只当文本", () => {
  it("fenced code block 被拆成 code segment，普通文本保留", () => {
    const segments = parseTextSegments("前文\n\n```json\n{\"type\":\"Button\"}\n```\n\n后文");
    expect(segments.map((segment) => segment.kind)).toEqual(["text", "code", "text"]);
    const code = segments[1];
    expect(code.kind).toBe("code");
    if (code.kind === "code") {
      expect(code.language).toBe("json");
      expect(code.content).toContain('"type":"Button"');
    }
  });

  it("没有代码块时退化为纯文本", () => {
    const segments = parseTextSegments("只有正文");
    expect(segments).toHaveLength(1);
    expect(segments[0].kind).toBe("text");
  });
});
