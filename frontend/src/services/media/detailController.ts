/**
 * Global media detail controller.
 *
 * One controller for every entry point (poster wall, search, calendar, agent
 * recommendation) so a work is always opened in the same detail surface.
 */

import { create } from "zustand";

import type {
  MediaDetailExtras,
  MediaDisplayModel,
} from "@/services/media/displayModel";
import type { TmdbWorkDetail } from "@/services/v2/tmdb";
import type { LibraryItem } from "@/services/v2/types";

/**
 * Provider-specific payload a preview may carry in addition to the shared read
 * model. Today only TMDB needs one: `TmdbCandidatePreview` lazily loads
 * seasons/episodes from the work detail.
 */
export interface TmdbPreviewData {
  detail: TmdbWorkDetail;
}

/**
 * Read-only preview of a work that is not in the local catalog yet (e.g. a
 * Bangumi search candidate).
 *
 * It reuses the collection detail window so every entry point opens the same
 * detail surface, but it never fakes personal data: `model.collection` is null
 * and collecting the work stays an explicit action.
 */
export interface MediaDetailPreview {
  model: MediaDisplayModel;
  extras: MediaDetailExtras;
  /** Persist the remote identity into the local library (collect button). */
  collect?: () => Promise<LibraryItem>;
  /** Runs after a successful collect; the caller usually opens the real detail. */
  onCollected?: (item: LibraryItem) => void;
  /** TMDB work detail powering the per-season/episode preview section. */
  tmdb?: TmdbPreviewData;
}

interface MediaDetailState {
  /** Media id currently open in the global detail surface. */
  mediaId: string | null;
  /** Candidate preview open in the same global detail surface. */
  preview: MediaDetailPreview | null;
  openDetail: (mediaId: string) => void;
  openPreview: (preview: MediaDetailPreview) => void;
  closeDetail: () => void;
}

/** Query parameter used for deep links (`/collections?media=<id>`). */
export const MEDIA_QUERY_PARAM = "media";

export const useMediaDetailStore = create<MediaDetailState>((set) => ({
  mediaId: null,
  preview: null,
  openDetail: (mediaId: string) =>
    set({ mediaId, preview: null }),
  openPreview: (preview: MediaDetailPreview) => set({ mediaId: null, preview }),
  closeDetail: () => set({ mediaId: null, preview: null }),
}));

export function openMediaDetail(mediaId: string): void {
  useMediaDetailStore.getState().openDetail(mediaId);
}

export function openMediaPreview(preview: MediaDetailPreview): void {
  useMediaDetailStore.getState().openPreview(preview);
}

export function closeMediaDetail(): void {
  useMediaDetailStore.getState().closeDetail();
}

/** Read the deep-linked media id once, on mount. */
export function readDeepLinkedMediaId(): string | null {
  if (typeof window === "undefined") return null;
  const value = new URLSearchParams(window.location.search).get(MEDIA_QUERY_PARAM);
  return value && value.trim().length > 0 ? value.trim() : null;
}

/** Keep the address bar in sync so an open detail can be copied/shared. */
export function syncMediaQuery(mediaId: string | null): void {
  if (typeof window === "undefined") return;
  const url = new URL(window.location.href);
  if (mediaId === null) {
    if (!url.searchParams.has(MEDIA_QUERY_PARAM)) return;
    url.searchParams.delete(MEDIA_QUERY_PARAM);
  } else {
    if (url.searchParams.get(MEDIA_QUERY_PARAM) === mediaId) return;
    url.searchParams.set(MEDIA_QUERY_PARAM, mediaId);
  }
  window.history.replaceState(window.history.state, "", url.toString());
}

/** Shareable link that reopens this work's detail on the collection page. */
export function mediaDeepLink(mediaId: string): string {
  const path = `/collections?${MEDIA_QUERY_PARAM}=${encodeURIComponent(mediaId)}`;
  if (typeof window === "undefined") return path;
  return `${window.location.origin}${path}`;
}

export async function copyText(text: string): Promise<boolean> {
  if (typeof navigator === "undefined" || !navigator.clipboard) return false;
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}
