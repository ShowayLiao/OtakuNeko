import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactNode } from "react";

const mocks = vi.hoisted(() => ({
  logout: vi.fn(),
  refreshAfterSignIn: vi.fn(),
}));

vi.mock("next/link", () => ({
  default: ({
    children,
    ...rest
  }: { children?: ReactNode } & Record<string, unknown>) => (
    <a {...rest}>{children}</a>
  ),
}));

vi.mock("@/components/Modal/LoginModal", () => ({
  default: ({ isOpen, onClose }: { isOpen: boolean; onClose: () => void }) =>
    isOpen ? (
      <div role="dialog" data-testid="login-modal-stub">
        <button type="button" onClick={onClose}>
          关闭登录弹窗
        </button>
      </div>
    ) : null,
}));

import { useAuthStore } from "@/stores/useAuthStore";
import { useFeatureStore } from "@/stores/useFeatureStore";
import { AccountProfileSettings } from "./AccountProfileSettings";

beforeEach(() => {
  mocks.logout.mockReset();
  mocks.logout.mockResolvedValue(undefined);
  mocks.refreshAfterSignIn.mockReset();
  mocks.refreshAfterSignIn.mockResolvedValue(undefined);
  useFeatureStore.setState({ status: "idle", snapshot: null, error: null });
  useAuthStore.setState({
    status: "authenticated",
    user: {
      user_id: "user-123",
      tenant_id: "tenant-cloud",
      display_name: "Alice",
      status: "active",
    },
    identityMode: "server_multi_user",
    identityEpoch: 1,
    error: null,
    logout: mocks.logout,
    refreshAfterSignIn: mocks.refreshAfterSignIn,
  });
});

afterEach(() => {
  cleanup();
});

describe("AccountProfileSettings", () => {
  it("展示云端身份摘要与协议链接，且不包含清除数据或注销入口", () => {
    render(<AccountProfileSettings />);

    expect(screen.getByRole("heading", { name: "账号与安全" })).toBeTruthy();
    expect(screen.getByTestId("account-display-name").textContent).toBe("Alice");
    expect(screen.getByTestId("account-auth-status").textContent).toBe("已登录");
    expect(screen.getByTestId("account-deployment-mode").textContent).toBe("云端多用户模式");
    expect(screen.getByText("user-123")).toBeTruthy();
    expect(screen.getByTestId("account-legal-link").getAttribute("href")).toBe(
      "/console/settings/legal",
    );
    expect(screen.queryByText(/清除个人数据|注销账号/)).toBeNull();
  });

  it("在云端模式下打开既有认证弹窗并支持退出登录", async () => {
    render(<AccountProfileSettings />);

    fireEvent.click(screen.getByTestId("account-open-auth-flow"));
    expect(screen.getByTestId("login-modal-stub")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "关闭登录弹窗" }));
    expect(screen.queryByTestId("login-modal-stub")).toBeNull();

    fireEvent.click(screen.getByTestId("account-logout-button"));
    await waitFor(() => expect(mocks.logout).toHaveBeenCalledTimes(1));
  });

  it("在本地单用户模式下隐藏协议链接与恢复码按钮", () => {
    useAuthStore.setState({ identityMode: "local_single_user" });
    render(<AccountProfileSettings />);

    expect(screen.getByTestId("account-deployment-mode").textContent).toBe("本地单用户模式");
    expect(screen.queryByTestId("account-legal-link")).toBeNull();
    expect(screen.queryByTestId("account-open-auth-flow")).toBeNull();
    expect(screen.getByText(/本地单用户模式，无需设置云端密码或恢复码/)).toBeTruthy();
  });

  it("未登录时展示登录触发按钮", () => {
    useAuthStore.setState({ status: "unauthenticated", user: null });
    render(<AccountProfileSettings />);

    expect(screen.getByTestId("account-auth-status").textContent).toBe("未登录");
    fireEvent.click(screen.getByTestId("account-login-button"));
    expect(screen.getByTestId("login-modal-stub")).toBeTruthy();
  });
});
