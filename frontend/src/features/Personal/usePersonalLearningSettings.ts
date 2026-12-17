"use client";

import { theme } from "antd";
import { useCallback, useEffect, useRef, useState } from "react";

import { IDENTITY_CHANGED_EVENT } from "@/services/agent/identity";
import { ApiError } from "@/services/v2/http";
import {
  getLearningSettings,
  updateLearningSettings,
  type BackgroundBudget,
  type LearningSettingKey,
  type LearningSettingsChanges,
} from "@/services/v2/personal";

import {
  BUDGET_FIELD_META,
  describeError,
  formatBudgetValue,
  formatTimestamp,
  type Feedback,
} from "./personalSettingsSupport";

/**
 * 学习设置 / 后台预算 / 后台运行能力状态（F4 Personal hook 拆分）。
 * 后台模型授权会回写 `background_runtime.model_authorized`，因此该状态在此
 * 持有，并由组合层注入 setter 给 usePersonalBackgroundModel。
 */
export function usePersonalLearningSettings() {
  const { token } = theme.useToken();
  const identityGeneration = useRef(0);
  const [settings, setSettings] = useState<
    Awaited<ReturnType<typeof getLearningSettings>>["settings"] | null
  >(null);
  const [backgroundRuntime, setBackgroundRuntime] = useState<
    Awaited<ReturnType<typeof getLearningSettings>>["background_runtime"] | null
  >(null);
  const [effectiveBudget, setEffectiveBudget] = useState<
    Awaited<ReturnType<typeof getLearningSettings>>["effective_budget"] | null
  >(null);
  const [budgetLimits, setBudgetLimits] = useState<BackgroundBudget | null>(
    null,
  );
  const [budgetDraft, setBudgetDraft] = useState<BackgroundBudget | null>(null);
  const [budgetSaving, setBudgetSaving] = useState(false);
  const [settingsLoading, setSettingsLoading] = useState(true);
  const [settingsError, setSettingsError] = useState<string | null>(null);
  const [savingKey, setSavingKey] = useState<LearningSettingKey | null>(null);
  const [feedback, setFeedback] = useState<Feedback | null>(null);
  const [learningConsentOpen, setLearningConsentOpen] = useState(false);

  const loadSettings = useCallback(async (showSpinner = true) => {
    const generation = identityGeneration.current;
    if (showSpinner) {
      setSettingsLoading(true);
    }
    setSettingsError(null);
    try {
      const response = await getLearningSettings();
      if (generation !== identityGeneration.current) return;
      setSettings(response.settings);
      setBackgroundRuntime(response.background_runtime);
      setEffectiveBudget(response.effective_budget);
      setBudgetLimits(response.background_budget_limits ?? null);
      setBudgetDraft(response.settings.background_budget);
    } catch (error) {
      if (generation !== identityGeneration.current) return;
      setSettingsError(describeError(error));
    } finally {
      if (showSpinner && generation === identityGeneration.current) {
        setSettingsLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    void loadSettings();
  }, [loadSettings]);

  useEffect(() => {
    const handleIdentityChange = () => {
      identityGeneration.current += 1;
      setSettings(null);
      setSavingKey(null);
      setBudgetSaving(false);
      setLearningConsentOpen(false);
      setBackgroundRuntime(null);
      setEffectiveBudget(null);
      setSettingsError(null);
      setFeedback(null);
      setSettingsLoading(true);
      void loadSettings();
    };
    window.addEventListener(IDENTITY_CHANGED_EVENT, handleIdentityChange);
    return () =>
      window.removeEventListener(IDENTITY_CHANGED_EVENT, handleIdentityChange);
  }, [loadSettings]);

  const handleToggle = async (
    key: LearningSettingKey,
    consentConfirmed = false,
  ) => {
    if (!settings || savingKey !== null) {
      return;
    }
    const nextValue = !settings[key];
    if (
      key === "dreaming_enabled" &&
      nextValue &&
      settings.informed_at === null &&
      !consentConfirmed
    ) {
      setLearningConsentOpen(true);
      return;
    }
    const informed = settings.informed_at !== null || consentConfirmed;
    const generation = identityGeneration.current;
    const changes: LearningSettingsChanges = { [key]: nextValue };
    setSavingKey(key);
    setFeedback(null);
    try {
      const response = await updateLearningSettings(
        changes,
        settings.version,
        informed,
      );
      if (generation !== identityGeneration.current) return;
      setSettings(response.settings);
      setBackgroundRuntime(response.background_runtime);
      setEffectiveBudget(response.effective_budget);
      setFeedback({
        kind: "success",
        text: `已保存，当前版本 v${response.settings.version}。`,
      });
      if (consentConfirmed) setLearningConsentOpen(false);
    } catch (error) {
      if (generation !== identityGeneration.current) return;
      if (error instanceof ApiError && error.status === 409) {
        setFeedback({
          kind: "warning",
          text: "设置已在其他会话中更新，已重新加载最新状态，请确认后重试。",
        });
        await loadSettings(false);
      } else {
        setFeedback({ kind: "error", text: describeError(error) });
      }
    } finally {
      if (generation === identityGeneration.current) setSavingKey(null);
    }
  };

  const handleSaveBudget = async () => {
    if (!settings || !budgetDraft || !budgetLimits || budgetSaving) {
      return;
    }
    const nextBudget: BackgroundBudget = {
      max_evidence_items_per_run: Math.trunc(
        budgetDraft.max_evidence_items_per_run,
      ),
      max_runs_per_day: Math.trunc(budgetDraft.max_runs_per_day),
    };
    if (
      nextBudget.max_evidence_items_per_run < 1 ||
      nextBudget.max_evidence_items_per_run >
        budgetLimits.max_evidence_items_per_run ||
      nextBudget.max_runs_per_day < 1 ||
      nextBudget.max_runs_per_day > budgetLimits.max_runs_per_day
    ) {
      setFeedback({
        kind: "error",
        text: `额度需为 1–${budgetLimits.max_evidence_items_per_run} 条、1–${budgetLimits.max_runs_per_day} 次之间的整数。`,
      });
      return;
    }
    const generation = identityGeneration.current;
    setBudgetSaving(true);
    setFeedback(null);
    try {
      const response = await updateLearningSettings(
        {},
        settings.version,
        settings.informed_at !== null,
        undefined,
        nextBudget,
      );
      if (generation !== identityGeneration.current) return;
      setSettings(response.settings);
      setBackgroundRuntime(response.background_runtime);
      setEffectiveBudget(response.effective_budget);
      setBudgetLimits(response.background_budget_limits ?? budgetLimits);
      setBudgetDraft(response.settings.background_budget);
      setFeedback({
        kind: "success",
        text: `已保存运行额度，当前版本 v${response.settings.version}。`,
      });
    } catch (error) {
      if (generation !== identityGeneration.current) return;
      if (error instanceof ApiError && error.status === 409) {
        setFeedback({
          kind: "warning",
          text: "设置已在其他会话中更新，已重新加载最新状态，请确认后重试。",
        });
        await loadSettings(false);
      } else {
        setFeedback({ kind: "error", text: describeError(error) });
      }
    } finally {
      if (generation === identityGeneration.current) setBudgetSaving(false);
    }
  };

  const informed = settings?.informed_at != null;

  const budgetEntries = settings ? Object.entries(settings.background_budget) : [];
  const budgetItems = budgetEntries
    .filter(([key]) => key in BUDGET_FIELD_META)
    .map(([key, value]) => ({
      label: BUDGET_FIELD_META[key].label,
      value: formatBudgetValue(value, BUDGET_FIELD_META[key].unit),
    }));
  const effectiveBudgetItems = effectiveBudget
    ? [
        {
          label: "单次运行证据上限",
          value: `${effectiveBudget.max_evidence_items_per_run} 条`,
        },
        {
          label: "每日后台运行上限",
          value: `${effectiveBudget.max_runs_per_day} 次`,
        },
        {
          label: "今日已派发",
          value: `${effectiveBudget.dispatched_runs_today} 次`,
        },
        {
          label: "今日剩余额度",
          value: `${effectiveBudget.remaining_runs_today} 次`,
        },
        { label: "额度日期（UTC）", value: effectiveBudget.utc_date },
      ]
    : [];
  const budgetReadOnlyItems = effectiveBudgetItems.slice(2);
  const backgroundRuntimeText = backgroundRuntime?.available
    ? backgroundRuntime.model_authorized
      ? "后台任务调度与模型授权均已就绪。"
      : "后台任务调度已连接；请先授权一个模型，分析任务才会启动。"
    : backgroundRuntime?.reason_code === "background_runtime_not_connected"
      ? "后台协调器尚未接通；开关可以保存，但当前不会自动启动后台 Run。"
      : backgroundRuntime?.reason_code === "server_model_not_configured"
        ? "尚未配置服务端后台模型；浏览器 BYOK 凭据不会用于后台 Run。"
        : "后台运行能力状态暂不可用，请稍后刷新。";
  const otherBudgetItems = budgetEntries
    .filter(([key]) => !(key in BUDGET_FIELD_META))
    .map(([key, value]) => ({
      label: key,
      value: formatBudgetValue(value),
    }));
  const advancedItems = settings
    ? [
        { label: "配置版本", value: `v${settings.version}` },
        {
          label: "首次告知时间",
          value: settings.informed_at
            ? formatTimestamp(settings.informed_at)
            : "—",
        },
        { label: "更新时间", value: formatTimestamp(settings.updated_at) },
      ]
    : [];

  const feedbackColor =
    feedback?.kind === "error"
      ? token.colorError
      : feedback?.kind === "warning"
        ? token.colorWarning
        : token.colorSuccess;

  return {
    settings,
    backgroundRuntime,
    setBackgroundRuntime,
    effectiveBudget,
    budgetLimits,
    budgetDraft,
    setBudgetDraft,
    budgetSaving,
    settingsLoading,
    settingsError,
    savingKey,
    feedback,
    setFeedback,
    learningConsentOpen,
    setLearningConsentOpen,
    loadSettings,
    handleToggle,
    handleSaveBudget,
    informed,
    budgetItems,
    budgetReadOnlyItems,
    effectiveBudgetItems,
    backgroundRuntimeText,
    otherBudgetItems,
    advancedItems,
    feedbackColor,
  };
}
