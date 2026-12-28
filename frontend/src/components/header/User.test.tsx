import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  bootstrap: vi.fn(),
  me: vi.fn(),
  logout: vi.fn(),
  getStats: vi.fn(),
  dashboardVersion: vi.fn(() => 0),
  dashboardSubscribe: vi.fn<(listener: () => void) => () => void>(() => () => undefined),
  push: vi.fn(),
  loginModalProps: {} as { current?: { onLoginSuccess?: () => void } },
}));

vi.mock("next/navigation", () => ({
  usePathname: () => "/",
  useRouter: () => ({ push: mocks.push, replace: vi.fn(), back: vi.fn() }),
}));

vi.mock("@lobehub/ui", async () => {
  const React = await import("react");
  const h = React.createElement;
  const Button = ({
    children,
    icon,
    onClick,
    disabled,
  }: {
    children?: ReactNode;
    disabled?: boolean;
    icon?: ReactNode;
    onClick?: () => void;
  }) => h("button", { disabled, onClick, type: "button" }, icon ?? null, children ?? null);
  const Flexbox = ({ children }: { children?: ReactNode }) => h("div", null, children);
  const Popover = ({
    children,
    content,
    open,
  }: {
    children?: ReactNode;
    content?: ReactNode;
    open?: boolean;
  }) => h("div", null, children, open ? content : null);
  return {
    Avatar: () => null,
    Button,
    Flexbox,
    Popover,
    Tag: ({ children }: { children?: ReactNode }) => h("span", null, children),
    toast: { error: vi.fn(), success: vi.fn() },
  };
});

vi.mock("@/services/v2/auth", () => ({
  authService: { bootstrap: mocks.bootstrap, me: mocks.me, logout: mocks.logout },
}));

vi.mock("@/services/dashboard", () => ({
  dashboardService: {
    getStats: mocks.getStats,
    version: mocks.dashboardVersion,
    subscribe: mocks.dashboardSubscribe,
  },
}));

vi.mock("../Modal/LoginModal", () => ({
  default: (props: { onLoginSuccess?: () => void }) => {
    mocks.loginModalProps.current = props;
    return null;
  },
}));

vi.mock("../Modal/ImportModal", () => ({ default: () => null }));

vi.mock("./AboutModal", () => ({
  AboutModal: ({ open }: { open: boolean }) =>
    open ? <div data-testid="about-modal">关于 NekoMeow 弹窗</div> : null,
}));

import User from "./User";
import { IDENTITY_CHANGED_EVENT } from "@/services/agent/identity";
import { useAuthStore } from "@/stores/useAuthStore";

describe("User identity changes", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    useAuthStore.setState({
      status: "idle",
      user: null,
      identityMode: null,
      bootstrap: null,
      identityEpoch: 0,
      error: null,
    });
    mocks.loginModalProps.current = undefined;
    mocks.bootstrap.mockResolvedValue({ mode: "local_single_user", owner_initialized: true });
    mocks.me.mockResolvedValue({
      user_id: "user-1",
      tenant_id: "tenant-1",
      display_name: "Tester",
      status: "active",
    });
    mocks.logout.mockResolvedValue(undefined);
    mocks.getStats.mockResolvedValue({ anime: 1, books: 2, games: 3, real: 4 });
    mocks.dashboardVersion.mockReturnValue(0);
    mocks.dashboardSubscribe.mockImplementation(() => () => undefined);
  });

  it("announces an identity change on login success outside the chat page", async () => {
    const onIdentityChanged = vi.fn();
    window.addEventListener(IDENTITY_CHANGED_EVENT, onIdentityChanged);
    try {
      render(<User />);
      await screen.findByText("Tester");

      await act(async () => mocks.loginModalProps.current?.onLoginSuccess?.());

      await waitFor(() => expect(onIdentityChanged).toHaveBeenCalledOnce());
    } finally {
      window.removeEventListener(IDENTITY_CHANGED_EVENT, onIdentityChanged);
    }
  });

  it("announces an identity change on logout outside the chat page", async () => {
    const onIdentityChanged = vi.fn();
    window.addEventListener(IDENTITY_CHANGED_EVENT, onIdentityChanged);
    try {
      render(<User />);
      await screen.findByText("Tester");

      fireEvent.click(screen.getByRole("button", { name: /Tester/ }));
      fireEvent.click(await screen.findByRole("button", { name: "退出登录" }));

      await waitFor(() => expect(mocks.logout).toHaveBeenCalledOnce());
      await waitFor(() => expect(onIdentityChanged).toHaveBeenCalledOnce());
      await waitFor(() =>
        expect(screen.queryByRole("button", { name: "退出登录" })).toBeNull(),
      );
    } finally {
      window.removeEventListener(IDENTITY_CHANGED_EVENT, onIdentityChanged);
    }
  });

  it("loads collection stats only when the avatar menu is opened and caches them for the identity", async () => {
    render(<User />);
    await screen.findByText("Tester");
    expect(mocks.getStats).not.toHaveBeenCalled();

    const trigger = screen.getByRole("button", { name: /Tester · 账户与设置/ });
    fireEvent.click(trigger);
    await waitFor(() => expect(mocks.getStats).toHaveBeenCalledTimes(1));
    fireEvent.click(trigger);
    fireEvent.click(trigger);
    expect(mocks.getStats).toHaveBeenCalledTimes(1);

    act(() => {
      useAuthStore.setState({
        status: "authenticated",
        identityEpoch: 2,
        user: {
          user_id: "user-2",
          tenant_id: "tenant-2",
          display_name: "Second",
          status: "active",
        },
      });
    });
    await waitFor(() => expect(mocks.getStats).toHaveBeenCalledTimes(2));
  });

  it("refreshes stats after content invalidation and ignores a pre-invalidation response", async () => {
    let listener: (() => void) | undefined;
    let version = 0;
    let resolveOld: ((data: Record<string, number>) => void) | undefined;
    mocks.dashboardVersion.mockImplementation(() => version);
    mocks.dashboardSubscribe.mockImplementation((next: () => void) => {
      listener = next;
      return () => undefined;
    });
    mocks.getStats
      .mockImplementationOnce(
        () =>
          new Promise<Record<string, number>>((resolve) => {
            resolveOld = resolve;
          }),
      )
      .mockResolvedValueOnce({ anime: 2, books: 0, games: 0, real: 0 });

    render(<User />);
    await screen.findByText("Tester");
    fireEvent.click(screen.getByRole("button", { name: /Tester · 账户与设置/ }));
    await waitFor(() => expect(mocks.getStats).toHaveBeenCalledTimes(1));

    // One collection was added: invalidate while the old request is pending.
    version = 1;
    act(() => listener?.());
    await waitFor(() => expect(mocks.getStats).toHaveBeenCalledTimes(2));
    await screen.findByText("2");

    // The stale response arrives later and must not repaint the old value.
    await act(async () => {
      resolveOld?.({ anime: 1, books: 0, games: 0, real: 0 });
      await Promise.resolve();
    });
    expect(screen.getByText("2")).toBeTruthy();
    expect(screen.queryByText("1")).toBeNull();
  });

  it("does not load collection stats for an anonymous visitor", async () => {
    mocks.bootstrap.mockResolvedValue({ mode: "server_multi_user", owner_initialized: true });
    mocks.me.mockRejectedValue(new Error("not used: store already unauthenticated"));
    useAuthStore.setState({ status: "unauthenticated", user: null, identityMode: "server_multi_user", identityEpoch: 0 });
    render(<User />);
    expect(await screen.findByRole("button", { name: /登录/ })).toBeTruthy();
    expect(mocks.getStats).not.toHaveBeenCalled();
  });

  it("opens the About dialog from the user menu", async () => {
    render(<User />);
    await screen.findByText("Tester");

    fireEvent.click(screen.getByRole("button", { name: /Tester · 账户与设置/ }));
    fireEvent.click(await screen.findByRole("button", { name: "关于 NekoMeow" }));
    expect(screen.getByTestId("about-modal")).toBeTruthy();
  });
});
