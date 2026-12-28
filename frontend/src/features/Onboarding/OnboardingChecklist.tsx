"use client";

import { useEffect } from "react";

import { useAuthStore } from "@/stores/useAuthStore";
import { useFeatureStore } from "@/stores/useFeatureStore";
import { GUIDE_EVENTS, useOnboardingStore } from "./useOnboardingStore";

export const OPEN_ONBOARDING_EVENT = GUIDE_EVENTS.OPEN;

export function openOnboardingChecklist(): void {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent(GUIDE_EVENTS.OPEN));
  }
}

/**
 * 全局新手引导编排器（挂载于 APPLayout）：
 * - 按 identityEpoch 隔离账号状态，登出或切号自动清零；
 * - 监听业务完成事件实时更新进度与反馈；
 * - 渲染策略：对话式新手引导（RFC-67 / #58）已接入聊天空态，默认隐藏旧版欢迎弹窗
 *   与右下角「新手任务 0/3」悬浮胶囊，避免同时出现两套竞争引导 UI。
 */
export function OnboardingChecklist() {
  const epoch = useAuthStore((s) => s.identityEpoch);
  const authStatus = useAuthStore((s) => s.status);
  const capabilities = useFeatureStore((s) => s.snapshot?.capabilities ?? null);
  const trialAvailable = Boolean(capabilities?.trial_model.available);
  const personalTmdb = Boolean(capabilities?.personal_tmdb);

  useEffect(() => {
    useOnboardingStore.getState().resetForEpoch(epoch);
  }, [epoch]);

  // 登录与能力投影合并为一次派生；store 在同一身份/能力下短路或复用进行中的请求。
  useEffect(() => {
    if (authStatus === "authenticated") {
      void useOnboardingStore.getState().refresh({ epoch });
    }
  }, [authStatus, epoch, personalTmdb, trialAvailable]);

  useEffect(() => {
    const handleOpen = () => useOnboardingStore.getState().openFromMenu();
    const handleCollected = (event: Event) => {
      const detail = (event as CustomEvent<{ title?: string }>).detail;
      useOnboardingStore.getState().markCollected(detail?.title);
    };
    const handlePlanned = () => useOnboardingStore.getState().markPlanned();
    const handleRedeemed = () => useOnboardingStore.getState().markModelReady();
    const handleFirstMessage = () =>
      useOnboardingStore.getState().markFirstMessageSent();
    const handleTmdb = (event: Event) => {
      const detail = (event as CustomEvent<{ configured?: boolean }>).detail;
      useOnboardingStore
        .getState()
        .markTmdbConfigured(detail?.configured !== false);
    };

    window.addEventListener(GUIDE_EVENTS.OPEN, handleOpen);
    window.addEventListener(GUIDE_EVENTS.COLLECTED, handleCollected);
    window.addEventListener(GUIDE_EVENTS.PLANNED, handlePlanned);
    window.addEventListener(GUIDE_EVENTS.REDEEMED, handleRedeemed);
    window.addEventListener(GUIDE_EVENTS.FIRST_MESSAGE, handleFirstMessage);
    window.addEventListener(GUIDE_EVENTS.TMDB, handleTmdb);
    return () => {
      window.removeEventListener(GUIDE_EVENTS.OPEN, handleOpen);
      window.removeEventListener(GUIDE_EVENTS.COLLECTED, handleCollected);
      window.removeEventListener(GUIDE_EVENTS.PLANNED, handlePlanned);
      window.removeEventListener(GUIDE_EVENTS.REDEEMED, handleRedeemed);
      window.removeEventListener(GUIDE_EVENTS.FIRST_MESSAGE, handleFirstMessage);
      window.removeEventListener(GUIDE_EVENTS.TMDB, handleTmdb);
    };
  }, []);

  if (authStatus !== "authenticated") return null;

  return null;
}
