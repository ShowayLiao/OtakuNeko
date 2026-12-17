/**
 * Application identity (local-owner session) as a shared store.
 *
 * This is the single source of truth for "who is the current application user".
 * Network failures never log the user out: only a confirmed 401 invalidates the
 * identity.  Third-party provider authorization is a different concern and never
 * flows through this store.
 */

import { create } from "zustand";

import { notifyIdentityChanged } from "@/services/agent/identity";
import { authService } from "@/services/v2/auth";
import { ApiError } from "@/services/v2/http";
import type { User } from "@/services/v2/types";

export type AuthStatus =
  | "idle"
  | "checking"
  | "authenticated"
  | "unauthenticated"
  | "expired"
  | "error";

export interface AuthStore {
  status: AuthStatus;
  user: User | null;
  /**
   * Increases whenever the effective application identity changes (login,
   * logout, expiry).  Capability snapshots key on it, so a snapshot created for
   * one identity is never inherited by another.
   */
  identityEpoch: number;
  error: string | null;
  /** Load the identity once; repeated calls share the in-flight request. */
  ensureLoaded: () => Promise<void>;
  /** Force a fresh `/me` check (reconnect, manual retry). */
  refresh: () => Promise<void>;
  /** Called after the login modal created a session: always publishes the change. */
  refreshAfterSignIn: () => Promise<void>;
  logout: () => Promise<void>;
  /** Confirm a business-API 401 and expire the session if it is really invalid. */
  handleUnauthorized: () => Promise<void>;
}

let generation = 0;
let inFlight: Promise<void> | null = null;
let unauthorizedInFlight: Promise<void> | null = null;

const errorMessage = (error: unknown): string =>
  error instanceof Error ? error.message : "身份状态确认失败";

interface LoadOptions {
  /** Publish an identity-change event even when the user id is unchanged (sign-in). */
  announceSignIn?: boolean;
  /**
   * Start a new request even when an older one is still in flight. Sign-in uses
   * this so a pre-login `/me` that is still pending can never win the race and
   * clear the freshly created session.
   */
  force?: boolean;
}

export const useAuthStore = create<AuthStore>((set, get) => {
  const runLoad = async (options: LoadOptions = {}): Promise<void> => {
    const requestGeneration = ++generation;
    const previous = get();
    const wasIdle = previous.status === "idle";
    set({ status: wasIdle ? "checking" : previous.status, error: null });

    try {
      const user = await authService.me();
      if (requestGeneration !== generation) return;

      const current = get();
      const identityChanged =
        options.announceSignIn === true ||
        current.user?.user_id !== user.user_id ||
        current.status !== "authenticated";
      set({
        status: "authenticated",
        user,
        error: null,
        identityEpoch: current.identityEpoch + (identityChanged ? 1 : 0),
      });
      // Initial identity establishment must not look like a switch: chat and
      // other subscribers already initialize on mount.
      if (identityChanged && !wasIdle) notifyIdentityChanged();
    } catch (error) {
      if (requestGeneration !== generation) return;
      if (error instanceof ApiError && error.status === 401) {
        const current = get();
        const wasAuthenticated = current.status === "authenticated" || current.user !== null;
        set({
          status: wasAuthenticated ? "expired" : "unauthenticated",
          user: null,
          error: null,
          identityEpoch: current.identityEpoch + 1,
        });
        if (wasAuthenticated) notifyIdentityChanged();
        return;
      }
      // Transport/5xx failures leave the last known identity untouched.
      set({ status: "error", error: errorMessage(error) });
    } finally {
      if (requestGeneration === generation) inFlight = null;
    }
  };

  const load = (options?: LoadOptions): Promise<void> => {
    if (inFlight && options?.force !== true) return inFlight;
    const pending = runLoad(options);
    inFlight = pending;
    return pending;
  };

  return {
    status: "idle",
    user: null,
    identityEpoch: 0,
    error: null,

    ensureLoaded: () => {
      const status = get().status;
      if (status !== "idle" && status !== "error") return Promise.resolve();
      return load();
    },

    refresh: () => load(),

    refreshAfterSignIn: () => load({ announceSignIn: true, force: true }),

    logout: async () => {
      const requestGeneration = ++generation;
      try {
        await authService.logout();
      } catch (error) {
        if (requestGeneration === generation) set({ error: errorMessage(error) });
        throw error;
      }
      if (requestGeneration !== generation) return;
      const current = get();
      set({
        status: "unauthenticated",
        user: null,
        error: null,
        identityEpoch: current.identityEpoch + 1,
      });
      notifyIdentityChanged();
    },

    handleUnauthorized: () => {
      if (unauthorizedInFlight) return unauthorizedInFlight;
      // Capture the identity generation this confirmation belongs to. A login or
      // logout that lands while `/me` is in flight owns the new identity, so a
      // late 401 from the old request must not expire it.
      const identityEpochAtStart = get().identityEpoch;
      const pending = (async () => {
        try {
          // A confirmed-valid session means the 401 came from a stale request of
          // an older identity; keep the current session untouched.
          await authService.me();
        } catch (error) {
          if (error instanceof ApiError && error.status === 401) {
            const current = get();
            if (current.identityEpoch !== identityEpochAtStart) return;
            if (current.status === "authenticated" || current.user !== null) {
              set({
                status: "expired",
                user: null,
                error: null,
                identityEpoch: current.identityEpoch + 1,
              });
              notifyIdentityChanged();
            }
          }
        } finally {
          unauthorizedInFlight = null;
        }
      })();
      unauthorizedInFlight = pending;
      return pending;
    },
  };
});
