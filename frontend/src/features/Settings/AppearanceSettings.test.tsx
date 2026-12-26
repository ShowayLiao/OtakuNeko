import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { useAuthStore } from "@/stores/useAuthStore";
import { AppearanceSettings } from "./AppearanceSettings";

const themeActions = vi.hoisted(() => ({
  appearance: "auto" as "auto" | "light" | "dark",
  primaryColor: "#0072F5",
  setAppearance: vi.fn(),
  setPrimaryColor: vi.fn(),
}));
const settingsServiceActions = vi.hoisted(() => ({
  get: vi.fn(),
  update: vi.fn(),
}));

vi.mock("@/components/providers/LobeProvider", () => ({
  useAppTheme: () => themeActions,
}));
vi.mock("@/services/v2/settings", () => ({
  settingsService: settingsServiceActions,
}));

describe("AppearanceSettings", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    useAuthStore.setState({ status: "idle", user: null });
    settingsServiceActions.get.mockResolvedValue({ settings: { theme: "system" } });
    settingsServiceActions.update.mockResolvedValue({ settings: { theme: "dark" } });
  });

  it("keeps radiogroup semantics with one preview option per display mode", () => {
    render(<AppearanceSettings />);

    expect(screen.getByRole("radiogroup", { name: "显示模式" })).toBeTruthy();
    for (const [name, checked] of [
      ["浅色", "false"],
      ["深色", "false"],
      ["跟随系统", "true"],
    ] as const) {
      expect(
        screen.getByRole("radio", { name }).getAttribute("aria-checked"),
      ).toBe(checked);
    }
  });

  it("applies a selected display mode immediately", async () => {
    render(<AppearanceSettings />);

    fireEvent.click(screen.getByRole("radio", { name: "深色" }));

    expect(themeActions.setAppearance).toHaveBeenCalledWith("dark");
  });

  it("applies the follow-system display mode immediately", async () => {
    render(<AppearanceSettings />);

    fireEvent.click(screen.getByRole("radio", { name: "跟随系统" }));

    expect(themeActions.setAppearance).toHaveBeenCalledWith("auto");
  });

  it("applies an existing accent color immediately", async () => {
    render(<AppearanceSettings />);

    fireEvent.click(screen.getByRole("button", { name: "蕾姆蓝主题色" }));

    expect(themeActions.setPrimaryColor).toHaveBeenCalledWith("geekblue");
  });

  it("keeps the component preview local without persisting settings", () => {
    render(<AppearanceSettings />);

    const previewSwitch = screen.getByRole("switch", { name: "预览开关" });
    expect(previewSwitch.getAttribute("aria-checked")).toBe("true");

    fireEvent.click(previewSwitch);

    expect(previewSwitch.getAttribute("aria-checked")).toBe("false");
    expect(settingsServiceActions.update).not.toHaveBeenCalled();
  });

  it("reuses an unknown write's key for retry and creates a new key for a later intent", async () => {
    settingsServiceActions.update.mockRejectedValueOnce(new Error("connection lost"));
    render(<AppearanceSettings />);

    fireEvent.click(screen.getByRole("radio", { name: "深色" }));
    const retryText = await screen.findByText("重试保存");
    await waitFor(() => expect(retryText.closest("button")?.className.includes("ant-btn-loading")).toBe(false));
    fireEvent.click(retryText);

    await waitFor(() => expect(settingsServiceActions.update).toHaveBeenCalledTimes(2));
    const firstKey = settingsServiceActions.update.mock.calls[0]?.[1].idempotencyKey;
    const retryKey = settingsServiceActions.update.mock.calls[1]?.[1].idempotencyKey;
    expect(retryKey).toBe(firstKey);
    await waitFor(() => expect(screen.queryByText("重试保存")).toBeNull());

    fireEvent.click(screen.getByRole("radio", { name: "浅色" }));
    await waitFor(() => expect(settingsServiceActions.update).toHaveBeenCalledTimes(3));
    expect(settingsServiceActions.update.mock.calls[2]?.[1].idempotencyKey).not.toBe(firstKey);
  });

  it("syncs primary_color to /settings when authenticated and skips PATCH when unauthenticated", async () => {
    const { unmount } = render(<AppearanceSettings />);
    fireEvent.click(screen.getByRole("button", { name: "初号机主题色" }));
    expect(themeActions.setPrimaryColor).toHaveBeenCalledWith("purple");
    expect(settingsServiceActions.update).not.toHaveBeenCalled();
    unmount();

    useAuthStore.setState({
      status: "authenticated",
      user: { user_id: "u1", tenant_id: "t1", display_name: "U1", status: "active" },
    });
    settingsServiceActions.update.mockRejectedValueOnce(new Error("network timeout"));
    render(<AppearanceSettings />);
    fireEvent.click(screen.getByRole("button", { name: "初号机主题色" }));

    expect(settingsServiceActions.update).toHaveBeenCalledTimes(1);
    expect(settingsServiceActions.update.mock.calls[0]?.[0]).toEqual({
      primary_color: "purple",
    });

    const retryColor = await screen.findByText("重试保存颜色");
    await waitFor(() =>
      expect(retryColor.closest("button")?.className.includes("ant-btn-loading")).toBe(false),
    );
    fireEvent.click(retryColor);
    await waitFor(() => expect(settingsServiceActions.update).toHaveBeenCalledTimes(2));
    expect(settingsServiceActions.update.mock.calls[1]?.[1].idempotencyKey).toBe(
      settingsServiceActions.update.mock.calls[0]?.[1].idempotencyKey,
    );
  });

  it("does not overwrite local unsynced appearance values on mount", () => {
    settingsServiceActions.get.mockResolvedValue({
      settings: { theme: "system", primary_color: "green" },
    });
    render(<AppearanceSettings />);
    expect(themeActions.setAppearance).not.toHaveBeenCalled();
    expect(themeActions.setPrimaryColor).not.toHaveBeenCalled();
    expect(settingsServiceActions.get).not.toHaveBeenCalled();
  });
});
