import React from "react";
import { render, screen } from "@testing-library/react";
import { fireEvent } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { MediaAssistResultPanel } from "./MediaAssistResultPanel";

function renderPanel(
  overrides: Partial<React.ComponentProps<typeof MediaAssistResultPanel>> = {},
) {
  const props = {
    title: "作品点评",
    status: "success" as const,
    errorMessage: null,
    onRetry: vi.fn(),
    onClose: vi.fn(),
    children: <p>点评内容</p>,
    ...overrides,
  };
  render(<MediaAssistResultPanel {...props} />);
  return props;
}

describe("MediaAssistResultPanel", () => {
  it("shows a labelled loading state", () => {
    renderPanel({ status: "loading", children: null });

    const panel = screen.getByRole("region", { name: "作品点评" });
    expect(panel).toBeTruthy();
    expect(screen.getByRole("status").textContent).toContain("正在生成");
    expect(screen.queryByText("点评内容")).toBeNull();
  });

  it("shows the error copy and retries on demand", () => {
    const props = renderPanel({
      status: "error",
      errorMessage: "模型响应超时，请重试。",
      children: null,
    });

    expect(screen.getByRole("alert").textContent).toContain("模型响应超时");
    fireEvent.click(screen.getByRole("button", { name: /重\s*试/ }));
    expect(props.onRetry).toHaveBeenCalledTimes(1);
  });

  it("renders success content and closes from the header button", () => {
    const props = renderPanel();

    expect(screen.getByText("点评内容")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "关闭作品点评" }));
    expect(props.onClose).toHaveBeenCalledTimes(1);
  });
});
