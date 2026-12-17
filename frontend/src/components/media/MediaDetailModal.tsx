"use client";

import { Button, Empty, Modal, Skeleton } from "antd";
import { useRef, useState } from "react";

import { MediaProgressDialog } from "@/components/media/MediaProgressDialog";
import { MediaRatingDialog } from "@/components/media/MediaRatingDialog";
import {
  openMediaDetail,
  type MediaDetailPreview,
} from "@/services/media/detailController";

import { MediaDetailDetailsPanel } from "./MediaDetailDetailsPanel";
import { MediaDetailHeader } from "./MediaDetailHeader";
import { MediaDetailOverviewPanel } from "./MediaDetailOverviewPanel";
import { MEDIA_DETAIL_TABS, type DetailTab } from "./mediaDetailPrimitives";
import { useMediaDetailState } from "./useMediaDetailState";

export interface MediaDetailModalProps {
  mediaId: string | null;
  /** Candidate preview rendered in the same window; takes precedence over `mediaId`. */
  preview?: MediaDetailPreview | null;
  onClose: () => void;
}

/**
 * One global detail surface for collections, search, calendar and agent
 * recommendations.
 *
 * Information architecture (P1): the top block owns identity + the actions used
 * most often; below it「概览」holds summary → progress → review → AI shortcuts →
 * collected dates, and「详细资料」only holds low-frequency metadata. Both panels
 * stay mounted (hidden) so drafts and edit state survive tab switches.
 */
export function MediaDetailModal({
  mediaId,
  preview,
  onClose,
}: MediaDetailModalProps) {
  const previewToken = preview ?? null;
  // Keep the active tab bound to the preview object. When a new preview opens,
  // the derived tab falls back to「概览」without a synchronous setState effect.
  const [tabState, setTabState] = useState<{
    preview: MediaDetailPreview | null;
    tab: DetailTab;
  }>({ preview: previewToken, tab: "overview" });
  const activeTab =
    tabState.preview === previewToken ? tabState.tab : "overview";
  const tabRefs = useRef<Record<DetailTab, HTMLButtonElement | null>>({
    overview: null,
    details: null,
  });
  const state = useMediaDetailState({
    mediaId,
    preview,
    onResetTab: () =>
      setTabState({ preview: previewToken, tab: "overview" }),
  });

  const setActiveTab = (tab: DetailTab) =>
    setTabState({ preview: previewToken, tab });
  const switchTab = (tab: DetailTab) => setActiveTab(tab);

  const handleTabKeyDown = (
    event: React.KeyboardEvent<HTMLButtonElement>,
    tab: DetailTab,
  ) => {
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    event.preventDefault();
    const next: DetailTab = tab === "overview" ? "details" : "overview";
    setActiveTab(next);
    // Focus follows selection, as expected for a tab list.
    requestAnimationFrame(() => tabRefs.current[next]?.focus());
  };

  const openRelation = (relationMediaId: string) => {
    switchTab("overview");
    openMediaDetail(relationMediaId);
  };

  const { isPreview, loading, error, model, reload } = state;

  return (
    <Modal
      open={mediaId !== null || isPreview}
      onCancel={onClose}
      footer={null}
      width={860}
      centered
      destroyOnHidden
      className="media-detail-modal"
      // The preview is opened from a search dialog; keep it above that dialog.
      zIndex={isPreview ? 1200 : undefined}
      styles={{ body: { maxHeight: "85vh", overflowY: "auto" } }}
    >
      {loading ? (
        <div style={{ padding: 16 }}>
          <Skeleton
            active
            avatar={{ size: 140, shape: "square" }}
            paragraph={{ rows: 8 }}
          />
        </div>
      ) : error ? (
        <Empty description={error} style={{ padding: 32 }}>
          <div style={{ display: "flex", gap: 8, justifyContent: "center" }}>
            <Button onClick={reload}>重试</Button>
            <Button onClick={onClose}>关闭</Button>
          </div>
        </Empty>
      ) : model ? (
        <div
          className="media-detail"
          data-testid={isPreview ? "bangumi-candidate-detail" : undefined}
        >
          <MediaDetailHeader state={state} onClose={onClose} />

          <div
            className="media-detail__tabs"
            role="tablist"
            aria-label="作品详情"
          >
            {MEDIA_DETAIL_TABS.map((tab) => (
              <button
                key={tab.id}
                ref={(node) => {
                  tabRefs.current[tab.id] = node;
                }}
                type="button"
                role="tab"
                id={`media-detail-tab-${tab.id}`}
                className="media-detail__tab"
                aria-selected={activeTab === tab.id}
                aria-controls={`media-detail-panel-${tab.id}`}
                tabIndex={activeTab === tab.id ? 0 : -1}
                onClick={() => switchTab(tab.id)}
                onKeyDown={(event) => handleTabKeyDown(event, tab.id)}
              >
                {tab.label}
              </button>
            ))}
          </div>

          <MediaDetailOverviewPanel
            state={state}
            active={activeTab === "overview"}
          />
          <MediaDetailDetailsPanel
            state={state}
            active={activeTab === "details"}
            onOpenRelation={openRelation}
          />
        </div>
      ) : null}

      {model && !isPreview ? (
        <>
          <MediaRatingDialog
            open={state.ratingOpen}
            media={model}
            onClose={() => state.setRatingOpen(false)}
          />
          <MediaProgressDialog
            open={state.progressOpen}
            media={model}
            onClose={() => state.setProgressOpen(false)}
          />
        </>
      ) : null}
    </Modal>
  );
}
