/**
 * L2 declarative-UI lab · registry and validation.
 *
 * One whitelist for both fixtures: unknown component types, unknown props,
 * banned props, unknown actions, malformed layout enums, over-long strings,
 * too many children/options, invalid dates and excessive depth/node counts are
 * rejected here. A rejected block is degraded by the caller; the surrounding
 * markdown text of the same assistant message keeps rendering.
 */

import {
  ALLOWED_ACTIONS,
  BANNED_PROP_NAMES,
  ID_PATTERN,
  LIMITS,
  PRIMITIVE_TYPES,
  SPEC_VERSION,
  VALUE_PATTERN,
  collectControls,
  isIsoDate,
  type ActionName,
  type BlockSpecPayload,
  type ButtonNode,
  type ChoiceGroupNode,
  type ChoiceOption,
  type ControlDeclaration,
  type DatePickerNode,
  type DividerNode,
  type GapToken,
  type GridNode,
  type HeadingNode,
  type LabNode,
  type PrimitiveType,
  type RowNode,
  type SpecError,
  type StackNode,
  type TextNode,
  type ValidationResult,
} from "./schema";

type RawNode = Record<string, unknown>;

interface ValidateCtx {
  errors: SpecError[];
  nodeCount: number;
  overflowed: boolean;
}

interface PrimitiveDefinition {
  type: PrimitiveType;
  /** Exactly the props the model is allowed to send; everything else is an error. */
  allowedProps: readonly string[];
  validate: (node: RawNode, path: string, depth: number, ctx: ValidateCtx) => LabNode | null;
}

const GAP_TOKENS: readonly GapToken[] = [0, 4, 8, 12, 16];

const isPlainObject = (value: unknown): value is RawNode => {
  if (typeof value !== "object" || value === null || Array.isArray(value)) return false;
  const proto = Object.getPrototypeOf(value);
  return proto === Object.prototype || proto === null;
};

const fail = (ctx: ValidateCtx, path: string, message: string) => {
  ctx.errors.push({ path, message });
};

const readString = (
  node: RawNode,
  key: string,
  path: string,
  ctx: ValidateCtx,
  options: { required?: boolean; max: number; pattern?: RegExp; patternHint?: string },
): string | undefined => {
  const value = node[key];
  if (value === undefined) {
    if (options.required) fail(ctx, `${path}.${key}`, `缺少必填属性「${key}」`);
    return undefined;
  }
  if (typeof value !== "string") {
    fail(ctx, `${path}.${key}`, `属性「${key}」必须是字符串`);
    return undefined;
  }
  if (options.required && value.trim().length === 0) {
    fail(ctx, `${path}.${key}`, `属性「${key}」不能为空`);
    return undefined;
  }
  if (value.length > options.max) {
    fail(ctx, `${path}.${key}`, `属性「${key}」超长（${value.length} > ${options.max}）`);
    return undefined;
  }
  if (options.pattern && !options.pattern.test(value)) {
    fail(ctx, `${path}.${key}`, options.patternHint ?? `属性「${key}」格式不合法`);
    return undefined;
  }
  return value;
};

const readEnum = <T extends string | number>(
  node: RawNode,
  key: string,
  path: string,
  ctx: ValidateCtx,
  allowed: readonly T[],
  required = false,
): T | undefined => {
  const value = node[key];
  if (value === undefined) {
    if (required) fail(ctx, `${path}.${key}`, `缺少必填属性「${key}」`);
    return undefined;
  }
  if (!allowed.includes(value as T)) {
    fail(ctx, `${path}.${key}`, `属性「${key}」取值不在允许范围内：${allowed.join(" / ")}`);
    return undefined;
  }
  return value as T;
};

const readChildren = (
  node: RawNode,
  path: string,
  depth: number,
  ctx: ValidateCtx,
): LabNode[] | null => {
  const value = node.children;
  if (value === undefined) {
    fail(ctx, `${path}.children`, "缺少必填属性「children」");
    return null;
  }
  if (!Array.isArray(value)) {
    fail(ctx, `${path}.children`, "属性「children」必须是数组");
    return null;
  }
  if (value.length === 0) {
    fail(ctx, `${path}.children`, "属性「children」至少需要 1 个子节点");
    return null;
  }
  if (value.length > LIMITS.maxChildren) {
    fail(ctx, `${path}.children`, `子节点过多（${value.length} > ${LIMITS.maxChildren}）`);
    return null;
  }
  const children: LabNode[] = [];
  value.forEach((child, index) => {
    const childPath = `${path}.children[${index}]`;
    if (depth + 1 > LIMITS.maxDepth) {
      fail(ctx, childPath, `嵌套深度超过上限（${LIMITS.maxDepth} 层）`);
      return;
    }
    const validated = validateNode(child, childPath, depth + 1, ctx);
    if (validated) children.push(validated);
  });
  return children;
};

const readOptions = (node: RawNode, path: string, ctx: ValidateCtx): ChoiceOption[] | null => {
  const value = node.options;
  if (value === undefined) {
    fail(ctx, `${path}.options`, "缺少必填属性「options」");
    return null;
  }
  if (!Array.isArray(value)) {
    fail(ctx, `${path}.options`, "属性「options」必须是数组");
    return null;
  }
  if (value.length === 0) {
    fail(ctx, `${path}.options`, "属性「options」至少需要 1 个选项");
    return null;
  }
  if (value.length > LIMITS.maxOptions) {
    fail(ctx, `${path}.options`, `选项过多（${value.length} > ${LIMITS.maxOptions}）`);
    return null;
  }
  const options: ChoiceOption[] = [];
  const seen = new Set<string>();
  value.forEach((raw, index) => {
    const optionPath = `${path}.options[${index}]`;
    if (!isPlainObject(raw)) {
      fail(ctx, optionPath, "选项必须是对象");
      return;
    }
    for (const key of Object.keys(raw)) {
      if (key !== "value" && key !== "label" && key !== "description") {
        fail(ctx, `${optionPath}.${key}`, `选项不支持属性「${key}」`);
      }
    }
    const optionValue = readString(raw, "value", optionPath, ctx, {
      required: true,
      max: LIMITS.maxIdLength,
      pattern: VALUE_PATTERN,
      patternHint: "选项 value 只能包含字母、数字、_ . : -，且以字母或数字开头",
    });
    const label = readString(raw, "label", optionPath, ctx, {
      required: true,
      max: LIMITS.maxOptionLabelLength,
    });
    const description = readString(raw, "description", optionPath, ctx, {
      max: LIMITS.maxDescriptionLength,
    });
    if (!optionValue || !label) return;
    if (seen.has(optionValue)) {
      fail(ctx, `${optionPath}.value`, `选项 value 重复：「${optionValue}」`);
      return;
    }
    seen.add(optionValue);
    options.push({ value: optionValue, label, ...(description ? { description } : {}) });
  });
  return options.length > 0 ? options : null;
};

const readDefaultValues = (
  node: RawNode,
  path: string,
  ctx: ValidateCtx,
  options: readonly ChoiceOption[],
  multiple: boolean,
): string[] | undefined => {
  const value = node.defaultValue;
  if (value === undefined) return undefined;
  if (!Array.isArray(value)) {
    fail(ctx, `${path}.defaultValue`, "属性「defaultValue」必须是字符串数组");
    return undefined;
  }
  if (value.length > LIMITS.maxDefaults) {
    fail(ctx, `${path}.defaultValue`, `默认选项过多（${value.length} > ${LIMITS.maxDefaults}）`);
    return undefined;
  }
  if (!multiple && value.length > 1) {
    fail(ctx, `${path}.defaultValue`, "单选组只能有一个默认值");
    return undefined;
  }
  const declared = new Set(options.map((option) => option.value));
  const result: string[] = [];
  value.forEach((raw, index) => {
    if (typeof raw !== "string") {
      fail(ctx, `${path}.defaultValue[${index}]`, "默认值必须是字符串");
      return;
    }
    if (!declared.has(raw)) {
      fail(ctx, `${path}.defaultValue[${index}]`, `默认值「${raw}」不在选项中声明`);
      return;
    }
    result.push(raw);
  });
  return result;
};

const readDate = (
  node: RawNode,
  key: string,
  path: string,
  ctx: ValidateCtx,
  required = false,
): string | undefined => {
  const value = readString(node, key, path, ctx, { required, max: 10 });
  if (value === undefined) return undefined;
  if (!isIsoDate(value)) {
    fail(ctx, `${path}.${key}`, `属性「${key}」不是合法日期（YYYY-MM-DD）：${value}`);
    return undefined;
  }
  return value;
};

const validateChoiceGroup = (
  node: RawNode,
  path: string,
  _depth: number,
  ctx: ValidateCtx,
): ChoiceGroupNode | null => {
  const multiple = node.multiple;
  if (typeof multiple !== "boolean") {
    fail(ctx, `${path}.multiple`, "属性「multiple」必须是布尔值");
    return null;
  }
  const id = readString(node, "id", path, ctx, {
    required: true,
    max: LIMITS.maxIdLength,
    pattern: ID_PATTERN,
    patternHint: "控件 id 只能使用字母、数字、_ -，且以字母开头",
  });
  const label = readString(node, "label", path, ctx, { max: LIMITS.maxLabelLength });
  const options = readOptions(node, path, ctx);
  if (!id || !options) return null;
  const defaultValue = readDefaultValues(node, path, ctx, options, multiple);
  return { type: "ChoiceGroup", id, multiple, options, ...(label ? { label } : {}), ...(defaultValue ? { defaultValue } : {}) };
};

const validateDatePicker = (
  node: RawNode,
  path: string,
  _depth: number,
  ctx: ValidateCtx,
): DatePickerNode | null => {
  const id = readString(node, "id", path, ctx, {
    required: true,
    max: LIMITS.maxIdLength,
    pattern: ID_PATTERN,
    patternHint: "控件 id 只能使用字母、数字、_ -，且以字母开头",
  });
  const label = readString(node, "label", path, ctx, { max: LIMITS.maxLabelLength });
  const defaultValue = readDate(node, "defaultValue", path, ctx);
  const min = readDate(node, "min", path, ctx);
  const max = readDate(node, "max", path, ctx);
  if (!id) return null;
  if (min && max && min > max) {
    fail(ctx, `${path}.min`, "min 不能晚于 max");
    return null;
  }
  if (defaultValue && min && defaultValue < min) {
    fail(ctx, `${path}.defaultValue`, "defaultValue 早于 min");
    return null;
  }
  if (defaultValue && max && defaultValue > max) {
    fail(ctx, `${path}.defaultValue`, "defaultValue 晚于 max");
    return null;
  }
  return {
    type: "DatePicker",
    id,
    ...(label ? { label } : {}),
    ...(defaultValue ? { defaultValue } : {}),
    ...(min ? { min } : {}),
    ...(max ? { max } : {}),
  };
};

const validateButton = (
  node: RawNode,
  path: string,
  _depth: number,
  ctx: ValidateCtx,
): ButtonNode | null => {
  const label = readString(node, "label", path, ctx, {
    required: true,
    max: LIMITS.maxLabelLength,
  });
  const action = readEnum(node, "action", path, ctx, ALLOWED_ACTIONS, true) as ActionName | undefined;
  const variant = readEnum(node, "variant", path, ctx, ["primary", "default"] as const);

  const sourcesRaw = node.sources;
  let sources: string[] | null = null;
  if (!Array.isArray(sourcesRaw)) {
    fail(ctx, `${path}.sources`, "属性「sources」必须是字符串数组");
  } else if (sourcesRaw.length === 0 || sourcesRaw.length > LIMITS.maxSources) {
    fail(ctx, `${path}.sources`, `sources 数量必须在 1 ~ ${LIMITS.maxSources} 之间`);
  } else {
    const seen = new Set<string>();
    const values: string[] = [];
    sourcesRaw.forEach((raw, index) => {
      if (typeof raw !== "string" || !ID_PATTERN.test(raw)) {
        fail(ctx, `${path}.sources[${index}]`, "sources 中的控件 id 格式不合法");
        return;
      }
      if (seen.has(raw)) {
        fail(ctx, `${path}.sources[${index}]`, `sources 中控件 id 重复：「${raw}」`);
        return;
      }
      seen.add(raw);
      values.push(raw);
    });
    if (values.length === sourcesRaw.length) sources = values;
  }

  if (!label || !action || !sources) return null;
  return { type: "Button", label, action, sources, ...(variant ? { variant } : {}) };
};

const validateHeading = (
  node: RawNode,
  path: string,
  _depth: number,
  ctx: ValidateCtx,
): HeadingNode | null => {
  const text = readString(node, "text", path, ctx, {
    required: true,
    max: LIMITS.maxHeadingLength,
  });
  const level = readEnum(node, "level", path, ctx, [2, 3, 4] as const);
  if (!text) return null;
  return { type: "Heading", text, ...(level ? { level } : {}) };
};

const validateText = (
  node: RawNode,
  path: string,
  _depth: number,
  ctx: ValidateCtx,
): TextNode | null => {
  const text = readString(node, "text", path, ctx, {
    required: true,
    max: LIMITS.maxTextLength,
  });
  const tone = readEnum(node, "tone", path, ctx, ["default", "secondary"] as const);
  if (!text) return null;
  return { type: "Text", text, ...(tone ? { tone } : {}) };
};

const validateDivider = (): DividerNode => ({ type: "Divider" });

const buildContainer = (
  type: "Stack" | "Row" | "Grid",
  extra: { columns?: 1 | 2 | 3 | 4 } = {},
) => {
  const validate = (node: RawNode, path: string, depth: number, ctx: ValidateCtx) => {
    const gap = readEnum(node, "gap", path, ctx, GAP_TOKENS);
    const children = readChildren(node, path, depth, ctx);
    if (type === "Grid") {
      const columns = readEnum(node, "columns", path, ctx, [1, 2, 3, 4] as const, true);
      if (!children || columns === undefined) return null;
      const grid: GridNode = {
        type: "Grid",
        columns,
        children,
        ...(gap !== undefined ? { gap } : {}),
      };
      return grid;
    }
    if (!children) return null;
    if (type === "Stack") {
      const stack: StackNode = { type: "Stack", children, ...(gap !== undefined ? { gap } : {}) };
      return stack;
    }
    const row: RowNode = { type: "Row", children, ...(gap !== undefined ? { gap } : {}) };
    return row;
  };
  return validate;
};

/**
 * The single whitelist. Adding a primitive means adding its entry here and a
 * renderer case in `src/render/renderNode.tsx`; fixtures and tests share it.
 */
export const PRIMITIVE_REGISTRY: Record<PrimitiveType, PrimitiveDefinition> = {
  Stack: { type: "Stack", allowedProps: ["gap", "children"], validate: buildContainer("Stack") },
  Row: { type: "Row", allowedProps: ["gap", "children"], validate: buildContainer("Row") },
  Grid: {
    type: "Grid",
    allowedProps: ["columns", "gap", "children"],
    validate: buildContainer("Grid"),
  },
  Heading: {
    type: "Heading",
    allowedProps: ["text", "level"],
    validate: validateHeading,
  },
  Text: {
    type: "Text",
    allowedProps: ["text", "tone"],
    validate: validateText,
  },
  Divider: {
    type: "Divider",
    allowedProps: [],
    validate: validateDivider,
  },
  ChoiceGroup: {
    type: "ChoiceGroup",
    allowedProps: ["id", "label", "multiple", "options", "defaultValue"],
    validate: validateChoiceGroup,
  },
  DatePicker: {
    type: "DatePicker",
    allowedProps: ["id", "label", "defaultValue", "min", "max"],
    validate: validateDatePicker,
  },
  Button: {
    type: "Button",
    allowedProps: ["label", "action", "sources", "variant"],
    validate: validateButton,
  },
};

const validateNode = (
  input: unknown,
  path: string,
  depth: number,
  ctx: ValidateCtx,
): LabNode | null => {
  if (ctx.overflowed) return null;
  if (depth > LIMITS.maxDepth) {
    fail(ctx, path, `嵌套深度超过上限（${LIMITS.maxDepth} 层）`);
    return null;
  }
  if (!isPlainObject(input)) {
    fail(ctx, path, "节点必须是普通 JSON 对象");
    return null;
  }
  ctx.nodeCount += 1;
  if (ctx.nodeCount > LIMITS.maxNodes) {
    ctx.overflowed = true;
    fail(ctx, path, `节点总数超过上限（${LIMITS.maxNodes}）`);
    return null;
  }

  const rawType = input.type;
  if (typeof rawType !== "string") {
    fail(ctx, `${path}.type`, "节点缺少字符串属性「type」");
    return null;
  }
  // Own keys only: a bare index would hit inherited names such as "toString"
  // (its `validate` is Function.prototype.toString, not a validator), letting
  // an unrecognised component through as an internal error instead of a
  // degraded block.
  const definition = Object.prototype.hasOwnProperty.call(PRIMITIVE_REGISTRY, rawType)
    ? (PRIMITIVE_REGISTRY as Record<string, PrimitiveDefinition>)[rawType]
    : undefined;
  if (!definition) {
    fail(ctx, `${path}.type`, `未知组件类型「${rawType}」，允许：${PRIMITIVE_TYPES.join(" / ")}`);
    return null;
  }

  for (const key of Object.keys(input)) {
    if (key === "type") continue;
    if (/^on[a-zA-Z]/.test(key)) {
      fail(ctx, `${path}.${key}`, `禁止事件处理函数属性「${key}」：交互只能通过预置动作表达`);
      continue;
    }
    if (BANNED_PROP_NAMES.has(key)) {
      fail(ctx, `${path}.${key}`, `禁止的属性「${key}」：不接受 HTML / JS / 样式注入`);
      continue;
    }
    if (!definition.allowedProps.includes(key)) {
      fail(ctx, `${path}.${key}`, `组件「${definition.type}」不支持属性「${key}」`);
    }
  }

  return definition.validate(input, path, depth, ctx);
};

/**
 * Validates one assistant-message block. Errors are reported per path and only
 * this block is degraded — the caller keeps rendering adjacent text/other blocks.
 */
export function validateBlockSpec(payload: BlockSpecPayload | unknown): ValidationResult {
  const errors: SpecError[] = [];
  const ctx: ValidateCtx = { errors, nodeCount: 0, overflowed: false };

  if (!isPlainObject(payload)) {
    return { ok: false, errors: [{ path: "block", message: "区块数据必须是普通 JSON 对象" }] };
  }
  if (payload.specVersion !== SPEC_VERSION) {
    errors.push({
      path: "block.specVersion",
      message: `不支持的 specVersion：${String(payload.specVersion)}（当前为 ${SPEC_VERSION}）`,
    });
  }
  if (!("root" in payload)) {
    errors.push({ path: "block.root", message: "区块缺少 root 节点" });
  }

  const root = "root" in payload ? validateNode(payload.root, "root", 1, ctx) : null;

  if (root && errors.length === 0) {
    const controls = collectControls(root);
    const seen = new Set<string>();
    for (const control of controls) {
      if (seen.has(control.id)) {
        errors.push({
          path: `root.control.${control.id}`,
          message: `控件 id 在同一区块内重复：「${control.id}」`,
        });
      }
      seen.add(control.id);
    }
    if (errors.length === 0) {
      return { ok: true, root, controls };
    }
  }

  if (errors.length === 0) {
    errors.push({ path: "root", message: "区块校验失败（未提供原因）" });
  }
  return { ok: false, errors };
}

export type { ControlDeclaration };
