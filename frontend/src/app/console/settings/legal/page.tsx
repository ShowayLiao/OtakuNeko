"use client";

import { SettingsLayout } from "@/features/Settings/components/SettingsPrimitives";
import { LegalSettings } from "@/features/Settings/LegalSettings";

export default function LegalSettingsPage() {
  return (
    <SettingsLayout>
      <LegalSettings />
    </SettingsLayout>
  );
}
