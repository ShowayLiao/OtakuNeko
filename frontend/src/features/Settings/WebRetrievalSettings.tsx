"use client";

import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { Alert, Button, Input, InputNumber, Modal, Popconfirm, message } from "antd";
import {
  CheckCircle2,
  ChevronDown,
  Globe,
  Info,
  KeyRound,
  LoaderCircle,
  PauseCircle,
  RotateCcw,
  ShieldCheck,
  TriangleAlert,
} from "lucide-react";

import {
  WEB_RETRIEVAL_LAST_OUTCOME_LABELS,
  WEB_RETRIEVAL_SERVER_DEFAULT_PARAMETERS,
  WEB_RETRIEVAL_STATE_LABELS,
  WEB_RETRIEVAL_UNAVAILABLE_REASON_LABELS,
  agentClient,
  webRetrievalConfigErrorMessage,
  webRetrievalState,
  type WebRetrievalAction,
  type WebRetrievalConfig,
  type WebRetrievalConfigPatch,
  type WebRetrievalParamKey,
  type WebRetrievalParamLimit,
  type WebRetrievalParameters,
} from "@/services/agent/client";
import { ApiError, UNAUTHORIZED_EVENT, newIdempotencyKey } from "@/services/v2/http";
import {
  SettingsHelpButton,
  SettingsPanel,
  SettingsSection,
} from "./components/SettingsPrimitives";
import styles from "./WebRetrievalSettings.module.css";

type ParamsDraft = { [K in WebRetrievalParamKey]: number | null };
type FieldErrors = Partial<Record<WebRetrievalParamKey, string>>;

const CONCISE_COST_NOTICE =
  "实际使用时，搜索词与网址会发送给 DeepSeek，可能产生费用。";
const HELP_POPOVER_CONTENT =
  "保存不会发起检索；实际使用时，搜索词与网址会发送给 DeepSeek，可能产生费用。Search 与 Fetch 共享单次模型调用的额度。手动模式逐次确认，自动模式由模型审批，完全允许模式直接执行已授权的检索。";
const KEY_MIN_LENGTH = 8;
const KEY_MAX_LENGTH = 512;

const BILLED_PRINCIPAL_LABELS: Readonly<Record<string, string>> = {
  deployment_owner: "部署方承担",
  "deployment-owner": "部署方承担",
  deployment: "部署方承担",
  owner: "部署方承担",
  user: "本人自付",
  self: "本人自付",
  byok: "本人自付",
  personal: "本人自付",
  user_self_billed: "本人自付",
  "user-self-billed": "本人自付",
};

const CREDENTIAL_STORAGE_LABELS: Readonly<Record<string, string>> = {
  encrypted_local: "本机加密存储",
  encrypted_server: "服务端加密存储",
  encrypted_db: "服务端加密存储",
  encrypted: "加密存储",
};

/** 将后端账单主体枚举映射为自然中文，避免直接暴露内部 snake_case 标识。 */
export function formatBilledPrincipal(value: string | null | undefined): string {
  const trimmed = value?.trim() ?? "";
  if (!trimmed) return "以部署配置为准";
  const mapped = BILLED_PRINCIPAL_LABELS[trimmed.toLowerCase()];
  if (mapped) return mapped;
  if (/[\u4e00-\u9fff]/.test(trimmed) && !/[a-z]+_[a-z]+/i.test(trimmed)) {
    return trimmed;
  }
  return "以部署配置为准";
}

function formatCredentialStorage(value: string | null | undefined): string {
  const trimmed = value?.trim() ?? "";
  if (!trimmed) return "加密存储";
  const mapped = CREDENTIAL_STORAGE_LABELS[trimmed.toLowerCase()];
  if (mapped) return mapped;
  if (/[\u4e00-\u9fff]/.test(trimmed) && !/[a-z]+_[a-z]+/i.test(trimmed)) {
    return trimmed;
  }
  return "加密存储";
}

/** Local fallback bounds used only before the deployment projection arrives. */
const DEFAULT_PARAMETER_LIMITS: Record<WebRetrievalParamKey, WebRetrievalParamLimit> = {
  max_calls_per_run: { min: 1, max: 8 },
  max_fetch_urls_per_run: { min: 1, max: 4 },
  default_search_results: { min: 1, max: 10 },
  search_timeout_seconds: { min: 1, max: 30 },
  fetch_timeout_seconds: { min: 1, max: 30 },
  max_response_bytes: { min: 1024, max: 1048576 },
};

const PARAM_META: Record<
  WebRetrievalParamKey,
  { label: string; unit: string; hint: string; advanced: boolean }
> = {
  max_calls_per_run: {
    label: "单次检索上限",
    unit: "次",
    hint: "单次回复中搜索与网页读取共享的调用次数上限。",
    advanced: false,
  },
  default_search_results: {
    label: "每次结果数",
    unit: "条",
    hint: "单次搜索最多返回的结果条数。",
    advanced: false,
  },
  max_fetch_urls_per_run: {
    label: "单次不同网页数",
    unit: "个",
    hint: "单次回复中最多读取正文的不同网页数量。",
    advanced: true,
  },
  search_timeout_seconds: {
    label: "搜索超时",
    unit: "秒",
    hint: "单次搜索请求的最长等待时间。",
    advanced: true,
  },
  max_response_bytes: {
    label: "响应大小上限",
    unit: "字节",
    hint: "超过上限的搜索或网页读取响应将被拒绝。",
    advanced: true,
  },
  fetch_timeout_seconds: {
    label: "网页读取超时",
    unit: "秒",
    hint: "单次网页正文读取请求的最长等待时间。",
    advanced: true,
  },
};

const PARAM_KEYS: WebRetrievalParamKey[] = [
  "max_calls_per_run",
  "default_search_results",
  "max_fetch_urls_per_run",
  "search_timeout_seconds",
  "fetch_timeout_seconds",
  "max_response_bytes",
];

const EMPTY_DRAFT: ParamsDraft = {
  max_calls_per_run: null,
  default_search_results: null,
  max_fetch_urls_per_run: null,
  search_timeout_seconds: null,
  fetch_timeout_seconds: null,
  max_response_bytes: null,
};

type PrimaryPlan = {
  action: Extract<WebRetrievalAction, "save" | "resume">;
  label: string;
};

type VerificationTone = "success" | "warning" | "muted";

/** The most recent real call outcome is shown separately from save success. */
function verificationCopy(deployment: WebRetrievalConfig["deployment"]): {
  label: string;
  tone: VerificationTone;
} {
  if (!deployment.configured) return { label: "尚未验证", tone: "muted" };
  const outcome = deployment.last_outcome;
  if (!outcome) return { label: "已保存 · 尚未验证", tone: "muted" };
  if (outcome.status === "succeeded") {
    return { label: "最近调用成功", tone: "success" };
  }
  if (outcome.status === "quota_exhausted") {
    return { label: WEB_RETRIEVAL_LAST_OUTCOME_LABELS.quota_exhausted, tone: "warning" };
  }
  if (outcome.status === "unknown") {
    return { label: "最近调用结果未知；系统不会自动重试", tone: "warning" };
  }
  const code = outcome.error_code ?? "";
  if (/credential|unauthori[sz]ed|forbidden|invalid[_ -]?key|permission/i.test(code)) {
    return { label: "凭据被拒绝，请更换密钥", tone: "warning" };
  }
  return {
    label: code
      ? `最近调用失败（安全状态码：${code}）`
      : WEB_RETRIEVAL_LAST_OUTCOME_LABELS.failed,
    tone: "warning",
  };
}

/** 后端时间是 UTC ISO 字符串；只做确定性格式化，避免 SSR 与浏览器时区差异。 */
function formatUpdatedAt(value: string): string {
  const match = /^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})(?::\d{2}(?:\.\d+)?)?(?:Z|\+00:00)$/.exec(value);
  return match ? `${match[1]} ${match[2]} UTC` : value;
}

export function WebRetrievalSettings() {
  const [config, setConfig] = useState<WebRetrievalConfig | null>(null);
  const [paramsDraft, setParamsDraft] = useState<ParamsDraft>(EMPTY_DRAFT);
  const [keyDraft, setKeyDraft] = useState("");
  const [keyDialogOpen, setKeyDialogOpen] = useState(false);
  const [keyTouched, setKeyTouched] = useState(false);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [conflict, setConflict] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const submittingRef = useRef(false);
  const [savedNotice, setSavedNotice] = useState<string | null>(null);
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const advancedId = useId();

  const applyConfig = useCallback((next: WebRetrievalConfig) => {
    setConfig(next);
    setParamsDraft({ ...next.deployment.parameters });
    setSaveError(null);
    setConflict(false);
  }, []);

  const load = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      setLoadError(null);
      try {
        const next = await agentClient.getWebRetrievalConfig(signal);
        applyConfig(next);
      } catch (error) {
        if (signal?.aborted) return;
        setConfig(null);
        setLoadError(webRetrievalConfigErrorMessage(error));
      } finally {
        if (!signal?.aborted) setLoading(false);
      }
    },
    [applyConfig],
  );

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  // Sensitive drafts die with the page and whenever the account changes.
  useEffect(() => {
    const onUnauthorized = () => {
      setKeyDraft("");
      setKeyTouched(false);
      setKeyDialogOpen(false);
      setSaveError("登录状态已变化，未保存的密钥草稿已清空，请重新读取配置。");
    };
    window.addEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
  }, []);

  useEffect(() => {
    return () => {
      setKeyDraft("");
      setKeyDialogOpen(false);
    };
  }, []);

  const deployment = config?.deployment ?? null;
  const state = config ? webRetrievalState(config.deployment) : "never_configured";
  const stateLabel = WEB_RETRIEVAL_STATE_LABELS[state];
  const verification = useMemo(
    () =>
      deployment
        ? verificationCopy(deployment)
        : { label: "尚未验证", tone: "muted" as VerificationTone },
    [deployment],
  );

  const canWrite = Boolean(
    deployment &&
      deployment.owner_managed &&
      deployment.feature_enabled &&
      state !== "deployment_disabled" &&
      state !== "not_authorized",
  );
  const configured = deployment?.configured ?? false;
  const limits = deployment?.parameter_limits ?? DEFAULT_PARAMETER_LIMITS;

  const fieldErrors = useMemo<FieldErrors>(() => {
    const errors: FieldErrors = {};
    for (const key of PARAM_KEYS) {
      const value = paramsDraft[key];
      const limit = limits[key] ?? DEFAULT_PARAMETER_LIMITS[key];
      if (value === null || !Number.isInteger(value)) {
        errors[key] = `请输入 ${limit.min}–${limit.max} 之间的整数（${PARAM_META[key].unit}）`;
      } else if (value < limit.min || value > limit.max) {
        errors[key] = `超出允许范围 ${limit.min}–${limit.max}（${PARAM_META[key].unit}）`;
      }
    }
    return errors;
  }, [paramsDraft, limits]);
  const hasFieldErrors = Object.keys(fieldErrors).length > 0;

  const changedParamKeys = useMemo(
    () =>
      deployment
        ? PARAM_KEYS.filter((key) => paramsDraft[key] !== deployment.parameters[key])
        : [],
    [deployment, paramsDraft],
  );
  const paramsDirty = changedParamKeys.length > 0;
  const trimmedKey = keyDraft.trim();
  const keyLengthError =
    trimmedKey.length > 0 && trimmedKey.length < KEY_MIN_LENGTH
      ? `密钥至少 ${KEY_MIN_LENGTH} 个字符`
      : trimmedKey.length > KEY_MAX_LENGTH
        ? `密钥最多 ${KEY_MAX_LENGTH} 个字符`
        : null;
  const keyRequiredError = keyTouched && !trimmedKey ? "请输入 DeepSeek API Key" : null;
  const keyInvalid = Boolean(keyLengthError);

  const primaryPlan = useMemo<PrimaryPlan | null>(() => {
    if (!deployment || !canWrite || !configured) return null;
    // 暂停期间后端只接受 resume/remove/pause；参数和密钥的修改必须先恢复。
    if (state === "paused") {
      return { action: "resume", label: "重新启用" };
    }
    return { action: "save", label: "保存更改" };
  }, [canWrite, configured, deployment, state]);

  const primaryDisabled = Boolean(
    !config ||
      submitting ||
      !primaryPlan ||
      hasFieldErrors ||
      (state === "enabled" && !paramsDirty),
  );

  const patchConfig = useCallback(
    async (
      patch: WebRetrievalConfigPatch,
      successText: string,
      options?: { closeDialogOnSuccess?: boolean },
    ): Promise<boolean> => {
      if (!config || submittingRef.current) return false;
      submittingRef.current = true;
      setSubmitting(true);
      setSaveError(null);
      setSavedNotice(null);
      setConflict(false);
      try {
        const saved = await agentClient.updateWebRetrievalConfig(patch, {
          idempotencyKey: newIdempotencyKey(),
        });
        applyConfig(saved);
        setKeyDraft("");
        setKeyTouched(false);
        if (options?.closeDialogOnSuccess) {
          setKeyDialogOpen(false);
        }
        setSavedNotice(successText);
        message.success(successText);
        return true;
      } catch (error) {
        setSaveError(webRetrievalConfigErrorMessage(error));
        if (
          error instanceof ApiError &&
          (error.status === 409 || error.code === "revision_mismatch")
        ) {
          setConflict(true);
        }
        return false;
      } finally {
        submittingRef.current = false;
        setSubmitting(false);
      }
    },
    [applyConfig, config],
  );

  const normalizedParameters = useCallback((): WebRetrievalParameters => {
    return Object.fromEntries(
      PARAM_KEYS.map((key) => [key, paramsDraft[key]]),
    ) as unknown as WebRetrievalParameters;
  }, [paramsDraft]);

  const submitParametersOrResume = useCallback(async () => {
    if (!config || !deployment || !primaryPlan) return;
    if (hasFieldErrors) return;
    const patch: WebRetrievalConfigPatch = {
      expected_revision: deployment.revision,
      action: primaryPlan.action,
    };
    if (primaryPlan.action === "save") {
      patch.parameters = normalizedParameters();
    }
    const successText = primaryPlan.action === "resume" ? "已重新启用" : "设置已保存";
    await patchConfig(patch, successText);
  }, [config, deployment, hasFieldErrors, normalizedParameters, patchConfig, primaryPlan]);

  const submitKeyDialog = useCallback(async () => {
    if (!config || !deployment || !canWrite || state === "paused") return;
    setKeyTouched(true);
    if (!trimmedKey || keyInvalid) return;
    if (!configured && hasFieldErrors) return;
    const action: Extract<WebRetrievalAction, "save" | "replace_key"> = configured
      ? "replace_key"
      : "save";
    const patch: WebRetrievalConfigPatch = {
      expected_revision: deployment.revision,
      action,
    };
    patch["api_key"] = trimmedKey;
    if (action === "save" || paramsDirty) {
      patch.parameters = normalizedParameters();
    }
    const successText = action === "replace_key" ? "密钥已更换" : "已保存并启用";
    await patchConfig(patch, successText, { closeDialogOnSuccess: true });
  }, [
    canWrite,
    config,
    configured,
    deployment,
    hasFieldErrors,
    keyInvalid,
    normalizedParameters,
    paramsDirty,
    patchConfig,
    state,
    trimmedKey,
  ]);

  const pause = useCallback(async () => {
    if (!deployment) return;
    await patchConfig({ expected_revision: deployment.revision, action: "pause" }, "已暂停使用");
  }, [deployment, patchConfig]);

  const removeKey = useCallback(async () => {
    if (!deployment) return;
    await patchConfig({ expected_revision: deployment.revision, action: "remove" }, "密钥已移除", {
      closeDialogOnSuccess: true,
    });
  }, [deployment, patchConfig]);

  const reload = useCallback(async () => {
    setKeyDraft("");
    setKeyTouched(false);
    setSavedNotice(null);
    setConflict(false);
    setSaveError(null);
    await load();
  }, [load]);

  const updateParam = useCallback((key: WebRetrievalParamKey, value: number | null) => {
    setParamsDraft((previous) => ({ ...previous, [key]: value }));
    setSaveError(null);
  }, []);

  const restoreDefaults = useCallback(() => {
    setParamsDraft({ ...WEB_RETRIEVAL_SERVER_DEFAULT_PARAMETERS });
    setSaveError(null);
    setSavedNotice(null);
  }, []);

  const openKeyDialog = useCallback(() => {
    if (!canWrite) return;
    setKeyDraft("");
    setKeyTouched(false);
    setSaveError(null);
    setConflict(false);
    setKeyDialogOpen(true);
  }, [canWrite]);

  const closeKeyDialog = useCallback(() => {
    if (submitting) return;
    setKeyDialogOpen(false);
    setKeyDraft("");
    setKeyTouched(false);
  }, [submitting]);

  if (loading && !config) {
    return (
      <div data-testid="web-retrieval-loading" className={styles.loading}>
        <LoaderCircle size={16} aria-hidden="true" className={styles.spinner} />
        <span>正在读取网页检索配置…</span>
      </div>
    );
  }

  if (!config || !deployment) {
    return (
      <div data-testid="web-retrieval-load-error" className="space-y-3">
        <Alert
          type="error"
          showIcon
          title="无法读取网页检索配置"
          description={loadError ?? "请稍后重试。"}
        />
        <Button icon={<RotateCcw size={14} aria-hidden="true" />} onClick={() => void load()}>
          重试
        </Button>
      </div>
    );
  }

  const stateNotice = (() => {
    switch (state) {
      case "deployment_disabled":
        return {
          type: "warning" as const,
          description: deployment.unavailable_reason
            ? WEB_RETRIEVAL_UNAVAILABLE_REASON_LABELS[deployment.unavailable_reason]
            : "当前部署禁用了付费网页检索，配置不可修改。",
        };
      case "not_authorized":
        return {
          type: "warning" as const,
          description:
            "当前账号不在部署允许使用网页检索的名单中，无法保存参数或管理密钥；如需使用请联系部署管理员。",
        };
      case "paused":
        return {
          type: "warning" as const,
          description: "已暂停使用；密钥与参数保留，重新启用后即可恢复。",
        };
      case "enabled":
        return {
          type: (verification.tone === "warning" ? "warning" : "success") as "warning" | "success",
          description: CONCISE_COST_NOTICE,
        };
      default:
        return {
          type: "info" as const,
          description: `配置 DeepSeek API Key 后启用；${CONCISE_COST_NOTICE}`,
        };
    }
  })();

  const StateIcon =
    state === "paused"
      ? PauseCircle
      : stateNotice.type === "success"
        ? CheckCircle2
        : stateNotice.type === "info"
          ? Globe
          : TriangleAlert;

  const paramRow = (key: WebRetrievalParamKey) => {
    const meta = PARAM_META[key];
    const limit = limits[key] ?? DEFAULT_PARAMETER_LIMITS[key];
    return (
      <div key={key} className={styles.paramRow}>
        <div className={styles.paramCopy}>
          <div className={styles.paramTitle}>{meta.label}</div>
          <p className={styles.paramHint}>{meta.hint}</p>
        </div>
        <div className={styles.paramControl}>
          <span className={styles.paramField}>
            <InputNumber
              id={`web-retrieval-param-${key}`}
              aria-label={meta.label}
              className={styles.paramInput}
              min={limit.min}
              max={limit.max}
              step={1}
              precision={0}
              value={paramsDraft[key]}
              disabled={!canWrite || submitting || state === "paused"}
              status={fieldErrors[key] ? "error" : undefined}
              onChange={(value) => updateParam(key, value)}
            />
            <span className={styles.paramUnit}>{meta.unit}</span>
          </span>
          <span className={styles.paramRange}>
            范围 {limit.min}–{limit.max} {meta.unit}
          </span>
        </div>
        {fieldErrors[key] ? (
          <p data-testid={`web-retrieval-error-${key}`} role="alert" className={styles.paramError}>
            {fieldErrors[key]}
          </p>
        ) : null}
      </div>
    );
  };

  const renderErrorAlert = () => {
    if (conflict) {
      return (
        <div data-testid="web-retrieval-save-error">
          <Alert
            type="error"
            showIcon
            title="配置版本冲突"
            description={
              saveError ??
              "配置已被其他页面更新，本次修改未提交。请重新载入最新配置后再保存。"
            }
            action={
              <Button size="small" onClick={() => void reload()}>
                重新载入
              </Button>
            }
          />
        </div>
      );
    }
    if (saveError) {
      return (
        <div data-testid="web-retrieval-save-error">
          <Alert type="error" showIcon title="保存失败" description={saveError} />
        </div>
      );
    }
    return null;
  };

  const keySubmitDisabled = Boolean(
    !canWrite ||
      submitting ||
      state === "paused" ||
      keyInvalid ||
      !trimmedKey ||
      (!configured && hasFieldErrors),
  );

  return (
    <div className={styles.page} data-testid="web-retrieval-settings">
      <SettingsPanel>
        <section
          data-testid="web-retrieval-state-notice"
          data-tone={stateNotice.type}
          className={styles.overviewBlock}
          aria-label="网页检索状态与服务"
        >
          <div className={styles.overviewHeader}>
            <div className={styles.stateMain}>
              <span className={styles.stateIcon} aria-hidden="true">
                <StateIcon size={20} />
              </span>
              <div className={styles.stateCopy}>
                <div className={styles.stateHeading}>
                  <span className={styles.serviceName}>DeepSeek 网页检索</span>
                  <span
                    data-testid="web-retrieval-status"
                    data-state={state}
                    className={styles.statusPill}
                    aria-label={`状态：${stateLabel}`}
                  >
                    <span className={styles.statusDot} aria-hidden="true" />
                    {stateLabel}
                  </span>
                  <SettingsHelpButton
                    topicId="help.web_retrieval"
                    title="费用、共享额度与审批说明"
                    content={HELP_POPOVER_CONTENT}
                    ariaLabel="查看网页检索说明"
                  />
                </div>
                <div className={styles.stateMeta}>
                  <span
                    data-testid="web-retrieval-verification"
                    data-tone={verification.tone}
                    className={styles.verification}
                  >
                    <span className={styles.verificationDot} aria-hidden="true" />
                    {verification.label}
                  </span>
                  {savedNotice ? (
                    <span role="status" className={styles.savedNotice}>
                      ✓ {savedNotice}
                    </span>
                  ) : null}
                </div>
                <p className={styles.stateDescription}>{stateNotice.description}</p>
              </div>
            </div>
            <div className={styles.stateActions}>
              {canWrite && configured && state === "enabled" ? (
                <Popconfirm
                  title="暂停网页检索？"
                  description="暂停后聊天中将不能发起网页检索；已保存的密钥会保留。"
                  okText="暂停使用"
                  cancelText="取消"
                  disabled={!canWrite || submitting}
                  onConfirm={() => void pause()}
                >
                  <Button disabled={!canWrite || submitting}>暂停使用</Button>
                </Popconfirm>
              ) : null}
              {canWrite && configured && state === "paused" ? (
                <Button
                  type="primary"
                  data-testid="web-retrieval-primary"
                  loading={submitting}
                  disabled={primaryDisabled}
                  onClick={() => void submitParametersOrResume()}
                >
                  重新启用
                </Button>
              ) : null}
            </div>
          </div>

          <div
            data-testid={configured ? "web-retrieval-key-configured" : "web-retrieval-key-empty"}
            className={styles.keyStatusRow}
          >
            <div className={styles.keyStatusMain}>
              <span className={styles.credentialIcon} aria-hidden="true">
                <KeyRound size={17} />
              </span>
              <div className={styles.credentialCopy}>
                <div className={styles.credentialHeading}>
                  <span className={styles.credentialName}>DeepSeek API Key</span>
                  {configured ? (
                    <span className={styles.savedBadge}>
                      <ShieldCheck size={12} aria-hidden="true" />
                      已保存
                    </span>
                  ) : (
                    <span className={styles.unconfiguredBadge}>未配置</span>
                  )}
                </div>
                <p className={styles.credentialHint}>
                  {configured ? "加密存储，不回显明文。" : "配置后启用，密钥仅加密保存。"}
                </p>
                {configured && deployment.updated_at ? (
                  <p className={styles.credentialTime}>
                    最近更新：{formatUpdatedAt(deployment.updated_at)}
                  </p>
                ) : null}
              </div>
            </div>
            {canWrite ? (
              <div className={styles.keyStatusActions}>
                <Button
                  type={configured ? "default" : "primary"}
                  data-testid="web-retrieval-manage-key"
                  disabled={submitting}
                  onClick={openKeyDialog}
                >
                  {configured ? "管理密钥" : "配置密钥"}
                </Button>
              </div>
            ) : null}
          </div>

          <dl className={styles.metaGrid}>
            <div className={styles.metaItem}>
              <dt className={styles.metaLabel}>费用承担方</dt>
              <dd className={styles.metaValue} data-testid="web-retrieval-billed-principal">
                {formatBilledPrincipal(deployment.billed_principal)}
              </dd>
            </div>
            <div className={styles.metaItem}>
              <dt className={styles.metaLabel}>估算单价</dt>
              <dd className={styles.metaValue}>
                {deployment.estimated_unit_price ?? "以部署实际结算为准"}
              </dd>
            </div>
            <div className={styles.metaItem}>
              <dt className={styles.metaLabel}>密钥存储</dt>
              <dd className={styles.metaValue}>
                {formatCredentialStorage(deployment.credential_storage)}
              </dd>
            </div>
          </dl>
        </section>
      </SettingsPanel>

      {!canWrite ? (
        <div className={styles.readOnlyNote}>
          <Info size={15} aria-hidden="true" className={styles.readOnlyIcon} />
          <div>
            <p className={styles.readOnlyTitle}>当前为只读状态</p>
            <p className={styles.readOnlyDescription}>
              页面会展示部署提供的状态与参数，但不会提交任何修改。
            </p>
          </div>
        </div>
      ) : null}

      <SettingsSection title="调用参数">
        <SettingsPanel>
          {PARAM_KEYS.filter((key) => !PARAM_META[key].advanced).map(paramRow)}
          <div className={styles.advancedBlock}>
            <button
              type="button"
              aria-expanded={advancedOpen}
              aria-controls={advancedId}
              className={styles.advancedToggle}
              onClick={() => setAdvancedOpen((value) => !value)}
            >
              <ChevronDown
                size={15}
                aria-hidden="true"
                className={styles.advancedChevron}
                style={{ transform: advancedOpen ? "rotate(180deg)" : undefined }}
              />
              <span>高级参数</span>
            </button>
            {advancedOpen ? (
              <div id={advancedId} className={styles.advancedRows}>
                {PARAM_KEYS.filter((key) => PARAM_META[key].advanced).map(paramRow)}
              </div>
            ) : null}
          </div>
          <div className={styles.paramsFooter}>
            <Button
              type="text"
              size="small"
              icon={<RotateCcw size={14} aria-hidden="true" />}
              disabled={!canWrite || submitting || state === "paused"}
              onClick={restoreDefaults}
            >
              恢复默认
            </Button>
          </div>
        </SettingsPanel>
      </SettingsSection>

      <div className={styles.footer}>
        {!keyDialogOpen ? renderErrorAlert() : null}

        <div className={styles.actionBar}>
          <div className={styles.actionCopy}>
            {paramsDirty ? (
              <p data-testid="web-retrieval-dirty-hint" className={styles.dirtyHint}>
                <span className={styles.dirtyDot} aria-hidden="true" />
                参数已修改，但尚未保存。
              </p>
            ) : null}
          </div>
          {primaryPlan && state !== "paused" ? (
            <Button
              type="primary"
              data-testid="web-retrieval-primary"
              loading={submitting}
              disabled={primaryDisabled}
              onClick={() => void submitParametersOrResume()}
            >
              {primaryPlan.label}
            </Button>
          ) : null}
        </div>
      </div>

      {keyDialogOpen ? (
        <Modal
          title={configured ? "管理 DeepSeek 网页检索密钥" : "配置 DeepSeek 网页检索密钥"}
          open
          onCancel={closeKeyDialog}
          footer={null}
          width={480}
          destroyOnHidden
        >
          <div data-testid="web-retrieval-key-dialog" className="space-y-4">
            {configured ? (
              <div className={styles.dialogStatusBox}>
                <div className={styles.credentialHeading}>
                  <span className={styles.credentialName}>当前已保存密钥</span>
                  <span className={styles.savedBadge}>
                    <ShieldCheck size={12} aria-hidden="true" />
                    已保存
                  </span>
                </div>
                <p className={styles.credentialHint}>
                  服务端加密存储，明文永不回显。如需更换请直接输入新密钥。
                </p>
              </div>
            ) : null}

            {state === "paused" ? (
              <Alert
                type="warning"
                showIcon
                title="网页检索已暂停"
                description="暂停期间无法更换密钥；请先重新启用后再更换，或在此移除已保存的密钥。"
              />
            ) : (
              <div data-testid="web-retrieval-key-editor">
                <div className={styles.fieldHead}>
                  <label htmlFor="web-retrieval-api-key" className={styles.fieldLabel}>
                    DeepSeek API Key
                  </label>
                </div>
                <Input.Password
                  id="web-retrieval-api-key"
                  aria-label="DeepSeek API Key"
                  autoComplete="new-password"
                  placeholder="sk-…"
                  size="large"
                  value={keyDraft}
                  disabled={!canWrite || submitting}
                  status={keyLengthError || keyRequiredError ? "error" : undefined}
                  onChange={(event) => {
                    setKeyDraft(event.target.value);
                    setKeyTouched(true);
                    setSaveError(null);
                  }}
                  onPressEnter={() => void submitKeyDialog()}
                />
                <p className={styles.fieldHint}>保存不会发起检索，密钥仅加密存储且不回显。</p>
                {keyLengthError || keyRequiredError ? (
                  <p role="alert" className={styles.fieldError}>
                    {keyLengthError ?? keyRequiredError}
                  </p>
                ) : null}
              </div>
            )}

            {renderErrorAlert()}

            <div className={styles.dialogFooter}>
              <div>
                {configured ? (
                  <Popconfirm
                    title="移除已保存的密钥？"
                    description="移除后需要重新填写密钥才能启用网页检索；该操作不可撤销。"
                    okText="移除密钥"
                    okButtonProps={{ danger: true }}
                    cancelText="取消"
                    disabled={!canWrite || submitting}
                    onConfirm={() => void removeKey()}
                  >
                    <Button danger disabled={!canWrite || submitting}>
                      移除密钥
                    </Button>
                  </Popconfirm>
                ) : null}
              </div>
              <div className={styles.dialogFooterActions}>
                <Button disabled={submitting} onClick={closeKeyDialog}>
                  取消
                </Button>
                {state !== "paused" ? (
                  <Button
                    type="primary"
                    data-testid="web-retrieval-key-submit"
                    loading={submitting}
                    disabled={keySubmitDisabled}
                    onClick={() => void submitKeyDialog()}
                  >
                    {configured ? "保存新密钥" : "保存并启用"}
                  </Button>
                ) : null}
              </div>
            </div>
          </div>
        </Modal>
      ) : null}
    </div>
  );
}
