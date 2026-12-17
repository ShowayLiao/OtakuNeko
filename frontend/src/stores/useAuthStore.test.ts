import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ me: vi.fn(), logout: vi.fn() }));

vi.mock("@/services/v2/auth", () => ({
  authService: { me: mocks.me, logout: mocks.logout },
}));

import { ApiError } from "@/services/v2/http";
import { IDENTITY_CHANGED_EVENT } from "@/services/agent/identity";
import { useAuthStore } from "./useAuthStore";

const user = {
  user_id: "user-1",
  tenant_id: "tenant-1",
  display_name: "Tester",
  status: "active",
};

const seedAuthenticated = () => {
  useAuthStore.setState({
    status: "authenticated",
    user,
    identityEpoch: 1,
    error: null,
  });
};

const countIdentityEvents = (listener: () => void) => {
  window.addEventListener(IDENTITY_CHANGED_EVENT, listener);
  return () => window.removeEventListener(IDENTITY_CHANGED_EVENT, listener);
};

describe("useAuthStore", () => {
  beforeEach(() => {
    mocks.me.mockReset();
    mocks.logout.mockReset();
    useAuthStore.setState({ status: "idle", user: null, identityEpoch: 0, error: null });
  });

  it("establishes the initial identity without announcing a change", async () => {
    mocks.me.mockResolvedValue(user);
    const listener = vi.fn();
    const remove = countIdentityEvents(listener);

    try {
      await useAuthStore.getState().ensureLoaded();

      const state = useAuthStore.getState();
      expect(state.status).toBe("authenticated");
      expect(state.user).toEqual(user);
      expect(state.identityEpoch).toBe(1);
      expect(listener).not.toHaveBeenCalled();
    } finally {
      remove();
    }
  });

  it("announces exactly one identity change on sign-in", async () => {
    seedAuthenticated();
    mocks.me.mockResolvedValue(user);
    const listener = vi.fn();
    const remove = countIdentityEvents(listener);

    try {
      await useAuthStore.getState().refreshAfterSignIn();

      expect(listener).toHaveBeenCalledTimes(1);
      expect(useAuthStore.getState().identityEpoch).toBe(2);
    } finally {
      remove();
    }
  });

  it("clears the identity and announces once on logout", async () => {
    seedAuthenticated();
    mocks.logout.mockResolvedValue(undefined);
    const listener = vi.fn();
    const remove = countIdentityEvents(listener);

    try {
      await useAuthStore.getState().logout();

      const state = useAuthStore.getState();
      expect(state.status).toBe("unauthenticated");
      expect(state.user).toBeNull();
      expect(state.identityEpoch).toBe(2);
      expect(listener).toHaveBeenCalledTimes(1);
    } finally {
      remove();
    }
  });

  it("keeps the last known identity on a network failure", async () => {
    seedAuthenticated();
    mocks.me.mockRejectedValue(new TypeError("Failed to fetch"));

    await useAuthStore.getState().refresh();

    const state = useAuthStore.getState();
    expect(state.status).toBe("error");
    expect(state.user).toEqual(user);
    expect(state.error).not.toBeNull();
  });

  it("expires a confirmed session on 401 and announces the change", async () => {
    seedAuthenticated();
    mocks.me.mockRejectedValue(
      new ApiError(401, "authentication_required", "GET /api/v2/me"),
    );
    const listener = vi.fn();
    const remove = countIdentityEvents(listener);

    try {
      await useAuthStore.getState().refresh();

      const state = useAuthStore.getState();
      expect(state.status).toBe("expired");
      expect(state.user).toBeNull();
      expect(listener).toHaveBeenCalledTimes(1);
    } finally {
      remove();
    }
  });

  it("treats an anonymous 401 as unauthenticated without announcing", async () => {
    mocks.me.mockRejectedValue(
      new ApiError(401, "authentication_required", "GET /api/v2/me"),
    );
    const listener = vi.fn();
    const remove = countIdentityEvents(listener);

    try {
      await useAuthStore.getState().ensureLoaded();

      expect(useAuthStore.getState().status).toBe("unauthenticated");
      expect(listener).not.toHaveBeenCalled();
    } finally {
      remove();
    }
  });

  it("ignores a late 401 when the session is still valid", async () => {
    seedAuthenticated();
    mocks.me.mockResolvedValue(user);
    const listener = vi.fn();
    const remove = countIdentityEvents(listener);

    try {
      await useAuthStore.getState().handleUnauthorized();

      expect(useAuthStore.getState().status).toBe("authenticated");
      expect(useAuthStore.getState().user).toEqual(user);
      expect(listener).not.toHaveBeenCalled();
    } finally {
      remove();
    }
  });

  it("expires the session when the confirming /me also returns 401", async () => {
    seedAuthenticated();
    mocks.me.mockRejectedValue(
      new ApiError(401, "authentication_required", "GET /api/v2/me"),
    );

    await useAuthStore.getState().handleUnauthorized();

    expect(useAuthStore.getState().status).toBe("expired");
    expect(useAuthStore.getState().user).toBeNull();
  });

  it("deduplicates concurrent unauthorized handling", async () => {
    seedAuthenticated();
    let resolveMe: ((value: typeof user) => void) | undefined;
    mocks.me.mockImplementation(() => new Promise((resolve) => (resolveMe = resolve)));

    const first = useAuthStore.getState().handleUnauthorized();
    const second = useAuthStore.getState().handleUnauthorized();
    expect(mocks.me).toHaveBeenCalledTimes(1);

    resolveMe?.(user);
    await Promise.all([first, second]);
  });

  it("does not let a pre-login /me clear the session created while it was pending", async () => {
    let rejectStale: ((reason: unknown) => void) | undefined;
    mocks.me
      .mockImplementationOnce(
        () => new Promise((_resolve, reject) => (rejectStale = reject)),
      )
      .mockResolvedValueOnce(user);

    const pendingLoad = useAuthStore.getState().ensureLoaded();
    const signIn = useAuthStore.getState().refreshAfterSignIn();
    await signIn;
    expect(useAuthStore.getState().status).toBe("authenticated");

    rejectStale?.(
      new ApiError(401, "authentication_required", "GET /api/v2/me"),
    );
    await pendingLoad;

    const state = useAuthStore.getState();
    expect(state.status).toBe("authenticated");
    expect(state.user).toEqual(user);
    expect(state.identityEpoch).toBe(1);
  });

  it("ignores an unauthorized confirmation from before a sign-in", async () => {
    seedAuthenticated();
    let rejectStale: ((reason: unknown) => void) | undefined;
    mocks.me
      .mockImplementationOnce(
        () => new Promise((_resolve, reject) => (rejectStale = reject)),
      )
      .mockResolvedValueOnce(user);

    const pending = useAuthStore.getState().handleUnauthorized();
    await useAuthStore.getState().refreshAfterSignIn();
    expect(useAuthStore.getState().identityEpoch).toBe(2);

    rejectStale?.(
      new ApiError(401, "authentication_required", "GET /api/v2/me"),
    );
    await pending;

    const state = useAuthStore.getState();
    expect(state.status).toBe("authenticated");
    expect(state.user).toEqual(user);
    expect(state.identityEpoch).toBe(2);
  });
});
