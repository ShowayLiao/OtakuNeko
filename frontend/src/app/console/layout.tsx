import type { ReactNode } from "react";
import { SettingsShell } from "@/features/Settings/SettingsShell";

export default function SettingsLayout({ children }: { children: ReactNode }) {
  return <SettingsShell>{children}</SettingsShell>;
}
