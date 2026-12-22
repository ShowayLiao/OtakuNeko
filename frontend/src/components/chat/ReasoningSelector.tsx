"use client";

import { useEffect, useState } from "react";
import { Button, Popover } from "antd";
import { ChevronDown, Gauge } from "lucide-react";
import { useApiStore } from "@/store/useApiStore";
import {
  useChatModelStore,
  type ReasoningSelection,
} from "@/store/useChatModelStore";
import { getModelReasoningCapabilities } from "@/services/agent/modelCheck";
import { MANAGED_TRIAL_PROVIDER } from "@/stores/useTrialStore";
import styles from "./ReasoningSelector.module.css";

const LABELS: Record<ReasoningSelection, string> = {
  off: "关闭",
  auto: "自动",
  low: "低",
  high: "高",
  max: "最高",
};

const HINTS: Record<ReasoningSelection, string> = {
  off: "不进行思考，直接回答",
  auto: "沿用模型或服务商的默认行为",
  low: "轻量思考，适合简单问题",
  high: "更深入的推理",
  max: "最高档位，耗时可能更长",
};

/**
 * Reasoning effort menu beside the model selector.
 *
 * The available levels come from the backend capability endpoint for the
 * selected model; the choice only applies to the next Run and the running Run
 * keeps its admitted setting.
 */
export const ReasoningSelector = () => {
  const selection = useChatModelStore((state) => state.selection);
  const reasoning = useChatModelStore((state) => state.reasoning);
  const selections = useChatModelStore((state) => state.reasoningSelections);
  const status = useChatModelStore((state) => state.reasoningStatus);
  const setReasoning = useChatModelStore((state) => state.setReasoning);
  const setReasoningCapabilities = useChatModelStore(
    (state) => state.setReasoningCapabilities,
  );
  const config = useApiStore((state) => state.config);
  const [open, setOpen] = useState(false);

  const modelId = selection?.modelId ?? "";
  const provider = selection?.provider ?? "";
  const endpoint = provider
    ? (config[provider as keyof typeof config]?.endpoint?.trim() ?? "")
    : "";

  useEffect(() => {
    if (provider === MANAGED_TRIAL_PROVIDER) {
      setReasoningCapabilities(["off"], "unsupported");
      return;
    }
    if (!modelId || !endpoint) {
      setReasoningCapabilities(["auto"], "unsupported");
      return;
    }
    const controller = new AbortController();
    let active = true;
    setReasoningCapabilities([], "loading");
    getModelReasoningCapabilities({ name: modelId, endpoint }, controller.signal)
      .then((capabilities) => {
        if (!active) return;
        setReasoningCapabilities(
          capabilities.selections,
          capabilities.supported ? "ready" : "unsupported",
        );
      })
      .catch(() => {
        if (!active) return;
        setReasoningCapabilities(["auto"], "unsupported");
      });
    return () => {
      active = false;
      controller.abort();
    };
  }, [modelId, provider, endpoint, setReasoningCapabilities]);

  // Switching models re-validates the local choice. The stored value stays as
  // the user's preference, but a level the selected model cannot honour is
  // displayed (and sent) as "auto" until the user picks another level.
  if (status !== "ready" || selections.length <= 1) return null;

  const active: ReasoningSelection = selections.includes(reasoning)
    ? reasoning
    : "auto";
  const stale = active !== reasoning;

  return (
    <div className={styles.wrap}>
      <Popover
        trigger="click"
        placement="topRight"
        open={open}
        onOpenChange={setOpen}
        arrow={false}
        autoAdjustOverflow
        content={
          <div className={styles.menu} role="menu" aria-label="思考强度">
            {selections.map((choice) => (
              <button
                key={choice}
                type="button"
                role="menuitemradio"
                aria-checked={choice === active}
                className={`${styles.option} ${
                  choice === active ? styles.selected : ""
                }`}
                onClick={() => {
                  setReasoning(choice);
                  setOpen(false);
                }}
              >
                <span className={styles.optionLabel}>{LABELS[choice]}</span>
                <span className={styles.optionHint}>{HINTS[choice]}</span>
              </button>
            ))}
          </div>
        }
      >
        <Button
          type="text"
          className={styles.trigger}
          aria-label={`思考强度：${LABELS[active]}`}
          aria-haspopup="menu"
          aria-expanded={open}
          title={stale ? "原档位不可用，已切换为自动" : "思考强度"}
        >
          <Gauge size={15} aria-hidden="true" />
          <span className={styles.label}>{LABELS[active]}</span>
          <ChevronDown size={14} aria-hidden="true" className={styles.chevron} />
        </Button>
      </Popover>
      {stale && (
        <span className={styles.notice} role="status">
          原档位不可用，已切换为自动
        </span>
      )}
    </div>
  );
};
