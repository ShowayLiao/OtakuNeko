import { redirect } from "next/navigation";

import { BANGUMI_ACCOUNT_PATH } from "@/features/Integrations/dataSourceData";

/** 兼容跳转：Bangumi 账户授权已并入 Bangumi 账户 API 数据源详情页。 */
export default function LegacyBangumiProviderPage() {
  redirect(BANGUMI_ACCOUNT_PATH);
}
