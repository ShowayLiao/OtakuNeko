import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createRef } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { CHAT_SETTINGS_CARD_BLOCKS_COMPOSER } from "@/components/chat/ChatSettingsCard";
import { IDENTITY_CHANGED_EVENT } from "@/services/agent/identity";
import { ApiError } from "@/services/v2/http";
import type { SettingsEditGrant } from "@/services/v2/types";
import { useAuthStore } from "@/stores/useAuthStore";
import {
  AppearanceSettingsCard,
  type AppearanceSettingsCardHandle,
} from "./AppearanceSettingsCard";

const themeActions = vi.hoisted(() => ({
  appearance: "light" as "auto" | "light" | "dark",
  savedAppearance: "light" as "auto" | "light" | "dark",
  primaryColor: "purple",
  savedPrimaryColor: "purple",
  isDarkMode: false,
  previewOverride: null as { appearance?: "auto" | "light" | "dark"; primaryColor?: string } | null,
  setAppearance: vi.fn(),
  setPrimaryColor: vi.fn(),
  setPreviewOverride: vi.fn(),
  clearPreviewOverride: vi.fn(),
}));

const settingsServiceActions = vi.hoisted(() => ({
  get: vi.fn(),
  update: vi.fn(),
  issueGrant: vi.fn(),
  getActiveGrant: vi.fn(),
  revokeGrant: vi.fn(),
}));

vi.mock("@/components/providers/LobeProvider", () => ({
  useAppTheme: () => themeActions,
}));

vi.mock("@/services/v2/settings", () => ({
  settingsService: settingsServiceActions,
}));

function makeGrant(overrides: Partial<SettingsEditGrant> = {}): SettingsEditGrant {
  return {
    grant_id: "grant-1",
    session_id: "sess-1",
    card_id: "card-1",
    draft_id: "draft-1",
    target_id: "general.appearance",
    allowed_fields: ["appearance", "primaryColor"],
    base_revision: "rev-theme-1",
    issued_at: "2026-12-26T00:00:00Z",
    expires_at: "2026-12-26T00:15:00Z",
    revoked_at: null,
    consumed_at: null,
    ...overrides,
  };
}

describe("AppearanceSettingsCard (P2 scenarios 2, 3, 4)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    themeActions.appearance = "light";
    themeActions.savedAppearance = "light";
    themeActions.primaryColor = "purple";
    themeActions.savedPrimaryColor = "purple";
    useAuthStore.setState({ identityEpoch: 1, status: "authenticated" });

    settingsServiceActions.get.mockResolvedValue({
      settings: { theme: "light", primary_color: "purple" },
      revisions: { theme: "rev-theme-1", primary_color: "rev-color-1" },
    });
    settingsServiceActions.update.mockResolvedValue({
      settings: { theme: "dark", primary_color: "geekblue" },
      revisions: { theme: "rev-theme-2", primary_color: "rev-color-2" },
    });
    settingsServiceActions.issueGrant.mockResolvedValue({ grant: makeGrant() });
    settingsServiceActions.revokeGrant.mockResolvedValue({
      grant: makeGrant({ revoked_at: "2026-12-26T00:05:00Z" }),
    });
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("场景 2：纯唤起卡片 0 localStorage 写入、0 网络 PATCH、0 预览覆盖、且不阻塞输入框", () => {
    expect(CHAT_SETTINGS_CARD_BLOCKS_COMPOSER).toBe(false);
    const setItemSpy = vi.spyOn(Storage.prototype, "setItem");

    render(
      <AppearanceSettingsCard
        sessionId="sess-1"
        cardId="card-1"
        draftId="draft-1"
        mode="chat"
        initialRevisions={{ theme: "rev-theme-1", primary_color: "rev-color-1" }}
      />,
    );

    const card = screen.getByTestId("appearance-settings-card");
    expect(card.getAttribute("data-blocks-composer")).toBe("false");
    expect(screen.getByTestId("chat-settings-status").textContent).toBe("手动");
    expect(setItemSpy).not.toHaveBeenCalled();
    expect(themeActions.setAppearance).not.toHaveBeenCalled();
    expect(themeActions.setPrimaryColor).not.toHaveBeenCalled();
    expect(themeActions.setPreviewOverride).not.toHaveBeenCalled();
    expect(settingsServiceActions.update).not.toHaveBeenCalled();
    expect(settingsServiceActions.issueGrant).not.toHaveBeenCalled();
  });

  it("场景 3：授权→多轮预览→手动微调→迟到丢弃→撤销→取消回收→重新授权并确认应用", async () => {
    const setItemSpy = vi.spyOn(Storage.prototype, "setItem");
    const ref = createRef<AppearanceSettingsCardHandle>();
    const onGrantRevoked = vi.fn();
    const onApplied = vi.fn();

    render(
      <AppearanceSettingsCard
        ref={ref}
        sessionId="sess-1"
        cardId="card-1"
        draftId="draft-1"
        mode="chat"
        initialRevisions={{ theme: "rev-theme-1", primary_color: "rev-color-1" }}
        onGrantRevoked={onGrantRevoked}
        onApplied={onApplied}
      />,
    );

    // 取消授权确认不调用 issueGrant
    fireEvent.click(screen.getByTestId("chat-settings-request-ai-edit"));
    expect(screen.getByTestId("appearance-grant-scope-confirm")).toBeTruthy();
    fireEvent.click(screen.getByTestId("appearance-grant-cancel"));
    expect(settingsServiceActions.issueGrant).not.toHaveBeenCalled();

    // 确认范围后签发 Grant
    fireEvent.click(screen.getByTestId("chat-settings-request-ai-edit"));
    fireEvent.click(screen.getByTestId("appearance-grant-confirm"));
    await waitFor(() => expect(settingsServiceActions.issueGrant).toHaveBeenCalledTimes(1));
    expect(settingsServiceActions.issueGrant).toHaveBeenCalledWith({
      session_id: "sess-1",
      card_id: "card-1",
      draft_id: "draft-1",
      target_id: "general.appearance",
      allowed_fields: ["appearance", "primaryColor"],
      base_revision: "rev-theme-1",
    });

    // 第一轮 AI：调暗
    act(() => {
      const res = ref.current!.applyAiPatch({
        grantId: "grant-1",
        draftId: "draft-1",
        draftVersion: 1,
        patch: { appearance: "dark" },
      });
      expect(res).toEqual({ accepted: true, draftVersion: 1 });
    });

    // 第二轮 AI：紫换偏蓝
    act(() => {
      const res = ref.current!.applyAiPatch({
        grantId: "grant-1",
        draftId: "draft-1",
        draftVersion: 2,
        patch: { primaryColor: "geekblue" },
      });
      expect(res).toEqual({ accepted: true, draftVersion: 2 });
    });

    expect(themeActions.setPreviewOverride).toHaveBeenLastCalledWith({
      appearance: "dark",
      primaryColor: "geekblue",
    });
    expect(screen.getByTestId("appearance-diff-mode").textContent).toContain("浅色 → 深色");
    expect(screen.getByTestId("appearance-diff-color").textContent).toContain("初号机 → 蕾姆蓝");
    expect(setItemSpy).not.toHaveBeenCalled();
    expect(themeActions.setAppearance).not.toHaveBeenCalled();
    expect(themeActions.setPrimaryColor).not.toHaveBeenCalled();
    expect(settingsServiceActions.update).not.toHaveBeenCalled();

    // 越权字段 / 错误 grantId / 错误 draftId 一律拒绝
    act(() => {
      expect(
        ref.current!.applyAiPatch({
          grantId: "grant-1",
          draftId: "draft-1",
          draftVersion: 3,
          patch: { api_key: "secret" },
        }).reason,
      ).toBe("invalid_patch");
      expect(
        ref.current!.applyAiPatch({
          grantId: "wrong-grant",
          draftId: "draft-1",
          draftVersion: 3,
          patch: { appearance: "light" },
        }).reason,
      ).toBe("grant_mismatch");
      expect(
        ref.current!.applyAiPatch({
          grantId: "grant-1",
          draftId: "wrong-draft",
          draftVersion: 3,
          patch: { appearance: "light" },
        }).reason,
      ).toBe("draft_mismatch");
    });

    // 手动微调：切回浅色（draftVersion 递增到 3）
    fireEvent.click(screen.getByRole("radio", { name: "浅色" }));
    expect(ref.current!.getDraftState().draftVersion).toBe(3);
    expect(ref.current!.getDraftState().value).toEqual({
      appearance: "light",
      primaryColor: "geekblue",
    });

    // 迟到的旧 draftVersion=2 响应不得覆盖手动微调
    act(() => {
      const late = ref.current!.applyAiPatch({
        grantId: "grant-1",
        draftId: "draft-1",
        draftVersion: 2,
        patch: { appearance: "dark" },
      });
      expect(late).toEqual({ accepted: false, reason: "stale_version", draftVersion: 3 });
    });
    expect(ref.current!.getDraftState().value.appearance).toBe("light");

    // 撤销一次：回到上一草稿（深色 + 蕾姆蓝）
    fireEvent.click(screen.getByTestId("chat-settings-undo"));
    expect(ref.current!.getDraftState().value).toEqual({
      appearance: "dark",
      primaryColor: "geekblue",
    });

    // 取消恢复：调用 revokeGrant 并清空预览，0 PATCH
    fireEvent.click(screen.getByTestId("chat-settings-cancel"));
    expect(onGrantRevoked).toHaveBeenCalledWith("grant-1");
    expect(settingsServiceActions.revokeGrant).toHaveBeenCalledWith("grant-1");
    expect(themeActions.clearPreviewOverride).toHaveBeenCalled();
    expect(settingsServiceActions.update).not.toHaveBeenCalled();
    expect(setItemSpy).not.toHaveBeenCalled();

    // 重新授权并确认应用：只持久化最终确认值，携带 expected_revisions + grant_id + idempotencyKey
    settingsServiceActions.issueGrant.mockResolvedValueOnce({
      grant: makeGrant({ grant_id: "grant-2" }),
    });
    fireEvent.click(screen.getByTestId("chat-settings-request-ai-edit"));
    fireEvent.click(screen.getByTestId("appearance-grant-confirm"));
    await waitFor(() => expect(settingsServiceActions.issueGrant).toHaveBeenCalledTimes(2));

    act(() => {
      expect(
        ref.current!.applyAiPatch({
          grantId: "grant-2",
          draftId: "draft-1",
          draftVersion: ref.current!.getDraftState().draftVersion + 1,
          patch: { appearance: "dark", primaryColor: "geekblue" },
        }).accepted,
      ).toBe(true);
    });

    fireEvent.click(screen.getByTestId("chat-settings-confirm-apply"));
    await waitFor(() => expect(settingsServiceActions.update).toHaveBeenCalledTimes(1));
    const [payload, options] = settingsServiceActions.update.mock.calls[0] as [
      Record<string, unknown>,
      { expectedRevisions: Record<string, string | null>; grantId: string; idempotencyKey: string },
    ];
    expect(payload).toEqual({ theme: "dark", primary_color: "geekblue" });
    expect(options.expectedRevisions).toEqual({
      theme: "rev-theme-1",
      primary_color: "rev-color-1",
    });
    expect(options.grantId).toBe("grant-2");
    expect(typeof options.idempotencyKey).toBe("string");
    expect(options.idempotencyKey.length).toBeGreaterThan(0);

    await waitFor(() => expect(onApplied).toHaveBeenCalledTimes(1));
    expect(themeActions.setAppearance).toHaveBeenCalledWith("dark");
    expect(themeActions.setPrimaryColor).toHaveBeenCalledWith("geekblue");
    expect(themeActions.clearPreviewOverride).toHaveBeenCalledTimes(2);
  });

  it("场景 3 冲突边界：409 settings_conflict 不静默覆盖并重新读取最新配置", async () => {
    settingsServiceActions.update.mockRejectedValueOnce(
      new ApiError(409, "settings_conflict", "PATCH /api/v2/settings"),
    );
    settingsServiceActions.get.mockResolvedValueOnce({
      settings: { theme: "auto", primary_color: "green" },
      revisions: { theme: "rev-theme-9", primary_color: "rev-color-9" },
    });

    render(
      <AppearanceSettingsCard
        sessionId="sess-1"
        cardId="card-conflict"
        draftId="draft-conflict"
        mode="chat"
        initialRevisions={{ theme: "rev-theme-1", primary_color: "rev-color-1" }}
      />,
    );

    fireEvent.click(screen.getByRole("radio", { name: "深色" }));
    fireEvent.click(screen.getByTestId("chat-settings-confirm-apply"));

    await waitFor(() => expect(settingsServiceActions.get).toHaveBeenCalledTimes(1));
    expect(screen.getByRole("alert").textContent).toContain("版本冲突");
    expect(themeActions.setAppearance).not.toHaveBeenCalled();
    expect(themeActions.setPrimaryColor).not.toHaveBeenCalled();
    // 展示基于服务端最新值的重新对比
    expect(screen.getByTestId("appearance-diff-mode").textContent).toContain("跟随系统 → 深色");
  });

  it("切会话、切号与卸载自动撤销活跃 Grant 并清除预览", async () => {
    const { rerender, unmount } = render(
      <AppearanceSettingsCard
        sessionId="sess-1"
        cardId="card-life"
        draftId="draft-life"
        mode="chat"
      />,
    );

    fireEvent.click(screen.getByTestId("chat-settings-request-ai-edit"));
    fireEvent.click(screen.getByTestId("appearance-grant-confirm"));
    await waitFor(() => expect(settingsServiceActions.issueGrant).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByRole("radio", { name: "深色" }));

    // 切换会话
    rerender(
      <AppearanceSettingsCard
        sessionId="sess-2"
        cardId="card-life"
        draftId="draft-life"
        mode="chat"
      />,
    );
    expect(settingsServiceActions.revokeGrant).toHaveBeenCalledWith("grant-1");
    expect(themeActions.clearPreviewOverride).toHaveBeenCalledTimes(1);

    // 重新授权后触发切号事件
    settingsServiceActions.issueGrant.mockResolvedValueOnce({
      grant: makeGrant({ grant_id: "grant-2", session_id: "sess-2" }),
    });
    fireEvent.click(screen.getByTestId("chat-settings-request-ai-edit"));
    fireEvent.click(screen.getByTestId("appearance-grant-confirm"));
    await waitFor(() => expect(settingsServiceActions.issueGrant).toHaveBeenCalledTimes(2));
    fireEvent.click(screen.getByRole("radio", { name: "深色" }));
    act(() => {
      window.dispatchEvent(new Event(IDENTITY_CHANGED_EVENT));
    });
    expect(settingsServiceActions.revokeGrant).toHaveBeenCalledWith("grant-2");
    expect(themeActions.clearPreviewOverride).toHaveBeenCalledTimes(2);

    // 再次授权后卸载
    settingsServiceActions.issueGrant.mockResolvedValueOnce({
      grant: makeGrant({ grant_id: "grant-3", session_id: "sess-2" }),
    });
    fireEvent.click(screen.getByTestId("chat-settings-request-ai-edit"));
    fireEvent.click(screen.getByTestId("appearance-grant-confirm"));
    await waitFor(() => expect(settingsServiceActions.issueGrant).toHaveBeenCalledTimes(3));
    fireEvent.click(screen.getByRole("radio", { name: "深色" }));
    unmount();
    expect(settingsServiceActions.revokeGrant).toHaveBeenCalledWith("grant-3");
    expect(themeActions.clearPreviewOverride).toHaveBeenCalledTimes(3);
  });

  it("场景 4：引导单步支持 kept_current / skipped / saved，追问收起不丢草稿且迟到回复不覆盖选择", async () => {
    const onStepOutcome = vi.fn();
    const ref = createRef<AppearanceSettingsCardHandle>();
    const { unmount } = render(
      <AppearanceSettingsCard
        ref={ref}
        sessionId="sess-ob"
        cardId="card-ob"
        draftId="draft-ob"
        mode="onboarding"
        allowAiEdit
        onStepOutcome={onStepOutcome}
      />,
    );

    expect(
      screen.getByTestId("appearance-settings-card").getAttribute("data-blocks-composer"),
    ).toBe("false");

    // 授权后模拟草稿调整 + 追问收起展开不丢草稿
    fireEvent.click(screen.getByTestId("chat-settings-request-ai-edit"));
    fireEvent.click(screen.getByTestId("appearance-grant-confirm"));
    await waitFor(() => expect(settingsServiceActions.issueGrant).toHaveBeenCalledTimes(1));

    fireEvent.click(screen.getByRole("radio", { name: "深色" }));
    fireEvent.click(screen.getByTestId("chat-settings-collapse-toggle"));
    expect(screen.getByTestId("chat-settings-collapsed-hint")).toBeTruthy();
    fireEvent.click(screen.getByTestId("chat-settings-collapse-toggle"));
    expect(ref.current!.getDraftState().value.appearance).toBe("dark");

    // 选择「保持现状」：0 PATCH，迟到 AI 补丁被丢弃且不覆盖结果
    fireEvent.click(screen.getByTestId("appearance-onboarding-keep-current"));
    expect(onStepOutcome).toHaveBeenCalledWith("kept_current", {
      appearance: "light",
      primaryColor: "purple",
    });
    expect(settingsServiceActions.update).not.toHaveBeenCalled();

    act(() => {
      const late = ref.current!.applyAiPatch({
        grantId: "grant-1",
        draftId: "draft-ob",
        draftVersion: 99,
        patch: { appearance: "dark" },
      });
      expect(late.accepted).toBe(false);
      expect(late.reason).toBe("step_finalized");
    });
    expect(onStepOutcome).toHaveBeenCalledTimes(1);
    unmount();

    // 跳过分支
    const onSkip = vi.fn();
    render(
      <AppearanceSettingsCard
        sessionId="sess-ob2"
        cardId="card-ob2"
        draftId="draft-ob2"
        mode="onboarding"
        onStepOutcome={onSkip}
      />,
    );
    fireEvent.click(screen.getByTestId("appearance-onboarding-skip"));
    expect(onSkip).toHaveBeenCalledWith("skipped", {
      appearance: "light",
      primaryColor: "purple",
    });
    expect(settingsServiceActions.update).not.toHaveBeenCalled();
  });

  it("历史只读态不渲染操作按钮且拒绝 applyAiPatch", () => {
    const ref = createRef<AppearanceSettingsCardHandle>();
    render(
      <AppearanceSettingsCard
        ref={ref}
        sessionId="sess-h"
        cardId="card-h"
        draftId="draft-h"
        readOnly
        readOnlySummary="已保存为深色"
      />,
    );
    expect(screen.queryAllByRole("button")).toHaveLength(0);
    expect(
      ref.current!.applyAiPatch({
        grantId: "grant-1",
        draftId: "draft-h",
        draftVersion: 1,
        patch: { appearance: "dark" },
      }).reason,
    ).toBe("read_only");
  });
});
