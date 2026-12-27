/**
 * Application identity (local-owner session) as a shared store.
 *
 * This is the single source of truth for "who is the current application user".
 * Network failures never log the user out: only a confirmed 401 invalidates the
 * identity.  Third-party provider authorization is a different concern and never
 * flows through this store.
 */

import { create } from "zustand";

import {
  getIdentityMode,
  isCloudIdentityMode,
  notifyIdentityChanged,
  setIdentityMode,
} from "@/services/agent/identity";
import { authService } from "@/services/v2/auth";
import { ApiError } from "@/services/v2/http";
import type { AuthBootstrap, AuthMode, User } from "@/services/v2/types";
import {
  activateCloudModelCredentials,
  clearCloudModelCredentials,
  enterCloudModelCredentialMode,
} from "@/store/useApiStore";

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
  /** Deployment mode confirmed by `/auth/bootstrap`; null until known. */
  identityMode: AuthMode | null;
  bootstrap: AuthBootstrap | null;
  /**
   * Increases whenever the effective application identity changes (login,
   * logout, expiry).  Capability snapshots key on it, so a snapshot created for
   * one identity is never inherited by another.
   */
  identityEpoch: number;
  error: string | null;
  /** Fetch `/auth/bootstrap` once and publish the deployment mode. */
  ensureBootstrap: () => Promise<AuthBootstrap>;
  /** Publish a bootstrap result (e.g. also fetched by the login modal). */
  applyBootstrap: (bootstrap: AuthBootstrap) => void;
  /** Load the identity once; repeated calls share the in-flight request. */
  ensureLoaded: () => Promise<void>;
  /** Force a fresh `/me` check (reconnect, manual retry). */
  refresh: () => Promise<void>;
  /**
   * Called after the login modal created a session: always publishes the change.
   * Cloud login/register already returned the authoritative user, so passing it
   * avoids a redundant /me round trip while still invalidating older loads.
   */
  refreshAfterSignIn: (signedInUser?: User) => Promise<void>;
  logout: () => Promise<void>;
  /**
   * Drop client-side identity state immediately after the server has already
   * deleted the account and cleared its session cookie.
   */
  clearLocalSessionAfterDeletion: () => void;
  /** Confirm a business-API 401 and expire the session if it is really invalid. */
  handleUnauthorized: () => Promise<void>;
}

let generation = 0;
let inFlight: Promise<void> | null = null;
let unauthorizedInFlight: Promise<void> | null = null;
let bootstrapInFlight: Promise<AuthBootstrap> | null = null;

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
  /** Server-returned user from a just-completed Cloud login/registration. */
  signedInUser?: User;
}

export const useAuthStore = create<AuthStore>((set, get) => {
  const cloudIdentity = (): boolean =>
    isCloudIdentityMode() || get().identityMode === "server_multi_user";

  const runLoad = async (options: LoadOptions = {}): Promise<void> => {
    const requestGeneration = ++generation;
    const previous = get();
    const wasIdle = previous.status === "idle";
    set({ status: wasIdle ? "checking" : previous.status, error: null });

    try {
      await get().ensureBootstrap();
      const user = options.signedInUser ?? (await authService.me());
      if (requestGeneration !== generation) return;

      const current = get();
      const previousUserId = current.user?.user_id ?? null;
      const identityChanged =
        options.announceSignIn === true ||
        current.user?.user_id !== user.user_id ||
        current.status !== "authenticated";
      if (isCloudIdentityMode()) {
        // A different account must never inherit the previous account's BYOK.
        if (previousUserId !== null && previousUserId !== user.user_id) {
          clearCloudModelCredentials();
        }
        await activateCloudModelCredentials(user.user_id);
        if (requestGeneration !== generation) return;
      }
      const latest = get();
      set({
        status: "authenticated",
        user,
        error: null,
        identityEpoch: latest.identityEpoch + (identityChanged ? 1 : 0),
      });
      // Initial identity establishment must not look like a switch: chat and
      // other subscribers already initialize on mount.
      if (identityChanged && !wasIdle) notifyIdentityChanged();
    } catch (error) {
      if (requestGeneration !== generation) return;
      if (error instanceof ApiError && error.status === 401) {
        const current = get();
        const wasAuthenticated = current.status === "authenticated" || current.user !== null;
        if (wasAuthenticated && cloudIdentity()) clearCloudModelCredentials();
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
    identityMode: null,
    bootstrap: null,
    identityEpoch: 0,
    error: null,

    applyBootstrap: (bootstrap) => {
      const previousMode = get().identityMode;
      if (previousMode !== bootstrap.mode) {
        setIdentityMode(bootstrap.mode);
        if (bootstrap.mode === "server_multi_user") {
          // Entering Cloud drops legacy shared/local BYOK and in-memory keys.
          enterCloudModelCredentialMode();
        } else if (previousMode === "server_multi_user") {
          clearCloudModelCredentials();
        }
      } else if (getIdentityMode() !== bootstrap.mode) {
        setIdentityMode(bootstrap.mode);
      }
      set({ bootstrap, identityMode: bootstrap.mode, error: null });
    },

    ensureBootstrap: () => {
      const cached = get().bootstrap;
      if (cached !== null) return Promise.resolve(cached);
      if (bootstrapInFlight) return bootstrapInFlight;
      const pending = (async () => {
        try {
          const bootstrap = await authService.bootstrap();
          get().applyBootstrap(bootstrap);
          return bootstrap;
        } finally {
          bootstrapInFlight = null;
        }
      })();
      bootstrapInFlight = pending;
      return pending;
    },

    ensureLoaded: () => {
      const status = get().status;
      if (status !== "idle" && status !== "error") return Promise.resolve();
      return load();
    },

    refresh: () => load(),

    refreshAfterSignIn: (signedInUser?: User) =>
      load({
        announceSignIn: true,
        force: true,
        ...(signedInUser ? { signedInUser } : {}),
      }),

    logout: async () => {
      const requestGeneration = ++generation;
      // Explicit logout must drop Cloud BYOK even when the network call fails.
      if (cloudIdentity()) clearCloudModelCredentials();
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

    clearLocalSessionAfterDeletion: () => {
      // Advance generation so any in-flight /me load cannot resurrect the deleted account.
      generation += 1;
      inFlight = null;
      if (cloudIdentity()) clearCloudModelCredentials();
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
          await get().ensureBootstrap();
          // A confirmed-valid session means the 401 came from a stale request of
          // an older identity; keep the current session untouched.
          await authService.me();
        } catch (error) {
          if (error instanceof ApiError && error.status === 401) {
            const current = get();
            if (current.identityEpoch !== identityEpochAtStart) return;
            if (current.status === "authenticated" || current.user !== null) {
              if (cloudIdentity()) clearCloudModelCredentials();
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
