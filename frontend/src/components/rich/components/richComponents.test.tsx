import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ChartBlock } from "./ChartBlock";
import { ComparisonTableBlock } from "./ComparisonTableBlock";
import { DataTableBlock } from "./DataTableBlock";
import { DividerBlock } from "./DividerBlock";
import { HeadingBlock } from "./HeadingBlock";
import { ImageBlock } from "./ImageBlock";
import { LEAF_COMPONENTS } from "./index";
import { KnowledgeCardBlock } from "./KnowledgeCardBlock";
import { MediaCard } from "./MediaCard";
import { MediaCollectionBlock } from "./MediaCollectionBlock";
import { MediaDetailBlock } from "./MediaDetailBlock";
import { PersonProfileBlock } from "./PersonProfileBlock";
import { ProcessStepsBlock } from "./ProcessStepsBlock";
import { StatsBlock } from "./StatsBlock";
import { TextBlock } from "./TextBlock";
import { TimelineBlock } from "./TimelineBlock";
import type { MediaItem } from "../types";

const ITEM: MediaItem = {
  provider: "tmdb",
  provider_id: "550",
  media_type: "movie",
  title: "搏击俱乐部",
  original_title: "Fight Club",
  poster_url: "https://image.tmdb.org/t/p/w500/poster.jpg",
  year: 1999,
  genres: ["剧情", "悬疑"],
  rating: { value: 8.8, scale: 10, source: "tmdb" },
  overview: "一个失眠的白领遇上了肥皂商人。",
  directors: ["大卫·芬奇"],
  cast: ["爱德华·诺顿", "布拉德·皮特"],
  source_name: "TMDB",
  source_url: "https://www.themoviedb.org/movie/550",
};

const BARE_ITEM: MediaItem = {
  provider: "local",
  provider_id: "local-1",
  media_type: "anime",
  title: "无海报作品",
  source_name: "本地库",
};

describe("媒体卡", () => {
  it("renders title, source and rating badge without fabricating fields", () => {
    render(<MediaCard item={ITEM} onOpen={() => {}} />);
    const card = screen.getByTestId("rich-media-card");
    expect(within(card).getByTestId("rich-media-title").textContent).toBe("搏击俱乐部");
    expect(within(card).getByText("TMDB")).toBeTruthy();
    expect(within(card).getByTestId("rich-media-rating").textContent).toContain("8.8");
    expect(card.getAttribute("data-fallback")).toBeNull();
    const img = screen.getByTestId("rich-media-poster") as HTMLImageElement;
    expect(img.getAttribute("loading")).toBe("lazy");
    expect(img.getAttribute("referrerpolicy")).toBe("no-referrer");
  });

  it("marks data-fallback and keeps title/source when the poster is missing", () => {
    render(<MediaCard item={BARE_ITEM} onOpen={() => {}} />);
    const card = screen.getByTestId("rich-media-card");
    expect(card.getAttribute("data-fallback")).toBe("1");
    expect(screen.getByTestId("rich-media-poster-fallback")).toBeTruthy();
    expect(within(card).getByTestId("rich-media-title").textContent).toBe("无海报作品");
    expect(screen.queryByTestId("rich-media-rating")).toBeNull();
  });

  it("shows a placeholder source when source_name is blank", () => {
    render(<MediaCard item={{ ...ITEM, source_name: "" }} onOpen={() => {}} />);
    expect(within(screen.getByTestId("rich-media-card")).getByText("未知来源")).toBeTruthy();
  });

  it("degrades to the placeholder when the poster fails to load", () => {
    render(<MediaCard item={ITEM} onOpen={() => {}} />);
    const card = screen.getByTestId("rich-media-card");
    fireEvent.error(screen.getByTestId("rich-media-poster"));
    expect(screen.getByTestId("rich-media-poster-fallback")).toBeTruthy();
    expect(card.getAttribute("data-fallback")).toBe("1");
  });

  it("opens the in-chat dialog, closes on Escape and restores focus to the trigger", () => {
    render(
      <MediaCollectionBlock
        node={{ type: "MediaCollection", title: "推荐", layout: "grid", items: [ITEM, BARE_ITEM] }}
      />,
    );
    const trigger = screen.getAllByRole("button", { name: /查看《.+》详情/ })[0];
    trigger.focus();
    fireEvent.click(trigger);

    const dialog = screen.getByRole("dialog");
    expect(dialog.getAttribute("aria-modal")).toBe("true");
    expect(within(dialog).getByText("搏击俱乐部")).toBeTruthy();
    expect(document.activeElement).toBe(screen.getByTestId("rich-detail-close"));

    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByTestId("rich-detail-panel")).toBeNull();
    expect(document.activeElement).toBe(trigger);
  });

  it("traps Tab focus inside the dialog", () => {
    render(<MediaCollectionBlock node={{ type: "MediaCollection", items: [ITEM] }} />);
    fireEvent.click(screen.getByRole("button", { name: /查看《搏击俱乐部》详情/ }));
    const dialog = screen.getByRole("dialog");
    const close = screen.getByTestId("rich-detail-close");
    const link = within(dialog).getByRole("link", { name: "查看来源" });

    link.focus();
    fireEvent.keyDown(document, { key: "Tab" });
    expect(document.activeElement).toBe(close);

    close.focus();
    fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
    expect(document.activeElement).toBe(link);
  });

  it("closes the dialog from the close button", () => {
    render(<MediaDetailBlock node={{ type: "MediaDetail", item: ITEM }} />);
    expect(screen.queryByRole("dialog")).toBeNull();
    // The detail leaf is inline; the close button belongs to the dialog opened by a card.
    render(
      <MediaCollectionBlock node={{ type: "MediaCollection", items: [ITEM] }} />,
    );
    fireEvent.click(screen.getByRole("button", { name: /查看《搏击俱乐部》详情/ }));
    fireEvent.click(screen.getByTestId("rich-detail-close"));
    expect(screen.queryByTestId("rich-detail-panel")).toBeNull();
  });
});

describe("媒体详情", () => {
  it("renders overview, recommendation label, facts and sections", () => {
    render(
      <MediaDetailBlock
        node={{
          type: "MediaDetail",
          item: { ...ITEM, recommendation: "适合喜欢心理惊悚的观众。" },
          sections: [{ title: "幕后", text: "改编自同名小说。" }],
        }}
      />,
    );
    expect(screen.getByTestId("rich-media-detail")).toBeTruthy();
    expect(screen.getByText("适合喜欢心理惊悚的观众。")).toBeTruthy();
    expect(screen.getByText("推荐理由")).toBeTruthy();
    expect(screen.getByText("导演")).toBeTruthy();
    expect(screen.getByText("改编自同名小说。")).toBeTruthy();
    expect(screen.getByTestId("rich-media-rating").textContent).toContain("8.8");
  });

  it("shows 未知来源 in the detail eyebrow when source_name is blank", () => {
    render(
      <MediaDetailBlock node={{ type: "MediaDetail", item: { ...ITEM, source_name: "  " } }} />,
    );
    expect(screen.getAllByText("未知来源").length).toBeGreaterThan(0);
  });
});

describe("通用叶子组件", () => {
  it("renders a long comparison table with one highlighted row", () => {
    render(
      <ComparisonTableBlock
        node={{
          type: "ComparisonTable",
          columns: [
            { key: "name", label: "方案" },
            { key: "cost", label: "成本" },
          ],
          rows: [
            { cells: ["A", "低"] },
            { cells: ["B", "中"], highlight: true },
          ],
        }}
      />,
    );
    const table = screen.getByTestId("rich-comparison-table");
    expect(within(table).getAllByRole("row")).toHaveLength(3);
    expect(table.querySelector(".rich-table__row--highlight")?.textContent).toContain("B");
  });

  it("renders a data table with column headers", () => {
    render(
      <DataTableBlock
        node={{
          type: "DataTable",
          columns: [
            { key: "year", label: "年份" },
            { key: "count", label: "数量" },
          ],
          rows: [{ cells: ["2024", "12"] }, { cells: ["2025", "18"] }],
        }}
      />,
    );
    const table = screen.getByTestId("rich-data-table");
    expect(within(table).getAllByRole("row")).toHaveLength(3);
    expect(within(table).getAllByRole("columnheader")).toHaveLength(2);
  });

  it("marks numeric columns right-aligned in a 10-row score distribution DataTable", () => {
    const scores = [
      ["10", "42"],
      ["9", "318"],
      ["8", "1,245"],
      ["7", "2,310"],
      ["6", "980"],
      ["5", "215"],
      ["4", "64"],
      ["3", "19"],
      ["2", "7"],
      ["1", "3"],
    ];
    render(
      <DataTableBlock
        node={{
          type: "DataTable",
          columns: [
            { key: "score", label: "分数" },
            { key: "label", label: "说明" },
            { key: "count", label: "人数" },
          ],
          rows: scores.map(([score, count]) => ({ cells: [score, `${score}分档`, count] })),
        }}
      />,
    );
    const table = screen.getByTestId("rich-data-table");
    const headers = within(table).getAllByRole("columnheader");
    expect(headers[0].className).toContain("rich-table__cell--numeric");
    expect(headers[0].getAttribute("data-numeric")).toBe("true");
    expect(headers[1].getAttribute("data-numeric")).toBeNull();
    expect(headers[2].className).toContain("rich-table__cell--numeric");
    expect(headers[2].getAttribute("data-numeric")).toBe("true");
    expect(within(table).getAllByRole("row")).toHaveLength(11);
  });

  it("renders bar, line and pie charts with aria summaries and sr-only values", () => {
    for (const kind of ["bar", "line", "pie"] as const) {
      const { unmount } = render(
        <ChartBlock
          node={{
            type: "Chart",
            kind,
            title: "历年评分",
            unit: "分",
            source: "TMDB",
            series: [
              { label: "2023", value: 7.8 },
              { label: "2024", value: 8.4 },
            ],
          }}
        />,
      );
      const chart = screen.getByTestId("rich-chart");
      const svg = chart.querySelector("svg");
      expect(svg?.getAttribute("role")).toBe("img");
      expect(svg?.getAttribute("aria-label")).toContain(
        kind === "bar" ? "柱状图" : kind === "line" ? "趋势图" : "占比图",
      );
      expect(chart.textContent).toContain("2023：7.8分");
      expect(chart.querySelector(".rich-sr-only")?.textContent).toContain("2024：8.4分");
      unmount();
    }
  });

  it("renders timeline and process steps as ordered lists", () => {
    render(
      <>
        <TimelineBlock
          node={{
            type: "Timeline",
            title: "发展史",
            items: [
              { date: "1999", title: "首映", description: "威尼斯电影节" },
              { title: "后续" },
            ],
          }}
        />
        <ProcessStepsBlock
          node={{
            type: "ProcessSteps",
            title: "观看顺序",
            steps: [{ title: "第一步", description: "看正片" }, { title: "第二步" }],
          }}
        />
      </>,
    );
    const timeline = screen.getByTestId("rich-timeline");
    expect(timeline.querySelectorAll("li")).toHaveLength(2);
    expect(within(timeline).getByText("首映")).toBeTruthy();
    const steps = screen.getByTestId("rich-process-steps");
    expect(steps.querySelectorAll("li")).toHaveLength(2);
    expect(within(steps).getByText("第一步")).toBeTruthy();
  });

  it("renders heading, text, divider, image and stats", () => {
    render(
      <>
        <HeadingBlock node={{ type: "Heading", level: 2, text: "本周推荐" }} />
        <TextBlock node={{ type: "Text", text: "只看文字", tone: "secondary" }} />
        <DividerBlock />
        <ImageBlock node={{ type: "Image", url: "https://image.tmdb.org/t/p/w500/x.jpg", alt: "剧照", caption: "剧照说明" }} />
        <StatsBlock node={{ type: "Stats", items: [{ label: "作品数", value: "12", unit: "部" }] }} />
      </>,
    );
    expect(screen.getByRole("heading", { level: 2 }).textContent).toBe("本周推荐");
    expect(screen.getByText("只看文字")).toBeTruthy();
    expect(document.querySelector(".rich-divider")).toBeTruthy();
    expect(screen.getByText("剧照说明")).toBeTruthy();
    expect(screen.getByTestId("rich-stats").textContent).toContain("12部");
  });

  it("renders knowledge card and person profile with avatar placeholder", () => {
    render(
      <>
        <KnowledgeCardBlock
          node={{ type: "KnowledgeCard", title: "赛博朋克", summary: "科幻分支。", points: ["霓虹", "义体"], source: "维基" }}
        />
        <PersonProfileBlock
          node={{ type: "PersonProfile", name: "大卫·芬奇", role: "导演", facts: [{ label: "出生", value: "1962" }] }}
        />
      </>,
    );
    expect(screen.getByTestId("rich-knowledge-card").textContent).toContain("赛博朋克");
    const person = screen.getByTestId("rich-person-profile");
    expect(person.textContent).toContain("大卫·芬奇");
    expect(within(person).getByTestId("rich-image-fallback")).toBeTruthy();
  });

  it("never injects raw HTML from text or table cells", () => {
    const payload = '<img src=x onerror="window.__pwned=1"><script>window.__pwned=2</script>';
    const { container } = render(
      <>
        <TextBlock node={{ type: "Text", text: payload }} />
        <DataTableBlock
          node={{
            type: "DataTable",
            columns: [{ key: "c", label: "内容" }],
            rows: [{ cells: [payload] }],
          }}
        />
      </>,
    );
    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("img")).toBeNull();
    expect(container.textContent).toContain("<script>");
  });

  it("registers exactly the 14 display leaves", () => {
    expect(Object.keys(LEAF_COMPONENTS).sort()).toEqual(
      [
        "Chart",
        "ComparisonTable",
        "DataTable",
        "Divider",
        "Heading",
        "Image",
        "KnowledgeCard",
        "MediaCollection",
        "MediaDetail",
        "PersonProfile",
        "ProcessSteps",
        "Stats",
        "Text",
        "Timeline",
      ].sort(),
    );
  });
});

describe("有符号图表", () => {
  const series = [{ label: "A", value: -5 }, { label: "B", value: 5 }];
  it("柱形以零轴为界向上下延伸", () => {
    const { container } = render(<ChartBlock node={{ type: "Chart", kind: "bar", series }} />);
    const zero = Number(container.querySelector("line")?.getAttribute("y1"));
    const [negative, positive] = container.querySelectorAll("rect");
    expect(Number(negative.getAttribute("y"))).toBe(zero);
    expect(Number(negative.getAttribute("height"))).toBeGreaterThan(0);
    expect(Number(positive.getAttribute("y"))).toBeLessThan(zero);
  });
  it.each([[-5, 5], [-5, -1], [0, 0]])("折线点 %s、%s 落在绘图区", (a, b) => {
    const { container } = render(<ChartBlock node={{ type: "Chart", kind: "line",
      series: [{ label: "A", value: a }, { label: "B", value: b }] }} />);
    const points = container.querySelectorAll("circle");
    expect(points).toHaveLength(2);
    for (const point of points) {
      const y = Number(point.getAttribute("cy"));
      expect(y).toBeGreaterThanOrEqual(0);
      expect(y).toBeLessThan(220);
    }
  });
  it("饼图含负值时保留原值，不计算误导性百分比", () => {
    render(<ChartBlock node={{ type: "Chart", kind: "pie", unit: "分", series }} />);
    const table = screen.getByRole("table");
    expect(table.textContent).toContain("-5分");
    expect(table.textContent).not.toContain("%");
  });
});
