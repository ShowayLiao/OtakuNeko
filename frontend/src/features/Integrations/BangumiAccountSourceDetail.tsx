"use client";

import { useCallback, useState } from "react";
import { Alert, App, Button, Input, Popover, Segmented, Switch, theme } from "antd";
import { CircleHelp, Copy, UserRound } from "lucide-react";

import {
  ConsoleCard,
  ConsoleEmptyHint,
  ConsolePageHeader,
  ConsoleScrollPage,
  ConsoleSectionHeader,
} from "@/features/AIConsole/ConsolePage";
import {
  AdvancedSettingsDisclosure,
  SettingsKeyValue,
} from "@/features/Settings/components/SettingsPrimitives";
import { OnboardingContextBanner } from "@/features/Onboarding/OnboardingContextBanner";
import { BangumiSetupTutorial } from "@/features/Onboarding/TmdbSetupTutorial";
import { useOnboardingStore } from "@/features/Onboarding/useOnboardingStore";
import { useFeatureStore } from "@/stores/useFeatureStore";
import { ApiError } from "@/services/v2/http";
import {
  providerService,
  type ProviderAuthMethod,
  type ProviderAuthView,
  type ProviderConnectionTest,
  type ProviderView,
} from "@/services/v2/providers";
import { BangumiCollectionSync } from "./BangumiCollectionSync";
import { IntegrationsBackLink } from "./IntegrationsBackLink";
import {
  AUTH_METHOD_LABELS,
  CREDENTIAL_STATUS_LABELS,
  DATA_SOURCES_PATH,
  PROVIDER_AUTH_STATUS_LABELS,
  accountCapabilityStateLabel,
  connectionTestText,
  formatDateTime,
  providerErrorMessage,
} from "./dataSourceData";

/** 账户能力状态的语义色：未实现永远不用成功色。 */
function capabilityTone(
  token: ReturnType<typeof theme.useToken>["token"],
  state: string,
): string {
  if (state === "available") return token.colorSuccess;
  if (state === "pending_authorization") return token.colorWarning;
  if (state === "requires_approval") return token.colorWarning;
  return token.colorTextSecondary;
}

/** 凭据无效与网络失败要区分文案，避免把网络错误误报为 Token 失效。 */
function authenticateErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    switch (error.code) {
      case "invalid_credential":
        return "Token 无效或已过期，请检查后重试。";
      case "provider_unavailable":
        return "Bangumi 暂时不可用，请稍后重试。";
      case "timeout":
        return "连接 Bangumi 超时，请稍后重试。";
      default:
        return providerErrorMessage(error);
    }
  }
  return "网络请求失败，请稍后重试。";
}

/** 回调地址沿用当前浏览器 origin：Bangumi 要求与登记的地址逐字一致。 */
function bangumiRedirectUri(): string {
  if (typeof window === "undefined") return "";
  return `${window.location.origin}/api/v2/auth/bangumi/callback`;
}

/**
 * OAuth 配置说明：回调地址按当前浏览器 origin 推导，
 * 避免用户填错端口或域名导致授权回调校验失败。
 */
function OAuthSetupHelp({ configured = false }: { configured?: boolean }) {
  const { message } = App.useApp();
  const isCloud = useFeatureStore(
    (s) => s.snapshot?.capabilities?.deployment_mode === "server_multi_user",
  );
  const redirectUri = bangumiRedirectUri();

  const copyRedirect = useCallback(async () => {
    if (!redirectUri) return;
    try {
      await navigator.clipboard.writeText(redirectUri);
      message.success("回调地址已复制。");
    } catch {
      message.error("复制失败，请手动选择地址。");
    }
  }, [message, redirectUri]);

  const content = (
    <div
      className="flex w-[320px] flex-col gap-2.5 text-xs leading-5"
      data-testid="data-source-account-oauth-help-content"
    >
      {isCloud && !configured ? (
        <p className="m-0">
          当前云端实例暂未开启 Bangumi OAuth 授权。普通用户无需配置服务器参数，
          直接切换到旁边的「Access Token」标签，前往 Bangumi 生成个人令牌粘贴即可使用。
        </p>
      ) : configured ? (
        <p className="m-0">
          当前实例已配置 OAuth 应用。更换应用或迁移部署域名时，回调地址需与该应用后台登记的一致：
        </p>
      ) : (
        <p className="m-0">
          在{" "}
          <a
            href="https://bgm.tv/dev/app"
            target="_blank"
            rel="noreferrer"
            className="hover:underline"
            style={{ color: "var(--ant-color-primary)" }}
          >
            bgm.tv/dev/app
          </a>{" "}
          创建应用（新站为 next.bgm.tv/dashboard/app），回调地址填：
        </p>
      )}
      {!isCloud || configured ? (
        <>
          <div
            className="flex items-center gap-2 rounded-md px-2 py-1"
            style={{ background: "var(--surface-hover)" }}
          >
            <code
              className="min-w-0 flex-1 break-all text-[11px]"
              data-testid="data-source-account-oauth-redirect"
            >
              {redirectUri || "…/api/v2/auth/bangumi/callback"}
            </code>
            <Button
              size="small"
              type="text"
              aria-label="复制回调地址"
              data-testid="data-source-account-oauth-copy"
              icon={<Copy size={12} />}
              onClick={() => void copyRedirect()}
            />
          </div>
          <p className="m-0">
            再把 App ID / Secret 写入部署环境（本地为仓库根的 <code>.env.local</code>）：
          </p>
          <pre
            className="m-0 overflow-x-auto rounded-md px-2 py-1.5 text-[11px] leading-4"
            style={{ background: "var(--surface-hover)" }}
          >
            {[
              "OTAKUNEKO_BANGUMI_CLIENT_ID=…",
              "OTAKUNEKO_BANGUMI_CLIENT_SECRET=…",
              `OTAKUNEKO_BANGUMI_REDIRECT_URI=${redirectUri || "…"}`,
            ].join("\n")}
          </pre>
          <p className="m-0" style={{ color: "var(--text-secondary)" }}>
            三项需同时配置，改完重启后端（关闭 OtakuNeko Backend 窗口后重新运行
            start_all.bat），刷新本页即可点击连接。回调地址须与浏览器地址栏完全一致（含端口）。
            只想临时使用可切到「Access Token」，无需注册应用。
          </p>
        </>
      ) : null}
    </div>
  );

  return (
    <Popover
      title={configured ? "Bangumi OAuth 已配置" : "配置 Bangumi OAuth"}
      content={content}
      trigger={["hover", "focus", "click"]}
      placement="bottomLeft"
    >
      <button
        type="button"
        aria-label="查看 OAuth 配置说明"
        data-testid="data-source-account-oauth-help"
        className="inline-flex h-5 w-5 items-center justify-center rounded-full align-middle"
        style={{ color: "var(--text-secondary)" }}
      >
        <CircleHelp size={14} />
      </button>
    </Popover>
  );
}

function initialMethod(auth: ProviderAuthView): ProviderAuthMethod {
  if (auth.method) return auth.method;
  return auth.oauth_available ? "oauth" : "access_token";
}

/**
 * Bangumi 账户 API 详情页：未连接时提供 OAuth / Access Token 认证，
 * 已连接时展示真实身份、凭据状态与后端声明的账户能力，
 * 并把快照 / 合并收进折叠的「个人收藏同步」。
 */
export function BangumiAccountSourceDetail({
  provider,
  onProviderChange,
  onReload,
}: {
  provider: ProviderView;
  onProviderChange: (provider: ProviderView) => void;
  onReload: () => void;
}) {
  const { message, modal } = App.useApp();
  const { token } = theme.useToken();
  const activeSubflow = useOnboardingStore((s) => s.activeSubflow);
  const auth = provider.auth;
  const status = auth?.status ?? "disconnected";
  const connected = status === "connected";
  const needsReauth = status === "expired" || status === "invalid";

  const [method, setMethod] = useState<ProviderAuthMethod>(
    auth ? initialMethod(auth) : "oauth",
  );
  const [authFlowOpen, setAuthFlowOpen] = useState(status === "disconnected");
  const [accessToken, setAccessToken] = useState("");
  const [authorizing, setAuthorizing] = useState(false);
  const [authenticating, setAuthenticating] = useState(false);
  const [disconnecting, setDisconnecting] = useState(false);
  const [checking, setChecking] = useState(false);
  const [sourceBusy, setSourceBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [tokenError, setTokenError] = useState<string | null>(null);
  const [test, setTest] = useState<ProviderConnectionTest | null>(
    provider.last_test ?? null,
  );

  const oauthAvailable = auth?.oauth_available ?? false;
  const oauthHint = auth?.oauth_hint ?? "尚未配置 OAuth 应用";

  const startAuthorization = useCallback(async () => {
    setAuthorizing(true);
    setActionError(null);
    try {
      const result = await providerService.startAuthorization(provider.id);
      window.location.assign(result.authorize_url);
    } catch (caught) {
      setActionError(
        caught instanceof ApiError && caught.code === "action_unavailable"
          ? oauthHint
          : providerErrorMessage(caught),
      );
    } finally {
      setAuthorizing(false);
    }
  }, [oauthHint, provider.id]);

  const authenticate = useCallback(async () => {
    const credential = accessToken.trim();
    if (!credential) return;
    setAuthenticating(true);
    setTokenError(null);
    try {
      const updated = await providerService.authenticate(
        provider.id,
        credential,
        provider.revision,
      );
      setAccessToken("");
      onProviderChange(updated);
      setAuthFlowOpen(false);
      message.success("Bangumi 账户已连接。");
    } catch (caught) {
      setTokenError(authenticateErrorMessage(caught));
    } finally {
      setAuthenticating(false);
    }
  }, [accessToken, message, onProviderChange, provider.id, provider.revision]);

  const disconnect = useCallback(async () => {
    setDisconnecting(true);
    setActionError(null);
    try {
      const updated = await providerService.disconnect(provider.id);
      onProviderChange(updated);
      setAuthFlowOpen(true);
      message.success("已解除 Bangumi 账户连接。");
    } catch (caught) {
      setActionError(providerErrorMessage(caught));
      onReload();
    } finally {
      setDisconnecting(false);
    }
  }, [message, onProviderChange, onReload, provider.id]);

  const confirmDisconnect = useCallback(() => {
    modal.confirm({
      title: "解除 Bangumi 账户连接？",
      content: "解除后不能继续同步个人收藏；本地收藏、Archive 与本机登录状态都不会改变。",
      okText: "解除连接",
      okButtonProps: { danger: true },
      cancelText: "取消",
      onOk: () => disconnect(),
    });
  }, [disconnect, modal]);

  const runConnectionCheck = useCallback(async () => {
    setChecking(true);
    setActionError(null);
    try {
      const result = await providerService.testConnection(provider.id);
      setTest(result);
      if (result.state === "success") message.success("连接正常。");
      else message.error(connectionTestText(result));
      onReload();
    } catch (caught) {
      setActionError(providerErrorMessage(caught));
    } finally {
      setChecking(false);
    }
  }, [message, onReload, provider.id]);

  const setSourceEnabled = useCallback(async (enabled: boolean) => {
    setSourceBusy(true);
    setActionError(null);
    try {
      const updated = await providerService.setEnabled(
        provider.id,
        enabled,
        provider.revision,
      );
      onProviderChange(updated);
      message.success(enabled ? "账户数据源已启用。" : "账户数据源已停用。绑定和快照已保留。");
    } catch (caught) {
      setActionError(providerErrorMessage(caught));
      onReload();
    } finally {
      setSourceBusy(false);
    }
  }, [message, onProviderChange, onReload, provider.id, provider.revision]);

  const currentTest = test ?? provider.last_test ?? null;
  const capabilities = auth?.capabilities ?? [];

  const authMethodPicker = (
    <div className="flex flex-col gap-3">
      <Segmented
        data-testid="data-source-account-method"
        value={method}
        options={[
          { label: "OAuth 授权", value: "oauth" },
          { label: "Access Token", value: "access_token" },
        ]}
        onChange={(value) => setMethod(value as ProviderAuthMethod)}
      />
      {method === "oauth" ? (
        <div className="flex flex-col gap-2">
          <p className="m-0 text-[13px]" style={{ color: "var(--text-secondary)" }}>
            前往 Bangumi 完成账户授权，无需在 OtakuNeko 中输入账户密码。
            {oauthAvailable ? (
              <>
                {" "}
                <OAuthSetupHelp configured />
              </>
            ) : null}
          </p>
          <div className="flex flex-wrap items-center gap-3">
            <Button
              type="primary"
              disabled={!oauthAvailable || authorizing}
              loading={authorizing}
              data-testid="data-source-account-oauth-start"
              onClick={() => void startAuthorization()}
            >
              连接 Bangumi 账户
            </Button>
            {!oauthAvailable ? (
              <span className="flex items-center gap-1.5">
                <span
                  className="text-xs"
                  data-testid="data-source-account-oauth-hint"
                  style={{ color: token.colorWarning }}
                >
                  {oauthHint}
                </span>
                <OAuthSetupHelp />
              </span>
            ) : null}
          </div>
        </div>
      ) : (
        <div className="flex flex-col gap-2">
          <Input.Password
            aria-label="Bangumi Access Token"
            autoComplete="off"
            placeholder="输入 Bangumi Access Token"
            value={accessToken}
            data-testid="data-source-account-token-input"
            onChange={(event) => {
              setAccessToken(event.target.value);
              setTokenError(null);
            }}
          />
          <div className="flex flex-wrap items-center gap-3">
            <Button
              type="primary"
              disabled={!accessToken.trim() || authenticating}
              loading={authenticating}
              data-testid="data-source-account-token-submit"
              onClick={() => void authenticate()}
            >
              验证并连接
            </Button>
            <a
              href="https://next.bgm.tv/demo/access-token"
              target="_blank"
              rel="noreferrer"
              className="text-xs hover:underline"
              style={{ color: "var(--ant-color-primary)" }}
            >
              前往 Bangumi 获取 Access Token
            </a>
          </div>
          {tokenError ? (
            <Alert
              type="error"
              showIcon
              message={tokenError}
              data-testid="data-source-account-token-error"
            />
          ) : null}
        </div>
      )}
    </div>
  );

  return (
    <ConsoleScrollPage width="standard">
      <IntegrationsBackLink
        href={DATA_SOURCES_PATH}
        label="数据源"
        testId="data-source-back-link"
      />
      <OnboardingContextBanner slot="bangumi-account" />
      <ConsolePageHeader
        title={provider.name}
        subtitle="连接账户，管理个人收藏及观看进度。"
      />

      <div className="flex flex-col gap-6">
        <section className="flex flex-col gap-3">
          <ConsoleSectionHeader title="账户数据源" />
          <div className="flex flex-wrap items-center gap-3">
            <Switch
              checked={provider.enabled}
              loading={sourceBusy}
              disabled={sourceBusy}
              data-testid="data-source-account-enabled"
              onChange={(enabled) => void setSourceEnabled(enabled)}
            />
            <span className="text-sm" style={{ color: "var(--text-primary)" }}>
              {provider.enabled ? "已启用远程账户读取" : "已停用远程账户读取"}
            </span>
            <span className="text-xs" style={{ color: "var(--text-secondary)" }}>
              停用会阻止新的拉取和后续分页，但保留账户绑定与已保存快照。
            </span>
          </div>
        </section>

        <section className="flex flex-col gap-3">
          <ConsoleSectionHeader title="账户连接" />
          <ConsoleCard>
            <div className="flex flex-col gap-4">
              {connected && auth ? (
                <>
                  <div className="flex flex-wrap items-center gap-3">
                    {auth.identity?.avatar_url ? (
                      // 头像来自后端持久化的账户身份，允许空值并回退到占位图标。
                      // eslint-disable-next-line @next/next/no-img-element
                      <img
                        src={auth.identity.avatar_url}
                        alt=""
                        className="h-10 w-10 rounded-full object-cover"
                      />
                    ) : (
                      <span
                        aria-hidden="true"
                        className="flex h-10 w-10 items-center justify-center rounded-full"
                        style={{
                          background: "var(--surface-hover)",
                          color: "var(--text-secondary)",
                        }}
                      >
                        <UserRound size={18} />
                      </span>
                    )}
                    <div className="flex min-w-0 flex-col" data-testid="data-source-account-identity">
                      <span className="text-sm font-semibold">
                        {auth.identity?.display_name ?? "Bangumi 账户"}
                      </span>
                      <span className="text-xs" style={{ color: "var(--text-secondary)" }}>
                        {auth.identity ? `@${auth.identity.username}` : "已连接"}
                        {auth.identity ? " · 已连接" : ""}
                      </span>
                    </div>
                  </div>

                  <SettingsKeyValue
                    items={[
                      {
                        label: "认证方式",
                        value: auth.method ? AUTH_METHOD_LABELS[auth.method] : "—",
                      },
                      {
                        label: "凭据状态",
                        value:
                          CREDENTIAL_STATUS_LABELS[auth.credential_status] ??
                          auth.credential_status,
                      },
                      {
                        label: "授权有效期",
                        value: auth.credential_expires_at
                          ? formatDateTime(auth.credential_expires_at)
                          : "根据实际凭据显示",
                      },
                      {
                        label: "最近检查时间",
                        value: auth.last_checked_at
                          ? formatDateTime(auth.last_checked_at)
                          : "尚未进行连接测试",
                      },
                    ]}
                  />

                  <div className="flex flex-wrap items-center gap-2">
                    <Button
                      size="small"
                      loading={checking}
                      data-testid="data-source-account-check"
                      onClick={() => void runConnectionCheck()}
                    >
                      检查连接
                    </Button>
                    <Button
                      size="small"
                      data-testid="data-source-account-reauth"
                      onClick={() => setAuthFlowOpen((open) => !open)}
                    >
                      重新授权
                    </Button>
                    <Button
                      size="small"
                      danger
                      className="ml-auto"
                      loading={disconnecting}
                      data-testid="data-source-account-disconnect"
                      onClick={confirmDisconnect}
                    >
                      解除连接
                    </Button>
                  </div>
                  {currentTest && currentTest.state !== "untested" ? (
                    <p
                      className="m-0 text-xs"
                      data-testid="data-source-account-check-status"
                      style={{
                        color:
                          currentTest.state === "failed"
                            ? "var(--ant-color-error)"
                            : "var(--text-secondary)",
                      }}
                    >
                      {connectionTestText(currentTest)}
                      {currentTest.checked_at
                        ? `（${formatDateTime(currentTest.checked_at)}）`
                        : ""}
                    </p>
                  ) : null}
                  {authFlowOpen ? authMethodPicker : null}
                </>
              ) : (
                <>
                  {needsReauth ? (
                    <span
                      className="inline-flex w-fit items-center rounded-md px-1.5 py-0.5 text-xs leading-5"
                      data-testid="data-source-account-status"
                      style={{
                        background: "var(--surface-hover)",
                        color:
                          status === "expired" ? token.colorWarning : token.colorError,
                      }}
                    >
                      {PROVIDER_AUTH_STATUS_LABELS[status]}
                    </span>
                  ) : null}
                  <div className="flex flex-col gap-1">
                    <strong className="text-sm" data-testid="data-source-account-disconnected">
                      {needsReauth ? PROVIDER_AUTH_STATUS_LABELS[status] : "未连接账户"}
                    </strong>
                    <p
                      className="m-0 text-[13px]"
                      style={{ color: "var(--text-secondary)" }}
                    >
                      授权后可访问个人收藏及相关账户功能。
                    </p>
                  </div>
                  {authFlowOpen ? (
                    authMethodPicker
                  ) : (
                    <div>
                      <Button
                        type="primary"
                        data-testid="data-source-account-reauth-start"
                        onClick={() => setAuthFlowOpen(true)}
                      >
                        重新授权
                      </Button>
                    </div>
                  )}
                </>
              )}

              {actionError ? (
                <Alert
                  type="error"
                  showIcon
                  message={actionError}
                  data-testid="data-source-account-error"
                />
              ) : null}
            </div>
          </ConsoleCard>
          <BangumiSetupTutorial
            defaultExpanded={!connected && activeSubflow === "bangumi"}
            connected={connected}
            oauthAvailable={oauthAvailable}
          />
          {!connected ? (
            <p className="m-0 text-xs" style={{ color: "var(--text-secondary)" }}>
              连接 Bangumi 账户不会改变 OtakuNeko 的本机登录状态。
            </p>
          ) : null}
        </section>

        <section className="flex flex-col gap-3">
          <ConsoleSectionHeader
            title="账户能力"
            meta="由后端账户连接器提供，不是 Agent 工具"
          />
          {capabilities.length ? (
            <div className="flex flex-col">
              {capabilities.map((capability) => (
                <div
                  key={capability.id}
                  className="flex flex-wrap items-center justify-between gap-2 border-b py-2.5 last:border-b-0"
                  style={{ borderColor: "var(--border-subtle)" }}
                >
                  <div className="flex min-w-0 flex-col">
                    <span className="text-sm" style={{ color: "var(--text-primary)" }}>
                      {capability.label}
                    </span>
                    {capability.note ? (
                      <span
                        className="text-xs"
                        style={{ color: "var(--text-secondary)" }}
                      >
                        {capability.note}
                      </span>
                    ) : null}
                  </div>
                  <span
                    className="inline-flex items-center rounded-md px-1.5 py-0.5 text-xs leading-5"
                    data-testid={`data-source-account-capability-${capability.id}`}
                    style={{
                      background: "var(--surface-hover)",
                      color: capabilityTone(token, capability.state),
                    }}
                  >
                    {accountCapabilityStateLabel(capability.state)}
                  </span>
                </div>
              ))}
            </div>
          ) : (
            <ConsoleEmptyHint testId="data-source-account-capabilities-empty">
              后端未返回账户能力。
            </ConsoleEmptyHint>
          )}
          {connected ? (
            <p
              className="m-0 text-xs"
              data-testid="data-source-account-capabilities-hint"
              style={{ color: "var(--text-secondary)" }}
            >
              「可用」只表示后端已实现该读取且当前凭据有效。Agent 读取的是本地库：
              远程收藏与进度需要先在下方「个人收藏同步」合并到本地后才可见。
            </p>
          ) : null}
        </section>

        {connected && auth?.binding_id ? (
          <section className="flex flex-col gap-3">
            <AdvancedSettingsDisclosure
              title="个人收藏同步"
              defaultOpen={activeSubflow === "bangumi"}
            >
              <BangumiCollectionSync
                bindingId={auth.binding_id}
                sourceEnabled={provider.enabled}
              />
            </AdvancedSettingsDisclosure>
          </section>
        ) : null}
      </div>
    </ConsoleScrollPage>
  );
}
