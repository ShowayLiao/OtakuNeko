"use client";

import {
  SettingsLayout,
  SettingsPageTitle,
} from "@/features/Settings/components/SettingsPrimitives";
import { SettingsTopicHelpButton } from "@/features/Settings/components/SettingsTopicHelp";
import { HELP_TOPIC_IDS } from "@/features/Settings/helpContent";
import { GenuiSettings } from "@/features/Settings/GenuiSettings";

export default function GenuiSettingsPage() {
  return (
    <SettingsLayout>
      <header className="mb-7">
        <div className="flex items-center gap-2">
          <SettingsPageTitle lead="GenUI " accent="显示" />
          <SettingsTopicHelpButton
            topicId={HELP_TOPIC_IDS.GENUI}
            ariaLabel="查看 GenUI 显示帮助说明"
          />
        </div>
        <p
          className="mt-1.5 max-w-[64ch] text-[13px] leading-5"
          style={{ color: "var(--ds-text-secondary)" }}
        >
          控制富内容卡片的展示方式与密度；仅保存在本设备，不影响模型能力与外部数据源配置。
        </p>
      </header>
      <GenuiSettings />
    </SettingsLayout>
  );
}
