"use client";

import {
  SettingsLayout,
  SettingsPageHeader,
  SettingsPageTitle,
} from "@/features/Settings/components/SettingsPrimitives";
import { SettingsTopicHelpButton } from "@/features/Settings/components/SettingsTopicHelp";
import { HELP_TOPIC_IDS } from "@/features/Settings/helpContent";
import { AppearanceSettings } from "@/features/Settings/AppearanceSettings";

export default function AppearanceSettingsPage() {
  return (
    <SettingsLayout>
      <SettingsPageHeader
        title={
          <span className="inline-flex items-center gap-2">
            <SettingsPageTitle lead="外" accent="观" as="span" />
            <SettingsTopicHelpButton
              topicId={HELP_TOPIC_IDS.APPEARANCE}
              ariaLabel="查看外观帮助说明"
            />
          </span>
        }
        subtitle="调整 NekoMeow 的显示方式和主题颜色。"
      />
      <AppearanceSettings />
    </SettingsLayout>
  );
}
