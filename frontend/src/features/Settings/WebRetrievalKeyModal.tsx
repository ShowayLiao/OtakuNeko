"use client";

import { useCallback, useEffect, useState } from "react";
import { Alert, Button, Input, Modal, Popconfirm, message } from "antd";
import { ShieldCheck } from "lucide-react";

import {
  agentClient,
  webRetrievalConfigErrorMessage,
  webRetrievalState,
  type WebRetrievalAction,
  type WebRetrievalConfig,
  type WebRetrievalConfigPatch,
  type WebRetrievalParameters,
} from "@/services/agent/client";
import {
  ApiError,
  UNAUTHORIZED_EVENT,
  newIdempotencyKey,
} from "@/services/v2/http";
import styles from "./WebRetrievalSettings.module.css";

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
  user_personal_key: "本人自付",
};

/** 将后端账单主体枚举映射为自然中文，避免直接暴露内部 snake_case 标识。 */
export function formatBilledPrincipal(
  value: string | null | undefined,
): string {
  const trimmed = value?.trim() ?? "";
  if (!trimmed) return "以部署配置为准";
  const mapped = BILLED_PRINCIPAL_LABELS[trimmed.toLowerCase()];
  if (mapped) return mapped;
  if (/[\u4e00-\u9fff]/.test(trimmed) && !/[a-z]+_[a-z]+/i.test(trimmed)) {
    return trimmed;
  }
  return "以部署配置为准";
}

export interface WebRetrievalKeyModalProps {
  open: boolean;
  config: WebRetrievalConfig | null;
  /** 可选：首次保存密钥时附带的初始参数；省略则沿用服务端当前参数。 */
  parameters?: WebRetrievalParameters;
  /** 可选：首次保存密钥时是否强制要求参数合法（默认 false）。 */
  parametersInvalid?: boolean;
  onClose: () => void;
  onUpdated: (next: WebRetrievalConfig, successText: string) => void;
  onReload?: () => void;
  onConflict?: () => void;
}

/**
 * 专用 DeepSeek 网页检索密钥管理弹窗（仅限本人操作，AI 无法读取或修改密钥）。
 * 供「设置 → 网页检索」与引导/对话卡片原位复用，点击后不跳转离开当前页面。
 */
export function WebRetrievalKeyModal({
  open,
  config,
  parameters,
  parametersInvalid = false,
  onClose,
  onUpdated,
  onReload,
  onConflict,
}: WebRetrievalKeyModalProps) {
  const [keyDraft, setKeyDraft] = useState("");
  const [keyTouched, setKeyTouched] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [conflict, setConflict] = useState(false);

  useEffect(() => {
    if (!open) {
      setKeyDraft("");
      setKeyTouched(false);
      setSaveError(null);
      setConflict(false);
    }
  }, [open]);

  // 账号/登录态变更立即清空敏感输入并关闭弹窗。
  useEffect(() => {
    const onUnauthorized = () => {
      setKeyDraft("");
      setKeyTouched(false);
      setSaveError("登录状态已变化，未保存的密钥草稿已清空，请重新读取配置。");
    };
    window.addEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
  }, []);

  const deployment = config?.deployment ?? null;
  const state = deployment
    ? webRetrievalState(deployment)
    : "never_configured";
  const configured = deployment?.configured ?? false;
  const canWrite = Boolean(
    deployment &&
      deployment.owner_managed &&
      deployment.feature_enabled &&
      state !== "deployment_disabled" &&
      state !== "not_authorized",
  );

  const trimmedKey = keyDraft.trim();
  const keyLengthError =
    trimmedKey.length > 0 && trimmedKey.length < KEY_MIN_LENGTH
      ? `密钥至少 ${KEY_MIN_LENGTH} 个字符`
      : trimmedKey.length > KEY_MAX_LENGTH
        ? `密钥最多 ${KEY_MAX_LENGTH} 个字符`
        : null;
  const keyRequiredError =
    keyTouched && !trimmedKey ? "请输入 DeepSeek API Key" : null;
  const keyInvalid = Boolean(keyLengthError);

  const handleClose = useCallback(() => {
    if (submitting) return;
    setKeyDraft("");
    setKeyTouched(false);
    setSaveError(null);
    setConflict(false);
    onClose();
  }, [onClose, submitting]);

  const submitPatch = useCallback(
    async (patch: WebRetrievalConfigPatch, successText: string) => {
      if (!config || submitting) return;
      setSubmitting(true);
      setSaveError(null);
      setConflict(false);
      try {
        const saved = await agentClient.updateWebRetrievalConfig(patch, {
          idempotencyKey: newIdempotencyKey(),
        });
        setKeyDraft("");
        setKeyTouched(false);
        message.success(successText);
        onUpdated(saved, successText);
        onClose();
      } catch (error) {
        setSaveError(webRetrievalConfigErrorMessage(error));
        if (
          error instanceof ApiError &&
          (error.status === 409 || error.code === "revision_mismatch")
        ) {
          setConflict(true);
          onConflict?.();
        }
      } finally {
        setSubmitting(false);
      }
    },
    [config, onClose, onConflict, onUpdated, submitting],
  );

  const submitKey = useCallback(async () => {
    if (!config || !deployment || !canWrite || state === "paused") return;
    setKeyTouched(true);
    if (!trimmedKey || keyInvalid) return;
    if (!configured && parametersInvalid) return;
    const action: Extract<WebRetrievalAction, "save" | "replace_key"> =
      configured ? "replace_key" : "save";
    const patch: WebRetrievalConfigPatch = {
      expected_revision: deployment.revision,
      action,
    };
    patch["api_key"] = trimmedKey;
    if (parameters && (action === "save" || !configured)) {
      patch.parameters = parameters;
    } else if (parameters && action === "replace_key") {
      patch.parameters = parameters;
    }
    const successText = action === "replace_key" ? "密钥已更换" : "已保存并启用";
    await submitPatch(patch, successText);
  }, [
    canWrite,
    config,
    configured,
    deployment,
    keyInvalid,
    parameters,
    parametersInvalid,
    state,
    submitPatch,
    trimmedKey,
  ]);

  const removeKey = useCallback(async () => {
    if (!deployment) return;
    await submitPatch(
      { expected_revision: deployment.revision, action: "remove" },
      "密钥已移除",
    );
  }, [deployment, submitPatch]);

  const keySubmitDisabled = Boolean(
    !config ||
      !canWrite ||
      submitting ||
      state === "paused" ||
      keyInvalid ||
      !trimmedKey ||
      (!configured && parametersInvalid),
  );

  if (!open) return null;

  return (
    <Modal
      title={
        configured
          ? "管理 DeepSeek 网页检索密钥"
          : "配置 DeepSeek 网页检索密钥"
      }
      open
      onCancel={handleClose}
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
        ) : !deployment ? (
          <Alert
            type="info"
            showIcon
            title="暂时无法读取部署检索状态"
            description="请稍后重试，或刷新当前页面后再配置密钥。"
          />
        ) : (
          <div data-testid="web-retrieval-key-editor">
            <div className={styles.fieldHead}>
              <label
                htmlFor="web-retrieval-api-key"
                className={styles.fieldLabel}
              >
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
              onPressEnter={() => void submitKey()}
            />
            <p className={styles.fieldHint}>
              保存不会发起检索，密钥仅加密存储且不回显。
            </p>
            {keyLengthError || keyRequiredError ? (
              <p role="alert" className={styles.fieldError}>
                {keyLengthError ?? keyRequiredError}
              </p>
            ) : null}
          </div>
        )}

        {conflict ? (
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
                onReload ? (
                  <Button
                    size="small"
                    onClick={() => {
                      setKeyDraft("");
                      setKeyTouched(false);
                      setSaveError(null);
                      setConflict(false);
                      onReload();
                    }}
                  >
                    重新载入
                  </Button>
                ) : undefined
              }
            />
          </div>
        ) : saveError ? (
          <div data-testid="web-retrieval-save-error">
            <Alert
              type="error"
              showIcon
              title="保存失败"
              description={saveError}
            />
          </div>
        ) : null}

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
            <Button disabled={submitting} onClick={handleClose}>
              取消
            </Button>
            {state !== "paused" ? (
              <Button
                type="primary"
                data-testid="web-retrieval-key-submit"
                loading={submitting}
                disabled={keySubmitDisabled}
                onClick={() => void submitKey()}
              >
                {configured ? "保存新密钥" : "保存并启用"}
              </Button>
            ) : null}
          </div>
        </div>
      </div>
    </Modal>
  );
}
