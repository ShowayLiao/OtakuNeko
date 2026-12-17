"use client";

import {
  SettingsLayout,
  SettingsPageHeader,
} from "@/features/Settings/components/SettingsPrimitives";
import { PersonalSettingsPage } from "@/features/Personal/PersonalSettingsPage";

export default function MemorySettingsPage() {
  return (
    <SettingsLayout>
      <SettingsPageHeader
        title="记忆与个性化"
        subtitle="管理基本偏好与临时便签，并查看学习设置和活动记录。"
      />
      <PersonalSettingsPage />
    </SettingsLayout>
  );
}
