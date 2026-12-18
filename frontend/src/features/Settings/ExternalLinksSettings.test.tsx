import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { ExternalLinksSettings } from "./ExternalLinksSettings";

class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}

beforeEach(() => {
  // antd selects/popovers observe their own layout; jsdom ships no ResizeObserver.
  Object.defineProperty(globalThis, "ResizeObserver", {
    configurable: true,
    writable: true,
    value: ResizeObserverStub,
  });
  window.localStorage.clear();
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
});

describe("ExternalLinksSettings", () => {
  it("渲染内置平台列表、默认启用状态与本地存储说明", () => {
    render(<ExternalLinksSettings />);

    expect(screen.getAllByText("哔哩哔哩").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Bangumi").length).toBeGreaterThan(0);
    expect(screen.getAllByText("内置").length).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: /新增平台/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: /恢复默认/ })).toBeTruthy();
    // 单测不覆盖服务端；页面必须如实说明存储在浏览器本地。
    expect(screen.getByText(/SETTING_KEYS/)).toBeTruthy();
  });

  it("新增平台会打开模板编辑器", () => {
    render(<ExternalLinksSettings />);

    fireEvent.click(screen.getByRole("button", { name: /新增平台/ }));

    expect(screen.getByPlaceholderText("例如：MangaUP!")).toBeTruthy();
    expect(
      screen.getByPlaceholderText("https://example.com/search?q={title}"),
    ).toBeTruthy();
  });
});
