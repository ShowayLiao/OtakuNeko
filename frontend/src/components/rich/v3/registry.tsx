"use client";

// Rich Content Output Protocol v3 — rendering registry.
//
// Renders validated v3 node trees:
// - `Navigate` -> RestrictedNavButton (strictly inert until committed && !streaming && !readOnly)
// - `ScheduleTimeline` -> ScheduleTimelineStrip (strictly read-only, out-of-band serverVerified)
// - Extended analytics (G-I, J, K-N) -> analytics/* zero-dependency components
// - OQ-6 extended v2 nodes (`Chart`, `Stats`, `ComparisonTable`) -> analytics/enhanced leaves
// - Unchanged v2 display leaves -> LEAF_COMPONENTS
// - Interactive nodes (`ChoiceGroup`, `DatePicker`, `Button`) -> v1/v2 card store + ui_selection

import { ChevronLeft, ChevronRight, Plus } from "lucide-react";
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  type CSSProperties,
  type ReactNode,
} from "react";

import { queueComposerReference } from "@/components/chat/composerReferenceQueue";
import { RestrictedNavButton } from "@/components/chat/RestrictedNavButton";
import { newReferenceId, type ComposerReference } from "@/components/chat/references";
import {
  genuiBlockKey,
  setGenuiControlValues,
  useGenuiSelections,
} from "@/components/genui/cardState";
import { useMobileLayout } from "@/hooks/useMobileLayout";
import type {
  ResolvedRestrictedNavTarget,
  RestrictedNavReturnContext,
} from "@/lib/navigation/restrictedTargets";

import {
  AreaChart,
  CalendarHeatmap,
  ComparisonMatrix,
  LineTrendChart,
  MetricCard,
  PeriodicReportCard,
  RadarChart,
  RatingDistributionChart,
  ScatterChart,
  TagCloud,
  WatchProgressBar,
} from "../analytics";
import { LEAF_COMPONENTS } from "../components";
import { ChartBlock } from "../components/ChartBlock";
import { ComparisonTableBlock } from "../components/ComparisonTableBlock";
import { ScheduleTimelineStrip } from "../components/ScheduleTimelineStrip";
import { StatsBlock } from "../components/StatsBlock";
import { useGenuiPreferences } from "../preferences";
import type {
  ButtonNode,
  ChartPoint,
  ChoiceGroupNode,
  DatePickerNode,
  RichLeafNode,
  SplitRatio,
  StatItem,
} from "../types";
import { isValidRichDate } from "../validate";
import {
  buildRichV3Layout,
  type RichV3Layout,
  type RichV3LayoutControl,
  type RichV3LayoutNode,
} from "./layout";
import type {
  RichV3LeafNode,
  RichV3RootDocument,
} from "./types";

const EMPTY_SELECTIONS: Readonly<Record<string, readonly string[]>> = {};

interface V3RenderContext {
  committed: boolean;
  streaming: boolean;
  readOnly: boolean;
  serverVerified: boolean;
  returnContext?: RestrictedNavReturnContext;
  onNavigate?: (
    resolved: ResolvedRestrictedNavTarget,
    returnContext?: RestrictedNavReturnContext,
  ) => void;
  mobile: boolean;
  defaultLayout: "grid" | "carousel" | "list";
}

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

interface CarouselV3Props {
  node: Extract<RichV3LayoutNode, { kind: "container" }>;
  renderChild: (child: RichV3LayoutNode, index: number) => ReactNode;
}

function RichCarouselV3({ node, renderChild }: CarouselV3Props) {
  const scrollerRef = useRef<HTMLDivElement | null>(null);
  const preferences = useGenuiPreferences();
  const animationsEnabled = preferences.animations;

  const scrollByPage = useCallback(
    (direction: 1 | -1) => {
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
    },
    [animationsEnabled],
  );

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

function renderV3Leaf(
  node: RichV3LeafNode,
  index: number,
  ctx: V3RenderContext,
): ReactNode {
  const key = `${node.type}-${index}`;

  switch (node.type) {
    case "Navigate":
      return (
        <RestrictedNavButton
          key={key}
          intent={node}
          committed={ctx.committed}
          streaming={ctx.streaming}
          readOnly={ctx.readOnly}
          returnContext={ctx.returnContext}
          onNavigate={ctx.onNavigate}
        />
      );

    case "ScheduleTimeline":
      return (
        <ScheduleTimelineStrip
          key={key}
          title={node.title}
          days={node.days}
          provenance={node.provenance}
          serverVerified={ctx.serverVerified}
          queriedAt={node.queriedAt}
          showTimetableLink={node.showTimetableLink}
        />
      );

    case "AreaChart":
      return (
        <AreaChart
          key={key}
          series={node.series}
          title={node.title}
          source={node.source}
          dateRange={node.dateRange}
          unit={node.unit}
          expandable={node.expandable}
        />
      );

    case "RadarChart":
      return (
        <RadarChart
          key={key}
          dimensions={node.dimensions}
          series={node.series}
          max={node.max}
          title={node.title}
          source={node.source}
          dateRange={node.dateRange}
          unit={node.unit}
          expandable={node.expandable}
        />
      );

    case "CalendarHeatmap":
      return (
        <CalendarHeatmap
          key={key}
          days={node.days}
          title={node.title}
          source={node.source}
          dateRange={node.dateRange}
          unit={node.unit}
          expandable={node.expandable}
        />
      );

    case "WatchProgressBar":
      return (
        <WatchProgressBar
          key={key}
          label={node.label}
          completed={node.completed}
          total={node.total}
          title={node.title}
          source={node.source}
          dateRange={node.dateRange}
          unit={node.unit}
        />
      );

    case "RatingDistribution":
      return (
        <RatingDistributionChart
          key={key}
          bins={node.bins}
          title={node.title}
          source={node.source}
          dateRange={node.dateRange}
          unit={node.unit}
          expandable={node.expandable}
        />
      );

    case "ScatterChart":
      return (
        <ScatterChart
          key={key}
          series={node.series}
          xLabel={node.xLabel}
          yLabel={node.yLabel}
          xUnit={node.xUnit}
          yUnit={node.yUnit}
          title={node.title}
          source={node.source}
          dateRange={node.dateRange}
          expandable={node.expandable}
        />
      );

    case "TagCloud":
      return (
        <TagCloud
          key={key}
          tags={node.tags}
          title={node.title}
          source={node.source}
          dateRange={node.dateRange}
          unit={node.unit}
        />
      );

    case "PeriodicReport": {
      const childElements =
        node.children && node.children.length > 0
          ? node.children.map((child, childIdx) => {
              const childLayout = buildRichV3Layout(child, {
                mobile: ctx.mobile,
                preferences: { defaultLayout: ctx.defaultLayout },
              });
              return (
                <div key={`report-child-${childIdx}`}>
                  {childLayout.nodes.map((layoutNode, nodeIdx) =>
                    renderV3LayoutNode(layoutNode, nodeIdx, ctx),
                  )}
                </div>
              );
            })
          : undefined;
      return (
        <PeriodicReportCard
          key={key}
          period={node.period}
          title={node.title}
          dateRange={node.dateRange}
          source={node.source}
          summary={node.summary}
          metrics={node.metrics}
          missingRanges={node.missingRanges}
        >
          {childElements}
        </PeriodicReportCard>
      );
    }

    case "Chart": {
      if (node.kind === "line" && node.series.some((pt) => pt.value === null)) {
        return (
          <LineTrendChart
            key={key}
            series={[
              {
                key: "main",
                label: node.title ?? "趋势",
                points: node.series,
              },
            ]}
            title={node.title}
            unit={node.unit}
            source={node.source}
            dateRange={node.dateRange}
            expandable={node.expandable}
          />
        );
      }
      return (
        <ChartBlock
          key={key}
          node={{
            type: "Chart",
            kind: node.kind,
            series: node.series as ChartPoint[],
            ...(node.title === undefined ? {} : { title: node.title }),
            ...(node.unit === undefined ? {} : { unit: node.unit }),
            ...(node.source === undefined ? {} : { source: node.source }),
          }}
          orientation={node.orientation ?? "auto"}
          dateRange={node.dateRange}
          expandable={node.expandable ?? true}
        />
      );
    }

    case "Stats": {
      const useMetricCard =
        Boolean(node.title || node.source || node.dateRange) ||
        node.items.some(
          (item) => item.delta !== undefined || typeof item.value === "number",
        );
      if (useMetricCard) {
        return (
          <MetricCard
            key={key}
            items={node.items}
            title={node.title}
            source={node.source}
            dateRange={node.dateRange}
          />
        );
      }
      return (
        <StatsBlock
          key={key}
          node={{
            type: "Stats",
            items: node.items as StatItem[],
          }}
        />
      );
    }

    case "ComparisonTable": {
      if (node.source || node.dateRange) {
        return (
          <ComparisonMatrix
            key={key}
            columns={node.columns}
            rows={node.rows}
            title={node.title}
            source={node.source}
            dateRange={node.dateRange}
          />
        );
      }
      return <ComparisonTableBlock key={key} node={node} />;
    }

    default: {
      const Component = LEAF_COMPONENTS[node.type as keyof typeof LEAF_COMPONENTS];
      if (!Component) return null;
      return <Component node={node as RichLeafNode} key={key} />;
    }
  }
}

function renderV3LayoutNode(
  node: RichV3LayoutNode,
  index: number,
  ctx: V3RenderContext,
): ReactNode {
  if (node.kind === "leaf") {
    return renderV3Leaf(node.node, index, ctx);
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
        <div className="rich-split__pane">
          {renderV3LayoutNode(node.children[0], 0, ctx)}
        </div>
        <div className="rich-split__pane">
          {renderV3LayoutNode(node.children[1], 1, ctx)}
        </div>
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
          {node.children.map((child, childIdx) =>
            renderV3LayoutNode(child, childIdx, ctx),
          )}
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
          {node.children.map((child, childIdx) =>
            renderV3LayoutNode(child, childIdx, ctx),
          )}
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
          {node.children.map((child, childIdx) =>
            renderV3LayoutNode(child, childIdx, ctx),
          )}
        </div>
      );
    case "Carousel":
      return (
        <RichCarouselV3
          key={`carousel-${index}`}
          node={node}
          renderChild={(child, childIdx) =>
            renderV3LayoutNode(child, childIdx, ctx)
          }
        />
      );
    default:
      return null;
  }
}

// ---------------------------------------------------------------------------
// Interactive zone (reuses v1/v2 card store + ui_selection)
// ---------------------------------------------------------------------------

function controlTitle(control: RichV3LayoutControl): string {
  return control.label ?? (control.type === "ChoiceGroup" ? "选择" : "日期");
}

function controlValuesLabel(
  control: RichV3LayoutControl,
  values: readonly string[],
): string {
  if (control.type === "ChoiceGroup") {
    return values
      .map(
        (value) =>
          control.options.find((option) => option.value === value)?.label ?? value,
      )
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
                <span className="rich-choice-option__description">
                  {option.description}
                </span>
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

function InteractiveZoneV3({
  layout,
  messageId,
  blockIndex,
  revisionId,
  interactive,
  selections,
  onSetControl,
}: {
  layout: RichV3Layout;
  messageId: string;
  blockIndex: number;
  revisionId: string | null;
  interactive: boolean;
  selections: Readonly<Record<string, readonly string[]>>;
  onSetControl: (controlId: string, values: string[]) => void;
}) {
  const controls = layout.controls;

  const submit = (button: ButtonNode) => {
    if (!interactive || !revisionId) return;
    const references: ComposerReference[] = [];
    for (const controlId of button.sources) {
      const control = controls.find((c) => c.id === controlId);
      if (!control) continue;
      const values = selections[controlId] ?? [];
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

  if (controls.length === 0 && layout.buttons.length === 0) return null;

  return (
    <div
      className="rich-interactive"
      data-rich-type="Interactive"
      data-testid="rich-interactive"
    >
      {controls.map((control) => {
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
      })}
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

// ---------------------------------------------------------------------------
// RichBlockV3
// ---------------------------------------------------------------------------

export interface RichBlockV3Props {
  messageId: string;
  revisionId: string | null;
  blockIndex: number;
  root: RichV3RootDocument;
  interactive: boolean;
  /** True only after owning assistant message is settled/committed (fail-closed). */
  committed: boolean;
  /** True while streaming; forces Navigate buttons inert. */
  streaming: boolean;
  /** True for historical/read-only replays; disables Navigate & controls. */
  readOnly: boolean;
  /** Trusted out-of-band server verification for ScheduleTimeline. */
  serverVerified: boolean;
  returnContext?: RestrictedNavReturnContext;
  onNavigate?: (
    resolved: ResolvedRestrictedNavTarget,
    returnContext?: RestrictedNavReturnContext,
  ) => void;
}

export function RichBlockV3({
  messageId,
  revisionId,
  blockIndex,
  root,
  interactive,
  committed,
  streaming,
  readOnly,
  serverVerified,
  returnContext,
  onNavigate,
}: RichBlockV3Props) {
  const preferences = useGenuiPreferences();
  const mobile = useMobileLayout();
  const layout = useMemo(
    () => buildRichV3Layout(root.root, { mobile, preferences }),
    [root, mobile, preferences],
  );
  const blockKey = genuiBlockKey(messageId, blockIndex);
  const selections = useGenuiSelections(blockKey) ?? EMPTY_SELECTIONS;
  const seededRef = useRef(false);
  const controlsInteractive = interactive && !readOnly;

  useEffect(() => {
    if (seededRef.current || !controlsInteractive) return;
    seededRef.current = true;
    for (const control of layout.controls) {
      if (selections[control.id] !== undefined) continue;
      if (!control.defaultValue) continue;
      const defaults = Array.isArray(control.defaultValue)
        ? control.defaultValue
        : [control.defaultValue];
      setGenuiControlValues(blockKey, control.id, defaults);
    }
  }, [blockKey, controlsInteractive, layout.controls, selections]);

  const onSetControl = useCallback(
    (controlId: string, values: string[]) => {
      if (!controlsInteractive) return;
      setGenuiControlValues(blockKey, controlId, values);
    },
    [blockKey, controlsInteractive],
  );

  const renderCtx: V3RenderContext = {
    committed,
    streaming,
    readOnly,
    serverVerified,
    returnContext,
    onNavigate,
    mobile,
    defaultLayout: preferences.defaultLayout,
  };

  return (
    <div
      className="rich-block-card"
      data-testid="rich-block"
      data-block-index={blockIndex}
      data-spec-version={root.specVersion}
    >
      {layout.nodes.map((node, idx) => renderV3LayoutNode(node, idx, renderCtx))}
      <InteractiveZoneV3
        layout={layout}
        messageId={messageId}
        blockIndex={blockIndex}
        revisionId={revisionId}
        interactive={controlsInteractive}
        selections={selections}
        onSetControl={onSetControl}
      />
    </div>
  );
}

export default RichBlockV3;
