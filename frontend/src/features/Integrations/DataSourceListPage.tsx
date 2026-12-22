"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { Alert, Button, theme } from "antd";
import { Cloud, Database } from "lucide-react";

import {
  ConsoleCard,
  ConsoleEmptyHint,
  ConsolePageHeader,
  ConsoleScrollPage,
} from "@/features/AIConsole/ConsolePage";
import { OnboardingContextBanner } from "@/features/Onboarding/OnboardingContextBanner";
import { providerService, type ProviderView } from "@/services/v2/providers";
import {
  providerErrorMessage,
  providerStatusText,
  providerStatusTone,
  type StatusTone,
} from "./dataSourceData";

function statusColor(
  token: ReturnType<typeof theme.useToken>["token"],
  tone: StatusTone,
): string {
  if (tone === "success") return token.colorSuccess;
  if (tone === "warning") return token.colorWarning;
  if (tone === "error") return token.colorError;
  return token.colorTextSecondary;
}

/**
 * 列表行：名称 + 一行后端 summary + 状态文本 + 配置入口。
 * 状态文本与色调全部由后端视图推导，不按 provider id 硬编码。
 */
function ProviderRow({ provider }: { provider: ProviderView }) {
  const { token } = theme.useToken();
  const router = useRouter();
  const Icon = provider.kind === "local_archive" ? Database : Cloud;
  const tone = providerStatusTone(provider);

  return (
    <ConsoleCard>
      <div className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
        <div className="flex min-w-0 items-start gap-3">
          <span
            className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg"
            style={{ background: "var(--surface-hover)", color: "var(--text-secondary)" }}
            aria-hidden="true"
          >
            <Icon size={16} />
          </span>
          <div className="flex min-w-0 flex-col gap-1">
            <div className="flex flex-wrap items-center gap-2">
              <Link
                href={provider.detail_path}
                data-testid={`data-source-name-${provider.id}`}
                className="text-sm font-semibold"
              >
                {provider.source_name ?? provider.name}
              </Link>
              <span
                data-testid={`data-source-status-${provider.id}`}
                className="text-xs"
                style={{ color: statusColor(token, tone) }}
              >
                {providerStatusText(provider)}
              </span>
            </div>
            <p className="m-0 text-xs" style={{ color: "var(--text-secondary)" }}>
              {provider.summary}
            </p>
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <Button
            size="small"
            data-testid={`data-source-manage-${provider.id}`}
            onClick={() => router.push(provider.detail_path)}
          >
            配置
          </Button>
        </div>
      </div>
    </ConsoleCard>
  );
}

function groupProviders(providers: ProviderView[]) {
  const groups = new Map<string, { name: string; items: ProviderView[] }>();
  for (const provider of providers) {
    const id = provider.provider_id ?? provider.id;
    const group = groups.get(id) ?? {
      name: provider.provider_name ?? provider.provider_id ?? provider.name,
      items: [],
    };
    group.items.push(provider);
    groups.set(id, group);
  }
  return [...groups.entries()].map(([id, group]) => ({ id, ...group }));
}

export function DataSourceListPage() {
  const [providers, setProviders] = useState<ProviderView[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const requestIdRef = useRef(0);
  const unmountedRef = useRef(false);

  const load = useCallback(async () => {
    const requestId = requestIdRef.current + 1;
    requestIdRef.current = requestId;
    setLoading(true);
    setError(null);
    try {
      const { items } = await providerService.list();
      if (requestIdRef.current !== requestId || unmountedRef.current) return;
      setProviders(items);
    } catch (caught) {
      if (requestIdRef.current !== requestId || unmountedRef.current) return;
      setError(providerErrorMessage(caught));
    } finally {
      if (requestIdRef.current === requestId && !unmountedRef.current) {
        setLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    unmountedRef.current = false;
    void load();
    return () => {
      unmountedRef.current = true;
    };
  }, [load]);

  const showEmpty = !loading && !error && providers !== null && providers.length === 0;
  const groups = groupProviders(providers ?? []);

  return (
    <ConsoleScrollPage width="standard">
      <ConsolePageHeader
        title="数据源"
        subtitle="管理作品检索、个人收藏及外部数据连接。"
      />

      <OnboardingContextBanner slot="bangumi-sources" />

      <div className="flex flex-col gap-3">
        {loading ? (
          <ConsoleEmptyHint testId="data-source-list-loading">正在读取数据源…</ConsoleEmptyHint>
        ) : error ? (
          <Alert
            type="error"
            showIcon
            message="无法读取数据源"
            description={error}
            data-testid="data-source-list-error"
            action={
              <Button size="small" data-testid="data-source-list-retry" onClick={() => void load()}>
                重试
              </Button>
            }
          />
        ) : showEmpty ? (
          <ConsoleEmptyHint testId="data-source-list-empty">暂无数据源。</ConsoleEmptyHint>
        ) : (
          groups.map((group) => (
            <section
              key={group.id}
              className="flex flex-col gap-2"
              data-testid={`data-source-group-${group.id}`}
              aria-label={group.name}
            >
              <div className="flex items-baseline justify-between gap-2 px-1">
                <h2 className="m-0 text-sm font-semibold" style={{ color: "var(--text-primary)" }}>
                  {group.name}
                </h2>
                <span className="text-xs" style={{ color: "var(--text-secondary)" }}>
                  {group.items.length} 个渠道
                </span>
              </div>
              {group.items.map((provider) => (
                <ProviderRow key={provider.id} provider={provider} />
              ))}
            </section>
          ))
        )}
      </div>
    </ConsoleScrollPage>
  );
}
