import type { ReactNode } from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { LobeProvider, useAppTheme } from "./LobeProvider";

vi.mock("@lobehub/ui", () => ({
  ThemeProvider: ({ children }: { children: ReactNode }) => <>{children}</>,
}));

function ThemeProbe() {
  const {
    appearance,
    savedAppearance,
    primaryColor,
    savedPrimaryColor,
    isDarkMode,
    previewOverride,
    setAppearance,
    setPrimaryColor,
    setPreviewOverride,
    clearPreviewOverride,
  } = useAppTheme();

  return (
    <div>
      <span data-testid="appearance">{appearance}</span>
      <span data-testid="saved-appearance">{savedAppearance}</span>
      <span data-testid="primary-color">{primaryColor}</span>
      <span data-testid="saved-primary-color">{savedPrimaryColor}</span>
      <span data-testid="is-dark">{String(isDarkMode)}</span>
      <span data-testid="preview-active">{previewOverride ? "yes" : "no"}</span>
      <button
        type="button"
        onClick={() => setPreviewOverride({ appearance: "dark", primaryColor: "purple" })}
      >
        preview-dark-purple
      </button>
      <button type="button" onClick={() => clearPreviewOverride()}>
        clear-preview
      </button>
      <button type="button" onClick={() => setAppearance("dark")}>
        save-dark
      </button>
      <button type="button" onClick={() => setPrimaryColor("green")}>
        save-green
      </button>
    </div>
  );
}

describe("LobeProvider previewOverride", () => {
  const originalMatchMedia = window.matchMedia;

  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem("APP_THEME_APPEARANCE", "light");
    localStorage.setItem("APP_PRIMARY_COLOR", "geekblue");
    document.documentElement.removeAttribute("data-appearance");

    window.matchMedia = vi.fn().mockImplementation((query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    }));
  });

  afterEach(() => {
    window.matchMedia = originalMatchMedia;
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("applies previewOverride purely in memory with zero localStorage writes and zero network calls", () => {
    const setItemSpy = vi.spyOn(Storage.prototype, "setItem");
    const fetchSpy = vi.fn();
    vi.stubGlobal("fetch", fetchSpy);

    render(
      <LobeProvider>
        <ThemeProbe />
      </LobeProvider>,
    );

    expect(screen.getByTestId("is-dark").textContent).toBe("false");
    expect(document.documentElement.getAttribute("data-appearance")).toBe("light");
    expect(screen.getByTestId("preview-active").textContent).toBe("no");
    const initialPrimaryVar = document.documentElement.style.getPropertyValue("--ant-color-primary");

    fireEvent.click(screen.getByRole("button", { name: "preview-dark-purple" }));

    // 预览生效：isDarkMode / data-appearance / accent tokens 均实时切换
    expect(screen.getByTestId("preview-active").textContent).toBe("yes");
    expect(screen.getByTestId("is-dark").textContent).toBe("true");
    expect(document.documentElement.getAttribute("data-appearance")).toBe("dark");
    expect(document.documentElement.style.getPropertyValue("--ant-color-primary")).not.toBe(
      initialPrimaryVar,
    );

    // 已保存值保持不变
    expect(screen.getByTestId("appearance").textContent).toBe("light");
    expect(screen.getByTestId("saved-appearance").textContent).toBe("light");
    expect(screen.getByTestId("primary-color").textContent).toBe("geekblue");
    expect(screen.getByTestId("saved-primary-color").textContent).toBe("geekblue");

    // 零存储写入、零网络请求
    expect(setItemSpy).not.toHaveBeenCalled();
    expect(fetchSpy).not.toHaveBeenCalled();

    // 清除预览后完全恢复
    fireEvent.click(screen.getByRole("button", { name: "clear-preview" }));
    expect(screen.getByTestId("preview-active").textContent).toBe("no");
    expect(screen.getByTestId("is-dark").textContent).toBe("false");
    expect(document.documentElement.getAttribute("data-appearance")).toBe("light");
    expect(document.documentElement.style.getPropertyValue("--ant-color-primary")).toBe(
      initialPrimaryVar,
    );
    expect(setItemSpy).not.toHaveBeenCalled();
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("keeps saved persistence behavior unchanged when setting appearance and primaryColor directly", () => {
    render(
      <LobeProvider>
        <ThemeProbe />
      </LobeProvider>,
    );

    fireEvent.click(screen.getByRole("button", { name: "save-dark" }));
    fireEvent.click(screen.getByRole("button", { name: "save-green" }));

    expect(localStorage.getItem("APP_THEME_APPEARANCE")).toBe("dark");
    expect(localStorage.getItem("APP_PRIMARY_COLOR")).toBe("green");
    expect(screen.getByTestId("saved-appearance").textContent).toBe("dark");
    expect(screen.getByTestId("saved-primary-color").textContent).toBe("green");
    expect(screen.getByTestId("is-dark").textContent).toBe("true");
  });
});
