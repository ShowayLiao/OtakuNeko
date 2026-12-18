/**
 * Shared media-library state and write operations.
 *
 * Every surface that mutates a collection entry (poster hover actions, the
 * action menu, the global detail modal) goes through this module so that:
 * - writes reuse one idempotency key per user intent;
 * - a revision conflict is surfaced instead of silently overwriting;
 * - the poster wall and an open detail modal see the same updated row without
 *   a page reload.
 */

import { create } from "zustand";

import { ApiError, idempotencyKeyFor, newIdempotencyKey } from "@/services/v2/http";
import { libraryService } from "@/services/v2/library";
import { progressService, type SetProgressRecord } from "@/services/v2/progress";
import { buildProgressRecord } from "@/services/v2/progressInput";
import type {
  EpisodicProgressRecord,
  LibraryItem,
  LibraryProgressSummary,
  LibraryStatus,
  ProgressRecord,
  ProgressView,
  ReadingProgressRecord,
} from "@/services/v2/types";
import type { MediaProgressInfo } from "@/services/media/displayModel";

export interface LibraryWriteResult {
  ok: boolean;
  item: LibraryItem | null;
  error: string | null;
  conflict: boolean;
}

interface MediaLibraryState {
  /** Rows already known to the client, keyed by media id. */
  items: Record<string, LibraryItem>;
  /** Latest progress view per media id, keyed by media id. */
  progress: Record<string, ProgressView>;
  track: (items: readonly LibraryItem[]) => void;
  apply: (item: LibraryItem) => void;
  forget: (mediaId: string) => void;
  /** Drop the cached progress view after the record was removed on the server. */
  forgetProgress: (mediaId: string) => void;
  replace: (items: readonly LibraryItem[]) => void;
  trackProgress: (view: ProgressView) => void;
}

export const useMediaLibraryStore = create<MediaLibraryState>((set) => ({
  items: {},
  progress: {},
  track: (items) =>
    set((state) => {
      const next = { ...state.items };
      for (const item of items) next[item.media_id] = item;
      return { items: next };
    }),
  apply: (item) =>
    set((state) => ({ items: { ...state.items, [item.media_id]: item } })),
  forget: (mediaId) =>
    set((state) => {
      const next = { ...state.items };
      delete next[mediaId];
      return { items: next };
    }),
  forgetProgress: (mediaId) =>
    set((state) => {
      if (!(mediaId in state.progress)) return state;
      const next = { ...state.progress };
      delete next[mediaId];
      return { progress: next };
    }),
  replace: (items) =>
    set(() => {
      const next: Record<string, LibraryItem> = {};
      for (const item of items) next[item.media_id] = item;
      return { items: next };
    }),
  trackProgress: (view) =>
    set((state) => ({ progress: { ...state.progress, [view.media_id]: view } })),
}));

/** Server row, unless a newer local write is already known. */
export function mergeLibraryItem(
  server: LibraryItem,
  overlay: LibraryItem | undefined,
): LibraryItem {
  if (!overlay || overlay.library_item_id !== server.library_item_id) return server;
  return overlay.revision >= server.revision ? overlay : server;
}

const writeKeys = new Map<string, string>();
const inFlight = new Set<string>();

function messageFor(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 409) return "收藏信息已在其他位置更新，请刷新后重试。";
    if (error.status === 404) return "作品已不在收藏中，请刷新。";
    return `操作失败（${error.code}），请稍后重试。`;
  }
  return "网络异常，结果未确认，请刷新核对。";
}

function runLibraryWrite(
  operation: string,
  mediaId: string,
  write: (idempotencyKey: string) => Promise<LibraryItem>,
): Promise<LibraryWriteResult> {
  const guard = `${operation}:${mediaId}`;
  if (inFlight.has(guard)) {
    return Promise.resolve({
      ok: false,
      item: null,
      error: "上一次操作尚未完成，请稍候。",
      conflict: false,
    });
  }
  inFlight.add(guard);
  const idempotencyKey = idempotencyKeyFor(writeKeys, guard);
  const settle = (): void => {
    inFlight.delete(guard);
  };
  return write(idempotencyKey).then(
    (item) => {
      writeKeys.delete(guard);
      settle();
      useMediaLibraryStore.getState().apply(item);
      return { ok: true, item, error: null, conflict: false };
    },
    (error: unknown) => {
      const conflict = error instanceof ApiError && error.status === 409;
      if (conflict) writeKeys.delete(guard);
      settle();
      return { ok: false, item: null, error: messageFor(error), conflict };
    },
  );
}

export function updateCollectionStatus(
  item: LibraryItem,
  status: LibraryStatus,
): Promise<LibraryWriteResult> {
  return runLibraryWrite(`status:${status}`, item.media_id, (idempotencyKey) =>
    libraryService.updateItem(
      item.library_item_id,
      { status, expected_revision: item.revision },
      { idempotencyKey },
    ),
  );
}

/** Collect a catalog work that is not in the library yet. */
export function addToCollection(
  mediaId: string,
  status: LibraryStatus,
): Promise<LibraryWriteResult> {
  return runLibraryWrite(`add:${status}`, mediaId, (idempotencyKey) =>
    libraryService.addItem({ media_id: mediaId, status }, { idempotencyKey }),
  );
}

export function updateCollectionRating(
  item: LibraryItem,
  rating: number | null,
): Promise<LibraryWriteResult> {
  if (rating !== null && (!Number.isSafeInteger(rating) || rating < 0 || rating > 10)) {
    return Promise.resolve({
      ok: false,
      item: null,
      error: "评分必须是 0–10 的整数。",
      conflict: false,
    });
  }
  return runLibraryWrite(`rating`, item.media_id, (idempotencyKey) =>
    libraryService.updateItem(
      item.library_item_id,
      { rating, expected_revision: item.revision },
      { idempotencyKey },
    ),
  );
}

export function updateCollectionReview(
  item: LibraryItem,
  notes: string,
): Promise<LibraryWriteResult> {
  return runLibraryWrite(`review`, item.media_id, (idempotencyKey) =>
    libraryService.updateItem(
      item.library_item_id,
      { notes, expected_revision: item.revision },
      { idempotencyKey },
    ),
  );
}

export function removeCollectionItem(
  item: LibraryItem,
): Promise<LibraryWriteResult> {
  const guard = `remove:${item.media_id}`;
  if (inFlight.has(guard)) {
    return Promise.resolve({
      ok: false,
      item: null,
      error: "上一次操作尚未完成，请稍候。",
      conflict: false,
    });
  }
  inFlight.add(guard);
  const idempotencyKey = idempotencyKeyFor(writeKeys, guard);
  return libraryService
    .removeItem(item.library_item_id, item.revision, { idempotencyKey })
    .then(
      () => {
        writeKeys.delete(guard);
        inFlight.delete(guard);
        useMediaLibraryStore.getState().forget(item.media_id);
        return { ok: true, item: null, error: null, conflict: false };
      },
      (error: unknown) => {
        inFlight.delete(guard);
        const conflict = error instanceof ApiError && error.status === 409;
        if (conflict) writeKeys.delete(guard);
        return { ok: false, item: null, error: messageFor(error), conflict };
      },
    );
}

/** Primary record used for "current / total": episode, then volume, then reading. */
export function primaryProgressRecord(view: ProgressView): ProgressRecord | null {
  const rank = (record: ProgressRecord): number => {
    if (record.kind === "episodic") {
      if (record.unit_kind === "episode") return 0;
      if (record.unit_kind === "volume") return 1;
      return 2;
    }
    return record.kind === "reading" ? 3 : 4;
  };
  const records = view.records;
  if (!Array.isArray(records) || records.length === 0) return null;
  return [...records].sort((left, right) => rank(left) - rank(right))[0];
}

function summaryOfRecord(record: ProgressRecord | null): LibraryProgressSummary | null {
  if (!record) return null;
  if (record.kind === "episodic") {
    return {
      kind: "episodic",
      unit_kind: record.unit_kind,
      current: record.payload.watched_count,
      total: record.payload.total_units,
    };
  }
  if (record.kind === "reading") {
    return {
      kind: "reading",
      unit_kind: record.payload.unit,
      current: record.payload.position,
      total: record.payload.total,
    };
  }
  return {
    kind: "completion",
    unit_kind: "",
    current: record.payload.completed ? 1 : 0,
    total: 1,
  };
}

/** Progress info for a detail surface, derived from the freshest view. */
export function progressInfoFromView(view: ProgressView | null): MediaProgressInfo | null {
  const summary = summaryOfRecord(view ? primaryProgressRecord(view) : null);
  if (!summary) return null;
  return { current: summary.current, total: summary.total, unit: "" };
}

/** Refresh the cached progress view for one work. */
export async function loadProgress(mediaId: string): Promise<ProgressView | null> {
  try {
    const view = await progressService.get(mediaId);
    useMediaLibraryStore.getState().trackProgress(view);
    return view;
  } catch {
    return null;
  }
}

function syncItemProgress(mediaId: string, record: ProgressRecord | null): void {
  const summary = summaryOfRecord(record);
  const store = useMediaLibraryStore.getState();
  const item = store.items[mediaId];
  if (!item || summary === null) return;
  store.apply({ ...item, progress: summary });
}

/**
 * Fold the record returned by a progress write into the cached view.
 *
 * Progress write endpoints answer with the written record, not the whole view
 * (see ProgressService in docs/compatibility/service-contracts.md), so the
 * cached view must be updated rather than replaced by the response.
 */
function trackWrittenProgress(mediaId: string, written: ProgressRecord): ProgressView {
  const store = useMediaLibraryStore.getState();
  const cached = store.progress[mediaId] ?? null;
  const records = cached ? [...cached.records] : [];
  const index = records.findIndex(
    (existing) => existing.kind === written.kind && existing.unit_kind === written.unit_kind,
  );
  if (index === -1) records.push(written);
  else records[index] = written;
  const view: ProgressView = {
    media_id: mediaId,
    records,
    unit_states: cached?.unit_states ?? [],
    episodic_episode_watched: cached?.episodic_episode_watched ?? null,
    episodic_volume_watched: cached?.episodic_volume_watched ?? null,
  };
  store.trackProgress(view);
  syncItemProgress(mediaId, primaryProgressRecord(view));
  return view;
}

export interface ProgressWriteResult {
  ok: boolean;
  error: string | null;
  view: ProgressView | null;
}

async function writeEpisodicCount(
  mediaId: string,
  record: EpisodicProgressRecord | null,
  watchedCount: number,
  totalUnits: number | null,
): Promise<ProgressWriteResult> {
  const draft = {
    kind: "episodic" as const,
    unit_kind: record?.unit_kind ?? ("episode" as const),
    watched_count: String(watchedCount),
    total_units: totalUnits === null ? "" : String(totalUnits),
  };
  let expectedRevision = record?.revision ?? 0;
  const idempotencyKey = idempotencyKeyFor(writeKeys, `progress:${mediaId}`);
  try {
    const input: SetProgressRecord = buildProgressRecord(draft, expectedRevision);
    const written = await progressService.setRecord(mediaId, input, { idempotencyKey });
    writeKeys.delete(`progress:${mediaId}`);
    const view = trackWrittenProgress(mediaId, written);
    return { ok: true, error: null, view };
  } catch (error) {
    if (error instanceof ApiError && error.status === 409 && record) {
      // Another surface advanced the record first: retry once on the current revision.
      try {
        const fresh = await progressService.get(mediaId);
        useMediaLibraryStore.getState().trackProgress(fresh);
        const freshRecord = primaryProgressRecord(fresh);
        expectedRevision = freshRecord?.revision ?? 0;
        const retried = buildProgressRecord(draft, expectedRevision);
        const written = await progressService.setRecord(mediaId, retried, {
          idempotencyKey,
        });
        writeKeys.delete(`progress:${mediaId}`);
        const view = trackWrittenProgress(mediaId, written);
        return { ok: true, error: null, view };
      } catch (retryError) {
        return { ok: false, error: messageFor(retryError), view: null };
      }
    }
    if (error instanceof ApiError) writeKeys.delete(`progress:${mediaId}`);
    return { ok: false, error: messageFor(error), view: null };
  }
}

/** Per-work `+1` chains: increments for the same work never race each other. */
const advanceChains = new Map<string, Promise<void>>();
/** Monotonic per-work intent counter; every click is its own idempotent write. */
const advanceIntents = new Map<string, number>();

async function attemptAdvance(
  mediaId: string,
  idempotencyKey: string,
  allowRetry: boolean,
): Promise<ProgressWriteResult> {
  let watchedAtAttempt = -1;
  try {
    // Always read the current revision right before writing: the queue may have
    // moved the record since this click was registered.
    const view = await progressService.get(mediaId);
    useMediaLibraryStore.getState().trackProgress(view);
    const record = primaryProgressRecord(view);
    if (!record || record.kind !== "episodic") {
      syncItemProgress(mediaId, record);
      return { ok: false, error: "该作品没有可增加的分集进度。", view };
    }
    const watched = record.payload.watched_count;
    const total = record.payload.total_units;
    if (total !== null && watched >= total) {
      syncItemProgress(mediaId, record);
      return { ok: false, error: "已到达已知总集数。", view };
    }
    watchedAtAttempt = watched;
    const draft = {
      kind: "episodic" as const,
      unit_kind: record.unit_kind,
      watched_count: String(watched + 1),
      total_units: total === null ? "" : String(total),
    };
    const written = await progressService.setRecord(
      mediaId,
      buildProgressRecord(draft, record.revision),
      { idempotencyKey },
    );
    const updated = trackWrittenProgress(mediaId, written);
    return { ok: true, error: null, view: updated };
  } catch (error) {
    if (
      allowRetry &&
      error instanceof ApiError &&
      (error.status === 409 || error.code === "request_key_reused")
    ) {
      // Conflict or a key already bound to another body: re-read server truth.
      const fresh = await loadProgress(mediaId);
      const freshRecord = fresh ? primaryProgressRecord(fresh) : null;
      if (
        freshRecord &&
        freshRecord.kind === "episodic" &&
        watchedAtAttempt >= 0 &&
        freshRecord.payload.watched_count > watchedAtAttempt
      ) {
        // This click's write landed before the error surfaced; do not add twice.
        syncItemProgress(mediaId, freshRecord);
        return { ok: true, error: null, view: fresh };
      }
      // A retry is a new write attempt with a new body, so it needs its own key.
      return attemptAdvance(mediaId, `${idempotencyKey}:r`, false);
    }
    // Reconcile the optimistic bump against server truth; never keep a local
    // increment that the server rejected.
    await loadProgress(mediaId);
    return { ok: false, error: messageFor(error), view: null };
  }
}

/**
 * `+1` on the primary episodic record. Never invents a total.
 *
 * Rapid clicks are queued per work instead of rejected, so each click records
 * exactly one unit; the card is bumped optimistically while the writes drain.
 * Distinct idempotency keys per click keep a retried write from being collapsed
 * into the previous one.
 */
export async function advanceProgress(mediaId: string): Promise<ProgressWriteResult> {
  const store = useMediaLibraryStore.getState();
  const summary = store.items[mediaId]?.progress ?? null;
  const knownTotal = summary?.total ?? null;
  if (summary && knownTotal !== null && summary.current >= knownTotal) {
    return { ok: false, error: "已到达已知总集数。", view: null };
  }

  // Optimistic bump: the bar and the number move immediately, then the server
  // response (or the failure reconcile) is authoritative.
  if (summary && (summary.unit_kind === "episode" || summary.unit_kind === "volume" || summary.unit_kind === "chapter")) {
    store.apply({
      ...store.items[mediaId],
      progress: { ...summary, current: summary.current + 1 },
    });
  }

  const intent = (advanceIntents.get(mediaId) ?? 0) + 1;
  advanceIntents.set(mediaId, intent);
  // The key must be unique per click across page loads: the server binds a key
  // to its first body, so a reused key with a new watched_count is rejected.
  const idempotencyKey = `adv:${intent}:${newIdempotencyKey()}`;

  const previous = advanceChains.get(mediaId) ?? Promise.resolve();
  let result: ProgressWriteResult = { ok: false, error: "进度更新失败，请重试。", view: null };
  const task = previous.then(async () => {
    result = await attemptAdvance(mediaId, idempotencyKey, true);
  });
  advanceChains.set(mediaId, task);
  await task;

  if (advanceChains.get(mediaId) === task) {
    advanceChains.delete(mediaId);
    advanceIntents.delete(mediaId);
  }
  return result;
}


export interface PeriodicProgressInput {
  current: number;
  total: number | null;
}

/** Absolute episodic progress from the progress editor. */
export async function setEpisodicProgress(
  mediaId: string,
  input: PeriodicProgressInput,
): Promise<ProgressWriteResult> {
  const guard = `progress:${mediaId}`;
  if (inFlight.has(guard)) {
    return { ok: false, error: "上一次操作尚未完成，请稍候。", view: null };
  }
  inFlight.add(guard);
  try {
    const view = await loadProgress(mediaId);
    const record = view ? primaryProgressRecord(view) : null;
    const episodic =
      record && record.kind === "episodic" ? (record as EpisodicProgressRecord) : null;
    return await writeEpisodicCount(mediaId, episodic, input.current, input.total);
  } finally {
    inFlight.delete(guard);
  }
}

/** Absolute reading progress (page / chapter / percent). */
export async function setReadingProgress(
  mediaId: string,
  input: { unit: ReadingProgressRecord["payload"]["unit"]; position: number; total: number | null },
): Promise<ProgressWriteResult> {
  const guard = `reading:${mediaId}`;
  if (inFlight.has(guard)) {
    return { ok: false, error: "上一次操作尚未完成，请稍候。", view: null };
  }
  inFlight.add(guard);
  try {
    const current = useMediaLibraryStore.getState().progress[mediaId] ?? (await loadProgress(mediaId));
    const record = current ? primaryProgressRecord(current) : null;
    const reading =
      record && record.kind === "reading" ? (record as ReadingProgressRecord) : null;
    const draft = {
      kind: "reading" as const,
      unit: input.unit,
      position: String(input.position),
      total: input.total === null ? "" : String(input.total),
    };
    const idempotencyKey = idempotencyKeyFor(writeKeys, `reading:${mediaId}`);
    try {
      const written = await progressService.setRecord(
        mediaId,
        buildProgressRecord(draft, reading?.revision ?? 0),
        { idempotencyKey },
      );
      writeKeys.delete(`reading:${mediaId}`);
      const view = trackWrittenProgress(mediaId, written);
      return { ok: true, error: null, view };
    } catch (error) {
      if (error instanceof ApiError) writeKeys.delete(`reading:${mediaId}`);
      return { ok: false, error: messageFor(error), view: null };
    }
  } finally {
    inFlight.delete(guard);
  }
}

/** `true` when the work can show a `current / total` style progress editor. */
export function supportsEpisodicProgress(record: ProgressRecord | null): boolean {
  return record === null || record.kind === "episodic";
}

export function supportsReadingProgress(record: ProgressRecord | null): boolean {
  return record === null || record.kind === "reading";
}
