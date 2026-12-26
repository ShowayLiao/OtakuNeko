/**
 * Comprehensive unit tests for #59 items 06, 08, 10, 11 (P5-B).
 * Covers lightweight media list, CJK Top-10 chart anti-overlap, read-only
 * schedule timeline strip provenance, and all 14 analytics components (A–N).
 */
import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import {
  AreaChart,
  CalendarHeatmap,
  ComparisonMatrix,
  DonutChart,
  HorizontalBarChart,
  LineTrendChart,
  MetricCard,
  PeriodicReportCard,
  RadarChart,
  RatingDistributionChart,
  ScatterChart,
  TagCloud,
  VerticalBarChart,
  WatchProgressBar,
} from "../analytics";
import type { MediaItem } from "../types";
import { ChartBlock } from "./ChartBlock";
import {
  computeVisibleTickStep,
  displayWidth,
  shouldUseHorizontalBar,
  truncateByWidth,
  wrapLabelByWidth,
} from "./chartUtils";
import { MediaCard } from "./MediaCard";
import { MediaCollectionBlock } from "./MediaCollectionBlock";
import {
  ScheduleTimelineStrip,
  buildTimetableHref,
  resolveScheduleProvenance,
  validateTimetableDate,
} from "./ScheduleTimelineStrip";

const LONG_CJK_TOP10 = [
  { label: "关于我转生变成史莱姆这档事 第三季", value: 96 },
  { label: "在地下城寻求邂逅是否搞错了什么 第五季", value: 88 },
  { label: "Re：从零开始的异世界生活 第三季 袭击篇", value: 84 },
  { label: "葬送的芙莉莲 第一季 旅途再启", value: 98 },
  { label: "药屋少女的呢喃 后宫谜案篇", value: 91 },
  { label: "迷宫饭 地城美食探索记", value: 87 },
  { label: "孤独摇滚！结束乐队巡演纪念篇", value: 94 },
  { label: "无职转生 ～到了异世界就拿出真本事～", value: 82 },
  { label: "紫罗兰永恒花园 外传 永远与自动手记人偶", value: 90 },
  { label: "命运石之门 0 β世界线观测记录", value: 86 },
];

const RICH_ITEM: MediaItem = {
  provider: "bangumi",
  provider_id: "400602",
  media_type: "anime",
  title: "葬送的芙莉莲",
  year: 2023,
  episodes: 28,
  genres: ["奇幻", "冒险", "治愈"],
  rating: { value: 9.2, scale: 10, source: "Bangumi" },
  recommendation: "节奏舒缓但情感后劲极强。",
  source_name: "Bangumi",
};

const SPARSE_ITEM: MediaItem = {
  provider: "local",
  provider_id: "local-99",
  media_type: "anime",
  title: "字段极简作品",
  source_name: "本地库",
};

describe("#59 item 06 — 轻量作品列表", () => {
  it("渲染可扫描行：加粗标题、星标评分、灰色元信息、低饱和标签，缺失字段不占位", () => {
    render(
      <MediaCollectionBlock
        node={{
          type: "MediaCollection",
          layout: "list",
          title: "本周推荐",
          items: [RICH_ITEM, SPARSE_ITEM],
        }}
      />,
    );

    const rows = screen.getAllByTestId("rich-media-card");
    expect(rows).toHaveLength(2);

    // Full item
    expect(rows[0].getAttribute("data-variant")).toBe("list");
    expect(within(rows[0]).getByRole("button", { name: /查看《葬送的芙莉莲》详情/ })).toBeTruthy();
    expect(within(rows[0]).getByTestId("rich-media-rating").textContent).toContain("9.2");
    expect(within(rows[0]).getByTestId("rich-media-meta").textContent).toContain("2023");
    expect(within(rows[0]).getByTestId("rich-media-meta").textContent).toContain("28 集");
    expect(within(rows[0]).getByText("奇幻")).toBeTruthy();
    expect(within(rows[0]).getByTestId("rich-media-quick-collect")).toBeTruthy();

    // Sparse item: no empty rating/tags/note placeholders
    expect(within(rows[1]).queryByTestId("rich-media-rating")).toBeNull();
    expect(within(rows[1]).queryByRole("list", { name: "类型" })).toBeNull();
    expect(rows[1].textContent).not.toContain("暂无评分");
    expect(rows[1].textContent).not.toContain("暂无标签");
  });

  it("缺少可靠 provider_id 时只读显示标题，不猜测匹配也不显示快捷收藏", () => {
    const onOpen = vi.fn();
    const onQuickCollect = vi.fn();
    render(
      <MediaCard
        item={{ ...SPARSE_ITEM, provider_id: "   " }}
        variant="list"
        onOpen={onOpen}
        onQuickCollect={onQuickCollect}
      />,
    );

    const row = screen.getByTestId("rich-media-card");
    expect(row.getAttribute("data-has-id")).toBe("0");
    expect(within(row).queryByRole("button", { name: /查看《/ })).toBeNull();
    expect(within(row).queryByTestId("rich-media-quick-collect")).toBeNull();
    expect(onOpen).not.toHaveBeenCalled();
    expect(onQuickCollect).not.toHaveBeenCalled();
  });

  it("渲染与重放不自动触发收藏写入；仅显式点击快捷收藏时调用回调", () => {
    const onQuickCollect = vi.fn();
    render(
      <MediaCollectionBlock
        node={{ type: "MediaCollection", layout: "list", items: [RICH_ITEM] }}
        onQuickCollect={onQuickCollect}
      />,
    );

    expect(onQuickCollect).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId("rich-media-quick-collect"));
    expect(onQuickCollect).toHaveBeenCalledTimes(1);
    expect(onQuickCollect).toHaveBeenCalledWith(RICH_ITEM);
  });

  it("未注入写回调时点击快捷收藏仅打开详情确认弹窗", () => {
    render(
      <MediaCollectionBlock
        node={{ type: "MediaCollection", layout: "list", items: [RICH_ITEM] }}
      />,
    );
    fireEvent.click(screen.getByTestId("rich-media-quick-collect"));
    expect(screen.getByRole("dialog")).toBeTruthy();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("作品列表标题与推荐语不执行 HTML/脚本注入", () => {
    const xss = '<img src=x onerror="alert(1)"><script>window.__xss=1</script>';
    const { container } = render(
      <MediaCard
        item={{ ...SPARSE_ITEM, title: xss, recommendation: xss, genres: [xss] }}
        variant="list"
        onOpen={() => {}}
      />,
    );
    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("img")).toBeNull();
    expect(container.textContent).toContain("<script>");
  });
});

describe("#59 item 08 — 图表防重叠（长中日文 Top 10 / 多视口宽度）", () => {
  it("长中日文 Top 10 条形图自动切换横向布局并保留完整标签与数值", () => {
    render(
      <ChartBlock
        node={{
          type: "Chart",
          kind: "bar",
          title: "最受欢迎新番 Top 10（长标题测试）",
          unit: "分",
          source: "合成统计",
          series: LONG_CJK_TOP10,
        }}
        dateRange="2026-01 至 2026-12"
      />,
    );

    const chart = screen.getByTestId("rich-chart");
    const body = chart.querySelector('[data-orientation="horizontal"]');
    expect(body).toBeTruthy();

    // Accessible fallback table holds every full CJK title and value
    const srTable = chart.querySelector("table.rich-sr-only");
    expect(srTable).toBeTruthy();
    for (const item of LONG_CJK_TOP10) {
      expect(srTable?.textContent).toContain(item.label);
      expect(srTable?.textContent).toContain(`${item.value}分`);
    }

    // Hover/focus updates tooltip with full title
    const firstRow = chart.querySelector(".rich-chart__hbar-row") as Element;
    fireEvent.focus(firstRow);
    expect(chart.querySelector(".rich-chart__tooltip")?.textContent).toContain(
      LONG_CJK_TOP10[0].label,
    );
  });

  it("宽度工具在 320 / 768 / 1280px 下正确计算换行、省略与刻度步长", () => {
    expect(displayWidth("葬送")).toBe(4);
    expect(displayWidth("AB")).toBe(2);
    expect(shouldUseHorizontalBar(LONG_CJK_TOP10.map((i) => i.label), 320)).toBe(true);
    expect(shouldUseHorizontalBar(LONG_CJK_TOP10.map((i) => i.label), 768)).toBe(true);
    expect(shouldUseHorizontalBar(LONG_CJK_TOP10.map((i) => i.label), 1280)).toBe(true);
    expect(shouldUseHorizontalBar(["A", "B"], 480)).toBe(false);

    const wrapped = wrapLabelByWidth("关于我转生变成史莱姆这档事 第三季", 14, 2);
    expect(wrapped.length).toBe(2);
    expect(wrapped[1].endsWith("…")).toBe(true);
    expect(truncateByWidth("超长动漫名称测试", 8)).toMatch(/…$/);

    expect(computeVisibleTickStep(10, 260, 56)).toBeGreaterThan(1);
    expect(computeVisibleTickStep(10, 1200, 56)).toBe(1);
  });

  it("环形图支持图例开关与放大弹窗，关闭后恢复焦点", () => {
    render(
      <ChartBlock
        node={{
          type: "Chart",
          kind: "pie",
          title: "类型占比",
          unit: "部",
          source: "本地库",
          series: [
            { label: "奇幻", value: 6 },
            { label: "科幻", value: 4 },
          ],
        }}
      />,
    );

    const legendButtons = screen.getAllByRole("button", { name: /奇幻|科幻/ });
    expect(legendButtons[0].getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(legendButtons[0]);
    expect(legendButtons[0].getAttribute("aria-pressed")).toBe("false");

    const expandBtn = screen.getByTestId("rich-chart-expand");
    expandBtn.focus();
    fireEvent.click(expandBtn);
    expect(screen.getByTestId("rich-chart-zoom-dialog").getAttribute("role")).toBe("dialog");

    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByTestId("rich-chart-zoom-dialog")).toBeNull();
    expect(document.activeElement).toBe(expandBtn);
  });
});

describe("#59 item 10 — 内嵌只读时间条", () => {
  it("校验 /Timetable 日期参数，非法日期与伪协议被剥离", () => {
    expect(validateTimetableDate("2026-12-26")).toBe("2026-12-26");
    expect(validateTimetableDate("2026-02-30")).toBeNull();
    expect(validateTimetableDate("javascript:alert(1)")).toBeNull();

    expect(buildTimetableHref("2026-12-26")).toBe("/Timetable?date=2026-12-26");
    expect(buildTimetableHref("2026-02-30")).toBe("/Timetable");
    expect(buildTimetableHref(undefined)).toBe("/Timetable");
  });

  it("未通过服务端验证时 committed 降级为 plan_preview，禁止伪造已添加", () => {
    expect(resolveScheduleProvenance("committed", false)).toBe("plan_preview");
    expect(resolveScheduleProvenance("committed", undefined)).toBe("plan_preview");
    expect(resolveScheduleProvenance("committed", true)).toBe("committed");

    render(
      <ScheduleTimelineStrip
        title="周六安排"
        provenance="committed"
        days={[
          {
            date: "2026-12-26",
            label: "周六",
            items: [
              {
                title: "葬送的芙莉莲",
                timeSlot: "20:00–20:24",
                episode: "第 5 话",
                durationMinutes: 24,
                status: "confirmed",
              },
            ],
          },
        ]}
      />,
    );

    const strip = screen.getByTestId("rich-schedule-strip");
    expect(strip.getAttribute("data-readonly")).toBe("true");
    expect(strip.getAttribute("data-provenance")).toBe("plan_preview");
    expect(screen.getByTestId("rich-schedule-provenance").textContent).toBe("计划预览");
    expect(strip.textContent).not.toContain("已添加");
    expect(strip.textContent).toContain("未确认");
    expect(screen.getByTestId("rich-schedule-timetable-link").getAttribute("href")).toBe(
      "/Timetable?date=2026-12-26",
    );
  });

  it("服务端已验证时显示已添加，queried 显示查询时间，空安排显示诚实空态", () => {
    const { rerender } = render(
      <ScheduleTimelineStrip
        provenance="committed"
        serverVerified
        days={[
          {
            date: "2026-12-26",
            items: [{ title: "迷宫饭", episode: "第 1 话", durationMinutes: 75, status: "confirmed" }],
          },
        ]}
      />,
    );
    expect(screen.getByTestId("rich-schedule-provenance").textContent).toBe("已添加");
    expect(screen.getByTestId("rich-schedule-strip").textContent).toContain("1小时15分");
    expect(screen.getByTestId("rich-schedule-strip").textContent).toContain("已确认");

    rerender(
      <ScheduleTimelineStrip
        provenance="queried"
        queriedAt="2026-12-26 12:00"
        days={[{ date: "invalid-date", items: [] }]}
      />,
    );
    expect(screen.getByTestId("rich-schedule-provenance").textContent).toBe("查询时的安排");
    expect(screen.getByTestId("rich-schedule-strip").textContent).toContain("2026-12-26 12:00");
    expect(screen.getByRole("status").textContent).toContain("暂无安排记录");
    expect(screen.getByTestId("rich-schedule-timetable-link").getAttribute("href")).toBe(
      "/Timetable",
    );
  });
});

describe("#59 item 11 — 数据分析组件 A–N", () => {
  it("渲染 A/B/C/E/F 基础分析组件及来源、日期区间", () => {
    render(
      <>
        <MetricCard
          title="本周概览"
          source="本地记录"
          dateRange="2026-12-20 至 2026-12-26"
          items={[{ label: "观看集数", value: 12, unit: "集", delta: "+3" }]}
        />
        <HorizontalBarChart
          title="横条"
          source="本地"
          series={[{ label: "奇幻", value: 8 }]}
          unit="部"
        />
        <VerticalBarChart
          title="纵柱"
          source="本地"
          series={[{ label: "周一", value: 2 }]}
          unit="集"
        />
        <DonutChart
          title="占比"
          source="本地"
          series={[{ label: "动画", value: 5 }, { label: "电影", value: 2 }]}
          unit="部"
        />
        <ComparisonMatrix
          title="对比"
          source="本地"
          columns={[{ key: "name", label: "名称" }, { key: "score", label: "评分(分)" }]}
          rows={[{ cells: ["A", "8.8"], highlight: true }]}
        />
      </>,
    );

    expect(screen.getByTestId("rich-metric-card").textContent).toContain("12集");
    expect(screen.getByTestId("rich-metric-card").textContent).toContain("2026-12-20 至 2026-12-26");
    expect(screen.getAllByTestId("rich-chart").length).toBe(3);
    expect(screen.getByTestId("rich-comparison-matrix").textContent).toContain("8.8");
  });

  it("D 折线图与 G 面积图对缺测点保持断口，绝不补零", () => {
    const gapSeries = [
      {
        key: "eps",
        label: "集数",
        points: [
          { label: "周一", value: 2 },
          { label: "周二", value: 3 },
          { label: "周三", value: null },
          { label: "周四", value: 4 },
          { label: "周五", value: 5 },
        ],
      },
    ];

    render(
      <>
        <LineTrendChart title="折线" source="本地" series={gapSeries} unit="集" />
        <AreaChart title="面积" source="本地" series={gapSeries} unit="集" />
      </>,
    );

    expect(screen.getAllByTestId("rich-line-segment")).toHaveLength(2);
    expect(screen.getAllByTestId("rich-area-segment")).toHaveLength(2);
    expect(screen.getByTestId("rich-line-trend").querySelector("table.rich-sr-only")?.textContent).toContain("缺测");
  });

  it("H 雷达图不足 3 维时诚实提示；>= 3 维正常渲染", () => {
    const { rerender } = render(
      <RadarChart
        title="偏好"
        dimensions={[{ key: "a", label: "奇幻" }, { key: "b", label: "科幻" }]}
        series={[{ key: "s1", label: "本人", values: { a: 8, b: 6 } }]}
      />,
    );
    expect(screen.getByTestId("rich-analytics-empty").textContent).toContain("至少需要 3 个");

    rerender(
      <RadarChart
        title="偏好"
        max={10}
        dimensions={[
          { key: "a", label: "奇幻" },
          { key: "b", label: "科幻" },
          { key: "c", label: "悬疑" },
        ]}
        series={[{ key: "s1", label: "本人", values: { a: 8, b: 6, c: 9 } }]}
      />,
    );
    expect(screen.getByTestId("rich-radar-chart").querySelector("svg")).toBeTruthy();
  });

  it("I 热力图明确区分 0 与未知（null/undefined）", () => {
    render(
      <CalendarHeatmap
        title="活跃度"
        source="本地"
        days={[
          { date: "2026-12-24", count: null },
          { date: "2026-12-25", count: 0 },
          { date: "2026-12-26", count: 3 },
        ]}
      />,
    );
    const map = screen.getByTestId("rich-calendar-heatmap");
    const cells = map.querySelectorAll(".rich-heatmap__cell");
    expect(cells[0].getAttribute("data-level")).toBe("unknown");
    expect(cells[0].getAttribute("aria-label")).toContain("未知");
    expect(cells[1].getAttribute("data-level")).toBe("0");
    expect(cells[1].getAttribute("aria-label")).toContain("0集");
    expect(cells[2].getAttribute("data-level")).toBe("4");
  });

  it("J 进度条在总量未知时仅显示已完成量，不伪造百分比", () => {
    const { rerender } = render(
      <WatchProgressBar label="海贼王" completed={120} total={null} unit="集" />,
    );
    expect(screen.getByTestId("rich-progress-value").textContent).toContain("总量未知");
    expect(screen.queryByRole("progressbar")).toBeNull();

    rerender(<WatchProgressBar label="葬送的芙莉莲" completed={14} total={28} unit="集" />);
    expect(screen.getByTestId("rich-progress-value").textContent).toContain("50%");
    expect(screen.getByRole("progressbar").getAttribute("aria-valuenow")).toBe("14");
  });

  it("K 评分分布图、L 散点图、M 标签云、N 月/年报卡片均正常渲染并包含缺失声明", () => {
    const onSelectTag = vi.fn();
    const { container } = render(
      <PeriodicReportCard
        period="month"
        title="2026 年 12 月观影月报"
        dateRange="2026-12-01 至 2026-12-31"
        source="本地库（脱敏）"
        summary="本月完成多部新番。"
        metrics={[{ label: "总时长", value: 18, unit: "小时" }]}
        missingRanges={["2026-12-10 至 2026-12-12"]}
      >
        <RatingDistributionChart
          title="评分分布"
          bins={[
            { range: "0–4", count: 1 },
            { range: "5–7", count: 3 },
            { range: "8–10", count: 6 },
          ]}
        />
        <ScatterChart
          title="时长 vs 评分"
          xLabel="集数"
          yLabel="评分"
          xUnit="集"
          yUnit="分"
          series={[{ key: "a", label: "动画", points: [{ x: 12, y: 8.5, label: "作品A" }] }]}
        />
        <TagCloud
          title="常用标签"
          tags={[
            { label: "奇幻", weight: 8 },
            { label: "日常", weight: 3 },
          ]}
          onSelectTag={onSelectTag}
        />
      </PeriodicReportCard>,
    );

    expect(screen.getByTestId("rich-report-card").textContent).toContain("月度报告");
    expect(screen.getByTestId("rich-report-missing").textContent).toContain("未计为零");
    expect(screen.getByTestId("rich-rating-distribution").textContent).toContain("8–10");
    expect(screen.getByTestId("rich-scatter-chart").querySelector("svg")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: /奇幻：8次/ }));
    expect(onSelectTag).toHaveBeenCalledWith({ label: "奇幻", weight: 8 });
    expect(container.querySelector("script")).toBeNull();
  });

  it("空数据状态诚实提示，不伪造数据", () => {
    render(
      <>
        <MetricCard items={[]} title="空指标" />
        <CalendarHeatmap days={[]} title="空热力图" />
        <RatingDistributionChart bins={[]} title="空分布" />
        <ScatterChart series={[]} xLabel="X" yLabel="Y" title="空散点" />
        <TagCloud tags={[{ label: "零权重", weight: 0 }]} title="空标签" />
      </>,
    );
    expect(screen.getAllByTestId("rich-analytics-empty")).toHaveLength(5);
  });
});
