"use client";

import { SettingsLayout } from "@/features/Settings/components/SettingsPrimitives";
import { ExternalLinksSettings } from "@/features/Settings/ExternalLinksSettings";

export default function ExternalLinksSettingsPage() {
  return (
    <SettingsLayout>
      <ExternalLinksSettings />
    </SettingsLayout>
  );
}
