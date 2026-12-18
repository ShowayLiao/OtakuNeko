import { request } from './http';
import type { IdempotencyOptions } from './http';
import type { SettingsEnvelope, SettingsPatch } from './types';

export const settingsService = {
  get(): Promise<SettingsEnvelope> {
    return request<SettingsEnvelope>('/settings');
  },

  update(settings: SettingsPatch, options: IdempotencyOptions = {}): Promise<SettingsEnvelope> {
    return request<SettingsEnvelope>('/settings', {
      method: 'PATCH',
      body: { settings },
      ...options,
    });
  },
};
