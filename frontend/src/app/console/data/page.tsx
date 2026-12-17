import { redirect } from "next/navigation";

import { BANGUMI_ACCOUNT_PATH } from "@/features/Integrations/dataSourceData";

/** 兼容跳转：收藏同步已并入 Bangumi 账户 API 数据源详情页。 */
export default function LegacyDataSettingsPage() {
  redirect(BANGUMI_ACCOUNT_PATH);
}
