"use client";

import { useEffect, useState } from "react";

import { usePersonalAnalysisTasks } from "./usePersonalAnalysisTasks";
import { usePersonalBackgroundModel } from "./usePersonalBackgroundModel";
import { usePersonalLearningSettings } from "./usePersonalLearningSettings";
import { usePersonalMemories } from "./usePersonalMemories";

export type PersonalSettingsTab = "memory" | "learning" | "activity";

/**
 * Personal 设置页的组合层（F4 拆分）。
 * 数据逻辑按任务域拆到 4 个 hook（学习设置/后台模型/记忆/分析任务），
 * 渲染层（PersonalSettingsPage 与各面板）只消费本组合函数的返回值。
 */
export function usePersonalSettingsController() {
  const learning = usePersonalLearningSettings();
  const background = usePersonalBackgroundModel(learning.setBackgroundRuntime);
  const memories = usePersonalMemories();
  const tasks = usePersonalAnalysisTasks();
  const [activeTab, setActiveTab] = useState<PersonalSettingsTab>(() => {
    if (typeof window === "undefined") return "memory";
    const requested = new URLSearchParams(window.location.search).get("tab");
    return requested === "learning" || requested === "activity"
      ? requested
      : "memory";
  });

  useEffect(() => {
    const syncTabFromUrl = () => {
      const tab = new URLSearchParams(window.location.search).get("tab");
      setActiveTab(tab === "learning" || tab === "activity" ? tab : "memory");
    };
    window.addEventListener("popstate", syncTabFromUrl);
    return () => window.removeEventListener("popstate", syncTabFromUrl);
  }, []);

  return {
    ...learning,
    ...background,
    ...memories,
    ...tasks,
    activeTab,
    setActiveTab,
  };
}

export type PersonalSettingsController = ReturnType<
  typeof usePersonalSettingsController
>;
