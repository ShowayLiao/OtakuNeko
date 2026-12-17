"use client";

// GENUI-R3 rich content — stats leaf.
// Small metric tiles (numbers without a chart). Values are already plain strings
// from the renderer; no arithmetic happens here, so nothing is fabricated.

import type { LeafComponentProps, StatsNode } from "../types";

export function StatsBlock({ node }: LeafComponentProps<StatsNode>) {
  if (node.items.length === 0) return null;

  return (
    <section className="rich-stats" data-rich-type="Stats" data-testid="rich-stats">
      {node.items.map((item, index) => (
        <div className="rich-stat" key={`${item.label}-${index}`}>
          <span className="rich-stat__label">{item.label}</span>
          <span className="rich-stat__value">
            {item.value}
            {item.unit && <span className="rich-stat__unit">{item.unit}</span>}
          </span>
        </div>
      ))}
    </section>
  );
}
