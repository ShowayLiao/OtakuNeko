import type { ReactNode } from "react";
import { act, render, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  connectionStart: vi.fn(),
  connectionStop: vi.fn(),
  connectionSubscribe: vi.fn(),
  authEnsureLoaded: vi.fn(),
  authRefresh: vi.fn(),
  authHandleUnauthorized: vi.fn(),
  authSubscribe: vi.fn(),
  authState: {
    identityMode: "server_multi_user" as "server_multi_user" | "local_single_user",
    user: { user_id: "u1" } as { user_id: string } | null,
  },
  featureLoad: vi.fn(),
  featureRefresh: vi.fn(),
  featureReset: vi.fn(),
  featureMarkStale: vi.fn(),
  trialLoad: vi.fn(),
  trialRefresh: vi.fn(),
  trialReset: vi.fn(),
  resetSettingsRequestCache: vi.fn(),
  invalidateStats: vi.fn(),
}));

vi.mock("next/navigation", () => ({ usePathname: () => "/settings" }));
vi.mock("@/features/Sidebar", () => ({
  DesktopSidebar: () => <nav data-testid="desktop-sidebar" />,
}));
vi.mock("@/features/ChatNavigation", () => ({
  ChatNavigationProvider: ({ children }: { children: ReactNode }) => <>{children}</>,
}));
vi.mock("@/features/GlobalEvents", () => ({
  GlobalEventsProvider: ({ children }: { children: ReactNode }) => <>{children}</>,
}));
vi.mock("@/features/MobileNavigation", () => ({
  MobileNavigationProvider: ({ children }: { children: ReactNode }) => <>{children}</>,
}));
vi.mock("@lobehub/ui", () => ({ ToastHost: () => null }));
vi.mock("@/components/media/MediaDetailHost", () => ({ MediaDetailHost: () => null }));
vi.mock("@/features/Onboarding/OnboardingChecklist", () => ({
  OnboardingChecklist: () => null,
}));
vi.mock("antd", () => ({ theme: { useToken: () => ({ token: {} }) } }));
vi.mock("@/services/v2/settings", () => ({
  resetSettingsRequestCache: mocks.resetSettingsRequestCache,
}));
vi.mock("@/services/dashboard", () => ({
  dashboardService: { invalidateStats: mocks.invalidateStats },
}));
vi.mock("@/stores/useAuthStore", () => {
  const useAuthStore = Object.assign(
    (selector: (state: typeof mocks.authState) => unknown) => selector(mocks.authState),
    {
      getState: () => ({
        ensureLoaded: mocks.authEnsureLoaded,
        refresh: mocks.authRefresh,
        handleUnauthorized: mocks.authHandleUnauthorized,
        identityMode: mocks.authState.identityMode,
      }),
      subscribe: mocks.authSubscribe,
    },
  );
  return { useAuthStore };
});
vi.mock("@/stores/useConnectionStore", () => ({
  useConnectionStore: {
    getState: () => ({ start: mocks.connectionStart, stop: mocks.connectionStop }),
    subscribe: mocks.connectionSubscribe,
  },
}));
vi.mock("@/stores/useFeatureStore", () => ({
  useFeatureStore: {
    getState: () => ({
      load: mocks.featureLoad,
      refresh: mocks.featureRefresh,
      reset: mocks.featureReset,
      markStale: mocks.featureMarkStale,
    }),
  },
}));
vi.mock("@/stores/useTrialStore", () => ({
  useTrialStore: {
    getState: () => ({
      load: mocks.trialLoad,
      refresh: mocks.trialRefresh,
      reset: mocks.trialReset,
    }),
  },
}));

import { UNAUTHORIZED_EVENT } from "@/services/v2/http";

import { APPLayout } from "./APPLayout";

type ConnectionSnapshot = { eventSeq: number; event: string };
type ConnectionListener = (
  state: ConnectionSnapshot,
  previous: ConnectionSnapshot,
) => void;

describe("APPLayout lifecycle", () => {
  let connectionListener: ConnectionListener | undefined;

  beforeEach(() => {
    vi.clearAllMocks();
    mocks.authState.identityMode = "server_multi_user";
    mocks.authState.user = { user_id: "u1" };
    mocks.authEnsureLoaded.mockResolvedValue(undefined);
    mocks.authRefresh.mockResolvedValue(undefined);
    mocks.featureLoad.mockResolvedValue(undefined);
    mocks.trialLoad.mockResolvedValue(undefined);
    connectionListener = undefined;
    mocks.connectionSubscribe.mockImplementation((listener: ConnectionListener) => {
      connectionListener = listener;
      return () => {};
    });
    mocks.authSubscribe.mockReturnValue(() => {});
  });

  it("re-confirms identity when the backend connection recovers", async () => {
    render(<APPLayout>content</APPLayout>);

    expect(mocks.connectionStart).toHaveBeenCalledTimes(1);
    expect(mocks.authEnsureLoaded).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(mocks.featureLoad).toHaveBeenCalledTimes(1));

    await act(async () => {
      connectionListener?.(
        { eventSeq: 2, event: "reconnected" },
        { eventSeq: 1, event: "disconnected" },
      );
    });

    await waitFor(() => expect(mocks.featureRefresh).toHaveBeenCalledTimes(1));
    expect(mocks.authRefresh).toHaveBeenCalledTimes(1);
    expect(mocks.authRefresh.mock.invocationCallOrder[0]).toBeLessThan(
      mocks.featureRefresh.mock.invocationCallOrder[0],
    );
  });

  it("loads identity (and its bootstrap mode) before requesting capability endpoints", async () => {
    let resolveAuth: (() => void) | undefined;
    mocks.authEnsureLoaded.mockImplementationOnce(
      () => new Promise<void>((resolve) => (resolveAuth = resolve)),
    );

    render(<APPLayout>content</APPLayout>);

    expect(mocks.authEnsureLoaded).toHaveBeenCalledTimes(1);
    expect(mocks.featureLoad).not.toHaveBeenCalled();

    await act(async () => {
      resolveAuth?.();
    });
    await waitFor(() => expect(mocks.featureLoad).toHaveBeenCalledTimes(1));
    expect(mocks.authEnsureLoaded.mock.invocationCallOrder[0]).toBeLessThan(
      mocks.featureLoad.mock.invocationCallOrder[0],
    );
  });

  it("forwards application-level 401 events to the auth store", () => {
    render(<APPLayout>content</APPLayout>);

    act(() => {
      window.dispatchEvent(new Event(UNAUTHORIZED_EVENT));
    });

    expect(mocks.authHandleUnauthorized).toHaveBeenCalledTimes(1);
  });

  it("hides DesktopSidebar for unauthenticated Cloud guests and keeps it in local or signed-in states", () => {
    mocks.authState.identityMode = "server_multi_user";
    mocks.authState.user = null;
    const { queryByTestId, rerender } = render(<APPLayout>content</APPLayout>);
    expect(queryByTestId("desktop-sidebar")).toBeNull();

    mocks.authState.user = { user_id: "u1" };
    rerender(<APPLayout>content</APPLayout>);
    expect(queryByTestId("desktop-sidebar")).toBeTruthy();

    mocks.authState.identityMode = "local_single_user";
    mocks.authState.user = null;
    rerender(<APPLayout>content</APPLayout>);
    expect(queryByTestId("desktop-sidebar")).toBeTruthy();
  });

  it("clears settings and dashboard caches when identityEpoch changes", () => {
    let authListener: ((state: { identityEpoch: number }, previous: { identityEpoch: number }) => void) | undefined;
    mocks.authSubscribe.mockImplementation((listener) => {
      authListener = listener;
      return () => {};
    });
    render(<APPLayout>content</APPLayout>);

    act(() => {
      authListener?.({ identityEpoch: 2 }, { identityEpoch: 1 });
    });
    expect(mocks.resetSettingsRequestCache).toHaveBeenCalledTimes(1);
    expect(mocks.invalidateStats).toHaveBeenCalledTimes(1);
  });
});
