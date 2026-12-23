import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { Message } from "@/stores/useChatStore";
import MessageList from "./MessageList";
import { GENUI_LINE_PREFIX } from "@/components/genui/schema";
import { clearGenuiAnswerSelections } from "@/components/genui/cardState";

vi.mock("@/services/media/detailController", () => ({
  openMediaDetail: vi.fn(),
}));

const SPEC = {
  specVersion: 1,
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

const BLOCK_LINE = `${GENUI_LINE_PREFIX}${JSON.stringify(SPEC)}`;

function assistantMessage(overrides: Partial<Message> = {}): Message {
  return {
    id: "assistant-1",
    role: "assistant",
    content: `先选一个题材。\n${BLOCK_LINE}\n选好后告诉我。`,
    createdAt: null,
    entryId: "entry-assistant",
    sourceVersion: "rev-assistant",
    ...overrides,
  } as Message;
}

function renderList(
  messages: Message[],
  extra: {
    onComposeGenuiDraft?: () => void;
    activeRun?: unknown;
    genuiAvailable?: boolean;
  } = {},
) {
  return render(
    <MessageList
      messages={messages}
      loading={false}
      onQuoteReference={() => {}}
      onComposeGenuiDraft={extra.onComposeGenuiDraft}
      activeRun={extra.activeRun as never}
      genuiAvailable={extra.genuiAvailable}
    />,
  );
}

beforeEach(() => {
  clearGenuiAnswerSelections("assistant-1");
});

describe("MessageList interactive-card integration", () => {
  it("renders a card only for answers flagged as UI-capable", () => {
    const flagged = renderList([
      assistantMessage({ interactiveUi: 1 }),
    ]);
    expect(screen.getAllByTestId("genui-block")).toHaveLength(1);
    expect(screen.getByText("先选一个题材。")).toBeTruthy();
    flagged.unmount();

    renderList([assistantMessage()]);
    expect(screen.queryAllByTestId("genui-block")).toHaveLength(0);
    expect(screen.queryByText(/:::otaku-ui-v1/)).toBeNull();
    expect(screen.getByText("（这张富内容卡片无法显示）")).toBeTruthy();
  });

  it("degrades an invalid block in a flagged answer to a readable prompt", () => {
    renderList([
      assistantMessage({
        interactiveUi: 1,
        content: `先选一个题材。\n${GENUI_LINE_PREFIX}{"specVersion":1,}\n选好后告诉我。`,
      }),
    ]);
    expect(screen.getAllByTestId("genui-fallback")).toHaveLength(1);
    expect(screen.getByText("选好后告诉我。")).toBeTruthy();
  });

  it("keeps the card visible but read-only after a failed Run", () => {
    renderList([assistantMessage({ interactiveUi: 1, runId: "run-1" })], {
      activeRun: {
        runId: "run-1",
        lastSequence: 9,
        durable: true,
        phase: "failed",
        terminalStatus: "failed",
      },
    });
    const options = screen.getAllByTestId("genui-choice-option");
    expect(options.length).toBeGreaterThan(0);
    for (const option of options) {
      expect((option as HTMLButtonElement).disabled).toBe(true);
    }
  });

  it("offers the interactive-card entry from the empty state without sending", () => {
    const onComposeGenuiDraft = vi.fn();
    renderList([], { onComposeGenuiDraft });
    fireEvent.click(screen.getByTestId("genui-compose-draft"));
    expect(onComposeGenuiDraft).toHaveBeenCalledOnce();
    expect(screen.getByTestId("chat-welcome-stage")).toBeTruthy();
  });

  it("lets starter cards prefill the composer draft without sending and cycles hero mood", () => {
    const onPrefillDraft = vi.fn();
    const { container } = render(
      <MessageList
        messages={[]}
        loading={false}
        onComposeGenuiDraft={vi.fn()}
        onPrefillDraft={onPrefillDraft}
      />,
    );

    const heroButton = screen.getByTestId("welcome-hero-mascot");
    expect(heroButton.querySelector("[data-neko-action='07']")).not.toBeNull();
    fireEvent.click(heroButton);
    expect(heroButton.querySelector("[data-neko-action='01']")).not.toBeNull();

    fireEvent.click(screen.getByTestId("welcome-starter-lookup"));
    expect(onPrefillDraft).toHaveBeenCalledOnce();
    expect(container.querySelectorAll("clipPath").length).toBeGreaterThanOrEqual(5);
  });

  it("degrades historical v1 answers when the current model has no GenUI capability", () => {
    const { container } = renderList([assistantMessage({ interactiveUi: 1 })], {
      genuiAvailable: false,
    });
    expect(screen.queryAllByTestId("genui-block")).toHaveLength(0);
    const projections = screen.getAllByTestId("genui-text-projection");
    expect(projections).toHaveLength(1);
    for (const label of ["题材", "悬疑", "科幻", "加入输入框"]) {
      expect(projections[0].textContent).toContain(label);
    }
    expect(screen.getByText("先选一个题材。")).toBeTruthy();
    expect(screen.getByText("选好后告诉我。")).toBeTruthy();
    expect(container.textContent).not.toContain(":::otaku-ui");
    expect(container.textContent).not.toContain("specVersion");
  });
});
