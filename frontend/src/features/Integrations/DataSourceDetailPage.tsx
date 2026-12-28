"use client";

import { useParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Alert, App, Button, Progress, theme } from "antd";

import { InlineMetaRow as MetaRow } from "@/components/ui/MetaList";
import {
  ConsoleCard,
  ConsoleEmptyHint,
  ConsolePageHeader,
  ConsoleScrollPage,
  ConsoleSectionHeader,
} from "@/features/AIConsole/ConsolePage";
import { AdvancedSettingsDisclosure } from "@/features/Settings/components/SettingsPrimitives";
import { datasetService } from "@/services/v2/datasets";
import { ApiError } from "@/services/v2/http";
import {
  providerService,
  type ProviderJobView,
  type ProviderView,
} from "@/services/v2/providers";
import { useAuthStore } from "@/stores/useAuthStore";
import { useFeatureStore } from "@/stores/useFeatureStore";
import { BangumiAccountSourceDetail } from "./BangumiAccountSourceDetail";
import { BangumiPublicSourceDetail } from "./BangumiPublicSourceDetail";
import { IntegrationsBackLink } from "./IntegrationsBackLink";
import { PersonalBangumiAccount } from "./PersonalBangumiAccount";
import { PersonalTmdb } from "./PersonalTmdb";
import { useDataSourceReturnTarget } from "./dataSourceReturnNav";
import {
  ProviderConfigurationForm,
  draftPayload,
  initialDraft,
  isDraftDirty,
  type ConfigDraft,
} from "./ProviderConfigurationForm";
import {
  ACTION_LABELS,
  availabilityLabel,
  availabilityTone,
  connectionTestText,
  errorCodeMessage,
  formatBytes,
  formatFreshness,
  formatJobProgress,
  formatRecordCount,
  isTerminalJobStatus,
  jobPhaseLabel,
  jobProgressPercent,
  jobStatusLabel,
  providerErrorMessage,
  type StatusTone,
} from "./dataSourceData";

const POLL_INTERVAL_MS = 1500;
const MAX_POLL_ATTEMPTS = 120;

/** Archive 本地数据集在页面上的生命周期位置（由后端真实字段推导）。 */
type ArchiveStage =
  | "not_installed"
  | "working"
  | "awaiting_activation"
  | "active"
  | "failed";

function archiveStage(provider: ProviderView): ArchiveStage {
  const resource = provider.resource;
  const job = provider.job;
  if (job && !isTerminalJobStatus(job.status)) return "working";
  if (!resource) return "not_installed";
  if (resource.imported) return "active";
  if (resource.installed) return "awaiting_activation";
  if (resource.last_error_code || job?.status === "failed") return "failed";
  return "not_installed";
}

/** 管理动作集合：`actions` 与旧 `available_actions` 合并判断，后端没声明即不渲染。 */
function hasAction(provider: ProviderView, action: string): boolean {
  return (
    (provider.actions?.includes(action) ?? false) ||
    (provider.available_actions?.includes(action) ?? false)
  );
}

function statusColor(
  palette: ReturnType<typeof theme.useToken>["token"],
  tone: StatusTone,
): string {
  if (tone === "success") return palette.colorSuccess;
  if (tone === "warning") return palette.colorWarning;
  if (tone === "error") return palette.colorError;
  return palette.colorTextSecondary;
}

function SectionCard({
  title,
  meta,
  extra,
  children,
}: {
  title: string;
  meta?: React.ReactNode;
  extra?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <section>
      <ConsoleSectionHeader title={title} meta={meta} extra={extra} />
      <ConsoleCard>{children}</ConsoleCard>
    </section>
  );
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

export function DataSourceDetailPage() {
  const params = useParams<{ id: string }>();
  const providerId = params?.id ?? "";
  const backTarget = useDataSourceReturnTarget();
  const snapshot = useFeatureStore((state) => state.snapshot);
  const authIdentityMode = useAuthStore((state) => state.identityMode);
  const snapshotFresh = snapshot !== null && !snapshot.stale;
  const capabilities = snapshotFresh ? snapshot.capabilities : null;
  const deploymentMode = capabilities?.deployment_mode ?? null;
  const effectiveDeploymentMode = deploymentMode ?? authIdentityMode;
  const dataSourcesAccess = snapshotFresh
    ? (snapshot.byId.get("data_sources")?.access ?? null)
    : null;

  if (deploymentMode === "server_multi_user") {
    if (providerId === "bangumi.account" && capabilities?.personal_bangumi === true) {
      return (
        <ConsoleScrollPage width="standard">
          <IntegrationsBackLink
            href={backTarget.href}
            label={backTarget.label}
            testId="data-source-back-link"
          />
          <ConsolePageHeader
            title="Bangumi 个人账户"
            subtitle="仅当前账号使用；凭据加密保存，不回显。"
          />
          <PersonalBangumiAccount />
        </ConsoleScrollPage>
      );
    }
    if (
      (providerId === "tmdb.personal" || providerId === "tmdb") &&
      capabilities?.personal_tmdb === true
    ) {
      return (
        <ConsoleScrollPage width="standard">
          <IntegrationsBackLink
            href={backTarget.href}
            label={backTarget.label}
            testId="data-source-back-link"
          />
          <ConsolePageHeader
            title="TMDB 个人检索凭据"
            subtitle="仅当前账号使用；凭据加密保存，不回显。"
          />
          <PersonalTmdb />
        </ConsoleScrollPage>
      );
    }
    return (
      <ConsoleScrollPage width="standard">
        <IntegrationsBackLink
          href={backTarget.href}
          label={backTarget.label}
          testId="data-source-back-link"
        />
        <ConsolePageHeader title="数据源" />
        <Alert
          type="warning"
          showIcon
          message="无权访问该数据源"
          description="云端多账号模式下，公共与部署级数据源由部署管理员统一管理，当前账号仅可配置已开放的个人数据源。"
          data-testid="data-source-detail-forbidden"
        />
      </ConsoleScrollPage>
    );
  }

  if (
    effectiveDeploymentMode !== "server_multi_user" &&
    dataSourcesAccess === "available"
  ) {
    return <LocalDataSourceDetailPage providerId={providerId} backTarget={backTarget} />;
  }

  return (
    <ConsoleScrollPage width="standard">
      <IntegrationsBackLink
        href={backTarget.href}
        label={backTarget.label}
        testId="data-source-back-link"
      />
      <ConsolePageHeader title="数据源" />
      <ConsoleEmptyHint testId="data-source-detail-loading">
        正在确认数据源访问权限…
      </ConsoleEmptyHint>
    </ConsoleScrollPage>
  );
}

function LocalDataSourceDetailPage({
  providerId,
  backTarget,
}: {
  providerId: string;
  backTarget: ReturnType<typeof useDataSourceReturnTarget>;
}) {
  const { message, modal } = App.useApp();
  const { token } = theme.useToken();

  const [provider, setProvider] = useState<ProviderView | null>(null);
  const [job, setJob] = useState<ProviderJobView | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionBusy, setActionBusy] = useState<string | null>(null);
  const [testBusy, setTestBusy] = useState(false);
  const [draft, setDraft] = useState<ConfigDraft>({});
  const [configBusy, setConfigBusy] = useState(false);
  const [configError, setConfigError] = useState<string | null>(null);

  const unmountedRef = useRef(false);
  const loadIdRef = useRef(0);
  const pollingJobRef = useRef<string | null>(null);

  const schema = useMemo(
    () => provider?.configuration_schema ?? [],
    [provider?.configuration_schema],
  );
  const currentJob = job ?? provider?.job ?? null;

  const load = useCallback(
    async (quiet = false) => {
      const loadId = loadIdRef.current + 1;
      loadIdRef.current = loadId;
      if (!quiet) setLoading(true);
      setLoadError(null);
      try {
        const view = await providerService.get(providerId);
        if (loadIdRef.current !== loadId || unmountedRef.current) return;
        setProvider(view);
        if (view.job) setJob(view.job);
      } catch (caught) {
        if (loadIdRef.current !== loadId || unmountedRef.current) return;
        setLoadError(providerErrorMessage(caught));
      } finally {
        if (loadIdRef.current === loadId && !unmountedRef.current) {
          setLoading(false);
        }
      }
    },
    [providerId],
  );

  useEffect(() => {
    unmountedRef.current = false;
    void load();
    return () => {
      unmountedRef.current = true;
    };
  }, [load]);

  const appliedRevisionRef = useRef<string | null>(null);

  useEffect(() => {
    const key = `${provider?.id ?? ""}:${provider?.revision ?? -1}`;
    if (appliedRevisionRef.current === key) return;
    appliedRevisionRef.current = key;
    setDraft(initialDraft(schema, provider?.configuration));
    setConfigError(null);
  }, [provider?.id, provider?.revision, provider?.configuration, schema]);

  const pollJob = useCallback(
    async (jobId: string) => {
      pollingJobRef.current = jobId;
      for (let attempt = 0; attempt < MAX_POLL_ATTEMPTS; attempt += 1) {
        if (pollingJobRef.current !== jobId) return;
        const { job: next } = await datasetService.getJob(jobId);
        if (unmountedRef.current || pollingJobRef.current !== jobId) return;
        setJob(next);
        if (isTerminalJobStatus(next.status)) {
          pollingJobRef.current = null;
          if (next.status === "succeeded") {
            message.success("后台任务已完成。");
          } else if (next.status === "failed") {
            message.error(errorCodeMessage(next.error_code) || "后台任务失败。");
          }
          await load(true);
          return;
        }
        await sleep(POLL_INTERVAL_MS);
      }
      pollingJobRef.current = null;
      message.info("任务仍在后台继续，可稍后刷新查看。");
    },
    [load, message],
  );

  useEffect(() => {
    const activeJob = provider?.job;
    if (!activeJob || isTerminalJobStatus(activeJob.status)) return;
    void pollJob(activeJob.job_id);
    return () => {
      pollingJobRef.current = null;
    };
  }, [provider?.job, pollJob]);

  const runProviderAction = useCallback(
    async (action: string) => {
      setActionBusy(action);
      setActionError(null);
      try {
        const result = await providerService.runAction(
          providerId,
          action,
          action === "cancel"
            ? { job_id: currentJob?.job_id ?? provider?.job?.job_id ?? undefined }
            : {},
        );
        if (result.job) setJob(result.job);
        else if (result.job_id) {
          setJob({
            job_id: result.job_id,
            status: result.status ?? "queued",
            phase: null,
            progress: null,
            error_code: null,
          });
        }
        if (action === "check_update") {
          if (result.update_available) message.info("有新版本可用。");
          else message.success("已是最新版本。");
        } else if (result.ok === false) {
          message.error(errorCodeMessage(result.error_code) || "操作未成功。");
        } else {
          message.success("操作已提交。");
        }
        await load(true);
      } catch (caught) {
        setActionError(providerErrorMessage(caught));
      } finally {
        setActionBusy(null);
      }
    },
    [currentJob?.job_id, load, message, provider?.job?.job_id, providerId],
  );

  const toggleEnabled = useCallback(async () => {
    if (!provider) return;
    const action = provider.enabled ? "disable" : "enable";
    setActionBusy(action);
    setActionError(null);
    try {
      const updated = await providerService.setEnabled(providerId, !provider.enabled, provider.revision);
      setProvider(updated);
      if (updated.job) setJob(updated.job);
      message.success(provider.enabled ? `${provider.name} 已停用。` : `${provider.name} 已启用。`);
    } catch (caught) {
      setActionError(providerErrorMessage(caught));
      await load(true);
    } finally {
      setActionBusy(null);
    }
  }, [load, message, provider, providerId]);

  const runConnectionTest = useCallback(async () => {
    setTestBusy(true);
    setActionError(null);
    try {
      const result = await providerService.testConnection(providerId);
      if (result.state === "success") message.success("连接正常。");
      else message.error(connectionTestText(result));
      await load(true);
    } catch (caught) {
      setActionError(providerErrorMessage(caught));
    } finally {
      setTestBusy(false);
    }
  }, [load, message, providerId]);

  const saveConfiguration = useCallback(async () => {
    if (!provider) return;
    setConfigBusy(true);
    setConfigError(null);
    try {
      const updated = await providerService.applyConfiguration(providerId, {
        configuration: draftPayload(schema, draft),
        expected_revision: provider.revision,
      });
      setProvider(updated);
      if (updated.job) setJob(updated.job);
      message.success("配置已保存。");
    } catch (caught) {
      if (caught instanceof ApiError && caught.code === "conflict") {
        setConfigError("配置已被其他操作更新，请刷新后重新编辑。");
        await load(true);
      } else {
        setConfigError(providerErrorMessage(caught));
      }
    } finally {
      setConfigBusy(false);
    }
  }, [draft, load, message, provider, providerId, schema]);

  const updateField = (field: { key: string }, value: unknown) => {
    setDraft((current) => ({ ...current, [field.key]: value }));
  };

  const resetDraft = () => {
    setDraft(initialDraft(schema, provider?.configuration));
    setConfigError(null);
  };

  if (loading) {
    return (
      <ConsoleScrollPage width="standard">
        <IntegrationsBackLink
          href={backTarget.href}
          label={backTarget.label}
          testId="data-source-back-link"
        />
        <ConsolePageHeader title="数据源" />
        <ConsoleEmptyHint testId="data-source-detail-loading">正在读取数据源…</ConsoleEmptyHint>
      </ConsoleScrollPage>
    );
  }

  if (loadError || !provider) {
    return (
      <ConsoleScrollPage width="standard">
        <IntegrationsBackLink
          href={backTarget.href}
          label={backTarget.label}
          testId="data-source-back-link"
        />
        <ConsolePageHeader title="数据源" />
        {loadError ? (
          <Alert
            type="error"
            showIcon
            message="无法读取数据源"
            description={loadError}
            data-testid="data-source-detail-error"
            action={
              <Button size="small" data-testid="data-source-detail-retry" onClick={() => void load()}>
                重试
              </Button>
            }
          />
        ) : (
          <ConsoleEmptyHint testId="data-source-detail-empty">未找到该数据源。</ConsoleEmptyHint>
        )}
      </ConsoleScrollPage>
    );
  }

  // 账户源使用独立页面（认证 / 能力 / 收藏同步），不混入公开检索或 Archive 内容。
  if (provider.auth) {
    return (
      <BangumiAccountSourceDetail
        provider={provider}
        onProviderChange={setProvider}
        onReload={() => void load(true)}
        backTarget={backTarget}
      />
    );
  }

  // 在线公开源（Bangumi 公开 API / TMDB）使用精简页面：启用、连接状态、折叠的
  // Token/语言配置，不渲染任何账户内容。
  if (provider.kind !== "local_archive") {
    return (
      <BangumiPublicSourceDetail
        provider={provider}
        onProviderChange={setProvider}
        onReload={() => void load(true)}
        backTarget={backTarget}
      />
    );
  }

  const stage = archiveStage(provider);
  const resource = provider.resource;
  const canSave = schema.length > 0 && hasAction(provider, "apply");
  const canToggleEnabled = hasAction(provider, provider.enabled ? "disable" : "enable");
  const canTest = hasAction(provider, "test_connection");
  const configDirty = isDraftDirty(schema, draft, provider.configuration);
  const lastTest = provider.last_test ?? null;
  const runActions = (provider.available_actions ?? []).filter(
    (action) =>
      !["authorize", "configure", "test_connection", "enable", "disable"].includes(action),
  );

  return (
    <ConsoleScrollPage width="standard">
      <IntegrationsBackLink
        href={backTarget.href}
        label={backTarget.label}
        testId="data-source-back-link"
      />
      <ConsolePageHeader title={provider.name} subtitle="本地数据集" />

      <div className="flex flex-col gap-6">
        <SectionCard title="基本信息">
          <div className="flex flex-col gap-2">
            {provider.description ? (
              <p className="m-0 text-sm" style={{ color: token.colorTextSecondary }}>
                {provider.description}
              </p>
            ) : null}
            <MetaRow
              label="状态"
              testId="data-source-detail-status"
              value={
                <span style={{ color: statusColor(token, availabilityTone(provider.availability)) }}>
                  {availabilityLabel(provider.availability)}
                </span>
              }
            />
            {canToggleEnabled ? (
              <div className="pt-2">
                <Button
                  size="small"
                  loading={actionBusy === (provider.enabled ? "disable" : "enable")}
                  data-testid={`data-source-action-${provider.enabled ? "disable" : "enable"}`}
                  onClick={() => void toggleEnabled()}
                >
                  {provider.enabled ? "停用" : "启用"}
                </Button>
              </div>
            ) : null}
            {actionError ? (
              <Alert
                type="error"
                showIcon
                message={actionError}
                data-testid="data-source-action-error"
              />
            ) : null}
          </div>
        </SectionCard>

        <SectionCard title="本地数据集" meta="Archive 生命周期由后端任务与数据集状态决定">
          <div className="flex flex-col gap-3">
            {stage === "not_installed" ? (
              <>
                <p className="m-0 text-sm">
                  尚未安装本地数据集。安装后可离线检索作品资料；安装不影响已收藏的 Library。
                </p>
                {resource?.latest_version ? (
                  <MetaRow label="已知版本" value={resource.latest_version} />
                ) : null}
                {provider.configuration_schema?.some((field) => field.key === "archive_url") ? (
                  <p className="m-0 text-xs" style={{ color: token.colorTextSecondary }}>
                    下载地址可在下方「高级配置」中设置；未设置时使用后端可信默认来源。
                  </p>
                ) : null}
              </>
            ) : null}

            {stage === "working" ? (
              <>
                <p className="m-0 text-sm">
                  {currentJob
                    ? `正在${jobPhaseLabel(currentJob.phase) ?? "处理"}（${jobStatusLabel(currentJob.status)}）`
                    : "后台任务进行中。"}
                </p>
                {currentJob?.phase ? (
                  <MetaRow label="阶段" value={jobPhaseLabel(currentJob.phase)} />
                ) : null}
                {jobProgressPercent(currentJob?.progress) !== null ? (
                  <Progress percent={jobProgressPercent(currentJob?.progress) ?? 0} size="small" />
                ) : null}
                {formatJobProgress(currentJob?.progress) ? (
                  <MetaRow label="进度" value={formatJobProgress(currentJob?.progress)} />
                ) : null}
                {resource?.imported ? (
                  <Alert
                    type="info"
                    showIcon
                    message={`更新期间当前版本仍可用：${resource.version ?? "未知版本"}，${formatRecordCount(resource.record_count)}。`}
                  />
                ) : null}
              </>
            ) : null}

            {stage === "awaiting_activation" ? (
              <>
                <p className="m-0 text-sm">索引已构建完成，等待激活后才会用于检索。</p>
                {resource?.version ? <MetaRow label="版本" value={resource.version} /> : null}
                {resource?.record_count != null ? (
                  <MetaRow label="记录数" value={formatRecordCount(resource.record_count)} />
                ) : null}
              </>
            ) : null}

            {stage === "active" ? (
              <>
                <MetaRow label="版本" value={resource?.version ?? "—"} testId="data-source-archive-version" />
                <MetaRow label="记录数" value={formatRecordCount(resource?.record_count)} />
                <MetaRow label="最近成功" value={formatFreshness(resource?.freshness_seconds)} />
                {resource?.size_bytes != null ? (
                  <MetaRow label="索引大小" value={formatBytes(resource.size_bytes)} />
                ) : null}
                {resource?.update_available ? (
                  <Alert
                    type="info"
                    showIcon
                    message={`有新版本可用${resource.latest_version ? `：${resource.latest_version}` : "。"}更新期间当前版本继续可用。`}
                  />
                ) : null}
              </>
            ) : null}

            {stage === "failed" ? (
              <>
                <Alert
                  type="error"
                  showIcon
                  message="本地数据集操作失败"
                  description={
                    errorCodeMessage(resource?.last_error_code ?? provider.job?.error_code) ||
                    "后端未提供错误说明。"
                  }
                  data-testid="data-source-resource-error"
                />
                {resource?.imported ? (
                  <p className="m-0 text-sm">
                    当前版本仍可用：{resource.version ?? "未知版本"}。
                  </p>
                ) : null}
              </>
            ) : null}

            <div className="flex flex-wrap items-center gap-2 pt-1">
              {runActions.map((action) => (
                <Button
                  key={action}
                  size="small"
                  type={action === "download" || action === "import" ? "primary" : "default"}
                  danger={action === "cancel" || action === "uninstall"}
                  loading={actionBusy === action}
                  data-testid={`data-source-action-${action}`}
                  onClick={() => {
                    if (action === "uninstall") {
                      modal.confirm({
                        title: "卸载本地数据集？",
                        content: "只删除本地索引与文件，不会删除收藏、进度或评分记录。",
                        okText: "卸载",
                        okButtonProps: { danger: true },
                        cancelText: "取消",
                        onOk: () => runProviderAction(action),
                      });
                      return;
                    }
                    void runProviderAction(action);
                  }}
                >
                  {ACTION_LABELS[action] ?? action}
                </Button>
              ))}
              {runActions.length === 0 && stage === "active" ? (
                <ConsoleEmptyHint testId="data-source-no-actions">
                  后端当前没有可执行的操作。
                </ConsoleEmptyHint>
              ) : null}
            </div>
          </div>
        </SectionCard>

        {schema.length > 0 ? (
          <SectionCard
            title="高级配置"
            meta="Archive 下载地址等低频配置；默认折叠，修改后需保存"
            extra={
              <>
                <Button
                  size="small"
                  disabled={!configDirty || !canSave}
                  loading={configBusy}
                  data-testid="data-source-config-save"
                  onClick={() => void saveConfiguration()}
                >
                  保存
                </Button>
                <Button
                  size="small"
                  type="text"
                  disabled={!configDirty || configBusy}
                  onClick={resetDraft}
                >
                  撤销修改
                </Button>
              </>
            }
          >
            <AdvancedSettingsDisclosure title="展开高级配置">
              <ProviderConfigurationForm
                schema={schema}
                draft={draft}
                disabled={configBusy}
                onChange={updateField}
              />
            </AdvancedSettingsDisclosure>
            {configError ? (
              <Alert type="error" showIcon message={configError} data-testid="data-source-config-error" />
            ) : null}
          </SectionCard>
        ) : null}

        {canTest ? (
          <SectionCard title="连接测试" meta="只在手动触发时请求上游，不随页面加载探测">
            <div className="flex flex-col gap-3">
              <MetaRow
                label="最近结果"
                testId="data-source-last-test"
                value={connectionTestText(lastTest)}
              />
              {lastTest?.checked_at ? (
                <MetaRow label="检查时间" value={lastTest.checked_at} />
              ) : null}
              <div>
                <Button
                  size="small"
                  loading={testBusy}
                  data-testid="data-source-test-connection"
                  onClick={() => void runConnectionTest()}
                >
                  测试连接
                </Button>
              </div>
            </div>
          </SectionCard>
        ) : null}

        {currentJob ? (
          <SectionCard title="任务进度" meta="后台任务状态由后端任务记录提供">
            <div className="flex flex-col gap-2">
              <MetaRow
                label="状态"
                testId="data-source-job-status"
                value={jobStatusLabel(currentJob.status)}
              />
              <MetaRow label="阶段" value={jobPhaseLabel(currentJob.phase) ?? "—"} />
              <MetaRow
                label="进度"
                testId="data-source-job-progress"
                value={formatJobProgress(currentJob.progress) ?? "—"}
              />
              {currentJob.error_code ? (
                <Alert
                  type={isTerminalJobStatus(currentJob.status) ? "error" : "warning"}
                  showIcon
                  message={errorCodeMessage(currentJob.error_code)}
                  data-testid="data-source-job-error"
                />
              ) : null}
            </div>
          </SectionCard>
        ) : null}
      </div>
    </ConsoleScrollPage>
  );
}
