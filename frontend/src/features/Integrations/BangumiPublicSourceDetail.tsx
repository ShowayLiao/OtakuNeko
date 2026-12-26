"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { Alert, App, Button, Switch, Tag } from "antd";

import {
  ConsolePageHeader,
  ConsoleScrollPage,
  ConsoleSectionHeader,
} from "@/features/AIConsole/ConsolePage";
import { AdvancedSettingsDisclosure } from "@/features/Settings/components/SettingsPrimitives";
import { ApiError } from "@/services/v2/http";
import {
  providerService,
  type ProviderConnectionTest,
  type ProviderView,
} from "@/services/v2/providers";
import { IntegrationsBackLink } from "./IntegrationsBackLink";
import {
  ProviderConfigurationForm,
  draftPayload,
  initialDraft,
  isDraftDirty,
} from "./ProviderConfigurationForm";
import {
  DEFAULT_DATA_SOURCE_BACK_TARGET,
  type DataSourceReturnTarget,
} from "./dataSourceReturnNav";
import {
  connectionTestText,
  formatDateTime,
  providerErrorMessage,
} from "./dataSourceData";

/**
 * 在线公开源详情页（Bangumi 公开 API / TMDB）：启用开关、手动连接测试与折叠的
 * 高级配置。页面不出现任何账户 / OAuth / 收藏绑定内容。
 *
 * TMDB 额外展示部署许可说明、凭据（API Read Access Token）是否已配置与语言；
 * Token 输入框直接可见（secret 字段，留空表示保持现有值），保存后由后端加密存储且不回显。
 * TMDB 搜索/预览仍为只读，仅「导入并收藏」会写入本地媒体库。
 */
export function BangumiPublicSourceDetail({
  provider,
  onProviderChange,
  onReload,
  backTarget,
}: {
  provider: ProviderView;
  onProviderChange: (provider: ProviderView) => void;
  onReload: () => void;
  backTarget?: DataSourceReturnTarget;
}) {
  const { message } = App.useApp();
  const isTmdb = provider.provider_id === "tmdb";
  const schema = useMemo(
    () => provider.configuration_schema ?? [],
    [provider.configuration_schema],
  );
  const [draft, setDraft] = useState(() => initialDraft(schema, provider.configuration));
  const [enabledBusy, setEnabledBusy] = useState(false);
  const [toggleError, setToggleError] = useState<string | null>(null);
  const [test, setTest] = useState<ProviderConnectionTest | null>(
    provider.last_test ?? null,
  );
  const [testing, setTesting] = useState(false);
  const [testError, setTestError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [configError, setConfigError] = useState<string | null>(null);

  useEffect(() => {
    setDraft(initialDraft(schema, provider.configuration));
    setConfigError(null);
  }, [provider.id, provider.revision, provider.configuration, schema]);

  const toggleEnabled = useCallback(
    async (enabled: boolean) => {
      setEnabledBusy(true);
      setToggleError(null);
      try {
        const updated = await providerService.setEnabled(
          provider.id,
          enabled,
          provider.revision,
        );
        onProviderChange(updated);
        message.success(enabled ? "数据源已启用。" : "数据源已停用。");
      } catch (caught) {
        setToggleError(providerErrorMessage(caught));
        onReload();
      } finally {
        setEnabledBusy(false);
      }
    },
    [message, onProviderChange, onReload, provider.id, provider.revision],
  );

  const runTest = useCallback(async () => {
    setTesting(true);
    setTestError(null);
    try {
      const result = await providerService.testConnection(provider.id);
      setTest(result);
      if (result.state === "success") message.success("连接正常。");
      else message.error(connectionTestText(result));
    } catch (caught) {
      setTestError(providerErrorMessage(caught));
    } finally {
      setTesting(false);
    }
  }, [message, provider.id]);

  const saveConfiguration = useCallback(async () => {
    setSaving(true);
    setConfigError(null);
    try {
      const updated = await providerService.applyConfiguration(provider.id, {
        configuration: draftPayload(schema, draft),
        expected_revision: provider.revision,
      });
      onProviderChange(updated);
      message.success("配置已保存。");
    } catch (caught) {
      if (caught instanceof ApiError && caught.code === "conflict") {
        setConfigError("配置已被其他操作更新，请刷新后重新编辑。");
        onReload();
      } else {
        setConfigError(providerErrorMessage(caught));
      }
    } finally {
      setSaving(false);
    }
  }, [draft, message, onProviderChange, onReload, provider.id, provider.revision, schema]);

  const currentTest = test ?? provider.last_test ?? null;
  const configDirty = isDraftDirty(schema, draft, provider.configuration);
  const hasTest = Boolean(currentTest && currentTest.state !== "untested");
  // `credential_configured` 是后端对 secret 配置字段的判定；旧后端回退到 configured。
  const credentialConfigured = provider.credential_configured ?? provider.configured;
  const configuredLanguage =
    typeof provider.configuration?.language === "string"
      ? provider.configuration.language
      : "zh-CN";
  const readiness = !provider.enabled
    ? { text: "未启用", color: "default" as const }
    : !credentialConfigured
      ? { text: "缺少 API Token", color: "warning" as const }
      : { text: "可用", color: "success" as const };

  const configurationForm = (
    <div className="flex flex-col gap-3">
      <ProviderConfigurationForm
        schema={schema}
        draft={draft}
        disabled={saving}
        onChange={(field, value) =>
          setDraft((current) => ({ ...current, [field.key]: value }))
        }
      />
      {configDirty ? (
        <div className="flex flex-wrap items-center gap-2">
          <Button
            size="small"
            type="primary"
            loading={saving}
            data-testid="data-source-config-save"
            onClick={() => void saveConfiguration()}
          >
            保存
          </Button>
          <Button
            size="small"
            type="text"
            disabled={saving}
            onClick={() => setDraft(initialDraft(schema, provider.configuration))}
          >
            撤销修改
          </Button>
        </div>
      ) : null}
      {configError ? (
        <Alert
          type="error"
          showIcon
          message={configError}
          data-testid="data-source-config-error"
        />
      ) : null}
    </div>
  );

  const resolvedBack = backTarget ?? DEFAULT_DATA_SOURCE_BACK_TARGET;
  return (
    <ConsoleScrollPage width="standard">
      <IntegrationsBackLink
        href={resolvedBack.href}
        label={resolvedBack.label}
        testId="data-source-back-link"
      />
      <ConsolePageHeader
        title={provider.name}
        subtitle={
          isTmdb
            ? "TMDB 在线作品资料；搜索与预览只读，仅手动「导入并收藏」时写入本地库。"
            : "提供在线作品检索及公开媒体信息。"
        }
      />

      <div className="flex flex-col gap-6">
        {isTmdb ? (
          <section className="flex flex-col gap-3" data-testid="data-source-public-status-section">
            <ConsoleSectionHeader title="数据源状态" />
            <div className="flex flex-wrap items-center gap-2">
              <Tag color={readiness.color} data-testid="data-source-public-status">
                {readiness.text}
              </Tag>
              <span className="text-xs" style={{ color: "var(--text-secondary)" }}>
                语言：{configuredLanguage}
              </span>
            </div>
            <p className="m-0 text-xs" style={{ color: "var(--text-secondary)" }}>
              部署许可：是否允许读取 TMDB 由服务器部署配置（OTAKUNEKO_TMDB_READ_ALLOWED）控制；
              未开启时即使填写 Token 也无法启用此数据源。
            </p>
            {!credentialConfigured ? (
              <p
                className="m-0 text-xs"
                data-testid="data-source-public-credential-missing"
                style={{ color: "var(--ant-color-warning)" }}
              >
                尚未配置 API Read Access Token，请在下方「API Token 与语言」中填写并保存。
              </p>
            ) : (
              <p className="m-0 text-xs" style={{ color: "var(--text-secondary)" }}>
                已配置 API Read Access Token（加密保存，不会回显）。
              </p>
            )}
          </section>
        ) : null}

        {isTmdb ? (
          <div className="border-t" style={{ borderColor: "var(--border-subtle)" }} />
        ) : null}

        <section className="flex flex-col gap-3">
          <ConsoleSectionHeader title="启用数据源" />
          <div className="flex flex-wrap items-center gap-3">
            <Switch
              checked={provider.enabled}
              loading={enabledBusy}
              disabled={enabledBusy}
              data-testid="data-source-public-toggle"
              onChange={(checked) => void toggleEnabled(checked)}
            />
            <span className="text-sm" style={{ color: "var(--text-primary)" }}>
              {isTmdb ? "允许通过 TMDB 读取作品资料" : "允许通过 Bangumi 检索作品信息"}
            </span>
            <span className="text-xs" style={{ color: "var(--text-secondary)" }}>
              立即生效
            </span>
          </div>
          {toggleError ? (
            <Alert
              type="error"
              showIcon
              message={toggleError}
              data-testid="data-source-public-toggle-error"
            />
          ) : null}
        </section>

        <div className="border-t" style={{ borderColor: "var(--border-subtle)" }} />

        <section className="flex flex-col gap-3">
          <ConsoleSectionHeader title="连接状态" />
          <p
            className="m-0 text-sm"
            data-testid="data-source-public-test-status"
            style={{
              color: currentTest?.state === "failed" ? "var(--ant-color-error)" : undefined,
            }}
          >
            {connectionTestText(currentTest)}
          </p>
          {hasTest && currentTest?.checked_at ? (
            <p className="m-0 text-xs" style={{ color: "var(--text-secondary)" }}>
              最近检查：{formatDateTime(currentTest.checked_at)}
            </p>
          ) : null}
          <div>
            <Button
              size="small"
              loading={testing}
              data-testid="data-source-public-check"
              onClick={() => void runTest()}
            >
              {testing ? "检查中…" : "检查连接"}
            </Button>
          </div>
          {testError ? (
            <Alert
              type="error"
              showIcon
              message={testError}
              data-testid="data-source-public-test-error"
            />
          ) : null}
        </section>

        <div className="border-t" style={{ borderColor: "var(--border-subtle)" }} />

        <section className="flex flex-col gap-3">
          <ConsoleSectionHeader title={isTmdb ? "API Token 与语言" : "高级配置"} />
          {isTmdb ? (
            <p className="m-0 text-xs" style={{ color: "var(--text-secondary)" }}>
              在 themoviedb.org 账户设置中获取 API Read Access Token 并填入下方输入框；
              Token 仅加密保存在本机、保存后不回显，已配置时留空表示保持不变。
            </p>
          ) : null}
          {isTmdb ? (
            <div data-testid="data-source-tmdb-config">
              {configurationForm}
            </div>
          ) : (
            <AdvancedSettingsDisclosure title="展开高级配置">
              {configurationForm}
            </AdvancedSettingsDisclosure>
          )}
        </section>
      </div>
    </ConsoleScrollPage>
  );
}
