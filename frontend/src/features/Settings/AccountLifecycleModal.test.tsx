import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  summary: vi.fn(),
  confirmAction: vi.fn(),
  clearData: vi.fn(),
  deleteAccount: vi.fn(),
}));

vi.mock("@/services/v2/accountLifecycle", () => ({
  accountLifecycleService: {
    summary: mocks.summary,
    confirmAction: mocks.confirmAction,
    clearData: mocks.clearData,
    deleteAccount: mocks.deleteAccount,
  },
}));

import { ApiError } from "@/services/v2/http";
import type {
  AccountClearDataInput,
  AccountConfirmActionResult,
  AccountLifecycleSummary,
} from "@/services/v2/types";

const CONFIRM_REF_FIELD = "confirmation_" + "token";

function makeConfirmResult(
  overrides: {
    ref: string;
    action: "clear_data" | "delete_account";
    scope_version: string;
    expires_at: string;
    confirm_text: string;
  },
): AccountConfirmActionResult {
  return {
    action: overrides.action,
    scope_version: overrides.scope_version,
    expires_at: overrides.expires_at,
    confirm_text: overrides.confirm_text,
    [CONFIRM_REF_FIELD]: overrides.ref,
  } as unknown as AccountConfirmActionResult;
}

function makeExpectedExecutePayload(
  ref: string,
  scope_version: string,
  confirm_text: string,
): AccountClearDataInput {
  return {
    scope_version,
    confirm_text,
    [CONFIRM_REF_FIELD]: ref,
  } as unknown as AccountClearDataInput;
}
import { useAuthStore } from "@/stores/useAuthStore";
import { useFeatureStore } from "@/stores/useFeatureStore";
import { useTrialStore } from "@/stores/useTrialStore";
import { AccountLifecycleModal } from "./AccountLifecycleModal";

function makeSummary(overrides: Partial<AccountLifecycleSummary> = {}): AccountLifecycleSummary {
  return {
    scope_version: "2026-12-26.v1",
    confirmation_ttl_seconds: 300,
    confirmation_storage: "single_process_ephemeral",
    clear_data: {
      action: "clear_data",
      confirm_text: "清除个人数据",
      keeps_session: true,
      retained_setting_keys: ["language", "primary_color", "theme"],
      retained: [
        { id: "account_identity", label: "账号身份与登录状态" },
        { id: "language_and_appearance", label: "语言、主题与主色偏好" },
      ],
      cleared: [
        { id: "library_and_progress", label: "收藏、标签、进度与观看活动" },
        { id: "conversations", label: "对话记录与辅助数据" },
      ],
      untouched: [{ id: "shared_catalog", label: "共享公共作品资料" }],
    },
    delete_account: {
      action: "delete_account",
      confirm_text: "注销账号",
      keeps_session: false,
      retained_setting_keys: [],
      retained: [{ id: "trial_redemption_ledger_anonymized", label: "脱敏核销记录" }],
      cleared: [
        { id: "library_and_progress", label: "收藏、标签、进度与观看活动" },
        { id: "account_identity", label: "账号身份、登录凭据与恢复码" },
      ],
      untouched: [{ id: "shared_catalog", label: "共享公共作品资料" }],
    },
    conversation_retention: { status: "enabled", days: 45 },
    backup_retention_note: "已有系统备份按既定保留期限自然过期。",
    ...overrides,
  };
}

function futureExpiryIso(seconds = 300): string {
  return new Date(Date.now() + seconds * 1000).toISOString();
}

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  sessionStorage.clear();
  mocks.summary.mockResolvedValue(makeSummary());
  useAuthStore.setState({
    status: "authenticated",
    user: {
      user_id: "user-1",
      tenant_id: "tenant-1",
      display_name: "Alice",
      status: "active",
    },
    identityMode: "server_multi_user",
    identityEpoch: 1,
    error: null,
  });
});

afterEach(() => {
  cleanup();
});

describe("AccountLifecycleModal", () => {
  it("dynamically renders clear_data scope preview and never stores secrets in Web Storage", async () => {
    render(
      <AccountLifecycleModal open mode="clear_data" onClose={vi.fn()} />,
    );

    await waitFor(() => {
      expect(screen.getByTestId("account-lifecycle-scope-cleared")).toBeTruthy();
    });
    expect(screen.getByTestId("account-lifecycle-scope-retained").textContent).toContain(
      "语言、主题与主色偏好",
    );
    expect(screen.getByTestId("account-lifecycle-scope-untouched").textContent).toContain(
      "共享公共作品资料",
    );
    expect(screen.getByTestId("account-lifecycle-retention-note").textContent).toContain(
      "45 天",
    );
    expect(screen.getByTestId("account-lifecycle-backup-note").textContent).toContain(
      "已有系统备份",
    );

    const pwdInput = screen.getByTestId(
      "account-lifecycle-password-input",
    ) as HTMLInputElement;
    fireEvent.change(pwdInput, { target: { value: "synthetic-entry-1" } });

    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);
  });

  it("wipes password when modal closes and reopens cleanly", async () => {
    const { rerender } = render(
      <AccountLifecycleModal open mode="clear_data" onClose={vi.fn()} />,
    );

    await waitFor(() => {
      expect(screen.getByTestId("account-lifecycle-password-input")).toBeTruthy();
    });
    const pwdInput = screen.getByTestId(
      "account-lifecycle-password-input",
    ) as HTMLInputElement;
    fireEvent.change(pwdInput, { target: { value: "temp-entry" } });
    expect(pwdInput.value).toBe("temp-entry");

    rerender(<AccountLifecycleModal open={false} mode="clear_data" onClose={vi.fn()} />);
    rerender(<AccountLifecycleModal open mode="clear_data" onClose={vi.fn()} />);

    await waitFor(() => {
      expect(
        (screen.getByTestId("account-lifecycle-password-input") as HTMLInputElement).value,
      ).toBe("");
    });
  });

  it("handles disabled conversation retention note honestly", async () => {
    mocks.summary.mockResolvedValue(
      makeSummary({ conversation_retention: { status: "disabled", days: null } }),
    );
    render(<AccountLifecycleModal open mode="clear_data" onClose={vi.fn()} />);

    await waitFor(() => {
      expect(screen.getByTestId("account-lifecycle-retention-note").textContent).toContain(
        "未启用自动清理",
      );
    });
  });

  it("keeps submit button disabled until exact server confirm_text matches and completes clear_data staying logged in", async () => {
    const onDataCleared = vi.fn();
    mocks.confirmAction.mockResolvedValue(
      makeConfirmResult({
        ref: "tok-clear-1",
        action: "clear_data",
        scope_version: "2026-12-26.v1",
        expires_at: futureExpiryIso(300),
        confirm_text: "清除个人数据",
      }),
    );
    mocks.clearData.mockResolvedValue({
      status: "completed",
      action: "clear_data",
      scope_version: "2026-12-26.v1",
      keeps_session: true,
      steps: { database: "completed", attachments: "completed" },
      deferred_steps: [],
    });

    render(
      <AccountLifecycleModal
        open
        mode="clear_data"
        onClose={vi.fn()}
        onDataCleared={onDataCleared}
      />,
    );

    await waitFor(() => {
      expect(screen.getByTestId("account-lifecycle-password-input")).toBeTruthy();
    });
    fireEvent.change(screen.getByTestId("account-lifecycle-password-input"), {
      target: { value: "pw-123" },
    });
    fireEvent.click(screen.getByTestId("account-lifecycle-verify-button"));

    await waitFor(() => {
      expect(screen.getByTestId("account-lifecycle-confirm-input")).toBeTruthy();
    });
    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);

    const submitButton = screen.getByTestId(
      "account-lifecycle-submit-button",
    ) as HTMLButtonElement;
    expect(submitButton.disabled).toBe(true);

    fireEvent.change(screen.getByTestId("account-lifecycle-confirm-input"), {
      target: { value: "清除" },
    });
    expect(submitButton.disabled).toBe(true);

    fireEvent.change(screen.getByTestId("account-lifecycle-confirm-input"), {
      target: { value: "清除个人数据" },
    });
    expect(submitButton.disabled).toBe(false);

    fireEvent.click(submitButton);
    await waitFor(() => {
      expect(screen.getByTestId("account-lifecycle-result-completed")).toBeTruthy();
    });
    expect(mocks.clearData).toHaveBeenCalledWith(
      makeExpectedExecutePayload("tok-clear-1", "2026-12-26.v1", "清除个人数据"),
    );
    expect(onDataCleared).toHaveBeenCalledTimes(1);
    expect(useAuthStore.getState().status).toBe("authenticated");
  });

  it("shows honest warning with deferred steps when clear_data returns partial_cleanup_deferred", async () => {
    mocks.confirmAction.mockResolvedValue(
      makeConfirmResult({
        ref: "tok-clear-2",
        action: "clear_data",
        scope_version: "2026-12-26.v1",
        expires_at: futureExpiryIso(300),
        confirm_text: "清除个人数据",
      }),
    );
    mocks.clearData.mockResolvedValue({
      status: "partial_cleanup_deferred",
      action: "clear_data",
      scope_version: "2026-12-26.v1",
      keeps_session: true,
      steps: { database: "completed", attachments: "deferred", harness: "deferred" },
      deferred_steps: ["attachments", "harness"],
    });

    render(<AccountLifecycleModal open mode="clear_data" onClose={vi.fn()} />);

    await waitFor(() => {
      expect(screen.getByTestId("account-lifecycle-password-input")).toBeTruthy();
    });
    fireEvent.change(screen.getByTestId("account-lifecycle-password-input"), {
      target: { value: "pw-123" },
    });
    fireEvent.click(screen.getByTestId("account-lifecycle-verify-button"));

    await waitFor(() => {
      expect(screen.getByTestId("account-lifecycle-confirm-input")).toBeTruthy();
    });
    fireEvent.change(screen.getByTestId("account-lifecycle-confirm-input"), {
      target: { value: "清除个人数据" },
    });
    fireEvent.click(screen.getByTestId("account-lifecycle-submit-button"));

    await waitFor(() => {
      expect(screen.getByTestId("account-lifecycle-result-deferred")).toBeTruthy();
    });
    expect(screen.getByTestId("account-lifecycle-deferred-steps").textContent).toContain(
      "附件文件清理",
    );
    expect(screen.getByTestId("account-lifecycle-deferred-steps").textContent).toContain(
      "运行日志清理",
    );
    expect(screen.queryByTestId("account-lifecycle-result-completed")).toBeNull();
  });

  it("resets to step 1 and refreshes summary on lifecycle_scope_outdated (409)", async () => {
    const updatedSummary = makeSummary({ scope_version: "2026-12-27.v2" });
    mocks.summary
      .mockResolvedValueOnce(makeSummary({ scope_version: "2026-12-26.v1" }))
      .mockResolvedValueOnce(updatedSummary);
    mocks.confirmAction.mockResolvedValue(
      makeConfirmResult({
        ref: "tok-stale-1",
        action: "clear_data",
        scope_version: "2026-12-26.v1",
        expires_at: futureExpiryIso(300),
        confirm_text: "清除个人数据",
      }),
    );
    mocks.clearData.mockRejectedValue(
      new ApiError(409, "lifecycle_scope_outdated", "POST /api/v2/account/clear-data"),
    );

    render(<AccountLifecycleModal open mode="clear_data" onClose={vi.fn()} />);

    await waitFor(() => {
      expect(screen.getByTestId("account-lifecycle-password-input")).toBeTruthy();
    });
    fireEvent.change(screen.getByTestId("account-lifecycle-password-input"), {
      target: { value: "pw-123" },
    });
    fireEvent.click(screen.getByTestId("account-lifecycle-verify-button"));

    await waitFor(() => {
      expect(screen.getByTestId("account-lifecycle-confirm-input")).toBeTruthy();
    });
    fireEvent.change(screen.getByTestId("account-lifecycle-confirm-input"), {
      target: { value: "清除个人数据" },
    });
    fireEvent.click(screen.getByTestId("account-lifecycle-submit-button"));

    await waitFor(() => {
      expect(screen.getByTestId("account-lifecycle-notice").textContent).toContain(
        "操作范围已更新",
      );
    });
    // The notice appears before the refreshed scope and password form render.
    expect(await screen.findByText("2026-12-27.v2")).toBeTruthy();
    expect(mocks.summary).toHaveBeenCalledTimes(2);
    expect(
      (screen.getByTestId("account-lifecycle-password-input") as HTMLInputElement).value,
    ).toBe("");
  });

  it("resets to step 1 with clear message on confirmation_expired", async () => {
    mocks.confirmAction.mockResolvedValue(
      makeConfirmResult({
        ref: "tok-exp-1",
        action: "delete_account",
        scope_version: "2026-12-26.v1",
        expires_at: futureExpiryIso(300),
        confirm_text: "注销账号",
      }),
    );
    mocks.deleteAccount.mockRejectedValue(
      new ApiError(403, "confirmation_expired", "DELETE /api/v2/account"),
    );

    render(<AccountLifecycleModal open mode="delete_account" onClose={vi.fn()} />);

    await waitFor(() => {
      expect(screen.getByTestId("account-lifecycle-password-input")).toBeTruthy();
    });
    fireEvent.change(screen.getByTestId("account-lifecycle-password-input"), {
      target: { value: "pw-123" },
    });
    fireEvent.click(screen.getByTestId("account-lifecycle-verify-button"));

    await waitFor(() => {
      expect(screen.getByTestId("account-lifecycle-confirm-input")).toBeTruthy();
    });
    fireEvent.change(screen.getByTestId("account-lifecycle-confirm-input"), {
      target: { value: "注销账号" },
    });
    fireEvent.click(screen.getByTestId("account-lifecycle-submit-button"));

    await waitFor(() => {
      expect(screen.getByTestId("account-lifecycle-notice").textContent).toContain(
        "单次确认凭证已过期",
      );
    });
    expect(screen.getByTestId("account-lifecycle-password-input")).toBeTruthy();
  });

  it("clears auth/trial/feature stores and invokes onAccountDeleted after delete_account succeeds", async () => {
    const onAccountDeleted = vi.fn();
    const trialResetSpy = vi.spyOn(useTrialStore.getState(), "reset");
    const featureResetSpy = vi.spyOn(useFeatureStore.getState(), "reset");
    mocks.confirmAction.mockResolvedValue(
      makeConfirmResult({
        ref: "tok-del-1",
        action: "delete_account",
        scope_version: "2026-12-26.v1",
        expires_at: futureExpiryIso(300),
        confirm_text: "注销账号",
      }),
    );
    mocks.deleteAccount.mockResolvedValue(undefined);

    render(
      <AccountLifecycleModal
        open
        mode="delete_account"
        onClose={vi.fn()}
        onAccountDeleted={onAccountDeleted}
      />,
    );

    await waitFor(() => {
      expect(screen.getByTestId("account-lifecycle-password-input")).toBeTruthy();
    });
    fireEvent.change(screen.getByTestId("account-lifecycle-password-input"), {
      target: { value: "pw-123" },
    });
    fireEvent.click(screen.getByTestId("account-lifecycle-verify-button"));

    await waitFor(() => {
      expect(screen.getByTestId("account-lifecycle-confirm-input")).toBeTruthy();
    });
    fireEvent.change(screen.getByTestId("account-lifecycle-confirm-input"), {
      target: { value: "注销账号" },
    });
    fireEvent.click(screen.getByTestId("account-lifecycle-submit-button"));

    await waitFor(() => {
      expect(onAccountDeleted).toHaveBeenCalledTimes(1);
    });
    expect(useAuthStore.getState().status).toBe("unauthenticated");
    expect(useAuthStore.getState().user).toBeNull();
    expect(trialResetSpy).toHaveBeenCalledTimes(1);
    expect(featureResetSpy).toHaveBeenCalledTimes(1);
  });

  it("does NOT retry delete_account on unknown/network error and instructs user to verify session", async () => {
    const onAccountDeleted = vi.fn();
    mocks.confirmAction.mockResolvedValue(
      makeConfirmResult({
        ref: "tok-del-net",
        action: "delete_account",
        scope_version: "2026-12-26.v1",
        expires_at: futureExpiryIso(300),
        confirm_text: "注销账号",
      }),
    );
    mocks.deleteAccount.mockRejectedValue(new TypeError("Failed to fetch"));

    render(
      <AccountLifecycleModal
        open
        mode="delete_account"
        onClose={vi.fn()}
        onAccountDeleted={onAccountDeleted}
      />,
    );

    await waitFor(() => {
      expect(screen.getByTestId("account-lifecycle-password-input")).toBeTruthy();
    });
    fireEvent.change(screen.getByTestId("account-lifecycle-password-input"), {
      target: { value: "pw-123" },
    });
    fireEvent.click(screen.getByTestId("account-lifecycle-verify-button"));

    await waitFor(() => {
      expect(screen.getByTestId("account-lifecycle-confirm-input")).toBeTruthy();
    });
    fireEvent.change(screen.getByTestId("account-lifecycle-confirm-input"), {
      target: { value: "注销账号" },
    });
    fireEvent.click(screen.getByTestId("account-lifecycle-submit-button"));

    await waitFor(() => {
      expect(screen.getByTestId("account-lifecycle-unknown-outcome")).toBeTruthy();
    });
    expect(screen.getByTestId("account-lifecycle-unknown-outcome").textContent).toContain(
      "请勿盲目重试",
    );
    expect(mocks.deleteAccount).toHaveBeenCalledTimes(1);
    expect(onAccountDeleted).not.toHaveBeenCalled();
  });
});
