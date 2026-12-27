"use client";

import { SettingsLayout } from "@/features/Settings/components/SettingsPrimitives";
import { AccountProfileSettings } from "@/features/Settings/AccountProfileSettings";

export default function AccountSettingsPage() {
  return (
    <SettingsLayout>
      <AccountProfileSettings />
    </SettingsLayout>
  );
}
