/**
 * L2 declarative-UI lab · protocol types and hard limits.
 *
 * The model (here: a local scripted event queue) may only emit data that fits
 * this vocabulary. Everything is plain JSON: no functions, no JSX, no raw HTML,
 * no className/style, no event handlers. `validateBlockSpec` normalises the
 * payload into the typed tree below; the renderer only ever sees that typed
 * tree, so rendering cannot execute arbitrary HTML or JS.
 */

export const SPEC_VERSION = 1;

/** Whitelisted primitives. Anything else is rejected as an unknown component. */
export const PRIMITIVE_TYPES = [
  "Stack",
  "Row",
  "Grid",
  "Heading",
  "Text",
  "Divider",
  "ChoiceGroup",
  "DatePicker",
  "Button",
] as const;

export type PrimitiveType = (typeof PRIMITIVE_TYPES)[number];

/** Whitelisted preset actions. The model cannot invent new ones. */
export const ALLOWED_ACTIONS = ["addSelectionToComposer"] as const;

export type ActionName = (typeof ALLOWED_ACTIONS)[number];

export type GapToken = 0 | 4 | 8 | 12 | 16;

export type Theme = "light" | "dark";

export type ViewportMode = "desktop" | "narrow";

/** Hard structural limits — rejected specs degrade the whole block, not the page. */
export const LIMITS = {
  /** 1 = root node. */
  maxDepth: 6,
  maxNodes: 60,
  maxTextLength: 600,
  maxHeadingLength: 160,
  maxLabelLength: 120,
  maxOptionLabelLength: 80,
  maxDescriptionLength: 160,
  maxOptions: 20,
  maxChildren: 12,
  maxSources: 6,
  maxIdLength: 64,
  maxDefaults: 20,
} as const;

export const ID_PATTERN = /^[A-Za-z][A-Za-z0-9_-]{0,63}$/;
export const VALUE_PATTERN = /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$/;
export const DATE_PATTERN = /^\d{4}-\d{2}-\d{2}$/;

/** Format + real calendar date (rejects 2026-02-31 etc.). */
export const isIsoDate = (value: string): boolean => {
  if (!DATE_PATTERN.test(value)) return false;
  const [year, month, day] = value.split("-").map(Number);
  const date = new Date(Date.UTC(year, month - 1, day));
  return (
    date.getUTCFullYear() === year &&
    date.getUTCMonth() === month - 1 &&
    date.getUTCDate() === day
  );
};

/** A date is selectable only when it is a real date inside the declared range. */
export const isDateInDeclaredRange = (
  value: string,
  min?: string,
  max?: string,
): boolean => isIsoDate(value) && (!min || value >= min) && (!max || value <= max);

/** Props that can never come from the model, whatever the primitive. */
export const BANNED_PROP_NAMES = new Set([
  "dangerouslySetInnerHTML",
  "innerHTML",
  "outerHTML",
  "srcdoc",
  "srcDoc",
  "style",
  "className",
  "class",
  "ref",
  "key",
  "eval",
  "function",
  "script",
  "childrenInjection",
]);

export interface ChoiceOption {
  value: string;
  label: string;
  description?: string;
}

interface NodeBase {
  type: PrimitiveType;
}

export interface StackNode extends NodeBase {
  type: "Stack";
  gap?: GapToken;
  children: LabNode[];
}

export interface RowNode extends NodeBase {
  type: "Row";
  gap?: GapToken;
  children: LabNode[];
}

export interface GridNode extends NodeBase {
  type: "Grid";
  columns: 1 | 2 | 3 | 4;
  gap?: GapToken;
  children: LabNode[];
}

export interface HeadingNode extends NodeBase {
  type: "Heading";
  text: string;
  level?: 2 | 3 | 4;
}

export interface TextNode extends NodeBase {
  type: "Text";
  text: string;
  tone?: "default" | "secondary";
}

export interface DividerNode extends NodeBase {
  type: "Divider";
}

export interface ChoiceGroupNode extends NodeBase {
  type: "ChoiceGroup";
  id: string;
  label?: string;
  multiple: boolean;
  options: ChoiceOption[];
  defaultValue?: string[];
}

export interface DatePickerNode extends NodeBase {
  type: "DatePicker";
  id: string;
  label?: string;
  defaultValue?: string;
  min?: string;
  max?: string;
}

export interface ButtonNode extends NodeBase {
  type: "Button";
  label: string;
  action: ActionName;
  sources: string[];
  variant?: "primary" | "default";
}

export type LabNode =
  | StackNode
  | RowNode
  | GridNode
  | HeadingNode
  | TextNode
  | DividerNode
  | ChoiceGroupNode
  | DatePickerNode
  | ButtonNode;

export type ContainerNode = StackNode | RowNode | GridNode;

export interface ControlDeclaration {
  /** Control id, unique within one chat message. */
  id: string;
  kind: "choice" | "date";
  label: string;
  multiple?: boolean;
  options?: ChoiceOption[];
  defaultValue?: string | string[];
  /** Date-only bounds: restored values outside them must be rejected. */
  min?: string;
  max?: string;
}

export interface BlockSpecPayload {
  specVersion: number;
  root: unknown;
}

export interface SpecError {
  /** JSON-ish path so the error placeholder can point at the offending node. */
  path: string;
  message: string;
}

export type ValidationResult =
  | { ok: true; root: LabNode; controls: ControlDeclaration[] }
  | { ok: false; errors: SpecError[] };

export const isContainerNode = (node: LabNode): node is ContainerNode =>
  node.type === "Stack" || node.type === "Row" || node.type === "Grid";

export const isChoiceControl = (
  control: ControlDeclaration,
): control is ControlDeclaration & { kind: "choice"; options: ChoiceOption[]; multiple: boolean } =>
  control.kind === "choice";

export const isDateControl = (control: ControlDeclaration) => control.kind === "date";

/** Depth-first walk over the normalised tree. */
export function walkNodes(root: LabNode, visit: (node: LabNode, depth: number) => void): void {
  const walk = (node: LabNode, depth: number) => {
    visit(node, depth);
    if (isContainerNode(node)) {
      for (const child of node.children) walk(child, depth + 1);
    }
  };
  walk(root, 1);
}

/** All controls declared anywhere in one block. */
export function collectControls(root: LabNode): ControlDeclaration[] {
  const controls: ControlDeclaration[] = [];
  walkNodes(root, (node) => {
    if (node.type === "ChoiceGroup") {
      controls.push({
        id: node.id,
        kind: "choice",
        label: node.label?.trim() || "选项",
        multiple: node.multiple,
        options: node.options,
        defaultValue: node.defaultValue,
      });
    } else if (node.type === "DatePicker") {
      controls.push({
        id: node.id,
        kind: "date",
        label: node.label?.trim() || "日期",
        defaultValue: node.defaultValue,
        ...(node.min ? { min: node.min } : {}),
        ...(node.max ? { max: node.max } : {}),
      });
    }
  });
  return controls;
}

export interface ResolvedDraftItem {
  controlId: string;
  value: string;
  label: string;
  /** How the chip is rendered / sorted in the composer. */
  kind: "choice" | "date";
}

export interface ActionResolution {
  items: ResolvedDraftItem[];
  error?: string;
}

/**
 * Turns the current selection of the declared `sources` into composer draft
 * items. Only values that are actually declared by the control are accepted;
 * stale persisted values are skipped instead of leaking into the draft.
 */
export function resolveActionItems(
  node: ButtonNode,
  controlIndex: ReadonlyMap<string, ControlDeclaration>,
  values: Readonly<Record<string, readonly string[]>>,
): ActionResolution {
  const items: ResolvedDraftItem[] = [];
  const unknown: string[] = [];

  for (const sourceId of node.sources) {
    const control = controlIndex.get(sourceId);
    if (!control) {
      unknown.push(sourceId);
      continue;
    }
    const selected = values[control.id] ?? [];
    if (control.kind === "date") {
      const date = selected.find((value) => DATE_PATTERN.test(value));
      if (date) {
        items.push({ controlId: control.id, value: date, label: `${control.label}：${date}`, kind: "date" });
      }
      continue;
    }
    const declared = new Map((control.options ?? []).map((option) => [option.value, option]));
    for (const value of selected) {
      const option = declared.get(value);
      if (option) {
        items.push({
          controlId: control.id,
          value: option.value,
          label: `${control.label}：${option.label}`,
          kind: "choice",
        });
      }
    }
  }

  if (unknown.length > 0) {
    return {
      items,
      error: `动作引用了未声明的控件：${unknown.join("、")}（已忽略）`,
    };
  }
  return { items };
}
