import { useAuthStore } from '@/stores/useAuthStore';
import { request } from './http';
import type { IdempotencyOptions } from './http';
import type {
  SettingsEnvelope,
  SettingsGrantEnvelope,
  SettingsGrantIssueInput,
  SettingsNullableGrantEnvelope,
  SettingsPatch,
} from './types';

export interface SettingsUpdateOptions extends IdempotencyOptions {
  /** Optimistic concurrency guard: map of setting key -> expected revision timestamp (or null for default). */
  expectedRevisions?: Record<string, string | null>;
  /** Optional grant identifier consumed by server on confirmed apply. */
  grantId?: string;
}

let inFlight: { identityEpoch: number; promise: Promise<SettingsEnvelope> } | null = null;

/** Drop a pending shared read (used by tests and sign-out transitions). */
export function resetSettingsRequestCache(): void {
  inFlight = null;
}

export const settingsService = {
  get(): Promise<SettingsEnvelope> {
    const identityEpoch = useAuthStore.getState().identityEpoch;
    if (inFlight?.identityEpoch === identityEpoch) return inFlight.promise;
    const promise = request<SettingsEnvelope>('/settings').finally(() => {
      if (inFlight?.promise === promise) inFlight = null;
    });
    // Only concurrent reads for the same identity share this promise; later
    // reads still reconcile with the server. Results from another account are
    // never attached to the current in-flight slot.
    inFlight = { identityEpoch, promise };
    return promise;
  },

  update(settings: SettingsPatch, options: SettingsUpdateOptions = {}): Promise<SettingsEnvelope> {
    const { expectedRevisions, grantId, ...httpOptions } = options;
    const body: {
      settings: SettingsPatch;
      expected_revisions?: Record<string, string | null>;
      grant_id?: string;
    } = { settings };
    if (expectedRevisions !== undefined) {
      body.expected_revisions = expectedRevisions;
    }
    if (grantId !== undefined) {
      body.grant_id = grantId;
    }
    return request<SettingsEnvelope>('/settings', {
      method: 'PATCH',
      body,
      ...httpOptions,
    });
  },

  issueGrant(
    input: SettingsGrantIssueInput,
    options: IdempotencyOptions = {},
  ): Promise<SettingsGrantEnvelope> {
    return request<SettingsGrantEnvelope>('/settings/grants', {
      method: 'POST',
      body: input,
      ...options,
    });
  },

  getActiveGrant(sessionId: string, cardId: string): Promise<SettingsNullableGrantEnvelope> {
    return request<SettingsNullableGrantEnvelope>('/settings/grants/active', {
      query: { session_id: sessionId, card_id: cardId },
    });
  },

  revokeGrant(
    grantId: string,
    options: IdempotencyOptions = {},
  ): Promise<SettingsGrantEnvelope> {
    return request<SettingsGrantEnvelope>(
      `/settings/grants/${encodeURIComponent(grantId)}/revoke`,
      {
        method: 'POST',
        ...options,
      },
    );
  },
};
