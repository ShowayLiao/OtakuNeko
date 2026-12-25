"use client";

import { create } from "zustand";

import { request } from "@/services/v2/http";
import { libraryService } from "@/services/v2/library";
import { planService } from "@/services/v2/plans";
import { progressService } from "@/services/v2/progress";
import { settingsService } from "@/services/v2/settings";
import type { OnboardingSettings, OnboardingStep } from "@/services/v2/types";
import { useApiStore } from "@/store/useApiStore";
import { useAuthStore } from "@/stores/useAuthStore";
import { useFeatureStore } from "@/stores/useFeatureStore";
import { useTrialStore } from "@/stores/useTrialStore";

export const DEFAULT_ONBOARDING: OnboardingSettings = {
  dismissed: false,
  completed_at: null,
  skipped_steps: [],
  chat_disclosure_ack_version: null,
};

/** 引导事件常量：业务操作成功后派发，驱动实时完成态刷新。 */
export const GUIDE_EVENTS = {
  OPEN: "otakuneko:open-onboarding",
  COLLECTED: "guide:collected",
  PLANNED: "guide:planned",
  REDEEMED: "guide:redeemed",
  TMDB: "guide:tmdb",
  FIRST_MESSAGE: "guide:first-message-sent",
  OPEN_ADD_WORK: "guide:open-add-work",
  OPEN_PLAN_PICKER: "guide:open-plan-picker",
  FILL_SEARCH_QUERY: "guide:fill-search-query",
} as const;

export type GuideCoreStep = "library" | "plan" | "model";
export type GuideStep = GuideCoreStep | "tmdb";
export type GuideSubflow = "bangumi" | null;

export interface DerivedCompletion {
  hasLibraryItem: boolean;
  firstItemTitle: string | null;
  hasProgressOrPlan: boolean;
  hasModelConfigured: boolean;
  hasSentFirstMessage: boolean;
  tmdbConfigured: boolean;
}

export const INITIAL_COMPLETION: DerivedCompletion = {
  hasLibraryItem: false,
  firstItemTitle: null,
  hasProgressOrPlan: false,
  hasModelConfigured: false,
  hasSentFirstMessage: false,
  tmdbConfigured: false,
};

export interface StepCelebration {
  step: GuideStep;
  title: string;
  description: string;
}

export function hasLocalByokConfigured(): boolean {
  const config = useApiStore.getState().config;
  return Object.entries(config).some(([provider, entry]) => {
    if (!entry || !entry.enabled) return false;
    return provider === "ollama" || Boolean(entry.apiKey?.trim());
  });
}

function readTitle(item: {
  media_title?: string | null;
  custom_title?: string | null;
} | null | undefined): string | null {
  if (!item) return null;
  const candidate = item.custom_title ?? item.media_title ?? null;
  return candidate && candidate.trim().length > 0 ? candidate.trim() : null;
}

export interface OnboardingState {
  epoch: number | null;
  loaded: boolean;
  saving: boolean;
  onboarding: OnboardingSettings;
  completion: DerivedCompletion;
  /** 用户已点击「开始」进入跨页引导流程（展示右下角胶囊与页内引导条）。 */
  started: boolean;
  /** S2 起点卡当前是否展开。 */
  welcomeOpen: boolean;
  /** 右下角进度抽屉是否展开。 */
  dockExpanded: boolean;
  /** 用户通过头像菜单主动重新打开引导。 */
  forcedOpen: boolean;
  /** Bangumi 导入等支线状态，防止跳离收藏页后引导断开。 */
  activeSubflow: GuideSubflow;
  /** 刚完成某一步时的短暂正向反馈。 */
  celebration: StepCelebration | null;

  resetForEpoch: (epoch: number) => void;
  refresh: (options?: { epoch?: number; forceDerived?: boolean }) => Promise<void>;
  persist: (next: OnboardingSettings) => Promise<void>;
  skipStep: (step: OnboardingStep) => Promise<void>;
  resetSkipped: () => Promise<void>;
  dismiss: () => Promise<void>;
  markCompleted: () => Promise<void>;
  setStarted: (started: boolean) => void;
  setWelcomeOpen: (open: boolean) => void;
  setDockExpanded: (expanded: boolean) => void;
  setActiveSubflow: (subflow: GuideSubflow) => void;
  setCelebration: (celebration: StepCelebration | null) => void;
  openFromMenu: () => void;
  startGuidedFlow: () => void;
  markCollected: (title?: string | null) => void;
  markPlanned: () => void;
  markModelReady: () => void;
  markFirstMessageSent: () => void;
  markTmdbConfigured: (configured: boolean) => void;
  setDisclosureAck: (version: string) => void;
}

let inFlightEpoch: number | null = null;
let inFlightPromise: Promise<void> | null = null;
let loadedKey: string | null = null;

function refreshKey(epoch: number): string {
  const capabilities = useFeatureStore.getState().snapshot?.capabilities;
  return `${epoch}:${capabilities?.trial_model.available ? 1 : 0}:${capabilities?.personal_tmdb ? 1 : 0}`;
}

export const useOnboardingStore = create<OnboardingState>((set, get) => ({
  epoch: null,
  loaded: false,
  saving: false,
  onboarding: DEFAULT_ONBOARDING,
  completion: INITIAL_COMPLETION,
  started: false,
  welcomeOpen: false,
  dockExpanded: false,
  forcedOpen: false,
  activeSubflow: null,
  celebration: null,

  resetForEpoch: (epoch) => {
    inFlightEpoch = null;
    inFlightPromise = null;
    loadedKey = null;
    set({
      epoch,
      loaded: false,
      saving: false,
      onboarding: DEFAULT_ONBOARDING,
      completion: INITIAL_COMPLETION,
      started: false,
      welcomeOpen: false,
      dockExpanded: false,
      forcedOpen: false,
      activeSubflow: null,
      celebration: null,
    });
  },

  refresh: async (options) => {
    const auth = useAuthStore.getState();
    const targetEpoch = options?.epoch ?? auth.identityEpoch;
    if (auth.status !== "authenticated") {
      set({ loaded: false, epoch: targetEpoch });
      return;
    }
    if (inFlightPromise && inFlightEpoch === targetEpoch) {
      const pending = inFlightPromise;
      const forceDerived = options?.forceDerived === true;
      return pending.then(() => {
        const auth = useAuthStore.getState();
        if (
          auth.status === "authenticated" &&
          auth.identityEpoch === targetEpoch &&
          (forceDerived || (get().loaded && loadedKey !== refreshKey(targetEpoch)))
        ) {
          return get().refresh({
            epoch: targetEpoch,
            ...(forceDerived ? { forceDerived: true } : {}),
          });
        }
      });
    }

    const capabilities = useFeatureStore.getState().snapshot?.capabilities ?? null;
    const key = refreshKey(targetEpoch);
    // 同一身份世代、同一能力投影已加载时不重复请求；主动重入引导可绕过。
    if (
      options?.forceDerived !== true &&
      loadedKey === key &&
      get().loaded &&
      get().epoch === targetEpoch
    ) {
      return;
    }
    inFlightEpoch = targetEpoch;

    const job = (async () => {
      try {
        const settingsEnvelope = await settingsService.get();
        if (useAuthStore.getState().identityEpoch !== targetEpoch) return;

        const stored = settingsEnvelope.settings.onboarding ?? DEFAULT_ONBOARDING;
        const normalized: OnboardingSettings = {
          dismissed: Boolean(stored.dismissed),
          completed_at: stored.completed_at ?? null,
          skipped_steps: Array.isArray(stored.skipped_steps) ? stored.skipped_steps : [],
          chat_disclosure_ack_version: stored.chat_disclosure_ack_version ?? null,
        };

        // 已关闭或已完成：无需再查收藏、计划、TMDB 与试用状态。
        if (
          options?.forceDerived !== true &&
          (normalized.dismissed || normalized.completed_at !== null)
        ) {
          loadedKey = key;
          set((state) => ({
            epoch: targetEpoch,
            loaded: true,
            onboarding: normalized,
            welcomeOpen: false,
            dockExpanded: false,
            completion: state.completion,
          }));
          return;
        }

        const [libraryResult, plansResult, trialResult, tmdbResult] =
          await Promise.allSettled([
            libraryService.listItems({ limit: 1 }),
            planService.list({ limit: 1 }),
            capabilities?.trial_model.available
              ? useTrialStore.getState().load()
              : Promise.resolve(null),
            capabilities?.personal_tmdb
              ? request<{ configured: boolean }>("/tmdb/credential")
              : Promise.resolve(null),
          ]);

        if (useAuthStore.getState().identityEpoch !== targetEpoch) return;

        const firstItem =
          libraryResult.status === "fulfilled"
            ? libraryResult.value.items[0]
            : undefined;
        const hasLibraryItem = Boolean(firstItem);

        let hasProgressOrPlan =
          plansResult.status === "fulfilled" &&
          Array.isArray(plansResult.value) &&
          plansResult.value.length > 0;
        if (!hasProgressOrPlan && firstItem) {
          try {
            const progress = await progressService.get(firstItem.media_id);
            hasProgressOrPlan =
              progress.records.length > 0 || progress.unit_states.length > 0;
          } catch {
            hasProgressOrPlan = false;
          }
        }

        if (useAuthStore.getState().identityEpoch !== targetEpoch) return;

        const trialActive =
          trialResult.status === "fulfilled" &&
          trialResult.value !== null &&
          trialResult.value.bound &&
          trialResult.value.status === "active";

        const tmdbConfigured =
          tmdbResult.status === "fulfilled" && tmdbResult.value !== null
            ? Boolean(tmdbResult.value.configured)
            : get().completion.tmdbConfigured;

        const modelReady = hasLocalByokConfigured() || trialActive;
        const allCoreDone = hasLibraryItem && hasProgressOrPlan && modelReady;

        set((state) => ({
          epoch: targetEpoch,
          loaded: true,
          onboarding: normalized,
          completion: {
            hasLibraryItem,
            firstItemTitle: readTitle(firstItem) ?? state.completion.firstItemTitle,
            hasProgressOrPlan,
            hasModelConfigured: modelReady,
            hasSentFirstMessage: state.completion.hasSentFirstMessage,
            tmdbConfigured,
          },
          // 首次加载且用户未关闭、未完成全部核心步骤时自动显示 S2 起点卡。
          welcomeOpen:
            state.welcomeOpen ||
            (!state.loaded &&
              !state.started &&
              !state.forcedOpen &&
              !normalized.dismissed &&
              !allCoreDone),
        }));
        loadedKey = key;
      } catch {
        if (useAuthStore.getState().identityEpoch === targetEpoch) {
          set({ loaded: false, epoch: targetEpoch });
        }
      } finally {
        if (inFlightEpoch === targetEpoch) {
          inFlightEpoch = null;
          inFlightPromise = null;
        }
      }
    })();

    inFlightPromise = job;
    return job;
  },

  persist: async (next) => {
    set({ saving: true, onboarding: next });
    try {
      await settingsService.update({ onboarding: next });
    } catch {
      // Keep UI responsive; next reload reconciles with server truth.
    } finally {
      set({ saving: false });
    }
  },

  skipStep: async (step) => {
    const current = get().onboarding;
    if (current.skipped_steps.includes(step)) return;
    await get().persist({
      ...current,
      skipped_steps: [...current.skipped_steps, step],
    });
  },

  resetSkipped: async () => {
    const current = get().onboarding;
    await get().persist({
      ...current,
      skipped_steps: [],
    });
  },

  dismiss: async () => {
    set({
      welcomeOpen: false,
      dockExpanded: false,
      forcedOpen: false,
      activeSubflow: null,
      celebration: null,
    });
    const current = get().onboarding;
    await get().persist({ ...current, dismissed: true });
  },

  markCompleted: async () => {
    set({
      welcomeOpen: false,
      dockExpanded: false,
      forcedOpen: false,
      started: false,
      activeSubflow: null,
      celebration: null,
    });
    const current = get().onboarding;
    await get().persist({
      ...current,
      dismissed: true,
      completed_at: new Date().toISOString(),
    });
  },

  setStarted: (started) => set({ started }),
  setWelcomeOpen: (open) => set({ welcomeOpen: open }),
  setDockExpanded: (expanded) => set({ dockExpanded: expanded }),
  setActiveSubflow: (subflow) => set({ activeSubflow: subflow }),
  setCelebration: (celebration) => set({ celebration }),

  openFromMenu: () => {
    set({
      forcedOpen: true,
      started: true,
      welcomeOpen: false,
      dockExpanded: true,
    });
    void get().refresh({ forceDerived: true });
  },

  startGuidedFlow: () => {
    set({
      welcomeOpen: false,
      started: true,
      dockExpanded: false,
    });
  },

  markCollected: (title) =>
    set((state) => ({
      completion: {
        ...state.completion,
        hasLibraryItem: true,
        firstItemTitle: title?.trim() || state.completion.firstItemTitle,
      },
      activeSubflow: null,
      celebration: {
        step: "library",
        title: title?.trim() ? `已收藏《${title.trim()}》` : "已添加第一部作品",
        description: "第 1 步已完成，接下来排进本周计划吧。",
      },
    })),

  markPlanned: () =>
    set((state) => ({
      completion: {
        ...state.completion,
        hasProgressOrPlan: true,
      },
      celebration: {
        step: "plan",
        title: "已加入本周计划",
        description: "第 2 步已完成，最后一步开启 AI 聊番。",
      },
    })),

  markModelReady: () =>
    set((state) => ({
      completion: {
        ...state.completion,
        hasModelConfigured: true,
      },
      celebration: {
        step: "model",
        title: "AI 模型已就绪",
        description: "回聊天页发第一句话，体验结合追番数据的对话。",
      },
    })),

  markFirstMessageSent: () =>
    set((state) => ({
      completion: {
        ...state.completion,
        hasSentFirstMessage: true,
      },
      dockExpanded: state.started ? true : state.dockExpanded,
    })),

  markTmdbConfigured: (configured) =>
    set((state) => ({
      completion: {
        ...state.completion,
        tmdbConfigured: configured,
      },
      celebration: configured
        ? {
            step: "tmdb",
            title: "TMDB 凭据已保存",
            description: "现在可以在「添加作品」里切换 TMDB 搜索电影和剧集。",
          }
        : state.celebration,
    })),

  setDisclosureAck: (version) =>
    set((state) => ({
      onboarding: {
        ...state.onboarding,
        chat_disclosure_ack_version: version,
      },
    })),
}));

/** 根据当前服务端派生状态与跳过列表，返回下一个推荐核心步骤。 */
export function resolveNextCoreStep(
  completion: DerivedCompletion,
  skippedSteps: OnboardingStep[],
  byokReady: boolean,
): GuideCoreStep | null {
  const modelReady = completion.hasModelConfigured || byokReady;
  if (!completion.hasLibraryItem && !skippedSteps.includes("library")) return "library";
  if (!completion.hasProgressOrPlan && !skippedSteps.includes("plan")) return "plan";
  if (!modelReady && !skippedSteps.includes("model")) return "model";
  return null;
}

export function countCompletedCoreSteps(
  completion: DerivedCompletion,
  byokReady: boolean,
): number {
  const modelReady = completion.hasModelConfigured || byokReady;
  return (
    (completion.hasLibraryItem ? 1 : 0) +
    (completion.hasProgressOrPlan ? 1 : 0) +
    (modelReady ? 1 : 0)
  );
}
