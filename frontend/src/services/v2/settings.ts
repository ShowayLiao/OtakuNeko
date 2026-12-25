import { useAuthStore } from '@/stores/useAuthStore';
import { request } from './http';
import type { IdempotencyOptions } from './http';
import type { SettingsEnvelope, SettingsPatch } from './types';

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

  update(settings: SettingsPatch, options: IdempotencyOptions = {}): Promise<SettingsEnvelope> {
    return request<SettingsEnvelope>('/settings', {
      method: 'PATCH',
      body: { settings },
      ...options,
    });
  },
};
