"use client";

import { Globe } from "lucide-react";
import {
  SettingsLayout,
  SettingsPageHeader,
} from "@/features/Settings/components/SettingsPrimitives";
import { WebRetrievalSettings } from "@/features/Settings/WebRetrievalSettings";

export default function WebRetrievalSettingsPage() {
  return (
    <SettingsLayout>
      <SettingsPageHeader
        icon={Globe}
        title="网页检索"
        subtitle="配置 DeepSeek 检索密钥与每次提交的调用上限；保存不会发起检索，实际使用时可能需要付费。"
      />
      <WebRetrievalSettings />
    </SettingsLayout>
  );
}
