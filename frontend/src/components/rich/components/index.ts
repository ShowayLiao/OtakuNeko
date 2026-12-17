"use client";

// GENUI-R3 rich content — display leaf registry.
//
// Keep this table as the single wiring point: the core registry (Lead-owned)
// validates every node first, then looks the renderer up here by node type.
// Unknown/malformed nodes never reach these components, so they may assume the
// shape is already contract-valid and only need to tolerate optional fields.

import type { ComponentType } from "react";

import type {
  ChartNode,
  ComparisonTableNode,
  DataTableNode,
  DividerNode,
  HeadingNode,
  ImageNode,
  KnowledgeCardNode,
  LeafComponent,
  MediaCollectionNode,
  MediaDetailNode,
  PersonProfileNode,
  ProcessStepsNode,
  RichLeafNode,
  StatsNode,
  TextNode,
  TimelineNode,
} from "../types";
import { ChartBlock } from "./ChartBlock";
import { ComparisonTableBlock } from "./ComparisonTableBlock";
import { DataTableBlock } from "./DataTableBlock";
import { DividerBlock } from "./DividerBlock";
import { HeadingBlock } from "./HeadingBlock";
import { ImageBlock } from "./ImageBlock";
import { KnowledgeCardBlock } from "./KnowledgeCardBlock";
import { MediaCollectionBlock } from "./MediaCollectionBlock";
import { MediaDetailBlock } from "./MediaDetailBlock";
import { PersonProfileBlock } from "./PersonProfileBlock";
import { ProcessStepsBlock } from "./ProcessStepsBlock";
import { StatsBlock } from "./StatsBlock";
import { TextBlock } from "./TextBlock";
import { TimelineBlock } from "./TimelineBlock";

const asLeaf = <T extends RichLeafNode>(component: ComponentType<{ node: T }>): LeafComponent =>
  component as unknown as LeafComponent;

export const LEAF_COMPONENTS: Partial<Record<RichLeafNode["type"], LeafComponent>> = {
  MediaCollection: asLeaf<MediaCollectionNode>(MediaCollectionBlock),
  MediaDetail: asLeaf<MediaDetailNode>(MediaDetailBlock),
  Heading: asLeaf<HeadingNode>(HeadingBlock),
  Text: asLeaf<TextNode>(TextBlock),
  Divider: asLeaf<DividerNode>(DividerBlock),
  Image: asLeaf<ImageNode>(ImageBlock),
  ComparisonTable: asLeaf<ComparisonTableNode>(ComparisonTableBlock),
  DataTable: asLeaf<DataTableNode>(DataTableBlock),
  Chart: asLeaf<ChartNode>(ChartBlock),
  Timeline: asLeaf<TimelineNode>(TimelineBlock),
  ProcessSteps: asLeaf<ProcessStepsNode>(ProcessStepsBlock),
  PersonProfile: asLeaf<PersonProfileNode>(PersonProfileBlock),
  KnowledgeCard: asLeaf<KnowledgeCardNode>(KnowledgeCardBlock),
  Stats: asLeaf<StatsNode>(StatsBlock),
};
