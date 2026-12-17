"use client";

export const IDENTITY_CHANGED_EVENT = "agent:identity-changed";

/**
 * Announces an identity change to listeners that must drop per-identity UI
 * state. Provider API keys live in the user's local browser settings and are
 * intentionally kept, matching the legacy settings behaviour.
 */
export function notifyIdentityChanged(): void {
  window.dispatchEvent(new Event(IDENTITY_CHANGED_EVENT));
}
