"use client";

import { useEffect, useState } from "react";
import { Alert, Button, Input, Progress, Tag } from "antd";
import { Lock, Sparkles } from "lucide-react";

import { ConsoleSectionHeader } from "@/features/AIConsole/ConsolePage";
import { ApiError } from "@/services/v2/http";
import type { TrialStatusResponse } from "@/services/v2/trial";
import { useApiStore } from "@/store/useApiStore";
import { useChatModelStore } from "@/store/useChatModelStore";
import { useAuthStore } from "@/stores/useAuthStore";
import { useFeatureStore } from "@/stores/useFeatureStore";
import {
  formatMicroCny,
  MANAGED_TRIAL_PROVIDER,
  trialRemainingPercent,
  useTrialStore,
} from "@/stores/useTrialStore";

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

/**
 * 独立「官方体验模型（邀请码）」管理卡片：
 * - 100% 由服务端 /api/v2/features 的 trial_model.available 驱动显隐（本机/Desktop 不渲染）；
 * - 体验通道锁定服务端路由模型与无思考模式，不可调节模型或思考强度；
 * - 额度按人民币金额 + 剩余百分比进度条展示，耗尽后绝不自动切个人 BYOK Key。
 */
export function TrialModelCard() {
  const authStatus = useAuthStore((s) => s.status);
  const trialCap = useFeatureStore(
    (s) => s.snapshot?.capabilities?.trial_model ?? null,
  );
  const trialData = useTrialStore((s) => s.data);
  const loadStatus = useTrialStore((s) => s.status);
  const loadTrial = useTrialStore((s) => s.load);
  const redeemTrial = useTrialStore((s) => s.redeem);

  const selection = useChatModelStore((s) => s.selection);
  const setSelection = useChatModelStore((s) => s.setSelection);

  const [code, setCode] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    if (authStatus === "authenticated" && trialCap?.available) {
      void loadTrial();
    }
  }, [authStatus, trialCap?.available, loadTrial]);

  if (!trialCap?.available) return null;

  const paused = Boolean(trialCap.paused || trialData?.paused);
  const isSelected = selection?.provider === MANAGED_TRIAL_PROVIDER;
  const bound = Boolean(trialData?.bound);

  const handleRedeem = async () => {
    const trimmed = code.trim();
    if (!trimmed || submitting) return;
    setSubmitting(true);
    setError(null);
    setNotice(null);
    try {
      const response = await redeemTrial(trimmed);
      setCode("");
      const modelId = response.model_name || response.profile || MANAGED_TRIAL_PROVIDER;
      window.dispatchEvent(new Event("guide:redeemed"));
      if (!hasAnyConfiguredByok() || !selection) {
        setSelection(modelId, MANAGED_TRIAL_PROVIDER);
        setNotice("兑换成功，已自动设为当前聊天模型（锁定无思考模式）。");
      } else {
        setNotice("兑换成功。如需使用体验额度，请点击「设为当前聊天模型」手动切换。");
      }
    } catch (err) {
      setError(redeemErrorMessage(err));
    } finally {
      setSubmitting(false);
    }
  };

  const handleSelectTrial = () => {
    if (!trialData?.bound) return;
    const modelId = trialData.model_name || trialData.profile || MANAGED_TRIAL_PROVIDER;
    setSelection(modelId, MANAGED_TRIAL_PROVIDER);
    setNotice("已切换为官方体验模型（锁定模型与无思考模式）。");
  };

  const tag = trialData ? statusTag(trialData, paused) : null;
  const percent = trialRemainingPercent(trialData);
  const usable = Boolean(bound && trialData?.status === "active" && !paused);

  return (
    <section className="mb-8" data-testid="trial-model-section">
      <ConsoleSectionHeader
        title="官方体验模型（邀请码）"
        meta="锁定模型 · 无思考"
      />

      <div
        className="flex flex-col gap-3 rounded-[10px] border bg-[var(--surface-main)] px-4 py-4"
        style={{ borderColor: "var(--border-subtle)" }}
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Sparkles size={18} aria-hidden="true" style={{ color: "var(--accent, #BD54C6)" }} />
            <span className="text-sm font-medium" style={{ color: "var(--text-primary)" }}>
              {bound
                ? `${trialData?.display_name ?? "官方体验通道"}${trialData?.model_name ? ` (${trialData.model_name})` : ""}`
                : "输入邀请码即可免 API Key 体验"}
            </span>
          </div>
          <div className="flex items-center gap-2">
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

        {notice && (
          <Alert type="success" showIcon message={notice} />
        )}
        {error && (
          <Alert type="error" showIcon message={error} />
        )}

        {authStatus !== "authenticated" ? (
          <p className="m-0 text-xs" style={{ color: "var(--text-secondary)" }}>
            请先登录云账户后再兑换或查看体验邀请码额度。
          </p>
        ) : !bound ? (
          <div className="flex flex-col gap-2.5">
            <p className="m-0 text-xs" style={{ color: "var(--text-secondary)" }}>
              单人限绑定 1 个邀请码；兑换后自动路由至官方指定的无思考模型，无需配置个人 Key。
            </p>
            <div className="flex flex-wrap items-center gap-2">
              <Input
                aria-label="体验邀请码"
                className="max-w-[360px] flex-1"
                disabled={submitting || paused || loadStatus === "loading"}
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
                loading={submitting}
                disabled={!code.trim() || paused || loadStatus === "loading"}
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
                style={{ color: "var(--text-primary)", fontWeight: 500 }}
              >
                剩余 {formatMicroCny(trialData!.available_micro)} /{" "}
                {formatMicroCny(trialData!.granted_micro)}（{percent}%）
              </span>
              {trialData!.reserved_micro > 0 && (
                <span
                  data-testid="trial-reserved-hint"
                  style={{ color: "var(--text-secondary)" }}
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
              <span className="text-xs" style={{ color: "var(--text-secondary)" }}>
                与个人 BYOK 通道相互隔离，额度耗尽或暂停后不会自动切到你的个人 Key。
              </span>
              {isSelected ? (
                <Tag color="purple" className="m-0">
                  当前聊天使用中
                </Tag>
              ) : (
                <Button
                  size="small"
                  type="primary"
                  disabled={!usable}
                  onClick={handleSelectTrial}
                >
                  设为当前聊天模型
                </Button>
              )}
            </div>
          </div>
        )}
      </div>
    </section>
  );
}
