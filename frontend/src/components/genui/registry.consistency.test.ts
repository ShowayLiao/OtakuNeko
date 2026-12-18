/**
 * F5 一致性守卫：真实聊天渲染（生产 schema）与本地原型（lab）、后端注册表
 * 不能各维护一套“九原语 + 硬上限”而无人发现漂移。
 *
 * 本测试用 node:fs 直接读取三处源码与契约 fixture，按契约文档
 * `docs/contracts/genui-interactive-output-v1.md` 对齐：fixture 是权威词表，
 * 生产 schema 与后端必须逐值一致；lab 允许携带原型专用字段，但其共享子集
 * 必须一致，差异项在此固定列出，出现新差异即失败。
 */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

interface FixturePrimitive {
  type: string;
  controls?: boolean;
}

interface GenuiPrimitivesFixture {
  spec_version: number;
  prefix: string;
  limits: Record<string, number>;
  id_pattern: string;
  value_pattern: string;
  date_pattern: string;
  actions: string[];
  containers: string[];
  primitives: FixturePrimitive[];
}

const readRepoFile = (relativeToTestFile: string): string =>
  readFileSync(
    fileURLToPath(new URL(relativeToTestFile, import.meta.url)),
    "utf8",
  );

const PRODUCTION_SOURCE = readRepoFile("./schema.ts");
const LAB_SOURCE = readRepoFile("../../../lab/genui/src/spec/schema.ts");
const BACKEND_SOURCE = readRepoFile(
  "../../../../backend/src/harness_core/contracts/genui_output.py",
);
const FIXTURE = JSON.parse(
  readRepoFile(
    "../../../../docs/frontend-qa/deepseek/v2/fixtures/genui-primitives.json",
  ),
) as GenuiPrimitivesFixture;

function quotedStrings(block: string): string[] {
  return Array.from(block.matchAll(/"([^"]+)"/g), (match) => match[1]);
}

function tsArrayBlock(source: string, name: string): string {
  const match = new RegExp(
    `export const ${name} = \\[([\\s\\S]*?)\\]`,
  ).exec(source);
  if (!match) throw new Error(`${name} array not found`);
  return match[1];
}

function tsNumberObject(source: string, name: string): Record<string, number> {
  const match = new RegExp(
    `export const ${name} = \\{([\\s\\S]*?)\\}\\s*as const`,
  ).exec(source);
  if (!match) throw new Error(`${name} object not found`);
  return Object.fromEntries(
    Array.from(match[1].matchAll(/(\w+):\s*(\d+)/g), (entry) => [
      entry[1],
      Number(entry[2]),
    ]),
  );
}

function tsNumber(source: string, name: string): number {
  const match = new RegExp(`export const ${name} = (\\d+)`).exec(source);
  if (!match) throw new Error(`${name} not found`);
  return Number(match[1]);
}

function tsString(source: string, name: string): string {
  const match = new RegExp(`export const ${name} = "([^"]*)"`).exec(source);
  if (!match) throw new Error(`${name} not found`);
  return match[1];
}

function regexLiteral(source: string, name: string): string {
  const match = new RegExp(`export const ${name} = /([^/]+)/`).exec(source);
  if (!match) throw new Error(`${name} regex literal not found`);
  return match[1];
}

function pyFrozenStrings(name: string): string[] {
  const match = new RegExp(
    `${name} = frozenset\\(\\s*\\{([\\s\\S]*?)\\}\\s*\\)`,
  ).exec(BACKEND_SOURCE);
  if (!match) throw new Error(`${name} not found`);
  return quotedStrings(match[1]);
}

function pyNumber(name: string): number {
  const match = new RegExp(`^${name} = ([\\d_]+)$`, "m").exec(BACKEND_SOURCE);
  if (!match) throw new Error(`${name} not found`);
  return Number(match[1].replaceAll("_", ""));
}

function pyString(name: string): string {
  const match = new RegExp(`^${name} = "([^"]*)"$`, "m").exec(BACKEND_SOURCE);
  if (!match) throw new Error(`${name} not found`);
  return match[1];
}

const BACKEND_LIMIT_KEYS: Record<string, string> = {
  DEPTH: "maxDepth",
  NODES: "maxNodes",
  CHILDREN: "maxChildren",
  SOURCES: "maxSources",
  OPTIONS: "maxOptions",
  DEFAULTS: "maxDefaults",
  TEXT_LENGTH: "maxTextLength",
  HEADING_LENGTH: "maxHeadingLength",
  LABEL_LENGTH: "maxLabelLength",
  OPTION_LABEL_LENGTH: "maxOptionLabelLength",
  ID_LENGTH: "maxIdLength",
  LINE_BYTES: "maxLineBytes",
  BLOCKS_PER_ANSWER: "maxBlocksPerAnswer",
};

function backendLimits(): Record<string, number> {
  const limits: Record<string, number> = {};
  for (const match of BACKEND_SOURCE.matchAll(
    /^GENUI_MAX_(\w+) = ([\d_]+)$/gm,
  )) {
    const key = BACKEND_LIMIT_KEYS[match[1]];
    if (!key) continue;
    limits[key] = Number(match[2].replaceAll("_", ""));
  }
  return limits;
}

const productionNodeTypes = [
  ...quotedStrings(tsArrayBlock(PRODUCTION_SOURCE, "GENUI_CONTAINER_TYPES")),
  ...quotedStrings(tsArrayBlock(PRODUCTION_SOURCE, "GENUI_LEAF_TYPES")),
];
const productionContainers = quotedStrings(
  tsArrayBlock(PRODUCTION_SOURCE, "GENUI_CONTAINER_TYPES"),
);
const productionControls = quotedStrings(
  tsArrayBlock(PRODUCTION_SOURCE, "GENUI_CONTROL_TYPES"),
);
const productionLimits = tsNumberObject(PRODUCTION_SOURCE, "GENUI_LIMITS");
const productionActions = quotedStrings(
  tsArrayBlock(PRODUCTION_SOURCE, "GENUI_ACTIONS"),
);

const labPrimitives = quotedStrings(
  tsArrayBlock(LAB_SOURCE, "PRIMITIVE_TYPES"),
);
const labLimits = tsNumberObject(LAB_SOURCE, "LIMITS");
const labActions = quotedStrings(tsArrayBlock(LAB_SOURCE, "ALLOWED_ACTIONS"));

const backendNodeTypes = [
  ...pyFrozenStrings("GENUI_CONTAINER_TYPES"),
  ...pyFrozenStrings("GENUI_LEAF_TYPES"),
];
const backendActions = pyFrozenStrings("GENUI_ACTIONS");

const camelize = (snake: string): string =>
  snake.replace(/_([a-z])/g, (_all, letter: string) => letter.toUpperCase());

const fixtureLimits = Object.fromEntries(
  Object.entries(FIXTURE.limits).map(([key, value]) => [camelize(key), value]),
);
const fixtureTypes = FIXTURE.primitives.map((primitive) => primitive.type);
const fixtureControls = FIXTURE.primitives
  .filter((primitive) => primitive.controls === true)
  .map((primitive) => primitive.type);

describe("genui registry consistency (F5)", () => {
  it("keeps one nine-primitive vocabulary in production, lab, backend and fixture", () => {
    // 顺序：容器在前、叶子在后（fixture 用同一顺序），防止注册表漂移。
    expect(productionNodeTypes).toEqual(fixtureTypes);
    expect(productionContainers).toEqual(FIXTURE.containers);
    expect(productionControls).toEqual(fixtureControls);
    expect(labPrimitives).toEqual(fixtureTypes);
    expect([...backendNodeTypes].sort()).toEqual([...fixtureTypes].sort());
  });

  it("keeps production limits identical to the contract fixture", () => {
    expect(productionLimits).toEqual(fixtureLimits);
  });

  it("keeps backend limits identical to the contract fixture", () => {
    expect(backendLimits()).toEqual(fixtureLimits);
    // 后端另有两条契约未要求的内部上限：一条用于 transcript 摘要，一条用于
    // ui_selection.values 入参上限。它们不是原语/限制词表的一部分，但在此钉住，
    // 出现新增未登记上限时立即失败。
    const registered = new Set(Object.keys(BACKEND_LIMIT_KEYS));
    const unregistered = Array.from(
      BACKEND_SOURCE.matchAll(/^GENUI_MAX_(\w+) = /gm),
      (match) => match[1],
    ).filter((suffix) => !registered.has(suffix));
    expect(unregistered.sort()).toEqual([
      "SELECTION_VALUES",
      "SUMMARY_TEXT_LENGTH",
    ]);
  });

  it("keeps the lab's shared limits identical and pins its documented extras", () => {
    const labExtraKeys = Object.keys(labLimits).filter(
      (key) => !(key in fixtureLimits),
    );
    // lab 是本地原型：只允许一个契约未要求的展示长度上限，值在这里钉住。
    expect(labExtraKeys).toEqual(["maxDescriptionLength"]);
    expect(labLimits.maxDescriptionLength).toBe(160);

    for (const [key, value] of Object.entries(fixtureLimits)) {
      if (key in labLimits) expect(labLimits[key]).toBe(value);
    }
    // lab 不负责整段回答的行/块级别上限；缺这两项是已知且允许的差异。
    const labMissingFixtureKeys = Object.keys(fixtureLimits).filter(
      (key) => !(key in labLimits),
    );
    expect(labMissingFixtureKeys.sort()).toEqual([
      "maxBlocksPerAnswer",
      "maxLineBytes",
    ]);
  });

  it("keeps the protocol version, prefix and action list aligned", () => {
    expect(tsNumber(PRODUCTION_SOURCE, "GENUI_SPEC_VERSION")).toBe(
      FIXTURE.spec_version,
    );
    expect(tsString(PRODUCTION_SOURCE, "GENUI_LINE_PREFIX")).toBe(
      FIXTURE.prefix,
    );
    expect(pyNumber("GENUI_SPEC_VERSION")).toBe(FIXTURE.spec_version);
    expect(pyString("GENUI_OUTPUT_PREFIX")).toBe(FIXTURE.prefix);
    expect(tsNumber(LAB_SOURCE, "SPEC_VERSION")).toBe(FIXTURE.spec_version);

    expect(productionActions).toEqual(FIXTURE.actions);
    expect(labActions).toEqual(FIXTURE.actions);
    expect([...backendActions].sort()).toEqual([...FIXTURE.actions].sort());
  });

  it("keeps id/value/date patterns aligned with the fixture", () => {
    expect(regexLiteral(PRODUCTION_SOURCE, "GENUI_ID_PATTERN")).toBe(
      FIXTURE.id_pattern,
    );
    expect(regexLiteral(PRODUCTION_SOURCE, "GENUI_VALUE_PATTERN")).toBe(
      FIXTURE.value_pattern,
    );
    expect(regexLiteral(PRODUCTION_SOURCE, "GENUI_DATE_PATTERN")).toBe(
      FIXTURE.date_pattern,
    );

    // lab 原型用同一组 id/value/date 规则，避免本地可写、线上拒绝。
    expect(regexLiteral(LAB_SOURCE, "ID_PATTERN")).toBe(FIXTURE.id_pattern);
    expect(regexLiteral(LAB_SOURCE, "VALUE_PATTERN")).toBe(
      FIXTURE.value_pattern,
    );
    expect(regexLiteral(LAB_SOURCE, "DATE_PATTERN")).toBe(FIXTURE.date_pattern);
  });
});
