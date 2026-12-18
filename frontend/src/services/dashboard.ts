import { libraryService } from './v2/library';

export interface DashboardStats {
  anime: number;
  books: number;
  music: number;
  games: number;
  real: number;
  total: number;
}

/** Derive the header summary from the user's paginated Library DTOs. */
export const dashboardService = {
  async getStats(): Promise<DashboardStats> {
    const counts: DashboardStats = { anime: 0, books: 0, music: 0, games: 0, real: 0, total: 0 };
    let after: string | undefined;
    const seen = new Set<string>();

    do {
      const page = await libraryService.listItems({ limit: 100, after });
      for (const item of page.items) {
        counts.total += 1;
        switch (item.media_type) {
          case 'anime':
            counts.anime += 1;
            break;
          case 'book':
            counts.books += 1;
            break;
          case 'music':
            counts.music += 1;
            break;
          case 'game':
            counts.games += 1;
            break;
          case 'movie':
          case 'tv':
            counts.real += 1;
            break;
        }
      }
      after = page.next_cursor ?? undefined;
      if (after && seen.has(after)) break;
      if (after) seen.add(after);
    } while (after);

    return counts;
  },
};
