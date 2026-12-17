import { fireEvent, render, screen } from "@testing-library/react";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";

import type { PendingQuestion } from "@/services/agent/client";

import { AskUserPanel } from "./AskUserPanel";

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

const choiceQuestion: PendingQuestion = {
  question_id: "question-1",
  kind: "choice",
  question: "要使用哪个模型回答？",
  options: [
    { option_id: "option-fast", label: "快速模型" },
    { option_id: "option-precise", label: "精确模型" },
  ],
  expires_at: "2026-11-21T00:30:00Z",
};

const textQuestion: PendingQuestion = {
  question_id: "question-2",
  kind: "text",
  question: "请输入作品名称",
  options: [],
  expires_at: "2026-11-21T00:30:00Z",
};

describe("AskUserPanel", () => {
  it("submits the selected whole-row choice", () => {
    const onSubmit = vi.fn();
    render(<AskUserPanel question={choiceQuestion} onSubmit={onSubmit} />);

    expect(screen.getByTestId("ask-user-card")).toBeTruthy();
    expect(screen.getByText("要使用哪个模型回答？")).toBeTruthy();

    const submit = screen.getByRole("button", { name: "继续" });
    expect(submit.hasAttribute("disabled")).toBe(true);

    const precise = screen.getByRole("radio", { name: "精确模型" });
    fireEvent.click(precise);
    expect(precise.getAttribute("aria-checked")).toBe("true");
    expect(submit.hasAttribute("disabled")).toBe(false);
    fireEvent.click(submit);

    expect(onSubmit).toHaveBeenCalledWith([
      {
        question_id: "question-1",
        kind: "choice",
        option_id: "option-precise",
      },
    ]);
  });

  it("submits trimmed text and keeps it after a failure", () => {
    const onSubmit = vi.fn();
    const { rerender } = render(
      <AskUserPanel question={textQuestion} onSubmit={onSubmit} />,
    );

    const textarea = screen.getByRole("textbox", { name: "回答内容" });
    fireEvent.change(textarea, { target: { value: "  千与千寻  " } });
    fireEvent.click(screen.getByRole("button", { name: "继续" }));

    expect(onSubmit).toHaveBeenCalledWith([
      {
        question_id: "question-2",
        kind: "text",
        text: "千与千寻",
      },
    ]);

    rerender(
      <AskUserPanel
        question={textQuestion}
        onSubmit={onSubmit}
        error="回答提交失败，请重试。"
      />,
    );

    expect(screen.getByRole("alert").textContent).toContain(
      "回答提交失败，请重试。",
    );
    expect(
      (screen.getByRole("textbox", { name: "回答内容" }) as HTMLTextAreaElement)
        .value,
    ).toBe("  千与千寻  ");
  });

  it("disables options and submit while submitting", () => {
    render(
      <AskUserPanel question={choiceQuestion} onSubmit={vi.fn()} submitting />,
    );

    expect(
      screen.getByRole("radio", { name: "快速模型" }).hasAttribute("disabled"),
    ).toBe(true);
    const submit = screen.getByTestId("ask-user-submit");
    expect(submit.hasAttribute("disabled")).toBe(true);
  });
});
