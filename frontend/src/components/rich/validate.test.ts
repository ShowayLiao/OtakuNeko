/**
 * GENUI-R3 rich content v2 校验层单测。
 *
 * 验收基线：`docs/frontend-qa/deepseek/v3/fixtures/rich-{positive,negative}.json`
 * 必须逐条通过；正例驱动 rootType/containsTypes/mediaCount/rowCount/interactive，
 * 反例逐条断言固定错误码。另锁契约 §3.2 的两处补充（ComparisonTable/DataTable
 * 可选 title、MediaItem 可选 recommendation）与 §6 URL 安全策略。
 */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

import type { RichNode } from "./types";
import { validateRichLine, validateRichPayload } from "./validate";

// 说明：相对路径必须经函数参数转一层，否则 Vite 会把字面量 URL 静态改写为
// 资源 URL（http scheme），导致 fileURLToPath 失败。
function readRepoFile(relativeToTestFile: string): string {
  return readFileSync(
    fileURLToPath(new URL(relativeToTestFile, import.meta.url)),
    "utf8",
  );
}

interface PositiveCase {
  name: string;
  specVersion: number;
  line: string;
  expect: {
    ok: true;
    rootType: string;
    containsTypes?: string[];
    mediaCount?: number;
    mediaSourceNames?: string[];
    rowCount?: number;
    interactive?: boolean;
  };
}

interface NegativeCase {
  name: string;
  line: string;
  expect: { ok: false; error: string };
}

const POSITIVE = JSON.parse(
  readRepoFile("../../../../docs/frontend-qa/deepseek/v3/fixtures/rich-positive.json"),
) as { cases: PositiveCase[] };
const NEGATIVE = JSON.parse(
  readRepoFile("../../../../docs/frontend-qa/deepseek/v3/fixtures/rich-negative.json"),
) as { cases: NegativeCase[] };

function walk(root: RichNode, visit: (node: RichNode) => void): void {
  visit(root);
  switch (root.type) {
    case "Stack":
    case "Row":
    case "Grid":
    case "Carousel":
    case "SplitView":
      root.children.forEach((child) => walk(child, visit));
      return;
    default:
      return;
  }
}

function collectTypes(root: RichNode): Set<string> {
  const types = new Set<string>();
  walk(root, (node) => types.add(node.type));
  return types;
}

function countMedia(root: RichNode): number {
  let total = 0;
  walk(root, (node) => {
    if (node.type === "MediaCollection") total += node.items.length;
    if (node.type === "MediaDetail") total += 1;
  });
  return total;
}

function mediaSourceNames(root: RichNode): string[] {
  const names: string[] = [];
  walk(root, (node) => {
    if (node.type === "MediaCollection") {
      names.push(...node.items.map((item) => item.source_name));
    }
    if (node.type === "MediaDetail") names.push(node.item.source_name);
  });
  return names;
}

function isInteractive(root: RichNode): boolean {
  let found = false;
  walk(root, (node) => {
    if (
      node.type === "ChoiceGroup" ||
      node.type === "DatePicker" ||
      node.type === "Button"
    ) {
      found = true;
    }
  });
  return found;
}

function mediaLine(itemExtra = ""): string {
  return `:::otaku-ui-v2 {"specVersion":2,"root":{"type":"MediaCollection","items":[{"provider":"tmdb","provider_id":"603","media_type":"movie","title":"黑客帝国","source_name":"TMDB"${itemExtra}}]}}`;
}

describe("验收 fixture rich-positive.json", () => {
  it.each(POSITIVE.cases.map((entry) => [entry.name, entry] as const))(
    "positive %s 通过校验且结构符合预期",
    (_name, entry) => {
      const result = validateRichLine(entry.line);
      expect(result.ok).toBe(true);
      if (!result.ok) return;
      expect(result.root.specVersion).toBe(2);
      expect(result.root.root.type).toBe(entry.expect.rootType);
      const types = collectTypes(result.root.root);
      for (const type of entry.expect.containsTypes ?? []) {
        expect(types.has(type)).toBe(true);
      }
      if (entry.expect.mediaCount !== undefined) {
        expect(countMedia(result.root.root)).toBe(entry.expect.mediaCount);
      }
      if (entry.expect.mediaSourceNames !== undefined) {
        expect(mediaSourceNames(result.root.root)).toEqual(entry.expect.mediaSourceNames);
      }
      if (entry.expect.rowCount !== undefined) {
        const root = result.root.root;
        expect(
          root.type === "ComparisonTable" || root.type === "DataTable"
            ? root.rows.length
            : -1,
        ).toBe(entry.expect.rowCount);
      }
      if (entry.expect.interactive !== undefined) {
        expect(isInteractive(result.root.root)).toBe(entry.expect.interactive);
      }
    },
  );
});

describe("验收 fixture rich-negative.json", () => {
  it.each(NEGATIVE.cases.map((entry) => [entry.name, entry] as const))(
    "negative %s 返回契约错误码",
    (_name, entry) => {
      const result = validateRichLine(entry.line);
      expect(result.ok).toBe(false);
      if (result.ok) return;
      expect(result.error).toBe(entry.expect.error);
    },
  );
});

describe("validateRichPayload · 契约 §3.2 可选字段", () => {
  it("ComparisonTable 接受 ≤80 字的 title", () => {
    const payload = (title: string) => ({
      specVersion: 2,
      root: {
        type: "ComparisonTable",
        title,
        columns: [
          { key: "a", label: "A" },
          { key: "b", label: "B" },
        ],
        rows: [{ cells: ["1", "2"] }],
      },
    });
    expect(validateRichPayload(payload("手机参数对比")).ok).toBe(true);
    const tooLong = validateRichPayload(payload("标".repeat(81)));
    expect(tooLong.ok).toBe(false);
    if (!tooLong.ok) expect(tooLong.error).toBe("field_invalid");
  });

  it("DataTable 接受 ≤80 字的 title", () => {
    const payload = (title: string) => ({
      specVersion: 2,
      root: {
        type: "DataTable",
        title,
        columns: [{ key: "a", label: "A" }],
        rows: [{ cells: ["1"] }],
      },
    });
    expect(validateRichPayload(payload("季度数据")).ok).toBe(true);
    const tooLong = validateRichPayload(payload("标".repeat(81)));
    expect(tooLong.ok).toBe(false);
    if (!tooLong.ok) expect(tooLong.error).toBe("field_invalid");
  });

  it("MediaItem 接受 ≤240 字的 recommendation", () => {
    const ok = validateRichLine(mediaLine(`,"recommendation":"脑洞大开的经典"`));
    expect(ok.ok).toBe(true);
    const tooLong = validateRichLine(mediaLine(`,"recommendation":"${"荐".repeat(241)}"`));
    expect(tooLong.ok).toBe(false);
    if (!tooLong.ok) expect(tooLong.error).toBe("field_invalid");
  });
});

describe("validateRichPayload · MediaItem source_name 推导", () => {
  it.each([
    ["tmdb", "TMDB"],
    ["bangumi", "Bangumi"],
    ["local", "本地"],
  ] as const)("缺省 source_name 由 %s 推导为 %s", (provider, expected) => {
    const result = validateRichLine(
      `:::otaku-ui-v2 {"specVersion":2,"root":{"type":"MediaCollection","items":[{"provider":"${provider}","provider_id":"id-1","media_type":"movie","title":"示例"}]}}`,
    );
    expect(result.ok).toBe(true);
    if (!result.ok || result.root.root.type !== "MediaCollection") return;
    expect(result.root.root.items[0].source_name).toBe(expected);
  });

  it("显式 source_name 保留；空串/空白/null 不推导而拒绝", () => {
    const custom = validateRichPayload({
      specVersion: 2,
      root: {
        type: "MediaDetail",
        item: {
          provider: "tmdb",
          provider_id: "603",
          media_type: "movie",
          title: "黑客帝国",
          source_name: "TMDB 官方",
        },
      },
    });
    expect(custom.ok).toBe(true);
    if (custom.ok) {
      expect(custom.root.root.type).toBe("MediaDetail");
      if (custom.root.root.type === "MediaDetail") {
        expect(custom.root.root.item.source_name).toBe("TMDB 官方");
      }
    }
    for (const sourceName of ["", "   ", null, 1]) {
      const rejected = validateRichPayload({
        specVersion: 2,
        root: {
          type: "MediaCollection",
          items: [
            {
              provider: "tmdb",
              provider_id: "603",
              media_type: "movie",
              title: "黑客帝国",
              source_name: sourceName,
            },
          ],
        },
      });
      expect(rejected).toMatchObject({ ok: false, error: "field_invalid" });
    }
  });
});

describe("validateRichLine · 根对象尾部字符", () => {
  it("完整根对象后的多余字符被丢弃，正文与媒体仍正常校验", () => {
    const baseline = mediaLine();
    for (const suffix of ["}", "}}", " trailing text", ' {"ignored":true}', "\t,note"]) {
      const result = validateRichLine(`${baseline}${suffix}`);
      expect(result.ok).toBe(true);
      if (!result.ok || result.root.root.type !== "MediaCollection") continue;
      expect(result.root.root.items[0].provider_id).toBe("603");
    }
  });

  it("字符串内的花括号与转义引号不截断根对象", () => {
    const text = '含 "}": 与 \\\\ 的正文';
    const baseline = `:::otaku-ui-v2 ${JSON.stringify({
      specVersion: 2,
      root: { type: "Text", text },
    })}`;
    const result = validateRichLine(`${baseline}} extra`);
    expect(result.ok).toBe(true);
    if (result.ok && result.root.root.type === "Text") {
      expect(result.root.root.text).toBe(text);
    }
  });

  it("截断字符串、未闭合对象、内部未知字段都不会被尾部规则修复", () => {
    const truncated =
      ':::otaku-ui-v2 {"specVersion":2,"root":{"type":"Text","text":"未结束';
    expect(validateRichLine(truncated)).toMatchObject({ ok: false, error: "json_invalid" });
    const unclosed =
      ':::otaku-ui-v2 {"specVersion":2,"root":{"type":"Text","text":"x"} trailing';
    expect(validateRichLine(unclosed)).toMatchObject({ ok: false, error: "json_invalid" });
    const unknown =
      ':::otaku-ui-v2 {"specVersion":2,"root":{"type":"Text","text":"x","html":"<b>x</b>"}}}';
    expect(validateRichLine(unknown)).toMatchObject({ ok: false, error: "field_unknown" });
  });
});

describe("validateRichPayload · 真实模型简写归一化", () => {
  it("DataTable/ComparisonTable 的字符串列与二维数组行归一化为规范结构", () => {
    const data = validateRichPayload({
      specVersion: 2,
      root: {
        type: "DataTable",
        title: "状态分布",
        columns: ["状态", "条目数"],
        rows: [
          ["看完", "5"],
          ["想看", "3"],
        ],
      },
    });
    expect(data.ok).toBe(true);
    if (data.ok && data.root.root.type === "DataTable") {
      expect(data.root.root.columns).toEqual([
        { key: "col1", label: "状态" },
        { key: "col2", label: "条目数" },
      ]);
      expect(data.root.root.rows).toEqual([
        { cells: ["看完", "5"] },
        { cells: ["想看", "3"] },
      ]);
    } else {
      expect.fail("DataTable 应通过并归一化");
    }

    const comparison = validateRichPayload({
      specVersion: 2,
      root: {
        type: "ComparisonTable",
        columns: ["方案", { key: "cost", label: "成本" }],
        rows: [["A", "低"], { cells: ["B", "中"], highlight: true }],
      },
    });
    expect(comparison.ok).toBe(true);
    if (comparison.ok && comparison.root.root.type === "ComparisonTable") {
      expect(comparison.root.root.columns).toEqual([
        { key: "col1", label: "方案" },
        { key: "cost", label: "成本" },
      ]);
      expect(comparison.root.root.rows).toEqual([
        { cells: ["A", "低"] },
        { cells: ["B", "中"], highlight: true },
      ]);
    } else {
      expect.fail("ComparisonTable 应通过并归一化");
    }
  });

  it("PersonProfile 字符串 facts/works 归一化，空可选数组合法", () => {
    const profile = validateRichPayload({
      specVersion: 2,
      root: {
        type: "PersonProfile",
        name: "示例人物",
        facts: ["1987 年出生", { label: "职业", value: "导演" }, { value: "无标签" }],
        works: ["作品甲", { title: "作品乙", meta: "导演" }],
      },
    });
    expect(profile.ok).toBe(true);
    if (profile.ok && profile.root.root.type === "PersonProfile") {
      expect(profile.root.root.facts).toEqual([
        { value: "1987 年出生" },
        { label: "职业", value: "导演" },
        { value: "无标签" },
      ]);
      expect(profile.root.root.works).toEqual([
        { title: "作品甲" },
        { title: "作品乙", meta: "导演" },
      ]);
    } else {
      expect.fail("PersonProfile 应通过并归一化");
    }
    const emptyProfile = validateRichPayload({
      specVersion: 2,
      root: { type: "PersonProfile", name: "示例人物", facts: [], works: [] },
    });
    expect(emptyProfile.ok).toBe(true);
    const emptyKnowledge = validateRichPayload({
      specVersion: 2,
      root: { type: "KnowledgeCard", title: "要点", points: [] },
    });
    expect(emptyKnowledge.ok).toBe(true);
  });

  it("数字 option value 保留；Button.sources 的选项值归一化为唯一控件 id", () => {
    const result = validateRichPayload({
      specVersion: 2,
      root: {
        type: "Stack",
        gap: 12,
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
            type: "DatePicker",
            id: "watch_date",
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
    });
    expect(result.ok).toBe(true);
    if (result.ok && result.root.root.type === "Stack") {
      const choice = result.root.root.children[0];
      const button = result.root.root.children[2];
      expect(choice.type).toBe("ChoiceGroup");
      if (choice.type === "ChoiceGroup") {
        expect(choice.options.map((option) => option.value)).toEqual(["604826", "400602"]);
        expect(choice.defaultValue).toEqual(["400602"]);
      }
      expect(button.type).toBe("Button");
      if (button.type === "Button") expect(button.sources).toEqual(["next_watch"]);
    } else {
      expect.fail("交互复合块应通过并归一化");
    }
  });

  it("movie 的合法 episodes 归一化省略，tv/anime 保留，非法值仍拒绝", () => {
    const collection = (media_type: string, episodes: unknown) => ({
      specVersion: 2,
      root: {
        type: "MediaCollection",
        items: [
          {
            provider: "bangumi",
            provider_id: "604826",
            media_type,
            title: "超辉夜姬！",
            episodes,
          },
        ],
      },
    });
    for (const [mediaType, episodes, expected] of [
      ["movie", 1, undefined],
      ["tv", 12, 12],
      ["anime", 13, 13],
    ] as const) {
      const result = validateRichPayload(collection(mediaType, episodes));
      expect(result.ok).toBe(true);
      if (!result.ok || result.root.root.type !== "MediaCollection") {
        expect.fail("媒体卡片应通过并归一化");
      }
      expect(result.root.root.items[0].episodes).toBe(expected);
    }
    for (const invalid of [0, 5001, true, "1", 1.5]) {
      for (const mediaType of ["movie", "tv"]) {
        expect(validateRichPayload(collection(mediaType, invalid))).toMatchObject({
          ok: false,
          error: "field_invalid",
        });
      }
    }
  });

  it("未知或跨控件歧义的 option value 仍被拒绝", () => {
    const unknown = validateRichPayload({
      specVersion: 2,
      root: {
        type: "Stack",
        children: [
          {
            type: "ChoiceGroup",
            id: "next_watch",
            multiple: false,
            options: [{ value: "604826", label: "作品甲" }],
          },
          {
            type: "Button",
            label: "加入输入框",
            action: "addSelectionToComposer",
            sources: ["missing"],
          },
        ],
      },
    });
    expect(unknown).toMatchObject({ ok: false, error: "source_invalid" });
    const ambiguous = validateRichPayload({
      specVersion: 2,
      root: {
        type: "Stack",
        children: [
          {
            type: "ChoiceGroup",
            id: "first",
            multiple: false,
            options: [{ value: "same", label: "A" }],
          },
          {
            type: "ChoiceGroup",
            id: "second",
            multiple: false,
            options: [{ value: "same", label: "B" }],
          },
          {
            type: "Button",
            label: "加入输入框",
            action: "addSelectionToComposer",
            sources: ["same"],
          },
        ],
      },
    });
    expect(ambiguous).toMatchObject({ ok: false, error: "source_invalid" });
  });
});

describe("validateRichPayload · 结构与安全边界", () => {
  it("顶层多余字段被拒绝", () => {
    const result = validateRichPayload({
      specVersion: 2,
      root: { type: "Text", text: "x" },
      meta: true,
    });
    expect(result.ok).toBe(false);
    if (!result.ok) expect(result.error).toBe("field_unknown");
  });

  it("6 层嵌套合法、7 层越界", () => {
    const nested = (depth: number): unknown => {
      let node: Record<string, unknown> = { type: "Text", text: "deep" };
      for (let level = 1; level < depth; level += 1) {
        node = { type: "Stack", children: [node] };
      }
      return node;
    };
    expect(validateRichPayload({ specVersion: 2, root: nested(6) }).ok).toBe(true);
    expect(validateRichPayload({ specVersion: 2, root: nested(7) })).toMatchObject({
      ok: false,
      error: "depth_exceeded",
    });
  });

  it("未在 allowlist 的图片域名被拒绝", () => {
    const result = validateRichLine(
      ':::otaku-ui-v2 {"specVersion":2,"root":{"type":"Image","url":"https://evil.example.com/x.jpg","alt":"x"}}',
    );
    expect(result.ok).toBe(false);
    if (!result.ok) expect(result.error).toBe("url_blocked");
  });

  it("超过 48KiB 的协议行返回 limit_exceeded", () => {
    const result = validateRichLine(`:::otaku-ui-v2 {"specVersion":2,"root":{"type":"Text","text":"${"x".repeat(49 * 1024)}"}}`);
    expect(result.ok).toBe(false);
    if (!result.ok) expect(result.error).toBe("limit_exceeded");
  });
});
describe("URL / 表格单元格与后端对齐", () => {
  it("DataTable/ComparisonTable 空或纯空白单元格合法，trim 后保留空串", () => {
    const data = validateRichPayload({
      specVersion: 2,
      root: {
        type: "DataTable",
        columns: ["状态", "备注"],
        rows: [["看完", ""], ["  ", " x "]],
      },
    });
    expect(data.ok).toBe(true);
    if (data.ok && data.root.root.type === "DataTable") {
      expect(data.root.root.rows).toEqual([{ cells: ["看完", ""] }, { cells: ["", "x"] }]);
    }
    const comparison = validateRichPayload({
      specVersion: 2,
      root: {
        type: "ComparisonTable",
        columns: ["方案", "成本"],
        rows: [["A", ""], { cells: ["B", " "], highlight: true }],
      },
    });
    expect(comparison.ok).toBe(true);
    if (comparison.ok && comparison.root.root.type === "ComparisonTable") {
      expect(comparison.root.root.rows).toEqual([
        { cells: ["A", ""] },
        { cells: ["B", ""], highlight: true },
      ]);
    }
  });

  it("表格单元格仍拒绝控制字符、HTML 标签与超 160 码点（160 emoji 通过）", () => {
    for (const cell of ["a\tb", "<b>x</b>", "🎬".repeat(161)]) {
      const result = validateRichPayload({
        specVersion: 2,
        root: { type: "DataTable", columns: ["列"], rows: [[cell]] },
      });
      expect(result).toMatchObject({ ok: false, error: "field_invalid" });
    }
    expect(
      validateRichPayload({
        specVersion: 2,
        root: { type: "DataTable", columns: ["列"], rows: [["🎬".repeat(160)]] },
      }).ok,
    ).toBe(true);
  });

  it("图片 URL 允许白名单子域与显式/默认 443，拒绝非默认端口与非白名单域", () => {
    for (const url of [
      "https://cdn.image.tmdb.org/t/p/x.jpg",
      "https://image.tmdb.org/t/p/x.jpg",
      "https://image.tmdb.org:443/t/p/x.jpg",
      "https://sub.www.themoviedb.org/603",
    ]) {
      const result = validateRichPayload({
        specVersion: 2,
        root: { type: "Image", url, alt: "海报" },
      });
      expect(result.ok, url).toBe(true);
    }
    for (const url of [
      "https://image.tmdb.org:8443/t/p/x.jpg",
      "http://image.tmdb.org/t/p/x.jpg",
      "https://image.tmdb.org.evil.example/x.jpg",
      "https://evil.example/x.jpg",
    ]) {
      expect(
        validateRichPayload({ specVersion: 2, root: { type: "Image", url, alt: "海报" } }),
        url,
      ).toMatchObject({ ok: false, error: "url_blocked" });
    }
  });

  it("普通文本中的小于/大于号允许，常见 HTML/SVG/注释仍拒绝", () => {
    const math = validateRichPayload({
      specVersion: 2,
      root: { type: "Text", text: "a < b and c > d" },
    });
    expect(math.ok).toBe(true);
    for (const text of ["<b>x</b>", "<svg/onload=1>", "<!--x-->", "<!DOCTYPE html>"]) {
      expect(
        validateRichPayload({ specVersion: 2, root: { type: "Text", text } }),
        text,
      ).toMatchObject({ ok: false, error: "field_invalid" });
    }
  });
});
