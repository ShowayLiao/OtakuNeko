"use client";

// GENUI-R3 rich content — person profile leaf.
// Avatar uses the same allowlisted image path as posters: a missing/blocked photo
// degrades to an initial placeholder while the profile text stays complete.

import type { LeafComponentProps, PersonProfileNode } from "../types";
import { fallbackInitial } from "./mediaUtils";
import { SafeImage } from "./SafeImage";

export function PersonProfileBlock({ node }: LeafComponentProps<PersonProfileNode>) {
  return (
    <section className="rich-person" data-rich-type="PersonProfile" data-testid="rich-person-profile">
      <div className="rich-person__head">
        <SafeImage
          src={node.avatar_url}
          alt={`${node.name} 头像`}
          aspect="square"
          round
          fallbackLabel={fallbackInitial(node.name)}
        />
        <div className="rich-person__identity">
          <h3 className="rich-person__name">{node.name}</h3>
          {node.role && <p className="rich-person__role">{node.role}</p>}
        </div>
      </div>

      {node.summary && <p className="rich-person__summary">{node.summary}</p>}

      {node.facts && node.facts.length > 0 && (
        <dl className="rich-person__facts">
          {node.facts.map((fact, index) => (
            <div className="rich-person__fact" key={`${fact.label}-${index}`}>
              {fact.label && <dt>{fact.label}</dt>}
              <dd>{fact.value}</dd>
            </div>
          ))}
        </dl>
      )}

      {node.works && node.works.length > 0 && (
        <div className="rich-person__works">
          <h4 className="rich-person__works-title">代表作品</h4>
          <ul className="rich-person__works-list">
            {node.works.map((work, index) => (
              <li className="rich-person__work" key={`${work.title}-${index}`}>
                <span className="rich-person__work-title">{work.title}</span>
                {work.meta && <span className="rich-person__work-meta">{work.meta}</span>}
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}
