import { useAuthStore } from "@/stores/useAuthStore";
import {
  LIBRARY_CONTENT_CHANGED_EVENT,
  libraryService,
} from "./v2/library";

export interface DashboardStats {
  anime: number;
  books: number;
  music: number;
  games: number;
  real: number;
  total: number;
}

interface CachedStats {
  identityEpoch: number;
  data: DashboardStats;
}

let cachedStats: CachedStats | null = null;
let inFlightStats: { identityEpoch: number; promise: Promise<DashboardStats> } | null = null;
let statsVersion = 0;
const statsInvalidatedListeners = new Set<() => void>();

function invalidateStats(): void {
  // Advance the generation before notifying consumers. Responses started
  // before this point must neither repopulate the cache nor reach a mounted
  // avatar menu as fresh data.
  statsVersion += 1;
  cachedStats = null;
  inFlightStats = null;
  for (const listener of [...statsInvalidatedListeners]) listener();
}

if (typeof window !== "undefined") {
  window.addEventListener(LIBRARY_CONTENT_CHANGED_EVENT, invalidateStats);
}

function projectStats(response: {
  total?: number;
  by_media_type?: Record<string, number>;
}): DashboardStats {
  const byType = response.by_media_type ?? {};
  const count = (key: string): number => {
    const value = Number(byType[key] ?? 0);
    return Number.isFinite(value) && value > 0 ? value : 0;
  };
  const project = {
    anime: count("anime"),
    books: count("book"),
    music: count("music"),
    games: count("game"),
    real: count("movie") + count("tv"),
  };
  return {
    ...project,
    total:
      typeof response.total === "number" && Number.isFinite(response.total)
        ? response.total
        : project.anime + project.books + project.music + project.games + project.real,
  };
}

/** Header summary backed by one owner-scoped aggregate request. */
export const dashboardService = {
  async getStats(): Promise<DashboardStats> {
    const identityEpoch = useAuthStore.getState().identityEpoch;
    if (cachedStats?.identityEpoch === identityEpoch) return cachedStats.data;
    if (inFlightStats?.identityEpoch === identityEpoch) return inFlightStats.promise;
    const requestVersion = statsVersion;
    const promise = libraryService
      .stats()
      .then((response) => {
        const data = projectStats(response);
        if (
          requestVersion === statsVersion &&
          useAuthStore.getState().identityEpoch === identityEpoch
        ) {
          cachedStats = { identityEpoch, data };
        }
        return data;
      })
      .finally(() => {
        if (inFlightStats?.promise === promise) inFlightStats = null;
      });
    inFlightStats = { identityEpoch, promise };
    return promise;
  },

  /** Monotonic invalidation generation; callers drop older in-flight results. */
  version(): number {
    return statsVersion;
  },

  /** Subscribe to content invalidation (unrelated to identity changes). */
  subscribe(listener: () => void): () => void {
    statsInvalidatedListeners.add(listener);
    return () => {
      statsInvalidatedListeners.delete(listener);
    };
  },

  invalidateStats,
};
