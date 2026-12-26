"use client";

import { create } from "zustand";

import { request } from "@/services/v2/http";
import { libraryService } from "@/services/v2/library";
import { planService } from "@/services/v2/plans";
import { progressService } from "@/services/v2/progress";
import { settingsService } from "@/services/v2/settings";
import {
  ONBOARDING_V2_PHASES,
  ONBOARDING_V2_STEP_IDS,
  ONBOARDING_V2_STEP_STATUSES,
  ONBOARDING_V2_TERMINAL_STATUSES,
  type OnboardingSettings,
  type OnboardingStep,
  type OnboardingV2Phase,
  type OnboardingV2StepId,
  type OnboardingV2StepRecord,
  type OnboardingV2StepSource,
  type OnboardingV2StepStatus,
} from "@/services/v2/types";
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

/** RFC-67 §6.1 三维状态之一：模型可用性（资格预检成功 ≠ 连通性通过）。 */
export type ModelReadiness =
  | "none"
  | "saved_unverified"
  | "trial_bound_unverified"
  | "probing"
  | "ready"
  | "failed";

export const ONBOARDING_V2_STEP_ORDER: readonly OnboardingV2StepId[] =
  ONBOARDING_V2_STEP_IDS;

const TERMINAL_V2_STATUS_SET: ReadonlySet<string> = new Set(
  ONBOARDING_V2_TERMINAL_STATUSES,
);
const VALID_V2_STATUS_SET: ReadonlySet<string> = new Set(
  ONBOARDING_V2_STEP_STATUSES,
);
const VALID_V2_PHASE_SET: ReadonlySet<string> = new Set(ONBOARDING_V2_PHASES);
const VALID_V2_STEP_SET: ReadonlySet<string> = new Set(ONBOARDING_V2_STEP_IDS);

export function isOnboardingV2StepId(
  value: unknown,
): value is OnboardingV2StepId {
  return typeof value === "string" && VALID_V2_STEP_SET.has(value);
}

export function isOnboardingV2StepStatus(
  value: unknown,
): value is OnboardingV2StepStatus {
  return typeof value === "string" && VALID_V2_STATUS_SET.has(value);
}

export function isTerminalV2StepStatus(
  status?: OnboardingV2StepStatus | null,
): boolean {
  return typeof status === "string" && TERMINAL_V2_STATUS_SET.has(status);
}

/**
 * 旧版 v1（无 schema_version: 2 且 completed_at != null 或 dismissed == true）：
 * 视为已完成/已暂停，不强行重开新引导干扰老用户（RFC-67 §6.3）。
 */
export function isLegacyV1Suppressed(onboarding: OnboardingSettings): boolean {
  return (
    onboarding.schema_version !== 2 &&
    (onboarding.completed_at != null || onboarding.dismissed === true)
  );
}

export function sanitizeV2Steps(
  raw: unknown,
): Partial<Record<OnboardingV2StepId, OnboardingV2StepRecord>> {
  const result: Partial<Record<OnboardingV2StepId, OnboardingV2StepRecord>> = {};
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return result;
  const record = raw as Record<string, unknown>;
  for (const stepId of ONBOARDING_V2_STEP_IDS) {
    const entry = record[stepId];
    if (!entry || typeof entry !== "object" || Array.isArray(entry)) continue;
    const entryRec = entry as Record<string, unknown>;
    if (!isOnboardingV2StepStatus(entryRec.status)) continue;
    const source: OnboardingV2StepSource | null =
      entryRec.source === "user" ||
      entryRec.source === "server" ||
      entryRec.source === "legacy"
        ? entryRec.source
        : null;
    result[stepId] = {
      status: entryRec.status,
      updated_at:
        typeof entryRec.updated_at === "string" ? entryRec.updated_at : null,
      source,
    };
  }
  return result;
}

/** 返回固定顺序中第一个尚未到达终态的 v2 步骤。 */
export function resolveNextV2Step(
  steps: Partial<Record<OnboardingV2StepId, OnboardingV2StepRecord>>,
): OnboardingV2StepId | null {
  for (const stepId of ONBOARDING_V2_STEP_IDS) {
    if (!isTerminalV2StepStatus(steps[stepId]?.status)) {
      return stepId;
    }
  }
  return null;
}

/** 仅当五步全部存在且均为终态（无 failed/unverified/pending/dismissed）时才算完成。 */
export function isV2StepsComplete(
  steps: Partial<Record<OnboardingV2StepId, OnboardingV2StepRecord>>,
): boolean {
  return ONBOARDING_V2_STEP_IDS.every((stepId) => {
    const status = steps[stepId]?.status;
    return isTerminalV2StepStatus(status);
  });
}

export function countCompletedV2Steps(
  steps: Partial<Record<OnboardingV2StepId, OnboardingV2StepRecord>>,
): number {
  return ONBOARDING_V2_STEP_IDS.filter((stepId) =>
    isTerminalV2StepStatus(steps[stepId]?.status),
  ).length;
}

function buildSanitizedV2Onboarding(
  base: OnboardingSettings,
  phase: OnboardingV2Phase,
  currentStep: OnboardingV2StepId | null,
  steps: Partial<Record<OnboardingV2StepId, OnboardingV2StepRecord>>,
  completedAt: string | null,
): OnboardingSettings {
  return {
    dismissed: base.dismissed,
    completed_at: completedAt,
    skipped_steps: Array.isArray(base.skipped_steps) ? [...base.skipped_steps] : [],
    chat_disclosure_ack_version: base.chat_disclosure_ack_version ?? null,
    schema_version: 2,
    phase,
    current_step: currentStep,
    steps: sanitizeV2Steps(steps),
  };
}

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

  /** RFC-67 §6.1 三维状态分离：模型可用性（独立于身份与引导进度）。 */
  modelReadiness: ModelReadiness;
  /** RFC-67 §6.2–§6.3 v2 五步引导阶段。 */
  v2Phase: OnboardingV2Phase;
  /** 当前活动的 v2 步骤；暂停时保留原题，完成时为 null。 */
  v2CurrentStep: OnboardingV2StepId | null;
  /** 五步结果映射（仅存状态/时间戳/来源，严禁凭据或草稿）。 */
  v2Steps: Partial<Record<OnboardingV2StepId, OnboardingV2StepRecord>>;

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

  /** v2 三维状态与五步引导操作（严格遵循 A9：仅终态可推进，非终态不标完成）。 */
  setModelReadiness: (readiness: ModelReadiness) => void;
  recordStepOutcome: (
    step: OnboardingV2StepId,
    status: OnboardingV2StepStatus,
    source?: OnboardingV2StepSource,
  ) => Promise<void>;
  pauseFlow: () => Promise<void>;
  resumeFlow: () => Promise<void>;
  deferModelSetup: () => Promise<void>;
  isV2Complete: () => boolean;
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
  modelReadiness: "none",
  v2Phase: "not_started",
  v2CurrentStep: null,
  v2Steps: {},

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
      modelReadiness: "none",
      v2Phase: "not_started",
      v2CurrentStep: null,
      v2Steps: {},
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
          ...(stored.schema_version === 2
            ? {
                schema_version: 2 as const,
                phase:
                  typeof stored.phase === "string" &&
                  VALID_V2_PHASE_SET.has(stored.phase)
                    ? stored.phase
                    : "not_started",
                current_step: isOnboardingV2StepId(stored.current_step)
                  ? stored.current_step
                  : null,
                steps: sanitizeV2Steps(stored.steps),
              }
            : {}),
        };

        const hydratedV2Steps =
          stored.schema_version === 2 ? sanitizeV2Steps(stored.steps) : {};
        const hydratedV2Phase: OnboardingV2Phase =
          stored.schema_version === 2
            ? typeof stored.phase === "string" &&
              VALID_V2_PHASE_SET.has(stored.phase)
              ? stored.phase
              : isV2StepsComplete(hydratedV2Steps)
                ? "completed"
                : "not_started"
            : isLegacyV1Suppressed(normalized)
              ? normalized.completed_at !== null
                ? "completed"
                : "paused"
              : "not_started";
        const hydratedV2CurrentStep: OnboardingV2StepId | null =
          stored.schema_version === 2
            ? isOnboardingV2StepId(stored.current_step)
              ? stored.current_step
              : hydratedV2Phase === "completed"
                ? null
                : resolveNextV2Step(hydratedV2Steps)
            : null;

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
            v2Phase: hydratedV2Phase,
            v2CurrentStep: hydratedV2CurrentStep,
            v2Steps:
              stored.schema_version === 2 ? hydratedV2Steps : state.v2Steps,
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

        set((state) => {
          // 资格预检或本地已保存配置不等于连通性通过（RFC-67 §6.1）。
          let nextReadiness: ModelReadiness = state.modelReadiness;
          if (state.modelReadiness !== "ready" && state.modelReadiness !== "probing") {
            if (trialActive) {
              nextReadiness = "trial_bound_unverified";
            } else if (hasLocalByokConfigured()) {
              nextReadiness = "saved_unverified";
            } else {
              nextReadiness = "none";
            }
          }

          return {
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
            modelReadiness: nextReadiness,
            v2Phase: hydratedV2Phase,
            v2CurrentStep: hydratedV2CurrentStep,
            v2Steps:
              stored.schema_version === 2 ? hydratedV2Steps : state.v2Steps,
            // 首次加载且用户未关闭、未完成全部核心步骤时自动显示 S2 起点卡。
            welcomeOpen:
              state.welcomeOpen ||
              (!state.loaded &&
                !state.started &&
                !state.forcedOpen &&
                !normalized.dismissed &&
                !allCoreDone),
          };
        });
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
      modelReadiness: "ready",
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

  setModelReadiness: (readiness) =>
    set((state) => ({
      modelReadiness: readiness,
      completion:
        readiness === "ready"
          ? { ...state.completion, hasModelConfigured: true }
          : state.completion,
    })),

  recordStepOutcome: async (step, status, source = "user") => {
    if (!isOnboardingV2StepId(step) || !isOnboardingV2StepStatus(status)) {
      return;
    }
    const state = get();
    const now = new Date().toISOString();
    const nextSteps: Partial<Record<OnboardingV2StepId, OnboardingV2StepRecord>> =
      {
        ...sanitizeV2Steps(state.v2Steps),
        [step]: {
          status,
          updated_at: now,
          source,
        },
      };

    const terminal = isTerminalV2StepStatus(status);
    const complete = terminal && isV2StepsComplete(nextSteps);
    const nextStep = complete
      ? null
      : terminal
        ? resolveNextV2Step(nextSteps)
        : step;
    const nextPhase: OnboardingV2Phase = complete
      ? "completed"
      : status === "dismissed"
        ? "paused"
        : "in_progress";
    const nextCompletedAt = complete
      ? state.onboarding.completed_at ?? now
      : null;

    const nextOnboarding = buildSanitizedV2Onboarding(
      state.onboarding,
      nextPhase,
      nextStep,
      nextSteps,
      nextCompletedAt,
    );

    set({
      v2Steps: nextSteps,
      v2Phase: nextPhase,
      v2CurrentStep: nextStep,
    });
    await get().persist(nextOnboarding);
  },

  pauseFlow: async () => {
    const state = get();
    const nextSteps = sanitizeV2Steps(state.v2Steps);
    const preservedStep =
      state.v2CurrentStep ?? resolveNextV2Step(nextSteps) ?? "appearance";
    const nextPhase: OnboardingV2Phase = isV2StepsComplete(nextSteps)
      ? "completed"
      : "paused";
    const nextOnboarding = buildSanitizedV2Onboarding(
      state.onboarding,
      nextPhase,
      nextPhase === "completed" ? null : preservedStep,
      nextSteps,
      nextPhase === "completed" ? state.onboarding.completed_at : null,
    );
    set({
      v2Phase: nextPhase,
      v2CurrentStep: nextPhase === "completed" ? null : preservedStep,
    });
    await get().persist(nextOnboarding);
  },

  resumeFlow: async () => {
    const state = get();
    const nextSteps = sanitizeV2Steps(state.v2Steps);
    if (isV2StepsComplete(nextSteps)) {
      const nextOnboarding = buildSanitizedV2Onboarding(
        state.onboarding,
        "completed",
        null,
        nextSteps,
        state.onboarding.completed_at ?? new Date().toISOString(),
      );
      set({ v2Phase: "completed", v2CurrentStep: null });
      await get().persist(nextOnboarding);
      return;
    }
    const targetStep =
      state.v2CurrentStep && !isTerminalV2StepStatus(nextSteps[state.v2CurrentStep]?.status)
        ? state.v2CurrentStep
        : resolveNextV2Step(nextSteps) ?? "appearance";
    const nextOnboarding = buildSanitizedV2Onboarding(
      state.onboarding,
      "in_progress",
      targetStep,
      nextSteps,
      null,
    );
    set({
      v2Phase: "in_progress",
      v2CurrentStep: targetStep,
    });
    await get().persist(nextOnboarding);
  },

  deferModelSetup: async () => {
    const state = get();
    const nextSteps = sanitizeV2Steps(state.v2Steps);
    const preservedStep =
      state.v2CurrentStep ?? resolveNextV2Step(nextSteps) ?? "appearance";
    const nextOnboarding = buildSanitizedV2Onboarding(
      state.onboarding,
      "paused",
      preservedStep,
      nextSteps,
      null,
    );
    set({
      v2Phase: "paused",
      v2CurrentStep: preservedStep,
    });
    await get().persist(nextOnboarding);
  },

  isV2Complete: () => isV2StepsComplete(get().v2Steps),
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
