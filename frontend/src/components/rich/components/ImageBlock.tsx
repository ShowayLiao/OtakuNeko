"use client";

// GENUI-R3 rich content — image leaf.
// Only allowlisted hosts render as <img>; anything else shows the same
// placeholder style as a failed load, and the caption always stays readable.

import type { ImageNode, LeafComponentProps } from "../types";
import { SafeImage } from "./SafeImage";

export function ImageBlock({ node }: LeafComponentProps<ImageNode>) {
  return (
    <figure className="rich-image-figure" data-rich-type="Image">
      <SafeImage src={node.url} alt={node.alt} aspect={node.aspect ?? "wide"} />
      {node.caption && <figcaption className="rich-image-caption">{node.caption}</figcaption>}
    </figure>
  );
}
