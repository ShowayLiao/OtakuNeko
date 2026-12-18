import { request } from './http';
import type { IdempotencyOptions } from './http';
import type { LocalSession, LocalSetupResult, User } from './types';

/** Browser authentication uses the HttpOnly session cookie only. */
export const authService = {
  setup(displayName: string, setupSecret: string, options: IdempotencyOptions = {}): Promise<LocalSetupResult> {
    return request<LocalSetupResult>('/auth/setup', {
      method: 'POST',
      body: { display_name: displayName },
      headers: { 'X-Local-Setup-Secret': setupSecret },
      ...options,
    });
  },

  loginLocal(options: IdempotencyOptions = {}): Promise<LocalSession> {
    return request<LocalSession>('/auth/sessions/local', { method: 'POST', ...options });
  },

  me(): Promise<User> {
    return request<User>('/me');
  },

  logout(options: IdempotencyOptions = {}): Promise<void> {
    return request<void>('/auth/session', { method: 'DELETE', ...options });
  },
};
