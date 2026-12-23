"use client";

import { App } from "antd";
import { useEffect, useRef, useState } from "react";

import {
  collectionFromLibraryItem,
  mediaDetailExtras,
  mediaDisplayTitle,
  mediaFromDetails,
  personalRatingOf,
  progressUnitLabel,
  progressUnitLabelFor,
  type MediaCollectionInfo,
  type MediaDetailExtras,
  type MediaDisplayModel,
  type MediaProgressInfo,
  type MediaProgressUnit,
} from "@/services/media/displayModel";
import {
  closeMediaDetail,
  type MediaDetailPreview,
} from "@/services/media/detailController";
import {
  advanceProgress,
  loadProgress,
  primaryProgressRecord,
  updateCollectionReview,
  useMediaLibraryStore,
} from "@/services/media/mediaLibrary";
import { catalogService } from "@/services/v2/catalog";
import type { ProgressRecord } from "@/services/v2/types";

import {
  buildMediaFacts,
  formatDay,
  progressInfoOfRecord,
} from "./mediaDetailFormat";

export interface MediaDetailStateOptions {
  mediaId: string | null;
  preview?: MediaDetailPreview | null;
  /** The shell owns the selected tab; loading a new work resets it to「概览」. */
  onResetTab: () => void;
}

interface LoadedDetail {
  mediaId: string | null;
  model: MediaDisplayModel | null;
  extras: MediaDetailExtras | null;
  error: string | null;
  reviewNotes: string;
}

const EMPTY_LOADED: LoadedDetail = {
  mediaId: null,
  model: null,
  extras: null,
  error: null,
  reviewNotes: "",
};

/**
 * All data, derived values and side-effect handlers for the global media detail
 * window. The shell, header and tab panels only render what this hook returns,
 * so one load / subscription set serves the whole surface.
 */
export function useMediaDetailState({
  mediaId,
  preview,
  onResetTab,
}: MediaDetailStateOptions) {
  const { message } = App.useApp();
  // The load result remembers which media it belongs to, so opening another work
  // never shows stale details and no effect has to reset state synchronously.
  const [loaded, setLoaded] = useState<LoadedDetail>(EMPTY_LOADED);
  const [reviewDraft, setReviewDraft] = useState("");
  const [reviewEditing, setReviewEditing] = useState(false);
  const [savingReview, setSavingReview] = useState(false);
  const [ratingOpen, setRatingOpen] = useState(false);
  const [progressOpen, setProgressOpen] = useState(false);
  const [reloadToken, setReloadToken] = useState(0);
  const [advancing, setAdvancing] = useState(0);
  const [collectingPreview, setCollectingPreview] = useState(false);

  const resetTabRef = useRef(onResetTab);
  useEffect(() => {
    resetTabRef.current = onResetTab;
  });

  const isPreview = preview !== null && preview !== undefined;
  // A preview already carries its read model; otherwise only the load result
  // that belongs to the current `mediaId` may be shown.
  const model = isPreview
    ? preview.model
    : loaded.mediaId === mediaId
      ? loaded.model
      : null;
  const extras = isPreview
    ? preview.extras
    : loaded.mediaId === mediaId
      ? loaded.extras
      : null;
  const error = isPreview
    ? null
    : loaded.mediaId === mediaId
      ? loaded.error
      : null;
  const loading = !isPreview && mediaId !== null && loaded.mediaId !== mediaId;

  const item = useMediaLibraryStore((state) =>
    mediaId ? state.items[mediaId] : undefined,
  );
  const collection: MediaCollectionInfo | null = model
    ? item
      ? collectionFromLibraryItem(item)
      : model.collection
    : null;
  const liveProgress = useMediaLibraryStore((state) =>
    mediaId ? (state.progress[mediaId] ?? null) : null,
  );

  useEffect(() => {
    if (!mediaId) return;
    resetTabRef.current();
    let cancelled = false;
    void Promise.all([
      catalogService.getMedia(mediaId),
      loadProgress(mediaId),
    ]).then(
      ([details]) => {
        if (cancelled) return;
        const next = mediaFromDetails(details);
        if (details.library_item) {
          useMediaLibraryStore.getState().track([details.library_item]);
        }
        const reviewNotes = details.library_item?.notes ?? "";
        setReviewDraft(reviewNotes);
        setReviewEditing(false);
        setLoaded({
          mediaId,
          model: next,
          extras: mediaDetailExtras(details),
          error: null,
          reviewNotes,
        });
      },
      () => {
        if (cancelled) return;
        setLoaded({
          mediaId,
          model: null,
          extras: null,
          error: "无法读取作品详情，请稍后重试。",
          reviewNotes: "",
        });
      },
    );
    return () => {
      cancelled = true;
    };
  }, [mediaId, reloadToken]);

  const reload = () => {
    setLoaded(EMPTY_LOADED);
    setReloadToken((token) => token + 1);
  };

  const liveRecord: ProgressRecord | null = liveProgress
    ? primaryProgressRecord(liveProgress)
    : null;
  const activeProgress: MediaProgressInfo | null = liveRecord
    ? progressInfoOfRecord(liveRecord)
    : (collection?.progress ?? null);
  const isCompletion = liveRecord?.kind === "completion";
  const status = collection?.status ?? null;
  const progressUnit: MediaProgressUnit = activeProgress?.unit || "episode";
  const unitLabel = model
    ? progressUnitLabelFor(progressUnit, model.mediaType)
    : progressUnitLabel(progressUnit);
  const fallbackTotal =
    progressUnit === "volume"
      ? (model?.metadata.volumeCount ?? null)
      : progressUnit === "page" || progressUnit === "percent"
        ? null
        : (model?.metadata.episodeCount ?? null);
  // A completion record only says "finished"; prefer the known catalog total so
  // the value reads "5 / 5" like every other state.
  const knownTotal = isCompletion
    ? (fallbackTotal ?? activeProgress?.total ?? null)
    : (activeProgress?.total ?? fallbackTotal);
  const current = isCompletion ? knownTotal : (activeProgress?.current ?? null);
  const reachedTotal =
    knownTotal !== null && current !== null && current >= knownTotal;
  const canAdvance =
    status === "in_progress" &&
    !isCompletion &&
    activeProgress !== null &&
    (progressUnit === "episode" ||
      progressUnit === "volume" ||
      progressUnit === "chapter") &&
    (knownTotal === null || (current ?? 0) < knownTotal);
  const showBar = isCompletion || knownTotal !== null;
  const progressPercent = isCompletion
    ? 100
    : knownTotal !== null && knownTotal > 0 && current !== null
      ? Math.min(100, Math.round((current / knownTotal) * 100))
      : 0;
  const barTone =
    status === "on_hold" || status === "dropped" ? "muted" : "accent";
  const readVerb =
    model?.mediaType === "book" || model?.mediaType === "manga"
      ? "阅读"
      : "观看";
  const seenVerb =
    model?.mediaType === "book" || model?.mediaType === "manga"
      ? "已阅读"
      : model?.mediaType === "game"
        ? "已游玩"
        : "已观看";

  let progressHint: string | null = null;
  if (isCompletion || reachedTotal) {
    progressHint = null;
  } else if (activeProgress === null) {
    progressHint =
      status === "on_hold" ? "搁置中 · 尚未填写观看进度" : "尚未填写观看进度";
  } else if (status === "on_hold") {
    progressHint = "搁置中 · 保留上次观看进度";
  } else if (status === "dropped") {
    progressHint = "已放弃 · 保留上次进度";
  } else if (status === "planned") {
    progressHint = "计划中";
  } else if (knownTotal === null) {
    progressHint = "总集数暂未确定，不显示百分比进度条。";
  } else if (status === "in_progress" && current !== null) {
    progressHint = `下次${readVerb}：第 ${current + 1} ${unitLabel}`;
  }

  const saveReview = async () => {
    if (!item) {
      message.error("请先将作品加入收藏，再填写个人评价。");
      return;
    }
    setSavingReview(true);
    const result = await updateCollectionReview(item, reviewDraft);
    setSavingReview(false);
    if (result.ok) {
      message.success("个人评价已保存。");
      setReviewEditing(false);
      return;
    }
    message.error(result.error ?? "个人评价保存失败，请重试。");
  };

  const collectPreview = async () => {
    if (!preview?.collect) return;
    setCollectingPreview(true);
    try {
      const collected = await preview.collect();
      message.success("已收录到本地收藏。");
      // Close first so the caller can immediately open the real, collected work.
      closeMediaDetail();
      preview.onCollected?.(collected);
    } catch (caught) {
      message.error(
        caught instanceof Error && caught.message
          ? caught.message
          : "加入收藏失败，请稍后重试。",
      );
    } finally {
      setCollectingPreview(false);
    }
  };

  // AI 点评只写入「我的评价」草稿并展开编辑，绝不自动保存。
  const fillReviewFromAssist = (review: string) => {
    setReviewDraft(review);
    if (item) {
      setReviewEditing(true);
      return;
    }
    message.info("加入收藏后，才能把 AI 点评填入「我的评价」。");
  };

  const recordAdvance = async () => {
    if (!mediaId) return;
    setAdvancing((value) => value + 1);
    try {
      const result = await advanceProgress(mediaId);
      if (result.ok) {
        message.success({
          content: "已记录下一集。",
          key: "media-detail-advance",
        });
      } else if (result.error !== "已到达已知总集数。") {
        message.error(result.error ?? "进度更新失败，请重试。");
      }
    } finally {
      setAdvancing((value) => Math.max(0, value - 1));
    }
  };

  const title = model ? mediaDisplayTitle(model) : "";
  const originalTitle =
    model && model.title.original && model.title.original !== title
      ? model.title.original
      : null;
  const year = model?.releaseYear ?? null;
  const personalRating = personalRatingOf(collection);
  const community = model?.communityRating ?? null;
  const collectedAt = formatDay(collection?.collectedAt);
  const updatedAt = formatDay(collection?.updatedAt);
  const reviewText = (
    reviewEditing ? reviewDraft : (item?.notes ?? loaded.reviewNotes)
  ).trim();

  const facts = buildMediaFacts(model);
  const relations = extras?.relations ?? [];
  const sources = extras?.sources ?? [];
  const hasDetailsContent =
    facts.length > 0 || relations.length > 0 || sources.length > 0;

  const progressSupported =
    collection !== null &&
    model !== null &&
    model.mediaType !== "music" &&
    (model.mediaType !== "game" || activeProgress !== null);

  return {
    preview,
    isPreview,
    model,
    extras,
    error,
    loading,
    item,
    collection,
    reload,
    // progress
    activeProgress,
    isCompletion,
    status,
    progressUnit,
    unitLabel,
    knownTotal,
    current,
    reachedTotal,
    canAdvance,
    showBar,
    progressPercent,
    barTone,
    readVerb,
    seenVerb,
    progressHint,
    progressSupported,
    advancing,
    progressOpen,
    setProgressOpen,
    recordAdvance,
    // review
    reviewDraft,
    setReviewDraft,
    reviewEditing,
    setReviewEditing,
    reviewText,
    savingReview,
    saveReview,
    fillReviewFromAssist,
    // ratings / preview collect
    ratingOpen,
    setRatingOpen,
    collectingPreview,
    collectPreview,
    // identity / metadata
    title,
    originalTitle,
    year,
    personalRating,
    community,
    collectedAt,
    updatedAt,
    facts,
    relations,
    sources,
    hasDetailsContent,
  };
}

export type MediaDetailState = ReturnType<typeof useMediaDetailState>;
