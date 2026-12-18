import { redirect } from "next/navigation";
import { SETTINGS_APPEARANCE_PATH } from "@/features/Settings/nav";

/** 自定义设置默认进入外观页面。 */
export default function SettingsIndexPage() {
  redirect(SETTINGS_APPEARANCE_PATH);
}
