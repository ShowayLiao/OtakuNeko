"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { Button, Segmented, Select } from "antd";
import { Cpu, ShieldAlert } from "lucide-react";

import {
  ChatSettingsCard,
  type ChatSettingsCardStatus,
} from "@/components/chat/ChatSettingsCard";
import { SettingsTopicHelpButton } from "@/features/Settings/components/SettingsTopicHelp";
import { getHelpContent, HELP_TOPIC_IDS } from "@/features/Settings/helpContent";
import { SETTINGS_TARGET_IDS } from "@/features/Settings/registry";
import { IDENTITY_CHANGED_EVENT } from "@/services/agent/identity";
import type { TrialStatusResponse } from "@/services/v2/trial";
import { useApiStore, type ProviderKey } from "@/store/useApiStore";
import { useChatModelStore } from "@/store/useChatModelStore";
import { useFeatureStore } from "@/stores/useFeatureStore";
import { MANAGED_TRIAL_PROVIDER } from "@/stores/useTrialStore";
import {
  ProviderSettingsForm,
  type ProviderCheckResult,
} from "./ProviderSettingsForm";
import { isProviderAdded, PROVIDER_LIST } from "./providers";
import { TrialModelCard } from "./TrialModelCard";

export type ModelSettingsCardTab = "byok" | "trial";

export type ModelSettingsCardMode = "chat" | "onboarding";

export type ModelCardOutcome =
  | "saved"
  | "kept_current"
  | "skipped"
  | "failed"
  | "unverified"
  | "dismissed";

export interface ModelCardOutcomePayload {
  channel: ModelSettingsCardTab | "none";
  provider?: ProviderKey;
  modelName?: string | null;
  profile?: string | null;
}

export interface ModelSettingsCardProps {
  sessionId: string;
  cardId: string;
  targetId?: string;
  title?: string;
  mode?: ModelSettingsCardMode;
  readOnly?: boolean;
  readOnlySummary?: string;
  /** 初始标签页；未指定时在体验可用且尚无个人服务商时优先展示体验页，否则个人模型。 */
  defaultTab?: ModelSettingsCardTab;
  /** 个人模型默认选中的服务商。 */
  defaultProvider?: ProviderKey;
  defaultCollapsed?: boolean;
  collapsed?: boolean;
  onCollapsedChange?: (collapsed: boolean) => void;
  /** 引导或对话编排结果回调：仅在真实校验通过或用户显式跳过/保留现状/关闭时触发。 */
  onStepOutcome?: (
    outcome: ModelCardOutcome,
    payload: ModelCardOutcomePayload,
  ) => void;
}

/**
 * 对话内非阻塞模型设置卡片（RFC-67 §2/§5/§8 & ADR-0051）：
 * - 基于 `ChatSettingsCard` 外壳，绝不设置 `sendPaused` 阻塞输入框；
 * - 支持切换「个人模型 / 体验邀请码」，嵌入共享帮助说明与费用提示；
 * - 明确凭据、体验邀请码与连接测试均仅限本人表单操作，不提供 AI 代填或编辑授权入口；
 * - 个人模型复用 `ProviderSettingsForm`，体验通道复用 `TrialModelCard`（串行两步探测）。
 */
export function ModelSettingsCard({
  sessionId,
  cardId,
  targetId = SETTINGS_TARGET_IDS.AI_MODELS,
  title = "模型接入设置",
  mode = "chat",
  readOnly = false,
  readOnlySummary,
  defaultTab,
  defaultProvider,
  defaultCollapsed = false,
  collapsed,
  onCollapsedChange,
  onStepOutcome,
}: ModelSettingsCardProps) {
  return (
    <ModelSettingsCardInner
      key={`${sessionId}:${cardId}`}
      sessionId={sessionId}
      cardId={cardId}
      targetId={targetId}
      title={title}
      mode={mode}
      readOnly={readOnly}
      readOnlySummary={readOnlySummary}
      defaultTab={defaultTab}
      defaultProvider={defaultProvider}
      defaultCollapsed={defaultCollapsed}
      collapsed={collapsed}
      onCollapsedChange={onCollapsedChange}
      onStepOutcome={onStepOutcome}
    />
  );
}

function ModelSettingsCardInner({
  cardId,
  targetId = SETTINGS_TARGET_IDS.AI_MODELS,
  title = "模型接入设置",
  mode = "chat",
  readOnly = false,
  readOnlySummary,
  defaultTab,
  defaultProvider,
  defaultCollapsed = false,
  collapsed,
  onCollapsedChange,
  onStepOutcome,
}: ModelSettingsCardProps) {
  const apiConfig = useApiStore((s) => s.config);
  const chatSelection = useChatModelStore((s) => s.selection);
  const setChatSelection = useChatModelStore((s) => s.setSelection);
  const trialAvailable = useFeatureStore(
    (s) => Boolean(s.snapshot?.capabilities?.trial_model?.available),
  );
  const deploymentMode = useFeatureStore(
    (s) => s.snapshot?.capabilities?.deployment_mode,
  );

  const hasAnyAddedProvider = useMemo(
    () =>
      PROVIDER_LIST.some((meta) =>
        isProviderAdded(meta.key, apiConfig[meta.key]),
      ),
    [apiConfig],
  );

  const initialProvider: ProviderKey = useMemo(() => {
    if (defaultProvider) return defaultProvider;
    const added = PROVIDER_LIST.find((meta) =>
      isProviderAdded(meta.key, apiConfig[meta.key]),
    );
    return added?.key ?? "deepseek";
  }, [apiConfig, defaultProvider]);

  const [activeTab, setActiveTab] = useState<ModelSettingsCardTab>(() => {
    if (defaultTab) {
      if (defaultTab === "trial" && !trialAvailable) return "byok";
      return defaultTab;
    }
    return trialAvailable && !hasAnyAddedProvider ? "trial" : "byok";
  });
  const [selectedProvider, setSelectedProvider] =
    useState<ProviderKey>(initialProvider);
  const [stepOutcome, setStepOutcome] = useState<ModelCardOutcome | null>(null);
  const [cardError, setCardError] = useState<string | null>(null);

  const effectiveTab: ModelSettingsCardTab =
    activeTab === "trial" && !trialAvailable ? "byok" : activeTab;

  useEffect(() => {
    const handleIdentityChanged = () => {
      setStepOutcome(null);
      setCardError(null);
    };
    window.addEventListener(IDENTITY_CHANGED_EVENT, handleIdentityChanged);
    return () => {
      window.removeEventListener(IDENTITY_CHANGED_EVENT, handleIdentityChanged);
    };
  }, []);

  const helpTopicId =
    effectiveTab === "trial"
      ? HELP_TOPIC_IDS.MODELS_TRIAL
      : HELP_TOPIC_IDS.MODELS_PROVIDER;
  const helpEntry = getHelpContent(helpTopicId, deploymentMode);

  const handleByokProbeResult = useCallback(
    (result: ProviderCheckResult) => {
      if (result.type === "success") {
        setCardError(null);
        if (result.modelName) {
          setChatSelection(result.modelName, selectedProvider);
        }
        setStepOutcome("saved");
        onStepOutcome?.("saved", {
          channel: "byok",
          provider: selectedProvider,
          modelName: result.modelName ?? null,
        });
      } else {
        setStepOutcome("failed");
        onStepOutcome?.("failed", {
          channel: "byok",
          provider: selectedProvider,
          modelName: result.modelName ?? null,
        });
      }
    },
    [onStepOutcome, selectedProvider, setChatSelection],
  );

  const handleTrialVerified = useCallback(
    (status: TrialStatusResponse) => {
      setCardError(null);
      setStepOutcome("saved");
      onStepOutcome?.("saved", {
        channel: "trial",
        profile: status.profile,
        modelName: status.model_name,
      });
    },
    [onStepOutcome],
  );

  const handleTrialProbeFailed = useCallback(
    (_reason: string, status: TrialStatusResponse | null) => {
      // 绑定已生效但响应探测失败时，绝不可推进为 saved（RFC-67 §6.2）。
      setStepOutcome("unverified");
      onStepOutcome?.("unverified", {
        channel: "trial",
        profile: status?.profile ?? null,
        modelName: status?.model_name ?? null,
      });
    },
    [onStepOutcome],
  );

  const handleExplicitDecision = (
    decision: "kept_current" | "skipped" | "dismissed",
  ) => {
    if (readOnly) return;
    setStepOutcome(decision);
    onStepOutcome?.(decision, {
      channel:
        chatSelection?.provider === MANAGED_TRIAL_PROVIDER
          ? "trial"
          : hasAnyAddedProvider
            ? "byok"
            : "none",
      modelName: chatSelection?.modelId ?? null,
    });
  };

  const cardStatus: ChatSettingsCardStatus = readOnly ? "read_only" : "manual";

  const footerActions = !readOnly && (mode === "onboarding" || onStepOutcome) ? (
    <div className="flex flex-wrap items-center gap-2">
      {hasAnyAddedProvider || chatSelection?.provider === MANAGED_TRIAL_PROVIDER ? (
        <Button
          size="small"
          disabled={stepOutcome === "saved"}
          data-testid="model-card-keep-current"
          onClick={() => handleExplicitDecision("kept_current")}
        >
          保持当前模型
        </Button>
      ) : null}
      <Button
        size="small"
        disabled={stepOutcome === "saved"}
        data-testid="model-card-skip"
        onClick={() => handleExplicitDecision("skipped")}
      >
        暂不接入（先手动使用）
      </Button>
    </div>
  ) : undefined;

  return (
    <ChatSettingsCard
      cardId={cardId}
      targetId={targetId}
      title={title}
      status={cardStatus}
      readOnly={readOnly}
      icon={<Cpu size={18} strokeWidth={2} />}
      helpSlot={
        <SettingsTopicHelpButton
          topicId={helpTopicId}
          ariaLabel="查看模型接入帮助说明"
        />
      }
      readOnlySummary={
        readOnlySummary ? (
          <p className="m-0 text-[13px]">{readOnlySummary}</p>
        ) : undefined
      }
      error={cardError}
      defaultCollapsed={defaultCollapsed}
      collapsed={collapsed}
      onCollapsedChange={onCollapsedChange}
      actions={footerActions}
      testId="model-settings-card"
    >
      <div className="flex flex-col gap-3">
        <div
          data-testid="model-card-user-only-notice"
          className="flex items-start gap-2 rounded-lg border px-3 py-2 text-xs leading-5"
          style={{
            borderColor: "var(--ds-border-subtle)",
            background: "var(--ds-surface-sunken)",
            color: "var(--ds-text-secondary)",
          }}
        >
          <ShieldAlert
            size={15}
            aria-hidden="true"
            className="mt-0.5 shrink-0"
            style={{ color: "var(--ds-accent-text)" }}
          />
          <span>
            API Key、体验邀请码与连接测试均仅限本人在此表单操作，不支持 AI 代填凭据或代为提交。
          </span>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2">
          <Segmented
            aria-label="选择模型接入方式"
            data-testid="model-card-tab-switcher"
            value={effectiveTab}
            disabled={readOnly}
            options={[
              { label: "个人模型", value: "byok" },
              ...(trialAvailable
                ? [{ label: "体验邀请码", value: "trial" as const }]
                : []),
            ]}
            onChange={(next) => {
              setCardError(null);
              setActiveTab(next as ModelSettingsCardTab);
            }}
          />
          {!trialAvailable && (
            <span
              data-testid="model-card-trial-unavailable-hint"
              className="text-xs"
              style={{ color: "var(--ds-text-secondary)" }}
            >
              当前部署未开启官方体验通道，请配置个人模型。
            </span>
          )}
        </div>

        <div
          data-testid="model-card-cost-hint"
          className="rounded-lg border border-dashed px-3 py-2 text-xs leading-5"
          style={{
            borderColor: "var(--ds-border-default)",
            color: "var(--ds-text-secondary)",
          }}
        >
          <strong style={{ color: "var(--ds-text-primary)" }}>
            费用与额度提示：
          </strong>
          {helpEntry.costAndQuota}
        </div>

        {effectiveTab === "trial" ? (
          <TrialModelCard
            compact
            readOnly={readOnly}
            onVerified={handleTrialVerified}
            onProbeFailed={handleTrialProbeFailed}
          />
        ) : (
          <div className="flex flex-col gap-3">
            <div>
              <label
                htmlFor={`model-card-provider-${cardId}`}
                className="mb-1.5 block text-[13px] font-medium"
                style={{ color: "var(--text-primary)" }}
              >
                选择服务商
              </label>
              <Select
                id={`model-card-provider-${cardId}`}
                aria-label="选择服务商"
                className="w-full"
                disabled={readOnly}
                value={selectedProvider}
                options={PROVIDER_LIST.map((meta) => ({
                  value: meta.key,
                  label: `${meta.name} — ${meta.description}`,
                }))}
                onChange={(next) => setSelectedProvider(next as ProviderKey)}
              />
            </div>

            <ProviderSettingsForm
              key={selectedProvider}
              providerKey={selectedProvider}
              compact
              readOnly={readOnly}
              autoCheckOnSave
              onProbeResult={handleByokProbeResult}
            />
          </div>
        )}
      </div>
    </ChatSettingsCard>
  );
}
