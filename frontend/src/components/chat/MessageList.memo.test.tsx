import { render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import MessageList from "./MessageList";
import type { Message } from "@/stores/useChatStore";

// Render-counter stands in for the expensive assistant renderer so the test can
// observe exactly which transcript rows got re-rendered after a state update.
const renderer = vi.hoisted(() => ({ calls: 0 }));

vi.mock("./AgentMessageRenderer", () => ({
  deriveStatus: () => "done",
  default: (props: {
    children?: ReactNode;
    runId?: string | null;
    terminalStatus?: string | null;
  }) => {
    renderer.calls += 1;
    return (
      <div
        data-testid={`renderer-${props.runId ?? "none"}`}
        data-terminal={props.terminalStatus ?? "none"}
      >
        {props.children}
      </div>
    );
  },
}));

function makeMessage(
  overrides: Partial<Message> & Pick<Message, "id">,
): Message {
  const { id, ...rest } = overrides;
  return {
    role: "assistant",
    content: "",
    createdAt: new Date("2026-01-01T00:00:00Z"),
    ...rest,
    id,
  } as Message;
}

const onQuoteReference = () => {};

function renderMessages(messages: Message[], loading = false) {
  const result = render(
    <MessageList
      messages={messages}
      loading={loading}
      onQuoteReference={onQuoteReference}
    />,
  );
  const rerender = (next: Message[], nextLoading = loading) =>
    result.rerender(
      <MessageList
        messages={next}
        loading={nextLoading}
        onQuoteReference={onQuoteReference}
      />,
    );
  return { ...result, rerender };
}

describe("MessageList memoized transcript rows", () => {
  beforeEach(() => {
    renderer.calls = 0;
  });

  const user1 = makeMessage({ id: "u1", role: "user", content: "旧问题" });
  const historyAssistant = makeMessage({
    id: "a1",
    content: "历史回答",
    runId: "run-a1",
  });
  const user2 = makeMessage({ id: "u2", role: "user", content: "追问" });
  const streamingAssistant = makeMessage({
    id: "a2",
    content: "流式片段 1",
    runId: "run-a2",
  });

  it("leaves unchanged history rows mounted during a streaming delta", () => {
    const history = [user1, historyAssistant, user2, streamingAssistant];
    const { rerender } = renderMessages(history, true);
    const callsAfterMount = renderer.calls;
    expect(callsAfterMount).toBe(2);

    rerender(
      [
        user1,
        historyAssistant,
        user2,
        { ...streamingAssistant, content: "流式片段 1 + 片段 2" },
      ],
      true,
    );

    // Only the active assistant row re-rendered; history assistant stayed put.
    expect(renderer.calls).toBe(callsAfterMount + 1);
    expect(screen.getByTestId("renderer-run-a2").textContent).toBe(
      "流式片段 1 + 片段 2",
    );
    expect(screen.getByTestId("renderer-run-a1").textContent).toBe("历史回答");
  });

  it("still re-renders history rows whose content changes", () => {
    const history = [user1, historyAssistant, user2, streamingAssistant];
    const { rerender } = renderMessages(history, true);

    rerender(
      [
        user1,
        { ...historyAssistant, content: "历史回答（已修订）" },
        user2,
        streamingAssistant,
      ],
      true,
    );

    expect(screen.getByTestId("renderer-run-a1").textContent).toBe(
      "历史回答（已修订）",
    );
    expect(screen.queryByText("历史回答", { exact: true })).toBeNull();
  });

  it("still propagates terminal status updates to history rows", () => {
    const history = [user1, historyAssistant, user2, streamingAssistant];
    const { rerender } = renderMessages(history, true);
    expect(screen.getByTestId("renderer-run-a1").dataset.terminal).toBe("none");

    rerender(
      [
        user1,
        { ...historyAssistant, activityTerminalStatus: "failed" },
        user2,
        streamingAssistant,
      ],
      true,
    );

    expect(screen.getByTestId("renderer-run-a1").dataset.terminal).toBe(
      "failed",
    );
  });
});
