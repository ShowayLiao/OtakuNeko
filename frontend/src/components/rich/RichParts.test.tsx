/**
 * GENUI-R3 RichParts 渲染层单测。
 *
 * 验收契约 §5（渲染顺序/降级/流式/历史）、§6.3（关闭开关不显示原始 JSON）、
 * §7（设置生效）以及交互选择生成 ui_selection 引用（block_index 从 0 起）。
 */
import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { queueComposerReference } from "@/components/chat/composerReferenceQueue";
import { clearGenuiAnswerSelections } from "@/components/genui/cardState";

import RichParts from "./RichParts";
import { clearRichParseCache } from "./parse";
import { resetGenuiPreferences, setGenuiPreferences } from "./preferences";
import { RICH_LINE_PREFIX } from "./schema";

vi.mock("@/services/media/detailController", () => ({
  openMediaDetail: vi.fn(),
}));

vi.mock("@/components/chat/composerReferenceQueue", () => ({
  queueComposerReference: vi.fn(),
}));

const TEXT_BLOCK = `${RICH_LINE_PREFIX}{"specVersion":2,"root":{"type":"Text","text":"卡片正文"}}`;
const MEDIA_BLOCK = `${RICH_LINE_PREFIX}{"specVersion":2,"root":{"type":"MediaCollection","title":"推荐","items":[{"provider":"tmdb","provider_id":"603","media_type":"movie","title":"黑客帝国","source_name":"TMDB"}]}}`;
const INVALID_BLOCK = `${RICH_LINE_PREFIX}{"specVersion":9,"root":{"type":"Text","text":"坏块"}}`;
const HALF_BLOCK = `${RICH_LINE_PREFIX}{"specVersion":2,"root":`;

const INTERACTIVE_SPEC = {
  specVersion: 2,
  root: {
    type: "Stack",
    children: [
      { type: "Text", text: "先选一个题材" },
      {
        type: "ChoiceGroup",
        id: "genre",
        label: "题材",
        multiple: false,
        options: [
          { value: "mystery", label: "悬疑" },
          { value: "scifi", label: "科幻" },
        ],
      },
      {
        type: "Button",
        label: "加入输入框",
        action: "addSelectionToComposer",
        sources: ["genre"],
      },
    ],
  },
};

function interactiveLine(buttonLabel = "加入输入框"): string {
  return `${RICH_LINE_PREFIX}${JSON.stringify({
    ...INTERACTIVE_SPEC,
    root: {
      ...INTERACTIVE_SPEC.root,
      children: [
        ...INTERACTIVE_SPEC.root.children.slice(0, 2),
        { ...INTERACTIVE_SPEC.root.children[2], label: buttonLabel },
      ],
    },
  })}`;
}

function renderParts(
  content: string,
  options: Partial<{
    enabled: boolean;
    streaming: boolean;
    interactive: boolean;
    messageId: string;
    revisionId: string | null;
    available: boolean;
  }> = {},
) {
  return render(
    <RichParts
      messageId={options.messageId ?? "entry-1"}
      revisionId={options.revisionId === undefined ? "rev-1" : options.revisionId}
      content={content}
      enabled={options.enabled ?? true}
      streaming={options.streaming ?? false}
      interactive={options.interactive ?? true}
      available={options.available ?? true}
    />,
  );
}

beforeEach(() => {
  clearRichParseCache();
  clearGenuiAnswerSelections("entry-1");
  resetGenuiPreferences();
  vi.mocked(queueComposerReference).mockClear();
});

describe("RichParts 渲染顺序与降级", () => {
  it("按行序渲染正文与富内容块", () => {
    const { container } = renderParts(`前文\n${TEXT_BLOCK}\n后文`);
    const markup = container.innerHTML;
    expect(screen.getAllByTestId("rich-block")).toHaveLength(1);
    expect(screen.getByText("卡片正文")).toBeTruthy();
    const before = markup.indexOf("前文");
    const block = markup.indexOf('data-testid="rich-block"');
    const after = markup.indexOf("后文");
    expect(before).toBeGreaterThan(-1);
    expect(block).toBeGreaterThan(before);
    expect(after).toBeGreaterThan(block);
    expect(container.textContent).not.toContain(RICH_LINE_PREFIX);
  });

  it("电影的 episodes=1 被省略后仍渲染媒体卡，不降级整块", () => {
    const line = `${RICH_LINE_PREFIX}${JSON.stringify({
      specVersion: 2,
      root: {
        type: "MediaCollection",
        title: "2026 年百合番推荐",
        items: [
          {
            provider: "bangumi",
            provider_id: "604826",
            media_type: "movie",
            title: "超辉夜姬！",
            episodes: 1,
            source_name: "Bangumi",
          },
        ],
      },
    })}`;
    const { container } = renderParts(`前文\n${line}\n后文`);
    expect(screen.getAllByTestId("rich-block")).toHaveLength(1);
    expect(screen.queryByTestId("rich-fallback")).toBeNull();
    expect(screen.getByText("2026 年百合番推荐")).toBeTruthy();
    expect(container.textContent).not.toContain("（这张富内容卡片无法显示）");
    expect(container.textContent).not.toContain(RICH_LINE_PREFIX);
  });

  it("enabled=false（历史未标记 v2）时删除协议行并给可读提示，不显示原文", () => {
    const { container } = renderParts(`前文\n${MEDIA_BLOCK}\n后文`, { enabled: false });
    expect(screen.queryAllByTestId("rich-block")).toHaveLength(0);
    expect(screen.queryAllByTestId("rich-fallback")).toHaveLength(0);
    expect(container.textContent).toContain("前文");
    expect(container.textContent).toContain("后文");
    expect(container.textContent).toContain("（这张富内容卡片无法显示）");
    expect(container.textContent).not.toContain(RICH_LINE_PREFIX);
    expect(container.textContent).not.toContain('"type":"MediaCollection"');
  });

  it("流式半包不显示原始 JSON，前后正文保留", () => {
    const { container } = renderParts(`前文\n${HALF_BLOCK}`, { streaming: true });
    expect(screen.queryAllByTestId("rich-block")).toHaveLength(0);
    expect(container.textContent).toContain("前文");
    expect(container.textContent).not.toContain(RICH_LINE_PREFIX);
    expect(container.textContent).not.toContain('{"specVersion"');
  });

  it("非法块只降级自身并保留相邻正文", () => {
    const { container } = renderParts(`前文\n${INVALID_BLOCK}\n后文`);
    expect(screen.getAllByTestId("rich-fallback")).toHaveLength(1);
    expect(container.textContent).toContain("前文");
    expect(container.textContent).toContain("后文");
    expect(container.textContent).not.toContain(RICH_LINE_PREFIX);
  });

  it("只读状态下控件可见但禁用", () => {
    renderParts(interactiveLine(), { interactive: false });
    const options = screen.getAllByTestId("rich-choice-option");
    expect(options.length).toBe(2);
    for (const option of options) {
      expect((option as HTMLButtonElement).disabled).toBe(true);
    }
    expect(
      (screen.getByTestId("rich-add-to-composer") as HTMLButtonElement).disabled,
    ).toBe(true);
  });
});

describe("RichParts 设置生效（偏好）", () => {
  it("关闭总开关后使用可读文本投影，不渲染块", () => {
    setGenuiPreferences({ enabled: false });
    const { container } = renderParts(`前文\n${MEDIA_BLOCK}\n后文`);
    expect(screen.queryAllByTestId("rich-block")).toHaveLength(0);
    const projection = screen.getAllByTestId("rich-text-projection");
    expect(projection).toHaveLength(1);
    expect(projection[0].textContent).toContain("媒体推荐");
    expect(projection[0].textContent).toContain("黑客帝国");
    expect(container.textContent).not.toContain(RICH_LINE_PREFIX);
    expect(container.textContent).toContain("前文");
    expect(container.textContent).toContain("后文");
  });

  it("displayMode=text 时同样走可读投影", () => {
    setGenuiPreferences({ displayMode: "text" });
    renderParts(`前文\n${MEDIA_BLOCK}`);
    expect(screen.queryAllByTestId("rich-block")).toHaveLength(0);
    const projection = screen.getAllByTestId("rich-text-projection");
    expect(projection).toHaveLength(1);
    expect(projection[0].textContent).toContain("媒体推荐");
    expect(screen.getByText("前文")).toBeTruthy();
  });

  it("默认设置下渲染富内容块", () => {
    renderParts(TEXT_BLOCK);
    expect(screen.getAllByTestId("rich-block")).toHaveLength(1);
    expect(screen.queryAllByTestId("rich-text-projection")).toHaveLength(0);
  });

  it("available=false 时即使 enabled=true 也走可读摘要，不渲染卡片/JSON", () => {
    const { container } = renderParts(`前文\n${MEDIA_BLOCK}\n后文`, {
      available: false,
    });
    expect(screen.queryAllByTestId("rich-block")).toHaveLength(0);
    const projections = screen.getAllByTestId("rich-text-projection");
    expect(projections).toHaveLength(1);
    expect(projections[0].textContent).toContain("媒体推荐");
    expect(projections[0].textContent).toContain("黑客帝国");
    expect(container.textContent).toContain("前文");
    expect(container.textContent).toContain("后文");
    expect(container.textContent).not.toContain(":::otaku-ui");
    expect(container.textContent).not.toContain("specVersion");
  });
});

describe("真实模型简写复合块可渲染", () => {
  it("SplitView(Chart+DataTable)、PersonProfile+KnowledgeCard、三类交互控件均不降级", () => {
    const lines = [
      {
        specVersion: 2,
        root: {
          type: "SplitView",
          ratio: "60:40",
          children: [
            {
              type: "Chart",
              kind: "bar",
              title: "评分分布",
              series: [
                { label: "8分", value: 3 },
                { label: "9分", value: 2 },
              ],
            },
            {
              type: "DataTable",
              title: "状态分布",
              columns: ["状态", "条目数"],
              rows: [
                ["看完", "5"],
                ["想看", "3"],
              ],
            },
          ],
        },
      },
      {
        specVersion: 2,
        root: {
          type: "Stack",
          gap: 12,
          children: [
            {
              type: "PersonProfile",
              name: "示例人物",
              role: "导演",
              facts: ["1987 年出生", "2024 年创立工作室"],
              works: ["作品甲", "作品乙"],
            },
            { type: "Divider" },
            {
              type: "KnowledgeCard",
              title: "要点",
              points: ["一", "二"],
              source: "资料",
            },
          ],
        },
      },
      {
        specVersion: 2,
        root: {
          type: "Stack",
          gap: 12,
          children: [
            { type: "Heading", text: "交互组件", level: 4 },
            {
              type: "ChoiceGroup",
              id: "next_watch",
              label: "看哪一部？",
              multiple: true,
              options: [
                { value: "604826", label: "作品甲" },
                { value: "400602", label: "作品乙" },
              ],
              defaultValue: ["400602"],
            },
            {
              type: "DatePicker",
              id: "watch_date",
              label: "开始日期",
              min: "2026-12-14",
              max: "2027-01-31",
            },
            {
              type: "Button",
              label: "加入输入框草稿",
              action: "addSelectionToComposer",
              sources: ["604826", "400602"],
            },
          ],
        },
      },
    ];
    const content = lines.map((line) => `${RICH_LINE_PREFIX}${JSON.stringify(line)}`).join("\n");
    renderParts(content);

    expect(screen.queryAllByTestId("rich-fallback")).toHaveLength(0);
    expect(screen.getAllByTestId("rich-block")).toHaveLength(3);
    expect(screen.getByTestId("rich-chart")).toBeTruthy();
    expect(screen.getByTestId("rich-data-table")).toBeTruthy();
    expect(screen.getByTestId("rich-person-profile")).toBeTruthy();
    expect(screen.getByTestId("rich-knowledge-card")).toBeTruthy();
    expect(screen.getAllByTestId("rich-choice-option")).toHaveLength(2);
    expect(screen.getByTestId("rich-date-input")).toBeTruthy();
    expect(
      (screen.getByTestId("rich-add-to-composer") as HTMLButtonElement).disabled,
    ).toBe(false);
  });

  it("选项值来源归一化后，点击仍生成正确的 ChoiceGroup 引用", () => {
    const line = `${RICH_LINE_PREFIX}${JSON.stringify({
      specVersion: 2,
      root: {
        type: "Stack",
        children: [
          {
            type: "ChoiceGroup",
            id: "next_watch",
            label: "看哪一部？",
            multiple: true,
            options: [
              { value: "604826", label: "作品甲" },
              { value: "400602", label: "作品乙" },
            ],
            defaultValue: ["400602"],
          },
          {
            type: "Button",
            label: "加入输入框草稿",
            action: "addSelectionToComposer",
            sources: ["604826", "400602"],
          },
        ],
      },
    })}`;
    renderParts(line);
    expect(screen.queryAllByTestId("rich-fallback")).toHaveLength(0);

    fireEvent.click(screen.getAllByTestId("rich-choice-option")[0]);
    fireEvent.click(screen.getByTestId("rich-add-to-composer"));
    expect(queueComposerReference).toHaveBeenCalledTimes(1);
    const reference = vi.mocked(queueComposerReference).mock.calls[0][0];
    expect(reference).toMatchObject({
      type: "ui_selection",
      title: "看哪一部？",
      target: { control_id: "next_watch" },
    });
    if (reference.target && "values" in reference.target) {
      expect(reference.target.values).toEqual(expect.arrayContaining(["604826", "400602"]));
    }
  });
});

describe("RichParts 交互 → ui_selection 引用", () => {
  it("选择后加入输入框，生成含 block_index=0 的 v2 引用", () => {
    renderParts(interactiveLine());

    fireEvent.click(screen.getByText("科幻"));
    fireEvent.click(screen.getByTestId("rich-add-to-composer"));

    expect(queueComposerReference).toHaveBeenCalledTimes(1);
    const reference = vi.mocked(queueComposerReference).mock.calls[0][0];
    expect(reference).toMatchObject({
      type: "ui_selection",
      target: {
        message_id: "entry-1",
        revision_id: "rev-1",
        block_index: 0,
        control_id: "genre",
        values: ["scifi"],
      },
      title: "题材",
      subtitle: "科幻",
    });
  });

  it("第二个富内容块的引用 block_index=1（按合法块序号）", () => {
    renderParts(`${interactiveLine()}\n${interactiveLine("第二个加入按钮")}`);

    const addButtons = screen.getAllByTestId("rich-add-to-composer");
    expect(addButtons).toHaveLength(2);
    // 每块各选一个选项后再点第二个块的提交按钮。
    const options = screen.getAllByTestId("rich-choice-option");
    fireEvent.click(options[0]);
    fireEvent.click(options[2]);
    fireEvent.click(addButtons[1]);

    const reference = vi.mocked(queueComposerReference).mock.calls[0][0];
    expect(reference.target).toMatchObject({
      block_index: 1,
      control_id: "genre",
      values: ["mystery"],
    });
  });

  it("未选择任何值时提交按钮可点，发送空值撤销引用；清空后仍可点", () => {
    renderParts(interactiveLine());
    const button = screen.getByTestId("rich-add-to-composer") as HTMLButtonElement;
    expect(button.disabled).toBe(false);
    fireEvent.click(button);
    expect(queueComposerReference).toHaveBeenCalledTimes(1);
    expect(vi.mocked(queueComposerReference).mock.calls[0][0]).toMatchObject({
      type: "ui_selection",
      title: "题材",
      subtitle: "",
      target: { control_id: "genre", values: [] },
    });
    vi.mocked(queueComposerReference).mockClear();

    const scifi = screen.getByRole("radio", { name: "科幻" });
    fireEvent.click(scifi);
    expect(scifi.getAttribute("aria-checked")).toBe("true");
    fireEvent.click(button);
    expect(vi.mocked(queueComposerReference).mock.calls[0][0].target).toMatchObject({
      control_id: "genre",
      values: ["scifi"],
    });
    vi.mocked(queueComposerReference).mockClear();

    fireEvent.click(scifi);
    expect(scifi.getAttribute("aria-checked")).toBe("false");
    expect(button.disabled).toBe(false);
    fireEvent.click(button);
    expect(vi.mocked(queueComposerReference).mock.calls[0][0].target).toMatchObject({
      control_id: "genre",
      values: [],
    });
  });
});

it("160 个码点的标题不改变后续选择引用序号", () => {
  const heading = { specVersion: 2, root: { type: "Heading", text: "a".repeat(159) + "🎬" } };
  renderParts(RICH_LINE_PREFIX + JSON.stringify(heading) + "\n" + interactiveLine());
  fireEvent.click(screen.getByText("科幻"));
  fireEvent.click(screen.getByTestId("rich-add-to-composer"));
  expect(vi.mocked(queueComposerReference).mock.calls[0][0].target).toMatchObject({ block_index: 1 });
});

it("纯文本保留交互块的问题、选项、日期范围和操作名称", () => {
  setGenuiPreferences({ displayMode: "text" });
  const children = [
    ...INTERACTIVE_SPEC.root.children.slice(1),
    { type: "DatePicker", label: "观影日期", id: "day", min: "2026-12-15" },
  ];
  renderParts(RICH_LINE_PREFIX + JSON.stringify({ specVersion: 2, root: { type: "Stack", children } }));
  const text = screen.getByTestId("rich-text-projection").textContent;
  for (const label of ["题材", "悬疑", "科幻", "加入输入框", "观影日期", "2026-12-15"]) {
    expect(text).toContain(label);
  }
});

it("纯文本保留图片说明、图表数值、表格行和时间线事件", () => {
  setGenuiPreferences({ displayMode: "text" });
  const children = [
    { type: "Image", alt: "电影海报", url: "https://image.tmdb.org/t/p/w500/a.jpg" },
    { type: "Chart", kind: "bar", series: [{ label: "增长", value: -5 }, { label: "其他", value: 2 }], unit: "%" },
    { type: "DataTable", columns: ["状态", "数量"], rows: [["看完", "8"]] },
    { type: "Timeline", items: [{ date: "2026-12-15", title: "首映" }] },
  ];
  renderParts(RICH_LINE_PREFIX + JSON.stringify({ specVersion: 2, root: { type: "Stack", children } }));
  const text = screen.getByTestId("rich-text-projection").textContent;
  for (const value of ["电影海报", "增长：-5%", "状态：看完", "数量：8", "2026-12-15", "首映"]) {
    expect(text).toContain(value);
  }
});
