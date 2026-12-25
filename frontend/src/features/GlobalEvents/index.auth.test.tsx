import { act, cleanup, render, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  getEventsSnapshot: vi.fn(),
  watchApplicationEvents: vi.fn(),
  setIdentityEpoch: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => "/",
  useRouter: () => ({ push: vi.fn() }),
}));
vi.mock("@/features/ChatNavigation", () => ({
  useChatNavigation: () => ({ openSession: () => false }),
}));
vi.mock("@/features/Notifications/NotificationToastBridge", () => ({
  NotificationToastBridge: () => null,
}));
vi.mock("@/features/Notifications/notificationService", () => ({
  notificationService: { setIdentityEpoch: mocks.setIdentityEpoch },
}));
vi.mock("@/features/Notifications/chatNotificationPolicy", () => ({
  handleChatApplicationEvent: vi.fn(),
}));
vi.mock("@/services/agent/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/services/agent/client")>();
  return {
    ...actual,
    agentClient: {
      ...actual.agentClient,
      getEventsSnapshot: mocks.getEventsSnapshot,
      watchApplicationEvents: mocks.watchApplicationEvents,
    },
  };
});

import { useAuthStore } from "@/stores/useAuthStore";
import { GlobalEventsProvider } from "./index";

function watchingUntilAbort({ signal }: { signal: AbortSignal }): Promise<void> {
  return new Promise((resolve) => {
    if (signal.aborted) {
      resolve();
      return;
    }
    signal.addEventListener("abort", () => resolve(), { once: true });
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  useAuthStore.setState({
    status: "unauthenticated",
    user: null,
    identityEpoch: 0,
    error: null,
  });
  mocks.getEventsSnapshot.mockResolvedValue({
    active_runs: [],
    sessions: [],
    cursor: 1,
  });
  mocks.watchApplicationEvents.mockImplementation(watchingUntilAbort);
});

afterEach(() => {
  cleanup();
});

describe("GlobalEventsProvider auth gating", () => {
  it("does not poll or watch anonymously, subscribes after login, and aborts subscriptions on logout", async () => {
    const view = render(
      <GlobalEventsProvider>
        <div>content</div>
      </GlobalEventsProvider>,
    );
    await act(async () => {
      await Promise.resolve();
    });
    expect(mocks.getEventsSnapshot).not.toHaveBeenCalled();
    expect(mocks.watchApplicationEvents).not.toHaveBeenCalled();

    await act(async () => {
      useAuthStore.setState({ status: "authenticated", identityEpoch: 1 });
    });
    await waitFor(() => expect(mocks.getEventsSnapshot).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(mocks.watchApplicationEvents).toHaveBeenCalledTimes(1));
    const firstOptions = mocks.watchApplicationEvents.mock.calls[0][0] as {
      signal: AbortSignal;
      after: number;
    };
    expect(firstOptions.after).toBe(1);
    expect(firstOptions.signal.aborted).toBe(false);

    await act(async () => {
      useAuthStore.setState({ status: "unauthenticated", identityEpoch: 2 });
    });
    expect(firstOptions.signal.aborted).toBe(true);
    const callsAfterLogout = mocks.getEventsSnapshot.mock.calls.length;
    expect(callsAfterLogout).toBe(1);

    await act(async () => {
      useAuthStore.setState({ status: "authenticated", identityEpoch: 3 });
    });
    await waitFor(() => expect(mocks.getEventsSnapshot).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(mocks.watchApplicationEvents).toHaveBeenCalledTimes(2));
    const secondOptions = mocks.watchApplicationEvents.mock.calls[1][0] as {
      signal: AbortSignal;
    };
    expect(secondOptions.signal.aborted).toBe(false);

    view.unmount();
    expect(secondOptions.signal.aborted).toBe(true);
    expect(mocks.getEventsSnapshot).toHaveBeenCalledTimes(2);
  });
});
