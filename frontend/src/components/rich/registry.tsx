"use client";

// GENUI-R3 rich content protocol v2 — rendering registry.
//
// Validated v2 trees only: every node here has already passed validate.ts, so the
// registry assumes contract-valid shapes and only tolerates optional fields.
// Layout containers and interactive nodes live here (Lead-owned); content leaves
// come from `components/index.ts` (`LEAF_COMPONENTS`, owned by the UI agent).
//
// Interaction state reuses the v1 card store (`genui/cardState.ts`): selections
// are keyed by message id + block index, survive streaming deltas and are cleared
// once the composer submission succeeds. `ui_selection` references keep the v1
// shape, with block_index = 0-based ordinal of the v2 block in the answer.

import { useCallback, useEffect, useMemo, useRef, type CSSProperties, type ReactNode } from "react";
import { ChevronLeft, ChevronRight, Plus } from "lucide-react";

import { queueComposerReference } from "@/components/chat/composerReferenceQueue";
import { newReferenceId, type ComposerReference } from "@/components/chat/references";
import {
  genuiBlockKey,
  setGenuiControlValues,
  useGenuiSelections,
} from "@/components/genui/cardState";
import { useMobileLayout } from "@/hooks/useMobileLayout";

import { LEAF_COMPONENTS } from "./components";
import {
  buildRichLayout,
  type RichLayout,
  type RichLayoutControl,
  type RichLayoutNode,
} from "./layout";
import { useGenuiPreferences } from "./preferences";
import type {
  ButtonNode,
  ChoiceGroupNode,
  DatePickerNode,
  RichErrorCode,
  RichRootDocument,
  SplitRatio,
} from "./types";
import { isValidRichDate } from "./validate";

const EMPTY_SELECTIONS: Readonly<Record<string, readonly string[]>> = {};

// ---------------------------------------------------------------------------
// Fallback
// ---------------------------------------------------------------------------

export interface RichFallbackProps {
  error: RichErrorCode;
  reason?: string;
  blockIndex?: number;
}

/** 块级降级：一行可读提示，绝不渲染原始 JSON/HTML。 */
export function RichFallback({ error, reason, blockIndex }: RichFallbackProps) {
  return (
    <div
      className="rich-fallback"
      role="note"
      data-testid="rich-fallback"
      data-rich-error={error}
      {...(blockIndex === undefined ? {} : { "data-block-index": blockIndex })}
      title={reason}
    >
      （这张富内容卡片无法显示）
    </div>
  );
}

// ---------------------------------------------------------------------------
// Layout containers
// ---------------------------------------------------------------------------

function gapStyle(gap: number | undefined): CSSProperties {
  return gap === undefined
    ? {}
    : ({ "--rich-layout-gap": `${gap}px` } as CSSProperties);
}

function splitColumns(ratio: SplitRatio): string {
  switch (ratio) {
    case "40:60":
      return "2fr 3fr";
    case "60:40":
      return "3fr 2fr";
    default:
      return "1fr 1fr";
  }
}

interface CarouselProps {
  node: Extract<RichLayoutNode, { kind: "container" }>;
  renderChild: (child: RichLayoutNode, index: number) => ReactNode;
}

function RichCarousel({ node, renderChild }: CarouselProps) {
  const scrollerRef = useRef<HTMLDivElement | null>(null);
  const preferences = useGenuiPreferences();
  const animationsEnabled = preferences.animations;

  const scrollByPage = useCallback((direction: 1 | -1) => {
    const scroller = scrollerRef.current;
    if (!scroller) return;
    const reducedMotion =
      !animationsEnabled ||
      (typeof window !== "undefined" &&
        typeof window.matchMedia === "function" &&
        window.matchMedia("(prefers-reduced-motion: reduce)").matches);
    scroller.scrollBy({
      left: direction * Math.max(scroller.clientWidth * 0.85, 220),
      behavior: reducedMotion ? "auto" : "smooth",
    });
  }, [animationsEnabled]);

  const onKeyDown = useCallback(
    (event: React.KeyboardEvent<HTMLDivElement>) => {
      if (event.key === "ArrowRight" || event.key === "ArrowLeft") {
        event.preventDefault();
        scrollByPage(event.key === "ArrowRight" ? 1 : -1);
      }
    },
    [scrollByPage],
  );

  return (
    <div
      className="rich-carousel"
      data-testid="rich-carousel"
      data-rich-type="Carousel"
      style={gapStyle(node.gap)}
    >
      {node.label && <div className="rich-carousel__label">{node.label}</div>}
      <div className="rich-carousel__viewport">
        <div
          ref={scrollerRef}
          className="rich-carousel__scroller"
          role="group"
          aria-label={node.label ? `${node.label}（横向滚动）` : "横向滚动内容"}
          tabIndex={0}
          onKeyDown={onKeyDown}
        >
          {node.children.map((child, index) => (
            <div className="rich-carousel__slide" key={`${child.kind}-${index}`}>
              {renderChild(child, index)}
            </div>
          ))}
        </div>
        <button
          type="button"
          className="rich-carousel__button rich-carousel__button--prev"
          aria-label="上一项"
          onClick={() => scrollByPage(-1)}
        >
          <ChevronLeft size={16} strokeWidth={2.2} aria-hidden="true" />
        </button>
        <button
          type="button"
          className="rich-carousel__button rich-carousel__button--next"
          aria-label="下一项"
          onClick={() => scrollByPage(1)}
        >
          <ChevronRight size={16} strokeWidth={2.2} aria-hidden="true" />
        </button>
      </div>
    </div>
  );
}

function renderLayoutNode(node: RichLayoutNode, index: number): ReactNode {
  if (node.kind === "leaf") {
    const Component = LEAF_COMPONENTS[node.node.type as keyof typeof LEAF_COMPONENTS];
    if (!Component) return null;
    return <Component node={node.node} key={`${node.node.type}-${index}`} />;
  }
  if (node.kind === "split") {
    return (
      <div
        className={
          node.stacked
            ? "rich-split rich-split--stacked"
            : `rich-split rich-split--${node.ratio.replace(":", "-")}`
        }
        data-testid="rich-split"
        data-rich-type="SplitView"
        key={`split-${index}`}
        style={{
          ...gapStyle(node.gap),
          ...(node.stacked ? {} : { gridTemplateColumns: splitColumns(node.ratio) }),
        }}
      >
        <div className="rich-split__pane">{renderLayoutNode(node.children[0], 0)}</div>
        <div className="rich-split__pane">{renderLayoutNode(node.children[1], 1)}</div>
      </div>
    );
  }
  switch (node.type) {
    case "Stack":
      return (
        <div
          className="rich-stack"
          data-rich-type="Stack"
          key={`stack-${index}`}
          style={gapStyle(node.gap)}
        >
          {node.children.map(renderLayoutNode)}
        </div>
      );
    case "Row":
      return (
        <div
          className="rich-row"
          data-rich-type="Row"
          key={`row-${index}`}
          style={gapStyle(node.gap)}
        >
          {node.children.map(renderLayoutNode)}
        </div>
      );
    case "Grid":
      return (
        <div
          className={`rich-grid rich-grid--cols-${node.columns ?? 2}`}
          data-testid="rich-grid"
          data-rich-type="Grid"
          data-columns={node.columns ?? 2}
          key={`grid-${index}`}
          style={gapStyle(node.gap)}
        >
          {node.children.map(renderLayoutNode)}
        </div>
      );
    case "Carousel":
      return <RichCarousel key={`carousel-${index}`} node={node} renderChild={renderLayoutNode} />;
    default:
      return null;
  }
}

// ---------------------------------------------------------------------------
// Interactive nodes (reuse the v1 card state + ui_selection shape)
// ---------------------------------------------------------------------------

interface InteractiveZoneProps {
  layout: RichLayout;
  messageId: string;
  blockIndex: number;
  revisionId: string | null;
  interactive: boolean;
  selections: Readonly<Record<string, readonly string[]>>;
  onSetControl: (controlId: string, values: string[]) => void;
}

function controlTitle(control: RichLayoutControl): string {
  return control.label ?? (control.type === "ChoiceGroup" ? "选择" : "日期");
}

function controlValuesLabel(control: RichLayoutControl, values: readonly string[]): string {
  if (control.type === "ChoiceGroup") {
    return values
      .map((value) => control.options.find((option) => option.value === value)?.label ?? value)
      .join("、");
  }
  return values[0] ?? "";
}

function ChoiceGroupField({
  control,
  values,
  disabled,
  onChange,
}: {
  control: ChoiceGroupNode;
  values: readonly string[];
  disabled: boolean;
  onChange: (values: string[]) => void;
}) {
  return (
    <div className="rich-choice-group" data-rich-control="ChoiceGroup">
      {control.label && <div className="rich-choice-group__label">{control.label}</div>}
      <div
        className="rich-choice-group__options"
        role={control.multiple ? "group" : "radiogroup"}
        aria-label={control.label ?? control.id}
      >
        {control.options.map((option) => {
          const selected = values.includes(option.value);
          return (
            <button
              key={option.value}
              type="button"
              className={
                selected
                  ? "rich-choice-option rich-choice-option--selected"
                  : "rich-choice-option"
              }
              data-testid="rich-choice-option"
              data-value={option.value}
              role={control.multiple ? "checkbox" : "radio"}
              aria-checked={selected}
              disabled={disabled}
              onClick={() => {
                if (disabled) return;
                if (control.multiple) {
                  onChange(
                    selected
                      ? values.filter((value) => value !== option.value)
                      : [...values, option.value],
                  );
                  return;
                }
                onChange(selected ? [] : [option.value]);
              }}
            >
              <span className="rich-choice-option__label">{option.label}</span>
              {option.description && (
                <span className="rich-choice-option__description">{option.description}</span>
              )}
            </button>
          );
        })}
      </div>
    </div>
  );
}

function DatePickerField({
  control,
  values,
  disabled,
  onChange,
}: {
  control: DatePickerNode;
  values: readonly string[];
  disabled: boolean;
  onChange: (values: string[]) => void;
}) {
  const value = values[0] ?? "";
  return (
    <label className="rich-date-field" data-rich-control="DatePicker">
      <span className="rich-date-field__label">{control.label ?? "选择日期"}</span>
      <input
        type="date"
        className="rich-date-input"
        data-testid="rich-date-input"
        value={value}
        min={control.min}
        max={control.max}
        disabled={disabled}
        onChange={(event) => {
          const next = event.target.value;
          if (!next) {
            onChange([]);
            return;
          }
          if (!isValidRichDate(next)) return;
          if (control.min && next < control.min) return;
          if (control.max && next > control.max) return;
          onChange([next]);
        }}
      />
    </label>
  );
}

function InteractiveZone(props: InteractiveZoneProps) {
  const { layout, messageId, blockIndex, revisionId, interactive, selections, onSetControl } =
    props;
  const controls = layout.controls;

  const submit = (button: ButtonNode) => {
    if (!interactive || !revisionId) return;
    const references: ComposerReference[] = [];
    for (const controlId of button.sources) {
      const control = findControl(controls, controlId);
      if (!control) continue;
      const values = selections[controlId] ?? [];
      // Empty values are intentional revocation signals consumed by the
      // composer (it removes the stale chip and never sends an empty reference).
      references.push({
        id: newReferenceId(),
        type: "ui_selection",
        target: {
          message_id: messageId,
          revision_id: revisionId,
          block_index: blockIndex,
          control_id: controlId,
          values: [...values],
        },
        title: controlTitle(control),
        subtitle: controlValuesLabel(control, values),
      });
    }
    for (const reference of references) queueComposerReference(reference);
  };

  const renderControl = (control: RichLayoutControl) => {
    const values = selections[control.id] ?? [];
    if (control.type === "ChoiceGroup") {
      return (
        <ChoiceGroupField
          key={control.id}
          control={control}
          values={values}
          disabled={!interactive}
          onChange={(next) => onSetControl(control.id, next)}
        />
      );
    }
    return (
      <DatePickerField
        key={control.id}
        control={control}
        values={values}
        disabled={!interactive}
        onChange={(next) => onSetControl(control.id, next)}
      />
    );
  };

  if (controls.length === 0 && layout.buttons.length === 0) return null;

  return (
    <div
      className="rich-interactive"
      data-rich-type="Interactive"
      data-testid="rich-interactive"
    >
      {controls.map(renderControl)}
      {layout.buttons.map((button, index) => {
        const disabled = !interactive || !revisionId;
        return (
          <button
            key={`${button.label}-${index}`}
            type="button"
            className={
              button.variant === "primary"
                ? "rich-add-to-composer rich-add-to-composer--primary"
                : "rich-add-to-composer"
            }
            data-testid="rich-add-to-composer"
            disabled={disabled}
            onClick={() => submit(button)}
          >
            <Plus size={15} strokeWidth={2.5} aria-hidden="true" />
            {button.label}
          </button>
        );
      })}
    </div>
  );
}

function findControl(
  controls: readonly RichLayoutControl[],
  controlId: string,
): RichLayoutControl | undefined {
  return controls.find((control) => control.id === controlId);
}

// ---------------------------------------------------------------------------
// Block
// ---------------------------------------------------------------------------

export interface RichBlockProps {
  /** Transcript entry id (or live draft message id) that owns this block. */
  messageId: string;
  /** Committed entry revision id; null until the answer is settled. */
  revisionId: string | null;
  /** 0-based ordinal among the v2 blocks of the answer. */
  blockIndex: number;
  root: RichRootDocument;
  /** False for failed/cancelled/terminal runs: controls stay visible but read-only. */
  interactive: boolean;
}

/**
 * One validated v2 rich block inside an assistant answer.
 *
 * Layout is computed per (root, viewport, preferences); selections live in the v1
 * card store keyed by message id + block index so streaming deltas and memoized
 * message rows never lose them.
 */
export function RichBlock({
  messageId,
  revisionId,
  blockIndex,
  root,
  interactive,
}: RichBlockProps) {
  const preferences = useGenuiPreferences();
  const mobile = useMobileLayout();
  const layout = useMemo(
    () => buildRichLayout(root.root, { mobile, preferences }),
    [root, mobile, preferences],
  );
  const blockKey = genuiBlockKey(messageId, blockIndex);
  const selections = useGenuiSelections(blockKey) ?? EMPTY_SELECTIONS;
  const seededRef = useRef(false);

  // Seed protocol defaults once per mounted block; never re-seed after the user
  // clears a control, so a stale default cannot resurrect itself.
  useEffect(() => {
    if (seededRef.current || !interactive) return;
    seededRef.current = true;
    for (const control of layout.controls) {
      if (selections[control.id] !== undefined) continue;
      if (!control.defaultValue) continue;
      const defaults = Array.isArray(control.defaultValue)
        ? control.defaultValue
        : [control.defaultValue];
      setGenuiControlValues(blockKey, control.id, defaults);
    }
  }, [blockKey, interactive, layout.controls, selections]);

  const onSetControl = useCallback(
    (controlId: string, values: string[]) => {
      if (!interactive) return;
      setGenuiControlValues(blockKey, controlId, values);
    },
    [blockKey, interactive],
  );

  return (
    <div
      className="rich-block-card"
      data-testid="rich-block"
      data-block-index={blockIndex}
      data-spec-version={root.specVersion}
    >
      {layout.nodes.map(renderLayoutNode)}
      <InteractiveZone
        layout={layout}
        messageId={messageId}
        blockIndex={blockIndex}
        revisionId={revisionId}
        interactive={interactive}
        selections={selections}
        onSetControl={onSetControl}
      />
    </div>
  );
}

export default RichBlock;
