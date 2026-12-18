/**
 * genui-interactive-output-v1 校验层单测。
 *
 * 重点锁两处与后端 `genui_output.py` 同规则的细节：
 * 1. Heading.level 可省略（默认 2）——契约 §6.3 与 fixture single_choice_block 均省略；
 * 2. ChoiceGroup/DatePicker 的 defaultValue 规则（subset/去重/multiple、真实日历、min/max）。
 * 另用 `docs/frontend-qa/deepseek/v2/fixtures/genui-output-cases.json` 做验收样例回归。
 */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

import { countGenuiBlocks, parseAnswerParts } from "./parse";
import { validateGenuiLine, validateGenuiPayload } from "./validate";

const SPEC_VERSION = 1;

function payload(children: unknown[]): unknown {
  return { specVersion: SPEC_VERSION, root: { type: "Stack", children } };
}

function heading(extra: Record<string, unknown> = {}): unknown {
  return { type: "Heading", text: "先确认偏好", ...extra };
}

function choiceGroup(extra: Record<string, unknown> = {}): unknown {
  return {
    type: "ChoiceGroup",
    id: "genre",
    multiple: true,
    options: [
      { value: "mystery", label: "悬疑" },
      { value: "scifi", label: "科幻" },
    ],
    ...extra,
  };
}

function datePicker(extra: Record<string, unknown> = {}): unknown {
  return { type: "DatePicker", id: "day", ...extra };
}

describe("validateGenuiPayload · Heading.level 可选", () => {
  it("省略 level 时归一化为 h2（与契约 §6.3 / single_choice_block 一致）", () => {
    const result = validateGenuiPayload(payload([heading()]));
    expect(result.ok).toBe(true);
    if (!result.ok) return;
    const child = result.block.root.children[0];
    expect(child.type).toBe("Heading");
    if (child.type === "Heading") expect(child.level).toBe(2);
  });

  it("保留显式 level 2/3/4", () => {
    for (const level of [2, 3, 4]) {
      const result = validateGenuiPayload(payload([heading({ level })]));
      expect(result.ok).toBe(true);
      if (!result.ok) continue;
      const child = result.block.root.children[0];
      if (child.type === "Heading") expect(child.level).toBe(level);
    }
  });

  it("拒绝越界或非数字 level", () => {
    for (const level of [1, 5, "2", true]) {
      expect(validateGenuiPayload(payload([heading({ level })]))).toEqual({
        ok: false,
        error: "invalid_value",
      });
    }
  });
});

describe("validateGenuiPayload · ChoiceGroup 默认值（与后端 _walk_choice_group 同规则）", () => {
  it("接受 options 子集内的默认值", () => {
    expect(
      validateGenuiPayload(payload([choiceGroup({ defaultValue: ["scifi"] })])).ok,
    ).toBe(true);
  });

  it("默认值必须属于 options", () => {
    expect(
      validateGenuiPayload(payload([choiceGroup({ defaultValue: ["comedy"] })])),
    ).toEqual({ ok: false, error: "invalid_default" });
  });

  it("默认值不可重复，空数组非法", () => {
    expect(
      validateGenuiPayload(
        payload([choiceGroup({ defaultValue: ["scifi", "scifi"] })]),
      ),
    ).toEqual({ ok: false, error: "invalid_default" });
    expect(
      validateGenuiPayload(payload([choiceGroup({ defaultValue: [] })])),
    ).toEqual({ ok: false, error: "invalid_default" });
  });

  it("multiple=false 时默认值最多一个", () => {
    expect(
      validateGenuiPayload(
        payload([
          choiceGroup({ multiple: false, defaultValue: ["mystery", "scifi"] }),
        ]),
      ),
    ).toEqual({ ok: false, error: "invalid_default" });
  });
});

describe("validateGenuiPayload · DatePicker 默认值（与后端 _walk_date_picker 同规则）", () => {
  it("接受 min/max 范围内且真实存在的日期", () => {
    expect(
      validateGenuiPayload(
        payload([
          datePicker({
            defaultValue: "2027-01-15",
            min: "2027-01-01",
            max: "2027-01-31",
          }),
        ]),
      ).ok,
    ).toBe(true);
  });

  it("拒绝不存在的日历日期（2027-02-29）", () => {
    expect(
      validateGenuiPayload(payload([datePicker({ defaultValue: "2027-02-29" })])),
    ).toEqual({ ok: false, error: "invalid_date" });
  });

  it("默认值必须落在 min/max 内", () => {
    expect(
      validateGenuiPayload(
        payload([datePicker({ defaultValue: "2027-01-01", min: "2027-01-02" })]),
      ),
    ).toEqual({ ok: false, error: "invalid_value" });
    expect(
      validateGenuiPayload(
        payload([datePicker({ defaultValue: "2027-02-01", max: "2027-01-31" })]),
      ),
    ).toEqual({ ok: false, error: "invalid_value" });
  });

  it("min 不得晚于 max", () => {
    expect(
      validateGenuiPayload(
        payload([
          datePicker({ min: "2027-02-01", max: "2027-01-01" }),
        ]),
      ),
    ).toEqual({ ok: false, error: "invalid_value" });
  });
});

interface OutputCase {
  name: string;
  line?: string;
  lines?: string[];
  blocks?: number;
  error?: string;
}

interface OutputCasesFixture {
  positive: OutputCase[];
  negative: OutputCase[];
}

// 说明：相对路径必须经函数参数转一层，否则 Vite 会把字面量 URL 静态改写为
// 资源 URL（http scheme），导致 fileURLToPath 失败。
function readRepoFile(relativeToTestFile: string): string {
  return readFileSync(
    fileURLToPath(new URL(relativeToTestFile, import.meta.url)),
    "utf8",
  );
}

const OUTPUT_CASES = JSON.parse(
  readRepoFile(
    "../../../../docs/frontend-qa/deepseek/v2/fixtures/genui-output-cases.json",
  ),
) as OutputCasesFixture;

describe("验收 fixture genui-output-cases.json", () => {
  it.each(OUTPUT_CASES.positive.map((entry) => [entry.name, entry]))(
    "positive %s 解析出预期数量的卡片块",
    (_name, entry) => {
      const content = entry.line ?? entry.lines?.join("\n") ?? "";
      const parts = parseAnswerParts(content, true, false);
      expect(countGenuiBlocks(parts)).toBe(entry.blocks);
    },
  );

  it.each(OUTPUT_CASES.negative.map((entry) => [entry.name, entry]))(
    "negative %s 返回契约错误码",
    (_name, entry) => {
      expect(validateGenuiLine(entry.line ?? "")).toEqual({
        ok: false,
        error: entry.error,
      });
    },
  );
});
describe("v1 文本安全 / 码点长度 / 保留原文", () => {
  it("拒绝 HTML 标签、控制字符与纯空白", () => {
    const badTexts = ["<b>hi</b>", "<svg/onload=1>", "a\tb", "a\nb", "   ", "\u00a0"];
    for (const text of badTexts) {
      expect(validateGenuiPayload(payload([{ type: "Text", text }])), JSON.stringify(text)).toEqual({
        ok: false,
        error: "invalid_value",
      });
    }
    expect(
      validateGenuiPayload(
        payload([{ type: "Heading", text: "<script>alert(1)</script>" }]),
      ),
    ).toEqual({ ok: false, error: "invalid_value" });
    expect(
      validateGenuiPayload(
        payload([choiceGroup({ label: "<img src=x onerror=1>" })]),
      ),
    ).toEqual({ ok: false, error: "invalid_value" });
    expect(
      validateGenuiPayload(
        payload([
          {
            type: "Button",
            label: "第一行\n第二行",
            action: "addSelectionToComposer",
            sources: ["genre"],
          },
          choiceGroup(),
        ]),
      ),
    ).toEqual({ ok: false, error: "invalid_value" });
  });

  it("普通比较文本 a < b and c > d 通过，且文本不被 trim", () => {
    const result = validateGenuiPayload(
      payload([{ type: "Text", text: "  a < b and c > d  " }]),
    );
    expect(result.ok).toBe(true);
    if (!result.ok) return;
    const child = result.block.root.children[0];
    expect(child).toMatchObject({ type: "Text", text: "  a < b and c > d  " });
  });

  it("按 Unicode 码点计长：Heading 160 emoji 通过、161 拒绝；Text 600 emoji 通过、601 拒绝", () => {
    const headingOk = validateGenuiPayload(
      payload([{ type: "Heading", text: "🎬".repeat(160) }]),
    );
    expect(headingOk.ok).toBe(true);
    expect(
      validateGenuiPayload(payload([{ type: "Heading", text: "🎬".repeat(161) }])),
    ).toEqual({ ok: false, error: "text_too_long" });
    expect(
      validateGenuiPayload(payload([{ type: "Text", text: "🎬".repeat(600) }])).ok,
    ).toBe(true);
    expect(
      validateGenuiPayload(payload([{ type: "Text", text: "🎬".repeat(601) }])),
    ).toEqual({ ok: false, error: "text_too_long" });
  });
});
