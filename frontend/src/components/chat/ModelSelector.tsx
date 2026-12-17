"use client";

import { useEffect, useMemo, useState } from "react";
import { Popover } from "antd";
import { Bot, Check, ChevronDown, Settings2 } from "lucide-react";
import { useApiStore } from "@/store/useApiStore";
import { MODEL_LIST } from "@/store/models";
import styles from "./ModelSelector.module.css";

interface ModelSelectorProps {
  value: string; // 当前选中的模型ID
  onChange: (modelId: string, provider: string) => void; // 回调：同时返回模型ID和厂商ID
  onOpenSettings: () => void; // 如果没模型可用，引导去设置
}

export const ModelSelector = ({
  value,
  onChange,
  onOpenSettings,
}: ModelSelectorProps) => {
  // 1. 从 Store 获取所有配置
  const config = useApiStore((s) => s.config);
  const [open, setOpen] = useState(false);

  // 2. 计算可用模型列表 (Derived State)
  const availableOptions = useMemo(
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
      })),
    [config],
  );

  const selected = MODEL_LIST.find((model) => model.id === value);
  const selectedName = selected?.name ?? value;

  // 3. 自动纠正逻辑：
  // 如果当前选中的模型（value）因为用户把 Key 删了而变得不可用，
  // 自动切换到列表里的第一个可用模型。
  useEffect(() => {
    if (availableOptions.length > 0) {
      const isCurrentValid = availableOptions.some(
        (opt) => opt.value === value,
      );
      if (!isCurrentValid) {
        const first = availableOptions[0];
        onChange(first.value, first.provider);
      }
    }
  }, [availableOptions, onChange, value]);

  // 4. 空状态处理
  if (availableOptions.length === 0) {
    return (
      <button
        type="button"
        aria-label="配置模型"
        title="前往 API 设置配置聊天模型"
        onClick={onOpenSettings}
        className={styles.configure}
      >
        <Settings2 size={14} aria-hidden="true" />
        <span>配置模型</span>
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
            const isSelected = option.value === value;
            return (
              <button
                key={option.value}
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
                <Bot size={16} aria-hidden="true" className={styles.optionIcon} />
                <span className={styles.optionName}>{option.name}</span>
                <span className={styles.optionProvider}>{option.provider}</span>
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
        title={selected ? `${selected.name} · ${selected.provider}` : value}
      >
        <Bot size={15} aria-hidden="true" className={styles.icon} />
        <span className={styles.name}>{selectedName}</span>
        <ChevronDown size={14} aria-hidden="true" className={styles.chevron} />
      </button>
    </Popover>
  );
};
