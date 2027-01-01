"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Alert, Button, Input, Progress, Tag, theme } from "antd";
import {
  CheckCircle2,
  Circle,
  Loader2,
  Lock,
  RefreshCw,
  Sparkles,
  XCircle,
} from "lucide-react";

import { ConsoleSectionHeader } from "@/features/AIConsole/ConsolePage";
import { SettingsTopicHelpButton } from "@/features/Settings/components/SettingsTopicHelp";
import { getHelpContent, HELP_TOPIC_IDS } from "@/features/Settings/helpContent";
import { IDENTITY_CHANGED_EVENT } from "@/services/agent/identity";
import { checkModelConnection } from "@/services/agent/modelCheck";
import { ApiError } from "@/services/v2/http";
import type { TrialStatusResponse } from "@/services/v2/trial";
import { useApiStore } from "@/store/useApiStore";
import { useChatModelStore } from "@/store/useChatModelStore";
import { useAuthStore } from "@/stores/useAuthStore";
import { useFeatureStore } from "@/stores/useFeatureStore";
import {
  formatMicroCny,
  formatTrialReasoningLabel,
  MANAGED_TRIAL_PROVIDER,
  trialRemainingPercent,
  useTrialStore,
} from "@/stores/useTrialStore";
import { trialProbeErrorMessage } from "./providerConnection";
import styles from "./TrialModelCard.module.css";

type StepStatus = "idle" | "running" | "success" | "error";

interface SerialFlowState {
  redeem: StepStatus;
  probe: StepStatus;
  redeemDetail?: string;
  probeDetail?: string;
}

const INITIAL_FLOW_STATE: SerialFlowState = {
  redeem: "idle",
  probe: "idle",
};

function hasAnyConfiguredByok(): boolean {
  const config = useApiStore.getState().config;
  return Object.entries(config).some(([provider, entry]) => {
    if (!entry || !entry.enabled) return false;
    return provider === "ollama" || Boolean(entry.apiKey.trim());
  });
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
      return "官方体验服务已暂停，请稍后再试或配置下方个人模型。";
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

function statusTag(
  data: TrialStatusResponse,
  paused: boolean,
): { color: string; label: string } {
  if (paused) return { color: "orange", label: "已暂停" };
  switch (data.status) {
    case "active":
      return { color: "green", label: "可用" };
    case "exhausted":
      return { color: "red", label: "已用完" };
    case "suspended":
      return { color: "red", label: "已停用" };
    default:
      return { color: "default", label: "未绑定" };
  }
}

function StepIcon({ status }: { status: StepStatus }) {
  const { token } = theme.useToken();
  switch (status) {
    case "running":
      return (
        <Loader2
          size={15}
          aria-hidden="true"
          className="mt-0.5 shrink-0 animate-spin"
          style={{ color: token.colorInfo }}
        />
      );
    case "success":
      return (
        <CheckCircle2
          size={15}
          aria-hidden="true"
          className="mt-0.5 shrink-0"
          style={{ color: token.colorSuccess }}
        />
      );
    case "error":
      return (
        <XCircle
          size={15}
          aria-hidden="true"
          className="mt-0.5 shrink-0"
          style={{ color: token.colorError }}
        />
      );
    default:
      return (
        <Circle
          size={15}
          aria-hidden="true"
          className="mt-0.5 shrink-0"
          style={{ color: "var(--ds-border-strong)" }}
        />
      );
  }
}

export interface TrialModelCardProps {
  /** 紧凑模式（嵌入对话卡片时隐藏外层页面分节标题）。 */
  compact?: boolean;
  /** 只读态（历史只读回放）。 */
  readOnly?: boolean;
  /** 当邀请码有效且体验模型真实最小探测通过时回调。 */
  onVerified?: (status: TrialStatusResponse) => void;
  /** 当第一步绑定成功但第二步模型探测失败时回调（保留有效绑定，绝不自动标记已就绪）。 */
  onProbeFailed?: (message: string, status: TrialStatusResponse | null) => void;
}

/**
 * 独立「官方体验模型（邀请码）」管理卡片（「星空苏打」A 版）：
 * - 100% 由服务端 `/api/v2/features` 的 `trial_model.available` 驱动显隐（本机/Desktop 不渲染）；
 * - 一次提交串行完成「① 校验并绑定邀请码 → ② 真实最小计量探测体验模型响应」（RFC-67 §8 & U3）；
 * - 第一步失败不发起模型探测；第二步失败保留有效绑定，提供「重新测试连接」仅重跑第二步，绝不重复兑换；
 * - 额度按人民币金额 + 剩余百分比进度条展示，耗尽后绝不自动切个人 BYOK Key。
 */
export function TrialModelCard({
  compact = false,
  readOnly = false,
  onVerified,
  onProbeFailed,
}: TrialModelCardProps = {}) {
  const authStatus = useAuthStore((s) => s.status);
  const trialCap = useFeatureStore(
    (s) => s.snapshot?.capabilities?.trial_model ?? null,
  );
  const deploymentMode = useFeatureStore(
    (s) => s.snapshot?.capabilities?.deployment_mode,
  );
  const trialData = useTrialStore((s) => s.data);
  const loadStatus = useTrialStore((s) => s.status);
  const loadTrial = useTrialStore((s) => s.load);
  const refreshTrial = useTrialStore((s) => s.refresh);
  const redeemTrial = useTrialStore((s) => s.redeem);

  const selection = useChatModelStore((s) => s.selection);
  const setSelection = useChatModelStore((s) => s.setSelection);

  const [code, setCode] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [probing, setProbing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [flow, setFlow] = useState<SerialFlowState>(INITIAL_FLOW_STATE);

  const probeGenerationRef = useRef(0);
  const abortControllerRef = useRef<AbortController | null>(null);

  const cancelInFlightProbe = useCallback(() => {
    probeGenerationRef.current += 1;
    abortControllerRef.current?.abort();
    abortControllerRef.current = null;
  }, []);

  useEffect(() => {
    if (authStatus === "authenticated" && trialCap?.available) {
      void loadTrial();
    }
  }, [authStatus, trialCap?.available, loadTrial]);

  useEffect(() => {
    const handleIdentityChanged = () => {
      cancelInFlightProbe();
      setCode("");
      setSubmitting(false);
      setProbing(false);
      setError(null);
      setNotice(null);
      setFlow(INITIAL_FLOW_STATE);
    };
    window.addEventListener(IDENTITY_CHANGED_EVENT, handleIdentityChanged);
    return () => {
      cancelInFlightProbe();
      window.removeEventListener(IDENTITY_CHANGED_EVENT, handleIdentityChanged);
    };
  }, [cancelInFlightProbe]);

  const runTrialProbe = useCallback(
    async (
      boundSnapshot: TrialStatusResponse,
      options: { afterRedeem: boolean },
    ) => {
      cancelInFlightProbe();
      const generation = probeGenerationRef.current;
      const controller = new AbortController();
      abortControllerRef.current = controller;

      setProbing(true);
      setError(null);
      setNotice(null);
      setFlow((prev) => ({
        redeem: options.afterRedeem ? "success" : prev.redeem,
        redeemDetail: options.afterRedeem
          ? "邀请码已校验并绑定当前账号"
          : prev.redeemDetail,
        probe: "running",
        probeDetail: "正在发起一次最小响应探测（走正常最小计量链路）…",
      }));

      try {
        await checkModelConnection({ mode: "managed_trial" }, null, controller.signal);
        if (generation !== probeGenerationRef.current) return;
        const latest = (await refreshTrial()) ?? boundSnapshot;
        if (generation !== probeGenerationRef.current) return;

        const modelId =
          latest.model_name || latest.profile || MANAGED_TRIAL_PROVIDER;
        if (options.afterRedeem) {
          window.dispatchEvent(new Event("guide:redeemed"));
        }
        if (!hasAnyConfiguredByok() || !useChatModelStore.getState().selection) {
          setSelection(modelId, MANAGED_TRIAL_PROVIDER);
          const reasoningLabel = formatTrialReasoningLabel(latest.reasoning_policy);
          setNotice(
            options.afterRedeem
              ? reasoningLabel
                ? `兑换并连接测试成功，已自动设为当前聊天模型（锁定${reasoningLabel}模式）。`
                : "兑换并连接测试成功，已自动设为当前聊天模型（锁定指定模型与思考模式）。"
              : reasoningLabel
                ? `连接测试通过，已自动设为当前聊天模型（锁定${reasoningLabel}模式）。`
                : "连接测试通过，已自动设为当前聊天模型（锁定指定模型与思考模式）。",
          );
        } else {
          setNotice(
            options.afterRedeem
              ? "兑换并连接测试成功。如需使用体验额度，请点击「设为当前聊天模型」手动切换。"
              : "体验模型响应测试通过，可正常使用。",
          );
        }
        setFlow((prev) => ({
          ...prev,
          probe: "success",
          probeDetail: `模型 ${latest.model_name ?? latest.profile ?? "官方体验模型"} 最小响应测试通过`,
        }));
        onVerified?.(latest);
      } catch (err) {
        if (generation !== probeGenerationRef.current) return;
        if (err instanceof DOMException && err.name === "AbortError") return;
        const latest = (await refreshTrial()) ?? boundSnapshot;
        if (generation !== probeGenerationRef.current) return;

        const reason = trialProbeErrorMessage(err);
        setFlow((prev) => ({
          redeem: options.afterRedeem ? "success" : prev.redeem,
          redeemDetail: options.afterRedeem
            ? "邀请码已绑定生效（已保留，无需重复兑换）"
            : prev.redeemDetail,
          probe: "error",
          probeDetail: reason,
        }));
        setError(
          options.afterRedeem
            ? `${reason} 邀请码绑定已保留，请点击「重新测试连接」仅重跑连接测试，无需重复兑换。`
            : reason,
        );
        onProbeFailed?.(reason, latest);
      } finally {
        if (generation === probeGenerationRef.current) {
          setProbing(false);
          abortControllerRef.current = null;
        }
      }
    },
    [cancelInFlightProbe, onProbeFailed, onVerified, refreshTrial, setSelection],
  );

  if (!trialCap?.available) return null;

  const paused = Boolean(trialCap.paused || trialData?.paused);
  const isSelected = selection?.provider === MANAGED_TRIAL_PROVIDER;
  const bound = Boolean(trialData?.bound);
  const helpEntry = getHelpContent(HELP_TOPIC_IDS.MODELS_TRIAL, deploymentMode);

  const handleRedeem = async () => {
    const trimmed = code.trim();
    if (!trimmed || submitting || probing || readOnly) return;
    cancelInFlightProbe();
    setSubmitting(true);
    setError(null);
    setNotice(null);
    setFlow({
      redeem: "running",
      redeemDetail: "正在校验并绑定邀请码…",
      probe: "idle",
      probeDetail: "等待绑定完成后自动测试对应体验模型响应",
    });

    let boundResponse: TrialStatusResponse;
    try {
      boundResponse = await redeemTrial(trimmed);
      setCode("");
    } catch (err) {
      const reason = redeemErrorMessage(err);
      setFlow({
        redeem: "error",
        redeemDetail: reason,
        probe: "idle",
        probeDetail: "未发起模型响应探测",
      });
      setError(reason);
      setSubmitting(false);
      return;
    }

    setSubmitting(false);
    await runTrialProbe(boundResponse, { afterRedeem: true });
  };

  const handleRetest = () => {
    if (!trialData?.bound || submitting || probing || paused || readOnly) return;
    void runTrialProbe(trialData, { afterRedeem: false });
  };

  const handleSelectTrial = () => {
    if (!trialData?.bound || readOnly) return;
    const modelId =
      trialData.model_name || trialData.profile || MANAGED_TRIAL_PROVIDER;
    setSelection(modelId, MANAGED_TRIAL_PROVIDER);
    const reasoningLabel = formatTrialReasoningLabel(trialData.reasoning_policy);
    setNotice(
      reasoningLabel
        ? `已切换为官方体验模型（锁定模型与${reasoningLabel}模式）。`
        : "已切换为官方体验模型（锁定模型与服务端思考模式）。",
    );
  };

  const tag = trialData ? statusTag(trialData, paused) : null;
  const percent = trialRemainingPercent(trialData);
  const usable = Boolean(bound && trialData?.status === "active" && !paused);
  const showSerialSteps = flow.redeem !== "idle" || flow.probe !== "idle";

  const cardBody = (
    <div
      data-testid="trial-starry-card"
      className={`${styles.starryCard} ${compact ? styles.starryCompact : ""} px-4 py-4`}
    >
      <div className={styles.starBackdrop} aria-hidden="true">
        <Sparkles size={16} className={`${styles.starGlyph} ${styles.starGlyphOne}`} />
        <Sparkles size={12} className={`${styles.starGlyph} ${styles.starGlyphTwo}`} />
      </div>

      <div className={`${styles.content} flex flex-col gap-3`}>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Sparkles
              size={18}
              aria-hidden="true"
              style={{ color: "var(--ds-accent-text, #0072f5)" }}
            />
            <span
              className="text-sm font-semibold"
              style={{ color: "var(--ds-text-primary)" }}
            >
              {bound
                ? `${trialData?.display_name ?? "官方体验通道"}${trialData?.model_name ? ` (${trialData.model_name})` : ""}`
                : "官方体验通道 · 输入邀请码免 Key 上手"}
            </span>
            {!readOnly && (
              <SettingsTopicHelpButton
                topicId={HELP_TOPIC_IDS.MODELS_TRIAL}
                ariaLabel="查看官方体验模型帮助说明"
              />
            )}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Tag icon={<Lock size={11} className="mr-1 inline" />} className="m-0">
              模型与思考模式已锁定
            </Tag>
            {tag && bound && (
              <Tag color={tag.color} className="m-0">
                {tag.label}
              </Tag>
            )}
            {!bound && paused && (
              <Tag color="orange" className="m-0">
                已暂停
              </Tag>
            )}
          </div>
        </div>

        {showSerialSteps && (
          <div
            data-testid="trial-serial-progress"
            className={styles.stepList}
            aria-live="polite"
          >
            <div
              className={styles.stepRow}
              data-testid="trial-step-redeem"
              data-step-status={flow.redeem}
            >
              <StepIcon status={flow.redeem} />
              <div className="min-w-0 flex-1">
                <div
                  className="font-medium"
                  style={{ color: "var(--ds-text-primary)" }}
                >
                  1. 校验并绑定邀请码
                </div>
                {flow.redeemDetail && (
                  <div style={{ color: "var(--ds-text-secondary)" }}>
                    {flow.redeemDetail}
                  </div>
                )}
              </div>
            </div>
            <div
              className={styles.stepRow}
              data-testid="trial-step-probe"
              data-step-status={flow.probe}
            >
              <StepIcon status={flow.probe} />
              <div className="min-w-0 flex-1">
                <div
                  className="font-medium"
                  style={{ color: "var(--ds-text-primary)" }}
                >
                  2. 测试对应体验模型响应
                </div>
                {flow.probeDetail && (
                  <div style={{ color: "var(--ds-text-secondary)" }}>
                    {flow.probeDetail}
                  </div>
                )}
              </div>
            </div>
          </div>
        )}

        {notice && <Alert type="success" showIcon title={notice} />}
        {error && <Alert type="error" showIcon title={error} />}

        {authStatus !== "authenticated" ? (
          <p className="m-0 text-xs" style={{ color: "var(--ds-text-secondary)" }}>
            请先登录云账户后再兑换或查看体验邀请码额度。
          </p>
        ) : !bound ? (
          <div className="flex flex-col gap-2.5">
            <p className="m-0 text-xs leading-5" style={{ color: "var(--ds-text-secondary)" }}>
              单人限绑定 1 个邀请码；邀请码仅限本人在此表单输入，提交后将依次完成校验绑定与最小响应测试。
            </p>
            <div
              data-testid="trial-quota-disclosure"
              className={styles.quotaNotice}
            >
              {helpEntry.costAndQuota}
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Input
                aria-label="体验邀请码"
                className="max-w-[360px] flex-1"
                disabled={
                  readOnly || submitting || probing || paused || loadStatus === "loading"
                }
                placeholder="输入体验邀请码（NEKO-XXXX-XXXX）"
                value={code}
                onChange={(event) => {
                  setError(null);
                  setCode(event.target.value);
                }}
                onPressEnter={() => void handleRedeem()}
              />
              <Button
                type="primary"
                loading={submitting || probing}
                disabled={
                  readOnly ||
                  !code.trim() ||
                  paused ||
                  loadStatus === "loading" ||
                  probing
                }
                onClick={() => void handleRedeem()}
              >
                兑换体验额度
              </Button>
            </div>
          </div>
        ) : (
          <div className="flex flex-col gap-2.5">
            <div className="flex flex-wrap items-baseline justify-between gap-2 text-xs">
              <span
                data-testid="trial-balance-summary"
                style={{ color: "var(--ds-text-primary)", fontWeight: 500 }}
              >
                剩余 {formatMicroCny(trialData!.available_micro)} /{" "}
                {formatMicroCny(trialData!.granted_micro)}（{percent}%）
              </span>
              {trialData!.reserved_micro > 0 && (
                <span
                  data-testid="trial-reserved-hint"
                  style={{ color: "var(--ds-text-secondary)" }}
                >
                  冻结中 {formatMicroCny(trialData!.reserved_micro)}
                </span>
              )}
            </div>

            <Progress
              percent={percent}
              showInfo={false}
              size="small"
              status={usable ? "active" : "exception"}
            />

            <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
              <span className="text-xs leading-5" style={{ color: "var(--ds-text-secondary)" }}>
                与个人 BYOK 通道相互隔离，额度耗尽或暂停后不会自动切到你的个人 Key；重新测试连接会按正常最小计量消耗极少体验额度。
              </span>
              <div className="flex flex-wrap items-center gap-2">
                {!readOnly && (
                  <Button
                    size="small"
                    icon={<RefreshCw size={13} aria-hidden="true" />}
                    loading={probing}
                    disabled={submitting || paused || !usable}
                    data-testid="trial-retest-connection"
                    onClick={handleRetest}
                  >
                    重新测试连接
                  </Button>
                )}
                {isSelected ? (
                  <Tag color="purple" className="m-0">
                    当前聊天使用中
                  </Tag>
                ) : (
                  <Button
                    size="small"
                    type="primary"
                    disabled={readOnly || !usable}
                    onClick={handleSelectTrial}
                  >
                    设为当前聊天模型
                  </Button>
                )}
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );

  if (compact) {
    return <div data-testid="trial-model-section">{cardBody}</div>;
  }

  const boundReasoningLabel = bound
    ? formatTrialReasoningLabel(trialData?.reasoning_policy)
    : null;

  return (
    <section className="mb-8" data-testid="trial-model-section">
      <ConsoleSectionHeader
        title="官方体验模型（邀请码）"
        meta={
          boundReasoningLabel
            ? `星空苏打体验通道 · 锁定${boundReasoningLabel}`
            : "星空苏打体验通道 · 服务端锁定模型与思考档位"
        }
      />
      {cardBody}
    </section>
  );
}
