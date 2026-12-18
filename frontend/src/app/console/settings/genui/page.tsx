"use client";

import { LayoutGrid } from "lucide-react";
import {
  SettingsLayout,
  SettingsPageHeader,
} from "@/features/Settings/components/SettingsPrimitives";
import { GenuiSettings } from "@/features/Settings/GenuiSettings";

export default function GenuiSettingsPage() {
  return (
    <SettingsLayout>
      <SettingsPageHeader
        icon={LayoutGrid}
        title="GenUI 显示"
        subtitle="控制富内容卡片的展示方式与密度；仅保存在本设备，不影响模型能力与外部数据源配置。"
      />
      <GenuiSettings />
    </SettingsLayout>
  );
}
