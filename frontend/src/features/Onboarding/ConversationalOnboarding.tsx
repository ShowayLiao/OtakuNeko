"use client";

import { Alert, Button, Input } from "antd";
import {
  BookmarkPlus,
  CalendarPlus,
  CheckCircle2,
  CircleHelp,
  Pause,
  Play,
  Search,
  Sparkles,
} from "lucide-react";
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
  type FormEvent,
} from "react";

import { NekoMascot, NekoWordmark } from "@/components/brand";
import { DataSourceSettingsCard } from "@/features/Integrations/DataSourceSettingsCard";
import {
  ModelSettingsCard,
  type ModelCardOutcome,
} from "@/features/Models/ModelSettingsCard";
import { MemorySettingsCard } from "@/features/Personal/MemorySettingsCard";
import type { AppearanceValue } from "@/features/Settings/AppearanceControl";
import { AppearanceSettingsCard } from "@/features/Settings/AppearanceSettingsCard";
import { HelpEntryDetails } from "@/features/Settings/components/SettingsTopicHelp";
import {
  getHelpContent,
  HELP_TOPIC_IDS,
  type HelpDeploymentMode,
  type HelpTopicId,
} from "@/features/Settings/helpContent";
import { SETTINGS_TARGET_IDS } from "@/features/Settings/registry";
import { WebRetrievalSettingsCard } from "@/features/Settings/WebRetrievalSettingsCard";
import type { WebRetrievalConfig } from "@/services/agent/client";
import type { DeploymentCapabilities } from "@/services/v2/features";
import type {
  OnboardingV2StepId,
  OnboardingV2StepStatus,
  PrivacySettings,
  WebRetrievalSettings,
} from "@/services/v2/types";
import { useAuthStore } from "@/stores/useAuthStore";
import { useFeatureStore } from "@/stores/useFeatureStore";
import styles from "./ConversationalOnboarding.module.css";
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
  readonly title: string;
  readonly description: string;
  readonly prompt: string;
}

/** 第三幕四张探索卡：点击仅预填草稿，零自动发送、零业务写入。 */
export const ONBOARDING_EXPLORE_CARDS: readonly OnboardingExploreCardItem[] = [
  {
    id: "search",
    title: "搜索作品",
    description: "按题材、年份或关键词查找动画、电影与剧集。",
    prompt: "帮我搜索几部高口碑的近期新番",
  },
  {
    id: "taste",
    title: "分析我的喜好",
    description: "根据你的收藏记录总结偏好的风格与节奏。",
    prompt: "根据我的收藏分析一下我的观影喜好",
  },
  {
    id: "collect",
    title: "添加作品到收藏",
    description: "快速把想看、在看或看完的作品记录下来。",
    prompt: "我想把一部刚看完的作品添加到收藏",
  },
  {
    id: "schedule",
    title: "加入时间表",
    description: "把正在追的作品安排到本周的观看计划里。",
    prompt: "帮我把正在追的作品加入本周观看时间表",
  },
] as const;

interface StepMeta {
  label: string;
  greeting: string;
  topicId: HelpTopicId;
}

const STEP_META: Readonly<Record<OnboardingV2StepId, StepMeta>> = {
  appearance: {
    label: "外观",
    greeting: "先选一个你喜欢的界面外观与主题色吧（预览不会立即保存，也可以直接保持现状或跳过）。",
    topicId: HELP_TOPIC_IDS.APPEARANCE,
  },
  bangumi: {
    label: "Bangumi",
    greeting: "要不要连接你的 Bangumi 账号？连接仅限本人操作，配置后也不会自动授权 AI 调用。",
    topicId: HELP_TOPIC_IDS.BANGUMI,
  },
  tmdb: {
    label: "TMDB",
    greeting: "如果需要电影、剧集的海报和简介元数据，可以在这里配置个人 TMDB 凭据。",
    topicId: HELP_TOPIC_IDS.TMDB,
  },
  web_search: {
    label: "网页检索",
    greeting: "按需开启网页检索，方便查询最新播映资讯；费用开关与上限都由你确认。",
    topicId: HELP_TOPIC_IDS.WEB_RETRIEVAL,
  },
  memory: {
    label: "记忆与隐私",
    greeting: "最后确认你的记忆与隐私开关，随时可以关闭或回到设置页修改。",
    topicId: HELP_TOPIC_IDS.MEMORY,
  },
};

const STATUS_LABELS: Readonly<Record<OnboardingV2StepStatus, string>> = {
  pending: "待处理",
  saved: "已保存",
  kept_current: "保持现状",
  skipped: "已跳过",
  unavailable: "当前不可用",
  failed: "保存失败",
  unverified: "待核实",
  dismissed: "已暂停",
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
    if (deploymentMode === "server_multi_user" && caps.personal_bangumi === false) {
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
    if (deploymentMode === "server_multi_user" && caps.personal_tmdb === false) {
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

function buildLocalHelpAnswer(
  topicId: HelpTopicId,
  question: string,
  deploymentMode?: HelpDeploymentMode,
): string {
  const entry = getHelpContent(topicId, deploymentMode);
  const q = question.toLowerCase();
  if (/费|钱|额|计费|免费|cost|quota/.test(q)) {
    return `${entry.title} · 费用与额度：${entry.costAndQuota}`;
  }
  if (/哪|获取|申请|token|key|邀请码/.test(q)) {
    return `${entry.title} · 在哪里获取：${entry.whereToGet}`;
  }
  if (/失败|报错|超时|连不上|错误/.test(q)) {
    return `${entry.title} · 失败排查：${entry.failureGuidance}`;
  }
  if (/撤|关|删|解绑|移除/.test(q)) {
    return `${entry.title} · 如何关闭或撤销：${entry.howToRevoke}`;
  }
  if (/必填|必须|跳过/.test(q)) {
    return `${entry.title} · 是否必填：${entry.required}`;
  }
  return `${entry.title}：${entry.purpose} ${entry.howToFill}（${entry.costAndQuota}）`;
}

function renderExploreIcon(id: OnboardingExploreCardItem["id"]) {
  switch (id) {
    case "search":
      return <Search size={16} strokeWidth={2} />;
    case "taste":
      return <Sparkles size={16} strokeWidth={2} />;
    case "collect":
      return <BookmarkPlus size={16} strokeWidth={2} />;
    case "schedule":
      return <CalendarPlus size={16} strokeWidth={2} />;
  }
}

export interface ConversationalOnboardingProps {
  sessionId: string;
  /** 当前输入框草稿（第三幕探索卡点击时若非空先弹内联替换确认）。 */
  currentDraft?: string;
  /** 第三幕探索卡点击仅调用此回调预填草稿（零自动发送、零业务写入）。 */
  onPrefillPrompt: (text: string) => void;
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
 * 三幕式对话新手引导（RFC-67 §0/§5/§6/§8 & #58 A1–A15）：
 * - 第一幕（居中欢迎）：居中猫咪 + 字标 + `ModelSettingsCard` + 「暂时不用 AI」；仅 `modelReadiness === "ready"` 时自动进第二幕（无「开始」按钮）。
 * - 第二幕（AskUser 外壳对话引导）：猫咪移至头像位，按固定顺序 `appearance → bangumi → tmdb → web_search → memory` 一次一卡，内嵌非阻塞追问帮助区。
 * - 第三幕（居中探索）：仅五项全部达终态且无 `failed`/`unverified`/`pending`/`dismissed` 时展示完成摘要与 4 张探索卡（仅预填草稿）。
 *
 * 暂不替换原有 `ChatEmptyOnboarding` 默认渲染路径，通过显式导出供开关启用。
 */
export function ConversationalOnboarding(props: ConversationalOnboardingProps) {
  const identityEpoch = useAuthStore((s) => s.identityEpoch);
  return (
    <ConversationalOnboardingInner
      key={`${identityEpoch}:${props.sessionId}`}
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
  const featureSnapshot = useFeatureStore((s) => s.snapshot);
  const deploymentMode = featureSnapshot?.capabilities?.deployment_mode;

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

  const [followUpInput, setFollowUpInput] = useState("");
  const [followUpLoadingStep, setFollowUpLoadingStep] =
    useState<OnboardingV2StepId | null>(null);
  const [followUpReply, setFollowUpReply] = useState<{
    step: OnboardingV2StepId;
    text: string;
    source: "local" | "remote";
  } | null>(null);
  const [localHelpStep, setLocalHelpStep] =
    useState<OnboardingV2StepId | null>(null);
  const [pendingReplacePrompt, setPendingReplacePrompt] = useState<string | null>(
    null,
  );

  const followUpSeqRef = useRef(0);
  const activeStepRef = useRef<OnboardingV2StepId | null>(null);
  const autoUnavailableDoneRef = useRef<Set<string>>(new Set());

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

  const followUpLoading =
    activeStep !== null && followUpLoadingStep === activeStep;
  const localHelpOpen = activeStep !== null && localHelpStep === activeStep;

  const unavailableNotices = useMemo(() => {
    const notices: string[] = [];
    for (const stepId of ONBOARDING_V2_STEP_ORDER) {
      const entry = v2Steps[stepId];
      if (entry?.status === "unavailable" && entry.source === "server") {
        const reason =
          getServerConfirmedUnavailableReason(stepId, featureSnapshot) ??
          "当前部署未开放此项能力";
        notices.push(
          `${STEP_META[stepId].label}：${reason}，已自动标记为当前不可用`,
        );
      }
    }
    return notices;
  }, [featureSnapshot, v2Steps]);

  useEffect(() => {
    activeStepRef.current = activeStep;
    followUpSeqRef.current += 1;
  }, [activeStep]);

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

  const handleModelCardOutcome = useCallback(
    (outcome: ModelCardOutcome) => {
      if (outcome === "saved") {
        // 仅真实连通性探测通过才推进为 ready，并自动进入第二幕（无「开始」按钮）。
        setModelReadiness("ready");
      } else if (outcome === "unverified") {
        setModelReadiness("trial_bound_unverified");
      } else if (outcome === "failed") {
        setModelReadiness("failed");
      } else if (outcome === "skipped") {
        void deferModelSetup();
        onPause?.();
      }
      // kept_current: 仅当已有已验证模型时保持 ready；否则不伪造连通性通过。
    },
    [deferModelSetup, onPause, setModelReadiness],
  );

  const handleDeferModel = useCallback(() => {
    void deferModelSetup();
    onPause?.();
  }, [deferModelSetup, onPause]);

  const handlePause = useCallback(() => {
    void pauseFlow();
    onPause?.();
  }, [onPause, pauseFlow]);

  const handleResume = useCallback(() => {
    void resumeFlow();
  }, [resumeFlow]);

  const handleStepOutcome = useCallback(
    (
      step: OnboardingV2StepId,
      outcome: OnboardingV2StepStatus,
      source: "user" | "server" = "user",
    ) => {
      void recordStepOutcome(step, outcome, source);
    },
    [recordStepOutcome],
  );

  const handleSubmitFollowUp = useCallback(
    (event: FormEvent) => {
      event.preventDefault();
      if (!activeStep) return;
      const question = followUpInput.trim();
      if (!question) return;

      const stepAtSend = activeStep;
      const epochAtSend = useAuthStore.getState().identityEpoch;
      const topicId = STEP_META[stepAtSend].topicId;
      const requestId = ++followUpSeqRef.current;

      // 立即给出共享 helpContent.ts 的本地答疑，绝不提交卡片、不清空表单、不推进步骤。
      const localAnswer = buildLocalHelpAnswer(topicId, question, deploymentMode);
      setFollowUpReply({
        step: stepAtSend,
        text: localAnswer,
        source: "local",
      });
      setFollowUpInput("");

      if (!onSendFollowUp) return;

      setFollowUpLoadingStep(stepAtSend);
      void Promise.resolve(
        onSendFollowUp(question, { step: stepAtSend, topicId, requestId }),
      )
        .then((remoteText) => {
          // 迟到回复守卫：序号、步骤或身份任一变化均丢弃。
          if (
            requestId !== followUpSeqRef.current ||
            activeStepRef.current !== stepAtSend ||
            useAuthStore.getState().identityEpoch !== epochAtSend
          ) {
            return;
          }
          if (typeof remoteText === "string" && remoteText.trim().length > 0) {
            setFollowUpReply({
              step: stepAtSend,
              text: remoteText.trim(),
              source: "remote",
            });
          }
        })
        .catch(() => {
          // 远端追问失败保留本地帮助答案，不阻断当前配置表单。
        })
        .finally(() => {
          if (requestId === followUpSeqRef.current) {
            setFollowUpLoadingStep(null);
          }
        });
    },
    [activeStep, deploymentMode, followUpInput, onSendFollowUp],
  );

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

  const mascotPlay = isReducedMotion ? "still" : "once";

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
            {v2CurrentStep ? `（进度停留在「${STEP_META[v2CurrentStep].label}」）` : ""}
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
        <div className={styles.welcomeAct} data-testid="onboarding-act-welcome">
          <div className={`${styles.mascotStage} ${styles.mascotCentered}`}>
            <span
              className={styles.mascotBadge}
              data-mascot-position="center"
            >
              <NekoMascot action="wave" play={mascotPlay} size={72} />
            </span>
            <NekoWordmark play={mascotPlay} height={28} />
          </div>

          <div className={styles.welcomeCopy}>
            <h2 className={styles.welcomeTitle}>欢迎来到 NekoMeow</h2>
            <p className={styles.welcomeSubtitle}>
              先接入一个可用模型并验证连通性，通过后我会用几步轻量对话陪你完成常用配置。
            </p>
          </div>

          {modelReadiness === "probing" && (
            <div className={styles.readinessStatus} role="status">
              <Alert
                type="info"
                showIcon
                data-testid="onboarding-model-probing"
                title="正在验证模型连通性…"
                description="请稍候，只有真实响应探测通过后才会进入下一步引导。"
              />
            </div>
          )}

          {modelReadiness === "trial_bound_unverified" && (
            <div className={styles.readinessStatus} role="status">
              <Alert
                type="warning"
                showIcon
                data-testid="onboarding-model-trial-unverified"
                title="体验资格已绑定，但连通性尚未验证通过"
                description="请点击卡片内的「重新测试连接」，切勿重复兑换邀请码。"
              />
            </div>
          )}

          {modelReadiness === "saved_unverified" && (
            <div className={styles.readinessStatus} role="status">
              <Alert
                type="info"
                showIcon
                data-testid="onboarding-model-saved-unverified"
                title="检测到已保存的模型配置，尚未验证连通性"
                description="保存配置并完成最小连接测试通过后，会自动进入个性化引导。"
              />
            </div>
          )}

          {modelReadiness === "failed" && (
            <div className={styles.readinessStatus} role="alert">
              <Alert
                type="error"
                showIcon
                data-testid="onboarding-model-failed"
                title="模型连接测试未通过"
                description="请核对表单中的配置后重试；失败不会跳过接入或标记引导完成。"
              />
            </div>
          )}

          <div className={styles.actCardSlot}>
            <ModelSettingsCard
              sessionId={sessionId}
              cardId={`${sessionId}:onboarding-model`}
              mode="onboarding"
              onStepOutcome={handleModelCardOutcome}
            />
          </div>

          <div className={styles.welcomeFooter}>
            <span>暂时不想接模型？</span>
            <Button
              size="small"
              data-testid="onboarding-defer-model"
              onClick={handleDeferModel}
            >
              暂时不用 AI
            </Button>
          </div>
        </div>
      )}

      {act === "steps" && activeStep && (
        <div
          className={styles.stepsAct}
          data-testid="onboarding-act-steps"
          data-active-step={activeStep}
        >
          <header className={styles.conversationHeader}>
            <div className={`${styles.mascotStage} ${styles.mascotAvatar}`}>
              <span
                className={styles.mascotBadge}
                data-mascot-position="avatar"
              >
                <NekoMascot action="tilt" play={mascotPlay} size={40} />
              </span>
              <div className={styles.greetingCopy}>
                <h2 className={styles.greetingTitle}>
                  模型已就绪，我们一步步来
                </h2>
                <p
                  className={styles.greetingText}
                  role="status"
                  aria-live="polite"
                  data-testid="onboarding-step-greeting"
                >
                  {STEP_META[activeStep].greeting}
                </p>
              </div>
            </div>

            <div className={styles.headerControls}>
              <span
                className={styles.progressPill}
                data-testid="onboarding-progress-pill"
              >
                {completedCount}/{ONBOARDING_V2_STEP_ORDER.length}
              </span>
              <Button
                size="small"
                icon={<Pause size={13} />}
                data-testid="onboarding-pause"
                onClick={handlePause}
              >
                暂停引导
              </Button>
            </div>
          </header>

          <ol
            className={styles.stepTrack}
            aria-label="新手引导步骤进度"
            data-testid="onboarding-step-track"
          >
            {ONBOARDING_V2_STEP_ORDER.map((stepId, index) => {
              const status = v2Steps[stepId]?.status ?? "pending";
              const isActive = stepId === activeStep;
              const isDone = isTerminalV2StepStatus(status);
              const isBlocked = status === "failed" || status === "unverified";
              const chipClass = [
                styles.stepChip,
                isActive ? styles.stepChipActive : "",
                isDone ? styles.stepChipDone : "",
                isBlocked ? styles.stepChipBlocked : "",
              ]
                .filter(Boolean)
                .join(" ");

              return (
                <li
                  key={stepId}
                  className={chipClass}
                  aria-current={isActive ? "step" : undefined}
                  data-step-id={stepId}
                  data-step-status={status}
                >
                  <span>
                    {index + 1}. {STEP_META[stepId].label}
                  </span>
                  {status !== "pending" && (
                    <span>（{STATUS_LABELS[status]}）</span>
                  )}
                </li>
              );
            })}
          </ol>

          {unavailableNotices.length > 0 && (
            <div
              className={styles.unavailableNoticeList}
              data-testid="onboarding-unavailable-notices"
            >
              {unavailableNotices.map((notice) => (
                <Alert key={notice} type="info" showIcon title={notice} />
              ))}
            </div>
          )}

          <div className={styles.stepShell} data-testid={`onboarding-step-${activeStep}`}>
            {activeStep === "appearance" && (
              <AppearanceSettingsCard
                key={`${identityEpoch}:${sessionId}:appearance`}
                sessionId={sessionId}
                cardId={`${sessionId}:onboarding-appearance`}
                mode="onboarding"
                initialSavedValue={initialAppearance}
                onStepOutcome={(outcome) =>
                  handleStepOutcome("appearance", outcome, "user")
                }
              />
            )}

            {activeStep === "bangumi" && (
              <DataSourceSettingsCard
                key={`${identityEpoch}:${sessionId}:bangumi`}
                sessionId={sessionId}
                cardId={`${sessionId}:onboarding-bangumi`}
                targetId={SETTINGS_TARGET_IDS.DATA_SOURCES_BANGUMI_ACCOUNT}
                mode="onboarding"
                onStepOutcome={(outcome) =>
                  handleStepOutcome(
                    "bangumi",
                    outcome,
                    outcome === "unavailable" ? "server" : "user",
                  )
                }
              />
            )}

            {activeStep === "tmdb" && (
              <DataSourceSettingsCard
                key={`${identityEpoch}:${sessionId}:tmdb`}
                sessionId={sessionId}
                cardId={`${sessionId}:onboarding-tmdb`}
                targetId={SETTINGS_TARGET_IDS.DATA_SOURCES_TMDB}
                mode="onboarding"
                onStepOutcome={(outcome) =>
                  handleStepOutcome(
                    "tmdb",
                    outcome,
                    outcome === "unavailable" ? "server" : "user",
                  )
                }
              />
            )}

            {activeStep === "web_search" && (
              <WebRetrievalSettingsCard
                key={`${identityEpoch}:${sessionId}:web_search`}
                sessionId={sessionId}
                cardId={`${sessionId}:onboarding-web-search`}
                mode="onboarding"
                initialConfig={initialWebRetrievalConfig}
                initialPreferences={initialWebRetrievalPreferences}
                onOpenKeyDialog={onOpenKeyDialog}
                onStepOutcome={(outcome) =>
                  handleStepOutcome("web_search", outcome, "user")
                }
              />
            )}

            {activeStep === "memory" && (
              <MemorySettingsCard
                key={`${identityEpoch}:${sessionId}:memory`}
                sessionId={sessionId}
                cardId={`${sessionId}:onboarding-memory`}
                mode="onboarding"
                initialPrivacy={initialPrivacy}
                onOpenFullSettings={onOpenMemorySettings}
                onStepOutcome={(outcome) =>
                  handleStepOutcome("memory", outcome, "user")
                }
              />
            )}

            <div
              className={styles.followUpPanel}
              data-testid="onboarding-followup-panel"
            >
              <div className={styles.followUpHeader}>
                <span className={styles.followUpTitle}>
                  <CircleHelp size={14} aria-hidden="true" />
                  <span>对「{STEP_META[activeStep].label}」有疑问？</span>
                </span>
                <div className="flex items-center gap-2">
                  <span className={styles.followUpHint}>
                    追问不会提交表单、不清空草稿、不推进步骤
                  </span>
                  <Button
                    size="small"
                    type="link"
                    data-testid="onboarding-toggle-local-help"
                    onClick={() =>
                      setLocalHelpStep((prev) =>
                        prev === activeStep ? null : activeStep,
                      )
                    }
                  >
                    {localHelpOpen ? "收起说明" : "查看完整说明"}
                  </Button>
                </div>
              </div>

              {localHelpOpen && (
                <div
                  className={styles.localHelpCard}
                  data-testid="onboarding-local-help-details"
                >
                  <HelpEntryDetails
                    entry={getHelpContent(
                      STEP_META[activeStep].topicId,
                      deploymentMode,
                    )}
                    compact
                  />
                </div>
              )}

              <form
                className={styles.followUpRow}
                onSubmit={handleSubmitFollowUp}
              >
                <Input
                  size="small"
                  value={followUpInput}
                  placeholder={`问问关于${STEP_META[activeStep].label}的说明、费用或如何填写…`}
                  aria-label="引导追问输入框"
                  data-testid="onboarding-followup-input"
                  onChange={(e) => setFollowUpInput(e.target.value)}
                />
                <Button
                  size="small"
                  htmlType="submit"
                  loading={followUpLoading}
                  disabled={followUpInput.trim().length === 0}
                  data-testid="onboarding-followup-send"
                >
                  追问
                </Button>
              </form>

              {followUpReply && followUpReply.step === activeStep && (
                <div
                  className={styles.followUpReply}
                  role="status"
                  aria-live="polite"
                  data-testid="onboarding-followup-reply"
                  data-reply-source={followUpReply.source}
                >
                  <span className={styles.followUpReplyMeta}>
                    {followUpReply.source === "remote"
                      ? "助手回复"
                      : "本地帮助说明"}
                  </span>
                  <span>{followUpReply.text}</span>
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {act === "explore" && (
        <div className={styles.exploreAct} data-testid="onboarding-act-explore">
          <div className={`${styles.mascotStage} ${styles.mascotCentered}`}>
            <span
              className={styles.mascotBadge}
              data-mascot-position="center"
            >
              <NekoMascot action="wink" play={mascotPlay} size={64} />
            </span>
          </div>

          <div className={styles.welcomeCopy}>
            <h2 className={styles.welcomeTitle}>准备就绪，开始探索吧</h2>
            <p className={styles.welcomeSubtitle}>
              五项引导均已处理完毕。点击下方卡片只会帮你预填提问草稿，不会自动发送或修改数据。
            </p>
          </div>

          <div
            className={styles.summaryStrip}
            aria-label="新手引导完成摘要"
            data-testid="onboarding-completion-summary"
          >
            {ONBOARDING_V2_STEP_ORDER.map((stepId) => {
              const status = v2Steps[stepId]?.status ?? "pending";
              return (
                <span
                  key={stepId}
                  className={styles.summaryBadge}
                  data-summary-step={stepId}
                  data-summary-status={status}
                >
                  <CheckCircle2 size={12} aria-hidden="true" />
                  <span>
                    {STEP_META[stepId].label}：{STATUS_LABELS[status]}
                  </span>
                </span>
              );
            })}
          </div>

          {pendingReplacePrompt && (
            <div
              className={styles.replaceConfirm}
              role="alertdialog"
              aria-label="确认替换已有草稿"
              data-testid="explore-draft-replace-confirm"
            >
              <span>
                输入框中已有草稿，是否替换为探索提示「{pendingReplacePrompt}」？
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
          )}

          <div
            className={styles.exploreGrid}
            data-testid="onboarding-explore-grid"
          >
            {ONBOARDING_EXPLORE_CARDS.map((card) => (
              <button
                key={card.id}
                type="button"
                className={styles.exploreCard}
                data-testid={`explore-card-${card.id}`}
                onClick={() => handleExploreCardClick(card.prompt)}
              >
                <span className={styles.exploreCardIcon} aria-hidden="true">
                  {renderExploreIcon(card.id)}
                </span>
                <span className={styles.exploreCardTitle}>{card.title}</span>
                <span className={styles.exploreCardDesc}>
                  {card.description}
                </span>
              </button>
            ))}
          </div>
        </div>
      )}
    </section>
  );
}

export default ConversationalOnboarding;
