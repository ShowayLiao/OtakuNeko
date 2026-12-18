/**
 * GENUI-R3 MessageList 集成单测：v2 富内容与 v1 交互卡共存。
 *
 * 验收契约 §5.1（仅 spec_version===2 的历史消息解析 v2）、§5.1 流式半包、
 * §6.3（关闭/未协商时不得显示协议行原文）与失败 Run 只读。
 */
import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { GENUI_LINE_PREFIX } from "@/components/genui/schema";
import { clearGenuiAnswerSelections } from "@/components/genui/cardState";
import { clearRichParseCache } from "@/components/rich/parse";
import { RICH_LINE_PREFIX } from "@/components/rich/schema";
import type { Message } from "@/stores/useChatStore";

import MessageList from "./MessageList";

vi.mock("@/services/media/detailController", () => ({
  openMediaDetail: vi.fn(),
}));

const RICH_SPEC = {
  specVersion: 2,
  root: {
    type: "MediaCollection",
    title: "推荐",
    items: [
      {
        provider: "tmdb",
        provider_id: "603",
        media_type: "movie",
        title: "黑客帝国",
        source_name: "TMDB",
      },
    ],
  },
};
const RICH_BLOCK = `${RICH_LINE_PREFIX}${JSON.stringify(RICH_SPEC)}`;

const V1_SPEC = {
  specVersion: 1,
  root: {
    type: "Stack",
    children: [
      { type: "Text", text: "v1 卡片" },
      {
        type: "ChoiceGroup",
        id: "genre",
        label: "题材",
        multiple: false,
        options: [{ value: "mystery", label: "悬疑" }],
      },
    ],
  },
};
const V1_BLOCK = `${GENUI_LINE_PREFIX}${JSON.stringify(V1_SPEC)}`;

function assistantMessage(overrides: Partial<Message> = {}): Message {
  return {
    id: "assistant-1",
    role: "assistant",
    content: `先看推荐。\n${RICH_BLOCK}\n看完告诉我。`,
    createdAt: null,
    entryId: "entry-assistant",
    sourceVersion: "rev-assistant",
    ...overrides,
  } as Message;
}

function renderList(
  messages: Message[],
  extra: { activeRun?: unknown; genuiAvailable?: boolean } = {},
) {
  return render(
    <MessageList
      messages={messages}
      loading={false}
      onQuoteReference={() => {}}
      activeRun={extra.activeRun as never}
      genuiAvailable={extra.genuiAvailable}
    />,
  );
}

beforeEach(() => {
  clearRichParseCache();
  clearGenuiAnswerSelections("assistant-1");
});

describe("MessageList rich-content integration", () => {
  it("renders a v2 block only for answers flagged interactiveUi=2", () => {
    const flagged = renderList([assistantMessage({ interactiveUi: 2 })]);
    expect(screen.getAllByTestId("rich-block")).toHaveLength(1);
    expect(screen.queryAllByTestId("genui-block")).toHaveLength(0);
    expect(screen.getByText("先看推荐。")).toBeTruthy();
    expect(screen.getByText("看完告诉我。")).toBeTruthy();
    flagged.unmount();

    // 未标记 v2 的同内容消息：不渲染块，也绝不显示协议行原文。
    const unflagged = renderList([assistantMessage()]);
    expect(screen.queryAllByTestId("rich-block")).toHaveLength(0);
    expect(unflagged.container.textContent).not.toContain(RICH_LINE_PREFIX);
    expect(unflagged.container.textContent).toContain("（这张富内容卡片无法显示）");
  });

  it("keeps rendering v1 cards for interactiveUi=1（v1/v2 共存）", () => {
    renderList([
      assistantMessage({ id: "assistant-v1", interactiveUi: 1, content: `正文\n${V1_BLOCK}` }),
    ]);
    expect(screen.getAllByTestId("genui-block")).toHaveLength(1);
    expect(screen.queryAllByTestId("rich-block")).toHaveLength(0);
  });

  it("hides an unterminated streaming v2 line instead of showing JSON", () => {
    const { container } = renderList([
      assistantMessage({
        interactiveUi: 2,
        content: `先看推荐。\n${RICH_LINE_PREFIX}{"specVersion":2,"root":`,
      }),
    ]);
    expect(screen.queryAllByTestId("rich-block")).toHaveLength(0);
    expect(container.textContent).toContain("先看推荐。");
    expect(container.textContent).not.toContain(RICH_LINE_PREFIX);
    expect(container.textContent).not.toContain('{"specVersion"');
  });

  it("keeps v2 controls visible but read-only after a failed Run", () => {
    renderList(
      [
        assistantMessage({
          interactiveUi: 2,
          runId: "run-1",
          content: `正文\n${RICH_LINE_PREFIX}${JSON.stringify({
            specVersion: 2,
            root: {
              type: "Stack",
              children: [
                {
                  type: "ChoiceGroup",
                  id: "genre",
                  label: "题材",
                  multiple: false,
                  options: [{ value: "scifi", label: "科幻" }],
                },
                {
                  type: "Button",
                  label: "加入输入框",
                  action: "addSelectionToComposer",
                  sources: ["genre"],
                },
              ],
            },
          })}`,
        }),
      ],
      {
        activeRun: {
          runId: "run-1",
          lastSequence: 9,
          durable: true,
          phase: "failed",
          terminalStatus: "failed",
        },
      },
    );
    const options = screen.getAllByTestId("rich-choice-option");
    expect(options.length).toBeGreaterThan(0);
    for (const option of options) {
      expect((option as HTMLButtonElement).disabled).toBe(true);
    }
  });

  it("仅 v2 标记的消息走 RichParts，v1 消息仍按原逻辑显示 v1 卡", () => {
    renderList([
      assistantMessage({ id: "a1", interactiveUi: 2 }),
      assistantMessage({ id: "a2", interactiveUi: 1, content: `正文\n${V1_BLOCK}` }),
    ]);
    expect(screen.getAllByTestId("rich-block")).toHaveLength(1);
    expect(screen.getAllByTestId("genui-block")).toHaveLength(1);
  });

  it("降级历史 v2：当前模型不可用 GenUI 时只显示可读摘要且不泄漏协议/JSON", () => {
    const { container } = renderList(
      [assistantMessage({ interactiveUi: 2, content: `先看推荐。\n${RICH_BLOCK}\n看完告诉我。` })],
      { genuiAvailable: false },
    );
    expect(screen.queryAllByTestId("rich-block")).toHaveLength(0);
    const projections = screen.getAllByTestId("rich-text-projection");
    expect(projections).toHaveLength(1);
    expect(projections[0].textContent).toContain("媒体推荐");
    expect(projections[0].textContent).toContain("黑客帝国");
    expect(screen.getByText("先看推荐。")).toBeTruthy();
    expect(screen.getByText("看完告诉我。")).toBeTruthy();
    expect(container.textContent).not.toContain(":::otaku-ui");
    expect(container.textContent).not.toContain("specVersion");
  });
});

it.each([1, 2, undefined] as const)("未知协议行降级并保留相邻卡片，消息版本 %s", (interactiveUi) => {
  const content = [V1_BLOCK, ':::otaku-ui-v3 {"specVersion":3}', RICH_BLOCK].join("\n");
  const { container } = renderList([assistantMessage({ interactiveUi, content })]);
  expect(container.textContent).not.toContain(":::otaku-ui");
  expect(container.textContent).not.toContain("specVersion");
  expect(screen.queryAllByTestId("rich-block")).toHaveLength(interactiveUi === 2 ? 1 : 0);
  expect(screen.queryAllByTestId("genui-block")).toHaveLength(interactiveUi === 1 ? 1 : 0);
});
