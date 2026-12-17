"use client";

// GENUI-R3 rich content — single media detail leaf.
//
// Inline detail layout used when the assistant answers with one specific work
// instead of a collection. It shares `MediaDetailBody` with the in-chat dialog,
// so card → dialog and direct detail stay visually consistent.

import type { LeafComponentProps, MediaDetailNode } from "../types";
import { MediaDetailBody } from "./MediaDetailBody";

export function MediaDetailBlock({ node }: LeafComponentProps<MediaDetailNode>) {
  return (
    <article
      className="rich-media-detail-card"
      data-rich-type="MediaDetail"
      data-testid="rich-media-detail"
    >
      <MediaDetailBody item={node.item} sections={node.sections} />
    </article>
  );
}
