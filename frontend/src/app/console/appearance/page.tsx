"use client";

import {
  SettingsLayout,
  SettingsPageHeader,
} from "@/features/Settings/components/SettingsPrimitives";
import { AppearanceSettings } from "@/features/Settings/AppearanceSettings";

export default function AppearanceSettingsPage() {
  return (
    <SettingsLayout>
      <SettingsPageHeader
        title="外观"
        subtitle="调整 OtakuNeko 的显示方式和主题颜色。"
      />
      <AppearanceSettings />
    </SettingsLayout>
  );
}
