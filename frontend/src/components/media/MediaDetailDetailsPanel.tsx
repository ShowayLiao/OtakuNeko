"use client";

import { ChevronRight } from "lucide-react";

import { SectionTitle } from "./mediaDetailPrimitives";
import { formatDay } from "./mediaDetailFormat";
import type { MediaDetailState } from "./useMediaDetailState";

interface MediaDetailDetailsPanelProps {
  state: MediaDetailState;
  active: boolean;
  onOpenRelation: (mediaId: string) => void;
}

/** 详细资料：发行信息 → 关联作品 → 数据来源（低频元数据）。 */
export function MediaDetailDetailsPanel({
  state,
  active,
  onOpenRelation,
}: MediaDetailDetailsPanelProps) {
  const { facts, relations, sources, hasDetailsContent } = state;

  return (
    <div
      id="media-detail-panel-details"
      role="tabpanel"
      aria-labelledby="media-detail-tab-details"
      hidden={!active}
      className="media-detail__panel"
    >
      {hasDetailsContent ? (
        <>
          {facts.length > 0 ? (
            <section className="media-detail__section">
              <div className="media-detail__section-head">
                <SectionTitle>发行信息</SectionTitle>
              </div>
              <dl className="media-detail__facts">
                {facts.map((fact) => (
                  <div key={fact.label} className="media-detail__fact">
                    <dt>{fact.label}</dt>
                    <dd>{fact.value}</dd>
                  </div>
                ))}
              </dl>
            </section>
          ) : null}

          {relations.length > 0 ? (
            <section className="media-detail__section">
              <div className="media-detail__section-head">
                <SectionTitle>关联作品</SectionTitle>
              </div>
              <div className="media-detail__relations">
                {relations.map((relation) => (
                  <button
                    key={relation.key}
                    type="button"
                    className="media-detail__relation"
                    onClick={() => onOpenRelation(relation.mediaId)}
                    title={`${relation.label}：${relation.title}`}
                  >
                    <span className="media-detail__relation-label">
                      {relation.label}
                    </span>
                    <span>{relation.title}</span>
                    {relation.year !== null ? (
                      <span className="media-detail__relation-meta">
                        {relation.year}
                      </span>
                    ) : null}
                    <ChevronRight size={13} aria-hidden="true" />
                  </button>
                ))}
              </div>
            </section>
          ) : null}

          {sources.length > 0 ? (
            <section className="media-detail__section">
              <div className="media-detail__section-head">
                <SectionTitle>数据来源</SectionTitle>
              </div>
              <div className="media-detail__sources">
                {sources.map((source) => (
                  <div key={source.provider} className="media-detail__source">
                    <span>{source.label}</span>
                    {source.updatedAt ? (
                      <span className="media-detail__source-meta">
                        更新于 {formatDay(source.updatedAt)}
                      </span>
                    ) : null}
                    {source.url ? (
                      <a
                        href={source.url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="media-detail__source-link"
                      >
                        查看来源
                      </a>
                    ) : null}
                  </div>
                ))}
              </div>
            </section>
          ) : null}
        </>
      ) : (
        <p className="media-detail__muted">该作品暂无更多资料。</p>
      )}
    </div>
  );
}
