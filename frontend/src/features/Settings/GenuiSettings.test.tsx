import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import {
  GENUI_PREF_DEFAULTS,
  GENUI_PREF_STORAGE_KEY,
  getGenuiPreferences,
  parseGenuiPreferences,
  resetGenuiPreferences,
  setGenuiPreferences,
} from "@/components/rich/preferences";
import { GenuiSettings } from "./GenuiSettings";

function readStoredPreferences(): Record<string, unknown> {
  const raw = window.localStorage.getItem(GENUI_PREF_STORAGE_KEY);
  return raw ? (JSON.parse(raw) as Record<string, unknown>) : {};
}

beforeEach(() => {
  window.localStorage.clear();
  resetGenuiPreferences();
});

afterEach(() => {
  cleanup();
  resetGenuiPreferences();
});

describe("GenuiSettings", () => {
  it("默认展示全部设置项与默认值，且不渲染冗余生效值摘要或内部存储键", () => {
    render(<GenuiSettings />);

    expect(screen.getByTestId("genui-settings")).toBeTruthy();
    expect(
      screen.getByRole("switch", { name: "启用 GenUI 富内容" }).getAttribute("aria-checked"),
    ).toBe("true");
    expect(
      (screen.getByRole("radio", { name: "自动（模型决定）" }) as HTMLInputElement).checked,
    ).toBe(true);
    expect((screen.getByRole("radio", { name: "标准" }) as HTMLInputElement).checked).toBe(true);
    expect((screen.getByRole("radio", { name: "显示" }) as HTMLInputElement).checked).toBe(true);
    expect((screen.getByRole("radio", { name: "网格" }) as HTMLInputElement).checked).toBe(true);
    expect(
      screen.getByRole("switch", { name: "启用卡片动画" }).getAttribute("aria-checked"),
    ).toBe("true");

    expect(screen.queryByTestId("genui-current-values")).toBeNull();
    expect(screen.queryByTestId("genui-disabled-hint")).toBeNull();
    const pageText = screen.getByTestId("genui-settings").textContent ?? "";
    expect(pageText).not.toContain("当前生效值");
    expect(pageText).not.toContain(GENUI_PREF_STORAGE_KEY);
    expect(pageText).not.toContain("此处不会修改服务端 GenUI 能力");
  });

  it("切换展示方式后立即持久化到本地偏好", () => {
    render(<GenuiSettings />);

    fireEvent.click(screen.getByRole("radio", { name: "纯文本" }));
    fireEvent.click(screen.getByRole("radio", { name: "宽松" }));
    fireEvent.click(screen.getByRole("radio", { name: "不显示" }));
    fireEvent.click(screen.getByRole("radio", { name: "轮播" }));
    fireEvent.click(screen.getByRole("switch", { name: "启用卡片动画" }));

    const prefs = getGenuiPreferences();
    expect(prefs.displayMode).toBe("text");
    expect(prefs.density).toBe("cozy");
    expect(prefs.images).toBe("off");
    expect(prefs.defaultLayout).toBe("carousel");
    expect(prefs.animations).toBe(false);

    const stored = readStoredPreferences();
    expect(stored.displayMode).toBe("text");
    expect(stored.density).toBe("cozy");
    expect(stored.images).toBe("off");
    expect(stored.defaultLayout).toBe("carousel");
    expect(stored.animations).toBe(false);
  });

  it("关闭总开关后禁用其余控件并显示说明", () => {
    render(<GenuiSettings />);

    fireEvent.click(screen.getByRole("switch", { name: "启用 GenUI 富内容" }));

    expect(getGenuiPreferences().enabled).toBe(false);
    expect(readStoredPreferences().enabled).toBe(false);
    expect(screen.getByTestId("genui-disabled-hint").textContent).toContain("纯文本显示");
    expect((screen.getByRole("radio", { name: "纯文本" }) as HTMLInputElement).disabled).toBe(
      true,
    );
    expect(
      (screen.getByRole("switch", { name: "启用卡片动画" }) as HTMLButtonElement).disabled,
    ).toBe(true);

    fireEvent.click(screen.getByRole("radio", { name: "纯文本" }));
    expect(getGenuiPreferences().displayMode).toBe("auto");
  });

  it("恢复默认会重置全部显示偏好并提示", () => {
    setGenuiPreferences({
      enabled: false,
      displayMode: "text",
      density: "cozy",
      images: "off",
      animations: false,
      defaultLayout: "carousel",
    });
    render(<GenuiSettings />);

    fireEvent.click(screen.getByTestId("genui-reset"));

    expect(getGenuiPreferences()).toEqual(GENUI_PREF_DEFAULTS);
    expect(readStoredPreferences()).toMatchObject(GENUI_PREF_DEFAULTS);
    expect(screen.getByTestId("genui-notice").textContent).toContain("已恢复默认");
    expect(
      screen.getByRole("switch", { name: "启用 GenUI 富内容" }).getAttribute("aria-checked"),
    ).toBe("true");
    // antd Radio.Button 受控更新时仅同步 wrapper 选中样式，input.checked 可能滞后；
    // 断言用户可见的选中项文本，避免依赖内部 DOM 属性。
    const checkedDensity = screen
      .getByTestId("genui-density")
      .querySelector<HTMLElement>(".ant-radio-button-wrapper-checked");
    expect(checkedDensity?.textContent).toBe("标准");
    expect(screen.queryByTestId("genui-disabled-hint")).toBeNull();
  });

  it("读取旧版偏好时把 rich/图片 auto 归一化为 auto/on", () => {
    const parsed = parseGenuiPreferences(
      JSON.stringify({
        enabled: true,
        displayMode: "rich",
        density: "cozy",
        images: "auto",
        animations: false,
        defaultLayout: "carousel",
      }),
    );
    expect(parsed).toEqual({
      enabled: true,
      displayMode: "auto",
      density: "cozy",
      images: "on",
      animations: false,
      defaultLayout: "carousel",
    });
    expect(parseGenuiPreferences(JSON.stringify({ displayMode: "bogus", images: "bogus" }))).toMatchObject({
      displayMode: "auto",
      images: "on",
    });
  });

  it("把动画/图片偏好以 on/off 写入 html data 属性", () => {
    setGenuiPreferences({ animations: false, images: "off", density: "cozy", defaultLayout: "carousel" });
    expect(document.documentElement.dataset.genuiAnimations).toBe("off");
    expect(document.documentElement.dataset.genuiImages).toBe("off");
    expect(document.documentElement.dataset.genuiDensity).toBe("cozy");
    expect(document.documentElement.dataset.genuiLayout).toBe("carousel");

    setGenuiPreferences({ animations: true, images: "on" });
    expect(document.documentElement.dataset.genuiAnimations).toBe("on");
    expect(document.documentElement.dataset.genuiImages).toBe("on");
  });
});
