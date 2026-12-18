import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ComponentProps } from "react";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { GENUI_COMPOSE_PROMPT } from "@/components/genui/prompt";
import GenuiAnswerParts from "@/components/genui/GenuiParts";
import RichParts from "@/components/rich/RichParts";
import { resetGenuiPreferences } from "@/components/rich/preferences";
import { ChatInput } from "./ChatInput";
import {
  consumeQueuedComposerReferences,
  queueComposerReference,
} from "./composerReferenceQueue";
import type { ComposerReference } from "./references";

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
  default: ({ onSelect }: { onSelect: (item: Record<string, unknown>) => void }) => (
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

function uiSelectionReference(
  id: string,
  values: string[],
): ComposerReference {
  return {
    id,
    type: "ui_selection",
    target: {
      message_id: "entry-assistant",
      revision_id: "rev-assistant",
      block_index: 0,
      control_id: "genre",
      values,
    },
    title: "题材",
    subtitle: values.includes("scifi") ? "科幻" : "悬疑",
  };
}

function chips(): HTMLElement[] {
  return Array.from(
    screen.getByTestId("reference-chip-list").querySelectorAll(
      'li[data-reference-type="ui_selection"]',
    ),
  );
}

describe("ChatInput interactive-card selections", () => {
  beforeEach(() => {
    window.sessionStorage.clear();
    resetGenuiPreferences();
    consumeQueuedComposerReferences();
  });

  it("shows the ui_selection chip and sends it with the message", () => {
    const onSend = vi.fn();
    render(<ChatInput {...createProps({ onSend })} />);

    act(() => {
      queueComposerReference(uiSelectionReference("ref-ui-1", ["scifi"]));
    });

    expect(chips()).toHaveLength(1);
    const chip = chips()[0];
    expect(chip.getAttribute("data-reference-type")).toBe("ui_selection");
    // 芯片标题是控件名，详情区显示已选值（新引用会自动展开）。
    expect(screen.getByTestId("reference-chip-list").textContent).toContain(
      "题材",
    );
    expect(screen.getByText("科幻")).toBeTruthy();

    fireEvent.change(screen.getByRole("textbox", { name: "消息内容" }), {
      target: { value: "就用这个" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));

    expect(onSend).toHaveBeenCalledOnce();
    const sent = onSend.mock.calls[0]?.[1] as ComposerReference[];
    expect(sent).toHaveLength(1);
    expect(sent[0]).toMatchObject({
      type: "ui_selection",
      target: {
        message_id: "entry-assistant",
        block_index: 0,
        control_id: "genre",
        values: ["scifi"],
      },
    });
  });

  it("replaces a stale value from the same control instead of stacking chips", () => {
    render(<ChatInput {...createProps()} />);

    act(() => {
      queueComposerReference(uiSelectionReference("ref-ui-1", ["scifi"]));
      queueComposerReference(uiSelectionReference("ref-ui-2", ["mystery"]));
    });

    expect(chips()).toHaveLength(1);
    expect(screen.getByText("悬疑")).toBeTruthy();
    expect(screen.queryByText("科幻")).toBeNull();
  });

  it("prefills the interactive-card prompt from the add menu without sending", async () => {
    const onSend = vi.fn();
    const props = createProps({ onSend, agentMode: true });
    render(<ChatInput {...props} />);

    fireEvent.click(screen.getByRole("button", { name: "添加搜索结果" }));
    fireEvent.click(screen.getByRole("button", { name: "添加内容或工具" }));

    const menuItem = await screen.findByTestId("genui-compose-draft-menu");
    fireEvent.click(menuItem);

    await waitFor(() => {
      expect(
        (screen.getByRole("textbox", { name: "消息内容" }) as HTMLTextAreaElement)
          .value,
      ).toBe(GENUI_COMPOSE_PROMPT);
    });
    expect(onSend).not.toHaveBeenCalled();
    // 预填只写草稿，不覆盖已加入的引用。
    expect(chips()).toHaveLength(0);
    expect(screen.getByTestId("reference-chip-list").children).toHaveLength(1);
  });

  it("revokes a stale chip when the same control is staged with an empty selection", () => {
    render(<ChatInput {...createProps()} />);

    act(() => {
      queueComposerReference(uiSelectionReference("ref-ui-1", ["scifi"]));
    });
    expect(chips()).toHaveLength(1);

    act(() => {
      queueComposerReference(uiSelectionReference("ref-ui-2", []));
    });
    expect(chips()).toHaveLength(0);
  });
});

const V1_REVOKE_SPEC = {
  specVersion: 1,
  root: {
    type: "Stack",
    children: [
      {
        type: "DatePicker",
        id: "day",
        label: "观影日期",
      },
      {
        type: "Button",
        label: "加入输入框",
        action: "addSelectionToComposer",
        sources: ["day"],
      },
    ],
  },
};
const V1_REVOKE_LINE = `:::otaku-ui-v1 ${JSON.stringify(V1_REVOKE_SPEC)}`;

const V2_REVOKE_SPEC = {
  specVersion: 2,
  root: {
    type: "Stack",
    children: [
      {
        type: "ChoiceGroup",
        id: "genre",
        label: "题材",
        multiple: false,
        options: [
          { value: "mystery", label: "悬疑" },
          { value: "scifi", label: "科幻" },
        ],
      },
      {
        type: "Button",
        label: "加入输入框",
        action: "addSelectionToComposer",
        sources: ["genre"],
      },
    ],
  },
};
const V2_REVOKE_LINE = `:::otaku-ui-v2 ${JSON.stringify(V2_REVOKE_SPEC)}`;

function activeUiChips(): HTMLElement[] {
  return Array.from(
    screen
      .getByTestId("reference-chip-list")
      .querySelectorAll<HTMLElement>('li[data-reference-type="ui_selection"]'),
  );
}

describe("GenUI empty-selection revocation integration with ChatInput", () => {
  it("v1: empty click is a no-op; clearing a selection revokes its chip and is never sent", () => {
    const onSend = vi.fn();
    render(
      <>
        <GenuiAnswerParts
          messageId="entry-v1"
          revisionId="rev-v1"
          content={V1_REVOKE_LINE}
          enabled
          streaming={false}
          interactive
          available
        />
        <ChatInput {...createProps({ onSend })} />
      </>,
    );
    const card = screen.getByTestId("genui-block");
    const add = within(card).getByTestId("genui-add-to-draft") as HTMLButtonElement;
    expect(add.disabled).toBe(false);

    // No selection yet: clicking add queues only empty revocation refs, no chip.
    fireEvent.click(add);
    expect(activeUiChips()).toHaveLength(0);
    expect(onSend).not.toHaveBeenCalled();

    const date = within(card).getByTestId("genui-date-input") as HTMLInputElement;
    fireEvent.change(date, { target: { value: "2027-01-12" } });
    fireEvent.click(add);
    expect(activeUiChips()).toHaveLength(1);
    expect(screen.getByTestId("reference-chip-list").textContent).toContain("观影日期");

    fireEvent.change(date, { target: { value: "" } });
    expect(add.disabled).toBe(false);
    fireEvent.click(add);
    expect(activeUiChips()).toHaveLength(0);

    fireEvent.change(screen.getByRole("textbox", { name: "消息内容" }), {
      target: { value: "只发正文" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(onSend).toHaveBeenCalledOnce();
    const sent = onSend.mock.calls[0]?.[1] as ComposerReference[];
    expect(sent).toEqual([]);
    expect(sent.some((item) => item.type === "ui_selection" && item.target.values.length === 0)).toBe(
      false,
    );
  });

  it("v2: clearing a single-choice option revokes its chip; no empty ui_selection is sent", () => {
    const onSend = vi.fn();
    render(
      <>
        <RichParts
          messageId="entry-v2"
          revisionId="rev-v2"
          content={V2_REVOKE_LINE}
          enabled
          streaming={false}
          interactive
          available
        />
        <ChatInput {...createProps({ onSend })} />
      </>,
    );
    const card = screen.getByTestId("rich-block");
    const add = within(card).getByTestId("rich-add-to-composer") as HTMLButtonElement;
    expect(add.disabled).toBe(false);

    fireEvent.click(add);
    expect(activeUiChips()).toHaveLength(0);

    const scifi = within(card).getByRole("radio", { name: "科幻" });
    fireEvent.click(scifi);
    expect(scifi.getAttribute("aria-checked")).toBe("true");
    fireEvent.click(add);
    expect(activeUiChips()).toHaveLength(1);
    expect(screen.getByTestId("reference-detail").textContent).toContain("科幻");

    // Single-choice allows deselecting the chosen option back to [].
    fireEvent.click(scifi);
    expect(scifi.getAttribute("aria-checked")).toBe("false");
    expect(add.disabled).toBe(false);
    fireEvent.click(add);
    expect(activeUiChips()).toHaveLength(0);

    fireEvent.change(screen.getByRole("textbox", { name: "消息内容" }), {
      target: { value: "正文" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(onSend).toHaveBeenCalledOnce();
    const sent = onSend.mock.calls[0]?.[1] as ComposerReference[];
    expect(sent).toEqual([]);
  });
});
