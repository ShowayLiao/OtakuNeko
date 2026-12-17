import type { BangumiItem } from './bangumiService';

export interface ScheduleBase {
  id?: number;
  source: string;
  source_id: string;
  day_of_week: number;
  start_time: string;
  watch_day?: number;
  watch_time?: string;
  duration?: number;
  watch_type?: number;
}

export interface ScheduleWrite extends ScheduleBase {
  user_id: number;
}

export interface ScheduleUpsertList {
  items: ScheduleWrite[];
}

export interface ScheduleRead extends ScheduleBase {
  id: number;
  user_id: number;
  created_at: string;
  updated_at: string;
}

export interface ScheduleReadList {
  items: ScheduleRead[];
  total: number;
}

const removed = (): Error =>
  new Error('Legacy schedule API was removed; use the /api/v2 Calendar and Plan services.');

export async function getCollections(_params?: {
  subject_type?: number;
  status?: number;
  keyword?: string;
}): Promise<BangumiItem[]> {
  void _params;
  throw removed();
}

export function convertBangumiItemsToSchedules(_items: BangumiItem[]): ScheduleWrite[] {
  void _items;
  throw removed();
}

export async function bulkUpsertSchedules(_schedules: ScheduleWrite[]): Promise<ScheduleReadList> {
  void _schedules;
  throw removed();
}

export function convertSchedulesToBangumiItems(
  _data: unknown,
): BangumiItem[] {
  void _data;
  throw removed();
}

export async function getSchedules(): Promise<BangumiItem[]> {
  throw removed();
}

export async function deleteAllSchedules(): Promise<{ status: string; message: string }> {
  throw removed();
}
