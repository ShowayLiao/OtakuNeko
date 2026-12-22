"use client";

import { useCallback, useEffect, useState } from "react";
import { Button, theme } from "antd";

import type { DeploymentCapabilities } from "@/services/v2/features";
import { settingsService } from "@/services/v2/settings";
import type { OnboardingSettings } from "@/services/v2/types";
import { useAuthStore } from "@/stores/useAuthStore";
import { useFeatureStore } from "@/stores/useFeatureStore";

export const CHAT_DISCLOSURE_VERSION = "v1";

const DEFAULT_ONBOARDING: OnboardingSettings = {
  dismissed: false,
  completed_at: null,
  skipped_steps: [],
  chat_disclosure_ack_version: null,
};

export function getCostSourceInfo(
  capabilities: DeploymentCapabilities | null,
  selectedProvider: string,
): { badge: string; detail: string } | null {
  if (!capabilities) return null;
  const retentionDays = capabilities.conversation_retention_days;
  const retentionShort = retentionDays > 0 ? ` · ${retentionDays} 天清理` : "";

  if (selectedProvider === "managed_trial") {
    return {
      badge: `体验额度${retentionShort}`,
      detail:
        retentionDays > 0
          ? `使用官方体验邀请码额度（DeepSeek 无思考，实时显示剩余额度）；对话保留 ${retentionDays} 天后自动清理（不影响收藏/进度/周计划）；联网搜索由个人检索 Key 自付，不扣体验额度。`
          : "使用官方体验邀请码额度（DeepSeek 无思考，实时显示剩余额度）；联网搜索由个人检索 Key 自付，不扣体验额度。",
    };
  }

  if (capabilities.deployment_mode === "server_multi_user") {
    return {
      badge: `BYOK${retentionShort}`,
      detail:
        retentionDays > 0
          ? `使用你的个人模型 API Key（费用由模型服务商直接计费，不扣体验额度）；对话保留 ${retentionDays} 天后自动清理；主动登出后本地 Key 自动清除。`
          : "使用你的个人模型 API Key（费用由模型服务商直接计费，不扣体验额度）；主动登出后本地 Key 自动清除。",
    };
  }

  return {
    badge: "本机",
    detail: "使用你的个人模型配置；业务数据与对话记录均保存在本机。",
  };
}

export function CostSourceBadge({ selectedProvider }: { selectedProvider: string }) {
  const { token } = theme.useToken();
  const capabilities = useFeatureStore((s) => s.snapshot?.capabilities ?? null);
  const info = getCostSourceInfo(capabilities, selectedProvider);
  if (!info) return null;

  return (
    <span
      data-testid="cost-source-badge"
      title={info.detail}
      style={{
        display: "inline-flex",
        alignItems: "center",
        padding: "2px 8px",
        borderRadius: 999,
        fontSize: 11,
        lineHeight: 1.4,
        color: token.colorTextSecondary,
        background: token.colorFillQuaternary,
        border: `1px solid ${token.colorBorderSecondary}`,
        whiteSpace: "nowrap",
      }}
    >
      {info.badge}
    </span>
  );
}

export function useChatDisclosure() {
  const authStatus = useAuthStore((s) => s.status);
  const identityEpoch = useAuthStore((s) => s.identityEpoch);
  const capabilities = useFeatureStore((s) => s.snapshot?.capabilities ?? null);
  const [stored, setStored] = useState<OnboardingSettings>(DEFAULT_ONBOARDING);
  const [loaded, setLoaded] = useState(false);
  const [promptVisible, setPromptVisible] = useState(false);

  useEffect(() => {
    if (authStatus !== "authenticated" || capabilities === null) {
      setLoaded(false);
      setPromptVisible(false);
      return;
    }
    let cancelled = false;
    settingsService
      .get()
      .then((envelope) => {
        if (cancelled) return;
        const onboarding = envelope.settings.onboarding ?? DEFAULT_ONBOARDING;
        setStored({
          dismissed: Boolean(onboarding.dismissed),
          completed_at: onboarding.completed_at ?? null,
          skipped_steps: Array.isArray(onboarding.skipped_steps) ? onboarding.skipped_steps : [],
          chat_disclosure_ack_version: onboarding.chat_disclosure_ack_version ?? null,
        });
        setLoaded(true);
      })
      .catch(() => {
        if (!cancelled) setLoaded(false);
      });
    return () => {
      cancelled = true;
    };
  }, [authStatus, identityEpoch, capabilities]);

  const needsAck =
    loaded &&
    capabilities !== null &&
    stored.chat_disclosure_ack_version !== CHAT_DISCLOSURE_VERSION;

  const gateSend = useCallback((): boolean => {
    if (!needsAck) return true;
    setPromptVisible(true);
    return false;
  }, [needsAck]);

  const acknowledge = useCallback(async () => {
    const next: OnboardingSettings = {
      ...stored,
      chat_disclosure_ack_version: CHAT_DISCLOSURE_VERSION,
    };
    setStored(next);
    setPromptVisible(false);
    try {
      await settingsService.update({ onboarding: next });
    } catch {
      // Next reload will reconcile with persisted state.
    }
  }, [stored]);

  return {
    capabilities,
    promptVisible: needsAck && promptVisible,
    gateSend,
    acknowledge,
    dismissPrompt: () => setPromptVisible(false),
  };
}

export function ChatDisclosureBanner({
  capabilities,
  selectedProvider,
  onAcknowledge,
  onDismiss,
}: {
  capabilities: DeploymentCapabilities | null;
  selectedProvider: string;
  onAcknowledge: () => void;
  onDismiss: () => void;
}) {
  const { token } = theme.useToken();
  const info = getCostSourceInfo(capabilities, selectedProvider);
  if (!info) return null;

  return (
    <div
      role="status"
      data-testid="chat-disclosure-banner"
      style={{
        display: "flex",
        flexDirection: "column",
        gap: 8,
        padding: "10px 12px",
        marginBottom: 8,
        borderRadius: 10,
        fontSize: 12,
        lineHeight: 1.5,
        color: token.colorText,
        background: token.colorFillQuaternary,
        border: `1px solid ${token.colorBorderSecondary}`,
      }}
    >
      <div>
        <strong>费用与数据保留说明（{info.badge}）</strong>：{info.detail}
      </div>
      <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
        <Button size="small" onClick={onDismiss}>
          取消
        </Button>
        <Button size="small" type="primary" onClick={onAcknowledge}>
          已知晓并继续
        </Button>
      </div>
    </div>
  );
}
