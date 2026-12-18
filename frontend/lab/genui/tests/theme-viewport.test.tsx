import { fireEvent, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { buildThemeConfig } from "../src/theme/theme";
import { clickButton, renderLab, stepAll } from "./helpers";

describe("主题与视口", () => {
  it("明暗主题切换：shell data-theme、html data-theme/appearance、antd 算法与配色", () => {
    renderLab();
    expect(screen.getByTestId("lab-shell").getAttribute("data-theme")).toBe("light");
    expect(document.documentElement.dataset.theme).toBe("light");

    clickButton("深色");
    expect(screen.getByTestId("lab-shell").getAttribute("data-theme")).toBe("dark");
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(document.documentElement.dataset.appearance).toBe("dark");
    expect(window.sessionStorage.getItem("nkn:lab-genui:v1:theme")).toBe("dark");

    clickButton("浅色");
    expect(screen.getByTestId("lab-shell").getAttribute("data-theme")).toBe("light");
    expect(document.documentElement.dataset.theme).toBe("light");

    // ConfigProvider：明暗使用不同 antd 算法，强调色沿用现有设计 Token
    const light = buildThemeConfig("light");
    const dark = buildThemeConfig("dark");
    expect(light.algorithm).not.toBe(dark.algorithm);
    expect(light.token?.colorPrimary).toBe("#ff6600");
    expect(dark.token?.colorPrimary).toBe("#ff6600");
    // antd 组件真实渲染（非纯字符串）
    expect(document.querySelector(".ant-btn")).toBeTruthy();
  });

  it("390 窄屏容器模式：shell 标记为 narrow，卡片仍正常渲染", () => {
    renderLab();
    clickButton("窄屏 390");
    const shell = screen.getByTestId("lab-shell");
    expect(shell.getAttribute("data-viewport")).toBe("narrow");

    stepAll();
    expect(screen.getByTestId("lab-shell").getAttribute("data-viewport")).toBe("narrow");
    expect(screen.getByLabelText("声明式组件块 compare-works")).toBeTruthy();
    expect(screen.getByTestId("lab-transcript")).toBeTruthy();

    clickButton("桌面宽屏");
    expect(screen.getByTestId("lab-shell").getAttribute("data-viewport")).toBe("desktop");
  });

  it("主题切换不重置事件流与选择", () => {
    renderLab();
    stepAll();
    fireEvent.click(screen.getByRole("checkbox", { name: /攻壳机动队（1995）/ }));
    expect(screen.getByRole("checkbox", { name: /攻壳机动队（1995）/ }).getAttribute("aria-checked")).toBe(
      "true",
    );
    clickButton("深色");
    expect(
      screen.getByRole("checkbox", { name: /攻壳机动队（1995）/ }).getAttribute("aria-checked"),
    ).toBe("true");
    expect(screen.getByText(/事件 7 \/ 7/)).toBeTruthy();
  });
});
