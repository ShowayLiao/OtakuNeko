/**
 * Rich Content v2 canonical-schema contract tests.
 *
 * The shared corpus is consumed by the Python validator as well
 * (`backend/tests/harness/contracts/test_rich_schema_contract.py`); both sides
 * must agree on ok/error and normalized roots. Boundary cases pin the values
 * that previously drifted between the hand-written mirrors.
 */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

import {
  RICH_FIELD_LIMITS,
  RICH_CONTROL_CHARS,
  RICH_COUNTS,
  RICH_HTML_TAG_PATTERN,
  RICH_LINE_PREFIX,
} from "./schema";
import { validateRichLine, validateRichPayload } from "./validate";

interface CorpusCase {
  name: string;
  payload?: unknown;
  payloadText?: string;
  expect: { ok: boolean; error?: string; root?: unknown };
}

function readRepoJson(relative: string): unknown {
  return JSON.parse(
    readFileSync(fileURLToPath(new URL(relative, import.meta.url)), "utf8"),
  );
}

const CORPUS = readRepoJson(
  "../../../../docs/contracts/rich-content-v2.corpus.json",
) as { cases: CorpusCase[] };

function lineFor(entry: CorpusCase): string {
  if (entry.payloadText !== undefined) return `${RICH_LINE_PREFIX}${entry.payloadText}`;
  return `${RICH_LINE_PREFIX}${JSON.stringify(entry.payload)}`;
}

describe("共享差分语料 rich-content-v2.corpus.json", () => {
  it.each(CORPUS.cases.map((entry) => [entry.name, entry] as const))(
    "%s",
    (_name, entry) => {
      const result = validateRichLine(lineFor(entry));
      if (entry.expect.ok) {
        expect(result.ok, result.ok ? undefined : `${result.error}: ${result.reason}`).toBe(
          true,
        );
        if (!result.ok) return;
        if (entry.expect.root !== undefined) {
          expect(result.root.root).toEqual(entry.expect.root);
        }
      } else {
        expect(result.ok).toBe(false);
        if (result.ok) return;
        expect(result.error).toBe(entry.expect.error);
      }
    },
  );
});

function media(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    type: "MediaDetail",
    item: {
      provider: "tmdb",
      provider_id: "603",
      media_type: "movie",
      title: "示例",
      source_name: "TMDB",
      ...overrides,
    },
  };
}

describe("契约边界值（防双端再次漂移）", () => {
  it("Heading 160 通过、161 拒绝", () => {
    const ok = validateRichPayload({
      specVersion: 2,
      root: { type: "Heading", text: "字".repeat(160) },
    });
    expect(ok.ok).toBe(true);
    const tooLong = validateRichPayload({
      specVersion: 2,
      root: { type: "Heading", text: "字".repeat(161) },
    });
    expect(tooLong).toMatchObject({ ok: false, error: "field_invalid" });
  });

  it("overview 1000 通过、1001 拒绝；status 40/41", () => {
    expect(
      validateRichPayload({ specVersion: 2, root: media({ overview: "长".repeat(1000) }) })
        .ok,
    ).toBe(true);
    expect(
      validateRichPayload({ specVersion: 2, root: media({ overview: "长".repeat(1001) }) }),
    ).toMatchObject({ ok: false, error: "field_invalid" });
    expect(
      validateRichPayload({ specVersion: 2, root: media({ status: "状".repeat(40) }) }).ok,
    ).toBe(true);
    expect(
      validateRichPayload({ specVersion: 2, root: media({ status: "状".repeat(41) }) }),
    ).toMatchObject({ ok: false, error: "field_invalid" });
  });

  it("genre 单项 40/41，cast 10/11", () => {
    const collection = (genres: string[], cast?: string[]) => ({
      specVersion: 2,
      root: {
        type: "MediaCollection",
        items: [
          {
            provider: "tmdb",
            provider_id: "603",
            media_type: "movie",
            title: "示例",
            genres,
            ...(cast === undefined ? {} : { cast }),
          },
        ],
      },
    });
    expect(validateRichPayload(collection(["类".repeat(40)])).ok).toBe(true);
    expect(validateRichPayload(collection(["类".repeat(41)]))).toMatchObject({
      ok: false,
      error: "field_invalid",
    });
    expect(
      validateRichPayload(
        collection(["科幻"], Array.from({ length: 10 }, (_value, index) => String(index))),
      ).ok,
    ).toBe(true);
    expect(
      validateRichPayload(
        collection(["科幻"], Array.from({ length: 11 }, (_value, index) => String(index))),
      ),
    ).toMatchObject({ ok: false, error: "limit_exceeded" });
  });

  it("provider_id 允许可见 ASCII；rating.source 必填", () => {
    const visible = validateRichPayload({
      specVersion: 2,
      root: media({ provider_id: "603/abc" }),
    });
    expect(visible.ok).toBe(true);
    const missingRatingSource = validateRichPayload({
      specVersion: 2,
      root: media({ rating: { value: 8, scale: 10 } }),
    });
    expect(missingRatingSource).toMatchObject({ ok: false, error: "field_required" });
  });

  it("Chart.source 80 通过、81 拒绝", () => {
    const chart = (source: string) => ({
      specVersion: 2,
      root: {
        type: "Chart",
        kind: "bar",
        series: [{ label: "A", value: 1 }],
        source,
      },
    });
    expect(validateRichPayload(chart("来".repeat(80))).ok).toBe(true);
    expect(validateRichPayload(chart("来".repeat(81)))).toMatchObject({
      ok: false,
      error: "field_invalid",
    });
  });

  it("共享限制值来自生成物，且 HTML/控制字符与后端一致", () => {
    expect(RICH_FIELD_LIMITS.headingText).toBe(160);
    expect(RICH_FIELD_LIMITS.mediaOverview).toBe(1000);
    expect(RICH_FIELD_LIMITS.mediaStatus).toBe(40);
    expect(RICH_FIELD_LIMITS.mediaGenre).toBe(40);
    expect(RICH_COUNTS.maxCast).toBe(10);
    expect(RICH_CONTROL_CHARS.test("\t")).toBe(true);
    expect(RICH_HTML_TAG_PATTERN.test("<b>x</b>")).toBe(true);
  });
});
