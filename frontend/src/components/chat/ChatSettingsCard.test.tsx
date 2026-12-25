import { fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import {
  CHAT_SETTINGS_CARD_BLOCKS_COMPOSER,
  ChatSettingsCard,
} from "./ChatSettingsCard";

function DraftProbe() {
  const [value, setValue] = useState("浅色");
  return (
    <input
      aria-label="外观草稿"
      data-testid="draft-input"
      value={value}
      onChange={(event) => setValue(event.target.value)}
    />
  );
}

describe("ChatSettingsCard", () => {
  it("声明非阻塞契约且渲染标题、状态徽标、差异摘要、帮助与操作槽", () => {
    expect(CHAT_SETTINGS_CARD_BLOCKS_COMPOSER).toBe(false);
    const onRequestAiEdit = vi.fn();
    const onUndo = vi.fn();
    const onCancel = vi.fn();
    const onConfirmApply = vi.fn();

    render(
      <ChatSettingsCard
        cardId="card-1"
        targetId="general.appearance"
        title="外观设置"
        status="ai_editing"
        helpSlot={<button type="button">帮助</button>}
        diffSummary={<span>外观：浅色 → 深色</span>}
        onRequestAiEdit={onRequestAiEdit}
        onUndo={onUndo}
        onCancel={onCancel}
        onConfirmApply={onConfirmApply}
      >
        <p>控件内容</p>
      </ChatSettingsCard>,
    );

    const card = screen.getByTestId("chat-settings-card");
    expect(card.getAttribute("data-blocks-composer")).toBe("false");
    expect(card.getAttribute("data-status")).toBe("ai_editing");
    expect(card.getAttribute("data-readonly")).toBe("false");
    expect(screen.getByTestId("chat-settings-status").textContent).toBe(
      "AI 调整中 · 尚未应用",
    );
    expect(screen.getByTestId("chat-settings-diff").textContent).toContain(
      "外观：浅色 → 深色",
    );
    expect(screen.getByRole("button", { name: "帮助" })).toBeTruthy();

    fireEvent.click(screen.getByTestId("chat-settings-request-ai-edit"));
    fireEvent.click(screen.getByTestId("chat-settings-undo"));
    fireEvent.click(screen.getByTestId("chat-settings-cancel"));
    fireEvent.click(screen.getByTestId("chat-settings-confirm-apply"));
    expect(onRequestAiEdit).toHaveBeenCalledTimes(1);
    expect(onUndo).toHaveBeenCalledTimes(1);
    expect(onCancel).toHaveBeenCalledTimes(1);
    expect(onConfirmApply).toHaveBeenCalledTimes(1);
  });

  it("手动状态展示「手动」徽标", () => {
    render(
      <ChatSettingsCard
        cardId="card-manual"
        targetId="general.appearance"
        title="外观设置"
      >
        <p>手动控件</p>
      </ChatSettingsCard>,
    );
    expect(screen.getByTestId("chat-settings-status").textContent).toBe("手动");
  });

  it("收起与展开不卸载子组件，草稿输入状态完整保留", () => {
    render(
      <ChatSettingsCard
        cardId="card-draft"
        targetId="general.appearance"
        title="外观设置"
        onConfirmApply={vi.fn()}
      >
        <DraftProbe />
      </ChatSettingsCard>,
    );

    const input = screen.getByTestId("draft-input") as HTMLInputElement;
    fireEvent.change(input, { target: { value: "深色草稿" } });
    expect(input.value).toBe("深色草稿");

    const toggle = screen.getByTestId("chat-settings-collapse-toggle");
    fireEvent.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(screen.getByTestId("chat-settings-collapsed-hint")).toBeTruthy();
    expect(screen.queryByTestId("chat-settings-confirm-apply")).toBeNull();

    // Still mounted in the DOM (hidden), never unmounted.
    expect(
      (screen.getByTestId("draft-input") as HTMLInputElement).value,
    ).toBe("深色草稿");

    fireEvent.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(
      (screen.getByTestId("draft-input") as HTMLInputElement).value,
    ).toBe("深色草稿");
    expect(screen.getByTestId("chat-settings-confirm-apply")).toBeTruthy();
  });

  it("历史只读态强制「历史只读」徽标且不渲染任何交互按钮", () => {
    const onRequestAiEdit = vi.fn();
    const onUndo = vi.fn();
    const onCancel = vi.fn();
    const onConfirmApply = vi.fn();

    render(
      <ChatSettingsCard
        cardId="card-history"
        targetId="general.appearance"
        title="外观设置"
        status="ai_editing"
        readOnly
        defaultCollapsed
        helpSlot={<button type="button">帮助</button>}
        readOnlySummary={<p>已保存为深色</p>}
        onRequestAiEdit={onRequestAiEdit}
        onUndo={onUndo}
        onCancel={onCancel}
        onConfirmApply={onConfirmApply}
        actions={<button type="button">自定义操作</button>}
      >
        <DraftProbe />
      </ChatSettingsCard>,
    );

    const card = screen.getByTestId("chat-settings-card");
    expect(card.getAttribute("data-readonly")).toBe("true");
    expect(card.getAttribute("data-status")).toBe("read_only");
    expect(card.getAttribute("data-collapsed")).toBe("false");
    expect(screen.getByTestId("chat-settings-status").textContent).toBe(
      "历史只读",
    );
    expect(screen.getByText("已保存为深色")).toBeTruthy();
    expect(screen.getByTestId("chat-settings-readonly-note")).toBeTruthy();
    expect(screen.queryAllByRole("button")).toHaveLength(0);
    expect(onRequestAiEdit).not.toHaveBeenCalled();
    expect(onUndo).not.toHaveBeenCalled();
    expect(onCancel).not.toHaveBeenCalled();
    expect(onConfirmApply).not.toHaveBeenCalled();
  });
});
