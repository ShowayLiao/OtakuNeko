import { request } from "./http";
import type { IdempotencyOptions } from "./http";
import type { ProviderAuthView, ProviderConnectionTest } from "./providers";

/** Owner-scoped Bangumi account self-service view returned by the backend. */
export interface PersonalBangumiAccount {
  provider: "bangumi";
  source_id: string;
  source_enabled: boolean;
  oauth_available: boolean;
  oauth_hint: string | null;
  auth: ProviderAuthView;
  last_test: ProviderConnectionTest;
}

const BASE = "/bangumi/account";

/**
 * Per-user Bangumi account client for the tool detail page. It never uses the
 * local-owner provider management endpoints and never persists credentials.
 */
export const bangumiAccountService = {
  get(signal?: AbortSignal): Promise<PersonalBangumiAccount> {
    return request<PersonalBangumiAccount>(BASE, { signal });
  },

  connect(
    accessToken: string,
    options: IdempotencyOptions = {},
  ): Promise<PersonalBangumiAccount> {
    return request<PersonalBangumiAccount>(`${BASE}/connect`, {
      method: "POST",
      headers: { "x-provider-credential": accessToken.trim() },
      body: {},
      ...options,
    });
  },

  disconnect(options: IdempotencyOptions = {}): Promise<PersonalBangumiAccount> {
    return request<PersonalBangumiAccount>(`${BASE}/disconnect`, {
      method: "POST",
      body: {},
      ...options,
    });
  },

  test(options: IdempotencyOptions = {}): Promise<PersonalBangumiAccount> {
    return request<PersonalBangumiAccount>(`${BASE}/test`, {
      method: "POST",
      body: {},
      ...options,
    });
  },

  /** Start the existing per-user OAuth flow; deployment secrets never reach the browser. */
  startAuthorization(): Promise<{ authorize_url: string }> {
    return request<{ authorize_url: string }>("/auth/bangumi/start", {
      method: "POST",
      body: {},
    });
  },
};
