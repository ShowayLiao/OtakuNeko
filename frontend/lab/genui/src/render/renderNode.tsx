/**
 * Renders a validated declarative tree with the reused React/antd primitives.
 *
 * The renderer only receives normalised nodes from `validateBlockSpec`, so it
 * can never see raw HTML, className/style, or any event handler from the model.
 * Every interaction is funnelled through two callbacks: value changes (declared
 * control ids only) and preset actions.
 */

import { Button as AntButton, DatePicker } from "antd";
import dayjs from "dayjs";
import type { CSSProperties, ReactNode } from "react";
import type { ActionName, DividerNode, LabNode } from "../spec/schema";

export interface RenderContext {
  messageId: string;
  blockId: string;
  interactive: boolean;
  values: Readonly<Record<string, readonly string[]>>;
  onValueChange: (controlId: string, values: string[]) => void;
  onAction: (action: ActionName, sources: readonly string[]) => void;
}

const gapStyle = (gap: number | undefined): CSSProperties | undefined =>
  gap === undefined ? undefined : { gap };

const renderChildren = (node: { children: LabNode[] }, context: RenderContext): ReactNode[] =>
  node.children.map((child, index) => renderLabNode(child, context, `${index}`));

export function renderLabNode(
  node: LabNode,
  context: RenderContext,
  key = "node",
): ReactNode {
  const interactive = context.interactive;
  switch (node.type) {
    case "Stack":
      return (
        <div key={key} className="lab-block-stack" style={gapStyle(node.gap)}>
          {renderChildren(node, context)}
        </div>
      );
    case "Row":
      return (
        <div key={key} className="lab-block-row" style={gapStyle(node.gap)}>
          {renderChildren(node, context)}
        </div>
      );
    case "Grid":
      return (
        <div
          key={key}
          className="lab-block-grid"
          data-columns={node.columns}
          style={{ ...(gapStyle(node.gap) ?? {}), "--lab-grid-cols": node.columns } as CSSProperties}
        >
          {renderChildren(node, context)}
        </div>
      );
    case "Heading":
      return (
        <h3
          key={key}
          className="lab-heading"
          data-level={node.level ?? 3}
          role="heading"
          aria-level={node.level ?? 3}
        >
          {node.text}
        </h3>
      );
    case "Text":
      return (
        <p key={key} className={`lab-text${node.tone === "secondary" ? " lab-text--secondary" : ""}`}>
          {node.text}
        </p>
      );
    case "Divider":
      return <hr key={key} className="lab-divider" />;
    case "ChoiceGroup": {
      const selected = context.values[node.id] ?? [];
      const multiple = node.multiple;
      const toggle = (value: string) => {
        if (!interactive) return;
        if (!multiple) {
          context.onValueChange(node.id, selected.includes(value) ? [] : [value]);
          return;
        }
        const next = selected.includes(value)
          ? selected.filter((item) => item !== value)
          : [...selected, value];
        context.onValueChange(node.id, next);
      };
      return (
        <div key={key} className="lab-choice-group" data-control={node.id}>
          <div className="lab-choice-group__legend" id={`legend-${context.blockId}-${node.id}`}>
            {node.label ?? "选项"}
            <span className="lab-choice-group__hint">{multiple ? "可多选" : "单选"}</span>
          </div>
          <div
            className="lab-choice-group__options"
            role="group"
            aria-label={node.label ?? "选项"}
            aria-labelledby={node.label ? undefined : `legend-${context.blockId}-${node.id}`}
          >
            {node.options.map((option) => {
              const checked = selected.includes(option.value);
              return (
                <button
                  key={option.value}
                  type="button"
                  className="lab-choice-option"
                  role={multiple ? "checkbox" : "radio"}
                  aria-checked={checked}
                  disabled={!interactive}
                  onClick={() => toggle(option.value)}
                >
                  <span className="lab-choice-option__mark" aria-hidden="true">
                    {checked ? "✓" : ""}
                  </span>
                  <span className="lab-choice-option__body">
                    <span className="lab-choice-option__label">{option.label}</span>
                    {option.description ? (
                      <span className="lab-choice-option__description">{option.description}</span>
                    ) : null}
                  </span>
                </button>
              );
            })}
          </div>
        </div>
      );
    }
    case "DatePicker": {
      const selected = (context.values[node.id] ?? [])[0] ?? node.defaultValue ?? "";
      const label = node.label ?? "日期";
      return (
        <div key={key} className="lab-field" data-testid={`date-field-${node.id}`}>
          <span className="lab-field__label">{label}</span>
          <span className="lab-field__control">
            <DatePicker
              value={selected ? dayjs(selected) : null}
              disabled={!interactive}
              allowClear={false}
              format="YYYY-MM-DD"
              minDate={node.min ? dayjs(node.min) : undefined}
              maxDate={node.max ? dayjs(node.max) : undefined}
              onChange={(date) =>
                context.onValueChange(node.id, date ? [date.format("YYYY-MM-DD")] : [])
              }
            />
          </span>
          <span className="lab-field__value">{selected || "未选择"}</span>
        </div>
      );
    }
    case "Button":
      return (
        <div key={key} className="lab-actions-row">
          <AntButton
            type={node.variant === "default" ? "default" : "primary"}
            disabled={!interactive}
            onClick={() => context.onAction(node.action, node.sources)}
          >
            {node.label}
          </AntButton>
        </div>
      );
    default:
      return null;
  }
}

export type { DividerNode };
