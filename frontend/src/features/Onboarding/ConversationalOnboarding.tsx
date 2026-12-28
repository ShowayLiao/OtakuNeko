"use client";

import { Button, Modal, Select } from "antd";
import { Play } from "lucide-react";
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
  type CSSProperties,
  type FormEvent,
} from "react";

import { NekoMascot, NekoWordmark } from "@/components/brand";
import type { NekoActionId } from "@/components/brand/nekoAssets";
import { useAppTheme } from "@/components/providers/LobeProvider";
import { DataSourceSettingsCard } from "@/features/Integrations/DataSourceSettingsCard";
import {
  ModelSettingsCard,
  type ModelCardOutcome,
} from "@/features/Models/ModelSettingsCard";
import {
  canCheckProviderConnection,
  connectionCheckMessage,
  resolveCheckModel,
  trialProbeErrorMessage,
} from "@/features/Models/providerConnection";
import { isProviderAdded, PROVIDER_LIST } from "@/features/Models/providers";
import { MemorySettingsCard } from "@/features/Personal/MemorySettingsCard";
import {
  APPEARANCE_MODE_OPTIONS,
  appearanceToBackendTheme,
  formatAppearanceLabel,
  formatPrimaryColorLabel,
  isSameAppearanceValue,
  type AppearanceValue,
} from "@/features/Settings/AppearanceControl";
import {
  getHelpContent,
  HELP_TOPIC_IDS,
  type HelpDeploymentMode,
  type HelpTopicId,
} from "@/features/Settings/helpContent";
import { SETTINGS_TARGET_IDS } from "@/features/Settings/registry";
import { WebRetrievalSettingsCard } from "@/features/Settings/WebRetrievalSettingsCard";
import {
  isThemeColorActive,
  THEME_COLORS,
  type ThemeColorOption,
} from "@/lib/themeColors";
import type { WebRetrievalConfig } from "@/services/agent/client";
import { IDENTITY_CHANGED_EVENT } from "@/services/agent/identity";
import { checkModelConnection } from "@/services/agent/modelCheck";
import type { DeploymentCapabilities } from "@/services/v2/features";
import { ApiError, idempotencyKeyFor } from "@/services/v2/http";
import { settingsService } from "@/services/v2/settings";
import type { TrialStatusResponse } from "@/services/v2/trial";
import type {
  OnboardingV2StepId,
  OnboardingV2StepStatus,
  PrivacySettings,
  WebRetrievalSettings,
} from "@/services/v2/types";
import { useApiStore, type ProviderKey } from "@/store/useApiStore";
import { useChatModelStore } from "@/store/useChatModelStore";
import { useAuthStore } from "@/stores/useAuthStore";
import { useFeatureStore } from "@/stores/useFeatureStore";
import {
  formatMicroCny,
  MANAGED_TRIAL_PROVIDER,
  useTrialStore,
} from "@/stores/useTrialStore";
import styles from "./ConversationalOnboarding.module.css";
import {
  animateCatFlip,
  enterElement,
  spawnOutgoingStageClone,
} from "./onboardingMotion";
import {
  countCompletedV2Steps,
  isLegacyV1Suppressed,
  isTerminalV2StepStatus,
  isV2StepsComplete,
  ONBOARDING_V2_STEP_ORDER,
  resolveNextV2Step,
  useOnboardingStore,
} from "./useOnboardingStore";

export interface OnboardingExploreCardItem {
  readonly id: "search" | "taste" | "collect" | "schedule";
  readonly mascotAction: NekoActionId;
  readonly title: string;
  readonly description: string;
  readonly prompt: string;
}

/** 第三幕四张探索卡：点击仅预填草稿，零自动发送、零业务写入。 */
export const ONBOARDING_EXPLORE_CARDS: readonly OnboardingExploreCardItem[] = [
  {
    id: "search",
    mascotAction: "17",
    title: "搜索作品",
    description: "找一部适合今晚看的动画",
    prompt: "帮我搜索几部高口碑的近期新番",
  },
  {
    id: "taste",
    mascotAction: "09",
    title: "分析我的喜好",
    description: "聊聊你最近喜欢的作品",
    prompt: "根据我的收藏分析一下我的观影喜好",
  },
  {
    id: "collect",
    mascotAction: "04",
    title: "添加作品到收藏",
    description: "记下下一部想看的番",
    prompt: "我想把一部刚看完的作品添加到收藏",
  },
  {
    id: "schedule",
    mascotAction: "19",
    title: "加入时间表",
    description: "安排本周的追番时间",
    prompt: "帮我把正在追的作品加入本周观看时间表",
  },
] as const;

/** 精选 5 枚预设主题色（全部来自 THEME_COLORS 单一配置源）。 */
const ONBOARDING_SWATCH_KEYS = [
  "geekblue",
  "purple",
  "magenta",
  "orange",
  "green",
] as const;

const ONBOARDING_COLOR_SWATCHES: readonly ThemeColorOption[] =
  ONBOARDING_SWATCH_KEYS.map(
    (key) => THEME_COLORS.find((c) => c.value === key) ?? THEME_COLORS[0],
  );

/** 第二幕各步骤对应的底部输入框占位提示（零额外高度，引导用户随时直接提问）。 */
export const ONBOARDING_STEP_PLACEHOLDERS: Readonly<
  Record<OnboardingV2StepId, string>
> = {
  appearance: "有疑问直接问我，比如「深色模式和跟随系统有什么区别？」…",
  bangumi: "有疑问直接问我，比如「不绑 Bangumi 也能查番吗？」…",
  tmdb: "有疑问直接问我，比如「我只看日漫需要配 TMDB 吗？」…",
  web_search: "有疑问直接问我，比如「网页检索会怎么计费？」…",
  memory: "有疑问直接问我，比如「开启记忆后会记住什么？」…",
};

interface StepMeta {
  label: string;
  question: string;
  greeting: string;
  topicId: HelpTopicId;
  quickQuestions: readonly string[];
}

const STEP_META: Readonly<Record<OnboardingV2StepId, StepMeta>> = {
  appearance: {
    label: "外观",
    question: "你喜欢哪种界面？",
    greeting:
      "欢迎来到 NekoMeow！我是小喵，先带你做几项简单偏好设置；拿不准可以点「如何选择？」，也可以直接在下方输入框问我。",
    topicId: HELP_TOPIC_IDS.APPEARANCE,
    quickQuestions: ["这步会收费吗？", "之后怎么修改？"],
  },
  bangumi: {
    label: "Bangumi",
    question: "想怎么使用 Bangumi？",
    greeting:
      "你平时用 Bangumi 记追番进度吗？关联后可同步收藏与进度，拿不准可以点「如何选择？」，也可以直接在下方输入框问我。",
    topicId: HELP_TOPIC_IDS.BANGUMI,
    quickQuestions: ["怎么获取令牌？", "之后如何解绑？"],
  },
  tmdb: {
    label: "TMDB",
    question: "想接入 TMDB 吗？",
    greeting:
      "如果你还看电影和剧集，TMDB 能补充丰富海报与资料；拿不准可以点「如何选择？」，也可以直接在下方输入框问我。",
    topicId: HELP_TOPIC_IDS.TMDB,
    quickQuestions: ["在哪里获取 Token？", "是否收费？"],
  },
  web_search: {
    label: "网页检索",
    question: "需要时，可以搜索网页吗？",
    greeting:
      "作品库查不到最新资讯时可按需开启网页检索，拿不准可以点「如何选择？」，也可以直接在下方输入框问我。",
    topicId: HELP_TOPIC_IDS.WEB_RETRIEVAL,
    quickQuestions: ["会收费吗？", "如何关闭或撤销？"],
  },
  memory: {
    label: "记忆与隐私",
    question: "要开启偏好记忆吗？",
    greeting:
      "最后一题：下次聊番时希望我记住你的偏好吗？拿不准可以点「如何选择？」，也可以直接在下方输入框问我。",
    topicId: HELP_TOPIC_IDS.MEMORY,
    quickQuestions: ["会记住哪些内容？", "如何关闭？"],
  },
};

const REDUCED_MOTION_QUERY = "(prefers-reduced-motion: reduce)";

function subscribeReducedMotion(callback: () => void): () => void {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return () => {};
  }
  const mql = window.matchMedia(REDUCED_MOTION_QUERY);
  if (typeof mql.addEventListener === "function") {
    mql.addEventListener("change", callback);
    return () => mql.removeEventListener("change", callback);
  }
  return () => {};
}

function getReducedMotionSnapshot(): boolean {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return false;
  }
  return window.matchMedia(REDUCED_MOTION_QUERY).matches;
}

function getReducedMotionServerSnapshot(): boolean {
  return false;
}

function usePrefersReducedMotion(override?: boolean): boolean {
  const systemReduced = useSyncExternalStore(
    subscribeReducedMotion,
    getReducedMotionSnapshot,
    getReducedMotionServerSnapshot,
  );
  return override !== undefined ? override : systemReduced;
}

/** 仅依据新鲜且非过期的服务端能力快照判定某一步是否被服务端明确禁用。 */
function getServerConfirmedUnavailableReason(
  step: OnboardingV2StepId,
  snapshot: {
    stale: boolean;
    capabilities: DeploymentCapabilities | null;
    byId: ReadonlyMap<string, { access?: string }>;
  } | null,
): string | null {
  if (!snapshot || snapshot.stale || !snapshot.capabilities) {
    return null;
  }
  const caps = snapshot.capabilities;
  const deploymentMode = caps.deployment_mode;

  if (step === "bangumi") {
    if (
      deploymentMode === "server_multi_user" &&
      caps.personal_bangumi === false
    ) {
      return "当前云端部署未开放个人 Bangumi 账户绑定";
    }
    if (
      deploymentMode === "local_single_user" &&
      snapshot.byId.get("data_sources")?.access === "unavailable"
    ) {
      return "当前本机部署未开放数据源能力";
    }
  }
  if (step === "tmdb") {
    if (
      deploymentMode === "server_multi_user" &&
      caps.personal_tmdb === false
    ) {
      return "当前云端部署未开放个人 TMDB 凭据配置";
    }
    if (
      deploymentMode === "local_single_user" &&
      snapshot.byId.get("data_sources")?.access === "unavailable"
    ) {
      return "当前本机部署未开放数据源能力";
    }
  }
  if (step === "web_search" && caps.web_retrieval?.available === false) {
    return "当前部署未开放网页检索能力";
  }
  return null;
}

function redeemErrorMessage(error: unknown): string {
  const code = error instanceof ApiError ? error.code : "request_failed";
  switch (code) {
    case "invalid_invite_code":
      return "邀请码无效，请核对后重试。";
    case "invite_code_expired":
      return "该邀请码已过期。";
    case "invite_code_revoked":
      return "该邀请码已作废。";
    case "invite_code_already_used":
      return "该邀请码已被使用。";
    case "invite_code_limit_reached":
    case "trial_user_limit_reached":
      return "当前账号已绑定过体验邀请码（单人限领一次）。";
    case "trial_profile_unavailable":
      return "该邀请码对应的体验模型档位当前不可用，请联系管理员核对。";
    case "trial_profile_mismatch":
      return "当前账号已绑定其他体验模型档位，无法混用。";
    case "trial_service_paused":
      return "官方体验服务已暂停，请稍后再试或切换个人模型。";
    case "trial_service_disabled":
      return "当前部署未开启官方体验通道。";
    case "rate_limited": {
      const seconds = error instanceof ApiError ? error.retryAfterSeconds : null;
      return seconds !== null && seconds > 0
        ? `操作过于频繁，请在 ${seconds} 秒后重试。`
        : "操作过于频繁，请稍后重试。";
    }
    default:
      return "兑换失败，请确认网络连接后重试。";
  }
}

function buildLocalHelpAnswer(
  topicId: HelpTopicId,
  question: string | null,
  deploymentMode?: HelpDeploymentMode,
): string {
  const entry = getHelpContent(topicId, deploymentMode);
  if (!question) {
    return `${entry.purpose} ${entry.costAndQuota}`;
  }
  const q = question.toLowerCase();
  if (/费|钱|额|计费|免费|cost|quota/.test(q)) {
    return `${entry.title} · 费用与额度：${entry.costAndQuota}`;
  }
  if (/哪|获取|申请|token|key|邀请码|令牌/.test(q)) {
    return `${entry.title} · 在哪里获取：${entry.whereToGet}`;
  }
  if (/失败|报错|超时|连不上|错误/.test(q)) {
    return `${entry.title} · 失败排查：${entry.failureGuidance}`;
  }
  if (/撤|关|删|解绑|移除|修改/.test(q)) {
    return `${entry.title} · 如何调整或关闭：${entry.howToRevoke}`;
  }
  if (/必填|必须|跳过/.test(q)) {
    return `${entry.title} · 是否必填：${entry.required}`;
  }
  return `${entry.title}：${entry.purpose} ${entry.howToFill}（${entry.costAndQuota}）`;
}

function hasAnyConfiguredByok(): boolean {
  const config = useApiStore.getState().config;
  return Object.entries(config).some(([provider, entry]) => {
    if (!entry || !entry.enabled) return false;
    return provider === "ollama" || Boolean(entry.apiKey.trim());
  });
}

type TalkEntry =
  | { id: string; kind: "me"; text: string }
  | { id: string; kind: "reply"; text: string; source: "local" | "remote" };

type ActiveModalType = "byok" | "bangumi" | "tmdb" | "web_search" | "memory" | null;

export interface OnboardingLiveMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  step?: OnboardingV2StepId;
}

export interface ConversationalOnboardingProps {
  sessionId: string;
  /** 可选：稳定实例键，避免第二幕首次提问懒创建会话时重挂载丢失预览/草稿。 */
  instanceKey?: string;
  /** 当前输入框草稿（第三幕探索卡点击时若非空先弹内联替换确认）。 */
  currentDraft?: string;
  /** 第三幕探索卡点击仅调用此回调预填草稿（零自动发送、零业务写入）。 */
  onPrefillPrompt: (text: string) => void;
  /** 幕次变化回调（1=欢迎连接，2=五步对话，3=完成探索），供宿主联动输入框占位与发送行为。 */
  onActChange?: (act: 1 | 2 | 3) => void;
  /** 第二幕当前活动步骤变化回调，供宿主动态更新底部输入框占位文案。 */
  onActiveStepChange?: (step: OnboardingV2StepId | null) => void;
  /** 第二幕期间通过底部 ChatInput 发起的真实对话消息，直接渲染进 `.talk`。 */
  liveMessages?: readonly OnboardingLiveMessage[];
  /** 第二幕真实对话流式文本（可选；若 liveMessages 末条尚未含正文时用于展示）。 */
  liveStreamingText?: string;
  /** 第二幕真实对话是否处于等待/流式生成态。 */
  liveThinking?: boolean;
  /** 可选：非阻塞追问帮助回调（普通聊天追问，不清空表单、不推进步骤）。 */
  onSendFollowUp?: (
    question: string,
    context: {
      step: OnboardingV2StepId;
      topicId: HelpTopicId;
      requestId: number;
    },
  ) => Promise<string | void> | string | void;
  /** 暂停引导或选择「暂时不用 AI」时通知宿主。 */
  onPause?: () => void;
  onOpenKeyDialog?: () => void;
  onOpenMemorySettings?: () => void;
  /** 可选：卡片初始快照透传（方便宿主预取或离线测试注入）。 */
  initialAppearance?: AppearanceValue;
  initialWebRetrievalConfig?: WebRetrievalConfig;
  initialWebRetrievalPreferences?: WebRetrievalSettings;
  initialPrivacy?: PrivacySettings;
  /** 从帮助菜单主动重入时为 true，可绕过旧版 v1 抑制与暂停态。 */
  forceOpen?: boolean;
  /** 可选：覆盖系统 prefers-reduced-motion 检测。 */
  reducedMotion?: boolean;
  className?: string;
}

/**
 * AI 原生三幕式对话新手引导（RFC-67 §0/§5/§6/§8 & #58 A1–A15）：
 * - 第一幕（居中欢迎）：柔和光晕 + 108px 招手猫 + 字标 + 紧凑连接卡（体验邀请码 / 个人模型弹窗）。
 * - 第二幕（对话线程）：猫咪 FLIP 飞入 48px 头像位，`.talk` 对话流 + 紧凑单屏 `.ask` 浮动卡，点击「如何选择？」在对话流中直接追答，凭据类步骤以专用弹窗承载。
 * - 第三幕（居中探索）：猫咪 FLIP 飞回 108px 居中位 + 2×2 动态小猫探索卡（仅预填草稿，零自动发送）。
 */
export function ConversationalOnboarding(props: ConversationalOnboardingProps) {
  const identityEpoch = useAuthStore((s) => s.identityEpoch);
  return (
    <ConversationalOnboardingInner
      key={`${identityEpoch}:${props.instanceKey ?? props.sessionId}`}
      identityEpoch={identityEpoch}
      {...props}
    />
  );
}

function ConversationalOnboardingInner({
  identityEpoch,
  sessionId,
  currentDraft = "",
  onPrefillPrompt,
  onActChange,
  onActiveStepChange,
  liveMessages,
  liveStreamingText,
  liveThinking = false,
  onSendFollowUp,
  onPause,
  onOpenKeyDialog,
  onOpenMemorySettings,
  initialAppearance,
  initialWebRetrievalConfig,
  initialWebRetrievalPreferences,
  initialPrivacy,
  forceOpen = false,
  reducedMotion,
  className,
}: ConversationalOnboardingProps & { identityEpoch: number }) {
  const isReducedMotion = usePrefersReducedMotion(reducedMotion);
  const authStatus = useAuthStore((s) => s.status);
  const featureSnapshot = useFeatureStore((s) => s.snapshot);
  const deploymentMode = featureSnapshot?.capabilities?.deployment_mode;
  const trialCap = featureSnapshot?.capabilities?.trial_model ?? null;
  const trialAvailable = Boolean(trialCap?.available);

  const {
    appearance: currentAppearance,
    primaryColor: currentPrimaryColor,
    savedAppearance,
    savedPrimaryColor,
    setAppearance,
    setPrimaryColor,
    setPreviewOverride,
    clearPreviewOverride,
  } = useAppTheme();

  const apiConfig = useApiStore((s) => s.config);
  const setChatSelection = useChatModelStore((s) => s.setSelection);
  const trialData = useTrialStore((s) => s.data);
  const loadTrial = useTrialStore((s) => s.load);
  const refreshTrial = useTrialStore((s) => s.refresh);
  const redeemTrial = useTrialStore((s) => s.redeem);

  const onboarding = useOnboardingStore((s) => s.onboarding);
  const modelReadiness = useOnboardingStore((s) => s.modelReadiness);
  const v2Phase = useOnboardingStore((s) => s.v2Phase);
  const v2CurrentStep = useOnboardingStore((s) => s.v2CurrentStep);
  const v2Steps = useOnboardingStore((s) => s.v2Steps);
  const setModelReadiness = useOnboardingStore((s) => s.setModelReadiness);
  const recordStepOutcome = useOnboardingStore((s) => s.recordStepOutcome);
  const pauseFlow = useOnboardingStore((s) => s.pauseFlow);
  const resumeFlow = useOnboardingStore((s) => s.resumeFlow);
  const deferModelSetup = useOnboardingStore((s) => s.deferModelSetup);

  const hasAddedByok = useMemo(
    () =>
      PROVIDER_LIST.some((meta) =>
        isProviderAdded(meta.key, apiConfig[meta.key]),
      ),
    [apiConfig],
  );

  const defaultProviderKey: ProviderKey = useMemo(() => {
    const added = PROVIDER_LIST.find((meta) =>
      isProviderAdded(meta.key, apiConfig[meta.key]),
    );
    return added?.key ?? "deepseek";
  }, [apiConfig]);

  // Act 1 状态：未手动切换前随 trialAvailable 异步就绪自动优先展示「体验邀请码」
  const [connectTabOverride, setConnectTabOverride] = useState<
    "trial" | "byok" | null
  >(null);
  const defaultConnectTab: "trial" | "byok" =
    trialAvailable && !hasAddedByok ? "trial" : "byok";
  const effectiveConnectTab: "trial" | "byok" =
    connectTabOverride === "trial" && !trialAvailable
      ? "byok"
      : (connectTabOverride ?? defaultConnectTab);
  const [selectedProvider, setSelectedProvider] =
    useState<ProviderKey>(defaultProviderKey);
  const [inviteCode, setInviteCode] = useState("");
  const [connectPhase, setConnectPhase] = useState<
    "idle" | "redeeming" | "probing" | "success"
  >("idle");
  const [connectError, setConnectError] = useState<string | null>(null);
  const [activeModal, setActiveModal] = useState<ActiveModalType>(null);

  // Act 2 外观草稿状态（零副作用预览，直到点击「就用这个」才落盘）
  const resolvedSavedAppearance: AppearanceValue = useMemo(
    () =>
      initialAppearance ?? {
        appearance: savedAppearance ?? currentAppearance,
        primaryColor: savedPrimaryColor ?? currentPrimaryColor,
      },
    [
      currentAppearance,
      currentPrimaryColor,
      initialAppearance,
      savedAppearance,
      savedPrimaryColor,
    ],
  );
  const [appearanceDraft, setAppearanceDraft] = useState<AppearanceValue>(
    resolvedSavedAppearance,
  );
  const [stepBusy, setStepBusy] = useState(false);
  const [stepError, setStepError] = useState<string | null>(null);

  // Act 2 对话线程追问与步骤回显摘要
  const [stepSummaries, setStepSummaries] = useState<
    Partial<Record<OnboardingV2StepId, string>>
  >({});
  const [talkByStep, setTalkByStep] = useState<
    Partial<Record<OnboardingV2StepId, TalkEntry[]>>
  >({});
  const [helpRevealedStep, setHelpRevealedStep] =
    useState<OnboardingV2StepId | null>(null);

  // Act 3 草稿替换确认
  const [pendingReplacePrompt, setPendingReplacePrompt] = useState<string | null>(
    null,
  );

  // 动效与异步守卫 refs
  const stageRef = useRef<HTMLDivElement | null>(null);
  const catRef = useRef<HTMLSpanElement | null>(null);
  const talkRef = useRef<HTMLDivElement | null>(null);
  const lastCatRectRef = useRef<DOMRect | null>(null);
  const prevLayoutStateRef = useRef<{
    act: string;
    step: OnboardingV2StepId | null;
  }>({ act: "", step: null });
  const outgoingCleanupRef = useRef<(() => void) | null>(null);
  const talkOverflowTimerRef = useRef<number | null>(null);
  const probeGenRef = useRef(0);
  const probeAbortRef = useRef<AbortController | null>(null);
  const followUpSeqRef = useRef(0);
  const activeStepRef = useRef<OnboardingV2StepId | null>(null);
  const autoUnavailableDoneRef = useRef<Set<string>>(new Set());
  const hasOwnedPreviewRef = useRef(false);
  const writeKeysRef = useRef<Map<string, string>>(new Map());

  const allComplete = useMemo(() => isV2StepsComplete(v2Steps), [v2Steps]);
  const completedCount = useMemo(() => countCompletedV2Steps(v2Steps), [v2Steps]);
  const legacySuppressed = useMemo(
    () => isLegacyV1Suppressed(onboarding),
    [onboarding],
  );

  // 决定当前幕次：仅五项全终态 -> explore；模型未 ready -> welcome；否则 steps。
  const act: "hidden" | "paused" | "welcome" | "steps" | "explore" = useMemo(() => {
    if (!forceOpen && legacySuppressed) return "hidden";
    if (allComplete) return "explore";
    if (v2Phase === "paused" && !forceOpen) return "paused";
    if (modelReadiness !== "ready") return "welcome";
    return "steps";
  }, [allComplete, forceOpen, legacySuppressed, modelReadiness, v2Phase]);

  const activeStep: OnboardingV2StepId | null = useMemo(() => {
    if (act !== "steps") return null;
    if (
      v2CurrentStep &&
      !isTerminalV2StepStatus(v2Steps[v2CurrentStep]?.status)
    ) {
      return v2CurrentStep;
    }
    return resolveNextV2Step(v2Steps);
  }, [act, v2CurrentStep, v2Steps]);

  const activeStepIndex = activeStep
    ? ONBOARDING_V2_STEP_ORDER.indexOf(activeStep)
    : -1;
  const prevStepSummary = useMemo(() => {
    if (activeStepIndex <= 0) return null;
    for (let i = activeStepIndex - 1; i >= 0; i -= 1) {
      const prevId = ONBOARDING_V2_STEP_ORDER[i];
      if (stepSummaries[prevId]) return stepSummaries[prevId];
    }
    return null;
  }, [activeStepIndex, stepSummaries]);

  const unavailableNotices = useMemo(() => {
    const notices: string[] = [];
    for (const stepId of ONBOARDING_V2_STEP_ORDER) {
      const entry = v2Steps[stepId];
      if (entry?.status === "unavailable" && entry.source === "server") {
        const reason =
          getServerConfirmedUnavailableReason(stepId, featureSnapshot) ??
          "当前部署未开放此项能力";
        notices.push(`${STEP_META[stepId].label}：${reason}，已自动跳过`);
      }
    }
    return notices;
  }, [featureSnapshot, v2Steps]);

  const clearOwnedPreview = useCallback(() => {
    if (!hasOwnedPreviewRef.current) return;
    hasOwnedPreviewRef.current = false;
    clearPreviewOverride();
  }, [clearPreviewOverride]);

  const cancelInFlightProbe = useCallback(() => {
    probeGenRef.current += 1;
    probeAbortRef.current?.abort();
    probeAbortRef.current = null;
  }, []);

  const captureBeforeActTransition = useCallback(
    (direction: "up" | "down") => {
      if (catRef.current) {
        lastCatRectRef.current = catRef.current.getBoundingClientRect();
      }
      outgoingCleanupRef.current?.();
      outgoingCleanupRef.current = spawnOutgoingStageClone(
        stageRef.current,
        direction,
        isReducedMotion,
      );
    },
    [isReducedMotion],
  );

  // 加载体验通道状态（仅认证且云端可用时）
  useEffect(() => {
    if (act === "welcome" && authStatus === "authenticated" && trialAvailable) {
      void loadTrial();
    }
  }, [act, authStatus, loadTrial, trialAvailable]);

  // 卸载或切号时清理预览覆层、活跃探测与克隆动画
  useEffect(() => {
    const handleIdentityChanged = () => {
      cancelInFlightProbe();
      clearOwnedPreview();
      setActiveModal(null);
      setConnectPhase("idle");
      setConnectError(null);
    };
    window.addEventListener(IDENTITY_CHANGED_EVENT, handleIdentityChanged);
    return () => {
      window.removeEventListener(IDENTITY_CHANGED_EVENT, handleIdentityChanged);
      cancelInFlightProbe();
      clearOwnedPreview();
      outgoingCleanupRef.current?.();
      if (talkOverflowTimerRef.current !== null) {
        window.clearTimeout(talkOverflowTimerRef.current);
      }
    };
  }, [cancelInFlightProbe, clearOwnedPreview]);

  useEffect(() => {
    if (!onActChange) return;
    if (act === "welcome") onActChange(1);
    else if (act === "steps") onActChange(2);
    else if (act === "explore") onActChange(3);
  }, [act, onActChange]);

  useEffect(() => {
    activeStepRef.current = activeStep;
    followUpSeqRef.current += 1;
    setStepError(null);
    onActiveStepChange?.(activeStep);
  }, [activeStep, onActiveStepChange]);

  // 服务端新鲜能力快照明确确认不可用时，自动记录 unavailable（source="server"）；
  // 快照缺失或 stale（加载失败）时绝不自动推进。
  useEffect(() => {
    if (act !== "steps" || !activeStep) return;
    if (v2Steps[activeStep]?.status === "unavailable") return;
    const reason = getServerConfirmedUnavailableReason(
      activeStep,
      featureSnapshot,
    );
    if (!reason) return;
    const guardKey = `${identityEpoch}:${activeStep}`;
    if (autoUnavailableDoneRef.current.has(guardKey)) return;
    autoUnavailableDoneRef.current.add(guardKey);
    void recordStepOutcome(activeStep, "unavailable", "server");
  }, [act, activeStep, featureSnapshot, identityEpoch, recordStepOutcome, v2Steps]);

  // 追踪猫咪最新矩形，确保窗口尺寸变化后 FLIP 起点依然精准
  useEffect(() => {
    const updateRect = () => {
      if (catRef.current) {
        lastCatRectRef.current = catRef.current.getBoundingClientRect();
      }
    };
    window.addEventListener("resize", updateRect);
    return () => window.removeEventListener("resize", updateRect);
  }, []);

  // 三幕 FLIP 飞行与错峰入场动画
  useLayoutEffect(() => {
    if (act === "hidden" || act === "paused") {
      prevLayoutStateRef.current = { act, step: null };
      return;
    }

    const prev = prevLayoutStateRef.current;
    const isActChange = prev.act !== "" && prev.act !== act;
    const isStepChange =
      act === "steps" && prev.act === "steps" && prev.step !== activeStep;
    const oldCatRect = isActChange ? lastCatRectRef.current : null;
    const baseDelay = isActChange && oldCatRect ? 400 : 0;

    if (isActChange && oldCatRect && catRef.current) {
      if (act === "steps" && talkRef.current && !isReducedMotion) {
        const talkEl = talkRef.current;
        talkEl.style.overflow = "visible";
        if (talkOverflowTimerRef.current !== null) {
          window.clearTimeout(talkOverflowTimerRef.current);
        }
        talkOverflowTimerRef.current = window.setTimeout(() => {
          talkEl.style.overflow = "";
          talkOverflowTimerRef.current = null;
        }, 760);
      }
      animateCatFlip(catRef.current, oldCatRect, isReducedMotion);
    }

    if (stageRef.current && (prev.act === "" || isActChange || isStepChange)) {
      if (act === "welcome" || act === "explore") {
        const heroEls = stageRef.current.querySelectorAll("[data-animate-hero]");
        heroEls.forEach((el, index) => {
          enterElement(el, 18, 550, baseDelay + 65 * index, isReducedMotion);
        });
        if (act === "explore") {
          const tileEls =
            stageRef.current.querySelectorAll("[data-animate-tile]");
          tileEls.forEach((el, index) => {
            enterElement(
              el,
              25,
              520,
              baseDelay + 220 + index * 85,
              isReducedMotion,
            );
          });
        }
      } else if (act === "steps") {
        const msgEl = stageRef.current.querySelector("[data-animate-msg]");
        const askEl = stageRef.current.querySelector("[data-animate-ask]");
        enterElement(msgEl, 14, 460, baseDelay, isReducedMotion);
        enterElement(askEl, 38, 540, baseDelay + 260, isReducedMotion);
      }
    }

    if (catRef.current) {
      lastCatRectRef.current = catRef.current.getBoundingClientRect();
    }
    prevLayoutStateRef.current = { act, step: activeStep };
  }, [act, activeStep, isReducedMotion]);

  // 对话线程有新追问、本地帮助或实时 AI 回复时自动滚动到底部
  const currentTalkEntries = useMemo(
    () => (activeStep ? (talkByStep[activeStep] ?? []) : []),
    [activeStep, talkByStep],
  );
  const visibleLiveMessages = useMemo(() => {
    if (!activeStep || !liveMessages || liveMessages.length === 0) return [];
    return liveMessages.filter((msg) => !msg.step || msg.step === activeStep);
  }, [activeStep, liveMessages]);
  const lastLiveContentLength =
    visibleLiveMessages.length > 0
      ? visibleLiveMessages[visibleLiveMessages.length - 1].content.length
      : 0;
  useEffect(() => {
    if (
      talkRef.current &&
      (currentTalkEntries.length > 0 ||
        visibleLiveMessages.length > 0 ||
        Boolean(liveStreamingText) ||
        liveThinking)
    ) {
      talkRef.current.scrollTop = talkRef.current.scrollHeight;
    }
  }, [
    currentTalkEntries,
    visibleLiveMessages.length,
    lastLiveContentLength,
    liveStreamingText,
    liveThinking,
  ]);

  // ---- Act 1：体验邀请码串行校验与探测 ----
  const runTrialProbe = useCallback(
    async (
      boundSnapshot: TrialStatusResponse,
      options: { afterRedeem: boolean },
    ) => {
      cancelInFlightProbe();
      const generation = probeGenRef.current;
      const controller = new AbortController();
      probeAbortRef.current = controller;

      setConnectPhase("probing");
      setConnectError(null);
      setModelReadiness("probing");

      try {
        await checkModelConnection(
          { mode: "managed_trial" },
          null,
          controller.signal,
        );
        if (generation !== probeGenRef.current) return;
        const latest = (await refreshTrial()) ?? boundSnapshot;
        if (generation !== probeGenRef.current) return;

        const modelId =
          latest.model_name || latest.profile || MANAGED_TRIAL_PROVIDER;
        if (options.afterRedeem) {
          window.dispatchEvent(new Event("guide:redeemed"));
        }
        if (!hasAnyConfiguredByok() || !useChatModelStore.getState().selection) {
          setChatSelection(modelId, MANAGED_TRIAL_PROVIDER);
        }
        setConnectPhase("success");
        captureBeforeActTransition("up");
        setModelReadiness("ready");
      } catch (err) {
        if (generation !== probeGenRef.current) return;
        if (err instanceof DOMException && err.name === "AbortError") return;
        await refreshTrial();
        if (generation !== probeGenRef.current) return;

        const reason = trialProbeErrorMessage(err);
        setConnectPhase("idle");
        setConnectError(
          options.afterRedeem
            ? `${reason} 邀请码绑定已保留，点击「重新测试连接」即可重测，无需重复兑换。`
            : reason,
        );
        setModelReadiness("trial_bound_unverified");
      } finally {
        if (generation === probeGenRef.current) {
          probeAbortRef.current = null;
        }
      }
    },
    [
      cancelInFlightProbe,
      captureBeforeActTransition,
      refreshTrial,
      setChatSelection,
      setModelReadiness,
    ],
  );

  const handleTrialSubmit = useCallback(
    async (event?: FormEvent) => {
      event?.preventDefault();
      if (connectPhase === "redeeming" || connectPhase === "probing") return;

      const trialPaused = Boolean(trialCap?.paused || trialData?.paused);
      if (trialPaused) {
        setConnectError("官方体验服务当前已暂停，请切换个人模型继续。");
        return;
      }

      // 已绑定但尚未验证通过：仅重跑第二步响应探测，绝不重复兑换
      if (trialData?.bound) {
        if (trialData.status === "exhausted" || trialData.status === "suspended") {
          setConnectError("体验额度已不可用，请切换「个人模型」继续。");
          return;
        }
        await runTrialProbe(trialData, { afterRedeem: false });
        return;
      }

      const trimmed = inviteCode.trim();
      if (!trimmed) {
        setConnectError("请先输入体验邀请码。");
        return;
      }

      cancelInFlightProbe();
      setConnectPhase("redeeming");
      setConnectError(null);

      let boundResponse: TrialStatusResponse;
      try {
        boundResponse = await redeemTrial(trimmed);
        setInviteCode("");
      } catch (err) {
        setConnectPhase("idle");
        setConnectError(redeemErrorMessage(err));
        return;
      }

      await runTrialProbe(boundResponse, { afterRedeem: true });
    },
    [
      cancelInFlightProbe,
      connectPhase,
      inviteCode,
      redeemTrial,
      runTrialProbe,
      trialCap?.paused,
      trialData,
    ],
  );

  // ---- Act 1：已配置个人模型直接探测 ----
  const selectedProviderConfig = apiConfig[selectedProvider];
  const selectedProviderAdded = isProviderAdded(
    selectedProvider,
    selectedProviderConfig,
  );

  const handleQuickByokProbe = useCallback(async () => {
    if (connectPhase === "probing") return;
    if (
      !canCheckProviderConnection(selectedProvider, selectedProviderConfig, false)
    ) {
      setActiveModal("byok");
      return;
    }
    const target = resolveCheckModel(
      selectedProvider,
      selectedProviderConfig,
      useChatModelStore.getState().selection,
    );
    const credential =
      selectedProvider === "ollama"
        ? selectedProviderConfig.apiKey.trim() || "ollama"
        : selectedProviderConfig.apiKey.trim();

    cancelInFlightProbe();
    const generation = probeGenRef.current;
    const controller = new AbortController();
    probeAbortRef.current = controller;

    setConnectPhase("probing");
    setConnectError(null);
    setModelReadiness("probing");

    try {
      await checkModelConnection(target, credential, controller.signal);
      if (generation !== probeGenRef.current) return;
      setChatSelection(target.name, selectedProvider);
      setConnectPhase("success");
      captureBeforeActTransition("up");
      setModelReadiness("ready");
    } catch (err) {
      if (generation !== probeGenRef.current) return;
      if (err instanceof DOMException && err.name === "AbortError") return;
      setConnectPhase("idle");
      setConnectError(connectionCheckMessage(err, target.name));
      setModelReadiness("failed");
    } finally {
      if (generation === probeGenRef.current) {
        probeAbortRef.current = null;
      }
    }
  }, [
    cancelInFlightProbe,
    captureBeforeActTransition,
    connectPhase,
    selectedProvider,
    selectedProviderConfig,
    setChatSelection,
    setModelReadiness,
  ]);

  const handleModelCardOutcome = useCallback(
    (outcome: ModelCardOutcome) => {
      if (outcome === "saved") {
        setActiveModal(null);
        setConnectError(null);
        setConnectPhase("success");
        captureBeforeActTransition("up");
        setModelReadiness("ready");
      } else if (outcome === "unverified") {
        setModelReadiness("trial_bound_unverified");
      } else if (outcome === "failed") {
        setModelReadiness("failed");
      } else if (outcome === "skipped") {
        setActiveModal(null);
        void deferModelSetup();
        onPause?.();
      }
    },
    [captureBeforeActTransition, deferModelSetup, onPause, setModelReadiness],
  );

  const handleDeferModel = useCallback(() => {
    clearOwnedPreview();
    void deferModelSetup();
    onPause?.();
  }, [clearOwnedPreview, deferModelSetup, onPause]);

  const handlePause = useCallback(() => {
    clearOwnedPreview();
    setActiveModal(null);
    void pauseFlow();
    onPause?.();
  }, [clearOwnedPreview, onPause, pauseFlow]);

  const handleResume = useCallback(() => {
    void resumeFlow();
  }, [resumeFlow]);

  // ---- Act 2：统一推进步骤 + 记录摘要 + 最后一步触发 FLIP 飞回居中 ----
  const commitStepOutcome = useCallback(
    async (
      step: OnboardingV2StepId,
      outcome: OnboardingV2StepStatus,
      summaryText?: string,
      source: "user" | "server" = "user",
    ) => {
      if (summaryText) {
        setStepSummaries((prev) => ({ ...prev, [step]: summaryText }));
      }
      // 判断本次提交后是否五步全部到达终态，若是则先截获 Act 2 离场克隆与猫咪矩形
      if (isTerminalV2StepStatus(outcome)) {
        const projected = {
          ...v2Steps,
          [step]: { status: outcome, updated_at: null, source },
        };
        if (isV2StepsComplete(projected)) {
          captureBeforeActTransition("down");
        }
      }
      await recordStepOutcome(step, outcome, source);
    },
    [captureBeforeActTransition, recordStepOutcome, v2Steps],
  );

  // ---- Act 2 Step 0：外观零副作用预览与确认保存 ----
  const appearanceHasDiff = useMemo(
    () => !isSameAppearanceValue(resolvedSavedAppearance, appearanceDraft),
    [appearanceDraft, resolvedSavedAppearance],
  );

  const handlePreviewAppearance = useCallback(
    (next: AppearanceValue) => {
      if (stepBusy) return;
      setAppearanceDraft(next);
      setStepError(null);
      if (isSameAppearanceValue(next, resolvedSavedAppearance)) {
        clearOwnedPreview();
      } else {
        hasOwnedPreviewRef.current = true;
        setPreviewOverride({
          appearance: next.appearance,
          primaryColor: next.primaryColor,
        });
      }
    },
    [clearOwnedPreview, resolvedSavedAppearance, setPreviewOverride, stepBusy],
  );

  const handleAppearanceConfirm = useCallback(async () => {
    if (stepBusy) return;
    setStepError(null);
    const label = `${formatAppearanceLabel(appearanceDraft.appearance)} · ${formatPrimaryColorLabel(appearanceDraft.primaryColor)}`;

    if (!appearanceHasDiff) {
      clearOwnedPreview();
      await commitStepOutcome("appearance", "kept_current", `保持现状（${label}）`);
      return;
    }

    setStepBusy(true);
    const opKey = `appearance:${appearanceDraft.appearance}:${appearanceDraft.primaryColor}`;
    const idempotencyKey = idempotencyKeyFor(writeKeysRef.current, opKey);
    try {
      await settingsService.update(
        {
          theme: appearanceToBackendTheme(appearanceDraft.appearance),
          primary_color: appearanceDraft.primaryColor,
        },
        { idempotencyKey },
      );
      writeKeysRef.current.delete(opKey);
      setAppearance(appearanceDraft.appearance);
      setPrimaryColor(appearanceDraft.primaryColor);
      clearOwnedPreview();
      await commitStepOutcome("appearance", "saved", label);
    } catch {
      setStepError("外观保存未确认，请稍后重试或先跳过。");
    } finally {
      setStepBusy(false);
    }
  }, [
    appearanceDraft,
    appearanceHasDiff,
    clearOwnedPreview,
    commitStepOutcome,
    setAppearance,
    setPrimaryColor,
    stepBusy,
  ]);

  const handleAppearanceSkip = useCallback(() => {
    if (stepBusy) return;
    setAppearanceDraft(resolvedSavedAppearance);
    clearOwnedPreview();
    void commitStepOutcome("appearance", "skipped", "已跳过外观设置");
  }, [clearOwnedPreview, commitStepOutcome, resolvedSavedAppearance, stepBusy]);

  // ---- Act 2 Step 3：网页检索保持关闭 ----
  const handleWebSearchDisable = useCallback(async () => {
    if (stepBusy) return;
    setStepBusy(true);
    setStepError(null);
    const opKey = "web_search:disable";
    const idempotencyKey = idempotencyKeyFor(writeKeysRef.current, opKey);
    try {
      await settingsService.update(
        {
          web_retrieval: {
            allow_paid_calls: false,
            confirm_each_call: true,
          },
        },
        { idempotencyKey },
      );
      writeKeysRef.current.delete(opKey);
      await commitStepOutcome("web_search", "saved", "网页检索保持关闭");
    } catch {
      setStepError("保存网页检索偏好失败，请重试或点击跳过。");
    } finally {
      setStepBusy(false);
    }
  }, [commitStepOutcome, stepBusy]);

  // ---- Act 2 Step 4：记忆偏好开关 ----
  const handleMemoryChoice = useCallback(
    async (enableMemory: boolean) => {
      if (stepBusy) return;
      setStepBusy(true);
      setStepError(null);
      const basePrivacy: PrivacySettings = initialPrivacy ?? {
        memory: false,
        activity: false,
        analytics: false,
      };
      const opKey = `memory:${enableMemory ? "on" : "off"}`;
      const idempotencyKey = idempotencyKeyFor(writeKeysRef.current, opKey);
      try {
        await settingsService.update(
          {
            privacy: {
              ...basePrivacy,
              memory: enableMemory,
            },
          },
          { idempotencyKey },
        );
        writeKeysRef.current.delete(opKey);
        await commitStepOutcome(
          "memory",
          "saved",
          enableMemory ? "已开启偏好记忆" : "暂不开启偏好记忆",
        );
      } catch {
        setStepError("保存隐私偏好失败，请重试或点击跳过。");
      } finally {
        setStepBusy(false);
      }
    },
    [commitStepOutcome, initialPrivacy, stepBusy],
  );

  // ---- Act 2：点击「如何选择？」与快捷追问（写入 .talk，不清空草稿、不推进步骤） ----
  const appendTalkEntry = useCallback(
    (step: OnboardingV2StepId, entry: TalkEntry) => {
      setTalkByStep((prev) => ({
        ...prev,
        [step]: [...(prev[step] ?? []), entry],
      }));
    },
    [],
  );

  const handleAskHelp = useCallback(() => {
    if (!activeStep) return;
    const topicId = STEP_META[activeStep].topicId;
    const answer = buildLocalHelpAnswer(topicId, null, deploymentMode);
    setHelpRevealedStep(activeStep);
    appendTalkEntry(activeStep, {
      id: `help-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
      kind: "reply",
      text: answer,
      source: "local",
    });
  }, [activeStep, appendTalkEntry, deploymentMode]);

  const handleQuickQuestion = useCallback(
    (question: string) => {
      if (!activeStep) return;
      const stepAtSend = activeStep;
      const epochAtSend = useAuthStore.getState().identityEpoch;
      const topicId = STEP_META[stepAtSend].topicId;
      const requestId = ++followUpSeqRef.current;

      appendTalkEntry(stepAtSend, {
        id: `me-${requestId}`,
        kind: "me",
        text: question,
      });

      const localAnswer = buildLocalHelpAnswer(topicId, question, deploymentMode);
      appendTalkEntry(stepAtSend, {
        id: `reply-local-${requestId}`,
        kind: "reply",
        text: localAnswer,
        source: "local",
      });

      if (!onSendFollowUp) return;

      void Promise.resolve(
        onSendFollowUp(question, { step: stepAtSend, topicId, requestId }),
      )
        .then((remoteText) => {
          // 迟到回复守卫：序号、步骤或身份任一变化均丢弃
          if (
            requestId !== followUpSeqRef.current ||
            activeStepRef.current !== stepAtSend ||
            useAuthStore.getState().identityEpoch !== epochAtSend
          ) {
            return;
          }
          if (typeof remoteText === "string" && remoteText.trim().length > 0) {
            appendTalkEntry(stepAtSend, {
              id: `reply-remote-${requestId}`,
              kind: "reply",
              text: remoteText.trim(),
              source: "remote",
            });
          }
        })
        .catch(() => {
          // 远端追问失败保留本地帮助答案，不阻断当前配置
        });
    },
    [activeStep, appendTalkEntry, deploymentMode, onSendFollowUp],
  );

  // ---- Act 3：探索卡预填草稿（零自动发送、非空草稿替换确认） ----
  const handleExploreCardClick = useCallback(
    (prompt: string) => {
      if (currentDraft.trim().length > 0) {
        setPendingReplacePrompt(prompt);
        return;
      }
      setPendingReplacePrompt(null);
      onPrefillPrompt(prompt);
    },
    [currentDraft, onPrefillPrompt],
  );

  const handleConfirmReplaceDraft = useCallback(() => {
    if (!pendingReplacePrompt) return;
    const text = pendingReplacePrompt;
    setPendingReplacePrompt(null);
    onPrefillPrompt(text);
  }, [onPrefillPrompt, pendingReplacePrompt]);

  if (act === "hidden") {
    return null;
  }

  const rootClassName = className
    ? `${styles.container} ${className}`
    : styles.container;

  const mascotPlay = isReducedMotion ? "still" : "loop";
  const wordmarkPlay = isReducedMotion ? "still" : "once";

  const trialPaused = Boolean(trialCap?.paused || trialData?.paused);
  const trialBound = Boolean(trialData?.bound);
  const trialCtaText =
    connectPhase === "redeeming"
      ? "正在验证邀请码…"
      : connectPhase === "probing"
        ? "✓ 邀请码有效 · 正在连接模型…"
        : connectPhase === "success"
          ? "✓ 连接成功"
          : trialBound
            ? modelReadiness === "trial_bound_unverified"
              ? "重新测试连接 →"
              : "测试连接并继续 →"
            : "验证邀请码并连接 →";

  return (
    <section
      className={rootClassName}
      aria-label="对话式新手引导"
      data-testid="conversational-onboarding"
      data-onboarding-act={act}
      data-reduced-motion={isReducedMotion ? "true" : "false"}
    >
      {act === "paused" && (
        <div className={styles.pausedBar} data-testid="onboarding-paused-bar">
          <span>
            新手引导已暂停
            {v2CurrentStep
              ? `（进度停留在「${STEP_META[v2CurrentStep].label}」）`
              : ""}
            ，你仍可正常使用或随时继续。
          </span>
          <Button
            size="small"
            type="primary"
            icon={<Play size={13} />}
            data-testid="onboarding-resume"
            onClick={handleResume}
          >
            继续引导
          </Button>
        </div>
      )}

      {act === "welcome" && (
        <div
          ref={stageRef}
          className={styles.heroStage}
          data-testid="onboarding-act-welcome"
        >
          <div className={styles.halo} aria-hidden="true" />

          <span
            ref={catRef}
            className={styles.catHero}
            data-onboarding-cat="true"
            data-mascot-position="center"
          >
            <NekoMascot action="07" play={mascotPlay} size={94} />
          </span>

          <div className={styles.wordmarkWrap} data-animate-hero="true">
            <NekoWordmark play={wordmarkPlay} height={34} />
          </div>

          <h1 className={styles.heroTitle} data-animate-hero="true">
            你好，很高兴遇见你！
          </h1>
          <p className={styles.heroSubtitle} data-animate-hero="true">
            先连接一个模型，让我们开始聊天吧。
          </p>

          <div
            className={styles.connectBox}
            data-animate-hero="true"
            data-testid="onboarding-connect-box"
          >
            {trialAvailable && (
              <div
                className={styles.tabs}
                role="tablist"
                aria-label="选择模型连接方式"
              >
                <button
                  type="button"
                  role="tab"
                  aria-selected={effectiveConnectTab === "trial"}
                  data-testid="onboarding-tab-trial"
                  className={`${styles.tabBtn} ${
                    effectiveConnectTab === "trial" ? styles.tabBtnActive : ""
                  }`}
                  disabled={
                    connectPhase === "redeeming" || connectPhase === "probing"
                  }
                  onClick={() => {
                    setConnectError(null);
                    setConnectTabOverride("trial");
                  }}
                >
                  体验邀请码
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={effectiveConnectTab === "byok"}
                  data-testid="onboarding-tab-byok"
                  className={`${styles.tabBtn} ${
                    effectiveConnectTab === "byok" ? styles.tabBtnActive : ""
                  }`}
                  disabled={
                    connectPhase === "redeeming" || connectPhase === "probing"
                  }
                  onClick={() => {
                    setConnectError(null);
                    setConnectTabOverride("byok");
                  }}
                >
                  个人模型
                </button>
              </div>
            )}

            {effectiveConnectTab === "trial" ? (
              <form
                onSubmit={(e) => void handleTrialSubmit(e)}
                className="flex flex-col gap-3"
              >
                {trialBound ? (
                  <div className={styles.boxStatusRow}>
                    <span className={styles.boxStatusTitle}>
                      {trialData?.display_name ?? "官方体验通道"}
                      {trialData?.model_name
                        ? ` · ${trialData.model_name}`
                        : ""}
                    </span>
                    <span>
                      剩余 {formatMicroCny(trialData?.available_micro ?? 0)}
                    </span>
                  </div>
                ) : (
                  <input
                    type="text"
                    className={styles.inviteInput}
                    value={inviteCode}
                    placeholder="输入体验邀请码（NEKO-XXXX-XXXX）"
                    aria-label="体验邀请码"
                    autoComplete="off"
                    disabled={
                      trialPaused ||
                      connectPhase === "redeeming" ||
                      connectPhase === "probing"
                    }
                    onChange={(e) => {
                      setConnectError(null);
                      setInviteCode(e.target.value);
                    }}
                  />
                )}

                <button
                  type="submit"
                  className={`${styles.primaryBtn} ${styles.primaryBtnFull}`}
                  data-testid="onboarding-trial-submit"
                  disabled={
                    trialPaused ||
                    connectPhase === "redeeming" ||
                    connectPhase === "probing" ||
                    (!trialBound && inviteCode.trim().length === 0)
                  }
                >
                  {trialCtaText}
                </button>

                <p className={styles.inlineFeedback}>
                  {trialPaused
                    ? "当前体验通道已暂停，可切换「个人模型」配置自己的密钥。"
                    : "邀请码仅限本人输入，首次连接探测走正常最小计量链路。"}
                </p>
              </form>
            ) : (
              <div className="flex flex-col gap-3">
                <div className={styles.providerPickRow}>
                  <Select
                    className={styles.providerSelect}
                    aria-label="选择个人模型服务商"
                    value={selectedProvider}
                    disabled={connectPhase === "probing"}
                    options={PROVIDER_LIST.map((item) => ({
                      value: item.key,
                      label: isProviderAdded(item.key, apiConfig[item.key])
                        ? `${item.name}（已配置）`
                        : item.name,
                    }))}
                    onChange={(next) => {
                      setConnectError(null);
                      setSelectedProvider(next as ProviderKey);
                    }}
                  />
                  {selectedProviderAdded && (
                    <button
                      type="button"
                      className={styles.subtleLink}
                      data-testid="onboarding-edit-byok-modal"
                      onClick={() => setActiveModal("byok")}
                    >
                      修改配置
                    </button>
                  )}
                </div>

                {selectedProviderAdded ? (
                  <button
                    type="button"
                    className={`${styles.primaryBtn} ${styles.primaryBtnFull}`}
                    data-testid="onboarding-byok-probe"
                    disabled={connectPhase === "probing"}
                    onClick={() => void handleQuickByokProbe()}
                  >
                    {connectPhase === "probing"
                      ? "正在测试模型连接…"
                      : "测试连接并继续 →"}
                  </button>
                ) : (
                  <button
                    type="button"
                    className={`${styles.primaryBtn} ${styles.primaryBtnFull}`}
                    data-testid="onboarding-open-byok-modal"
                    onClick={() => setActiveModal("byok")}
                  >
                    配置个人模型并连接 →
                  </button>
                )}

                <p className={styles.inlineFeedback}>
                  API Key 仅限本人在专用弹窗中填写，绝不回显或交给 AI。
                </p>
              </div>
            )}

            {connectError && (
              <p
                className={styles.inlineError}
                role="alert"
                data-testid="onboarding-connect-error"
              >
                {connectError}
              </p>
            )}

            {modelReadiness === "probing" && (
              <p
                className={styles.inlineInfo}
                role="status"
                data-testid="onboarding-model-probing"
              >
                正在验证模型真实连通性，通过后会自动进入下一步…
              </p>
            )}

            {modelReadiness === "trial_bound_unverified" && (
              <p
                className={styles.inlineWarning}
                role="status"
                data-testid="onboarding-model-trial-unverified"
              >
                体验资格已绑定，但连通性尚未验证通过；请点击「重新测试连接」，切勿重复兑换。
              </p>
            )}

            {modelReadiness === "saved_unverified" && (
              <p
                className={styles.inlineInfo}
                role="status"
                data-testid="onboarding-model-saved-unverified"
              >
                检测到已保存的模型配置，完成最小连接测试后即可进入个性化引导。
              </p>
            )}

            {modelReadiness === "failed" && !connectError && (
              <p
                className={styles.inlineError}
                role="alert"
                data-testid="onboarding-model-failed"
              >
                模型连接测试未通过，请核对配置后重试。
              </p>
            )}
          </div>

          <div className={styles.heroFooter} data-animate-hero="true">
            <span>暂时不想接模型？</span>
            <button
              type="button"
              className={styles.subtleLink}
              data-testid="onboarding-defer-model"
              onClick={handleDeferModel}
            >
              暂时不用 AI
            </button>
          </div>
        </div>
      )}

      {act === "steps" && activeStep && (
        <div
          ref={stageRef}
          className={styles.threadStage}
          data-testid="onboarding-act-steps"
          data-active-step={activeStep}
        >
          <div className={styles.threadTopBar}>
            <div className={styles.progressCluster}>
              <ol
                className={styles.stepDots}
                aria-label="新手引导步骤进度"
                data-testid="onboarding-step-track"
              >
                {ONBOARDING_V2_STEP_ORDER.map((stepId) => {
                  const status = v2Steps[stepId]?.status ?? "pending";
                  const isActive = stepId === activeStep;
                  const isDone = isTerminalV2StepStatus(status);
                  const isBlocked =
                    status === "failed" || status === "unverified";
                  const dotClass = [
                    styles.stepDot,
                    isActive ? styles.stepDotActive : "",
                    isDone ? styles.stepDotDone : "",
                    isBlocked ? styles.stepDotBlocked : "",
                  ]
                    .filter(Boolean)
                    .join(" ");
                  return (
                    <li
                      key={stepId}
                      className={dotClass}
                      title={STEP_META[stepId].label}
                      aria-current={isActive ? "step" : undefined}
                      data-step-id={stepId}
                      data-step-status={status}
                    />
                  );
                })}
              </ol>
              <span
                className={styles.progressCount}
                data-testid="onboarding-progress-pill"
              >
                {Math.min(completedCount + 1, ONBOARDING_V2_STEP_ORDER.length)}/
                {ONBOARDING_V2_STEP_ORDER.length}
              </span>
            </div>

            <button
              type="button"
              className={styles.subtleLink}
              data-testid="onboarding-pause"
              onClick={handlePause}
            >
              暂停引导
            </button>
          </div>

          <div
            ref={talkRef}
            className={styles.talk}
            aria-live="polite"
            data-testid="onboarding-talk-thread"
          >
            <div className={styles.talkRow}>
              <span
                ref={catRef}
                className={styles.catAvatar}
                data-onboarding-cat="true"
                data-mascot-position="avatar"
              >
                <NekoMascot action="15" play={mascotPlay} size={42} />
              </span>

              <div className={styles.msg} data-animate-msg="true">
                <b className={styles.msgName}>NekoMeow</b>
                {prevStepSummary && (
                  <div className={styles.prevSummary}>✓ {prevStepSummary}</div>
                )}
                {unavailableNotices.length > 0 && (
                  <div
                    className={styles.unavailableInline}
                    data-testid="onboarding-unavailable-notices"
                  >
                    {unavailableNotices.join("；")}
                  </div>
                )}
                <p
                  className={styles.msgText}
                  data-testid="onboarding-step-greeting"
                >
                  {STEP_META[activeStep].greeting}
                </p>
              </div>
            </div>

            {currentTalkEntries.map((entry) =>
              entry.kind === "me" ? (
                <div key={entry.id} className={styles.meBubble}>
                  {entry.text}
                </div>
              ) : (
                <p
                  key={entry.id}
                  className={styles.replyBubble}
                  data-testid="onboarding-followup-reply"
                  data-reply-source={entry.source}
                >
                  <span className={styles.replyAuthor}>小喵 ·</span>
                  {entry.text}
                </p>
              ),
            )}

            {helpRevealedStep === activeStep && (
              <div
                className={styles.quickChips}
                data-testid="onboarding-quick-questions"
              >
                {STEP_META[activeStep].quickQuestions.map((q) => (
                  <button
                    key={q}
                    type="button"
                    className={styles.quickChip}
                    onClick={() => handleQuickQuestion(q)}
                  >
                    {q}
                  </button>
                ))}
              </div>
            )}

            {visibleLiveMessages.map((msg, index) => {
              if (msg.role === "user") {
                return (
                  <div
                    key={msg.id}
                    className={styles.meBubble}
                    data-testid="onboarding-live-user-message"
                  >
                    {msg.content}
                  </div>
                );
              }
              const isLast = index === visibleLiveMessages.length - 1;
              const text =
                msg.content ||
                (isLast && liveStreamingText ? liveStreamingText : "");
              if (!text) {
                if (isLast && liveThinking) {
                  return (
                    <p
                      key={msg.id}
                      className={styles.replyBubble}
                      data-testid="onboarding-live-thinking"
                    >
                      <span className={styles.replyAuthor}>小喵 ·</span>
                      <span className={styles.thinkingText}>正在思考…</span>
                    </p>
                  );
                }
                return null;
              }
              return (
                <p
                  key={msg.id}
                  className={styles.replyBubble}
                  data-testid="onboarding-live-assistant-message"
                  data-reply-source="live"
                >
                  <span className={styles.replyAuthor}>小喵 ·</span>
                  <span className={styles.liveReplyText}>{text}</span>
                </p>
              );
            })}

            {liveStreamingText &&
              visibleLiveMessages[visibleLiveMessages.length - 1]?.role !==
                "assistant" && (
                <p
                  className={styles.replyBubble}
                  data-testid="onboarding-live-assistant-message"
                  data-reply-source="live"
                >
                  <span className={styles.replyAuthor}>小喵 ·</span>
                  <span className={styles.liveReplyText}>
                    {liveStreamingText}
                  </span>
                </p>
              )}

            {liveThinking &&
              !liveStreamingText &&
              visibleLiveMessages[visibleLiveMessages.length - 1]?.role !==
                "assistant" && (
                <p
                  className={styles.replyBubble}
                  data-testid="onboarding-live-thinking"
                >
                  <span className={styles.replyAuthor}>小喵 ·</span>
                  <span className={styles.thinkingText}>正在思考…</span>
                </p>
              )}
          </div>

          <div
            className={styles.askCard}
            data-animate-ask="true"
            data-testid={`onboarding-step-${activeStep}`}
            data-blocks-composer="false"
          >
            <h2 className={styles.askTitle}>{STEP_META[activeStep].question}</h2>

            {activeStep === "appearance" && (
              <>
                <div
                  className={styles.optionsRow}
                  role="radiogroup"
                  aria-label="界面显示模式"
                >
                  {APPEARANCE_MODE_OPTIONS.map((opt) => {
                    const selected = appearanceDraft.appearance === opt.value;
                    const mockClass =
                      opt.value === "dark"
                        ? `${styles.mock} ${styles.mockDark}`
                        : opt.value === "auto"
                          ? `${styles.mock} ${styles.mockAuto}`
                          : styles.mock;
                    return (
                      <button
                        key={opt.value}
                        type="button"
                        role="radio"
                        aria-checked={selected}
                        disabled={stepBusy}
                        data-testid={`appearance-mode-${opt.value}`}
                        className={`${styles.optionBtn} ${
                          selected ? styles.optionBtnSelected : ""
                        }`}
                        onClick={() =>
                          handlePreviewAppearance({
                            ...appearanceDraft,
                            appearance: opt.value,
                          })
                        }
                      >
                        <span className={mockClass} aria-hidden="true" />
                        <span>{opt.label}</span>
                      </button>
                    );
                  })}
                </div>

                <div className={styles.colorsRow} aria-label="主题色选择">
                  <span>主题色</span>
                  {ONBOARDING_COLOR_SWATCHES.map((swatch) => {
                    const selected = isThemeColorActive(
                      appearanceDraft.primaryColor,
                      swatch,
                    );
                    const swatchStyle: CSSProperties = {
                      backgroundColor: swatch.hex,
                      ["--swatch-color" as string]: swatch.hex,
                    };
                    return (
                      <button
                        key={swatch.value}
                        type="button"
                        aria-label={`${swatch.name}主题色`}
                        aria-pressed={selected}
                        title={swatch.name}
                        disabled={stepBusy}
                        data-testid={`appearance-swatch-${swatch.value}`}
                        className={`${styles.colorSwatch} ${
                          selected ? styles.colorSwatchSelected : ""
                        }`}
                        style={swatchStyle}
                        onClick={() =>
                          handlePreviewAppearance({
                            ...appearanceDraft,
                            primaryColor: swatch.value,
                          })
                        }
                      />
                    );
                  })}
                  {appearanceHasDiff && (
                    <span
                      className={styles.previewTag}
                      data-testid="appearance-diff-mode"
                    >
                      实时预览中
                    </span>
                  )}
                </div>

                {stepError && (
                  <p className={styles.inlineError} role="alert">
                    {stepError}
                  </p>
                )}

                <div className={styles.askFoot}>
                  <div className={styles.askFootLeft}>
                    <button
                      type="button"
                      className={styles.ghostBtn}
                      data-testid="onboarding-ask-help"
                      onClick={handleAskHelp}
                    >
                      如何选择？
                    </button>
                  </div>
                  <button
                    type="button"
                    className={styles.ghostBtn}
                    disabled={stepBusy}
                    data-testid="appearance-onboarding-skip"
                    onClick={handleAppearanceSkip}
                  >
                    跳过
                  </button>
                  <button
                    type="button"
                    className={styles.primaryBtn}
                    disabled={stepBusy}
                    data-testid="appearance-onboarding-confirm"
                    onClick={() => void handleAppearanceConfirm()}
                  >
                    {stepBusy ? "正在保存…" : "就用这个"}
                  </button>
                </div>
              </>
            )}

            {activeStep === "bangumi" && (
              <>
                <div className={styles.optionsRow}>
                  <button
                    type="button"
                    className={`${styles.choiceCard} ${styles.choiceCardPrimary}`}
                    data-testid="bangumi-option-connect"
                    onClick={() => setActiveModal("bangumi")}
                  >
                    <span className={styles.choiceTitle}>
                      关联个人 Bangumi 账号
                    </span>
                    <span className={styles.choiceDesc}>
                      在弹窗中由本人完成授权或令牌绑定，同步已有追番收藏
                    </span>
                  </button>
                  <button
                    type="button"
                    className={styles.choiceCard}
                    data-testid="bangumi-option-public"
                    onClick={() =>
                      void commitStepOutcome(
                        "bangumi",
                        "kept_current",
                        "Bangumi：只查公开作品",
                      )
                    }
                  >
                    <span className={styles.choiceTitle}>只查公开作品</span>
                    <span className={styles.choiceDesc}>
                      无需登录账号，之后想导入收藏时再关联即可
                    </span>
                  </button>
                </div>

                <div className={styles.askFoot}>
                  <div className={styles.askFootLeft}>
                    <button
                      type="button"
                      className={styles.ghostBtn}
                      data-testid="onboarding-ask-help"
                      onClick={handleAskHelp}
                    >
                      如何选择？
                    </button>
                  </div>
                  <button
                    type="button"
                    className={styles.ghostBtn}
                    data-testid="data-source-onboarding-skip"
                    onClick={() =>
                      void commitStepOutcome(
                        "bangumi",
                        "skipped",
                        "已跳过 Bangumi",
                      )
                    }
                  >
                    跳过
                  </button>
                </div>
              </>
            )}

            {activeStep === "tmdb" && (
              <>
                <div className={styles.optionsRow}>
                  <button
                    type="button"
                    className={`${styles.choiceCard} ${styles.choiceCardPrimary}`}
                    data-testid="tmdb-option-connect"
                    onClick={() => setActiveModal("tmdb")}
                  >
                    <span className={styles.choiceTitle}>配置个人 TMDB 凭据</span>
                    <span className={styles.choiceDesc}>
                      在专用弹窗填写访问令牌，获取电影与剧集海报资料
                    </span>
                  </button>
                  <button
                    type="button"
                    className={styles.choiceCard}
                    data-testid="tmdb-option-skip-choice"
                    onClick={() =>
                      void commitStepOutcome(
                        "tmdb",
                        "skipped",
                        "TMDB：暂时不用",
                      )
                    }
                  >
                    <span className={styles.choiceTitle}>暂时不用</span>
                    <span className={styles.choiceDesc}>
                      先用动画资料库，需要影视信息时再补充
                    </span>
                  </button>
                </div>

                <div className={styles.askFoot}>
                  <div className={styles.askFootLeft}>
                    <button
                      type="button"
                      className={styles.ghostBtn}
                      data-testid="onboarding-ask-help"
                      onClick={handleAskHelp}
                    >
                      如何选择？
                    </button>
                  </div>
                  <button
                    type="button"
                    className={styles.ghostBtn}
                    data-testid="data-source-onboarding-skip"
                    onClick={() =>
                      void commitStepOutcome("tmdb", "skipped", "已跳过 TMDB")
                    }
                  >
                    跳过
                  </button>
                </div>
              </>
            )}

            {activeStep === "web_search" && (
              <>
                <div className={styles.optionsRow}>
                  <button
                    type="button"
                    className={`${styles.choiceCard} ${styles.choiceCardPrimary}`}
                    disabled={stepBusy}
                    data-testid="web-search-option-configure"
                    onClick={() => setActiveModal("web_search")}
                  >
                    <span className={styles.choiceTitle}>配置网页检索</span>
                    <span className={styles.choiceDesc}>
                      在弹窗中设定开关、每次调用确认与额度上限
                    </span>
                  </button>
                  <button
                    type="button"
                    className={styles.choiceCard}
                    disabled={stepBusy}
                    data-testid="web-search-option-disable"
                    onClick={() => void handleWebSearchDisable()}
                  >
                    <span className={styles.choiceTitle}>保持关闭</span>
                    <span className={styles.choiceDesc}>
                      不发起站外网页搜索，零额外检索开销
                    </span>
                  </button>
                </div>

                {stepError && (
                  <p className={styles.inlineError} role="alert">
                    {stepError}
                  </p>
                )}

                <div className={styles.askFoot}>
                  <div className={styles.askFootLeft}>
                    <button
                      type="button"
                      className={styles.ghostBtn}
                      data-testid="onboarding-ask-help"
                      onClick={handleAskHelp}
                    >
                      如何选择？
                    </button>
                  </div>
                  <button
                    type="button"
                    className={styles.ghostBtn}
                    disabled={stepBusy}
                    data-testid="web-retrieval-onboarding-skip"
                    onClick={() =>
                      void commitStepOutcome(
                        "web_search",
                        "skipped",
                        "已跳过网页检索",
                      )
                    }
                  >
                    跳过
                  </button>
                </div>
              </>
            )}

            {activeStep === "memory" && (
              <>
                <div className={styles.optionsRow}>
                  <button
                    type="button"
                    className={`${styles.choiceCard} ${styles.choiceCardPrimary}`}
                    disabled={stepBusy}
                    data-testid="memory-option-enable"
                    onClick={() => void handleMemoryChoice(true)}
                  >
                    <span className={styles.choiceTitle}>记住我的偏好</span>
                    <span className={styles.choiceDesc}>
                      跨会话记住你喜欢的题材与观影节奏，聊天更懂你
                    </span>
                  </button>
                  <button
                    type="button"
                    className={styles.choiceCard}
                    disabled={stepBusy}
                    data-testid="memory-option-disable"
                    onClick={() => void handleMemoryChoice(false)}
                  >
                    <span className={styles.choiceTitle}>暂不开启</span>
                    <span className={styles.choiceDesc}>
                      不跨会话保存偏好，随时可在隐私设置中开启
                    </span>
                  </button>
                </div>

                {stepError && (
                  <p className={styles.inlineError} role="alert">
                    {stepError}
                  </p>
                )}

                <div className={styles.askFoot}>
                  <div className={styles.askFootLeft}>
                    <button
                      type="button"
                      className={styles.ghostBtn}
                      data-testid="onboarding-ask-help"
                      onClick={handleAskHelp}
                    >
                      如何选择？
                    </button>
                    <button
                      type="button"
                      className={styles.ghostBtn}
                      data-testid="memory-option-details"
                      onClick={() => setActiveModal("memory")}
                    >
                      更多隐私项
                    </button>
                  </div>
                  <button
                    type="button"
                    className={styles.ghostBtn}
                    disabled={stepBusy}
                    data-testid="memory-onboarding-skip"
                    onClick={() =>
                      void commitStepOutcome(
                        "memory",
                        "skipped",
                        "已跳过记忆与隐私",
                      )
                    }
                  >
                    跳过
                  </button>
                </div>
              </>
            )}
          </div>
        </div>
      )}

      {act === "explore" && (
        <div
          ref={stageRef}
          className={styles.heroStage}
          data-testid="onboarding-act-explore"
        >
          <div className={styles.halo} aria-hidden="true" />

          <span
            ref={catRef}
            className={styles.catHero}
            data-onboarding-cat="true"
            data-mascot-position="center"
          >
            <NekoMascot action="25" play={mascotPlay} size={94} />
          </span>

          <div
            className={`${styles.wordmarkWrap} ${styles.wordmarkCompact}`}
            data-animate-hero="true"
          >
            <NekoWordmark play={wordmarkPlay} height={32} />
          </div>

          <h1 className={styles.heroTitle} data-animate-hero="true">
            准备好啦！想先做点什么？
          </h1>
          <p className={styles.heroSubtitle} data-animate-hero="true">
            以后想调整设置，随时告诉我就好。
          </p>

          <div
            className={styles.exploreGrid}
            data-testid="onboarding-explore-grid"
          >
            {ONBOARDING_EXPLORE_CARDS.map((card) => (
              <button
                key={card.id}
                type="button"
                className={styles.exploreTile}
                data-animate-tile="true"
                data-testid={`explore-card-${card.id}`}
                onClick={() => handleExploreCardClick(card.prompt)}
              >
                <NekoMascot
                  action={card.mascotAction}
                  play={mascotPlay}
                  size={50}
                  decorative
                />
                <span className={styles.exploreTileText}>
                  <span className={styles.exploreTileTitle}>{card.title}</span>
                  <span className={styles.exploreTileDesc}>
                    {card.description}
                  </span>
                </span>
              </button>
            ))}
          </div>

          {pendingReplacePrompt ? (
            <div
              className={styles.replaceConfirm}
              role="alertdialog"
              aria-label="确认替换已有草稿"
              data-testid="explore-draft-replace-confirm"
            >
              <span>
                输入框中已有草稿，是否替换为「{pendingReplacePrompt}」？
              </span>
              <div className={styles.replaceConfirmActions}>
                <Button
                  size="small"
                  type="primary"
                  data-testid="explore-confirm-replace"
                  onClick={handleConfirmReplaceDraft}
                >
                  确认替换
                </Button>
                <Button
                  size="small"
                  data-testid="explore-keep-draft"
                  onClick={() => setPendingReplacePrompt(null)}
                >
                  保留原草稿
                </Button>
              </div>
            </div>
          ) : (
            <p className={styles.exploreTip} data-animate-hero="true">
              点击卡片预填到下方输入框，确认后再发送
            </p>
          )}
        </div>
      )}

      {/* ---- 专用配置弹窗：所有凭据/高级设置表单都在弹窗内承载，保持主舞台单屏不滚动 ---- */}
      <Modal
        open={activeModal === "byok"}
        title="配置个人模型"
        width={680}
        footer={null}
        destroyOnHidden
        onCancel={() => setActiveModal(null)}
      >
        <div className={styles.modalCardWrap}>
          <ModelSettingsCard
            sessionId={sessionId}
            cardId={`${sessionId}:onboarding-model`}
            defaultTab="byok"
            defaultProvider={selectedProvider}
            mode="onboarding"
            onStepOutcome={handleModelCardOutcome}
          />
        </div>
      </Modal>

      <Modal
        open={activeModal === "bangumi"}
        title="关联个人 Bangumi 账号"
        width={660}
        footer={null}
        destroyOnHidden
        onCancel={() => setActiveModal(null)}
      >
        <div className={styles.modalCardWrap}>
          <DataSourceSettingsCard
            key={`${identityEpoch}:${sessionId}:bangumi-modal`}
            sessionId={sessionId}
            cardId={`${sessionId}:onboarding-bangumi`}
            targetId={SETTINGS_TARGET_IDS.DATA_SOURCES_BANGUMI_ACCOUNT}
            mode="onboarding"
            embeddedInModal
            onStepOutcome={(outcome) => {
              setActiveModal(null);
              void commitStepOutcome(
                "bangumi",
                outcome,
                outcome === "saved" ? "已关联 Bangumi 账号" : "已处理 Bangumi",
                outcome === "unavailable" ? "server" : "user",
              );
            }}
          />
        </div>
      </Modal>

      <Modal
        open={activeModal === "tmdb"}
        title="配置个人 TMDB 凭据"
        width={660}
        footer={null}
        destroyOnHidden
        onCancel={() => setActiveModal(null)}
      >
        <div className={styles.modalCardWrap}>
          <DataSourceSettingsCard
            key={`${identityEpoch}:${sessionId}:tmdb-modal`}
            sessionId={sessionId}
            cardId={`${sessionId}:onboarding-tmdb`}
            targetId={SETTINGS_TARGET_IDS.DATA_SOURCES_TMDB}
            mode="onboarding"
            embeddedInModal
            onStepOutcome={(outcome) => {
              setActiveModal(null);
              void commitStepOutcome(
                "tmdb",
                outcome,
                outcome === "saved" ? "已配置 TMDB 凭据" : "已处理 TMDB",
                outcome === "unavailable" ? "server" : "user",
              );
            }}
          />
        </div>
      </Modal>

      <Modal
        open={activeModal === "web_search"}
        title="配置网页检索"
        width={660}
        footer={null}
        destroyOnHidden
        onCancel={() => setActiveModal(null)}
      >
        <div className={styles.modalCardWrap}>
          <WebRetrievalSettingsCard
            key={`${identityEpoch}:${sessionId}:web-search-modal`}
            sessionId={sessionId}
            cardId={`${sessionId}:onboarding-web-search`}
            mode="onboarding"
            embeddedInModal
            initialConfig={initialWebRetrievalConfig}
            initialPreferences={initialWebRetrievalPreferences}
            onOpenKeyDialog={onOpenKeyDialog}
            onStepOutcome={(outcome) => {
              setActiveModal(null);
              void commitStepOutcome(
                "web_search",
                outcome,
                outcome === "saved" ? "已配置网页检索" : "已处理网页检索",
                "user",
              );
            }}
          />
        </div>
      </Modal>

      <Modal
        open={activeModal === "memory"}
        title="记忆与隐私详细设置"
        width={660}
        footer={null}
        destroyOnHidden
        onCancel={() => setActiveModal(null)}
      >
        <div className={styles.modalCardWrap}>
          <MemorySettingsCard
            key={`${identityEpoch}:${sessionId}:memory-modal`}
            sessionId={sessionId}
            cardId={`${sessionId}:onboarding-memory`}
            mode="onboarding"
            initialPrivacy={initialPrivacy}
            onOpenFullSettings={onOpenMemorySettings}
            onStepOutcome={(outcome) => {
              setActiveModal(null);
              void commitStepOutcome(
                "memory",
                outcome,
                outcome === "saved" ? "已保存隐私设置" : "已处理记忆与隐私",
                "user",
              );
            }}
          />
        </div>
      </Modal>
    </section>
  );
}

export default ConversationalOnboarding;
