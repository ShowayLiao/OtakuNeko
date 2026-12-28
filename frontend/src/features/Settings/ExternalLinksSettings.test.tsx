import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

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
  vi.restoreAllMocks();
});

describe("ExternalLinksSettings", () => {
  it("渲染双色标题、帮助按钮、简洁平台行与本地存储说明", () => {
    render(<ExternalLinksSettings />);

    expect(screen.getByRole("heading", { name: "外部链接" })).toBeTruthy();
    expect(screen.getByTestId("settings-help-help.external_links")).toBeTruthy();
    expect(screen.getByTestId("external-links-add-button")).toBeTruthy();
    expect(screen.getByRole("button", { name: /恢复默认/ })).toBeTruthy();

    const bilibiliRow = screen.getByTestId("external-link-row-builtin:bilibili");
    expect(bilibiliRow.textContent).toContain("哔哩哔哩");
    expect(bilibiliRow.textContent).toContain("内置");
    // 主行不暴露完整原始 URL 模板。
    expect(bilibiliRow.textContent).not.toContain("https://search.bilibili.com");
    expect(bilibiliRow.textContent).not.toContain("{title}");
    // 单测不覆盖服务端；页面必须如实说明存储在浏览器本地。
    expect(screen.getByText(/SETTING_KEYS/)).toBeTruthy();
  });

  it("支持置顶切换与内置平台禁删", async () => {
    render(<ExternalLinksSettings />);

    const bangumiPin = screen.getByTestId("external-link-pin-builtin:bangumi");
    expect(bangumiPin.getAttribute("aria-pressed")).toBe("false");
    fireEvent.click(bangumiPin);
    expect(bangumiPin.getAttribute("aria-pressed")).toBe("true");

    // 内置平台的更多菜单不包含删除项。
    fireEvent.click(screen.getByTestId("external-link-more-builtin:bilibili"));
    const menu = await screen.findByRole("menu");
    expect(within(menu).queryByText("删除")).toBeNull();
  });

  it("右上角新增弹窗支持点击变量插入、实时预览、草稿保护与新增保存", async () => {
    render(<ExternalLinksSettings />);

    const addBtn = screen.getByTestId("external-links-add-button");
    fireEvent.click(addBtn);

    const dialog = await screen.findByRole("dialog");
    const nameInput = within(dialog).getByPlaceholderText("例如：MangaUP!");
    const templateInput = within(dialog).getByPlaceholderText(
      "https://example.com/search?q={title}",
    ) as HTMLTextAreaElement;

    fireEvent.change(nameInput, { target: { value: "MangaUP!" } });
    fireEvent.change(templateInput, {
      target: { value: "https://example.com/search?q=" },
    });
    fireEvent.click(within(dialog).getByTestId("external-link-var-title"));
    await waitFor(() =>
      expect(templateInput.value).toBe("https://example.com/search?q={title}"),
    );
    expect(within(dialog).getByText("实时预览")).toBeTruthy();

    // 草稿未保存时点击取消会触发确认提示，继续编辑不丢失草稿。
    fireEvent.click(within(dialog).getByRole("button", { name: /取\s*消/ }));
    expect(await screen.findByTestId("external-link-discard-confirm")).toBeTruthy();
    fireEvent.click(within(dialog).getByRole("button", { name: "继续编辑" }));
    expect(screen.queryByTestId("external-link-discard-confirm")).toBeNull();

    // 保存后列表出现新平台，编辑器 Modal 进入关闭态（antd v6 在 jsdom 中保留退场动画节点）。
    fireEvent.click(within(dialog).getByRole("button", { name: /保\s*存/ }));
    expect(await screen.findByText("MangaUP!")).toBeTruthy();
    await waitFor(() => {
      const wrap = dialog.closest(".ant-modal-wrap");
      const closed =
        !dialog.isConnected ||
        dialog.classList.contains("ant-zoom-leave") ||
        (wrap !== null && getComputedStyle(wrap).display === "none");
      expect(closed).toBe(true);
    });
  });
});
