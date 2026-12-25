"use client";

import type { ReactNode } from "react";

import { genuiControlValuesLabel } from "./cardState";
import type {
  GenuiButtonNode,
  GenuiChoiceGroupNode,
  GenuiDatePickerNode,
  GenuiHeadingNode,
  GenuiNode,
  GenuiSelectionMap,
  GenuiTextNode,
  ValidatedGenuiBlock,
} from "./schema";

export interface GenuiRenderContext {
  /** Stable block identity used for selection state and control ids. */
  blockKey: string;
  /** Interactive cards accept control changes; history/terminal cards are read-only. */
  interactive: boolean;
  /** Disable test ids for duplicated previews (zoom dialog) to avoid strict-mode clashes. */
  testIds: boolean;
  selections: GenuiSelectionMap;
  onSetControl: (controlId: string, values: readonly string[]) => void;
  /** Optional sink for the card action; omitted means the action is inert. */
  onAddToComposer?: (controlIds: readonly string[]) => void;
}

function testIdAttr(ctx: GenuiRenderContext, id: string): string | undefined {
  return ctx.testIds ? id : undefined;
}

function gapStyle(gap: number | undefined): React.CSSProperties {
  return gap === undefined ? {} : { gap };
}

function HeadingNodeView({ node }: { node: GenuiHeadingNode }) {
  const className =
    node.level === 2
      ? "text-[15px] font-semibold leading-6 text-[var(--ant-color-text)]"
      : node.level === 3
        ? "text-sm font-semibold leading-5 text-[var(--ant-color-text)]"
        : "text-xs font-semibold uppercase tracking-wide leading-4 text-[var(--ant-color-text-tertiary)]";
  return <p className={`${className} break-words`}>{node.text}</p>;
}

function TextNodeView({ node }: { node: GenuiTextNode }) {
  const tone =
    node.tone === "secondary"
      ? "text-[var(--ant-color-text-secondary)]"
      : "text-[var(--ant-color-text)]";
  return <p className={`text-sm leading-6 break-words ${tone}`}>{node.text}</p>;
}

function ChoiceGroupNodeView({
  node,
  ctx,
}: {
  node: GenuiChoiceGroupNode;
  ctx: GenuiRenderContext;
}) {
  const values = ctx.selections[node.id] ?? [];
  return (
    <div
      role="group"
      aria-label={node.label ?? "options"}
      className="flex min-w-0 flex-col gap-1.5"
    >
      {node.label ? (
        <p className="text-xs font-medium leading-4 text-[var(--ant-color-text-secondary)]">
          {node.label}
        </p>
      ) : null}
      <div className="flex flex-wrap gap-2">
        {node.options.map((option) => {
          const selected = values.includes(option.value);
          return (
            <button
              key={option.value}
              type="button"
              disabled={!ctx.interactive}
              aria-pressed={selected}
              data-testid={testIdAttr(ctx, "genui-choice-option")}
              data-control-id={node.id}
              data-value={option.value}
              data-selected={selected ? "true" : "false"}
              className={`min-w-0 max-w-full rounded-full border px-3 py-1 text-left text-[13px] leading-5 transition-colors ${
                selected
                  ? "border-[var(--ant-color-primary)] bg-[var(--ant-color-primary-bg)] text-[var(--ant-color-primary-text)] font-medium"
                  : "border-[var(--ant-color-border)] bg-[var(--ant-color-bg-container)] text-[var(--ant-color-text)] hover:border-[var(--ant-color-primary)]"
              } ${ctx.interactive ? "" : "cursor-not-allowed opacity-70"}`}
              onClick={() => {
                if (!ctx.interactive) return;
                if (node.multiple) {
                  const next = selected
                    ? values.filter((value) => value !== option.value)
                    : [...values, option.value];
                  ctx.onSetControl(node.id, next);
                } else {
                  ctx.onSetControl(node.id, [option.value]);
                }
              }}
            >
              <span className="break-words">{option.label}</span>
            </button>
          );
        })}
      </div>
    </div>
  );
}

function DatePickerNodeView({
  node,
  ctx,
}: {
  node: GenuiDatePickerNode;
  ctx: GenuiRenderContext;
}) {
  const value = ctx.selections[node.id]?.[0] ?? "";
  return (
    <label className="flex min-w-0 flex-col gap-1.5 text-xs font-medium leading-4 text-[var(--ant-color-text-secondary)]">
      {node.label ? <span>{node.label}</span> : <span className="sr-only">date</span>}
      <input
        type="date"
        value={value}
        min={node.min ?? undefined}
        max={node.max ?? undefined}
        disabled={!ctx.interactive}
        data-testid={testIdAttr(ctx, "genui-date-input")}
        data-control-id={node.id}
        className="h-8 w-full min-w-0 rounded-md border border-[var(--ant-color-border)] bg-[var(--ant-color-bg-container)] px-2 text-[13px] text-[var(--ant-color-text)] disabled:cursor-not-allowed disabled:opacity-70"
        onChange={(event) => {
          if (!ctx.interactive) return;
          const next = event.target.value;
          ctx.onSetControl(node.id, next ? [next] : []);
        }}
      />
    </label>
  );
}

function ButtonNodeView({
  node,
  ctx,
}: {
  node: GenuiButtonNode;
  ctx: GenuiRenderContext;
}) {
  // An empty selection still submits an explicit empty ui_selection so the
  // composer can revoke a chip that was added earlier for the same control.
  const disabled = !ctx.interactive || !ctx.onAddToComposer;
  return (
    <button
      type="button"
      disabled={disabled}
      data-testid={testIdAttr(ctx, "genui-add-to-draft")}
      data-sources={node.sources.join(",")}
      title={disabled ? "当前卡片不可提交" : node.label}
      className={`inline-flex h-9 w-fit items-center justify-center rounded-full border px-4 text-[13px] font-medium transition-colors ${
        node.variant === "primary"
          ? "border-[var(--ant-color-primary)] bg-[var(--ant-color-primary)] text-[var(--ds-accent-foreground)] disabled:border-[var(--ant-color-border)] disabled:bg-[var(--ant-color-fill-secondary)] disabled:text-[var(--ant-color-text-quaternary)]"
          : "border-[var(--ant-color-border)] bg-[var(--ant-color-bg-container)] text-[var(--ant-color-text)] disabled:opacity-60"
      } ${disabled ? "cursor-not-allowed" : "hover:opacity-90"}`}
      onClick={() => {
        if (disabled) return;
        ctx.onAddToComposer?.(node.sources);
      }}
    >
      {node.label}
    </button>
  );
}

function StackNodeView({
  node,
  ctx,
  keyPrefix,
}: {
  node: Extract<GenuiNode, { type: "Stack" }>;
  ctx: GenuiRenderContext;
  keyPrefix: string;
}) {
  return (
    <div className="flex min-w-0 flex-col" style={gapStyle(node.gap)}>
      {node.children.map((child, index) =>
        renderGenuiNode(child, ctx, `${keyPrefix}-${index}`),
      )}
    </div>
  );
}

function RowNodeView({
  node,
  ctx,
  keyPrefix,
}: {
  node: Extract<GenuiNode, { type: "Row" }>;
  ctx: GenuiRenderContext;
  keyPrefix: string;
}) {
  return (
    <div className="flex min-w-0 flex-wrap items-start" style={gapStyle(node.gap)}>
      {node.children.map((child, index) =>
        renderGenuiNode(child, ctx, `${keyPrefix}-${index}`),
      )}
    </div>
  );
}

function GridNodeView({
  node,
  ctx,
  keyPrefix,
}: {
  node: Extract<GenuiNode, { type: "Grid" }>;
  ctx: GenuiRenderContext;
  keyPrefix: string;
}) {
  return (
    <div
      className="grid min-w-0"
      style={{
        ...gapStyle(node.gap),
        gridTemplateColumns: `repeat(${node.columns}, minmax(0, 1fr))`,
      }}
    >
      {node.children.map((child, index) =>
        renderGenuiNode(child, ctx, `${keyPrefix}-${index}`),
      )}
    </div>
  );
}

/**
 * Renders one validated UI node. Layout nodes recurse; leaf nodes render
 * interactive controls or plain text. All text is React text (escaped), never
 * raw HTML, and the card content never passes through the Markdown renderer.
 */
export function renderGenuiNode(
  node: GenuiNode,
  ctx: GenuiRenderContext,
  keyPrefix: string,
): ReactNode {
  switch (node.type) {
    case "Stack":
      return <StackNodeView key={keyPrefix} node={node} ctx={ctx} keyPrefix={keyPrefix} />;
    case "Row":
      return <RowNodeView key={keyPrefix} node={node} ctx={ctx} keyPrefix={keyPrefix} />;
    case "Grid":
      return <GridNodeView key={keyPrefix} node={node} ctx={ctx} keyPrefix={keyPrefix} />;
    case "Heading":
      return <HeadingNodeView key={keyPrefix} node={node} />;
    case "Text":
      return <TextNodeView key={keyPrefix} node={node} />;
    case "Divider":
      return (
        <hr
          key={keyPrefix}
          className="my-0 w-full border-0 border-t border-[var(--ant-color-border-secondary)]"
        />
      );
    case "ChoiceGroup":
      return <ChoiceGroupNodeView key={keyPrefix} node={node} ctx={ctx} />;
    case "DatePicker":
      return <DatePickerNodeView key={keyPrefix} node={node} ctx={ctx} />;
    case "Button":
      return <ButtonNodeView key={keyPrefix} node={node} ctx={ctx} />;
    default:
      return null;
  }
}

/** Human-labelled summary of a control's current values (used by composer chips). */
export function describeSelection(
  block: ValidatedGenuiBlock,
  controlId: string,
  values: readonly string[],
): string {
  const control = block.controls.get(controlId);
  return control ? genuiControlValuesLabel(control, values) : values.join("、");
}

/** True when a control currently has a non-empty selection. */
export function controlHasValues(
  selections: GenuiSelectionMap,
  controlId: string,
): boolean {
  return (selections[controlId] ?? []).length > 0;
}
