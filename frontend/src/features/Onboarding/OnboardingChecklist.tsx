"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { Button, theme } from "antd";
import { CheckCircle2, ChevronDown, ChevronUp, Circle, Compass, X } from "lucide-react";

import { libraryService } from "@/services/v2/library";
import { planService } from "@/services/v2/plans";
import { progressService } from "@/services/v2/progress";
import { settingsService } from "@/services/v2/settings";
import { trialService } from "@/services/v2/trial";
import type { OnboardingSettings, OnboardingStep } from "@/services/v2/types";
import { useApiStore } from "@/store/useApiStore";
import { useAuthStore } from "@/stores/useAuthStore";
import { useFeatureStore } from "@/stores/useFeatureStore";

export const OPEN_ONBOARDING_EVENT = "otakuneko:open-onboarding";

export function openOnboardingChecklist(): void {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent(OPEN_ONBOARDING_EVENT));
  }
}

const DEFAULT_ONBOARDING: OnboardingSettings = {
  dismissed: false,
  completed_at: null,
  skipped_steps: [],
  chat_disclosure_ack_version: null,
};

interface DerivedCompletion {
  hasLibraryItem: boolean;
  hasProgressOrPlan: boolean;
  hasModelConfigured: boolean;
}

const INITIAL_COMPLETION: DerivedCompletion = {
  hasLibraryItem: false,
  hasProgressOrPlan: false,
  hasModelConfigured: false,
};

function hasLocalByokConfigured(): boolean {
  const config = useApiStore.getState().config;
  return Object.entries(config).some(([provider, entry]) => {
    if (!entry || !entry.enabled) return false;
    return provider === "ollama" || Boolean(entry.apiKey);
  });
}

/**
 * 两端共用新手引导清单：
 * - 分端差异完全由 useFeatureStore().getCapabilities() 驱动，禁止 isCloud 硬编码；
 * - 显式状态（dismissed / skipped_steps / completed_at / chat_disclosure_ack_version）
 *   持久化到用户级 SettingsService；
 * - 各步完成度由真实业务数据与模型状态派生。
 */
export function OnboardingChecklist() {
  const { token } = theme.useToken();
  const router = useRouter();
  const authStatus = useAuthStore((s) => s.status);
  const identityEpoch = useAuthStore((s) => s.identityEpoch);
  const capabilities = useFeatureStore((s) => s.snapshot?.capabilities ?? null);

  const [loaded, setLoaded] = useState(false);
  const [onboarding, setOnboarding] = useState<OnboardingSettings>(DEFAULT_ONBOARDING);
  const [completion, setCompletion] = useState<DerivedCompletion>(INITIAL_COMPLETION);
  const [collapsed, setCollapsed] = useState(false);
  const [forcedOpen, setForcedOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  const apiConfig = useApiStore((s) => s.config);

  const byokReady = useMemo(() => {
    void apiConfig;
    return hasLocalByokConfigured();
  }, [apiConfig]);

  const refreshState = useCallback(async () => {
    if (authStatus !== "authenticated") {
      setLoaded(false);
      return;
    }
    try {
      const settingsEnvelope = await settingsService.get();
      const stored = settingsEnvelope.settings.onboarding ?? DEFAULT_ONBOARDING;
      setOnboarding({
        dismissed: Boolean(stored.dismissed),
        completed_at: stored.completed_at ?? null,
        skipped_steps: Array.isArray(stored.skipped_steps) ? stored.skipped_steps : [],
        chat_disclosure_ack_version: stored.chat_disclosure_ack_version ?? null,
      });

      const [libraryResult, plansResult, trialResult] = await Promise.allSettled([
        libraryService.listItems({ limit: 1 }),
        planService.list({ limit: 1 }),
        capabilities?.trial_model.available ? trialService.status() : Promise.resolve(null),
      ]);

      const firstItem =
        libraryResult.status === "fulfilled" ? libraryResult.value.items[0] : undefined;
      const hasLibraryItem = Boolean(firstItem);

      let hasProgressOrPlan =
        plansResult.status === "fulfilled" && Array.isArray(plansResult.value) && plansResult.value.length > 0;
      if (!hasProgressOrPlan && firstItem) {
        try {
          const progress = await progressService.get(firstItem.media_id);
          hasProgressOrPlan = progress.records.length > 0 || progress.unit_states.length > 0;
        } catch {
          hasProgressOrPlan = false;
        }
      }

      const trialActive =
        trialResult.status === "fulfilled" &&
        trialResult.value !== null &&
        trialResult.value.bound &&
        trialResult.value.status === "active";

      setCompletion({
        hasLibraryItem,
        hasProgressOrPlan,
        hasModelConfigured: hasLocalByokConfigured() || trialActive,
      });
      setLoaded(true);
    } catch {
      setLoaded(false);
    }
  }, [authStatus, capabilities?.trial_model.available]);

  useEffect(() => {
    void refreshState();
  }, [refreshState, identityEpoch]);

  useEffect(() => {
    const handleOpen = () => {
      setForcedOpen(true);
      setCollapsed(false);
      void refreshState();
    };
    window.addEventListener(OPEN_ONBOARDING_EVENT, handleOpen);
    return () => window.removeEventListener(OPEN_ONBOARDING_EVENT, handleOpen);
  }, [refreshState]);

  const persistOnboarding = useCallback(async (next: OnboardingSettings) => {
    setSaving(true);
    setOnboarding(next);
    try {
      await settingsService.update({ onboarding: next });
    } catch {
      // Keep UI responsive; next reload reconciles with server truth.
    } finally {
      setSaving(false);
    }
  }, []);

  const handleSkipStep = (step: OnboardingStep) => {
    if (onboarding.skipped_steps.includes(step)) return;
    void persistOnboarding({
      ...onboarding,
      skipped_steps: [...onboarding.skipped_steps, step],
    });
  };

  const handleDismiss = () => {
    setForcedOpen(false);
    void persistOnboarding({ ...onboarding, dismissed: true });
  };

  const handleMarkCompleted = () => {
    setForcedOpen(false);
    void persistOnboarding({
      ...onboarding,
      dismissed: true,
      completed_at: new Date().toISOString(),
    });
  };

  const bangumiAvailable = Boolean(capabilities?.bangumi_sync.available);
  const trialAvailable = Boolean(capabilities?.trial_model.available);
  const modelReady = completion.hasModelConfigured || byokReady;

  const isSkipped = (step: OnboardingStep) => onboarding.skipped_steps.includes(step);
  const allDone = completion.hasLibraryItem && completion.hasProgressOrPlan && modelReady;

  if (authStatus !== "authenticated" || !loaded) return null;
  if (!forcedOpen && (onboarding.dismissed || allDone)) return null;

  const accountLabel =
    capabilities?.deployment_mode === "server_multi_user"
      ? "云账户已登录"
      : "本机账户已就绪";

  return (
    <aside
      aria-label="新手引导"
      data-testid="onboarding-checklist"
      style={{
        position: "fixed",
        right: 20,
        bottom: 20,
        zIndex: 900,
        width: 340,
        maxWidth: "calc(100vw - 32px)",
        background: token.colorBgElevated,
        border: `1px solid ${token.colorBorderSecondary}`,
        borderRadius: 14,
        boxShadow: token.boxShadowSecondary,
        overflow: "hidden",
      }}
    >
      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          padding: "10px 14px",
          borderBottom: collapsed ? "none" : `1px solid ${token.colorSplit}`,
        }}
      >
        <button
          type="button"
          onClick={() => setCollapsed((v) => !v)}
          style={{
            display: "flex",
            alignItems: "center",
            gap: 8,
            border: 0,
            background: "transparent",
            color: token.colorText,
            fontWeight: 600,
            fontSize: 13,
            cursor: "pointer",
            padding: 0,
          }}
        >
          <Compass size={16} aria-hidden="true" />
          <span>新手引导</span>
          {collapsed ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
        </button>
        <button
          type="button"
          aria-label="关闭新手引导"
          disabled={saving}
          onClick={handleDismiss}
          style={{
            border: 0,
            background: "transparent",
            color: token.colorTextTertiary,
            cursor: "pointer",
            padding: 2,
          }}
        >
          <X size={15} />
        </button>
      </div>

      {!collapsed && (
        <div style={{ padding: 12, display: "flex", flexDirection: "column", gap: 10, fontSize: 13 }}>
          <p style={{ margin: 0, color: token.colorTextSecondary, fontSize: 12 }}>
            把本周想看的番排进周计划，可随时跳过并在菜单中重开。
          </p>

          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <CheckCircle2 size={16} color={token.colorSuccess} aria-hidden="true" />
            <span>1. {accountLabel}</span>
          </div>

          <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
              <span style={{ display: "flex", alignItems: "center", gap: 8 }}>
                {completion.hasLibraryItem || isSkipped("library") ? (
                  <CheckCircle2 size={16} color={token.colorSuccess} aria-hidden="true" />
                ) : (
                  <Circle size={16} color={token.colorTextTertiary} aria-hidden="true" />
                )}
                <span>2. 收藏第一部作品</span>
              </span>
              {!completion.hasLibraryItem && !isSkipped("library") && (
                <Button size="small" type="link" onClick={() => handleSkipStep("library")}>
                  跳过
                </Button>
              )}
            </div>
            <div style={{ display: "flex", gap: 6, paddingLeft: 24, flexWrap: "wrap" }}>
              <Button size="small" onClick={() => router.push("/collections")}>
                去收藏
              </Button>
              {bangumiAvailable && (
                <Button
                  size="small"
                  onClick={() => router.push("/console/settings/data-sources")}
                >
                  授权 Bangumi 预览导入
                </Button>
              )}
            </div>
          </div>

          <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
              <span style={{ display: "flex", alignItems: "center", gap: 8 }}>
                {completion.hasProgressOrPlan || isSkipped("plan") ? (
                  <CheckCircle2 size={16} color={token.colorSuccess} aria-hidden="true" />
                ) : (
                  <Circle size={16} color={token.colorTextTertiary} aria-hidden="true" />
                )}
                <span>3. 记录进度并加入本周计划</span>
              </span>
              {!completion.hasProgressOrPlan && !isSkipped("plan") && (
                <Button size="small" type="link" onClick={() => handleSkipStep("plan")}>
                  跳过
                </Button>
              )}
            </div>
            <div style={{ display: "flex", gap: 6, paddingLeft: 24 }}>
              <Button size="small" onClick={() => router.push("/Timetable")}>
                打开周计划
              </Button>
            </div>
          </div>

          <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
              <span style={{ display: "flex", alignItems: "center", gap: 8 }}>
                {modelReady || isSkipped("model") ? (
                  <CheckCircle2 size={16} color={token.colorSuccess} aria-hidden="true" />
                ) : (
                  <Circle size={16} color={token.colorTextTertiary} aria-hidden="true" />
                )}
                <span>4. 配置 AI 助手（可选）</span>
              </span>
              {!modelReady && !isSkipped("model") && (
                <Button size="small" type="link" onClick={() => handleSkipStep("model")}>
                  跳过
                </Button>
              )}
            </div>
            <div style={{ display: "flex", gap: 6, paddingLeft: 24, flexWrap: "wrap" }}>
              <Button size="small" onClick={() => router.push("/console/models")}>
                配置模型 (BYOK)
              </Button>
              {trialAvailable && (
                <Button
                  size="small"
                  type="primary"
                  ghost
                  onClick={() => router.push("/console/models")}
                >
                  输入体验邀请码
                </Button>
              )}
            </div>
          </div>

          <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, paddingTop: 4 }}>
            <Button size="small" disabled={saving} onClick={handleDismiss}>
              稍后再说
            </Button>
            {allDone && (
              <Button size="small" type="primary" disabled={saving} onClick={handleMarkCompleted}>
                完成引导
              </Button>
            )}
          </div>
        </div>
      )}
    </aside>
  );
}
