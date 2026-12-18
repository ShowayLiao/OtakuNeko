import { redirect } from "next/navigation";
import { SETTINGS_MEMORY_PATH } from "@/features/Settings/nav";

/** 旧个性化设置入口：已迁入自定义设置 / 记忆与个性化。 */
export default function PersonalSettingsRoutePage() {
  redirect(SETTINGS_MEMORY_PATH);
}
