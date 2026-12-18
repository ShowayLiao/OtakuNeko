"use client";

// GENUI-R3 rich content — plain text leaf.
// Text is React-escaped by construction: the renderer never uses raw HTML, so
// model text cannot inject markup (contract §7 / ADR-0049).

import type { LeafComponentProps, TextNode } from "../types";

export function TextBlock({ node }: LeafComponentProps<TextNode>) {
  return (
    <p className={node.tone === "secondary" ? "rich-text rich-text--secondary" : "rich-text"} data-rich-type="Text">
      {node.text}
    </p>
  );
}
