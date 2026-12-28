"use client";

import {
  SettingsLayout,
  SettingsPageHeader,
  SettingsPageTitle,
} from "@/features/Settings/components/SettingsPrimitives";
import { SettingsTopicHelpButton } from "@/features/Settings/components/SettingsTopicHelp";
import { HELP_TOPIC_IDS } from "@/features/Settings/helpContent";
import { WebRetrievalSettings } from "@/features/Settings/WebRetrievalSettings";

export default function WebRetrievalSettingsPage() {
  return (
    <SettingsLayout>
      <SettingsPageHeader
        title={
          <span className="inline-flex items-center gap-2">
            <SettingsPageTitle lead="网页" accent="检索" as="span" />
            <SettingsTopicHelpButton
              topicId={HELP_TOPIC_IDS.WEB_RETRIEVAL}
              ariaLabel="查看网页检索帮助说明"
            />
          </span>
        }
        subtitle="配置 DeepSeek 检索密钥与每次提交的调用上限；保存不会发起检索，实际使用时可能需要付费。"
      />
      <WebRetrievalSettings />
    </SettingsLayout>
  );
}
