import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ bootstrap: vi.fn(), me: vi.fn(), logout: vi.fn() }));

vi.mock("@/services/v2/auth", () => ({
  authService: { bootstrap: mocks.bootstrap, me: mocks.me, logout: mocks.logout },
}));

import { ApiError } from "@/services/v2/http";
import { IDENTITY_CHANGED_EVENT, setIdentityMode } from "@/services/agent/identity";
import {
  API_KEYS_STORAGE_KEY,
  DEFAULT_PROVIDER_CONFIG,
  useApiStore,
} from "@/store/useApiStore";
import { useAuthStore } from "./useAuthStore";

const user = {
  user_id: "user-1",
  tenant_id: "tenant-1",
  display_name: "Tester",
  status: "active",
};

const localBootstrap = { mode: "local_single_user" as const, owner_initialized: true };

const cloudBootstrap = {
  mode: "server_multi_user" as const,
  registration_open: true,
  auth_methods: ["password"],
  password_policy: { min_length: 8, max_bytes: 128 },
  recovery_code_supported: true,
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
    mocks.bootstrap.mockReset();
    mocks.me.mockReset();
    mocks.logout.mockReset();
    mocks.bootstrap.mockResolvedValue(localBootstrap);
    setIdentityMode(null);
    useAuthStore.setState({
      status: "idle",
      user: null,
      identityMode: null,
      bootstrap: null,
      identityEpoch: 0,
      error: null,
    });
    useApiStore.setState({ config: JSON.parse(JSON.stringify(DEFAULT_PROVIDER_CONFIG)) });
    window.localStorage.clear();
    window.sessionStorage.clear();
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

  it("publishes the server-returned login user without an extra /me request", async () => {
    seedAuthenticated();
    const signedIn = {
      user_id: "user-2",
      tenant_id: "tenant-2",
      display_name: "Returned by login",
      status: "active",
    };
    const listener = vi.fn();
    const remove = countIdentityEvents(listener);
    try {
      await useAuthStore.getState().refreshAfterSignIn(signedIn);
      expect(mocks.me).not.toHaveBeenCalled();
      const state = useAuthStore.getState();
      expect(state.status).toBe("authenticated");
      expect(state.user).toEqual(signedIn);
      expect(state.identityEpoch).toBe(2);
      expect(listener).toHaveBeenCalledTimes(1);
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
    await vi.waitFor(() => expect(mocks.me).toHaveBeenCalledTimes(1));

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

describe("useAuthStore Cloud BYOK isolation", () => {
  beforeEach(() => {
    mocks.bootstrap.mockReset();
    mocks.me.mockReset();
    mocks.logout.mockReset();
    mocks.bootstrap.mockResolvedValue(localBootstrap);
    setIdentityMode(null);
    useAuthStore.setState({
      status: "idle",
      user: null,
      identityMode: null,
      bootstrap: null,
      identityEpoch: 0,
      error: null,
    });
    useApiStore.setState({ config: JSON.parse(JSON.stringify(DEFAULT_PROVIDER_CONFIG)) });
    window.localStorage.clear();
    window.sessionStorage.clear();
  });

  const cloudStorageKey = (userId: string) => `${API_KEYS_STORAGE_KEY}:${userId}`;
  const apiKeyStorageKeys = (storage: Storage) =>
    Array.from({ length: storage.length }, (_, index) => storage.key(index)).filter(
      (key): key is string => key?.startsWith(API_KEYS_STORAGE_KEY) ?? false,
    );
  const cloudSignIn = async (account = user) => {
    mocks.bootstrap.mockResolvedValue(cloudBootstrap);
    mocks.me.mockResolvedValue(account);
    await useAuthStore.getState().ensureLoaded();
    expect(useAuthStore.getState().status).toBe("authenticated");
    expect(useAuthStore.getState().identityMode).toBe("server_multi_user");
  };
  const setSecret = (provider: "openai" | "deepseek", secret: string) => {
    useApiStore.getState().setProviderConfig(provider, "apiKey", secret);
  };
  const expectCloudCredentialsCleared = () => {
    expect(useApiStore.getState().config.openai.apiKey).toBe("");
    expect(useApiStore.getState().config.deepseek.apiKey).toBe("");
    expect(window.localStorage.getItem(API_KEYS_STORAGE_KEY)).toBeNull();
    expect(apiKeyStorageKeys(window.sessionStorage)).toEqual([]);
  };

  it("clears Cloud BYOK from memory and storage on explicit logout even if the network fails", async () => {
    await cloudSignIn();
    setSecret("openai", "sk-cloud-openai");
    setSecret("deepseek", "sk-cloud-deepseek");
    expect(window.sessionStorage.getItem(cloudStorageKey(user.user_id))).toContain("sk-cloud-openai");
    expect(window.localStorage.getItem(API_KEYS_STORAGE_KEY)).toBeNull();
    // Even a stale legacy shared bucket must not survive an explicit logout.
    window.localStorage.setItem(
      API_KEYS_STORAGE_KEY,
      JSON.stringify({ state: { config: { openai: { apiKey: "sk-legacy-shared" } } }, version: 1 }),
    );
    mocks.logout.mockRejectedValue(new TypeError("Failed to fetch"));

    await expect(useAuthStore.getState().logout()).rejects.toThrow("Failed to fetch");

    expect(useAuthStore.getState().status).toBe("authenticated");
    expect(useAuthStore.getState().error).not.toBeNull();
    expectCloudCredentialsCleared();
    // A subsequent configuration write cannot silently inherit the old account.
    setSecret("openai", "sk-new-after-failed-logout");
    expect(window.localStorage.getItem(API_KEYS_STORAGE_KEY)).toBeNull();
    expect(window.sessionStorage.getItem(cloudStorageKey(user.user_id))).toBeNull();
  });

  it("clears Cloud BYOK on successful explicit logout and announces once", async () => {
    await cloudSignIn();
    setSecret("openai", "sk-cloud-openai");
    mocks.logout.mockResolvedValue(undefined);
    const listener = vi.fn();
    const remove = countIdentityEvents(listener);
    try {
      await useAuthStore.getState().logout();

      const state = useAuthStore.getState();
      expect(state.status).toBe("unauthenticated");
      expect(state.user).toBeNull();
      expect(listener).toHaveBeenCalledTimes(1);
      expectCloudCredentialsCleared();
    } finally {
      remove();
    }
  });

  it("clears Cloud BYOK on auth expiry confirmed by /me refresh", async () => {
    await cloudSignIn();
    setSecret("openai", "sk-cloud-openai");
    mocks.me.mockRejectedValue(
      new ApiError(401, "authentication_required", "GET /api/v2/me"),
    );
    const listener = vi.fn();
    const remove = countIdentityEvents(listener);
    try {
      await useAuthStore.getState().refresh();

      expect(useAuthStore.getState().status).toBe("expired");
      expect(useAuthStore.getState().user).toBeNull();
      expect(listener).toHaveBeenCalledTimes(1);
      expectCloudCredentialsCleared();
    } finally {
      remove();
    }
  });

  it("clears Cloud BYOK when handleUnauthorized confirms expiry", async () => {
    await cloudSignIn();
    setSecret("openai", "sk-cloud-openai");
    mocks.me.mockRejectedValue(
      new ApiError(401, "authentication_required", "GET /api/v2/me"),
    );
    const listener = vi.fn();
    const remove = countIdentityEvents(listener);
    try {
      await useAuthStore.getState().handleUnauthorized();

      expect(useAuthStore.getState().status).toBe("expired");
      expect(useAuthStore.getState().user).toBeNull();
      expect(listener).toHaveBeenCalledTimes(1);
      expectCloudCredentialsCleared();
    } finally {
      remove();
    }
  });

  it("never carries Cloud BYOK across an account identity change", async () => {
    await cloudSignIn();
    setSecret("openai", "sk-account-a");
    expect(window.sessionStorage.getItem(cloudStorageKey(user.user_id))).toContain("sk-account-a");
    const secondUser = { ...user, user_id: "user-2", tenant_id: "tenant-2", display_name: "Second" };
    mocks.me.mockResolvedValue(secondUser);
    const listener = vi.fn();
    const remove = countIdentityEvents(listener);
    try {
      await useAuthStore.getState().refreshAfterSignIn();

      expect(useAuthStore.getState().user).toEqual(secondUser);
      expect(listener).toHaveBeenCalledTimes(1);
      expectCloudCredentialsCleared();
      // The next account stores only its own namespaced bucket.
      setSecret("openai", "sk-account-b");
      expect(window.sessionStorage.getItem(cloudStorageKey("user-2"))).toContain("sk-account-b");
      expect(window.sessionStorage.getItem(cloudStorageKey("user-1"))).toBeNull();
      expect(window.localStorage.getItem(API_KEYS_STORAGE_KEY)).toBeNull();
    } finally {
      remove();
    }
  });

  it("restores same-tab Cloud BYOK only for the same user and prunes another account after reload", async () => {
    await cloudSignIn();
    setSecret("openai", "sk-account-a-tab");
    expect(window.sessionStorage.getItem(cloudStorageKey("user-1"))).toContain("sk-account-a-tab");

    const simulateReload = () => {
      setIdentityMode(null);
      useAuthStore.setState({
        status: "idle",
        user: null,
        identityMode: null,
        bootstrap: null,
        identityEpoch: 0,
        error: null,
      });
      useApiStore.setState({ config: JSON.parse(JSON.stringify(DEFAULT_PROVIDER_CONFIG)) });
      window.localStorage.clear();
    };

    simulateReload();
    await cloudSignIn();
    expect(useApiStore.getState().config.openai.apiKey).toBe("sk-account-a-tab");

    simulateReload();
    await cloudSignIn({ ...user, user_id: "user-2", tenant_id: "tenant-2", display_name: "Other" });
    expect(useApiStore.getState().config.openai.apiKey).toBe("");
    expect(window.sessionStorage.getItem(cloudStorageKey("user-1"))).toBeNull();
    expect(window.localStorage.getItem(API_KEYS_STORAGE_KEY)).toBeNull();
  });

  it("drops legacy shared credentials when the deployment is Cloud", async () => {
    window.localStorage.setItem(
      API_KEYS_STORAGE_KEY,
      JSON.stringify({ state: { config: { openai: { apiKey: "sk-legacy-local" } } }, version: 1 }),
    );
    mocks.bootstrap.mockResolvedValue(cloudBootstrap);
    mocks.me.mockRejectedValue(new ApiError(401, "authentication_required", "GET /api/v2/me"));

    await useAuthStore.getState().ensureLoaded();

    expect(useAuthStore.getState().identityMode).toBe("server_multi_user");
    expect(window.localStorage.getItem(API_KEYS_STORAGE_KEY)).toBeNull();
    expect(useApiStore.getState().config.openai.apiKey).toBe("");
  });

  it("keeps local BYOK in memory and localStorage after local logout", async () => {
    mocks.bootstrap.mockResolvedValue(localBootstrap);
    mocks.me.mockResolvedValue(user);
    await useAuthStore.getState().ensureLoaded();
    expect(useAuthStore.getState().identityMode).toBe("local_single_user");
    setSecret("openai", "sk-local-owner");
    expect(window.localStorage.getItem(API_KEYS_STORAGE_KEY)).toContain("sk-local-owner");
    expect(apiKeyStorageKeys(window.sessionStorage)).toEqual([]);
    mocks.logout.mockResolvedValue(undefined);

    await useAuthStore.getState().logout();

    expect(useAuthStore.getState().status).toBe("unauthenticated");
    expect(useApiStore.getState().config.openai.apiKey).toBe("sk-local-owner");
    expect(window.localStorage.getItem(API_KEYS_STORAGE_KEY)).toContain("sk-local-owner");
    expect(apiKeyStorageKeys(window.sessionStorage)).toEqual([]);
  });
});
