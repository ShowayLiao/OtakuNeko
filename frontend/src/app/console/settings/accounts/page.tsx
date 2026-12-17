import { redirect } from "next/navigation";

import { BANGUMI_ACCOUNT_PATH } from "@/features/Integrations/dataSourceData";

/**
 * 兼容跳转：账户授权与收藏同步已并入 Bangumi 账户 API 数据源详情页，
 * 不再提供独立的「账户与同步」页面。
 */
export default function LegacyAccountSyncSettingsPage() {
  redirect(BANGUMI_ACCOUNT_PATH);
}
