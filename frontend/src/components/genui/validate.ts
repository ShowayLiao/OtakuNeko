/**
 * genui 卡片块的严格校验（纯函数，无渲染依赖）。
 *
 * 规则与后端 `genui-interactive-output-v1` 的 Python 校验逐条对应：
 * 未知属性/未知类型/未知动作/未知来源/重复控件 id/非法日期/深度与数量上限
 * 一律拒绝；错误分类用于降级提示与测试断言，绝不把原始 JSON 交给用户。
 */

import {
  GENUI_ACTIONS,
  GENUI_BUTTON_VARIANTS,
  GENUI_CONTAINER_TYPES,
  GENUI_DATE_PATTERN,
  GENUI_GAPS,
  GENUI_GRID_COLUMNS,
  GENUI_HEADING_LEVELS,
  GENUI_ID_PATTERN,
  GENUI_LIMITS,
  GENUI_LINE_PREFIX,
  GENUI_NODE_TYPES,
  GENUI_SPEC_VERSION,
  GENUI_TEXT_TONES,
  GENUI_VALUE_PATTERN,
  type GenuiButtonNode,
  type GenuiChoiceGroupNode,
  type GenuiControlNode,
  type GenuiDatePickerNode,
  type GenuiGap,
  type GenuiGridColumns,
  type GenuiNode,
  type GenuiStackNode,
  type GenuiValidationError,
  type GenuiValidationResult,
  type ValidatedGenuiBlock,
} from "./schema";
import {
  RICH_CONTROL_CHARS,
  RICH_HTML_TAG_PATTERN,
} from "../rich/schema.generated";

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function utf8Length(text: string): number {
  if (typeof TextEncoder !== "undefined") {
    return new TextEncoder().encode(text).length;
  }
  // 测试环境兜底：非 ASCII 字符按 2 字节估算（真实浏览器均有 TextEncoder）。
  return text.split("").reduce((total, char) => {
    const code = char.codePointAt(0) ?? 0;
    return total + (code < 0x80 ? 1 : code < 0x800 ? 2 : 3);
  }, 0);
}

/** `YYYY-MM-DD` 且必须是真实存在的日历日期（含闰年）。 */
export function isValidGenuiDate(value: string): boolean {
  if (!GENUI_DATE_PATTERN.test(value)) return false;
  const [year, month, day] = value.split("-").map(Number);
  const date = new Date(Date.UTC(year, month - 1, day));
  return (
    date.getUTCFullYear() === year &&
    date.getUTCMonth() === month - 1 &&
    date.getUTCDate() === day
  );
}

function isGap(value: unknown): boolean {
  return (GENUI_GAPS as readonly number[]).includes(value as number);
}

function unknownProperty(
  object: Record<string, unknown>,
  allowed: readonly string[],
): string | null {
  for (const key of Object.keys(object)) {
    if (!allowed.includes(key)) return key;
  }
  return null;
}

const ALLOWED_PROPS: Record<string, readonly string[]> = {
  Stack: ["type", "gap", "children"],
  Row: ["type", "gap", "children"],
  Grid: ["type", "columns", "gap", "children"],
  Heading: ["type", "text", "level"],
  Text: ["type", "text", "tone"],
  Divider: ["type"],
  ChoiceGroup: ["type", "id", "label", "multiple", "options", "defaultValue"],
  DatePicker: ["type", "id", "label", "defaultValue", "min", "max"],
  Button: ["type", "label", "action", "sources", "variant"],
};

interface Walker {
  nodes: number;
  controls: Map<string, GenuiControlNode>;
  buttons: GenuiButtonNode[];
  error: GenuiValidationError | null;
}

function fail(walker: Walker, error: GenuiValidationError): null {
  walker.error = error;
  return null;
}

function checkId(walker: Walker, value: unknown): string | null {
  if (typeof value !== "string" || !GENUI_ID_PATTERN.test(value)) {
    return fail(walker, "id_invalid");
  }
  return value;
}

function checkValue(walker: Walker, value: unknown): string | null {
  if (typeof value !== "string" || !GENUI_VALUE_PATTERN.test(value)) {
    return fail(walker, "invalid_value");
  }
  return value;
}

function checkText(
  walker: Walker,
  value: unknown,
  maxLength: number,
  error: GenuiValidationError,
): string | null {
  if (typeof value !== "string") {
    return fail(walker, "invalid_value");
  }
  if (!value.trim()) return fail(walker, "invalid_value");
  // Mirror the agreed v1/backend plain-text safety: control chars and common
  // HTML/SVG/MathML tags are rejected even though React escapes text.
  if (RICH_CONTROL_CHARS.test(value) || RICH_HTML_TAG_PATTERN.test(value)) {
    return fail(walker, "invalid_value");
  }
  // Code-point length matches Python len(); keep the original string (no trim).
  if (Array.from(value).length > maxLength) return fail(walker, error);
  return value;
}

function walkControl(
  walker: Walker,
  node: Record<string, unknown>,
  type: string,
): GenuiControlNode | null {
  const id = checkId(walker, node.id);
  if (!id) return null;
  if (walker.controls.has(id)) return fail(walker, "duplicate_id");

  const label =
    node.label === undefined
      ? undefined
      : checkText(walker, node.label, GENUI_LIMITS.maxLabelLength, "label_too_long");
  if (node.label !== undefined && label === null) return null;

  if (type === "ChoiceGroup") {
    if (typeof node.multiple !== "boolean") return fail(walker, "invalid_value");
    const options = node.options;
    if (!Array.isArray(options) || options.length === 0) {
      return fail(walker, "invalid_option");
    }
    if (options.length > GENUI_LIMITS.maxOptions) {
      return fail(walker, "max_options_exceeded");
    }
    const values = new Set<string>();
    const parsedOptions: { value: string; label: string }[] = [];
    for (const option of options) {
      if (!isPlainObject(option)) return fail(walker, "invalid_option");
      const extra = unknownProperty(option, ["value", "label"]);
      if (extra) return fail(walker, "unknown_prop");
      const value = checkValue(walker, option.value);
      if (!value) return null;
      const optionLabel = checkText(
        walker,
        option.label,
        GENUI_LIMITS.maxOptionLabelLength,
        "label_too_long",
      );
      if (!optionLabel) return null;
      if (values.has(value)) return fail(walker, "invalid_option");
      values.add(value);
      parsedOptions.push({ value, label: optionLabel });
    }

    let defaultValue: string[] | undefined;
    if (node.defaultValue !== undefined) {
      const raw = node.defaultValue;
      if (!Array.isArray(raw) || raw.length === 0 || raw.length > GENUI_LIMITS.maxDefaults) {
        return fail(walker, "invalid_default");
      }
      const defaults: string[] = [];
      for (const item of raw) {
        const value = checkValue(walker, item);
        if (!value) return null;
        if (!values.has(value) || defaults.includes(value)) {
          return fail(walker, "invalid_default");
        }
        defaults.push(value);
      }
      if (!node.multiple && defaults.length > 1) {
        return fail(walker, "invalid_default");
      }
      defaultValue = defaults;
    }

    const control: GenuiChoiceGroupNode = {
      type: "ChoiceGroup",
      id,
      multiple: node.multiple,
      options: parsedOptions,
      ...(label == null ? {} : { label }),
      ...(defaultValue === undefined ? {} : { defaultValue }),
    };
    walker.controls.set(id, control);
    return control;
  }

  const dateError = "invalid_date";
  let defaultValue: string | undefined;
  let min: string | undefined;
  let max: string | undefined;
  for (const key of ["defaultValue", "min", "max"] as const) {
    const raw = node[key];
    if (raw === undefined) continue;
    if (typeof raw !== "string" || !isValidGenuiDate(raw)) {
      return fail(walker, dateError);
    }
    if (key === "defaultValue") defaultValue = raw;
    else if (key === "min") min = raw;
    else max = raw;
  }
  if (min && max && min > max) return fail(walker, "invalid_value");
  if (defaultValue && ((min && defaultValue < min) || (max && defaultValue > max))) {
    return fail(walker, "invalid_value");
  }

  const control: GenuiDatePickerNode = {
    type: "DatePicker",
    id,
    ...(label == null ? {} : { label }),
    ...(defaultValue === undefined ? {} : { defaultValue }),
    ...(min === undefined ? {} : { min }),
    ...(max === undefined ? {} : { max }),
  };
  walker.controls.set(id, control);
  return control;
}

function walkNode(
  walker: Walker,
  raw: unknown,
  depth: number,
): GenuiNode | null {
  if (!isPlainObject(raw)) return fail(walker, "invalid_value");
  const type = raw.type;
  if (typeof type !== "string" || !(GENUI_NODE_TYPES as readonly string[]).includes(type)) {
    return fail(walker, "unknown_type");
  }
  const extra = unknownProperty(raw, ALLOWED_PROPS[type] ?? []);
  if (extra) return fail(walker, "unknown_prop");
  if (depth > GENUI_LIMITS.maxDepth) return fail(walker, "depth_exceeded");

  walker.nodes += 1;
  if (walker.nodes > GENUI_LIMITS.maxNodes) {
    return fail(walker, "max_nodes_exceeded");
  }

  if ((GENUI_CONTAINER_TYPES as readonly string[]).includes(type)) {
    const childrenRaw = raw.children;
    if (!Array.isArray(childrenRaw) || childrenRaw.length === 0) {
      return fail(walker, "invalid_value");
    }
    if (childrenRaw.length > GENUI_LIMITS.maxChildren) {
      return fail(walker, "max_children_exceeded");
    }
    if (raw.gap !== undefined && !isGap(raw.gap)) {
      return fail(walker, "invalid_value");
    }
    if (type === "Grid" && !(GENUI_GRID_COLUMNS as readonly number[]).includes(raw.columns as number)) {
      return fail(walker, "invalid_value");
    }
    const children: GenuiNode[] = [];
    for (const child of childrenRaw) {
      const parsed = walkNode(walker, child, depth + 1);
      if (!parsed) return null;
      children.push(parsed);
    }
    const gap = raw.gap as GenuiGap | undefined;
    if (type === "Stack") {
      return { type: "Stack", ...(gap === undefined ? {} : { gap }), children };
    }
    if (type === "Row") {
      return { type: "Row", ...(gap === undefined ? {} : { gap }), children };
    }
    return {
      type: "Grid",
      columns: raw.columns as GenuiGridColumns,
      ...(gap === undefined ? {} : { gap }),
      children,
    };
  }

  if (type === "Heading") {
    // 契约 §6.3：level 可省略，省略时按 2 渲染；显式给出则必须是 2/3/4。
    const rawLevel = raw.level === undefined ? 2 : raw.level;
    if (!(GENUI_HEADING_LEVELS as readonly number[]).includes(rawLevel as number)) {
      return fail(walker, "invalid_value");
    }
    const text = checkText(
      walker,
      raw.text,
      GENUI_LIMITS.maxHeadingLength,
      "text_too_long",
    );
    if (!text) return null;
    return { type: "Heading", text, level: rawLevel as never };
  }

  if (type === "Text") {
    const text = checkText(
      walker,
      raw.text,
      GENUI_LIMITS.maxTextLength,
      "text_too_long",
    );
    if (!text) return null;
    if (raw.tone !== undefined && !(GENUI_TEXT_TONES as readonly string[]).includes(raw.tone as string)) {
      return fail(walker, "invalid_value");
    }
    return { type: "Text", text, tone: raw.tone as never };
  }

  if (type === "Divider") {
    return { type: "Divider" };
  }

  if (type === "ChoiceGroup" || type === "DatePicker") {
    return walkControl(walker, raw, type);
  }

  // Button
  const label = checkText(walker, raw.label, GENUI_LIMITS.maxLabelLength, "label_too_long");
  if (!label) return null;
  if (typeof raw.action !== "string" || !(GENUI_ACTIONS as readonly string[]).includes(raw.action)) {
    return fail(walker, "unknown_action");
  }
  const sourcesRaw = raw.sources;
  if (!Array.isArray(sourcesRaw) || sourcesRaw.length === 0) {
    return fail(walker, "invalid_value");
  }
  if (sourcesRaw.length > GENUI_LIMITS.maxSources) {
    return fail(walker, "invalid_value");
  }
  const sources: string[] = [];
  for (const source of sourcesRaw) {
    const id = checkId(walker, source);
    if (!id) return null;
    if (sources.includes(id)) return fail(walker, "invalid_value");
    sources.push(id);
  }
  if (raw.variant !== undefined && !(GENUI_BUTTON_VARIANTS as readonly string[]).includes(raw.variant as string)) {
    return fail(walker, "invalid_value");
  }
  const button: GenuiButtonNode = {
    type: "Button",
    label,
    action: raw.action as GenuiButtonNode["action"],
    sources,
    ...(raw.variant === undefined
      ? {}
      : { variant: raw.variant as GenuiButtonNode["variant"] }),
  };
  walker.buttons.push(button);
  return button;
}

/** 校验去掉前缀后的 JSON 载荷（测试与 parse 共用）。 */
export function validateGenuiPayload(payload: unknown): GenuiValidationResult {
  if (!isPlainObject(payload)) {
    return { ok: false, error: "invalid_value" };
  }
  const extraRoot = unknownProperty(payload, ["specVersion", "root"]);
  if (extraRoot) return { ok: false, error: "unknown_prop" };
  if (payload.specVersion !== GENUI_SPEC_VERSION) {
    return {
      ok: false,
      error:
        typeof payload.specVersion === "number"
          ? "unsupported_spec_version"
          : "invalid_spec_version",
    };
  }
  if (!isPlainObject(payload.root) || payload.root.type !== "Stack") {
    return { ok: false, error: "root_not_stack" };
  }

  const walker: Walker = {
    nodes: 0,
    controls: new Map(),
    buttons: [],
    error: null,
  };
  const root = walkNode(walker, payload.root, 1);
  if (walker.error || !root) {
    return { ok: false, error: walker.error ?? "invalid_value" };
  }
  if (root.type !== "Stack") {
    return { ok: false, error: "root_not_stack" };
  }

  for (const button of walker.buttons) {
    for (const source of button.sources) {
      if (!walker.controls.has(source)) {
        return { ok: false, error: "unknown_source" };
      }
    }
  }

  const block: ValidatedGenuiBlock = {
    specVersion: GENUI_SPEC_VERSION,
    root: root as GenuiStackNode,
    sourceLine: "",
    controls: walker.controls,
  };
  return { ok: true, block };
}

/** 校验一整行（含 `:::otaku-ui-v1 ` 前缀）。 */
export function validateGenuiLine(line: string): GenuiValidationResult {
  if (utf8Length(line) > GENUI_LIMITS.maxLineBytes) {
    return { ok: false, error: "line_too_long" };
  }
  if (!line.startsWith(GENUI_LINE_PREFIX)) {
    return { ok: false, error: "invalid_value" };
  }
  let payload: unknown;
  try {
    payload = JSON.parse(line.slice(GENUI_LINE_PREFIX.length));
  } catch {
    return { ok: false, error: "invalid_json" };
  }
  const result = validateGenuiPayload(payload);
  if (!result.ok) return result;
  return {
    ok: true,
    block: { ...result.block, sourceLine: line },
  };
}
