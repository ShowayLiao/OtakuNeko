"use client";

// GENUI-R3 rich content — knowledge card leaf.
// Compact factual card (setting / glossary / trivia). Points are a plain list;
// the source line keeps provenance visible without pretending to be a link.

import type { KnowledgeCardNode, LeafComponentProps } from "../types";

export function KnowledgeCardBlock({ node }: LeafComponentProps<KnowledgeCardNode>) {
  return (
    <section className="rich-knowledge" data-rich-type="KnowledgeCard" data-testid="rich-knowledge-card">
      <h3 className="rich-knowledge__title">{node.title}</h3>
      {node.summary && <p className="rich-knowledge__summary">{node.summary}</p>}
      {node.points && node.points.length > 0 && (
        <ul className="rich-knowledge__points">
          {node.points.map((point, index) => (
            <li key={`${index}-${point.slice(0, 24)}`}>{point}</li>
          ))}
        </ul>
      )}
      {node.source && <p className="rich-knowledge__source">来源 {node.source}</p>}
    </section>
  );
}
