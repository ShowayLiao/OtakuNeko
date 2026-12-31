"use client";

import { useEffect, useMemo, useState } from "react";
import { Popover } from "antd";
import { Bot, Check, ChevronDown, Lock, Settings2 } from "lucide-react";
import { useApiStore } from "@/store/useApiStore";
import { MODEL_LIST } from "@/store/models";
import { useFeatureStore } from "@/stores/useFeatureStore";
import {
  formatMicroCny,
  formatTrialReasoningLabel,
  MANAGED_TRIAL_PROVIDER,
  useTrialStore,
} from "@/stores/useTrialStore";
import styles from "./ModelSelector.module.css";

interface ModelSelectorProps {
  value: string; // 当前选中的模型ID
  selectedProvider?: string; // 当前选中的服务商ID（用于区分 managed_trial 与 BYOK）
  onChange: (modelId: string, provider: string) => void; // 回调：同时返回模型ID和厂商ID
  onOpenSettings: () => void; // 如果没模型可用，引导去设置
}

export const ModelSelector = ({
  value,
  selectedProvider = "",
  onChange,
  onOpenSettings,
}: ModelSelectorProps) => {
  // 1. 从 Store 获取所有配置与体验通道状态
  const config = useApiStore((s) => s.config);
  const trialCap = useFeatureStore(
    (s) => s.snapshot?.capabilities?.trial_model ?? null,
  );
  const trialData = useTrialStore((s) => s.data);
  const [open, setOpen] = useState(false);

  const trialOption = useMemo(() => {
    if (!trialCap?.available || !trialData?.bound) return null;
    const paused = Boolean(trialCap.paused || trialData.paused);
    const statusLabel = paused
      ? "已暂停"
      : trialData.status === "active"
        ? `剩余 ${formatMicroCny(trialData.available_micro)}`
        : trialData.status === "suspended"
          ? "已停用"
          : "已用完";
    const reasoningLabel = formatTrialReasoningLabel(trialData.reasoning_policy);
    return {
      value: trialData.model_name || trialData.profile || MANAGED_TRIAL_PROVIDER,
      name: `${trialData.display_name || "官方体验模型"}${reasoningLabel ? `（${reasoningLabel}）` : ""}`,
      provider: MANAGED_TRIAL_PROVIDER,
      providerLabel: `体验额度 · ${statusLabel}`,
      locked: true,
    };
  }, [trialCap, trialData]);

  // 2. 计算可用 BYOK 模型列表 (Derived State)
  const byokOptions = useMemo(
    () =>
      MODEL_LIST.filter((model) => {
        const providerConfig = config[model.provider as keyof typeof config];
        // 判定标准：厂商存在 + 已启用 + (有Key 或者 是Ollama/本地模型)
        return (
          providerConfig &&
          providerConfig.enabled &&
          (providerConfig.apiKey || model.provider === "ollama")
        );
      }).map((model) => ({
        value: model.id,
        name: model.name,
        provider: model.provider,
        providerLabel: model.provider,
        locked: false,
      })),
    [config],
  );

  const availableOptions = useMemo(
    () => (trialOption ? [trialOption, ...byokOptions] : byokOptions),
    [trialOption, byokOptions],
  );

  const isTrialSelected = selectedProvider === MANAGED_TRIAL_PROVIDER;
  const selected = isTrialSelected
    ? trialOption
    : byokOptions.find(
        (opt) =>
          opt.value === value &&
          (!selectedProvider || opt.provider === selectedProvider),
      ) ?? MODEL_LIST.find((model) => model.id === value);
  const selectedName = selected?.name ?? value;

  // 3. 自动纠正逻辑：
  // - 若当前显式处于 managed_trial，严格遵守 RFC-04 互斥规则，绝不自动回退到 BYOK；
  // - 否则若当前 BYOK 选中的模型不可用，自动切到首个可用模型。
  useEffect(() => {
    if (isTrialSelected) return;
    if (availableOptions.length > 0) {
      const isCurrentValid = availableOptions.some(
        (opt) =>
          opt.value === value &&
          (!selectedProvider || opt.provider === selectedProvider),
      );
      if (!isCurrentValid) {
        const first = availableOptions[0];
        onChange(first.value, first.provider);
      }
    }
  }, [availableOptions, isTrialSelected, onChange, selectedProvider, value]);

  // 4. 空状态处理
  if (availableOptions.length === 0) {
    return (
      <button
        type="button"
        aria-label="配置模型"
        title="前往模型管理配置聊天模型或体验邀请码"
        onClick={onOpenSettings}
        className={styles.configure}
      >
        <Settings2 size={14} aria-hidden="true" />
        <span>配置模型</span>
      </button>
    );
  }

  // 5. 仅绑定了邀请码体验通道（无个人 BYOK）：锁定模型与思考模式，不提供切换下拉
  if (trialOption && byokOptions.length === 0) {
    return (
      <button
        type="button"
        data-testid="locked-trial-model"
        className={styles.trigger}
        aria-label="官方体验模型（已锁定）"
        title={`${trialOption.name} · ${trialOption.providerLabel}（模型与思考模式已锁定，点击查看额度或配置个人模型）`}
        onClick={onOpenSettings}
      >
        <Lock size={14} aria-hidden="true" className={styles.icon} />
        <span className={styles.name}>{trialOption.name}</span>
      </button>
    );
  }

  return (
    <Popover
      trigger="click"
      placement="topRight"
      arrow={false}
      autoAdjustOverflow
      open={open}
      onOpenChange={setOpen}
      content={
        <div className={styles.menu} role="menu" aria-label="聊天模型">
          {availableOptions.map((option) => {
            const isSelected =
              option.provider === MANAGED_TRIAL_PROVIDER
                ? isTrialSelected
                : !isTrialSelected &&
                  option.value === value &&
                  (!selectedProvider || option.provider === selectedProvider);
            return (
              <button
                key={`${option.provider}:${option.value}`}
                type="button"
                role="menuitemradio"
                aria-checked={isSelected}
                className={`${styles.option} ${
                  isSelected ? styles.selected : ""
                }`}
                onClick={() => {
                  setOpen(false);
                  onChange(option.value, option.provider);
                }}
              >
                {option.locked ? (
                  <Lock size={15} aria-hidden="true" className={styles.optionIcon} />
                ) : (
                  <Bot size={16} aria-hidden="true" className={styles.optionIcon} />
                )}
                <span className={styles.optionName}>{option.name}</span>
                <span className={styles.optionProvider}>{option.providerLabel}</span>
                {isSelected ? (
                  <Check size={14} aria-hidden="true" className={styles.optionCheck} />
                ) : null}
              </button>
            );
          })}
        </div>
      }
    >
      <button
        type="button"
        className={styles.trigger}
        aria-label="聊天模型"
        aria-haspopup="menu"
        aria-expanded={open}
        title={
          isTrialSelected && trialOption
            ? `${trialOption.name} · ${trialOption.providerLabel}`
            : selected
              ? `${selected.name} · ${selected.provider}`
              : value
        }
      >
        {isTrialSelected ? (
          <Lock size={14} aria-hidden="true" className={styles.icon} />
        ) : (
          <Bot size={15} aria-hidden="true" className={styles.icon} />
        )}
        <span className={styles.name}>{selectedName}</span>
        <ChevronDown size={14} aria-hidden="true" className={styles.chevron} />
      </button>
    </Popover>
  );
};
