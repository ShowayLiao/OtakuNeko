"use client";

import type { AuthMode } from "@/services/v2/types";

export const IDENTITY_CHANGED_EVENT = "agent:identity-changed";

let identityMode: AuthMode | null = null;
let cloudCredentialScope: string | null = null;

/**
 * Deployment identity mode, established from `/auth/bootstrap` before auth or
 * business endpoints run. `null` means not confirmed yet.
 */
export function setIdentityMode(mode: AuthMode | null): void {
  identityMode = mode;
  if (mode !== "server_multi_user") cloudCredentialScope = null;
}

export function getIdentityMode(): AuthMode | null {
  return identityMode;
}

export function isCloudIdentityMode(): boolean {
  return identityMode === "server_multi_user";
}

/** The signed-in Cloud user whose tab-scoped BYOK storage may be used. */
export function getCloudCredentialScope(): string | null {
  return cloudCredentialScope;
}

export function setCloudCredentialScope(userId: string | null): void {
  cloudCredentialScope = identityMode === "server_multi_user" ? userId : null;
}

/**
 * Announces an identity change to listeners that must drop per-identity UI
 * state. Local-mode provider API keys stay in localStorage; listeners clear
 * Cloud BYOK credentials before announcing an identity change.
 */
export function notifyIdentityChanged(): void {
  window.dispatchEvent(new Event(IDENTITY_CHANGED_EVENT));
}
