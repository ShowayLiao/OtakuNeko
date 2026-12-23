// GENUI-R3 rich content protocol v2 — shared node model.
//
// Source of truth: docs/contracts/rich-content-v2.schema.json (generated into
// ./schema.generated.ts). Parser, validator, registry, layout and every leaf
// component must import from this file instead of re-declaring node shapes.

import {
  RICH_IMAGE_HOSTS,
  RICH_LIMITS,
  RICH_PREFIX,
  RICH_SPEC_VERSION,
  type GeneratedRichErrorCode,
} from "./schema.generated";

export { RICH_IMAGE_HOSTS, RICH_LIMITS, RICH_PREFIX, RICH_SPEC_VERSION };

export type GapToken = 0 | 4 | 8 | 12 | 16;
export type LayoutKind = "grid" | "carousel" | "list";
export type ChartKind = "bar" | "line" | "pie";
export type ImageAspect = "poster" | "wide" | "square";
export type MediaType = "movie" | "tv" | "anime" | "book" | "manga" | "game" | "music";
export type ButtonVariant = "primary" | "default";
export type SplitRatio = "50:50" | "40:60" | "60:40";

export type RichErrorCode = GeneratedRichErrorCode;

export interface BaseNode {
  type: string;
  /** Optional node id; `gap` only for layout containers. */
  id?: string;
  gap?: GapToken;
}

// ---------------------------------------------------------------------------
// 3.1 Layout containers
// ---------------------------------------------------------------------------

export interface StackNode extends BaseNode {
  type: "Stack";
  children: RichNode[];
}

export interface RowNode extends BaseNode {
  type: "Row";
  children: RichNode[];
}

export interface GridNode extends BaseNode {
  type: "Grid";
  columns?: 1 | 2 | 3 | 4;
  children: RichNode[];
}

export interface CarouselNode extends BaseNode {
  type: "Carousel";
  label?: string;
  children: RichNode[];
}

export interface SplitViewNode extends BaseNode {
  type: "SplitView";
  ratio?: SplitRatio;
  children: [RichNode, RichNode];
}

export interface DividerNode extends BaseNode {
  type: "Divider";
}

// ---------------------------------------------------------------------------
// 3.2 Content blocks
// ---------------------------------------------------------------------------

export interface HeadingNode extends BaseNode {
  type: "Heading";
  text: string;
  level?: 2 | 3 | 4;
}

export interface TextNode extends BaseNode {
  type: "Text";
  text: string;
  tone?: "default" | "secondary";
}

export interface ImageNode extends BaseNode {
  type: "Image";
  url: string;
  alt: string;
  caption?: string;
  aspect?: ImageAspect;
}

export interface MediaRating {
  /** 0–10. */
  value: number;
  /** Contract v2 only allows 10. */
  scale: 10;
  source: string;
}

// 3.3 Media item — validated output always has source_name; a missing wire
// field is derived from the provider allowlist, never fabricated from media data.
export interface MediaItem {
  provider: "tmdb" | "bangumi" | "local";
  provider_id: string;
  media_type: MediaType;
  title: string;
  original_title?: string;
  poster_url?: string;
  backdrop_url?: string;
  year?: number;
  genres?: string[];
  rating?: MediaRating;
  overview?: string;
  directors?: string[];
  cast?: string[];
  /** Only for tv/anime. */
  episodes?: number;
  status?: string;
  /** Model's recommendation reason — never treated as factual data. */
  recommendation?: string;
  source_name: string;
  source_url?: string;
}

export interface MediaCollectionNode extends BaseNode {
  type: "MediaCollection";
  items: MediaItem[];
  title?: string;
  layout?: LayoutKind;
}

export interface MediaDetailSection {
  title: string;
  text: string;
}

export interface MediaDetailNode extends BaseNode {
  type: "MediaDetail";
  item: MediaItem;
  sections?: MediaDetailSection[];
}

export interface ComparisonColumn {
  key: string;
  label: string;
}

export interface ComparisonRow {
  cells: string[];
  highlight?: boolean;
}

export interface ComparisonTableNode extends BaseNode {
  type: "ComparisonTable";
  /** Optional caption; accepted because the contract fixtures emit it. */
  title?: string;
  columns: ComparisonColumn[];
  rows: ComparisonRow[];
}

export interface DataTableColumn {
  key: string;
  label: string;
}

export interface DataTableRow {
  cells: string[];
}

export interface DataTableNode extends BaseNode {
  type: "DataTable";
  /** Optional caption; mirrors ComparisonTable for consistency. */
  title?: string;
  columns: DataTableColumn[];
  rows: DataTableRow[];
}

export interface ChartPoint {
  label: string;
  value: number;
}

export interface ChartNode extends BaseNode {
  type: "Chart";
  kind: ChartKind;
  series: ChartPoint[];
  title?: string;
  unit?: string;
  source?: string;
}

export interface TimelineItem {
  date?: string;
  title: string;
  description?: string;
}

export interface TimelineNode extends BaseNode {
  type: "Timeline";
  title?: string;
  items: TimelineItem[];
}

export interface ProcessStep {
  title: string;
  description?: string;
}

export interface ProcessStepsNode extends BaseNode {
  type: "ProcessSteps";
  title?: string;
  steps: ProcessStep[];
}

export interface PersonFact {
  /** 规范化后可选；字符串简写事实仅保留 value。 */
  label?: string;
  value: string;
}

export interface PersonWork {
  title: string;
  meta?: string;
}

export interface PersonProfileNode extends BaseNode {
  type: "PersonProfile";
  name: string;
  role?: string;
  avatar_url?: string;
  summary?: string;
  facts?: PersonFact[];
  works?: PersonWork[];
}

export interface KnowledgeCardNode extends BaseNode {
  type: "KnowledgeCard";
  title: string;
  summary?: string;
  points?: string[];
  source?: string;
}

export interface StatItem {
  label: string;
  value: string;
  unit?: string;
}

export interface StatsNode extends BaseNode {
  type: "Stats";
  items: StatItem[];
}

// ---------------------------------------------------------------------------
// 3.4 Interactive nodes (rendered by the core registry, not by leaf components —
// they need card state / ui_selection plumbing).
// ---------------------------------------------------------------------------

export interface ChoiceOption {
  value: string;
  label: string;
  description?: string;
}

export interface ChoiceGroupNode extends BaseNode {
  type: "ChoiceGroup";
  id: string;
  label?: string;
  multiple: boolean;
  options: ChoiceOption[];
  defaultValue?: string | string[];
}

export interface DatePickerNode extends BaseNode {
  type: "DatePicker";
  id: string;
  label?: string;
  defaultValue?: string;
  min?: string;
  max?: string;
}

export interface ButtonNode extends BaseNode {
  type: "Button";
  label: string;
  action: "addSelectionToComposer";
  sources: string[];
  variant?: ButtonVariant;
}

// ---------------------------------------------------------------------------
// Unions
// ---------------------------------------------------------------------------

export type ContainerNode = StackNode | RowNode | GridNode | CarouselNode | SplitViewNode;

/** Display leaves rendered by `components/index.ts` (`LEAF_COMPONENTS`). */
export type RichLeafNode =
  | DividerNode
  | HeadingNode
  | TextNode
  | ImageNode
  | MediaCollectionNode
  | MediaDetailNode
  | ComparisonTableNode
  | DataTableNode
  | ChartNode
  | TimelineNode
  | ProcessStepsNode
  | PersonProfileNode
  | KnowledgeCardNode
  | StatsNode;

export type InteractiveNode = ChoiceGroupNode | DatePickerNode | ButtonNode;

export type RichNode = ContainerNode | RichLeafNode | InteractiveNode;

export interface RichRootDocument {
  specVersion: 2;
  root: RichNode;
}

// ---------------------------------------------------------------------------
// Parser / validator results
// ---------------------------------------------------------------------------

export interface TextPart {
  kind: "text";
  text: string;
}

export interface RichPart {
  kind: "rich";
  /** 0-based ordinal among rich blocks of the message (sorted by appearance). */
  blockIndex: number;
  root: RichRootDocument;
}

export interface InvalidPart {
  kind: "invalid";
  error: RichErrorCode;
  reason: string;
  /** Raw source line, kept only for debugging; UI must not render it verbatim. */
  raw?: string;
}

export type RichPartItem = TextPart | RichPart | InvalidPart;

export interface ValidationOk {
  ok: true;
  root: RichRootDocument;
}

export interface ValidationError {
  ok: false;
  error: RichErrorCode;
  reason: string;
}

export type ValidationResult = ValidationOk | ValidationError;

// ---------------------------------------------------------------------------
// Leaf component contract (see components/index.ts, owned by the UI agent)
// ---------------------------------------------------------------------------

import type { ComponentType } from "react";

export type LeafComponentProps<T extends RichLeafNode = RichLeafNode> = { node: T };

/**
 * A display leaf component. Leaf implementations may type their props with a
 * narrower node type and register via `LEAF_COMPONENTS` in `components/index.ts`;
 * the registry validates the node before dispatching.
 */
export type LeafComponent = ComponentType<{ node: RichLeafNode }>;
