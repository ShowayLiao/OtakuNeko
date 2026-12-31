/**
 * P1-B safety & historical replay guard tests for `components/rich/` (`#59` item 12).
 *
 * Ensures v1/v2 contracts remain unchanged (no speculative `spec_version: 3`
 * bump) while verifying that:
 * - future `:::otaku-ui-v3 ` blocks degrade safely without leaking JSON;
 * - proposed/unknown node types (e.g. `Navigate`) and `specVersion: 3` fail closed;
 * - raw HTML / `<script>` and `javascript:` URLs are rejected;
 * - historical replay (`interactive=false`) and streaming uncommitted blocks
 *   (`streaming=true, revisionId=null`) never emit composer references.
 */
import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { queueComposerReference } from "@/components/chat/composerReferenceQueue";
import { clearGenuiAnswerSelections } from "@/components/genui/cardState";

import RichParts from "./RichParts";
import { RICH_DEGRADED_HINT, clearRichParseCache, parseRichParts } from "./parse";
import { resetGenuiPreferences } from "./preferences";
import { RICH_LINE_PREFIX, RICH_SPEC_VERSION, RICH_SUPPORTED_SPEC_VERSIONS } from "./schema";
import { validateRichLine } from "./validate";

vi.mock("@/services/media/detailController", () => ({
  openMediaDetail: vi.fn(),
}));

vi.mock("@/components/chat/composerReferenceQueue", () => ({
  queueComposerReference: vi.fn(),
}));

const INTERACTIVE_BLOCK = `${RICH_LINE_PREFIX}${JSON.stringify({
  specVersion: 2,
  root: {
    type: "Stack",
    children: [
      {
        type: "ChoiceGroup",
        id: "pick",
        label: "选择",
        multiple: false,
        options: [
          { value: "a", label: "选项甲" },
          { value: "b", label: "选项乙" },
        ],
      },
      {
        type: "Button",
        label: "加入输入框",
        action: "addSelectionToComposer",
        sources: ["pick"],
      },
    ],
  },
})}`;

beforeEach(() => {
  clearRichParseCache();
  clearGenuiAnswerSelections("replay-1");
  resetGenuiPreferences();
  vi.mocked(queueComposerReference).mockClear();
});

describe("rich replay & unknown-version safety boundaries", () => {
  it("保持现行 v2 协议版本，不擅自升级 spec_version: 3", () => {
    expect(RICH_SPEC_VERSION).toBe(2);
    expect(RICH_SUPPORTED_SPEC_VERSIONS).not.toContain(3);
  });

  it("未协商的 :::otaku-ui-v3 块安全降级，不泄漏原始 JSON", () => {
    const v3Line =
      ':::otaku-ui-v3 {"specVersion":3,"root":{"type":"Navigate","target":"timeline","params":{"date":"2026-12-26"}}}';
    const { container } = render(
      <RichParts
        messageId="replay-1"
        revisionId="rev-1"
        content={`前文\n${v3Line}\n后文`}
        enabled
        streaming={false}
        interactive={false}
      />,
    );

    expect(screen.queryAllByTestId("rich-block")).toHaveLength(0);
    expect(container.textContent).toContain("前文");
    expect(container.textContent).toContain("后文");
    expect(container.textContent).toContain(RICH_DEGRADED_HINT);
    expect(container.textContent).not.toContain("otaku-ui-v3");
    expect(container.textContent).not.toContain('"Navigate"');
    expect(
      parseRichParts(`前文\n${v3Line}`, false).some((p) => p.kind === "rich"),
    ).toBe(false);
  });

  it("v2 通道内的拟议 Navigate 节点与 specVersion: 3 均被拒绝并局部降级", () => {
    const navInV2 = `${RICH_LINE_PREFIX}${JSON.stringify({
      specVersion: 2,
      root: { type: "Navigate", target: "timeline" },
    })}`;
    const v3InV2 = `${RICH_LINE_PREFIX}${JSON.stringify({
      specVersion: 3,
      root: { type: "Text", text: "未来版本" },
    })}`;

    expect(validateRichLine(navInV2)).toMatchObject({
      ok: false,
      error: "unknown_type",
    });
    expect(validateRichLine(v3InV2)).toMatchObject({
      ok: false,
      error: "version_invalid",
    });

    const { container } = render(
      <RichParts
        messageId="replay-1"
        revisionId="rev-1"
        content={`段落一\n${navInV2}\n${v3InV2}\n段落二`}
        enabled
        streaming={false}
        interactive={false}
      />,
    );
    expect(screen.getAllByTestId("rich-fallback")).toHaveLength(2);
    expect(container.textContent).toContain("段落一");
    expect(container.textContent).toContain("段落二");
  });

  it("拒绝 HTML 标签与 javascript: 图片地址，避免脚本注入", () => {
    const htmlLine = `${RICH_LINE_PREFIX}${JSON.stringify({
      specVersion: 2,
      root: { type: "Text", text: "<script>alert(1)</script>" },
    })}`;
    const jsUrlLine = `${RICH_LINE_PREFIX}${JSON.stringify({
      specVersion: 2,
      root: {
        type: "Image",
        url: "javascript:alert(1)",
        alt: "危险图片",
      },
    })}`;

    expect(validateRichLine(htmlLine).ok).toBe(false);
    expect(validateRichLine(jsUrlLine)).toMatchObject({
      ok: false,
      error: "url_blocked",
    });
  });

  it("历史只读态禁用控件且点击不产生任何引用写入", () => {
    render(
      <RichParts
        messageId="replay-1"
        revisionId="rev-1"
        content={INTERACTIVE_BLOCK}
        enabled
        streaming={false}
        interactive={false}
      />,
    );

    const options = screen.getAllByTestId(
      "rich-choice-option",
    ) as HTMLButtonElement[];
    const submit = screen.getByTestId(
      "rich-add-to-composer",
    ) as HTMLButtonElement;
    expect(options.every((opt) => opt.disabled)).toBe(true);
    expect(submit.disabled).toBe(true);

    fireEvent.click(options[0]);
    fireEvent.click(submit);
    expect(queueComposerReference).not.toHaveBeenCalled();
  });

  it("流式未提交阶段（revisionId=null）禁用提交按钮且隐藏 trailing 半块", () => {
    const half = `${RICH_LINE_PREFIX}{"specVersion":2,"root":{"type":"Text"`;
    const { container } = render(
      <RichParts
        messageId="replay-1"
        revisionId={null}
        content={`${INTERACTIVE_BLOCK}\n${half}`}
        enabled
        streaming
        interactive
      />,
    );

    expect(screen.getAllByTestId("rich-block")).toHaveLength(1);
    const submit = screen.getByTestId(
      "rich-add-to-composer",
    ) as HTMLButtonElement;
    expect(submit.disabled).toBe(true);
    fireEvent.click(submit);
    expect(queueComposerReference).not.toHaveBeenCalled();
    expect(container.textContent).not.toContain(half);
  });

  it("v3 历史只读回放禁用 Navigate 且未核实 committed 降级为计划预览", () => {
    const onNavigate = vi.fn();
    const v3Content = [
      ':::otaku-ui-v3 {"specVersion":3,"root":{"type":"Navigate","target":"timeline","params":{"date":"2026-12-26"}}}',
      ':::otaku-ui-v3 {"specVersion":3,"root":{"type":"ScheduleTimeline","provenance":"committed","days":[{"date":"2026-12-26","items":[{"title":"测试日程","status":"confirmed"}]}]}}',
    ].join("\n");

    render(
      <RichParts
        specVersion={3}
        messageId="replay-v3"
        revisionId="rev-v3"
        content={v3Content}
        enabled
        streaming={false}
        interactive={false}
        readOnly
        onNavigate={onNavigate}
      />,
    );

    const navButton = screen.getByTestId("restricted-nav-button") as HTMLButtonElement;
    expect(navButton.disabled).toBe(true);
    expect(navButton.dataset.navDisabledReason).toBe("read_only");
    fireEvent.click(navButton);
    expect(onNavigate).not.toHaveBeenCalled();
    expect(screen.getByTestId("rich-schedule-provenance").textContent).toBe("计划预览");
    expect(queueComposerReference).not.toHaveBeenCalled();
  });

  it("流式、刷新与历史回放均不泄露 DSML 结束标签、孤立 ::: 或回显摘要", () => {
    const validCard =
      ':::otaku-ui-v3 {"specVersion":3,"root":{"type":"MediaDetail","item":{"provider":"tmdb","provider_id":"438631","media_type":"movie","title":"沙丘","source_name":"TMDB"}}}';
    const mixed = [
      "已为您找到作品：",
      validCard,
      "</｜DSML｜function_calls>",
      ":::",
      ":::otaku-ui-v3",
      "[富内容：MediaDetail：沙丘/tmdb:438631]",
      "如需更多信息请告诉我。",
    ].join("\n");

    for (const streaming of [true, false]) {
      const { container, unmount } = render(
        <RichParts
          specVersion={3}
          messageId={`frag-${streaming ? "live" : "replay"}`}
          revisionId={streaming ? null : "rev-frag"}
          content={mixed}
          enabled
          streaming={streaming}
          interactive={!streaming}
          readOnly={!streaming}
        />,
      );
      expect(container.textContent).toContain("已为您找到作品：");
      expect(container.textContent).toContain("沙丘");
      expect(container.textContent).toContain("如需更多信息请告诉我。");
      expect(container.textContent).not.toContain("DSML");
      expect(container.textContent).not.toContain(":::");
      expect(container.textContent).not.toContain("[富内容：");
      expect(container.textContent).not.toContain("MediaDetail");
      unmount();
    }
  });
});
