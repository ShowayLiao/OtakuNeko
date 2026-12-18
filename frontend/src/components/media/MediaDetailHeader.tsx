"use client";

import { Button, Tag } from "antd";
import { Star } from "lucide-react";

import { MediaActionMenu } from "@/components/media/MediaActionMenu";
import { MediaExternalLinks } from "@/components/media/MediaExternalLinks";
import { MediaPoster } from "@/components/media/MediaPoster";
import { MediaStatusControl } from "@/components/media/MediaStatusControl";
import { mediaTypeLabel } from "@/components/media/mediaLabels";
import { MediaAssistActions } from "@/features/MediaAssist";
import { communityProviderName } from "@/services/media/displayModel";

import type { MediaDetailState } from "./useMediaDetailState";

interface MediaDetailHeaderProps {
  state: MediaDetailState;
  onClose: () => void;
}

/** Identity + the actions used most often; owns no data of its own. */
export function MediaDetailHeader({ state, onClose }: MediaDetailHeaderProps) {
  const {
    model,
    isPreview,
    preview,
    title,
    originalTitle,
    year,
    personalRating,
    community,
    item,
    collectingPreview,
    collectPreview,
    setRatingOpen,
  } = state;

  if (!model) return null;

  return (
    <header className="media-detail__header">
      <MediaPoster
        src={model.coverUrl}
        alt={title}
        className="media-detail-cover"
      />
      <div className="media-detail__info">
        <div className="media-detail__title-row">
          <div className="media-detail__title-block">
            <h2 className="media-detail__title">{title}</h2>
            {originalTitle ? (
              <div className="media-detail__original-title">
                {originalTitle}
              </div>
            ) : null}
          </div>
          {isPreview ? null : <MediaActionMenu media={model} variant="ghost" />}
        </div>

        <div className="media-detail__meta">
          {[year ? `${year}` : null, mediaTypeLabel(model.mediaType)]
            .filter(Boolean)
            .join(" · ")}
          {model.metadata.episodeCount !== null
            ? ` · ${model.metadata.episodeCount} 集`
            : ""}
          {model.metadata.volumeCount !== null
            ? ` · ${model.metadata.volumeCount} 卷`
            : ""}
        </div>

        {model.metadata.genres.length > 0 ? (
          <div className="media-detail__genres">
            {model.metadata.genres.slice(0, 6).map((genre) => (
              <Tag key={genre} variant="filled">
                {genre}
              </Tag>
            ))}
          </div>
        ) : null}

        <div className="media-detail__ratings">
          <button
            type="button"
            className="media-detail__rating"
            onClick={() => {
              if (item) setRatingOpen(true);
            }}
            disabled={!item}
            title={item ? "修改我的评分" : "加入收藏后可评分"}
            aria-label={
              personalRating !== null
                ? `我的评分 ${personalRating.toFixed(1)}，点击修改`
                : "我的评分，尚未评分"
            }
          >
            <span className="media-detail__rating-score">
              <Star
                size={16}
                className="media-detail__rating-star"
                data-rated={personalRating !== null}
                fill={personalRating !== null ? "currentColor" : "none"}
                aria-hidden="true"
              />
              {personalRating !== null ? personalRating.toFixed(1) : "—"}
            </span>
            <span className="media-detail__rating-label">我的评分</span>
          </button>
          <div className="media-detail__rating media-detail__rating--community">
            <span className="media-detail__rating-score">
              {community !== null ? community.score.toFixed(1) : "—"}
            </span>
            <span className="media-detail__rating-label">
              {community !== null
                ? `${communityProviderName(community.provider)} 评分`
                : "社区评分"}
            </span>
          </div>
        </div>

        <MediaExternalLinks media={model} limit={4} />

        <div className="media-detail__actions">
          {isPreview ? (
            <>
              {preview?.collect ? (
                <Button
                  type="primary"
                  loading={collectingPreview}
                  data-testid="bangumi-candidate-collect"
                  onClick={() => void collectPreview()}
                >
                  加入本地收藏
                </Button>
              ) : null}
              <Button onClick={onClose}>关闭</Button>
            </>
          ) : (
            <>
              <MediaStatusControl media={model} />
              <MediaAssistActions media={model} />
            </>
          )}
        </div>
      </div>
    </header>
  );
}
