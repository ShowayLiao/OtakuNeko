import { redirect } from "next/navigation";

import { DATA_SOURCES_PATH } from "@/features/Integrations/dataSourceData";

/** 兼容跳转：数据源详情已迁入「自定义设置 → 数据与服务」。 */
export default async function LegacyDataSourceDetailPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  redirect(`${DATA_SOURCES_PATH}/${encodeURIComponent(id)}`);
}
