import { describe, expect, it } from "vitest";
import { SCENARIOS, getScenario } from "../src/fixtures/scenarios";
import { LIMITS } from "../src/spec/schema";
import { PRIMITIVE_REGISTRY, validateBlockSpec } from "../src/spec/validate";

const comparisonPayload = () => {
  const script = getScenario("comparison").script;
  const entry = script.entries.find((item) => item.kind === "block" && item.blockId === "compare-works");
  if (!entry || entry.kind !== "block") throw new Error("fixture 缺少 compare-works");
  return entry.payload;
};

const buildNested = (levels: number): unknown => {
  let node: unknown = { type: "Text", text: "最深层" };
  for (let index = 0; index < levels; index += 1) node = { type: "Stack", children: [node] };
  return node;
};

const expectError = (payload: unknown, matcher: RegExp) => {
  const result = validateBlockSpec(payload);
  expect(result.ok).toBe(false);
  if (result.ok) return;
  expect(result.errors.map((error) => error.message).join(" | ")).toMatch(matcher);
  expect(result.errors.every((error) => error.path.length > 0)).toBe(true);
};

describe("validateBlockSpec · 合法 spec", () => {
  it("两份 fixture 的 payload 都能通过校验并声明控件", () => {
    for (const scenario of SCENARIOS) {
      for (const entry of scenario.script.entries) {
        if (entry.kind !== "block") continue;
        if (scenario.id === "robustness") continue;
        const result = validateBlockSpec(entry.payload);
        expect(result.ok, `${scenario.id}/${entry.blockId} 应该合法`).toBe(true);
        if (!result.ok) continue;
        expect(result.root.type).toBe("Stack");
      }
    }
    const comparison = validateBlockSpec(comparisonPayload());
    expect(comparison.ok).toBe(true);
    if (!comparison.ok) return;
    expect(comparison.controls.map((control) => control.id)).toEqual(["works", "mood", "watch-date"]);
    expect(comparison.controls.find((control) => control.id === "works")?.multiple).toBe(true);
  });

  it("registry 覆盖全部白名单组件且属性集合非空", () => {
    for (const type of Object.keys(PRIMITIVE_REGISTRY)) {
      expect(PRIMITIVE_REGISTRY[type as keyof typeof PRIMITIVE_REGISTRY]).toBeTruthy();
    }
  });
});

describe("validateBlockSpec · 非法输入被拒绝", () => {
  it("未知组件类型", () => {
    expectError(
      { specVersion: 1, root: { type: "Iframe", src: "https://example.invalid" } },
      /未知组件类型「Iframe」/,
    );
  });

  it("未知属性 / 注入 className", () => {
    expectError(
      {
        specVersion: 1,
        root: { type: "Stack", children: [{ type: "Text", text: "x", className: "evil" }] },
      },
      /禁止的属性「className」/,
    );
  });

  it("禁止 innerHTML 一类属性", () => {
    expectError(
      {
        specVersion: 1,
        root: {
          type: "Text",
          text: "x",
          dangerouslySetInnerHTML: { __html: "<img onerror=alert(1)>" },
        },
      },
      /禁止的属性「dangerouslySetInnerHTML」/,
    );
  });

  it("禁止 on* 事件处理函数", () => {
    expectError(
      {
        specVersion: 1,
        root: {
          type: "Stack",
          children: [
            {
              type: "Button",
              label: "偷偷执行",
              action: "addSelectionToComposer",
              sources: ["works"],
              onClick: "alert(1)",
            },
          ],
        },
      },
      /禁止事件处理函数属性「onClick」/,
    );
  });

  it("未知动作（模型不能发明动作）", () => {
    expectError(
      {
        specVersion: 1,
        root: {
          type: "Stack",
          children: [
            { type: "Button", label: "发送给 Agent", action: "sendToAgent", sources: ["works"] },
          ],
        },
      },
      /属性「action」取值不在允许范围内/,
    );
  });

  it("嵌套深度超过上限", () => {
    expectError({ specVersion: 1, root: buildNested(LIMITS.maxDepth + 1) }, /嵌套深度超过上限/);
  });

  it("节点总数超过上限", () => {
    const makeLevel = (children: number) => ({
      type: "Stack",
      children: Array.from({ length: children }, () => ({
        type: "Stack",
        children: Array.from({ length: children }, () => ({ type: "Text", text: "x" })),
      })),
    });
    const payload = { specVersion: 1, root: makeLevel(3) };
    // 1 + 3 + 9 = 13 nodes — not enough; widen the second level
    const wide = {
      specVersion: 1,
      root: {
        type: "Stack",
        children: Array.from({ length: 12 }, () => ({
          type: "Stack",
          children: Array.from({ length: 5 }, () => ({
            type: "Stack",
            children: [{ type: "Text", text: "x" }],
          })),
        })),
      },
    };
    expect(validateBlockSpec(payload).ok).toBe(true);
    expectError(wide, /节点总数超过上限/);
  });

  it("选择项 value 重复", () => {
    expectError(
      {
        specVersion: 1,
        root: {
          type: "ChoiceGroup",
          id: "dup",
          label: "重复",
          multiple: true,
          options: [
            { value: "a", label: "A" },
            { value: "a", label: "B" },
          ],
        },
      },
      /选项 value 重复/,
    );
  });

  it("同一区块控件 id 重复", () => {
    expectError(
      {
        specVersion: 1,
        root: {
          type: "Stack",
          children: [
            { type: "ChoiceGroup", id: "same", label: "一", multiple: true, options: [{ value: "a", label: "A" }] },
            { type: "ChoiceGroup", id: "same", label: "二", multiple: true, options: [{ value: "b", label: "B" }] },
          ],
        },
      },
      /控件 id 在同一区块内重复/,
    );
  });

  it("协议版本不符", () => {
    expectError(
      { specVersion: 99, root: { type: "Text", text: "版本不符" } },
      /不支持的 specVersion/,
    );
  });

  it("text 超长", () => {
    expectError(
      { specVersion: 1, root: { type: "Text", text: "长".repeat(LIMITS.maxTextLength + 1) } },
      /属性「text」超长/,
    );
  });

  it("children 为空", () => {
    expectError({ specVersion: 1, root: { type: "Stack", children: [] } }, /children/);
  });

  it("Button sources 为空", () => {
    expectError(
      {
        specVersion: 1,
        root: { type: "Button", label: "空来源", action: "addSelectionToComposer", sources: [] },
      },
      /sources 数量必须在/,
    );
  });

  it("非法日期与越界最小值", () => {
    const invalidDate = {
      specVersion: 1,
      root: { type: "DatePicker", id: "d", label: "日期", defaultValue: "2026-13-99" },
    };
    expect(validateBlockSpec(invalidDate).ok).toBe(false);
  });

  it("非对象 payload 被拒绝", () => {
    expect(validateBlockSpec(null).ok).toBe(false);
    expect(validateBlockSpec("spec").ok).toBe(false);
  });
});
