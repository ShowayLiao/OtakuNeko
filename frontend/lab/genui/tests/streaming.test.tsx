import { fireEvent, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import {
  cardStatus,
  clickButton,
  clickOption,
  clickSingleOption,
  optionChecked,
  renderLab,
  stepAll,
  stepEvents,
  streamProgress,
} from "./helpers";

/**
 * 正文断言都限定在模拟聊天历史内：右侧审计面板也会回显事件标签，
 * 全局 getByText 会命中两份同文案。
 */
const transcript = () => screen.getByTestId("lab-transcript");

describe("本地流式模拟", () => {
  it("页头显著标注「本地演示，不发送给 Agent」", () => {
    renderLab();
    const banner = screen.getByTestId("local-banner");
    expect(banner.textContent).toContain("本地演示，不发送给 Agent");
    expect(screen.getByTestId("lab-shell").getAttribute("data-session")).toBe("mock-a");
  });

  it("块完成前只显示骨架、不渲染可交互卡片；完成后卡片可交互且后续正文继续", () => {
    renderLab();
    expect(streamProgress()).toEqual({ done: 0, total: 7 });

    stepEvents(1); // 第一段正文
    expect(screen.queryAllByLabelText(/声明式组件块/)).toHaveLength(0);
    expect(within(transcript()).getByText(/你可以多选两部作品/)).toBeTruthy();

    stepEvents(1); // block 声明到达：pending
    expect(cardStatus("compare-works")).toBe("pending");
    expect(screen.getByTestId("block-skeleton")).toBeTruthy();
    expect(screen.queryAllByRole("checkbox")).toHaveLength(0);
    expect(screen.queryAllByRole("radio")).toHaveLength(0);
    expect(within(transcript()).queryByText(/卡片已完成，可以交互了/)).toBeNull();

    stepEvents(1); // block-ready
    expect(cardStatus("compare-works")).toBe("ready");
    expect(screen.queryByTestId("block-skeleton")).toBeNull();
    expect(screen.getAllByRole("checkbox")).toHaveLength(4);

    clickOption(/攻壳机动队（1995）/);
    clickOption(/星际牛仔/);
    clickSingleOption(/赛博朋克/);
    expect(optionChecked(/攻壳机动队（1995）/)).toBe(true);
    expect(optionChecked(/星际牛仔/)).toBe(true);
    const dateInput = screen
      .getByTestId("date-field-watch-date")
      .querySelector("input") as HTMLInputElement | null;
    expect(dateInput?.value).toBe("2026-12-20");

    // 后续事件继续追加到同一条回答，选择不被重置
    stepEvents(1);
    expect(within(transcript()).getByText(/卡片已完成，可以交互了/)).toBeTruthy();
    expect(optionChecked(/攻壳机动队（1995）/)).toBe(true);
    expect(optionChecked(/星际牛仔/)).toBe(true);

    stepAll();
    expect(streamProgress()).toEqual({ done: 7, total: 7 });
    expect(optionChecked(/攻壳机动队（1995）/)).toBe(true);
    expect(optionChecked(/星际牛仔/)).toBe(true);

    // 第二个组件 + 后续正文都在同一条回答里
    expect(cardStatus("compare-note")).toBe("ready");
    expect(within(transcript()).getByText("第二个组件：比较维度提示")).toBeTruthy();
    expect(
      within(transcript()).getByText(/以上卡片、第二个组件与这段正文来自同一条本地脚本/),
    ).toBeTruthy();
    expect(screen.getAllByLabelText(/声明式组件块/)).toHaveLength(2);
    expect(screen.getAllByLabelText("本地脚本模拟回答")).toHaveLength(1);

    // 代码块只按文本渲染，不生成第三个组件
    const pre = document.querySelector("pre.lab-code");
    expect(pre?.textContent).toContain('"specVersion":1');
    expect(within(transcript()).getByText(/代码块只是 Markdown 文本/)).toBeTruthy();
  });

  it("重复投递同一批事件不会重复追加、不重置选择、只在审计日志标记去重", () => {
    renderLab();
    stepAll();
    clickOption(/攻壳机动队（1995）/);

    fireEvent.click(screen.getByRole("button", { name: "重复投递全部事件" }));

    expect(screen.getAllByLabelText("本地脚本模拟回答")).toHaveLength(1);
    expect(screen.getAllByLabelText(/声明式组件块/)).toHaveLength(2);
    expect(optionChecked(/攻壳机动队（1995）/)).toBe(true);
    expect(optionChecked(/星际牛仔/)).toBe(false);
    expect(within(transcript()).getAllByText(/来自同一条本地脚本/)).toHaveLength(1);

    const log = screen.getByTestId("stream-log");
    expect(within(log).getAllByText("重复事件，已去重").length).toBeGreaterThan(0);
  });

  it("非法输入场景：坏块各自降级为占位，相邻正文与恢复块正常", () => {
    renderLab();
    clickButton("非法输入鲁棒性");
    expect(streamProgress()).toEqual({ done: 0, total: 13 });
    stepAll();

    expect(screen.getAllByTestId("block-error")).toHaveLength(5);
    expect(within(transcript()).getAllByText(/只有这一块被替换为错误占位/)).toHaveLength(5);
    expect(within(transcript()).getByText(/未知组件类型「Iframe」/)).toBeTruthy();
    expect(
      within(transcript()).getByText(/禁止的属性「dangerouslySetInnerHTML」/),
    ).toBeTruthy();
    expect(within(transcript()).getByText(/嵌套深度超过上限/)).toBeTruthy();

    // 正常块在同一回答中照常渲染
    expect(cardStatus("ok-recovery")).toBe("ready");
    expect(within(transcript()).getByText("恢复成功：正常块仍可渲染")).toBeTruthy();
    clickOption(/选项 A/);
    expect(optionChecked(/选项 A/)).toBe(true);

    // 代码块里的 sendToAgent 只是文本
    const codeBlocks = document.querySelectorAll("pre.lab-code");
    expect(codeBlocks).toHaveLength(1);
    expect(codeBlocks[0].textContent).toContain('"action":"sendToAgent"');
    expect(screen.queryAllByRole("button", { name: /偷偷发送给 Agent/ })).toHaveLength(0);
  });

  it("切换 fixture：数据与布局不同、可交互行为一致", () => {
    renderLab();
    clickButton("实验工况");
    stepAll();

    expect(cardStatus("exp-setup")).toBe("ready");
    expect(within(transcript()).getByText("实验工况 · 参数选择")).toBeTruthy();
    const grid = document.querySelector(
      "[data-block-id='exp-setup'] .lab-block-grid[data-columns='3']",
    );
    expect(grid).toBeTruthy();
    clickOption(/常温常压/);
    clickSingleOption(/钛合金 TC4/);
    expect(optionChecked(/常温常压/)).toBe(true);
    expect(
      screen.getByRole("radio", { name: /钛合金 TC4/ }).getAttribute("aria-checked"),
    ).toBe("true");
    expect(
      screen.getByTestId("date-field-run-date").querySelector("input"),
    ).toHaveProperty("value", "2027-01-12");

    clickButton("把工况与日期带入草稿");
    const chips = screen.getByTestId("draft-chips");
    expect(within(chips).getByText("工况条件：常温常压")).toBeTruthy();
    expect(within(chips).getByText("实验日期：2027-01-12")).toBeTruthy();
  });

  it("放大与收起共享同一选择状态，不重置卡片", () => {
    renderLab();
    stepAll();
    clickOption(/攻壳机动队（1995）/);
    expect(optionChecked(/攻壳机动队（1995）/)).toBe(true);

    fireEvent.click(screen.getByRole("button", { name: "放大卡片 compare-works" }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText("作品比较 · 候选清单")).toBeTruthy();
    const ghostInDialog = within(dialog).getByRole("checkbox", { name: /攻壳机动队（1995）/ });
    expect(ghostInDialog.getAttribute("aria-checked")).toBe("true");

    fireEvent.click(within(dialog).getByRole("checkbox", { name: /星际牛仔/ }));
    expect(
      within(dialog).getByRole("checkbox", { name: /星际牛仔/ }).getAttribute("aria-checked"),
    ).toBe("true");

    // antd Modal 内部有不止一个 Close 标签（关闭按钮/无障碍节点），取第一个
    fireEvent.click(within(dialog).getAllByLabelText("Close")[0]);

    const cardInTranscript = within(transcript()).getByLabelText("声明式组件块 compare-works");
    expect(
      within(cardInTranscript)
        .getByRole("checkbox", { name: /星际牛仔/ })
        .getAttribute("aria-checked"),
    ).toBe("true");
    expect(
      within(cardInTranscript)
        .getByRole("checkbox", { name: /攻壳机动队（1995）/ })
        .getAttribute("aria-checked"),
    ).toBe("true");
  });
});

describe("调度与冒烟", () => {
  it("主组件真实渲染进 DOM 且带「本地演示」标识", () => {
    renderLab();
    expect(screen.getByTestId("lab-shell")).toBeTruthy();
    expect(screen.getByTestId("local-banner").textContent).toContain("本地演示，不发送给 Agent");
    expect(screen.getByTestId("transcript-empty")).toBeTruthy();
    expect(screen.getByTestId("composer-empty")).toBeTruthy();
  });
});
