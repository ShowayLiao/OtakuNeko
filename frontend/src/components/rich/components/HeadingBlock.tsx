"use client";

// GENUI-R3 rich content — heading leaf.
// Contract §4.2 level is 2|3|4 (no h1: the chat page already owns the page
// title). Anything else falls back to h3 so malformed-but-valid input still
// renders as plain text without breaking the outline.

import type { HeadingNode, LeafComponentProps } from "../types";

const HEADING_TAGS = { 2: "h2", 3: "h3", 4: "h4" } as const;

export function HeadingBlock({ node }: LeafComponentProps<HeadingNode>) {
  const level = node.level === 2 || node.level === 4 ? node.level : 3;
  const Tag = HEADING_TAGS[level];
  return (
    <Tag className={`rich-heading rich-heading--${level}`} data-rich-type="Heading">
      {node.text}
    </Tag>
  );
}
