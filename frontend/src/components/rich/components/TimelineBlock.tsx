"use client";

// GENUI-R3 rich content — timeline leaf.
// Ordered list semantics keep the chronology available to assistive tech; the
// visual rail is pure CSS.

import type { LeafComponentProps, TimelineNode } from "../types";

export function TimelineBlock({ node }: LeafComponentProps<TimelineNode>) {
  if (node.items.length === 0) return null;

  return (
    <section className="rich-timeline-block" data-rich-type="Timeline" data-testid="rich-timeline">
      {node.title && <h3 className="rich-section-title">{node.title}</h3>}
      <ol className="rich-timeline">
        {node.items.map((item, index) => (
          <li className="rich-timeline__item" key={`${item.title}-${index}`}>
            <span className="rich-timeline__marker" aria-hidden="true" />
            <div className="rich-timeline__content">
              <div className="rich-timeline__head">
                {item.date && <time className="rich-timeline__date">{item.date}</time>}
                <span className="rich-timeline__title">{item.title}</span>
              </div>
              {item.description && <p className="rich-timeline__description">{item.description}</p>}
            </div>
          </li>
        ))}
      </ol>
    </section>
  );
}
