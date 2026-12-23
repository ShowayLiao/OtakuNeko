import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import type { ComponentProps } from "react";
import {
  afterAll,
  beforeAll,
  beforeEach,
  describe,
  expect,
  it,
  vi,
} from "vitest";

import { ChatInput } from "./ChatInput";
import { queueComposerReference } from "./composerReferenceQueue";
import type { ComposerReference } from "./references";
import type { SearchResultItem } from "./SearchBar";

vi.mock("@/components/providers/LobeProvider", () => ({
  useAppTheme: () => ({ isDarkMode: false }),
}));

vi.mock("./ModelSelector", () => ({
  ModelSelector: () => <div aria-label="模型选择" />,
}));

vi.mock("./RoleSelector", () => ({
  RoleSelector: () => <div aria-label="角色选择" />,
}));

vi.mock("./SearchBar", () => ({
  default: ({ onSelect }: { onSelect: (item: SearchResultItem) => void }) => (
    <button
      type="button"
      aria-label="添加搜索结果"
      onClick={() =>
        onSelect({
          id: "anime-1",
          title: "千与千寻",
          cover: "/cover.jpg",
          score: 9,
          tags: ["电影"],
          hasCollection: false,
          source: "test",
          sourceId: 1,
        })
      }
    >
      添加搜索结果
    </button>
  ),
}));

vi.mock("./UsageIndicator", () => ({
  UsageIndicator: () => (
    <button type="button" aria-label="查看用量">
      用量
    </button>
  ),
}));

vi.mock("./ConnectionStatus", () => ({
  default: () => <span>MCP</span>,
}));

const createProps = (
  overrides: Partial<ComponentProps<typeof ChatInput>> = {},
): ComponentProps<typeof ChatInput> => ({
  onSend: vi.fn(),
  onStop: vi.fn(),
  loading: false,
  selectedModel: "model-1",
  selectedProvider: "provider-1",
  onModelChange: vi.fn(),
  onOpenSettings: vi.fn(),
  selectedRole: "role-1",
  onRoleChange: vi.fn(),
  ...overrides,
});

class TestResizeObserver {
  observe() {}
  unobserve() {}
  disconnect() {}
}

beforeAll(() => {
  vi.stubGlobal("ResizeObserver", TestResizeObserver);
});

afterAll(() => {
  vi.unstubAllGlobals();
});

const quotedReference: ComposerReference = {
  id: "quote-ref-1",
  type: "quote",
  target: {
    message_id: "entry-1",
    revision_id: "rev-1",
    selected_text: "千与千寻",
    range: { start: 0, end: 4 },
  },
};

describe("ChatInput", () => {
  beforeEach(() => {
    window.sessionStorage.clear();
  });

  it("clears a draft and selected context when the identity key changes", () => {
    const props = createProps({ agentMode: false });
    const view = render(<ChatInput key="identity-1" {...props} />);
    const textarea = screen.getByRole("textbox", { name: "消息内容" });

    fireEvent.change(textarea, { target: { value: "old identity draft" } });
    fireEvent.click(screen.getByRole("button", { name: "添加搜索结果" }));
    expect(screen.getByText("千与千寻")).toBeTruthy();

    view.rerender(<ChatInput key="identity-2" {...props} />);

    expect(
      (screen.getByRole("textbox", { name: "消息内容" }) as HTMLTextAreaElement)
        .value,
    ).toBe("");
    expect(screen.queryByText("千与千寻")).toBeNull();
  });

  it("deduplicates the same search target and clears references after a reference-only send", () => {
    const onSend = vi.fn();
    render(<ChatInput {...createProps({ onSend })} />);

    const addResult = screen.getByRole("button", { name: "添加搜索结果" });
    fireEvent.click(addResult);
    fireEvent.click(addResult);
    fireEvent.click(addResult);

    expect(screen.getByTestId("reference-chip-list").children).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "Send" }));

    expect(onSend).toHaveBeenCalledOnce();
    // 只有引用、没有正文时也能发送。
    expect(onSend.mock.calls[0]?.[0]).toBe("");
    const sent = onSend.mock.calls[0]?.[1] as Array<Record<string, unknown>>;
    expect(sent).toHaveLength(1);
    expect(sent[0]).toMatchObject({
      type: "media",
      target: { kind: "local", media_id: "1" },
    });
    expect(screen.queryByText("千与千寻")).toBeNull();
  });

  it("does not replay a chip's entrance when a sent reference is restored", () => {
    const onSend = vi.fn();
    const view = render(<ChatInput {...createProps({ onSend })} />);

    fireEvent.click(screen.getByRole("button", { name: "添加搜索结果" }));
    const enteringChip = screen.getByTestId("reference-chip-list")
      .children[0] as HTMLElement;
    expect(enteringChip.getAttribute("data-entering")).toBe("true");
    // 真实浏览器里 animationend 结束一次性入场动画；jsdom 无 AnimationEvent，
    // 这里只覆盖发送/恢复路径，动画结束清理由浏览器真实触发（onAnimationEnd）。
    fireEvent.animationEnd(enteringChip);
    fireEvent.click(screen.getByRole("button", { name: "Send" }));

    const sent = onSend.mock.calls[0]?.[1] as ComposerReference[];
    expect(sent).toHaveLength(1);
    view.rerender(
      <ChatInput
        {...createProps({ onSend })}
        restoreDraft={{ token: "restore-chip-1", text: "", references: sent }}
      />,
    );

    const restoredChip = screen.getByTestId("reference-chip-list")
      .children[0] as HTMLElement;
    expect(restoredChip.getAttribute("data-reference-id")).toBe(sent[0]?.id);
    // 恢复的既有引用不应再播放入场动画。
    expect(restoredChip.getAttribute("data-entering")).toBeNull();
  });

  it("keeps multiple instances of the same target in order with their own comments", () => {
    const onSend = vi.fn();
    render(
      <ChatInput
        {...createProps({ onSend, draftScope: "identity:1:session-a" })}
      />,
    );

    const first: ComposerReference = {
      ...quotedReference,
      id: "quote-ref-1",
      title: "第一次引用",
    };
    const second: ComposerReference = {
      ...quotedReference,
      id: "quote-ref-2",
      title: "第二次引用",
    };
    act(() => {
      queueComposerReference(first);
      queueComposerReference(second);
    });

    const chips = Array.from(
      screen.getByTestId("reference-chip-list").children,
    ).map((item) => item.getAttribute("data-reference-id"));
    expect(chips).toEqual(["quote-ref-1", "quote-ref-2"]);

    // 引用入列即自动展开最新一条，直接给第二条加评论：只写回对应实例。
    expect(
      screen.getByTestId("reference-detail").getAttribute("data-reference-id"),
    ).toBe("quote-ref-2");
    fireEvent.change(screen.getByRole("textbox", { name: "引用评论" }), {
      target: { value: "给第二条的评论" },
    });
    expect(screen.getByTestId("reference-annotation-indicator")).toBeTruthy();

    // 点击已展开的 chip 收起详情，再发送：两条按原顺序提交，评论只挂在第二条。
    const chip = screen.getByRole("button", { name: "引用：第二次引用" });
    fireEvent.click(chip);
    expect(screen.queryByTestId("reference-detail")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Send" }));

    expect(onSend).toHaveBeenCalledOnce();
    const sent = onSend.mock.calls[0]?.[1] as ComposerReference[];
    expect(sent.map((item) => item.id)).toEqual(["quote-ref-1", "quote-ref-2"]);
    expect(sent[0]?.annotation).toBeUndefined();
    expect(sent[1]?.annotation).toBe("给第二条的评论");
  });

  it("auto-opens a quoted reference and completes it with Enter or the done button", () => {
    const onSend = vi.fn();
    render(<ChatInput {...createProps({ onSend })} />);

    act(() => queueComposerReference(quotedReference));

    expect(
      screen.getByTestId("reference-detail").getAttribute("data-reference-id"),
    ).toBe("quote-ref-1");
    const comment = screen.getByRole("textbox", { name: "引用评论" });
    // 自动展开后评论框直接获得焦点，可立即输入。
    expect(document.activeElement).toBe(comment);

    fireEvent.change(comment, { target: { value: "重点" } });
    // Shift+Enter 保留换行，不收起详情。
    fireEvent.keyDown(comment, { key: "Enter", code: "Enter", shiftKey: true });
    expect(screen.getByTestId("reference-detail")).toBeTruthy();

    // Enter 收起详情，评论保留在引用上。
    fireEvent.keyDown(comment, { key: "Enter", code: "Enter", keyCode: 13 });
    expect(screen.queryByTestId("reference-detail")).toBeNull();
    expect(screen.getByTestId("reference-annotation-indicator")).toBeTruthy();

    // 重新点开引用后，右侧「完成」按钮同样收起详情。
    fireEvent.click(screen.getByRole("button", { name: "引用：千与千寻" }));
    fireEvent.click(screen.getByRole("button", { name: "完成" }));
    expect(screen.queryByTestId("reference-detail")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(onSend).toHaveBeenCalledOnce();
    const sent = onSend.mock.calls[0]?.[1] as ComposerReference[];
    expect(sent[0]?.annotation).toBe("重点");
  });

  it("retains a draft while not ready and sends it once ready", () => {
    const onSend = vi.fn();
    const initialProps = createProps({ onSend, ready: false });
    const view = render(<ChatInput {...initialProps} />);
    const textarea = screen.getByRole("textbox", { name: "消息内容" });

    fireEvent.change(textarea, { target: { value: "保留这段草稿" } });
    expect(
      screen.getByRole("button", { name: "Send" }).hasAttribute("disabled"),
    ).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(onSend).not.toHaveBeenCalled();

    view.rerender(<ChatInput {...initialProps} ready />);

    expect((textarea as HTMLTextAreaElement).value).toBe("保留这段草稿");
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(onSend).toHaveBeenCalledOnce();
    expect(onSend.mock.calls[0]?.[0]).toBe("保留这段草稿");
  });

  it("reuses the send position for Stop while loading and disables it while cancelling", () => {
    const onSend = vi.fn();
    const onStop = vi.fn();
    const props = createProps({ onSend, onStop, loading: true });
    const view = render(<ChatInput {...props} />);
    const textarea = screen.getByRole("textbox", {
      name: "消息内容",
    }) as HTMLTextAreaElement;

    // 状态提示改由占位文案表达，不再额外占用一行。
    expect(textarea.placeholder).toBe("正在生成回复...");

    fireEvent.change(textarea, { target: { value: "仍在生成" } });
    fireEvent.keyDown(textarea, { key: "Enter", code: "Enter", keyCode: 13 });
    expect(onSend).not.toHaveBeenCalled();

    // 发送与停止复用一个位置：生成中该位置即停止操作。
    expect(screen.queryByRole("button", { name: "Send" })).toBeNull();
    const stop = screen.getByRole("button", { name: "Stop" });
    expect(stop.hasAttribute("disabled")).toBe(false);
    fireEvent.click(stop);
    expect(onStop).toHaveBeenCalledOnce();

    view.rerender(<ChatInput {...props} cancelling />);
    const cancellingStop = screen.getByRole("button", { name: "Stop" });
    expect(cancellingStop.hasAttribute("disabled")).toBe(true);
    expect(
      (screen.getByRole("textbox", { name: "消息内容" }) as HTMLTextAreaElement)
        .placeholder,
    ).toBe("正在停止生成...");
  });

  it("shows the next-run permission mode in the toolbar and stays editable during a Run", async () => {
    const onPermissionModeChange = vi.fn();
    render(
      <ChatInput
        {...createProps({
          agentMode: true,
          loading: true,
          permissionMode: "auto",
          onPermissionModeChange,
        })}
      />,
    );
    const trigger = screen.getByRole("button", { name: "权限模式" });
    expect(trigger.textContent).toContain("自动审批");
    expect(trigger.hasAttribute("disabled")).toBe(false);

    fireEvent.click(trigger);
    fireEvent.click(
      await screen.findByRole("menuitemradio", { name: /完全允许/ }),
    );
    expect(onPermissionModeChange).toHaveBeenCalledWith("full_access");
  });

  it("does not submit during IME composition and submits on desktop Enter afterward", () => {
    const onSend = vi.fn();
    render(<ChatInput {...createProps({ onSend })} />);
    const textarea = screen.getByRole("textbox", { name: "消息内容" });

    fireEvent.change(textarea, { target: { value: "输入中的文字" } });
    fireEvent.compositionStart(textarea);
    fireEvent.keyDown(textarea, {
      key: "Enter",
      code: "Enter",
      keyCode: 229,
      isComposing: true,
    });
    expect(onSend).not.toHaveBeenCalled();

    fireEvent.compositionEnd(textarea);
    fireEvent.keyDown(textarea, { key: "Enter", code: "Enter", keyCode: 13 });

    expect(onSend).toHaveBeenCalledOnce();
    expect(onSend.mock.calls[0]?.[0]).toBe("输入中的文字");
  });

  it("shows the model selector and toolbar tools but hides role in Agent mode", () => {
    const onSend = vi.fn();
    render(<ChatInput {...createProps({ onSend, agentMode: true })} />);
    const textarea = screen.getByRole("textbox", { name: "消息内容" });

    expect(screen.getByLabelText("模型选择")).toBeTruthy();
    expect(screen.queryByLabelText("角色选择")).toBeNull();
    expect(screen.getByRole("button", { name: "添加内容或工具" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "添加搜索结果" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "查看用量" })).toBeNull();
    fireEvent.change(textarea, { target: { value: "只发送文本" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));

    expect(onSend).toHaveBeenCalledOnce();
    expect(onSend.mock.calls[0]?.[0]).toBe("只发送文本");
    expect(onSend.mock.calls[0]?.[1]).toEqual([]);
  });

  it("lists reserved plus-menu tools as disabled while search stays usable", () => {
    render(<ChatInput {...createProps({ agentMode: true })} />);
    fireEvent.click(screen.getByRole("button", { name: "添加内容或工具" }));

    expect(screen.getByRole("menuitem", { name: /上传文件/ })).toHaveProperty(
      "disabled",
      true,
    );
    expect(screen.getByRole("menuitem", { name: /日程工具/ })).toHaveProperty(
      "disabled",
      true,
    );
    expect(screen.getByRole("menuitem", { name: /更多工具/ })).toHaveProperty(
      "disabled",
      true,
    );
    expect(screen.getByRole("menuitem", { name: /搜索作品/ })).toHaveProperty(
      "disabled",
      false,
    );
  });

  it("expands, annotates, and removes a picked media reference in Agent mode", () => {
    const onSend = vi.fn();
    render(<ChatInput {...createProps({ onSend, agentMode: true })} />);

    fireEvent.click(screen.getByRole("button", { name: "添加搜索结果" }));
    const chip = screen.getByRole("button", { name: "引用：千与千寻" });
    expect(chip.getAttribute("aria-expanded")).toBe("false");
    expect(chip.getAttribute("aria-controls")).toBeTruthy();
    expect(chip.closest("li")?.getAttribute("data-reference-expanded")).toBe(
      "false",
    );

    fireEvent.click(chip);
    expect(chip.getAttribute("aria-expanded")).toBe("true");
    expect(chip.closest("li")?.getAttribute("data-reference-expanded")).toBe(
      "true",
    );
    const detail = screen.getByTestId("reference-detail");
    expect(detail.getAttribute("data-reference-mode")).toBe("edit");
    expect(detail.getAttribute("data-reference-id")).toBeTruthy();

    // 评论框是单层边框编辑器，占位文案说明可以留空。
    const comment = screen.getByRole("textbox", { name: "引用评论" });
    expect(comment.getAttribute("placeholder")).toBe("添加评论（可选）...");
    fireEvent.change(comment, { target: { value: "临时评论" } });
    expect(screen.getByTestId("reference-annotation-indicator")).toBeTruthy();
    // 清空评论后指示器实时消失，不会残留空评论。
    fireEvent.change(screen.getByRole("textbox", { name: "引用评论" }), {
      target: { value: "" },
    });
    expect(screen.queryByTestId("reference-annotation-indicator")).toBeNull();
    fireEvent.change(screen.getByRole("textbox", { name: "引用评论" }), {
      target: { value: "这是我喜欢的电影" },
    });
    expect(screen.getByTestId("reference-annotation-indicator")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(onSend).toHaveBeenCalledOnce();
    expect(onSend.mock.calls[0]?.[0]).toBe("");
    const sent = onSend.mock.calls[0]?.[1] as ComposerReference[];
    expect(sent[0]).toMatchObject({
      type: "media",
      target: { kind: "local", media_id: "1" },
      annotation: "这是我喜欢的电影",
    });
    // 发送后引用列表被清空（列表容器常驻，断言无引用项）。
    expect(screen.queryByRole("button", { name: "引用：千与千寻" })).toBeNull();

    // 收起状态下直接移除：移除按钮不触发展开详情。
    fireEvent.click(screen.getByRole("button", { name: "添加搜索结果" }));
    fireEvent.click(screen.getByRole("button", { name: "移除引用：千与千寻" }));
    expect(screen.queryByRole("button", { name: "引用：千与千寻" })).toBeNull();
    expect(screen.queryByTestId("reference-detail")).toBeNull();

    // 详情展开时移除：详情随引用一起关闭。
    fireEvent.click(screen.getByRole("button", { name: "添加搜索结果" }));
    fireEvent.click(screen.getByRole("button", { name: "引用：千与千寻" }));
    expect(screen.getByTestId("reference-detail")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "移除引用：千与千寻" }));
    expect(screen.queryByRole("button", { name: "引用：千与千寻" })).toBeNull();
    expect(screen.queryByTestId("reference-detail")).toBeNull();
  });

  it("collapses the reference detail with the collapse button and keeps the annotation", () => {
    const onSend = vi.fn();
    render(<ChatInput {...createProps({ onSend, agentMode: true })} />);

    fireEvent.click(screen.getByRole("button", { name: "添加搜索结果" }));
    fireEvent.click(screen.getByRole("button", { name: "引用：千与千寻" }));
    fireEvent.change(screen.getByRole("textbox", { name: "引用评论" }), {
      target: { value: "保留的评论" },
    });

    fireEvent.click(screen.getByRole("button", { name: "收起引用详情" }));
    expect(screen.queryByTestId("reference-detail")).toBeNull();
    expect(screen.getByTestId("reference-annotation-indicator")).toBeTruthy();
    expect(
      screen
        .getByRole("button", { name: "引用：千与千寻" })
        .getAttribute("aria-expanded"),
    ).toBe("false");

    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    const sent = onSend.mock.calls[0]?.[1] as ComposerReference[];
    expect(sent[0]?.annotation).toBe("保留的评论");
  });

  it("isolates drafts per identity and Session and restores text with references", () => {
    const first = render(
      <ChatInput {...createProps({ draftScope: "identity:1:session-a" })} />,
    );
    const firstTextarea = screen.getByRole("textbox", { name: "消息内容" });
    fireEvent.change(firstTextarea, { target: { value: "会话 A 的草稿" } });
    fireEvent.click(screen.getByRole("button", { name: "添加搜索结果" }));
    first.unmount();

    const second = render(
      <ChatInput {...createProps({ draftScope: "identity:1:session-a" })} />,
    );
    expect(
      (screen.getByRole("textbox", { name: "消息内容" }) as HTMLTextAreaElement)
        .value,
    ).toBe("会话 A 的草稿");
    expect(screen.getByRole("button", { name: "引用：千与千寻" })).toBeTruthy();
    second.unmount();

    render(
      <ChatInput {...createProps({ draftScope: "identity:1:session-b" })} />,
    );
    expect(
      (screen.getByRole("textbox", { name: "消息内容" }) as HTMLTextAreaElement)
        .value,
    ).toBe("");
    expect(screen.queryByText("千与千寻")).toBeNull();
  });

  it("restores a failed send snapshot without overwriting newer edits", async () => {
    const props = createProps({ draftScope: "identity:1:session-a" });
    const view = render(<ChatInput {...props} />);

    view.rerender(
      <ChatInput
        {...props}
        restoreDraft={{
          token: "restore-1",
          text: "失败前的正文",
          references: [quotedReference],
        }}
      />,
    );
    await waitFor(() =>
      expect(
        (
          screen.getByRole("textbox", {
            name: "消息内容",
          }) as HTMLTextAreaElement
        ).value,
      ).toBe("失败前的正文"),
    );
    expect(screen.getByRole("button", { name: "引用：千与千寻" })).toBeTruthy();

    fireEvent.change(screen.getByRole("textbox", { name: "消息内容" }), {
      target: { value: "用户较新的编辑" },
    });
    view.rerender(
      <ChatInput
        {...props}
        restoreDraft={{ token: "restore-2", text: "旧快照", references: [] }}
      />,
    );
    expect(
      (screen.getByRole("textbox", { name: "消息内容" }) as HTMLTextAreaElement)
        .value,
    ).toBe("用户较新的编辑");
  });

  it("keeps search, usage, and send available when optional connection tools disappear", () => {
    const props = createProps({ connectionStatus: "connected" });
    const view = render(<ChatInput {...props} />);
    const textarea = screen.getByRole("textbox", { name: "消息内容" });

    fireEvent.change(textarea, { target: { value: "保留的问题" } });
    expect(screen.getByText("MCP")).toBeTruthy();
    expect(screen.getByRole("button", { name: "更多聊天工具" })).toBeTruthy();

    view.rerender(<ChatInput {...props} connectionStatus={undefined} />);

    expect(screen.queryByText("MCP")).toBeNull();
    expect(screen.queryByRole("button", { name: "更多聊天工具" })).toBeNull();
    expect(screen.getByRole("button", { name: "添加搜索结果" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "查看用量" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Send" })).toBeTruthy();
    expect((textarea as HTMLTextAreaElement).value).toBe("保留的问题");
  });

  it("renders the top slot above the composer and pauses sending", () => {
    const onSend = vi.fn();
    const onStop = vi.fn();
    const props = createProps({
      onSend,
      onStop,
      sendPaused: true,
      topSlot: <div data-testid="ask-user-slot">等待你的回答</div>,
    });
    const view = render(<ChatInput {...props} />);
    const slot = screen.getByTestId("ask-user-slot");
    const card = screen.getByTestId("composer-card");

    // The slot is wrapped by ComposerTopSlot (.topSlot > .topSlotContent) so it
    // stays mounted long enough to animate collapsed; assert the wrapper sits
    // immediately above the composer card instead of requiring a flat parent.
    const slotWrapper = card.previousElementSibling;
    expect(slotWrapper).not.toBeNull();
    expect(slotWrapper).not.toBe(slot);
    expect(slotWrapper?.contains(slot)).toBe(true);

    const textarea = screen.getByRole("textbox", { name: "消息内容" });
    fireEvent.change(textarea, { target: { value: "待发送草稿" } });
    fireEvent.keyDown(textarea, { key: "Enter", code: "Enter", keyCode: 13 });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));

    expect(onSend).not.toHaveBeenCalled();
    expect((textarea as HTMLTextAreaElement).value).toBe("待发送草稿");

    view.rerender(<ChatInput {...props} loading />);
    expect(
      screen.getByRole("button", { name: "Stop" }).hasAttribute("disabled"),
    ).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(onStop).toHaveBeenCalledOnce();
  });

  it("keeps the web retrieval toggle in agent mode and reports the next Run intent", () => {
    const onCheckedChange = vi.fn();
    const webRetrieval = {
      available: true,
      checked: false,
      onCheckedChange,
      currentRun: null,
    };
    const props = createProps({ agentMode: true, webRetrieval });
    const view = render(<ChatInput {...props} />);

    expect(
      screen.queryByRole("button", { name: "网页检索" }),
    ).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "网页检索" }));
    expect(onCheckedChange).toHaveBeenCalledWith(true);

    view.rerender(
      <ChatInput {...props} webRetrieval={{ ...webRetrieval, checked: true }} />,
    );
    expect(
      screen
        .getByRole("button", { name: "网页检索" })
        .getAttribute("aria-pressed"),
    ).toBe("true");

    view.rerender(
      <ChatInput {...createProps({ agentMode: false, webRetrieval })} />,
    );
    expect(screen.queryByRole("button", { name: "网页检索" })).toBeNull();
  });

  it("disables the toggle and explains why when the deployment refuses paid retrieval", () => {
    const props = createProps({
      agentMode: true,
      webRetrieval: {
        available: false,
        unavailableReason: "部署未开启网页检索",
        checked: false,
        onCheckedChange: vi.fn(),
      },
    });
    render(<ChatInput {...props} />);

    const toggle = screen.getByRole("button", {
      name: "网页检索",
    }) as HTMLButtonElement;
    expect(toggle.disabled).toBe(true);
    expect(toggle.title).toBe("部署未开启网页检索");
  });

  it("routes an unconfigured web retrieval chip to settings instead of toggling", () => {
    const onCheckedChange = vi.fn();
    const onConfigure = vi.fn();
    const props = createProps({
      agentMode: true,
      webRetrieval: {
        available: false,
        unavailableReason: "网页检索尚未配置",
        unconfigured: true,
        onConfigure,
        checked: false,
        onCheckedChange,
      },
    });
    render(<ChatInput {...props} />);

    const chip = screen.getByRole("button", { name: "网页检索" });
    expect((chip as HTMLButtonElement).disabled).toBe(false);
    expect(chip.title).toBe("尚未配置网页检索，点击前往设置");
    fireEvent.click(chip);
    expect(onConfigure).toHaveBeenCalledOnce();
    expect(onCheckedChange).not.toHaveBeenCalled();
  });

  it("shows the current Run's web retrieval state read-only", () => {
    const props = createProps({
      agentMode: true,
      webRetrieval: {
        available: true,
        checked: true,
        onCheckedChange: vi.fn(),
        currentRun: { allowed: true, calledCount: 0 },
      },
    });
    const view = render(<ChatInput {...props} />);

    expect(screen.getByTestId("web-retrieval-run-state").textContent).toBe(
      "已允许",
    );

    view.rerender(
      <ChatInput
        {...props}
        webRetrieval={{
          ...props.webRetrieval!,
          currentRun: { allowed: true, calledCount: 2 },
        }}
      />,
    );
    expect(screen.getByTestId("web-retrieval-run-state").textContent).toBe(
      "已调用 2 次",
    );

    view.rerender(
      <ChatInput
        {...props}
        webRetrieval={{ ...props.webRetrieval!, currentRun: null }}
      />,
    );
    expect(screen.queryByTestId("web-retrieval-run-state")).toBeNull();
  });
});
