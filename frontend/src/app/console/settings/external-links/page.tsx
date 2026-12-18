"use client";

import {
  SettingsLayout,
  SettingsPageHeader,
} from "@/features/Settings/components/SettingsPrimitives";
import { ExternalLinksSettings } from "@/features/Settings/ExternalLinksSettings";

export default function ExternalLinksSettingsPage() {
  return (
    <SettingsLayout>
      <SettingsPageHeader
        title="外部链接"
        subtitle="配置作品海报与详情中跳转到第三方平台的入口，仅做展示与跳转。"
      />
      <ExternalLinksSettings />
    </SettingsLayout>
  );
}
