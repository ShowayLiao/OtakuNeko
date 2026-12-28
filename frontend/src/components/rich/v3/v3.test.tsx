/**
 * Rich Content Output Protocol v3 — comprehensive unit, render, security &
 * MessageList dispatch test suite (RFC-rich-content-v3 / ADR-0052 Phase B).
 */
import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { queueComposerReference } from "@/components/chat/composerReferenceQueue";
import MessageList, { type MessageListMessage } from "@/components/chat/MessageList";
import { clearGenuiAnswerSelections } from "@/components/genui/cardState";
import { GENUI_LINE_PREFIX } from "@/components/genui/schema";
import {
  ALLOWED_SETTINGS_NAV_SECTIONS,
  createNavReturnContext,
} from "@/lib/navigation/restrictedTargets";

import RichParts from "../RichParts";
import { clearRichParseCache, RICH_DEGRADED_HINT } from "../parse";
import { resetGenuiPreferences, setGenuiPreferences } from "../preferences";
import { RICH_LINE_PREFIX } from "../schema";
import {
  clearRichV3ParseCache,
  parseRichV3Parts,
  RICH_V3_PREFIX,
  summarizeRichV3Block,
  validateRichV3Line,
  validateRichV3Payload,
} from "./index";

vi.mock("@/services/media/detailController", () => ({
  openMediaDetail: vi.fn(),
}));

vi.mock("@/components/chat/composerReferenceQueue", () => ({
  queueComposerReference: vi.fn(),
}));

function v3Line(root: unknown): string {
  return `${RICH_V3_PREFIX}${JSON.stringify({ specVersion: 3, root })}`;
}

beforeEach(() => {
  clearRichParseCache();
  clearRichV3ParseCache();
  clearGenuiAnswerSelections("msg-v3");
  resetGenuiPreferences();
  vi.mocked(queueComposerReference).mockClear();
});

// ---------------------------------------------------------------------------
// 1. Positive renders: Navigate (6 targets), ScheduleTimeline, Analytics G-N, OQ-6
// ---------------------------------------------------------------------------

describe("RichParts v3 positive rendering", () => {
  it("renders all 6 restricted Navigate targets and fires onNavigate only when committed", () => {
    const onNavigate = vi.fn();
    const returnContext = createNavReturnContext({
      sessionId: "sess-1",
      scrollTop: 120,
      fromPath: "/chat",
    });

    const content = [
      v3Line({ type: "Navigate", target: "settings", params: { section: "ai.models" } }),
      v3Line({ type: "Navigate", target: "collection", params: { category: "anime" } }),
      v3Line({ type: "Navigate", target: "timeline", params: { date: "2026-12-26" } }),
      v3Line({ type: "Navigate", target: "searchWorks" }),
      v3Line({ type: "Navigate", target: "addWork" }),
      v3Line({ type: "Navigate", target: "addSchedule" }),
    ].join("\n");

    render(
      <RichParts
        specVersion={3}
        messageId="msg-v3"
        revisionId="rev-1"
        content={content}
        enabled
        streaming={false}
        interactive
        committed
        readOnly={false}
        returnContext={returnContext}
        onNavigate={onNavigate}
      />,
    );

    const buttons = screen.getAllByTestId("restricted-nav-button") as HTMLButtonElement[];
    expect(buttons).toHaveLength(6);
    expect(buttons.map((b) => b.dataset.navTarget)).toEqual([
      "settings",
      "collection",
      "timeline",
      "searchWorks",
      "addWork",
      "addSchedule",
    ]);

    for (const button of buttons) {
      expect(button.disabled).toBe(false);
      fireEvent.click(button);
    }

    expect(onNavigate).toHaveBeenCalledTimes(6);
    expect(onNavigate.mock.calls[0][0]).toMatchObject({
      kind: "route",
      target: "settings",
      href: "/console/models",
    });
    expect(onNavigate.mock.calls[0][1]).toEqual(returnContext);
    expect(onNavigate.mock.calls[2][0]).toMatchObject({
      kind: "route",
      target: "timeline",
      href: "/Timetable?date=2026-12-26",
    });
    expect(onNavigate.mock.calls[5][0]).toMatchObject({
      kind: "modal",
      target: "addSchedule",
      action: "addSchedule",
    });
    // Clicking Navigate never writes composer references.
    expect(queueComposerReference).not.toHaveBeenCalled();
  });

  it("validates all 14 allowlisted settings.section entries", () => {
    expect(ALLOWED_SETTINGS_NAV_SECTIONS).toHaveLength(14);
    for (const section of ALLOWED_SETTINGS_NAV_SECTIONS) {
      const result = validateRichV3Line(
        v3Line({ type: "Navigate", target: "settings", params: { section } }),
      );
      expect(result.ok, `section=${section}`).toBe(true);
    }
  });

  it("renders ScheduleTimeline for preview, queried, unverified committed (fail-closed), and server-verified committed", () => {
    const previewLine = v3Line({
      type: "ScheduleTimeline",
      title: "周末计划",
      provenance: "plan_preview",
      days: [
        {
          date: "2026-12-26",
          label: "周六",
          items: [{ timeSlot: "20:00", title: "示例动画", episode: "第 1 集", durationMinutes: 24 }],
        },
      ],
    });
    const queriedLine = v3Line({
      type: "ScheduleTimeline",
      title: "今日日程",
      provenance: "queried",
      queriedAt: "2026-12-26 10:00",
      days: [
        {
          date: "2026-12-26",
          items: [{ title: "剧场版" }],
        },
      ],
    });
    const committedLine = v3Line({
      type: "ScheduleTimeline",
      title: "已提交日程",
      provenance: "committed",
      days: [
        {
          date: "2026-12-27",
          items: [{ id: "s1", title: "新番首播", status: "confirmed" }],
        },
      ],
    });

    // Without serverVerified: committed downgrades to plan_preview and confirmed -> unconfirmed.
    const unverified = render(
      <RichParts
        specVersion={3}
        messageId="msg-v3"
        revisionId="rev-1"
        content={[previewLine, queriedLine, committedLine].join("\n")}
        enabled
        streaming={false}
        interactive
      />,
    );

    const strips = screen.getAllByTestId("rich-schedule-strip");
    expect(strips).toHaveLength(3);
    expect(strips[0].dataset.provenance).toBe("plan_preview");
    expect(strips[0].dataset.readonly).toBe("true");
    expect(strips[1].dataset.provenance).toBe("queried");
    expect(strips[2].dataset.provenance).toBe("plan_preview");
    const badges = screen.getAllByTestId("rich-schedule-provenance");
    expect(badges.map((b) => b.textContent)).toEqual([
      "计划预览",
      "查询时的安排",
      "计划预览",
    ]);
    expect(strips[2].querySelector('[data-status="unconfirmed"]')).not.toBeNull();
    expect(strips[2].querySelector('[data-status="confirmed"]')).toBeNull();
    const links = screen.getAllByTestId("rich-schedule-timetable-link") as HTMLAnchorElement[];
    expect(links[0].getAttribute("href")).toBe("/Timetable?date=2026-12-26");
    unverified.unmount();

    // With trusted out-of-band serverVerified={true}: committed displays 已添加 & 已确认.
    render(
      <RichParts
        specVersion={3}
        messageId="msg-v3"
        revisionId="rev-1"
        content={committedLine}
        enabled
        streaming={false}
        interactive
        serverVerified
      />,
    );
    const verifiedStrip = screen.getByTestId("rich-schedule-strip");
    expect(verifiedStrip.dataset.provenance).toBe("committed");
    expect(screen.getByTestId("rich-schedule-provenance").textContent).toBe("已添加");
    expect(verifiedStrip.querySelector('[data-status="confirmed"]')).not.toBeNull();
  });

  it("renders all 8 extended analytics components (G-I, J, K-N) inside RichParts v3", () => {
    const blocks = [
      // G — AreaChart (with null gap)
      v3Line({
        type: "AreaChart",
        title: "月度观看面积图",
        unit: "集",
        source: "本地观影记录",
        dateRange: "2026-01 至 2026-04",
        series: [
          {
            key: "anime",
            label: "动画",
            points: [
              { label: "1月", value: 12 },
              { label: "2月", value: null },
              { label: "3月", value: 18 },
            ],
          },
        ],
      }),
      // H — RadarChart
      v3Line({
        type: "RadarChart",
        title: "题材偏好雷达",
        max: 10,
        dimensions: [
          { key: "scifi", label: "科幻" },
          { key: "mystery", label: "悬疑" },
          { key: "slice", label: "日常" },
        ],
        series: [
          {
            key: "y2026",
            label: "2026",
            values: { scifi: 9, mystery: 7, slice: null },
          },
        ],
      }),
      // I — CalendarHeatmap (distinguishing 0 vs null)
      v3Line({
        type: "CalendarHeatmap",
        title: "活跃日历",
        unit: "集",
        days: [
          { date: "2026-12-24", count: 0 },
          { date: "2026-12-25", count: null },
          { date: "2026-12-26", count: 3 },
        ],
      }),
      // J — WatchProgressBar (with known total and unknown null total)
      v3Line({
        type: "Stack",
        children: [
          {
            type: "WatchProgressBar",
            label: "已知总集数",
            completed: 6,
            total: 12,
            unit: "集",
          },
          {
            type: "WatchProgressBar",
            label: "未知总集数",
            completed: 8,
            total: null,
            unit: "集",
          },
        ],
      }),
      // K — RatingDistribution
      v3Line({
        type: "RatingDistribution",
        title: "评分分布",
        unit: "部",
        bins: [
          { range: "6-7", min: 6, max: 7, count: 4 },
          { range: "8-10", min: 8, max: 10, count: 11 },
        ],
      }),
      // L — ScatterChart
      v3Line({
        type: "ScatterChart",
        title: "集数与评分",
        xLabel: "集数",
        yLabel: "评分",
        xUnit: "集",
        yUnit: "分",
        series: [
          {
            key: "tv",
            label: "番剧",
            points: [
              { x: 12, y: 8.5, label: "作品A" },
              { x: 24, y: 9.2, label: "作品B" },
            ],
          },
        ],
      }),
      // M — TagCloud
      v3Line({
        type: "TagCloud",
        title: "高频标签",
        tags: [
          { label: "科幻", weight: 10 },
          { label: "治愈", weight: 5 },
        ],
      }),
      // N — PeriodicReport with read-only analytics children
      v3Line({
        type: "PeriodicReport",
        period: "year",
        title: "2026 年度观影报告",
        dateRange: "2026-01-01 至 2026-12-31",
        source: "本地观影记录",
        summary: "全年共完成 42 部作品。",
        metrics: [{ label: "完结作品", value: 42, unit: "部", delta: "+6" }],
        missingRanges: ["2026-02"],
        children: [
          { type: "Text", text: "年度亮点" },
          {
            type: "TagCloud",
            tags: [{ label: "原创新番", weight: 8 }],
          },
        ],
      }),
    ].join("\n");

    render(
      <RichParts
        specVersion={3}
        messageId="msg-v3"
        revisionId="rev-1"
        content={blocks}
        enabled
        streaming={false}
        interactive
      />,
    );

    expect(screen.queryAllByTestId("rich-fallback")).toHaveLength(0);
    expect(screen.getAllByTestId("rich-block")).toHaveLength(8);
    expect(screen.getByTestId("rich-area-chart")).toBeTruthy();
    expect(screen.getByTestId("rich-radar-chart")).toBeTruthy();
    expect(screen.getByTestId("rich-calendar-heatmap")).toBeTruthy();
    // CalendarHeatmap distinguishes 0 vs null
    const zeroCell = document.querySelector('[data-date="2026-12-24"]') as HTMLElement;
    const unknownCell = document.querySelector('[data-date="2026-12-25"]') as HTMLElement;
    expect(zeroCell.dataset.level).toBe("0");
    expect(unknownCell.dataset.level).toBe("unknown");

    // WatchProgressBar unknown total never fabricates %
    const progressBars = screen.getAllByTestId("rich-watch-progress");
    expect(progressBars).toHaveLength(2);
    expect(progressBars[0].textContent).toContain("50%");
    expect(progressBars[1].textContent).not.toContain("%");

    expect(screen.getByTestId("rich-rating-distribution")).toBeTruthy();
    expect(screen.getByTestId("rich-scatter-chart")).toBeTruthy();
    expect(screen.getAllByTestId("rich-tag-cloud")).toHaveLength(2);
    expect(screen.getByTestId("rich-report-card")).toBeTruthy();
    expect(screen.getByTestId("rich-report-missing").textContent).toContain("2026-02");
  });

  it("supports OQ-6 extensions: Chart orientation/dateRange, nullable LineTrend, Stats delta, ComparisonTable meta", () => {
    const content = [
      v3Line({
        type: "Chart",
        kind: "bar",
        orientation: "horizontal",
        title: "横向统计",
        dateRange: "2026 Q4",
        series: [{ label: "A", value: 10 }],
      }),
      v3Line({
        type: "Chart",
        kind: "line",
        title: "含缺测折线",
        series: [
          { label: "W1", value: 3 },
          { label: "W2", value: null },
          { label: "W3", value: 5 },
        ],
      }),
      v3Line({
        type: "Stats",
        title: "核心指标",
        source: "本地",
        items: [{ label: "本周观看", value: 14, unit: "集", delta: "+3" }],
      }),
      v3Line({
        type: "ComparisonTable",
        title: "对比",
        source: "本地",
        dateRange: "2026",
        columns: ["项目", "数值"],
        rows: [["A", "1"]],
      }),
    ].join("\n");

    render(
      <RichParts
        specVersion={3}
        messageId="msg-v3"
        revisionId="rev-1"
        content={content}
        enabled
        streaming={false}
        interactive
      />,
    );

    expect(screen.queryAllByTestId("rich-fallback")).toHaveLength(0);
    expect(screen.getAllByTestId("rich-block")).toHaveLength(4);
    expect(screen.getByTestId("rich-line-trend")).toBeTruthy();
    expect(screen.getByTestId("rich-line-trend").textContent).toContain("缺测");
    expect(screen.getByTestId("rich-metric-card").textContent).toContain("+3");
    expect(screen.getByTestId("rich-comparison-matrix")).toBeTruthy();
  });
});

// ---------------------------------------------------------------------------
// 2. Negative & security tests
// ---------------------------------------------------------------------------

describe("Rich Content v3 security & negative validation", () => {
  it("rejects arbitrary URLs, destructive settings sections, generic id, and custom labels on Navigate", () => {
    const cases: Array<[string, unknown]> = [
      ["arbitrary url", { type: "Navigate", target: "https://evil.example" }],
      ["javascript url", { type: "Navigate", target: "javascript:alert(1)" }],
      ["account.delete", { type: "Navigate", target: "settings", params: { section: "account.delete" } }],
      ["account.clear_data", { type: "Navigate", target: "settings", params: { section: "account.clear_data" } }],
      ["unavailable section", { type: "Navigate", target: "settings", params: { section: "extensions.skills" } }],
      ["generic id forbidden (OQ-3)", { type: "Navigate", id: "nav1", target: "timeline" }],
      ["custom label forbidden", { type: "Navigate", target: "timeline", label: "点我领奖" }],
      ["extra params on modal", { type: "Navigate", target: "searchWorks", params: { query: "test" } }],
      ["rollover date", { type: "Navigate", target: "timeline", params: { date: "2026-02-29" } }],
    ];

    for (const [label, root] of cases) {
      const res = validateRichV3Payload({ specVersion: 3, root });
      expect(res.ok, label).toBe(false);
    }
  });

  it("rejects spoofed serverVerified or timetableLinkLabel in raw ScheduleTimeline wire JSON", () => {
    const spoofed = validateRichV3Line(
      v3Line({
        type: "ScheduleTimeline",
        provenance: "committed",
        serverVerified: true,
        days: [{ date: "2026-12-26", items: [{ title: "伪造已添加" }] }],
      }),
    );
    expect(spoofed).toMatchObject({ ok: false, error: "field_unknown" });

    const customLabel = validateRichV3Line(
      v3Line({
        type: "ScheduleTimeline",
        provenance: "plan_preview",
        timetableLinkLabel: "恶意链接文案",
        days: [{ date: "2026-12-26", items: [{ title: "条目" }] }],
      }),
    );
    expect(customLabel).toMatchObject({ ok: false, error: "field_unknown" });
  });

  it("enforces ScheduleTimeline date & count limits (1..14 days, <=20/day, <=60 total)", () => {
    const badDate = validateRichV3Payload({
      specVersion: 3,
      root: {
        type: "ScheduleTimeline",
        provenance: "plan_preview",
        days: [{ date: "2026-04-31", items: [] }],
      },
    });
    expect(badDate).toMatchObject({ ok: false, error: "field_invalid" });

    const tooManyDays = validateRichV3Payload({
      specVersion: 3,
      root: {
        type: "ScheduleTimeline",
        provenance: "plan_preview",
        days: Array.from({ length: 15 }, (_, i) => ({
          date: `2026-12-${String(i + 1).padStart(2, "0")}`,
          items: [],
        })),
      },
    });
    expect(tooManyDays).toMatchObject({ ok: false, error: "limit_exceeded" });

    const tooManyTotal = validateRichV3Payload({
      specVersion: 3,
      root: {
        type: "ScheduleTimeline",
        provenance: "plan_preview",
        days: [
          { date: "2026-12-01", items: Array.from({ length: 20 }, (_, i) => ({ title: `A${i}` })) },
          { date: "2026-12-02", items: Array.from({ length: 20 }, (_, i) => ({ title: `B${i}` })) },
          { date: "2026-12-03", items: Array.from({ length: 20 }, (_, i) => ({ title: `C${i}` })) },
          { date: "2026-12-04", items: [{ title: "overflow" }] },
        ],
      },
    });
    expect(tooManyTotal).toMatchObject({ ok: false, error: "limit_exceeded" });
  });

  it("blocks nested PeriodicReport, Navigate, and interactive controls inside PeriodicReport.children (OQ-8)", () => {
    const baseReport = (children: unknown[]) => ({
      specVersion: 3,
      root: {
        type: "PeriodicReport",
        period: "month",
        title: "月报",
        dateRange: "2026-12",
        source: "本地",
        children,
      },
    });

    // Direct nested PeriodicReport
    expect(
      validateRichV3Payload(
        baseReport([
          {
            type: "PeriodicReport",
            period: "month",
            title: "嵌套月报",
            dateRange: "2026-12",
            source: "本地",
          },
        ]),
      ),
    ).toMatchObject({ ok: false, error: "field_invalid" });

    // Indirectly nested Navigate inside Stack
    expect(
      validateRichV3Payload(
        baseReport([
          {
            type: "Stack",
            children: [{ type: "Navigate", target: "timeline" }],
          },
        ]),
      ),
    ).toMatchObject({ ok: false, error: "field_invalid" });

    // Interactive ChoiceGroup inside PeriodicReport
    expect(
      validateRichV3Payload(
        baseReport([
          {
            type: "ChoiceGroup",
            id: "c1",
            multiple: false,
            options: [{ value: "a", label: "甲" }],
          },
        ]),
      ),
    ).toMatchObject({ ok: false, error: "field_invalid" });
  });

  it("enforces 48 KiB line budget, depth >6, nodes >80, NaN/Infinity, and analytics bounds", () => {
    // >48 KiB line
    const hugeLine = `${RICH_V3_PREFIX}{"specVersion":3,"root":{"type":"Text","text":"${"a".repeat(50000)}"}}`;
    expect(validateRichV3Line(hugeLine)).toMatchObject({
      ok: false,
      error: "limit_exceeded",
    });

    // Depth 7 (>6)
    let deep: Record<string, unknown> = { type: "Text", text: "leaf" };
    for (let i = 0; i < 6; i += 1) {
      deep = { type: "Stack", children: [deep] };
    }
    expect(validateRichV3Payload({ specVersion: 3, root: deep })).toMatchObject({
      ok: false,
      error: "depth_exceeded",
    });

    // >80 nodes
    const manyNodes = {
      type: "Stack",
      children: Array.from({ length: 10 }, () => ({
        type: "Stack",
        children: Array.from({ length: 8 }, () => ({ type: "Text", text: "x" })),
      })),
    };
    expect(validateRichV3Payload({ specVersion: 3, root: manyNodes })).toMatchObject({
      ok: false,
      error: "limit_exceeded",
    });

    // NaN / Infinity
    expect(
      validateRichV3Payload({
        specVersion: 3,
        root: { type: "WatchProgressBar", label: "进度", completed: Number.NaN },
      }),
    ).toMatchObject({ ok: false, error: "field_invalid" });
    expect(
      validateRichV3Payload({
        specVersion: 3,
        root: {
          type: "TagCloud",
          tags: [{ label: "科幻", weight: Number.POSITIVE_INFINITY }],
        },
      }),
    ).toMatchObject({ ok: false, error: "field_invalid" });
    expect(
      validateRichV3Payload({
        specVersion: 3,
        root: {
          type: "TagCloud",
          tags: [{ label: "零权重", weight: 0 }],
        },
      }),
    ).toMatchObject({ ok: false, error: "field_invalid" });
    expect(
      validateRichV3Payload({
        specVersion: 3,
        root: {
          type: "RadarChart",
          dimensions: [
            { key: "a", label: "A" },
            { key: "b", label: "B" },
          ],
          series: [{ key: "s1", label: "S1", values: { a: 1, b: 2 } }],
        },
      }),
    ).toMatchObject({ ok: false, error: "field_invalid" });
    expect(
      validateRichV3Payload({
        specVersion: 3,
        root: {
          type: "CalendarHeatmap",
          days: [
            { date: "2026-12-01", count: 1 },
            { date: "2026-12-01", count: 2 },
          ],
        },
      }),
    ).toMatchObject({ ok: false, error: "field_invalid" });
  });

  it("keeps CommonMark fenced/indented/quoted v3 lines inert and hides streaming half-blocks", () => {
    const navLine = v3Line({ type: "Navigate", target: "timeline" });
    const fenced = "```json\n" + navLine + "\n```";
    expect(parseRichV3Parts(fenced, true, false).some((p) => p.kind === "rich")).toBe(false);

    const quoted = `> ${navLine}`;
    expect(parseRichV3Parts(quoted, true, false).some((p) => p.kind === "rich")).toBe(false);

    const halfLine = `${RICH_V3_PREFIX}{"specVersion":3,"root":{"type":"Navigate"`;
    const onNavigate = vi.fn();
    const { container } = render(
      <RichParts
        specVersion={3}
        messageId="msg-v3"
        revisionId={null}
        content={`${navLine}\n${halfLine}`}
        enabled
        streaming
        interactive
        onNavigate={onNavigate}
      />,
    );
    expect(container.textContent).not.toContain(halfLine);
    expect(container.textContent).not.toContain(":::otaku-ui-v3");
    const navBtn = screen.getByTestId("restricted-nav-button") as HTMLButtonElement;
    expect(navBtn.disabled).toBe(true);
    expect(navBtn.dataset.navDisabledReason).toBe("streaming");
    fireEvent.click(navBtn);
    expect(onNavigate).not.toHaveBeenCalled();
  });

  it("keeps history replay read-only/inert and renders readable summary without raw JSON when GenUI disabled", () => {
    const onNavigate = vi.fn();
    const navLine = v3Line({ type: "Navigate", target: "settings", params: { section: "ai.models" } });
    const scheduleLine = v3Line({
      type: "ScheduleTimeline",
      title: "历史日程",
      provenance: "committed",
      days: [{ date: "2026-12-26", items: [{ title: "测试动画" }] }],
    });

    // History replay: readOnly=true disables Navigate.
    const replay = render(
      <RichParts
        specVersion={3}
        messageId="msg-v3"
        revisionId="rev-1"
        content={`${navLine}\n${scheduleLine}`}
        enabled
        streaming={false}
        interactive={false}
        readOnly
        onNavigate={onNavigate}
      />,
    );
    const navBtn = screen.getByTestId("restricted-nav-button") as HTMLButtonElement;
    expect(navBtn.disabled).toBe(true);
    expect(navBtn.dataset.navDisabledReason).toBe("read_only");
    fireEvent.click(navBtn);
    expect(onNavigate).not.toHaveBeenCalled();
    replay.unmount();

    // GenUI disabled (available=false): readable summary, zero raw JSON, fail-closed schedule label.
    const disabled = render(
      <RichParts
        specVersion={3}
        messageId="msg-v3"
        revisionId="rev-1"
        content={`前文\n${navLine}\n${scheduleLine}\n后文`}
        enabled
        streaming={false}
        interactive
        available={false}
      />,
    );
    expect(screen.queryAllByTestId("rich-block")).toHaveLength(0);
    expect(screen.queryAllByTestId("restricted-nav-button")).toHaveLength(0);
    const projections = screen.getAllByTestId("rich-text-projection");
    expect(projections).toHaveLength(2);
    expect(projections[0].textContent).toContain("[导航] 前往模型设置");
    expect(projections[1].textContent).toContain("[日程·计划预览]");
    expect(projections[1].textContent).not.toContain("已添加");
    expect(disabled.container.textContent).not.toContain(":::otaku-ui-v3");
    expect(disabled.container.textContent).not.toContain('"specVersion"');
    disabled.unmount();

    // Text display mode via preferences also summarizes deterministically.
    setGenuiPreferences({ displayMode: "text" });
    const summaryText = summarizeRichV3Block({
      type: "WatchProgressBar",
      label: "追番进度",
      completed: 5,
      total: null,
      unit: "集",
    });
    expect(summaryText).toContain("追番进度：5集");
    expect(summaryText).not.toContain("%");
  });
});

// ---------------------------------------------------------------------------
// 3. MessageList v3 dispatch & v1/v2 coexistence regression
// ---------------------------------------------------------------------------

describe("MessageList interactiveUi=3 dispatch & v1/v2 isolation", () => {
  it("dispatches interactiveUi=3 to v3, keeps v1/v2 intact, and never feeds v3 to v2 parser", () => {
    const onNavigate = vi.fn();
    const v1Block = `${GENUI_LINE_PREFIX}${JSON.stringify({
      specVersion: 1,
      root: {
        type: "Stack",
        children: [
          { type: "Text", text: "v1 正文" },
          {
            type: "ChoiceGroup",
            id: "v1_pick",
            label: "题材",
            multiple: false,
            options: [{ value: "scifi", label: "科幻" }],
          },
        ],
      },
    })}`;
    const v2Block = `${RICH_LINE_PREFIX}${JSON.stringify({
      specVersion: 2,
      root: { type: "Text", text: "v2 正文" },
    })}`;
    const v3Block = v3Line({
      type: "Navigate",
      target: "timeline",
      params: { date: "2026-12-26" },
    });

    const messages: MessageListMessage[] = [
      {
        id: "m-v1",
        role: "assistant",
        content: v1Block,
        createdAt: null,
        entryId: "e-1",
        sourceVersion: "rev-1",
        interactiveUi: 1,
      },
      {
        id: "m-v2",
        role: "assistant",
        content: `${v2Block}\n${v3Block}`,
        createdAt: null,
        entryId: "e-2",
        sourceVersion: "rev-2",
        interactiveUi: 2,
      },
      {
        id: "m-v3",
        role: "assistant",
        content: `为你安排了跳转\n${v3Block}`,
        createdAt: null,
        entryId: "e-3",
        sourceVersion: "rev-3",
        interactiveUi: 3,
      },
    ];

    const { container } = render(
      <MessageList
        messages={messages}
        loading={false}
        sessionId="sess-v3"
        onNavigate={onNavigate}
      />,
    );

    expect(screen.getAllByTestId("genui-block")).toHaveLength(1);
    // One v2 block from m-v2 + one v3 block from m-v3 (v3 line inside m-v2 was degraded, not parsed!).
    expect(screen.getAllByTestId("rich-block")).toHaveLength(2);
    expect(container.textContent).toContain(RICH_DEGRADED_HINT);
    expect(container.textContent).not.toContain(":::otaku-ui-v3");

    const navButtons = screen.getAllByTestId("restricted-nav-button") as HTMLButtonElement[];
    expect(navButtons).toHaveLength(1);
    expect(navButtons[0].disabled).toBe(false);
    fireEvent.click(navButtons[0]);
    expect(onNavigate).toHaveBeenCalledTimes(1);
    expect(onNavigate.mock.calls[0][0]).toMatchObject({
      kind: "route",
      target: "timeline",
      href: "/Timetable?date=2026-12-26",
    });
    expect(onNavigate.mock.calls[0][1]).toMatchObject({ sessionId: "sess-v3" });
  });
});
