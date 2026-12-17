import { redirect } from "next/navigation";

import { DATA_SOURCES_PATH } from "@/features/Integrations/dataSourceData";

/** 兼容跳转：数据源列表已迁入「自定义设置 → 数据与服务」。 */
export default function LegacyDataSourcesPage() {
  redirect(DATA_SOURCES_PATH);
}
