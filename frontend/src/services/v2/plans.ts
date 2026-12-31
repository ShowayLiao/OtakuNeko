import { request } from './http';
import type { IdempotencyOptions, QueryParams } from './http';
import type { CalendarEntry, MediaPlan, MediaPlanStatus } from './types';

/** `POST /plans` 只校验 plan_kind 长度 1..64 与 payload 为 dict，无固定枚举。 */
export const WATCH_PLAN_KIND = 'watch';

export type ListPlansParams = QueryParams & {
  media_id?: string;
  status?: MediaPlanStatus;
  plan_kind?: string;
  /** YYYY-MM-DD，含端点。 */
  scheduled_from?: string;
  /** YYYY-MM-DD，含端点。 */
  scheduled_to?: string;
  limit?: number;
};

export const planService = {
  list(params: ListPlansParams = {}): Promise<MediaPlan[]> {
    return request<MediaPlan[]>('/plans', { query: params });
  },

  create(
    input: { media_id: string; plan_kind: string; payload: Record<string, unknown> },
    options: IdempotencyOptions = {},
  ): Promise<MediaPlan> {
    return request<MediaPlan>('/plans', { method: 'POST', body: input, ...options });
  },

  get(planId: string): Promise<MediaPlan> {
    return request<MediaPlan>(`/plans/${encodeURIComponent(planId)}`);
  },

  update(
    planId: string,
    patch: {
      plan_kind?: string;
      payload?: Record<string, unknown>;
      status?: MediaPlanStatus;
      expected_revision: number;
    },
    options: IdempotencyOptions = {},
  ): Promise<MediaPlan> {
    return request<MediaPlan>(`/plans/${encodeURIComponent(planId)}`, {
      method: 'PATCH',
      body: patch,
      ...options,
    });
  },

  remove(
    planId: string,
    expectedRevision: number,
    options: IdempotencyOptions = {},
  ): Promise<void> {
    return request<void>(`/plans/${encodeURIComponent(planId)}`, {
      method: 'DELETE',
      query: { expected_revision: expectedRevision },
      ...options,
    });
  },
};

export type ListCalendarEntriesParams = QueryParams & {
  starts_at: string;
  ends_at: string;
  include_proposals?: boolean;
};

export const calendarService = {
  listEntries(params: ListCalendarEntriesParams): Promise<CalendarEntry[]> {
    return request<CalendarEntry[]>('/calendar/entries', { query: params });
  },
};
