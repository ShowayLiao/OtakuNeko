"use client";

import { useMemo, useState } from "react";
import { Button, Input, Tag } from "antd";
import { ChevronRight, Search } from "lucide-react";
import { useRouter } from "next/navigation";
import {
  ConsoleEmptyHint,
  ConsolePageHeader,
  ConsoleScrollPage,
  ConsoleSectionHeader,
} from "@/features/AIConsole/ConsolePage";
import { useApiStore } from "@/store/useApiStore";
import { OnboardingContextBanner } from "@/features/Onboarding/OnboardingContextBanner";
import { isProviderAdded, PROVIDER_LIST, type ProviderMeta } from "./providers";
import { TrialModelCard } from "./TrialModelCard";

/** 搜索框前缀图标与辅助文字同色。 */
const searchIconColor = "var(--text-secondary)";

function ProviderSummaryRow({
  meta,
  enabled,
  onManage,
}: {
  meta: ProviderMeta;
  enabled: boolean;
  onManage: () => void;
}) {
  const Icon = meta.icon;

  return (
    <div
      data-testid={`provider-row-${meta.key}`}
      className="flex flex-wrap items-center gap-x-3 gap-y-2.5 rounded-[10px] border bg-[var(--surface-main)] px-4 py-3.5 transition-colors hover:bg-[var(--surface-hover)]"
      style={{ borderColor: "var(--border-subtle)" }}
    >
      <Icon size={36} />
      <div className="min-w-0 flex-1">
        <div
          className="truncate text-sm font-medium"
          style={{ color: "var(--text-primary)" }}
        >
          {meta.name}
        </div>
        <div
          className="truncate text-xs"
          style={{ color: "var(--text-secondary)", marginTop: 2 }}
        >
          {meta.description}
        </div>
      </div>
      <Tag color={enabled ? "green" : "default"} className="m-0">
        {enabled ? "已启用" : "未启用"}
      </Tag>
      <Button size="small" onClick={onManage}>
        管理配置
      </Button>
    </div>
  );
}

function ProviderCatalogCard({
  meta,
  onOpen,
}: {
  meta: ProviderMeta;
  onOpen: () => void;
}) {
  const Icon = meta.icon;

  return (
    <button
      type="button"
      data-testid={`provider-catalog-${meta.key}`}
      className="flex min-h-16 w-full cursor-pointer items-center gap-2.5 rounded-[10px] border bg-[var(--surface-main)] px-3 py-3 text-left transition-colors hover:bg-[var(--surface-hover)] active:bg-[var(--surface-selected)] focus-visible:outline-2 focus-visible:outline-offset-2 sm:gap-3 sm:px-3.5"
      style={{
        borderColor: "var(--border-subtle)",
        color: "var(--text-primary)",
      }}
      onClick={onOpen}
    >
      <Icon size={28} />
      <span className="min-w-0 flex-1 truncate text-[13px] font-medium">
        {meta.name}
      </span>
      <ChevronRight
        size={16}
        aria-hidden="true"
        style={{ color: "var(--text-secondary)" }}
      />
    </button>
  );
}

/** 模型管理首页：已添加服务商摘要 + 可搜索的服务商目录。 */
export function ModelManagementPage() {
  const router = useRouter();
  const config = useApiStore((state) => state.config);
  const [query, setQuery] = useState("");

  const addedProviders = useMemo(
    () =>
      PROVIDER_LIST.filter((meta) =>
        isProviderAdded(meta.key, config[meta.key]),
      ),
    [config],
  );

  const catalogProviders = useMemo(() => {
    const term = query.trim().toLowerCase();
    return PROVIDER_LIST.filter(
      (meta) => !isProviderAdded(meta.key, config[meta.key]),
    ).filter(
      (meta) =>
        !term ||
        meta.name.toLowerCase().includes(term) ||
        meta.key.includes(term),
    );
  }, [config, query]);

  const openProvider = (key: ProviderMeta["key"]) => {
    router.push(`/console/models/${key}`);
  };

  return (
    <ConsoleScrollPage>
      <ConsolePageHeader
        title="模型管理"
        subtitle="配置和管理你使用的 AI 模型服务商。"
      />

      <OnboardingContextBanner slot="models" />
      <TrialModelCard />

      <section className="mb-8">
        <ConsoleSectionHeader
          title="已添加的服务商"
          meta={`${addedProviders.length} 个`}
        />
        {addedProviders.length === 0 ? (
          <ConsoleEmptyHint>
            尚未添加模型服务商，请从下方选择。
          </ConsoleEmptyHint>
        ) : (
          <div className="flex flex-col gap-3">
            {addedProviders.map((meta) => (
              <ProviderSummaryRow
                key={meta.key}
                enabled={config[meta.key].enabled}
                meta={meta}
                onManage={() => openProvider(meta.key)}
              />
            ))}
          </div>
        )}
      </section>

      <section>
        <ConsoleSectionHeader
          title="添加服务商"
          extra={
            <Input
              allowClear
              aria-label="搜索服务商"
              className="w-full sm:w-[220px]"
              placeholder="搜索服务商…"
              prefix={
                <Search
                  size={14}
                  aria-hidden="true"
                  style={{ color: searchIconColor }}
                />
              }
              value={query}
              onChange={(event) => setQuery(event.target.value)}
            />
          }
        />
        {catalogProviders.length === 0 ? (
          <ConsoleEmptyHint>没有匹配的服务商。</ConsoleEmptyHint>
        ) : (
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {catalogProviders.map((meta) => (
              <ProviderCatalogCard
                key={meta.key}
                meta={meta}
                onOpen={() => openProvider(meta.key)}
              />
            ))}
          </div>
        )}
      </section>
    </ConsoleScrollPage>
  );
}
