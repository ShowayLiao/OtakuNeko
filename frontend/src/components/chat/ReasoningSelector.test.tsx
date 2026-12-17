import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ReasoningSelector } from "./ReasoningSelector";
import { getModelReasoningCapabilities } from "@/services/agent/modelCheck";
import { useApiStore } from "@/store/useApiStore";
import { useChatModelStore } from "@/store/useChatModelStore";

vi.mock("@/services/agent/modelCheck", () => ({
  getModelReasoningCapabilities: vi.fn(),
}));

const mockedCapabilities = vi.mocked(getModelReasoningCapabilities);

// antd popovers observe their own layout; jsdom ships no ResizeObserver.
if (!("ResizeObserver" in globalThis)) {
  Object.defineProperty(globalThis, "ResizeObserver", {
    value: class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  });
}

function selectModel(reasoning: "off" | "auto" | "low" | "high" | "max") {
  useApiStore.setState((state) => ({
    config: {
      ...state.config,
      deepseek: {
        ...state.config.deepseek,
        enabled: true,
        apiKey: "synthetic-chat-model-key",
      },
    },
  }));
  act(() => {
    useChatModelStore.setState({
      selection: { modelId: "deepseek-flash", provider: "deepseek" },
      reasoning,
      reasoningSelections: [],
      reasoningStatus: "unknown",
    });
  });
}

describe("ReasoningSelector", () => {
  beforeEach(() => {
    mockedCapabilities.mockReset();
  });

  afterEach(() => {
    act(() => {
      useChatModelStore.setState({
        selection: null,
        reasoning: "auto",
        reasoningSelections: [],
        reasoningStatus: "unknown",
      });
    });
  });

  it("offers the levels the model supports and stores the choice", async () => {
    mockedCapabilities.mockResolvedValue({
      supported: true,
      selections: ["off", "auto", "low", "high", "max"],
      default: "auto",
    });
    selectModel("auto");
    render(<ReasoningSelector />);

    const trigger = await screen.findByRole("button", { name: "思考强度：自动" });
    await waitFor(() => expect(mockedCapabilities).toHaveBeenCalledOnce());
    fireEvent.click(trigger);
    fireEvent.click(await screen.findByRole("menuitemradio", { name: /最高/ }));

    await waitFor(() =>
      expect(useChatModelStore.getState().reasoning).toBe("max"),
    );
    expect(screen.getByRole("button", { name: "思考强度：最高" })).toBeTruthy();
  });

  it("hides the control when the model cannot change reasoning effort", async () => {
    mockedCapabilities.mockResolvedValue({
      supported: false,
      selections: ["auto"],
      default: "auto",
    });
    selectModel("auto");
    render(<ReasoningSelector />);

    await waitFor(() => expect(mockedCapabilities).toHaveBeenCalledOnce());
    expect(screen.queryByRole("button", { name: /思考强度/ })).toBeNull();
  });

  it("shows auto when the stored level is not available for the model", async () => {
    mockedCapabilities.mockResolvedValue({
      supported: true,
      selections: ["off", "auto", "high"],
      default: "auto",
    });
    selectModel("max");
    render(<ReasoningSelector />);

    expect(
      await screen.findByRole("button", { name: "思考强度：自动" }),
    ).toBeTruthy();
    expect(screen.getByRole("status").textContent).toContain("已切换为自动");
  });
});
