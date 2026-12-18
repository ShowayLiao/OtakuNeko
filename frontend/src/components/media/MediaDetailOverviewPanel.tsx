"use client";

import { Button, Input } from "antd";
import { CheckCircle2, Pencil, Sparkles } from "lucide-react";

import { ExpandableText } from "@/components/media/ExpandableText";
import { TmdbCandidatePreview } from "@/components/media/TmdbCandidatePreview";
import { MediaDescriptionTranslation } from "@/features/MediaAssist/MediaDescriptionTranslation";
import { MediaAssistShortcuts } from "@/features/MediaAssist";

import { SectionTitle } from "./mediaDetailPrimitives";
import type { MediaDetailState } from "./useMediaDetailState";

interface MediaDetailOverviewPanelProps {
  state: MediaDetailState;
  /** Both panels stay mounted (hidden) so drafts and edit state survive tab switches. */
  active: boolean;
}

/** 概览：简介 → 进度 → 我的评价 → AI 助手 → 收藏时间。 */
export function MediaDetailOverviewPanel({
  state,
  active,
}: MediaDetailOverviewPanelProps) {
  const {
    model,
    isPreview,
    preview,
    item,
    collection,
    isCompletion,
    activeProgress,
    knownTotal,
    current,
    unitLabel,
    seenVerb,
    reachedTotal,
    canAdvance,
    advancing,
    recordAdvance,
    showBar,
    progressPercent,
    barTone,
    progressHint,
    progressSupported,
    setProgressOpen,
    reviewEditing,
    reviewDraft,
    setReviewDraft,
    setReviewEditing,
    reviewText,
    savingReview,
    saveReview,
    fillReviewFromAssist,
    collectedAt,
    updatedAt,
  } = state;

  if (!model) return null;

  return (
    <div
      id="media-detail-panel-overview"
      role="tabpanel"
      aria-labelledby="media-detail-tab-overview"
      hidden={!active}
      className="media-detail__panel"
    >
      {model.metadata.summary ? (
        <section className="media-detail__section">
          <div className="media-detail__section-head">
            <SectionTitle>作品简介</SectionTitle>
          </div>
          {isPreview ? (
            <ExpandableText text={model.metadata.summary} lines={8} />
          ) : (
            <MediaDescriptionTranslation
              mediaId={model.mediaId}
              text={model.metadata.summary}
            />
          )}
        </section>
      ) : null}

      {isPreview && preview?.tmdb ? (
        <TmdbCandidatePreview detail={preview.tmdb.detail} />
      ) : null}

      {progressSupported ? (
        <section className="media-detail__section">
          <div className="media-detail__section-head">
            <SectionTitle>观看进度</SectionTitle>
            <Button
              type="text"
              size="small"
              icon={<Pencil size={13} aria-hidden="true" />}
              onClick={() => setProgressOpen(true)}
            >
              编辑
            </Button>
          </div>
          <div className="media-detail__progress">
            <div className="media-detail__progress-row">
              <div className="media-detail__progress-value">
                {activeProgress === null ? (
                  <span>
                    —
                    <span className="media-detail__progress-total">
                      {" "}
                      / {knownTotal ?? "—"} {unitLabel}
                    </span>
                  </span>
                ) : isCompletion && knownTotal === null ? (
                  <span>已完成</span>
                ) : knownTotal === null ? (
                  <span>
                    {current}
                    <span className="media-detail__progress-total">
                      {" "}
                      {unitLabel}
                      {seenVerb}
                    </span>
                  </span>
                ) : (
                  <span>
                    {current}
                    <span className="media-detail__progress-total">
                      {" "}
                      / {knownTotal} {unitLabel}
                    </span>
                  </span>
                )}
              </div>
              {isCompletion || reachedTotal ? (
                <span className="media-detail__progress-done">
                  <CheckCircle2 size={14} aria-hidden="true" />
                  全部完成
                </span>
              ) : canAdvance ? (
                <button
                  type="button"
                  className="media-detail__progress-advance"
                  aria-busy={advancing > 0}
                  aria-label={`记录下一${unitLabel}`}
                  onClick={() => void recordAdvance()}
                >
                  +1
                </button>
              ) : null}
            </div>
            {showBar ? (
              <div
                className="media-detail__progress-bar"
                role="progressbar"
                aria-label="观看进度"
                aria-valuemin={0}
                aria-valuemax={knownTotal ?? 100}
                aria-valuenow={knownTotal !== null ? (current ?? 0) : 0}
                data-complete={isCompletion || reachedTotal}
              >
                <span
                  data-tone={barTone}
                  style={{ width: `${progressPercent}%` }}
                />
              </div>
            ) : null}
            {progressHint ? (
              <div className="media-detail__hint">{progressHint}</div>
            ) : null}
          </div>
        </section>
      ) : null}

      {isPreview ? null : (
        <>
          <section className="media-detail__section">
            <div className="media-detail__section-head">
              <SectionTitle>我的评价</SectionTitle>
              {item && !reviewEditing ? (
                <Button
                  type="text"
                  size="small"
                  icon={<Pencil size={13} aria-hidden="true" />}
                  onClick={() => {
                    setReviewDraft(item.notes ?? "");
                    setReviewEditing(true);
                  }}
                >
                  编辑
                </Button>
              ) : null}
            </div>
            {reviewEditing && item ? (
              <div className="media-detail__review-editor">
                <Input.TextArea
                  rows={4}
                  value={reviewDraft}
                  onChange={(event) => setReviewDraft(event.target.value)}
                  placeholder="写下你对这部作品的看法……"
                />
                <div className="media-detail__review-actions">
                  <Button
                    type="primary"
                    size="small"
                    loading={savingReview}
                    onClick={() => void saveReview()}
                  >
                    保存
                  </Button>
                  <Button size="small" onClick={() => setReviewEditing(false)}>
                    取消
                  </Button>
                </div>
              </div>
            ) : reviewText ? (
              <ExpandableText text={reviewText} lines={6} />
            ) : (
              <p className="media-detail__muted">
                {item ? "还没有填写个人评价。" : "加入收藏后即可记录个人评价。"}
              </p>
            )}
          </section>

          <section className="media-detail__section">
            <div className="media-detail__section-head">
              <SectionTitle>
                <Sparkles
                  size={14}
                  className="media-detail__title-icon"
                  aria-hidden="true"
                />
                AI 作品助手
              </SectionTitle>
            </div>
            <MediaAssistShortcuts
              media={model}
              onFillReview={fillReviewFromAssist}
            />
          </section>
        </>
      )}

      {collection ? (
        <p className="media-detail__collected">
          {[
            collectedAt ? `收藏于 ${collectedAt}` : null,
            updatedAt ? `更新于 ${updatedAt}` : null,
          ]
            .filter(Boolean)
            .join(" · ")}
        </p>
      ) : null}
    </div>
  );
}
