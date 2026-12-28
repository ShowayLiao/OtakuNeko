import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ConfigProvider, message } from "antd";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactNode } from "react";

const mocks = vi.hoisted(() => ({
  logout: vi.fn(),
  refreshAfterSignIn: vi.fn(),
  replace: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: mocks.replace }),
}));

vi.mock("next/link", () => ({
  default: ({
    children,
    ...rest
  }: { children?: ReactNode } & Record<string, unknown>) => (
    <a {...rest}>{children}</a>
  ),
}));

vi.mock("./AccountLifecycleModal", () => ({
  AccountLifecycleModal: ({
    open,
    mode,
    onClose,
    onAccountDeleted,
  }: {
    open: boolean;
    mode: string;
    onClose: () => void;
    onAccountDeleted?: () => void;
  }) =>
    open ? (
      <div role="dialog" data-testid="lifecycle-modal-stub" data-mode={mode}>
        <button type="button" onClick={onClose}>
          关闭生命周期弹窗
        </button>
        <button type="button" onClick={() => onAccountDeleted?.()}>
          模拟注销完成
        </button>
      </div>
    ) : null,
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

let messageSuccessSpy: ReturnType<typeof vi.spyOn>;
let messageErrorSpy: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  mocks.logout.mockReset();
  mocks.logout.mockResolvedValue(undefined);
  mocks.refreshAfterSignIn.mockReset();
  mocks.refreshAfterSignIn.mockResolvedValue(undefined);
  mocks.replace.mockReset();
  // Prevent antd static message from spawning a detached React 19 root on
  // document.body whose setImmediate work can outlive jsdom teardown.
  messageSuccessSpy = vi
    .spyOn(message, "success")
    .mockImplementation((() => () => {}) as unknown as typeof message.success);
  messageErrorSpy = vi
    .spyOn(message, "error")
    .mockImplementation((() => () => {}) as unknown as typeof message.error);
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

afterEach(async () => {
  await act(async () => {
    await Promise.resolve();
  });
  cleanup();
  messageSuccessSpy.mockRestore();
  messageErrorSpy.mockRestore();
});

function renderAccountProfile() {
  // Disable antd Button Wave portals in jsdom so clicks never schedule detached
  // React 19 createRoot / setImmediate work after jsdom tears down window.
  return render(
    <ConfigProvider wave={{ disabled: true }}>
      <AccountProfileSettings />
    </ConfigProvider>,
  );
}

describe("AccountProfileSettings", () => {
  it("顶部展示用户名与已登录状态，不展示身份摘要卡片或内部标识，保留协议与生命周期入口", () => {
    renderAccountProfile();

    expect(screen.getByRole("heading", { name: "账号与安全" })).toBeTruthy();
    expect(screen.getByTestId("account-display-name").textContent).toBe("Alice");
    expect(screen.getByTestId("account-auth-status").textContent).toBe("已登录");
    expect(screen.queryByTestId("account-deployment-mode")).toBeNull();
    const pageText = screen.getByTestId("account-profile-settings").textContent ?? "";
    expect(pageText).not.toContain("身份摘要");
    expect(pageText).not.toContain("账号标识");
    expect(pageText).not.toContain("所属空间");
    expect(pageText).not.toContain("user-123");
    expect(pageText).not.toContain("tenant-cloud");
    expect(screen.getByTestId("account-legal-link").getAttribute("href")).toBe(
      "/console/settings/legal",
    );
    expect(screen.getByTestId("account-open-clear-data")).toBeTruthy();
    expect(screen.getByTestId("account-open-delete")).toBeTruthy();
  });

  it("在云端模式下打开清除数据与注销弹窗，并在注销完成后跳转到访客首页", () => {
    renderAccountProfile();

    fireEvent.click(screen.getByTestId("account-open-clear-data"));
    expect(screen.getByTestId("lifecycle-modal-stub").getAttribute("data-mode")).toBe(
      "clear_data",
    );
    fireEvent.click(screen.getByRole("button", { name: "关闭生命周期弹窗" }));
    expect(screen.queryByTestId("lifecycle-modal-stub")).toBeNull();

    fireEvent.click(screen.getByTestId("account-open-delete"));
    expect(screen.getByTestId("lifecycle-modal-stub").getAttribute("data-mode")).toBe(
      "delete_account",
    );
    fireEvent.click(screen.getByRole("button", { name: "模拟注销完成" }));
    expect(mocks.replace).toHaveBeenCalledWith("/");
    expect(messageSuccessSpy).toHaveBeenCalledWith("账号已注销。");
  });

  it("在云端模式下打开既有认证弹窗并支持退出登录", async () => {
    renderAccountProfile();

    fireEvent.click(screen.getByTestId("account-open-auth-flow"));
    expect(screen.getByTestId("login-modal-stub")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "关闭登录弹窗" }));
    expect(screen.queryByTestId("login-modal-stub")).toBeNull();

    fireEvent.click(screen.getByTestId("account-logout-button"));
    await waitFor(() => {
      expect(mocks.logout).toHaveBeenCalledTimes(1);
      expect(messageSuccessSpy).toHaveBeenCalledWith("已退出当前会话。");
    });
  });

  it("在本地单用户模式下隐藏协议链接、恢复码按钮及生命周期操作按钮", () => {
    useAuthStore.setState({ identityMode: "local_single_user" });
    renderAccountProfile();

    expect(screen.getByTestId("account-display-name").textContent).toBe("Alice");
    expect(screen.queryByTestId("account-deployment-mode")).toBeNull();
    expect(screen.queryByTestId("account-legal-link")).toBeNull();
    expect(screen.queryByTestId("account-open-auth-flow")).toBeNull();
    expect(screen.queryByTestId("account-open-clear-data")).toBeNull();
    expect(screen.queryByTestId("account-open-delete")).toBeNull();
    expect(screen.getByText(/本地单用户模式，无需设置云端密码或恢复码/)).toBeTruthy();
  });

  it("未登录时展示访客状态、登录触发按钮并隐藏生命周期操作按钮", () => {
    useAuthStore.setState({ status: "unauthenticated", user: null });
    renderAccountProfile();

    expect(screen.getByTestId("account-display-name").textContent).toBe("未登录访客");
    expect(screen.getByTestId("account-auth-status").textContent).toBe("未登录");
    expect(screen.queryByTestId("account-open-clear-data")).toBeNull();
    expect(screen.queryByTestId("account-open-delete")).toBeNull();
    fireEvent.click(screen.getByTestId("account-login-button"));
    expect(screen.getByTestId("login-modal-stub")).toBeTruthy();
  });
});
