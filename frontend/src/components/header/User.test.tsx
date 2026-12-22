import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  bootstrap: vi.fn(),
  me: vi.fn(),
  logout: vi.fn(),
  getStats: vi.fn(),
  push: vi.fn(),
  loginModalProps: {} as { current?: { onLoginSuccess?: () => void } },
}));

vi.mock("next/navigation", () => ({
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
  dashboardService: { getStats: mocks.getStats },
}));

vi.mock("../Modal/LoginModal", () => ({
  default: (props: { onLoginSuccess?: () => void }) => {
    mocks.loginModalProps.current = props;
    return null;
  },
}));

vi.mock("../Modal/ImportModal", () => ({ default: () => null }));

import User from "./User";
import { IDENTITY_CHANGED_EVENT } from "@/services/agent/identity";

describe("User identity changes", () => {
  beforeEach(() => {
    vi.clearAllMocks();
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
    } finally {
      window.removeEventListener(IDENTITY_CHANGED_EVENT, onIdentityChanged);
    }
  });
});
