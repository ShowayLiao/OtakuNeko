"use client";

// GENUI-R3 rich content — shared media detail layout.
//
// Used inline by `MediaDetailBlock` and inside the in-chat `MediaDetailPanel`.
// Pure display: every field may be absent (contract §3.3) and is then skipped —
// no placeholder values are invented. Recommendation is explicitly the model's
// reason, never factual data, so it is rendered with secondary styling.

import { useId } from "react";

import type { MediaDetailSection, MediaItem } from "../types";
import { isAllowedRichUrl, joinNames, mediaMeta, mediaTypeLabel, ratingText, sourceLabel } from "./mediaUtils";
import { SafeImage } from "./SafeImage";

export interface MediaDetailBodyProps {
  item: MediaItem;
  sections?: MediaDetailSection[];
  /** Element id used by `aria-labelledby` when rendered inside a dialog. */
  headingId?: string;
}

export function MediaDetailBody({ item, sections, headingId }: MediaDetailBodyProps) {
  const generatedId = useId();
  const titleId = headingId ?? generatedId;
  const meta = mediaMeta(item);
  const sourceUrl = isAllowedRichUrl(item.source_url) ? item.source_url : undefined;
  const directors = joinNames(item.directors);
  const cast = joinNames(item.cast);
  const rating = item.rating;

  return (
    <div className="rich-media-detail" data-rich-type="MediaDetail">
      <div className="rich-media-detail__hero">
        <SafeImage
          src={item.poster_url}
          alt={`${item.title} 海报`}
          aspect="poster"
          className="rich-media-detail__poster"
          testId="rich-media-poster"
        />
        <div className="rich-media-detail__identity">
          <p className="rich-media-detail__eyebrow">
            <span className="rich-media-detail__source">{sourceLabel(item.source_name)}</span>
            {mediaTypeLabel(item.media_type) && (
              <span>{mediaTypeLabel(item.media_type)}</span>
            )}
            {typeof item.provider_id === "string" && item.provider_id.length > 0 && (
              <span className="rich-media-detail__provider-id">
                {item.provider} · {item.provider_id}
              </span>
            )}
          </p>
          <h3 id={titleId} className="rich-media-detail__title">
            {item.title}
          </h3>
          {item.original_title && item.original_title !== item.title && (
            <p className="rich-media-detail__original">{item.original_title}</p>
          )}
          <div className="rich-media-detail__badges">
            {rating && (
              <span
                className="rich-rating"
                data-testid="rich-media-rating"
                aria-label={`评分 ${ratingText(rating.value)} / ${rating.scale}，来源 ${rating.source}`}
              >
                <strong className="rich-rating__value">{ratingText(rating.value)}</strong>
                <span className="rich-rating__scale">/ {rating.scale}</span>
                <em className="rich-rating__source">{rating.source}</em>
              </span>
            )}
            {meta.length > 0 && (
              <span className="rich-media-detail__meta">{meta.join(" · ")}</span>
            )}
          </div>
          {item.genres && item.genres.length > 0 && (
            <ul className="rich-chips" aria-label="类型">
              {item.genres.map((genre) => (
                <li key={genre} className="rich-chip">
                  {genre}
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>

      {item.overview && <p className="rich-media-detail__overview">{item.overview}</p>}

      {item.recommendation && (
        <div className="rich-media-detail__recommendation">
          <span className="rich-media-detail__recommendation-label">推荐理由</span>
          <p>{item.recommendation}</p>
        </div>
      )}

      {(directors || cast) && (
        <dl className="rich-media-detail__facts">
          {directors && (
            <div className="rich-media-detail__fact">
              <dt>导演</dt>
              <dd>{directors}</dd>
            </div>
          )}
          {cast && (
            <div className="rich-media-detail__fact">
              <dt>主演</dt>
              <dd>{cast}</dd>
            </div>
          )}
        </dl>
      )}

      {sections?.map((section) => (
        <section className="rich-media-detail__section" key={`${section.title}-${section.text}`}>
          <h4>{section.title}</h4>
          <p>{section.text}</p>
        </section>
      ))}

      {sourceUrl && (
        <footer className="rich-media-sources">
          <span className="rich-media-sources__label">来源</span>
          <span className="rich-media-sources__text">{sourceLabel(item.source_name)}</span>
          <a
            className="rich-media-sources__link"
            href={sourceUrl}
            target="_blank"
            rel="noreferrer noopener"
          >
            查看来源
          </a>
        </footer>
      )}
    </div>
  );
}
