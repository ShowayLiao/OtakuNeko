import { redirect } from "next/navigation";
import { SETTINGS_APPEARANCE_PATH } from "@/features/Settings/nav";

/** 旧设置入口：设置弹窗已移除，统一进入自定义设置页面。 */
export default function LegacySettingsPage() {
  redirect(SETTINGS_APPEARANCE_PATH);
}
