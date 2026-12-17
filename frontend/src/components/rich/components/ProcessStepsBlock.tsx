"use client";

// GENUI-R3 rich content — process steps leaf.
// Ordered list with numbered markers; numbers come from CSS counters so the DOM
// stays a plain readable list without duplicated text.

import type { LeafComponentProps, ProcessStepsNode } from "../types";

export function ProcessStepsBlock({ node }: LeafComponentProps<ProcessStepsNode>) {
  if (node.steps.length === 0) return null;

  return (
    <section className="rich-process-block" data-rich-type="ProcessSteps" data-testid="rich-process-steps">
      {node.title && <h3 className="rich-section-title">{node.title}</h3>}
      <ol className="rich-process">
        {node.steps.map((step, index) => (
          <li className="rich-process__step" key={`${step.title}-${index}`}>
            <span className="rich-process__index" aria-hidden="true">
              {index + 1}
            </span>
            <div className="rich-process__content">
              <span className="rich-process__title">{step.title}</span>
              {step.description && <p className="rich-process__description">{step.description}</p>}
            </div>
          </li>
        ))}
      </ol>
    </section>
  );
}
