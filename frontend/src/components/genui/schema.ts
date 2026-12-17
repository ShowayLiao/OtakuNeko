/**
 * genui-interactive-output-v1 的前端类型、硬上限与错误分类。
 *
 * 与后端共用 `docs/frontend-qa/deepseek/v2/fixtures/genui-primitives.json` 的
 * 词表；本文件不依赖任何渲染代码，纯类型 + 常量，可被 parse/校验/渲染共用。
 * 不可信来源：卡片 JSON 来自模型输出，只能作为展示数据，不能作为指令。
 */

export const GENUI_SPEC_VERSION = 1 as const;

/** 答案正文中的块起始标记；标记后必须恰好一个 ASCII 空格再跟紧凑 JSON。 */
export const GENUI_LINE_PREFIX = ":::otaku-ui-v1 ";

export const GENUI_LIMITS = {
  maxDepth: 6,
  maxNodes: 60,
  maxChildren: 12,
  maxOptions: 20,
  maxSources: 6,
  maxBlocksPerAnswer: 6,
  maxLineBytes: 16384,
  maxTextLength: 600,
  maxHeadingLength: 160,
  maxLabelLength: 120,
  maxOptionLabelLength: 80,
  maxIdLength: 64,
  maxDefaults: 20,
} as const;

/** 控件/选项 id：字母开头，允许字母数字下划线连字符。 */
export const GENUI_ID_PATTERN = /^[A-Za-z][A-Za-z0-9_-]{0,63}$/;
/** 选项 value/默认值：字母数字开头，允许字母数字 `_.:-`。 */
export const GENUI_VALUE_PATTERN = /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$/;
export const GENUI_DATE_PATTERN = /^\d{4}-\d{2}-\d{2}$/;

export const GENUI_GAPS = [0, 4, 8, 12, 16] as const;
export type GenuiGap = (typeof GENUI_GAPS)[number];

export const GENUI_GRID_COLUMNS = [1, 2, 3, 4] as const;
export type GenuiGridColumns = (typeof GENUI_GRID_COLUMNS)[number];

export const GENUI_HEADING_LEVELS = [2, 3, 4] as const;
export type GenuiHeadingLevel = (typeof GENUI_HEADING_LEVELS)[number];

export const GENUI_TEXT_TONES = ["default", "secondary"] as const;
export type GenuiTextTone = (typeof GENUI_TEXT_TONES)[number];

export const GENUI_ACTIONS = ["addSelectionToComposer"] as const;
export type GenuiAction = (typeof GENUI_ACTIONS)[number];

export const GENUI_BUTTON_VARIANTS = ["primary", "default"] as const;
export type GenuiButtonVariant = (typeof GENUI_BUTTON_VARIANTS)[number];

/** 所有容器节点类型（children 递归）。 */
export const GENUI_CONTAINER_TYPES = ["Stack", "Row", "Grid"] as const;
/** 所有叶子/控件节点类型。 */
export const GENUI_LEAF_TYPES = [
  "Heading",
  "Text",
  "Divider",
  "ChoiceGroup",
  "DatePicker",
  "Button",
] as const;
export const GENUI_NODE_TYPES = [
  ...GENUI_CONTAINER_TYPES,
  ...GENUI_LEAF_TYPES,
] as const;
export type GenuiNodeType = (typeof GENUI_NODE_TYPES)[number];

/** 可携带值、能被 Button.sources 引用的控件。 */
export const GENUI_CONTROL_TYPES = ["ChoiceGroup", "DatePicker"] as const;
export type GenuiControlType = (typeof GENUI_CONTROL_TYPES)[number];

export interface GenuiNodeBase {
  type: string;
}

export interface GenuiStackNode extends GenuiNodeBase {
  type: "Stack";
  gap?: GenuiGap;
  children: GenuiNode[];
}

export interface GenuiRowNode extends GenuiNodeBase {
  type: "Row";
  gap?: GenuiGap;
  children: GenuiNode[];
}

export interface GenuiGridNode extends GenuiNodeBase {
  type: "Grid";
  columns: GenuiGridColumns;
  gap?: GenuiGap;
  children: GenuiNode[];
}

export interface GenuiHeadingNode extends GenuiNodeBase {
  type: "Heading";
  text: string;
  /** wire 可省略 level（省略=默认 2）；校验后统一补齐为 2/3/4。 */
  level: GenuiHeadingLevel;
}

export interface GenuiTextNode extends GenuiNodeBase {
  type: "Text";
  text: string;
  tone?: GenuiTextTone;
}

export interface GenuiDividerNode extends GenuiNodeBase {
  type: "Divider";
}

export interface GenuiChoiceOption {
  value: string;
  label: string;
}

export interface GenuiChoiceGroupNode extends GenuiNodeBase {
  type: "ChoiceGroup";
  id: string;
  label?: string;
  multiple: boolean;
  options: GenuiChoiceOption[];
  defaultValue?: string[];
}

export interface GenuiDatePickerNode extends GenuiNodeBase {
  type: "DatePicker";
  id: string;
  label?: string;
  defaultValue?: string;
  min?: string;
  max?: string;
}

export interface GenuiButtonNode extends GenuiNodeBase {
  type: "Button";
  label: string;
  action: GenuiAction;
  sources: string[];
  variant?: GenuiButtonVariant;
}

export type GenuiContainerNode =
  | GenuiStackNode
  | GenuiRowNode
  | GenuiGridNode;
export type GenuiControlNode = GenuiChoiceGroupNode | GenuiDatePickerNode;
export type GenuiLeafNode =
  | GenuiHeadingNode
  | GenuiTextNode
  | GenuiDividerNode
  | GenuiControlNode
  | GenuiButtonNode;
export type GenuiNode = GenuiContainerNode | GenuiLeafNode;

/** 一条已通过校验的卡片块；块序号只在「合法块」之间递增。 */
export interface GenuiBlock {
  specVersion: typeof GENUI_SPEC_VERSION;
  root: GenuiStackNode;
  sourceLine: string;
}

export interface ValidatedGenuiBlock extends GenuiBlock {
  /** 该块内所有控件 id → 控件节点，供 Button.sources 与取值校验使用。 */
  controls: ReadonlyMap<string, GenuiControlNode>;
}

/** 一张卡片内所有控件当前选中的值；控件未选择时不存在键。 */
export type GenuiSelectionMap = Readonly<Record<string, readonly string[]>>;

/** 解析结果：正文段落、卡片、降级提示、流式未完成占位。 */
export type GenuiAnswerPart =
  | { kind: "text"; key: string; text: string }
  | {
      kind: "block";
      key: string;
      blockIndex: number;
      block: ValidatedGenuiBlock;
    }
  | { kind: "fallback"; key: string; blockIndex: number; error: string }
  | { kind: "pending"; key: string };

export type GenuiValidationError =
  | "invalid_json"
  | "invalid_spec_version"
  | "unsupported_spec_version"
  | "unknown_prop"
  | "unknown_type"
  | "root_not_stack"
  | "invalid_value"
  | "line_too_long"
  | "text_too_long"
  | "label_too_long"
  | "id_invalid"
  | "duplicate_id"
  | "max_nodes_exceeded"
  | "max_children_exceeded"
  | "depth_exceeded"
  | "max_options_exceeded"
  | "invalid_option"
  | "invalid_default"
  | "unknown_source"
  | "unknown_action"
  | "invalid_date";

export type GenuiValidationResult =
  | { ok: true; block: ValidatedGenuiBlock }
  | { ok: false; error: GenuiValidationError };

/** 判定一个控件是否有值（空数组 = 未选择）。 */
export function isControlSelected(values: readonly string[] | undefined): boolean {
  return Boolean(values && values.length > 0);
}
