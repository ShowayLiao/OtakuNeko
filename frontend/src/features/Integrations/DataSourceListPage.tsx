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
import { SettingsPageTitle } from "@/features/Settings/components/SettingsPrimitives";
import { OnboardingContextBanner } from "@/features/Onboarding/OnboardingContextBanner";
import { bangumiAccountService } from "@/services/v2/bangumiAccount";
import { request } from "@/services/v2/http";
import { providerService, type ProviderView } from "@/services/v2/providers";
import { useAuthStore } from "@/stores/useAuthStore";
import { useFeatureStore } from "@/stores/useFeatureStore";
import {
  BANGUMI_ACCOUNT_PATH,
  TMDB_CREDENTIAL_PATH,
  TMDB_PERSONAL_PATH,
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

interface PersonalSourceCardState {
  phase: "loading" | "ready" | "error";
  configured: boolean;
  meta: string | null;
}

function PersonalSourceRow({
  id,
  name,
  summary,
  href,
  state,
}: {
  id: string;
  name: string;
  summary: string;
  href: string;
  state: PersonalSourceCardState;
}) {
  const { token } = theme.useToken();
  const router = useRouter();
  const tone: StatusTone =
    state.phase === "ready" && state.configured ? "success" : "default";
  const statusLabel =
    state.phase === "loading"
      ? "读取中…"
      : state.phase === "error"
        ? "状态未知"
        : state.configured
          ? "已配置"
          : "未配置";

  return (
    <ConsoleCard>
      <div
        className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between"
        data-testid={`data-source-card-${id}`}
      >
        <div className="flex min-w-0 items-start gap-3">
          <span
            className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg"
            style={{ background: "var(--surface-hover)", color: "var(--text-secondary)" }}
            aria-hidden="true"
          >
            <Cloud size={16} />
          </span>
          <div className="flex min-w-0 flex-col gap-1">
            <div className="flex flex-wrap items-center gap-2">
              <Link
                href={href}
                data-testid={`data-source-name-${id}`}
                className="text-sm font-semibold"
              >
                {name}
              </Link>
              <span
                data-testid={`data-source-status-${id}`}
                className="text-xs"
                style={{ color: statusColor(token, tone) }}
              >
                {statusLabel}
              </span>
              {state.phase === "ready" && state.meta ? (
                <span className="text-xs" style={{ color: token.colorTextTertiary }}>
                  {state.meta}
                </span>
              ) : null}
            </div>
            <p className="m-0 text-xs" style={{ color: "var(--text-secondary)" }}>
              {summary}
            </p>
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <Button
            size="small"
            data-testid={`data-source-manage-${id}`}
            onClick={() => router.push(href)}
          >
            配置
          </Button>
        </div>
      </div>
    </ConsoleCard>
  );
}

function CloudPersonalDataSourceList({
  personalBangumi,
  personalTmdb,
  authReady,
}: {
  personalBangumi: boolean;
  personalTmdb: boolean;
  authReady: boolean;
}) {
  const [bangumiState, setBangumiState] = useState<PersonalSourceCardState>({
    phase: "loading",
    configured: false,
    meta: null,
  });
  const [tmdbState, setTmdbState] = useState<PersonalSourceCardState>({
    phase: "loading",
    configured: false,
    meta: null,
  });

  useEffect(() => {
    if (!personalBangumi || !authReady) return;
    const controller = new AbortController();
    bangumiAccountService
      .get(controller.signal)
      .then((account) => {
        if (controller.signal.aborted) return;
        const connected = account.auth.status === "connected";
        const username = account.auth.identity?.username;
        setBangumiState({
          phase: "ready",
          configured: connected,
          meta: connected && username ? `@${username}` : null,
        });
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          setBangumiState({ phase: "error", configured: false, meta: null });
        }
      });
    return () => controller.abort();
  }, [authReady, personalBangumi]);

  useEffect(() => {
    if (!personalTmdb || !authReady) return;
    const controller = new AbortController();
    request<{ configured: boolean }>(TMDB_CREDENTIAL_PATH, {
      signal: controller.signal,
    })
      .then((result) => {
        if (controller.signal.aborted) return;
        setTmdbState({
          phase: "ready",
          configured: Boolean(result.configured),
          meta: null,
        });
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          setTmdbState({ phase: "error", configured: false, meta: null });
        }
      });
    return () => controller.abort();
  }, [authReady, personalTmdb]);

  const itemCount = (personalBangumi ? 1 : 0) + (personalTmdb ? 1 : 0);

  return (
    <ConsoleScrollPage width="standard">
      <ConsolePageHeader
        title={<SettingsPageTitle lead="数据" accent="源" as="span" />}
        subtitle="管理个人账户绑定与检索凭据；所有凭据按账号加密隔离。"
      />

      <OnboardingContextBanner slot="bangumi-sources" />

      <div className="flex flex-col gap-3">
        {itemCount === 0 ? (
          <ConsoleEmptyHint testId="data-source-list-empty">
            当前部署未开放个人数据源配置。
          </ConsoleEmptyHint>
        ) : (
          <section
            className="flex flex-col gap-2"
            data-testid="data-source-group-personal"
            aria-label="个人数据源"
          >
            <div className="flex items-baseline justify-between gap-2 px-1">
              <h2 className="m-0 text-sm font-semibold" style={{ color: "var(--text-primary)" }}>
                个人数据源
              </h2>
              <span className="text-xs" style={{ color: "var(--text-secondary)" }}>
                {itemCount} 项
              </span>
            </div>
            {personalBangumi ? (
              <PersonalSourceRow
                id="bangumi.account"
                name="Bangumi 个人账户"
                summary="个人收藏同步、观看进度与 OAuth / Access Token 授权管理。"
                href={BANGUMI_ACCOUNT_PATH}
                state={bangumiState}
              />
            ) : null}
            {personalTmdb ? (
              <PersonalSourceRow
                id="tmdb.personal"
                name="TMDB 个人检索凭据"
                summary="仅当前账号使用的 TMDB API Read Access Token，用于电影与剧集检索。"
                href={TMDB_PERSONAL_PATH}
                state={tmdbState}
              />
            ) : null}
          </section>
        )}
        <p
          className="m-0 px-1 text-xs leading-5"
          style={{ color: "var(--text-secondary)" }}
          data-testid="data-source-cloud-admin-note"
        >
          公共与部署级数据源由部署管理员统一管理，普通账号无需也无权修改。
        </p>
      </div>
    </ConsoleScrollPage>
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

function LocalDataSourceList() {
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
        title={<SettingsPageTitle lead="数据" accent="源" as="span" />}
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

export function DataSourceListPage() {
  const snapshot = useFeatureStore((state) => state.snapshot);
  const authStatus = useAuthStore((state) => state.status);
  const authIdentityMode = useAuthStore((state) => state.identityMode);
  const identityEpoch = useAuthStore((state) => state.identityEpoch);

  const snapshotFresh = snapshot !== null && !snapshot.stale;
  const capabilities = snapshotFresh ? snapshot.capabilities : null;
  const deploymentMode = capabilities?.deployment_mode ?? null;
  const effectiveDeploymentMode = deploymentMode ?? authIdentityMode;
  const dataSourcesAccess = snapshotFresh
    ? (snapshot.byId.get("data_sources")?.access ?? null)
    : null;

  if (deploymentMode === "server_multi_user") {
    return (
      <CloudPersonalDataSourceList
        key={`${identityEpoch}:${authStatus}`}
        personalBangumi={capabilities?.personal_bangumi === true}
        personalTmdb={capabilities?.personal_tmdb === true}
        authReady={authStatus === "authenticated"}
      />
    );
  }

  if (
    effectiveDeploymentMode !== "server_multi_user" &&
    dataSourcesAccess === "available"
  ) {
    return <LocalDataSourceList />;
  }

  return (
    <ConsoleScrollPage width="standard">
      <ConsolePageHeader
        title={<SettingsPageTitle lead="数据" accent="源" as="span" />}
        subtitle="管理作品检索、个人收藏及外部数据连接。"
      />
      <ConsoleEmptyHint testId="data-source-list-loading">
        正在确认数据源访问权限…
      </ConsoleEmptyHint>
    </ConsoleScrollPage>
  );
}
