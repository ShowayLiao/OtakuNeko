"use client";

import {
  SettingsLayout,
  SettingsPageHeader,
  SettingsPageTitle,
} from "@/features/Settings/components/SettingsPrimitives";
import { SettingsTopicHelpButton } from "@/features/Settings/components/SettingsTopicHelp";
import { HELP_TOPIC_IDS } from "@/features/Settings/helpContent";
import { PersonalSettingsPage } from "@/features/Personal/PersonalSettingsPage";

export default function MemorySettingsPage() {
  return (
    <SettingsLayout>
      <SettingsPageHeader
        title={
          <span className="inline-flex items-center gap-2">
            <SettingsPageTitle lead="记忆与" accent="个性化" as="span" />
            <SettingsTopicHelpButton
              topicId={HELP_TOPIC_IDS.MEMORY}
              ariaLabel="查看记忆与个性化帮助说明"
            />
          </span>
        }
        subtitle="管理基本偏好与临时便签，并查看学习设置和活动记录。"
      />
      <PersonalSettingsPage />
    </SettingsLayout>
  );
}
