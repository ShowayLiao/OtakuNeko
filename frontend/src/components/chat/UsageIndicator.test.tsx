import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { UsageIndicator } from "./UsageIndicator";

const openUsagePopover = (
  usage?: Parameters<typeof UsageIndicator>[0]["usage"],
) => {
  const view = render(<UsageIndicator usage={usage} />);
  fireEvent.click(screen.getByRole("button", { name: "查看用量" }));
  return view;
};

describe("UsageIndicator", () => {
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
  it("opens an accessible usage popover with genuine zero values", async () => {
    openUsagePopover({
      inputTokens: 0,
      outputTokens: 0,
      contextTokens: 0,
      contextLimit: 100,
    });

    expect(
      await screen.findByRole("heading", { name: "用量与上下文" }),
    ).toBeTruthy();
    expect(screen.getByRole("button", { name: "查看用量" })).toBeTruthy();
    expect(screen.getByText("输入 Token").nextElementSibling?.textContent).toBe(
      "0",
    );
    expect(screen.getByText("输出 Token").nextElementSibling?.textContent).toBe(
      "0",
    );
    expect(screen.getByText("上下文").nextElementSibling?.textContent).toBe(
      "0 / 100",
    );
    expect(
      screen
        .getByRole("progressbar", { name: "上下文用量" })
        .getAttribute("aria-valuenow"),
    ).toBe("0");
  });

  it("keeps partial token and context data unknown instead of filling zeroes", async () => {
    openUsagePopover({ inputTokens: 42, contextTokens: 12 });

    await screen.findByRole("heading", { name: "用量与上下文" });
    expect(screen.getByText("输入 Token").nextElementSibling?.textContent).toBe(
      "42",
    );
    expect(screen.getByText("输出 Token").nextElementSibling?.textContent).toBe(
      "待接入",
    );
    expect(screen.getByText("上下文").nextElementSibling?.textContent).toBe(
      "待接入",
    );
    expect(
      screen.queryByRole("progressbar", { name: "上下文用量" }),
    ).toBeNull();
  });

  it("treats negative, fractional, and non-finite token counts as unknown", async () => {
    openUsagePopover({
      inputTokens: -1,
      outputTokens: 2.5,
      contextTokens: Number.POSITIVE_INFINITY,
      contextLimit: 1024,
    });

    await screen.findByRole("heading", { name: "用量与上下文" });
    expect(screen.getByText("输入 Token").nextElementSibling?.textContent).toBe(
      "待接入",
    );
    expect(screen.getByText("输出 Token").nextElementSibling?.textContent).toBe(
      "待接入",
    );
    expect(screen.getByText("上下文").nextElementSibling?.textContent).toBe(
      "待接入",
    );
    expect(
      screen.queryByRole("progressbar", { name: "上下文用量" }),
    ).toBeNull();
  });

  it("shows the actual context ratio when both counts are valid", async () => {
    openUsagePopover({
      inputTokens: 120,
      outputTokens: 34,
      contextTokens: 250,
      contextLimit: 1000,
    });

    await screen.findByRole("heading", { name: "用量与上下文" });
    expect(screen.getByText("上下文").nextElementSibling?.textContent).toBe(
      "250 / 1000",
    );
    expect(screen.getByText("25%")).toBeTruthy();
    expect(
      screen
        .getByRole("progressbar", { name: "上下文用量" })
        .getAttribute("aria-valuenow"),
    ).toBe("25");
  });

  it("displays over-capacity usage while capping only the progress bar", async () => {
    openUsagePopover({ contextTokens: 1250, contextLimit: 1000 });

    await screen.findByRole("heading", { name: "用量与上下文" });
    expect(screen.getByText("上下文").nextElementSibling?.textContent).toBe(
      "1250 / 1000",
    );
    expect(screen.getByText("125%")).toBeTruthy();
    expect(
      screen
        .getByRole("progressbar", { name: "上下文用量" })
        .getAttribute("aria-valuenow"),
    ).toBe("100");
  });

  it("clears previously rendered values when usage becomes undefined", async () => {
    const view = openUsagePopover({
      inputTokens: 7,
      outputTokens: 8,
      contextTokens: 15,
      contextLimit: 100,
    });

    await screen.findByRole("heading", { name: "用量与上下文" });
    expect(screen.getByText("输入 Token").nextElementSibling?.textContent).toBe(
      "7",
    );

    view.rerender(<UsageIndicator />);

    expect(screen.getByText("输入 Token").nextElementSibling?.textContent).toBe(
      "待接入",
    );
    expect(screen.getByText("输出 Token").nextElementSibling?.textContent).toBe(
      "待接入",
    );
    expect(screen.getByText("上下文").nextElementSibling?.textContent).toBe(
      "待接入",
    );
    expect(
      screen.queryByRole("progressbar", { name: "上下文用量" }),
    ).toBeNull();
  });
});
