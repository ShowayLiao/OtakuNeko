import { beforeEach, describe, expect, it } from "vitest";

import { clearGenuiParseCache, countGenuiBlocks, parseAnswerParts } from "./parse";
import {
  GENUI_LINE_PREFIX,
  GENUI_LIMITS,
  type GenuiAnswerPart,
} from "./schema";
import { validateGenuiLine } from "./validate";

const SPEC = {
  specVersion: 1,
  root: {
    type: "Stack",
    gap: 8,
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
      { type: "DatePicker", id: "date", label: "日期" },
      {
        type: "Button",
        label: "加入输入框",
        action: "addSelectionToComposer",
        sources: ["genre", "date"],
      },
    ],
  },
};

const BLOCK_LINE = `${GENUI_LINE_PREFIX}${JSON.stringify(SPEC)}`;

function textOf(parts: readonly GenuiAnswerPart[]): string {
  return parts
    .filter((part): part is Extract<GenuiAnswerPart, { kind: "text" }> => part.kind === "text")
    .map((part) => part.text)
    .join("");
}

beforeEach(() => {
  clearGenuiParseCache();
});

describe("validateGenuiLine", () => {
  it("accepts a complete v1 block and indexes its controls", () => {
    const result = validateGenuiLine(BLOCK_LINE);
    expect(result.ok).toBe(true);
    if (!result.ok) return;
    expect(result.block.specVersion).toBe(1);
    expect(result.block.root.type).toBe("Stack");
    expect([...result.block.controls.keys()]).toEqual(["genre", "date"]);
  });

  it("rejects malformed JSON without echoing it", () => {
    const result = validateGenuiLine(`${GENUI_LINE_PREFIX}{"specVersion":1,`);
    expect(result).toEqual({ ok: false, error: "invalid_json" });
  });

  it("rejects a non-Stack root", () => {
    const result = validateGenuiLine(
      `${GENUI_LINE_PREFIX}${JSON.stringify({
        specVersion: 1,
        root: { type: "Text", text: "just text" },
      })}`,
    );
    expect(result).toEqual({ ok: false, error: "root_not_stack" });
  });

  it("rejects unknown node types and properties", () => {
    const unknownType = validateGenuiLine(
      `${GENUI_LINE_PREFIX}${JSON.stringify({
        specVersion: 1,
        root: { type: "Stack", children: [{ type: "Slider", id: "x" }] },
      })}`,
    );
    expect(unknownType).toEqual({ ok: false, error: "unknown_type" });

    const unknownProp = validateGenuiLine(
      `${GENUI_LINE_PREFIX}${JSON.stringify({
        specVersion: 1,
        root: { type: "Stack", children: [{ type: "Text", text: "x", color: "red" }] },
      })}`,
    );
    expect(unknownProp).toEqual({ ok: false, error: "unknown_prop" });
  });

  it("rejects duplicate option values and non-charset values", () => {
    const duplicate = validateGenuiLine(
      `${GENUI_LINE_PREFIX}${JSON.stringify({
        specVersion: 1,
        root: {
          type: "Stack",
          children: [
            {
              type: "ChoiceGroup",
              id: "genre",
              multiple: false,
              options: [
                { value: "mystery", label: "悬疑" },
                { value: "mystery", label: "重复" },
              ],
            },
          ],
        },
      })}`,
    );
    expect(duplicate).toEqual({ ok: false, error: "invalid_option" });

    const badValue = validateGenuiLine(
      `${GENUI_LINE_PREFIX}${JSON.stringify({
        specVersion: 1,
        root: {
          type: "Stack",
          children: [
            {
              type: "ChoiceGroup",
              id: "genre",
              multiple: false,
              options: [
                { value: "悬疑", label: "悬疑" },
                { value: "scifi", label: "科幻" },
              ],
            },
          ],
        },
      })}`,
    );
    expect(badValue).toEqual({ ok: false, error: "invalid_value" });
  });

  it("rejects buttons that reference unknown controls and invalid dates", () => {
    const unknownSource = validateGenuiLine(
      `${GENUI_LINE_PREFIX}${JSON.stringify({
        specVersion: 1,
        root: {
          type: "Stack",
          children: [
            {
              type: "Button",
              label: "加入",
              action: "addSelectionToComposer",
              sources: ["missing"],
            },
          ],
        },
      })}`,
    );
    expect(unknownSource).toEqual({ ok: false, error: "unknown_source" });

    const badDate = validateGenuiLine(
      `${GENUI_LINE_PREFIX}${JSON.stringify({
        specVersion: 1,
        root: {
          type: "Stack",
          children: [{ type: "DatePicker", id: "date", defaultValue: "2026/01/01" }],
        },
      })}`,
    );
    expect(badDate).toEqual({ ok: false, error: "invalid_date" });
  });

  it("rejects unsupported spec versions", () => {
    const result = validateGenuiLine(
      `${GENUI_LINE_PREFIX}${JSON.stringify({ ...SPEC, specVersion: 2 })}`,
    );
    expect(result).toEqual({ ok: false, error: "unsupported_spec_version" });
  });

  it("rejects lines over the byte limit", () => {
    const huge = `${GENUI_LINE_PREFIX}${JSON.stringify({
      ...SPEC,
      root: { type: "Stack", children: [{ type: "Text", text: "x".repeat(GENUI_LIMITS.maxLineBytes) }] },
    })}`;
    const result = validateGenuiLine(huge);
    expect(result.ok).toBe(false);
    if (!result.ok) expect(["line_too_long", "text_too_long"]).toContain(result.error);
  });
});

describe("parseAnswerParts", () => {
  it("keeps plain answers on the cheap path as one text part", () => {
    const parts = parseAnswerParts("普通回答，没有卡片。", true, true);
    expect(parts).toHaveLength(1);
    expect(parts[0]).toMatchObject({ kind: "text", text: "普通回答，没有卡片。" });
  });

  it("does not parse markers when the message is not UI-capable", () => {
    const content = `前言\n${BLOCK_LINE}\n后记`;
    const parts = parseAnswerParts(content, false, false);
    expect(countGenuiBlocks(parts)).toBe(0);
    expect(textOf(parts)).toContain(":::otaku-ui-v1");
  });

  it("renders text, card and following text in source order", () => {
    const content = `今天想聊点什么？\n${BLOCK_LINE}\n选好告诉我。`;
    const parts = parseAnswerParts(content, true, false);
    expect(parts.map((part) => part.kind)).toEqual(["text", "block", "text"]);
    expect(textOf(parts)).toContain("今天想聊点什么？");
    expect(textOf(parts)).toContain("选好告诉我。");
    const block = parts.find((part) => part.kind === "block");
    expect(block).toMatchObject({ blockIndex: 0 });
  });

  it("degrades an invalid block to a fixed readable prompt without dropping text", () => {
    const content = `前言\n${GENUI_LINE_PREFIX}{"specVersion":1,}\n后记`;
    const parts = parseAnswerParts(content, true, false);
    expect(parts.map((part) => part.kind)).toEqual(["text", "fallback", "text"]);
    const fallback = parts.find((part) => part.kind === "fallback");
    expect(fallback).toMatchObject({ blockIndex: 0, error: "invalid_json" });
    expect(textOf(parts)).toContain("前言");
    expect(textOf(parts)).toContain("后记");
  });

  it("shows a pending placeholder for an unterminated streaming line", () => {
    const content = `前言\n${GENUI_LINE_PREFIX}{"specVersion":1,"root":`;
    const parts = parseAnswerParts(content, true, true);
    expect(parts.map((part) => part.kind)).toEqual(["text", "pending"]);
    expect(textOf(parts)).not.toContain(":::otaku-ui-v1");
  });

  it("holds a split reserved prefix until it is disambiguated", () => {
    const parts = parseAnswerParts("正文\n:::otaku-ui-v", true, true);
    expect(parts.some((part) => part.kind === "pending")).toBe(true);
    expect(
      parts.some(
        (part) => part.kind === "text" && part.text.includes(":::otaku-ui-v"),
      ),
    ).toBe(false);
  });

  it("never leaks a single over-limit block line into prose", () => {
    const oversized = JSON.stringify({
      specVersion: 1,
      root: { type: "Text", text: "x".repeat(GENUI_LIMITS.maxLineBytes) },
    });
    const parts = parseAnswerParts(`${GENUI_LINE_PREFIX}${oversized}`, true, false);
    expect(
      parts.some(
        (part) => part.kind === "text" && part.text.includes(GENUI_LINE_PREFIX),
      ),
    ).toBe(false);
    expect(parts.some((part) => part.kind === "fallback")).toBe(true);
  });

  it("renders a completed block while later text is still streaming", () => {
    const content = `${BLOCK_LINE}\n正在补充说明`;
    const parts = parseAnswerParts(content, true, true);
    expect(parts.map((part) => part.kind)).toEqual(["block", "text"]);
  });

  it("ignores markers inside fenced code, quotes and indented code", () => {
    const content = [
      "```",
      BLOCK_LINE,
      "```",
      `> ${BLOCK_LINE}`,
      `    ${BLOCK_LINE}`,
    ].join("\n");
    const parts = parseAnswerParts(content, true, false);
    expect(countGenuiBlocks(parts)).toBe(0);
    expect(textOf(parts)).toContain(":::otaku-ui-v1");
  });

  it("ignores blocks beyond the per-answer limit", () => {
    const content = Array.from(
      { length: GENUI_LIMITS.maxBlocksPerAnswer + 2 },
      () => BLOCK_LINE,
    ).join("\n");
    const parts = parseAnswerParts(content, true, false);
    expect(countGenuiBlocks(parts)).toBe(GENUI_LIMITS.maxBlocksPerAnswer);
  });
});
