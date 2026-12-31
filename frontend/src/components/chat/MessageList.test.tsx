import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { ChatActivity } from "@/lib/activityTimeline";
import type {
  AgentReferenceDisplayItem,
  AgentReferenceItem,
  AgentSourceCitation,
} from "@/services/agent/client";
import type { Message } from "@/stores/useChatStore";
import MessageList from "./MessageList";

const openMediaDetailMock = vi.hoisted(() => vi.fn());
vi.mock("@/services/media/detailController", () => ({
  openMediaDetail: openMediaDetailMock,
}));

const MEDIA_DISPLAY: AgentReferenceDisplayItem[] = [
  {
    reference_id: "ref-media",
    type: "media",
    available: true,
    title: "千与千寻",
    subtitle: "2001 · 剧场版",
    cover_url: "/covers/spirited-away.jpg",
  },
];
const MEDIA_REFERENCES: AgentReferenceItem[] = [
  { id: "ref-media", type: "media", target: { kind: "local", media_id: "42" } },
];

function quoteReference(
  messageId: string,
  selectedText: string,
): AgentReferenceItem {
  return {
    id: "ref-quote",
    type: "quote",
    target: {
      message_id: messageId,
      revision_id: `rev-${messageId}`,
      selected_text: selectedText,
      range: { start: 0, end: selectedText.length },
    },
  };
}

function quoteDisplay(
  title: string,
): AgentReferenceDisplayItem[] {
  return [
    {
      reference_id: "ref-quote",
      type: "quote",
      available: true,
      title,
    },
  ];
}

/** 历史引用卡片（媒体/引用的 aria-label 会随显示标题变化，按类型定位更稳）。 */
function quoteChipButtons(scope: HTMLElement): HTMLButtonElement[] {
  return Array.from(
    scope.querySelectorAll<HTMLButtonElement>(
      '[data-testid="reference-chip-list"] li[data-reference-type="quote"] button[aria-controls]',
    ),
  );
}

function userMessage(overrides: Partial<Message> = {}): Message {
  return {
    id: "user-1",
    role: "user",
    content: "第一句。第二句！",
    createdAt: null,
    entryId: "entry-1",
    sourceVersion: "rev-1",
    ...overrides,
  };
}

function assistantMessage(overrides: Partial<Message> = {}): Message {
  return {
    id: "assistant-1",
    role: "assistant",
    content: "找到两个条目。",
    createdAt: null,
    entryId: "entry-assistant",
    sourceVersion: "rev-assistant",
    ...overrides,
  };
}

function sourceCitation(
  overrides: Partial<AgentSourceCitation> = {},
): AgentSourceCitation {
  return {
    schema_version: "web-source-reference-v1",
    source_id: "web-src-1",
    url: "https://example.com/guide",
    title: "官方指南",
    read: true,
    available: true,
    ...overrides,
  };
}

function selectText(container: HTMLElement, start: number, end: number) {
  const node = container.firstChild;
  if (!node) throw new Error("missing text node");
  const range = document.createRange();
  range.setStart(node, start);
  range.setEnd(node, end);
  const selection = window.getSelection();
  if (!selection) throw new Error("missing selection");
  selection.removeAllRanges();
  selection.addRange(range);
}

function toolActivity(
  overrides: Partial<ChatActivity> = {},
): ChatActivity {
  return {
    id: "invocation-1",
    kind: "tool",
    status: "running",
    label: "工具",
    summary: "搜索会话历史",
    family: "search",
    capabilityId: "session.conversation.search",
    actionId: "search",
    ...overrides,
  };
}

describe("MessageList", () => {
  it("renders assistant text and the activity timeline", () => {
    render(
      <MessageList
        loading
        messages={[
          {
            id: "assistant-1",
            role: "assistant",
            content: "Found two matching titles.",
            createdAt: new Date("2026-11-16T00:00:00Z"),
            activities: [toolActivity()],
          },
        ]}
      />,
    );

    expect(screen.getByText("Found two matching titles.")).toBeTruthy();
    expect(screen.getByText("搜索会话历史")).toBeTruthy();
    expect(screen.getByText("正在搜索会话历史")).toBeTruthy();
    expect(screen.getByRole("button", { name: "1 项活动" })).toBeTruthy();
  });

  it("renders assistant Markdown links and fenced code", () => {
    render(
      <MessageList
        loading={false}
        messages={[
          {
            id: "assistant-markdown",
            role: "assistant",
            content:
              "[docs](https://example.com)\n\n```ts\nconst answer = 42;\n```",
            createdAt: new Date("2026-11-16T00:00:00Z"),
          },
        ]}
      />,
    );

    const link = screen.getByRole("link", { name: "docs" });
    expect(link.getAttribute("href")).toBe("https://example.com");
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toBe("noopener noreferrer");
    expect(screen.getByText("const answer = 42;")).toBeTruthy();
  });

  it("shows an unknown tool outcome without inventing a result", () => {
    render(
      <MessageList
        loading={false}
        messages={[
          {
            id: "assistant-stopped-tool",
            role: "assistant",
            content: "",
            createdAt: new Date("2026-11-16T00:00:00Z"),
            activities: [toolActivity({ id: "invocation-stopped", status: "interrupted" })],
          },
        ]}
      />,
    );

    expect(
      screen.getByRole("button", { name: /1 项活动 · 部分结果未知/ }),
    ).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /1 项活动 · 部分结果未知/ }));

    expect(screen.getByText("结果未知")).toBeTruthy();
    expect(screen.queryByText(/已完成/)).toBeNull();
  });

  it("shows a running activity and the waiting-for-model state", () => {
    const { container, rerender } = render(
      <MessageList
        loading
        messages={[
          {
            id: "assistant-running-tool",
            role: "assistant",
            content: "",
            createdAt: new Date("2026-11-16T00:00:00Z"),
            activities: [toolActivity({ id: "invocation-running" })],
          },
        ]}
      />,
    );

    expect(screen.getByText("正在搜索会话历史")).toBeTruthy();
    expect(
      screen.getByTestId("assistant-header-wordmark").getAttribute("data-neko-wordmark-variant"),
    ).toBe("orbit");
    expect(container.querySelectorAll(".chat-working-dots")).toHaveLength(0);

    rerender(
      <MessageList
        loading
        messages={[
          {
            id: "assistant-running-tool",
            role: "assistant",
            content: "",
            createdAt: new Date("2026-11-16T00:00:00Z"),
            activities: [
              toolActivity({ id: "invocation-done", status: "success" }),
            ],
          },
        ]}
      />,
    );

    expect(screen.getByText("正在整理查询结果")).toBeTruthy();
    expect(screen.getAllByText("等待模型响应").length).toBeGreaterThan(0);
    expect(screen.queryByText("正在搜索会话历史")).toBeNull();
  });

  it("drops the working status as soon as body text arrives", () => {
    render(
      <MessageList
        loading
        messages={[
          {
            id: "assistant-streaming",
            role: "assistant",
            content: "第一段正文",
            createdAt: new Date("2026-11-16T00:00:00Z"),
            activities: [
              toolActivity({ id: "invocation-streamed", status: "success" }),
            ],
          },
        ]}
      />,
    );

    expect(screen.queryByText("正在整理查询结果")).toBeNull();
    expect(screen.queryByText("正在搜索会话历史")).toBeNull();
    expect(screen.getByText("正在撰写回复")).toBeTruthy();
    expect(screen.getByRole("button", { name: "1 项活动" })).toBeTruthy();
  });

  it("does not keep a working status after the run fails", () => {
    render(
      <MessageList
        loading={false}
        activeRun={{
          runId: "run-failed",
          lastSequence: 3,
          durable: true,
          phase: "failed",
          terminalStatus: "failed",
          errorCode: "provider_error",
        }}
        messages={[
          {
            id: "assistant-failed",
            runId: "run-failed",
            role: "assistant",
            content: "",
            createdAt: new Date("2026-11-16T00:00:00Z"),
            activities: [
              toolActivity({ id: "invocation-failed", status: "running" }),
            ],
          },
        ]}
      />,
    );

    expect(screen.queryByText("等待模型输出")).toBeNull();
    expect(screen.queryByText("工具执行中")).toBeNull();
    expect(
      screen.getByText("运行失败，未能生成最终答复。"),
    ).toBeTruthy();
    expect(screen.getByRole("button", { name: /1 项活动 · 执行未完成/ })).toBeTruthy();
  });

  it("restores a historical terminal timeline from the message", () => {
    render(
      <MessageList
        loading={false}
        messages={[
          {
            id: "assistant-history",
            runId: "run-history",
            role: "assistant",
            content: "历史回答",
            createdAt: null,
            activities: [
              toolActivity({ id: "invocation-history", status: "running" }),
            ],
            activityTerminalStatus: "cancelled",
          },
        ]}
      />,
    );

    expect(screen.getByText("历史回答")).toBeTruthy();
    expect(screen.getByRole("button", { name: /1 项活动 · 已取消/ })).toBeTruthy();
  });

  it("marks a budget-rejected proposal as unexecuted and explains the reason", () => {
    render(
      <MessageList
        loading={false}
        activeRun={{
          runId: "run-budget",
          lastSequence: 9,
          durable: true,
          phase: "failed",
          terminalStatus: "failed",
          safeErrorCode: "budget_exhausted",
          budgetDimension: "steps",
        }}
        messages={[
          {
            id: "assistant-budget",
            runId: "run-budget",
            role: "assistant",
            content: "",
            createdAt: null,
            activities: [
              {
                id: "model-1",
                kind: "thinking",
                status: "success",
                label: "思考",
                summary: "决定调用工具",
                family: "thinking",
                durationMs: 1200,
              },
              {
                id: "invocation-budget",
                kind: "tool",
                status: "rejected",
                label: "工具",
                summary: "Bangumi 观众评价",
                family: "catalog",
                capabilityId: "bangumi.reviews",
                actionId: "fetch",
                errorCode: "budget_exhausted",
              },
            ],
          },
        ]}
      />,
    );

    const header = screen.getByRole("button", {
      name: /2 项活动 · 思考 1 \/ 工具 0 \/ 未执行 1 · 执行未完成/,
    });
    expect(header.textContent).not.toMatch(/budget_exhausted/);
    expect(screen.getByTestId("chat-error-code").textContent).toContain(
      "budget_exhausted · steps",
    );
    expect(screen.getAllByText(/budget_exhausted/)).toHaveLength(1);
    expect(screen.queryByText(/^失败$/)).toBeNull();
    fireEvent.click(header);
    expect(screen.getAllByText("未执行").length).toBeGreaterThan(0);
    expect(
      screen.getByText(/运行预算已用完（模型调用与工具共享步骤预算）/),
    ).toBeTruthy();

    fireEvent.click(
      screen.getByRole("button", { name: /工具 Bangumi 观众评价详情/ }),
    );
    expect(screen.getByText("原因")).toBeTruthy();
    expect(screen.getByText("运行预算已用尽，未执行")).toBeTruthy();
    expect(screen.queryByText("错误")).toBeNull();
  });

  it("breaks down a long budget-limited timeline by activity type", () => {
    const thinking = Array.from({ length: 4 }, (_, index) => ({
      id: `model-${index}`,
      kind: "thinking" as const,
      status: "success" as const,
      label: "思考",
      summary: "决定调用工具",
      family: "thinking" as const,
    }));
    const tools = Array.from({ length: 20 }, (_, index) => ({
      id: `invocation-${index}`,
      kind: "tool" as const,
      status: "success" as const,
      label: "工具",
      summary: "Bangumi 观众评价",
      family: "catalog" as const,
      capabilityId: "bangumi.reviews",
      actionId: "invoke",
    }));
    const rejected = Array.from({ length: 6 }, (_, index) => ({
      id: `invocation-rejected-${index}`,
      kind: "tool" as const,
      status: "rejected" as const,
      label: "工具",
      summary: "Bangumi 观众评价",
      family: "catalog" as const,
      capabilityId: "bangumi.reviews",
      actionId: "fetch",
      errorCode: "budget_exhausted",
    }));

    render(
      <MessageList
        loading={false}
        activeRun={{
          runId: "run-long",
          lastSequence: 40,
          durable: true,
          phase: "failed",
          terminalStatus: "failed",
          safeErrorCode: "budget_exhausted",
          budgetDimension: "tool_calls",
        }}
        messages={[
          {
            id: "assistant-long",
            runId: "run-long",
            role: "assistant",
            content: "",
            createdAt: null,
            activities: [...thinking, ...tools, ...rejected],
          },
        ]}
      />,
    );

    expect(
      screen.getByRole("button", {
        name: /30 项活动 · 思考 4 \/ 工具 20 \/ 未执行 6 · 执行未完成/,
      }),
    ).toBeTruthy();
  });

  it.each([
    [
      "provider_authentication_failed",
      "API Key 无效或已被服务商拒绝，请检查 API 设置。",
    ],
    ["model_not_available", "模型或接口不可用。使用体验模型请联系管理员，使用个人模型请检查模型名称和接口地址。"],
    ["provider_http_404", "模型或接口不可用。使用体验模型请联系管理员，使用个人模型请检查模型名称和接口地址。"],
    ["provider_network_failed", "无法连接模型服务，请检查网络或 Endpoint。"],
    ["context_capacity_exceeded", "本次输入超出可用上下文容量，请缩短消息或减少引用后重试。"],
    ["context_recovery_exhausted", "尝试压缩后仍超出模型上下文限制，请新建会话或改用上下文窗口更大的模型。"],
    ["run_failed", "运行失败，未能生成最终答复。"],
  ])(
    "explains a failed Run once inside the assistant message (%s)",
    (code, message) => {
      render(
        <MessageList
          loading={false}
          activeRun={{
            runId: "run-failed-code",
            lastSequence: 3,
            durable: true,
            phase: "failed",
            terminalStatus: "failed",
            safeErrorCode: code,
          }}
          messages={[
            {
              id: "assistant-failed-code",
              runId: "run-failed-code",
              role: "assistant",
              content: "",
              createdAt: null,
            },
          ]}
        />,
      );

      const notices = screen.getAllByText(message);
      expect(notices).toHaveLength(1);
      expect(notices[0]?.closest('[role="status"]')).not.toBeNull();
      expect(screen.getByTestId("chat-error-code").textContent).toContain(code);
      expect(screen.queryByRole("alert")).toBeNull();
    },
  );

  it("explains a budget-exhausted failed Run with the exhausted budget", () => {
    render(
      <MessageList
        loading={false}
        activeRun={{
          runId: "run-budget-code",
          lastSequence: 3,
          durable: true,
          phase: "failed",
          terminalStatus: "failed",
          safeErrorCode: "budget_exhausted",
          budgetDimension: "tool_calls",
        }}
        messages={[
          {
            id: "assistant-budget-code",
            runId: "run-budget-code",
            role: "assistant",
            content: "",
            createdAt: null,
          },
        ]}
      />,
    );

    expect(
      screen.getAllByText("工具调用次数已用完，未能生成最终答复。"),
    ).toHaveLength(1);
  });

  it("offers retry on the latest failed answer only", () => {
    const onRetry = vi.fn();
    render(
      <MessageList
        loading={false}
        onRetry={onRetry}
        activeRun={{
          runId: "run-retry",
          lastSequence: 3,
          durable: true,
          phase: "failed",
          terminalStatus: "failed",
          safeErrorCode: "run_failed",
        }}
        messages={[
          {
            id: "assistant-retry",
            runId: "run-retry",
            role: "assistant",
            content: "",
            createdAt: null,
          },
        ]}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "重新尝试" }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it("does not offer retry on an answer owned by another attempt", () => {
    render(
      <MessageList
        loading={false}
        onRetry={() => {}}
        activeRun={{
          runId: "run-current",
          lastSequence: 3,
          durable: true,
          phase: "failed",
          terminalStatus: "failed",
          safeErrorCode: "run_failed",
        }}
        messages={[
          {
            id: "assistant-other",
            runId: "run-other",
            role: "assistant",
            content: "",
            createdAt: null,
          },
        ]}
      />,
    );

    expect(screen.queryByRole("button", { name: "重新尝试" })).toBeNull();
  });

  it("does not offer retry once the Run is cancelled", () => {
    render(
      <MessageList
        loading={false}
        onRetry={() => {}}
        activeRun={{
          runId: "run-cancelled-retry",
          lastSequence: 2,
          durable: true,
          phase: "cancelled",
          terminalStatus: "cancelled",
        }}
        messages={[
          {
            id: "assistant-cancelled-retry",
            runId: "run-cancelled-retry",
            role: "assistant",
            content: "",
            createdAt: null,
            activityTerminalStatus: "cancelled",
          },
        ]}
      />,
    );

    expect(screen.queryByRole("button", { name: "重新尝试" })).toBeNull();
  });

  it("shows a truthful partial-answer notice after a failed Run", () => {
    render(
      <MessageList
        loading={false}
        activeRun={{
          runId: "run-partial",
          lastSequence: 5,
          durable: true,
          phase: "failed",
          terminalStatus: "failed",
          safeErrorCode: "budget_exhausted",
        }}
        messages={[
          {
            id: "assistant-partial",
            runId: "run-partial",
            role: "assistant",
            content: "已经生成的部分答复",
            createdAt: null,
          },
        ]}
      />,
    );

    expect(
      screen.getByText("运行失败，以下是已生成的部分答复。"),
    ).toBeTruthy();
    expect(screen.getByText("已经生成的部分答复")).toBeTruthy();
    expect(screen.queryByText(/Partial answer is retained/)).toBeNull();
  });

  it("keeps historical references collapsed and opens a read-only detail", () => {
    render(
      <MessageList
        loading={false}
        messages={[
          userMessage({
            extra: {
              references: MEDIA_REFERENCES,
              referenceDisplay: MEDIA_DISPLAY,
            },
          }),
        ]}
      />,
    );

    expect(screen.queryByTestId("reference-detail")).toBeNull();
    const chip = screen.getByRole("button", { name: "引用：千与千寻" });
    expect(chip.getAttribute("aria-expanded")).toBe("false");
    expect(chip.closest("li")?.getAttribute("data-reference-expanded")).toBe(
      "false",
    );
    fireEvent.click(chip);

    expect(chip.getAttribute("aria-expanded")).toBe("true");
    expect(chip.closest("li")?.getAttribute("data-reference-expanded")).toBe(
      "true",
    );
    const detail = screen.getByTestId("reference-detail");
    expect(detail.getAttribute("data-reference-mode")).toBe("readonly");
    expect(detail.getAttribute("data-reference-id")).toBe("ref-media");
    expect(detail.textContent).toContain("千与千寻");
    expect(detail.textContent).toContain("作品引用");
    // 封面来自服务端 display.cover_url，用图片而不是占位图标。
    const thumb = detail.querySelector("img");
    expect(thumb?.getAttribute("src")).toBe("/covers/spirited-away.jpg");
    // 历史只读：没有评论输入框，也没有删除按钮。
    expect(screen.queryByRole("textbox", { name: "引用评论" })).toBeNull();
    expect(screen.queryByRole("button", { name: /移除引用/ })).toBeNull();
    // 不把内部标识（media_id / UUID）暴露到界面。
    expect(detail.textContent).not.toContain("42");
  });

  it("renders a submitted annotation as read-only history", () => {
    render(
      <MessageList
        loading={false}
        messages={[
          userMessage({
            extra: {
              references: [
                { ...MEDIA_REFERENCES[0]!, annotation: "喜欢这部" },
              ],
              referenceDisplay: MEDIA_DISPLAY,
            },
          }),
        ]}
      />,
    );

    expect(screen.getByTestId("reference-annotation-indicator")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "引用：千与千寻" }));

    expect(screen.getByTestId("reference-comment").textContent).toBe("喜欢这部");
    expect(screen.queryByRole("textbox", { name: "引用评论" })).toBeNull();
  });

  it("labels a historical quote with the quoted author role", () => {
    const { container } = render(
      <MessageList
        loading={false}
        messages={[
          userMessage(),
          {
            id: "assistant-ai",
            role: "assistant",
            content: "AI 的回答",
            createdAt: null,
            entryId: "entry-ai",
          },
          userMessage({
            id: "user-quote",
            entryId: "entry-2",
            content: "引用 AI",
            extra: {
              references: [quoteReference("entry-ai", "AI 的回答")],
              referenceDisplay: quoteDisplay("引用「AI 的回答」"),
            },
          }),
        ]}
      />,
    );

    fireEvent.click(quoteChipButtons(container)[0]!);
    const detail = screen.getByTestId("reference-detail");
    expect(detail.textContent).toContain("引用自 AI 的回复");
    expect(detail.textContent).toContain("AI 的回答");
  });

  it("keeps only one historical reference expanded at a time", () => {
    const { container } = render(
      <MessageList
        loading={false}
        messages={[
          userMessage({
            extra: {
              references: MEDIA_REFERENCES,
              referenceDisplay: MEDIA_DISPLAY,
            },
          }),
          userMessage({
            id: "user-2",
            entryId: "entry-2",
            content: "第二句。",
            extra: {
              references: [quoteReference("entry-1", "第一句。")],
              referenceDisplay: quoteDisplay("引用「第一句。」"),
            },
          }),
        ]}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "引用：千与千寻" }));
    expect(screen.getByTestId("reference-detail").textContent).toContain(
      "千与千寻",
    );
    fireEvent.click(quoteChipButtons(container)[0]!);
    expect(screen.getAllByTestId("reference-detail")).toHaveLength(1);
    const detail = screen.getByTestId("reference-detail");
    expect(
      detail.querySelector('[data-testid="reference-quote-text"]')?.textContent,
    ).toBe("第一句。");
    // 第二句引用的是用户自己的第一条消息。
    expect(detail.textContent).toContain("引用自你的消息");
  });

  it("shows only the unavailable reason for a removed historical source", () => {
    render(
      <MessageList
        loading={false}
        messages={[
          userMessage({
            extra: {
              references: MEDIA_REFERENCES,
              referenceDisplay: [
                {
                  reference_id: "ref-media",
                  type: "media",
                  available: false,
                  title: "已删除的条目",
                  unavailable_reason: "源媒体已删除",
                },
              ],
            },
          }),
        ]}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "引用：已删除的条目" }));
    const detail = screen.getByTestId("reference-detail");
    expect(detail.textContent).toContain("源媒体已删除");
    expect(screen.queryByTestId("reference-quote-text")).toBeNull();
    // 不把内部标识（media_id / UUID）暴露到界面。
    expect(detail.textContent).not.toContain("42");
    expect(
      (screen.getByRole("button", { name: "查看来源" }) as HTMLButtonElement)
        .disabled,
    ).toBe(true);
  });

  it("opens the local media detail from a historical reference", () => {
    openMediaDetailMock.mockClear();
    render(
      <MessageList
        loading={false}
        messages={[
          userMessage({
            extra: {
              references: MEDIA_REFERENCES,
              referenceDisplay: MEDIA_DISPLAY,
            },
          }),
        ]}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "引用：千与千寻" }));
    fireEvent.click(screen.getByRole("button", { name: "查看来源" }));
    expect(openMediaDetailMock).toHaveBeenCalledWith("42");
  });

  it("scrolls to the quoted message and highlights it", () => {
    const scrollIntoView = vi.fn();
    Element.prototype.scrollIntoView = scrollIntoView;
    const { container } = render(
      <MessageList
        loading={false}
        messages={[
          userMessage(),
          userMessage({
            id: "user-2",
            entryId: "entry-2",
            content: "第二句。",
            extra: {
              references: [quoteReference("entry-1", "第一句。")],
              referenceDisplay: quoteDisplay("引用「第一句。」"),
            },
          }),
        ]}
      />,
    );

    fireEvent.click(quoteChipButtons(container)[0]!);
    fireEvent.click(screen.getByRole("button", { name: "查看来源" }));
    expect(scrollIntoView).toHaveBeenCalled();
    expect(
      document.querySelector('article[data-entry-id="entry-1"]')?.className,
    ).toContain("ring-2");
  });

  it("turns a persisted text selection into a quote reference", () => {
    const onQuoteReference = vi.fn();
    Range.prototype.getBoundingClientRect = () =>
      ({ left: 10, top: 40, right: 10, bottom: 40, width: 0, height: 0, x: 10, y: 40, toJSON: () => ({}) }) as DOMRect;
    render(
      <MessageList
        loading={false}
        messages={[userMessage()]}
        onQuoteReference={onQuoteReference}
      />,
    );

    const content = screen.getByText("第一句。第二句！");
    selectText(content, 4, 7);
    fireEvent.mouseUp(content);

    fireEvent.click(screen.getByRole("menuitem", { name: "引用" }));
    expect(onQuoteReference).toHaveBeenCalledWith(
      expect.objectContaining({
        id: expect.any(String),
        type: "quote",
        sourceLabel: "引用自你的消息",
        target: {
          message_id: "entry-1",
          revision_id: "rev-1",
          selected_text: "第二句",
          range: { start: 4, end: 7 },
        },
      }),
    );
  });

  it("quotes a rendered Markdown selection that crosses emphasis markers", () => {
    const onQuoteReference = vi.fn();
    Range.prototype.getBoundingClientRect = () =>
      ({ left: 10, top: 40, right: 10, bottom: 40, width: 0, height: 0, x: 10, y: 40, toJSON: () => ({}) }) as DOMRect;
    render(
      <MessageList
        loading={false}
        messages={[
          {
            id: "assistant-md",
            role: "assistant",
            content: "这是**重要**的结论，请记住。",
            createdAt: new Date("2026-11-16T00:00:00Z"),
            entryId: "entry-md",
            sourceVersion: "rev-md",
          },
        ]}
        onQuoteReference={onQuoteReference}
      />,
    );

    const article = document.querySelector<HTMLElement>(
      'article[data-message-id="assistant-md"]',
    );
    const container =
      article?.querySelector<HTMLElement>("[data-message-content]") ?? null;
    if (!container) throw new Error("missing message content");
    const findTextNode = (match: string): Text => {
      const walker = document.createTreeWalker(container, NodeFilter.SHOW_TEXT);
      let node = walker.nextNode();
      while (node) {
        if (node.textContent?.includes(match)) return node as Text;
        node = walker.nextNode();
      }
      throw new Error(`missing text node: ${match}`);
    };
    const range = document.createRange();
    range.setStart(findTextNode("重要"), 0);
    range.setEnd(findTextNode("的结论，请记住。"), 3);
    const selection = window.getSelection();
    if (!selection) throw new Error("missing selection");
    selection.removeAllRanges();
    selection.addRange(range);
    fireEvent.mouseUp(container);

    fireEvent.click(screen.getByRole("menuitem", { name: "引用" }));
    expect(onQuoteReference).toHaveBeenCalledWith(
      expect.objectContaining({
        type: "quote",
        title: "重要的结论",
        sourceLabel: "引用自 AI 的回复",
        target: {
          message_id: "entry-md",
          revision_id: "rev-md",
          selected_text: "重要**的结论",
          range: { start: 4, end: 11 },
        },
      }),
    );
  });

  it("offers copy only for a selection that is not persisted yet", () => {
    const onQuoteReference = vi.fn();
    Range.prototype.getBoundingClientRect = () =>
      ({ left: 10, top: 40, right: 10, bottom: 40, width: 0, height: 0, x: 10, y: 40, toJSON: () => ({}) }) as DOMRect;
    render(
      <MessageList
        loading={false}
        messages={[userMessage({ entryId: undefined, sourceVersion: undefined })]}
        onQuoteReference={onQuoteReference}
      />,
    );

    const content = screen.getByText("第一句。第二句！");
    selectText(content, 4, 7);
    fireEvent.mouseUp(content);

    expect(screen.queryByRole("menuitem", { name: "引用" })).toBeNull();
    expect(screen.getByText("该消息尚未持久化，仅支持复制")).toBeTruthy();
    expect(screen.getByRole("menuitem", { name: "复制" })).toBeTruthy();
    expect(onQuoteReference).not.toHaveBeenCalled();
  });

  it("renders server-verified sources for a persisted assistant answer", () => {
    const { container } = render(
      <MessageList
        loading={false}
        messages={[
          assistantMessage({
            citations: [
              sourceCitation(),
              sourceCitation({
                source_id: "web-src-2",
                url: "https://news.example.org/story",
                title: "新闻摘要",
                read: false,
              }),
            ],
          }),
        ]}
      />,
    );

    expect(screen.getByTestId("message-sources")).toBeTruthy();
    expect(screen.getAllByTestId("message-source")).toHaveLength(2);
    const link = screen.getByRole("link", { name: "官方指南" });
    expect(link.getAttribute("href")).toBe("https://example.com/guide");
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toBe("noopener noreferrer");
    expect(screen.getByText("example.com")).toBeTruthy();
    expect(screen.getByText("news.example.org")).toBeTruthy();
    expect(screen.getByText("已读正文")).toBeTruthy();
    expect(screen.getByText("仅搜索摘要")).toBeTruthy();
    // Sources are text-only projections; internal ids stay out of the UI.
    expect(container.querySelector("img")).toBeNull();
    expect(container.textContent).not.toContain("web-src-1");
    expect(container.textContent).not.toContain("web-source-reference-v1");
  });

  it("does not render sources while the answer is still streaming", () => {
    render(
      <MessageList
        loading
        messages={[assistantMessage({ citations: [sourceCitation()] })]}
      />,
    );

    expect(screen.queryByTestId("message-sources")).toBeNull();
  });

  it("does not render sources for an answer without a source version", () => {
    render(
      <MessageList
        loading={false}
        messages={[
          assistantMessage({
            sourceVersion: undefined,
            citations: [sourceCitation()],
          }),
        ]}
      />,
    );

    expect(screen.queryByTestId("message-sources")).toBeNull();
  });

  it("renders no source block for an empty citation projection", () => {
    render(
      <MessageList
        loading={false}
        messages={[assistantMessage({ citations: [] })]}
      />,
    );

    expect(screen.queryByTestId("message-sources")).toBeNull();
  });

  it("renders an unresolved-only source block without inventing links", () => {
    render(
      <MessageList
        loading={false}
        messages={[
          assistantMessage({ citations: [], unresolvedCitationCount: 4 }),
        ]}
      />,
    );

    expect(screen.getByTestId("message-sources")).toBeTruthy();
    expect(screen.queryByRole("link")).toBeNull();
    expect(
      screen.getByTestId("message-sources-unresolved").textContent,
    ).toContain("4 条来源无法验证");
  });

  it("shows the unresolved count alongside verified sources", () => {
    render(
      <MessageList
        loading={false}
        messages={[
          assistantMessage({
            citations: [sourceCitation()],
            unresolvedCitationCount: 1,
          }),
        ]}
      />,
    );

    expect(screen.getByRole("link", { name: "官方指南" })).toBeTruthy();
    expect(
      screen.getByTestId("message-sources-unresolved").textContent,
    ).toContain("1 条来源无法验证");
  });

  it("renders an unavailable source without a link", () => {
    render(
      <MessageList
        loading={false}
        messages={[
          assistantMessage({
            citations: [sourceCitation({ available: false })],
          }),
        ]}
      />,
    );

    expect(screen.getByText("不可用")).toBeTruthy();
    expect(screen.getByText("官方指南")).toBeTruthy();
    expect(screen.queryByRole("link", { name: "官方指南" })).toBeNull();
  });

  it("sanitizes Markdown links with embedded credentials", () => {
    render(
      <MessageList
        loading={false}
        messages={[
          assistantMessage({
            content: "[凭据链接](https://user:pass@example.com/x)",
          }),
        ]}
      />,
    );

    const link = screen.getByRole("link", { name: "凭据链接" });
    expect(link.getAttribute("href")).toBe("https://example.com/x");
    expect(link.outerHTML).not.toContain("pass@");
  });

  it("degrades javascript: Markdown links to plain text", () => {
    render(
      <MessageList
        loading={false}
        messages={[
          assistantMessage({ content: "[危险链接](javascript:alert)" }),
        ]}
      />,
    );

    expect(screen.queryByRole("link")).toBeNull();
    expect(screen.getByText("危险链接")).toBeTruthy();
  });

  it("wraps score distribution Markdown tables in a scroll frame and marks numeric columns", () => {
    const markdown = [
      "| 分数 | 人数 |",
      "| --- | --- |",
      "| 10 | 42 |",
      "| 9 | 318 |",
      "| 8 | 1,245 |",
      "| 7 | 2,310 |",
      "| 6 | 980 |",
      "| 5 | 215 |",
      "| 4 | 64 |",
      "| 3 | 19 |",
      "| 2 | 7 |",
      "| 1 | 3 |",
    ].join("\n");
    const { container } = render(
      <MessageList
        loading={false}
        messages={[assistantMessage({ content: markdown })]}
      />,
    );

    const scroll = container.querySelector(".chat-table-scroll");
    expect(scroll).not.toBeNull();
    const table = scroll?.querySelector("table.chat-markdown-table");
    expect(table).not.toBeNull();
    const headers = table?.querySelectorAll("thead th") ?? [];
    expect(headers).toHaveLength(2);
    expect(headers[0]?.getAttribute("data-numeric")).toBe("true");
    expect(headers[1]?.getAttribute("data-numeric")).toBe("true");
    const bodyRows = table?.querySelectorAll("tbody tr") ?? [];
    expect(bodyRows).toHaveLength(10);
    expect(bodyRows[2]?.querySelectorAll("td")[1]?.getAttribute("data-numeric")).toBe("true");
  });

  it("renders one static avatar mascot on history messages and switches live avatar by tool and wait state", () => {
    const { container, rerender } = render(
      <MessageList
        loading
        activeRun={{
          runId: "run-live",
          lastSequence: 2,
          durable: true,
          phase: "executing",
          terminalStatus: null,
        }}
        messages={[
          assistantMessage({
            id: "assistant-history",
            runId: "run-old",
            content: "旧消息",
          }),
          assistantMessage({
            id: "assistant-live",
            runId: "run-live",
            content: "",
            activities: [toolActivity({ capabilityId: "otakuneko.media_search" })],
          }),
        ]}
      />,
    );

    const avatars = screen.getAllByTestId("assistant-avatar-mascot");
    const wordmarks = screen.getAllByTestId("assistant-header-wordmark");
    expect(avatars).toHaveLength(2);
    expect(container.querySelectorAll("[data-neko-action]")).toHaveLength(2);
    expect(avatars[0]?.getAttribute("data-neko-action")).toBe("01");
    expect(avatars[0]?.getAttribute("data-neko-play")).toBe("still");
    expect(wordmarks[0]?.getAttribute("data-neko-wordmark-variant")).toBe("static");
    expect(avatars[1]?.getAttribute("data-neko-action")).toBe("17");
    expect(avatars[1]?.getAttribute("data-neko-play")).toBe("loop");
    expect(wordmarks[1]?.getAttribute("data-neko-wordmark-variant")).toBe("orbit");

    rerender(
      <MessageList
        loading
        activeRun={{
          runId: "run-live",
          lastSequence: 3,
          durable: true,
          phase: "executing",
          terminalStatus: null,
          waitingApproval: true,
        }}
        messages={[
          assistantMessage({
            id: "assistant-history",
            runId: "run-old",
            content: "旧消息",
          }),
          assistantMessage({
            id: "assistant-live",
            runId: "run-live",
            content: "",
            activities: [
              {
                id: "approval-1",
                kind: "approval",
                status: "pending",
                label: "审批",
                summary: "等待批准 · 网页检索",
                family: "approval",
                capabilityId: "web-retrieval",
              },
            ],
          }),
        ]}
      />,
    );

    const approvalAvatar = screen.getAllByTestId("assistant-avatar-mascot")[1];
    expect(approvalAvatar?.getAttribute("data-neko-action")).toBe("16");
    expect(approvalAvatar?.getAttribute("data-neko-play")).toBe("still");
    expect(approvalAvatar?.parentElement?.className).toContain("chat-avatar-sticky");
    expect(screen.getByRole("status").textContent).toBe("等待批准 · 网页检索");
    expect(
      screen.getAllByTestId("assistant-header-wordmark")[1]?.getAttribute("data-neko-wordmark-variant"),
    ).toBe("static");
    expect(screen.queryByText("正在搜索作品")).toBeNull();
    expect(container.querySelectorAll(".chat-working-dots")).toHaveLength(0);

    // Once the decision is committed (waitingApproval: false), the avatar and
    // header status switch immediately to the running tool even before SSE
    // settles the approval row.
    rerender(
      <MessageList
        loading
        activeRun={{
          runId: "run-live",
          lastSequence: 3,
          durable: true,
          phase: "executing",
          terminalStatus: null,
          waitingApproval: false,
        }}
        messages={[
          assistantMessage({
            id: "assistant-history",
            runId: "run-old",
            content: "旧消息",
          }),
          assistantMessage({
            id: "assistant-live",
            runId: "run-live",
            content: "",
            activities: [
              {
                id: "approval-1",
                kind: "approval",
                status: "pending",
                label: "审批",
                summary: "等待批准 · 收藏作品",
                family: "approval",
                capabilityId: "otakuneko.library_collect",
              },
              toolActivity({
                id: "collect-1",
                capabilityId: "otakuneko.library_collect",
                status: "running",
              }),
            ],
          }),
        ]}
      />,
    );

    const starAvatar = screen.getAllByTestId("assistant-avatar-mascot")[1];
    expect(starAvatar?.getAttribute("data-neko-action")).toBe("04");
    expect(starAvatar?.getAttribute("data-neko-play")).toBe("loop");
    expect(screen.getByRole("status").textContent).toBe("正在收藏作品");

    rerender(
      <MessageList
        loading={false}
        activeRun={{
          runId: "run-live",
          lastSequence: 4,
          durable: true,
          phase: "failed",
          terminalStatus: "failed",
          safeErrorCode: "run_failed",
        }}
        messages={[
          assistantMessage({
            id: "assistant-history",
            runId: "run-old",
            content: "旧消息",
          }),
          assistantMessage({
            id: "assistant-live",
            runId: "run-live",
            content: "",
          }),
        ]}
      />,
    );

    // Exactly one mascot per assistant message even on failed notice, and
    // sticky positioning turns off once the Run reaches a terminal state.
    expect(container.querySelectorAll("[data-neko-action]")).toHaveLength(2);
    const failedAvatar = screen.getAllByTestId("assistant-avatar-mascot")[1];
    expect(failedAvatar?.getAttribute("data-neko-action")).toBe("26");
    expect(failedAvatar?.getAttribute("data-neko-play")).toBe("once");
    expect(failedAvatar?.parentElement?.className).not.toContain("chat-avatar-sticky");
  });
});
