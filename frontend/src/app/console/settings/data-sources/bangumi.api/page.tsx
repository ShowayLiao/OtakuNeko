import { redirect } from "next/navigation";

import { BANGUMI_PUBLIC_PATH } from "@/features/Integrations/dataSourceData";

/** 兼容旧深链：`bangumi.api` 已拆分为 `bangumi.public`，不保留双份 UI。 */
export default function LegacyBangumiApiSourcePage() {
  redirect(BANGUMI_PUBLIC_PATH);
}
