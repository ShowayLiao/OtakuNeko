"use client";

import { Alert, Button, Checkbox, InputNumber, Switch } from "antd";
import { Globe, KeyRound, ShieldCheck } from "lucide-react";
import {
  forwardRef,
  useCallback,
  useEffect,
  useImperativeHandle,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  ChatSettingsCard,
  type ChatSettingsCardStatus,
} from "@/components/chat/ChatSettingsCard";
import {
  WEB_RETRIEVAL_STATE_LABELS,
  agentClient,
  webRetrievalConfigErrorMessage,
  webRetrievalState,
  type WebRetrievalConfig,
} from "@/services/agent/client";
import { IDENTITY_CHANGED_EVENT } from "@/services/agent/identity";
import { ApiError, idempotencyKeyFor, newIdempotencyKey } from "@/services/v2/http";
import { settingsService } from "@/services/v2/settings";
import type {
  SettingsEditGrant,
  WebRetrievalSettings as WebRetrievalPreferences,
} from "@/services/v2/types";
import { useAuthStore } from "@/stores/useAuthStore";
import { SettingsHelpButton } from "./components/SettingsPrimitives";
import { SETTINGS_TARGET_IDS } from "./registry";
import {
  WebRetrievalKeyModal,
  formatBilledPrincipal,
} from "./WebRetrievalKeyModal";

export const WEB_RETRIEVAL_ALLOWED_FIELDS = [
  "allow_paid_calls",
  "confirm_each_call",
  "max_calls_per_run",
  "default_search_results",
] as const;

export type WebRetrievalEditableField =
  (typeof WEB_RETRIEVAL_ALLOWED_FIELDS)[number];

export const WEB_RETRIEVAL_FIELD_LABELS: Readonly<
  Record<WebRetrievalEditableField, string>
> = {
  allow_paid_calls: "允许付费网页检索",
  confirm_each_call: "每次调用前逐次确认",
  max_calls_per_run: "单次模型调用检索上限",
  default_search_results: "每次搜索结果数",
};

export type WebRetrievalCardMode = "chat" | "onboarding";

export type WebRetrievalOnboardingOutcome =
  | "saved"
  | "kept_current"
  | "skipped"
  | "failed"
  | "unverified"
  | "dismissed";

export interface WebRetrievalDraftValue {
  allow_paid_calls: boolean;
  confirm_each_call: boolean;
  max_calls_per_run: number;
  default_search_results: number;
}

export interface WebRetrievalAiPatchRequest {
  grantId: string;
  draftId: string;
  draftVersion: number;
  patch: Record<string, unknown>;
}

export interface WebRetrievalAiPatchResult {
  accepted: boolean;
  reason?:
    | "read_only"
    | "no_active_grant"
    | "grant_mismatch"
    | "draft_mismatch"
    | "stale_version"
    | "invalid_patch"
    | "step_finalized";
  draftVersion: number;
}

export interface WebRetrievalSettingsCardHandle {
  /**
   * 仅当 grantId、draftId 完全匹配且 draftVersion 严格大于当前版本时接受 AI 草稿补丁；
   * 严格拒绝 api_key 或越界上限，仅更新内存草稿（0 持久化写入、0 外部调用）。
   */
  applyAiPatch: (
    request: WebRetrievalAiPatchRequest,
  ) => WebRetrievalAiPatchResult;
  getDraftState: () => {
    draftId: string;
    draftVersion: number;
    grantId: string | null;
    value: WebRetrievalDraftValue;
    savedValue: WebRetrievalDraftValue;
    outcome: WebRetrievalOnboardingOutcome | null;
  };
}

export interface WebRetrievalSettingsCardProps {
  sessionId: string;
  cardId: string;
  draftId?: string;
  targetId?: string;
  title?: string;
  mode?: WebRetrievalCardMode;
  readOnly?: boolean;
  readOnlySummary?: string;
  /** 是否允许发起 AI 草稿授权（chat 默认 true；onboarding 默认 false，按 RFC-67 §3.1）。 */
  allowAiEdit?: boolean;
  initialConfig?: WebRetrievalConfig;
  initialPreferences?: WebRetrievalPreferences;
  initialRevision?: string | null;
  baseRevision?: string | null;
  grantTtlSeconds?: number;
  defaultCollapsed?: boolean;
  collapsed?: boolean;
  onCollapsedChange?: (collapsed: boolean) => void;
  onGrantIssued?: (grant: SettingsEditGrant) => void;
  onGrantRevoked?: (grantId: string) => void;
  onApplied?: (value: WebRetrievalDraftValue) => void;
  onCancel?: () => void;
  /** 点击「管理密钥（仅限本人）」时由宿主打开专用密钥弹窗；未提供时原位弹出 WebRetrievalKeyModal。 */
  onOpenKeyDialog?: () => void;
  /** 是否嵌入弹窗内：为 true 时扁平渲染，避免外层嵌套双重卡片边框与标题。 */
  embeddedInModal?: boolean;
  onStepOutcome?: (
    outcome: WebRetrievalOnboardingOutcome,
    value: WebRetrievalDraftValue,
  ) => void;
}

const DEFAULT_LIMITS = {
  max_calls_per_run: { min: 1, max: 8 },
  default_search_results: { min: 1, max: 10 },
} as const;

const DEFAULT_DRAFT: WebRetrievalDraftValue = {
  allow_paid_calls: false,
  confirm_each_call: true,
  max_calls_per_run: 5,
  default_search_results: 5,
};

function makeFallbackDraftId(cardId: string): string {
  return `draft-web-retrieval-${cardId}`;
}

function isSameDraft(a: WebRetrievalDraftValue, b: WebRetrievalDraftValue): boolean {
  return (
    a.allow_paid_calls === b.allow_paid_calls &&
    a.confirm_each_call === b.confirm_each_call &&
    a.max_calls_per_run === b.max_calls_per_run &&
    a.default_search_results === b.default_search_results
  );
}

export function sanitizeWebRetrievalPatch(
  patch: unknown,
  allowedFields: readonly string[],
  limits: {
    max_calls_per_run: { min: number; max: number };
    default_search_results: { min: number; max: number };
  } = DEFAULT_LIMITS,
): Partial<WebRetrievalDraftValue> | null {
  if (!patch || typeof patch !== "object" || Array.isArray(patch)) return null;
  const record = patch as Record<string, unknown>;
  const entries = Object.entries(record);
  if (entries.length === 0) return null;

  const allowed = new Set<string>(
    allowedFields.filter((f) =>
      (WEB_RETRIEVAL_ALLOWED_FIELDS as readonly string[]).includes(f),
    ),
  );
  const sanitized: Partial<WebRetrievalDraftValue> = {};

  for (const [key, raw] of entries) {
    if (!allowed.has(key)) return null;
    if (key === "allow_paid_calls" || key === "confirm_each_call") {
      if (typeof raw !== "boolean") return null;
      sanitized[key] = raw;
    } else if (key === "max_calls_per_run") {
      if (
        typeof raw !== "number" ||
        !Number.isInteger(raw) ||
        raw < limits.max_calls_per_run.min ||
        raw > limits.max_calls_per_run.max
      ) {
        return null;
      }
      sanitized.max_calls_per_run = raw;
    } else if (key === "default_search_results") {
      if (
        typeof raw !== "number" ||
        !Number.isInteger(raw) ||
        raw < limits.default_search_results.min ||
        raw > limits.default_search_results.max
      ) {
        return null;
      }
      sanitized.default_search_results = raw;
    } else {
      return null;
    }
  }
  return sanitized;
}

/**
 * 网页检索对话设置卡片（RFC-67 §1.2/§2/§3/§4 & ADR-0051）。
 *
 * - 复用 `ChatSettingsCard`（绝不阻塞输入框）；
 * - 仅允许非敏感参数（`allow_paid_calls`、`confirm_each_call`、`max_calls_per_run`、`default_search_results`）
 *   进入草稿与 AI 临时授权预览，0 持久化写入、0 外部调用；
 * - 密钥管理严格限定本人在专用弹窗操作。
 */
export const WebRetrievalSettingsCard = forwardRef<
  WebRetrievalSettingsCardHandle,
  WebRetrievalSettingsCardProps
>(function WebRetrievalSettingsCard(props, ref) {
  return (
    <WebRetrievalSettingsCardInner
      key={`${props.sessionId}:${props.cardId}`}
      ref={ref}
      {...props}
    />
  );
});

const WebRetrievalSettingsCardInner = forwardRef<
  WebRetrievalSettingsCardHandle,
  WebRetrievalSettingsCardProps
>(function WebRetrievalSettingsCardInner(
  {
    sessionId,
    cardId,
    draftId: draftIdProp,
    targetId = SETTINGS_TARGET_IDS.AI_WEB_RETRIEVAL,
    title = "网页检索设置",
    mode = "chat",
    readOnly = false,
    readOnlySummary,
    allowAiEdit,
    initialConfig,
    initialPreferences,
    initialRevision,
    baseRevision,
    grantTtlSeconds,
    defaultCollapsed = false,
    collapsed,
    onCollapsedChange,
    onGrantIssued,
    onGrantRevoked,
    onApplied,
    onCancel,
    onOpenKeyDialog,
    embeddedInModal = false,
    onStepOutcome,
  },
  ref,
) {
  const identityEpoch = useAuthStore((state) => state.identityEpoch);
  const canRequestAiEdit = !readOnly && (allowAiEdit ?? mode === "chat");

  const resolvedInitialSaved: WebRetrievalDraftValue = {
    allow_paid_calls:
      initialPreferences?.allow_paid_calls ?? DEFAULT_DRAFT.allow_paid_calls,
    confirm_each_call:
      initialPreferences?.confirm_each_call ?? DEFAULT_DRAFT.confirm_each_call,
    max_calls_per_run:
      initialConfig?.deployment.parameters.max_calls_per_run ??
      DEFAULT_DRAFT.max_calls_per_run,
    default_search_results:
      initialConfig?.deployment.parameters.default_search_results ??
      DEFAULT_DRAFT.default_search_results,
  };

  const draftIdRef = useRef<string>(draftIdProp ?? makeFallbackDraftId(cardId));
  const draftVersionRef = useRef<number>(0);
  const prefRevisionRef = useRef<string | null>(initialRevision ?? null);
  const writeKeysRef = useRef<Map<string, string>>(new Map());
  const activeGrantRef = useRef<SettingsEditGrant | null>(null);
  const revokedGrantIdsRef = useRef<Set<string>>(new Set());
  const stepFinalizedRef = useRef<boolean>(false);

  const [deploymentConfig, setDeploymentConfig] =
    useState<WebRetrievalConfig | null>(initialConfig ?? null);
  const [savedValue, setSavedValue] =
    useState<WebRetrievalDraftValue>(resolvedInitialSaved);
  const [draft, setDraft] =
    useState<WebRetrievalDraftValue>(resolvedInitialSaved);
  const [history, setHistory] = useState<WebRetrievalDraftValue[]>([]);
  const [activeGrant, setActiveGrant] = useState<SettingsEditGrant | null>(null);
  const [scopeConfirmOpen, setScopeConfirmOpen] = useState(false);
  const [selectedFields, setSelectedFields] = useState<
    WebRetrievalEditableField[]
  >([...WEB_RETRIEVAL_ALLOWED_FIELDS]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [onboardingOutcome, setOnboardingOutcome] =
    useState<WebRetrievalOnboardingOutcome | null>(null);
  const [keyModalOpen, setKeyModalOpen] = useState(false);

  const savedValueRef = useRef<WebRetrievalDraftValue>(savedValue);
  const draftRef = useRef<WebRetrievalDraftValue>(draft);
  const historyRef = useRef<WebRetrievalDraftValue[]>(history);
  const deploymentConfigRef = useRef<WebRetrievalConfig | null>(deploymentConfig);

  useEffect(() => {
    savedValueRef.current = savedValue;
  }, [savedValue]);

  useEffect(() => {
    draftRef.current = draft;
  }, [draft]);

  useEffect(() => {
    historyRef.current = history;
  }, [history]);

  useEffect(() => {
    deploymentConfigRef.current = deploymentConfig;
  }, [deploymentConfig]);

  useEffect(() => {
    draftIdRef.current = draftIdProp ?? makeFallbackDraftId(cardId);
  }, [cardId, draftIdProp]);

  // 仅当调用方未注入初始快照且非历史只读回放时，只读加载当前已保存状态（0 写入）。
  useEffect(() => {
    if (readOnly) return;
    if (initialConfig && initialPreferences) return;
    const controller = new AbortController();
    void Promise.all([
      initialConfig
        ? Promise.resolve(initialConfig)
        : agentClient.getWebRetrievalConfig(controller.signal).catch(() => null),
      initialPreferences
        ? Promise.resolve(null)
        : settingsService.get().catch(() => null),
    ]).then(([cfg, env]) => {
      if (controller.signal.aborted) return;
      if (cfg) {
        setDeploymentConfig(cfg);
        deploymentConfigRef.current = cfg;
      }
      if (env?.revisions?.web_retrieval !== undefined) {
        prefRevisionRef.current = env.revisions.web_retrieval ?? null;
      }
      const nextSaved: WebRetrievalDraftValue = {
        allow_paid_calls:
          env?.settings?.web_retrieval?.allow_paid_calls ??
          savedValueRef.current.allow_paid_calls,
        confirm_each_call:
          env?.settings?.web_retrieval?.confirm_each_call ??
          savedValueRef.current.confirm_each_call,
        max_calls_per_run:
          cfg?.deployment.parameters.max_calls_per_run ??
          savedValueRef.current.max_calls_per_run,
        default_search_results:
          cfg?.deployment.parameters.default_search_results ??
          savedValueRef.current.default_search_results,
      };
      savedValueRef.current = nextSaved;
      setSavedValue(nextSaved);
      if (draftVersionRef.current === 0) {
        draftRef.current = nextSaved;
        setDraft(nextSaved);
      }
    });
    return () => controller.abort();
  }, [initialConfig, initialPreferences, readOnly]);

  const deployment = deploymentConfig?.deployment ?? null;
  const deploymentState = deployment
    ? webRetrievalState(deployment)
    : "never_configured";
  const canEditDeploymentParams = Boolean(
    deployment &&
      deployment.owner_managed &&
      deployment.feature_enabled &&
      deployment.configured &&
      deploymentState === "enabled",
  );
  const limits = useMemo(
    () => ({
      max_calls_per_run:
        deployment?.parameter_limits?.max_calls_per_run ??
        DEFAULT_LIMITS.max_calls_per_run,
      default_search_results:
        deployment?.parameter_limits?.default_search_results ??
        DEFAULT_LIMITS.default_search_results,
    }),
    [deployment],
  );
  const limitsRef = useRef(limits);
  useEffect(() => {
    limitsRef.current = limits;
  }, [limits]);

  const revokeActiveGrant = useCallback(() => {
    const grant = activeGrantRef.current;
    activeGrantRef.current = null;
    setActiveGrant(null);
    if (!grant || grant.revoked_at || grant.consumed_at) return;
    if (revokedGrantIdsRef.current.has(grant.grant_id)) return;
    revokedGrantIdsRef.current.add(grant.grant_id);
    onGrantRevoked?.(grant.grant_id);
    void settingsService.revokeGrant(grant.grant_id).catch(() => {});
  }, [onGrantRevoked]);

  const resetLocalDraftToSaved = useCallback(() => {
    draftVersionRef.current += 1;
    const base = savedValueRef.current;
    draftRef.current = base;
    historyRef.current = [];
    setDraft(base);
    setHistory([]);
    setScopeConfirmOpen(false);
    setError(null);
    writeKeysRef.current.clear();
  }, []);

  useEffect(() => {
    return () => {
      revokeActiveGrant();
    };
  }, [sessionId, identityEpoch, revokeActiveGrant]);

  useEffect(() => {
    const handleIdentityChanged = () => {
      revokeActiveGrant();
      resetLocalDraftToSaved();
      stepFinalizedRef.current = false;
      setOnboardingOutcome(null);
    };
    window.addEventListener(IDENTITY_CHANGED_EVENT, handleIdentityChanged);
    return () => {
      window.removeEventListener(IDENTITY_CHANGED_EVENT, handleIdentityChanged);
    };
  }, [resetLocalDraftToSaved, revokeActiveGrant]);

  const hasDiff = !isSameDraft(savedValue, draft);

  const updateDraftField = useCallback(
    (patch: Partial<WebRetrievalDraftValue>) => {
      if (readOnly || busy) return;
      if (mode === "onboarding" && stepFinalizedRef.current) return;
      const previous = draftRef.current;
      const next: WebRetrievalDraftValue = { ...previous, ...patch };
      if (isSameDraft(previous, next)) return;
      draftVersionRef.current += 1;
      draftRef.current = next;
      const nextHistory = [...historyRef.current, previous];
      historyRef.current = nextHistory;
      setHistory(nextHistory);
      setDraft(next);
      setError(null);
    },
    [busy, mode, readOnly],
  );

  const handleUndo = useCallback(() => {
    if (readOnly || busy) return;
    const stack = historyRef.current;
    if (stack.length === 0) return;
    const previous = stack[stack.length - 1];
    const nextHistory = stack.slice(0, -1);
    draftVersionRef.current += 1;
    draftRef.current = previous;
    historyRef.current = nextHistory;
    setHistory(nextHistory);
    setDraft(previous);
    setError(null);
  }, [busy, readOnly]);

  const handleOpenScopeConfirm = useCallback(() => {
    if (!canRequestAiEdit || busy) return;
    if (mode === "onboarding" && stepFinalizedRef.current) return;
    setError(null);
    setScopeConfirmOpen(true);
  }, [busy, canRequestAiEdit, mode]);

  const handleIssueGrant = useCallback(async () => {
    if (!canRequestAiEdit || busy) return;
    if (selectedFields.length === 0) {
      setError("请至少选择一个允许 AI 调整的非敏感参数。");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      if (activeGrantRef.current) {
        revokeActiveGrant();
      }
      const envelope = await settingsService.issueGrant({
        session_id: sessionId,
        card_id: cardId,
        draft_id: draftIdRef.current,
        target_id: targetId,
        allowed_fields: [...selectedFields],
        base_revision:
          baseRevision !== undefined ? baseRevision : prefRevisionRef.current,
        ...(grantTtlSeconds !== undefined
          ? { ttl_seconds: grantTtlSeconds }
          : {}),
      });
      activeGrantRef.current = envelope.grant;
      setActiveGrant(envelope.grant);
      setScopeConfirmOpen(false);
      onGrantIssued?.(envelope.grant);
    } catch {
      setError("授权发起失败，未开放 AI 草稿编辑。请稍后重试。");
    } finally {
      setBusy(false);
    }
  }, [
    baseRevision,
    busy,
    canRequestAiEdit,
    cardId,
    grantTtlSeconds,
    onGrantIssued,
    revokeActiveGrant,
    selectedFields,
    sessionId,
    targetId,
  ]);

  const handleCancel = useCallback(() => {
    if (readOnly || busy) return;
    revokeActiveGrant();
    resetLocalDraftToSaved();
    onCancel?.();
  }, [busy, onCancel, readOnly, resetLocalDraftToSaved, revokeActiveGrant]);

  const handleConfirmApply = useCallback(async () => {
    if (readOnly || busy) return;
    if (mode === "onboarding" && stepFinalizedRef.current) return;
    const currentSaved = savedValueRef.current;
    const targetDraft = draftRef.current;
    if (isSameDraft(currentSaved, targetDraft)) return;

    const prefsChanged =
      currentSaved.allow_paid_calls !== targetDraft.allow_paid_calls ||
      currentSaved.confirm_each_call !== targetDraft.confirm_each_call;
    const paramsChanged =
      currentSaved.max_calls_per_run !== targetDraft.max_calls_per_run ||
      currentSaved.default_search_results !==
        targetDraft.default_search_results;

    const currentDeployment = deploymentConfigRef.current?.deployment ?? null;
    if (paramsChanged && !canEditDeploymentParams) {
      setError(
        "当前尚未配置或已暂停网页检索密钥，无法保存检索上限与结果数。请先在专用弹窗完成密钥配置或重新启用。",
      );
      return;
    }

    setBusy(true);
    setError(null);
    const grantAtSubmit = activeGrantRef.current;
    let grantConsumedBySettingsPatch = false;
    let nextSaved: WebRetrievalDraftValue = { ...currentSaved };
    const failures: string[] = [];

    try {
      if (prefsChanged) {
        const opId = `web-retrieval-prefs:${draftIdRef.current}:v${draftVersionRef.current}`;
        const idempotencyKey = idempotencyKeyFor(writeKeysRef.current, opId);
        try {
          const envelope = await settingsService.update(
            {
              web_retrieval: {
                allow_paid_calls: targetDraft.allow_paid_calls,
                confirm_each_call: targetDraft.confirm_each_call,
              },
            },
            {
              idempotencyKey,
              expectedRevisions: { web_retrieval: prefRevisionRef.current },
              ...(grantAtSubmit?.grant_id
                ? { grantId: grantAtSubmit.grant_id }
                : {}),
            },
          );
          writeKeysRef.current.delete(opId);
          grantConsumedBySettingsPatch = Boolean(grantAtSubmit?.grant_id);
          if (envelope.revisions?.web_retrieval !== undefined) {
            prefRevisionRef.current = envelope.revisions.web_retrieval ?? null;
          }
          nextSaved = {
            ...nextSaved,
            allow_paid_calls:
              envelope.settings?.web_retrieval?.allow_paid_calls ??
              targetDraft.allow_paid_calls,
            confirm_each_call:
              envelope.settings?.web_retrieval?.confirm_each_call ??
              targetDraft.confirm_each_call,
          };
        } catch (err: unknown) {
          if (err instanceof ApiError && err.status === 409) {
            writeKeysRef.current.delete(opId);
            failures.push("调用偏好发生版本冲突，请核对最新配置后再确认。");
            try {
              const latest = await settingsService.get();
              prefRevisionRef.current = latest.revisions?.web_retrieval ?? null;
              if (latest.settings?.web_retrieval) {
                nextSaved = {
                  ...nextSaved,
                  allow_paid_calls:
                    latest.settings.web_retrieval.allow_paid_calls,
                  confirm_each_call:
                    latest.settings.web_retrieval.confirm_each_call,
                };
              }
            } catch {
              // keep conflict message
            }
          } else {
            failures.push("调用偏好保存结果未确认，请核实后重试。");
          }
        }
      }

      if (paramsChanged && currentDeployment) {
        try {
          const updated = await agentClient.updateWebRetrievalConfig(
            {
              expected_revision: currentDeployment.revision,
              action: "save",
              parameters: {
                ...currentDeployment.parameters,
                max_calls_per_run: targetDraft.max_calls_per_run,
                default_search_results: targetDraft.default_search_results,
              },
            },
            { idempotencyKey: newIdempotencyKey() },
          );
          setDeploymentConfig(updated);
          deploymentConfigRef.current = updated;
          nextSaved = {
            ...nextSaved,
            max_calls_per_run: updated.deployment.parameters.max_calls_per_run,
            default_search_results:
              updated.deployment.parameters.default_search_results,
          };
        } catch (err: unknown) {
          failures.push(
            `检索参数保存失败：${webRetrievalConfigErrorMessage(err)}`,
          );
        }
      }

      // ADR-0051 §3：确认提交结束后回收本次授权。
      if (grantAtSubmit && !grantConsumedBySettingsPatch) {
        revokeActiveGrant();
      } else {
        activeGrantRef.current = null;
        setActiveGrant(null);
      }

      savedValueRef.current = nextSaved;
      setSavedValue(nextSaved);

      if (failures.length > 0) {
        const partialNote =
          !isSameDraft(currentSaved, nextSaved)
            ? "部分设置已保存，其余项未确认："
            : "";
        setError(`${partialNote}${failures.join(" ")}`);
        return;
      }

      draftVersionRef.current += 1;
      draftRef.current = nextSaved;
      historyRef.current = [];
      setDraft(nextSaved);
      setHistory([]);
      setScopeConfirmOpen(false);

      if (mode === "onboarding") {
        stepFinalizedRef.current = true;
        setOnboardingOutcome("saved");
        onStepOutcome?.("saved", nextSaved);
      }
      onApplied?.(nextSaved);
    } finally {
      setBusy(false);
    }
  }, [
    busy,
    canEditDeploymentParams,
    mode,
    onApplied,
    onStepOutcome,
    readOnly,
    revokeActiveGrant,
  ]);

  const handleOnboardingDecision = useCallback(
    (decision: "kept_current" | "skipped") => {
      if (readOnly || busy || mode !== "onboarding") return;
      revokeActiveGrant();
      resetLocalDraftToSaved();
      stepFinalizedRef.current = true;
      setOnboardingOutcome(decision);
      onStepOutcome?.(decision, savedValueRef.current);
    },
    [
      busy,
      mode,
      onStepOutcome,
      readOnly,
      resetLocalDraftToSaved,
      revokeActiveGrant,
    ],
  );

  useImperativeHandle(
    ref,
    () => ({
      applyAiPatch(
        request: WebRetrievalAiPatchRequest,
      ): WebRetrievalAiPatchResult {
        if (readOnly) {
          return {
            accepted: false,
            reason: "read_only",
            draftVersion: draftVersionRef.current,
          };
        }
        if (mode === "onboarding" && stepFinalizedRef.current) {
          return {
            accepted: false,
            reason: "step_finalized",
            draftVersion: draftVersionRef.current,
          };
        }
        const grant = activeGrantRef.current;
        if (!grant || grant.revoked_at || grant.consumed_at) {
          return {
            accepted: false,
            reason: "no_active_grant",
            draftVersion: draftVersionRef.current,
          };
        }
        if (request.grantId !== grant.grant_id) {
          return {
            accepted: false,
            reason: "grant_mismatch",
            draftVersion: draftVersionRef.current,
          };
        }
        if (request.draftId !== draftIdRef.current) {
          return {
            accepted: false,
            reason: "draft_mismatch",
            draftVersion: draftVersionRef.current,
          };
        }
        if (
          !Number.isInteger(request.draftVersion) ||
          request.draftVersion <= draftVersionRef.current
        ) {
          return {
            accepted: false,
            reason: "stale_version",
            draftVersion: draftVersionRef.current,
          };
        }
        const sanitized = sanitizeWebRetrievalPatch(
          request.patch,
          grant.allowed_fields,
          limitsRef.current,
        );
        if (!sanitized) {
          return {
            accepted: false,
            reason: "invalid_patch",
            draftVersion: draftVersionRef.current,
          };
        }

        const previous = draftRef.current;
        const next: WebRetrievalDraftValue = { ...previous, ...sanitized };
        const nextHistory = [...historyRef.current, previous];
        draftVersionRef.current = request.draftVersion;
        draftRef.current = next;
        historyRef.current = nextHistory;
        setHistory(nextHistory);
        setDraft(next);
        setError(null);

        return {
          accepted: true,
          draftVersion: request.draftVersion,
        };
      },

      getDraftState() {
        return {
          draftId: draftIdRef.current,
          draftVersion: draftVersionRef.current,
          grantId: activeGrantRef.current?.grant_id ?? null,
          value: draftRef.current,
          savedValue: savedValueRef.current,
          outcome: onboardingOutcome,
        };
      },
    }),
    [mode, onboardingOutcome, readOnly],
  );

  const cardStatus: ChatSettingsCardStatus = readOnly
    ? "read_only"
    : activeGrant || hasDiff
      ? "ai_editing"
      : "manual";

  const diffSummary = useMemo(() => {
    if (!hasDiff) return undefined;
    const impacts: string[] = [];
    if (draft.allow_paid_calls && !savedValue.allow_paid_calls) {
      impacts.push(
        "开启付费检索后，搜索词与网址将发送给 DeepSeek，可能产生实际费用。",
      );
    }
    if (!draft.confirm_each_call && savedValue.confirm_each_call) {
      impacts.push("关闭逐次确认后，将按对话权限模式决定是否自动审批检索调用。");
    }
    if (draft.max_calls_per_run > savedValue.max_calls_per_run) {
      impacts.push(
        "提高单次模型调用的共享检索上限（Search 与 Fetch 共享额度）可能增加费用。",
      );
    }

    return (
      <div className="flex flex-col gap-1 text-[12px] leading-5">
        {draft.allow_paid_calls !== savedValue.allow_paid_calls ? (
          <div data-testid="web-retrieval-diff-allow-paid">
            允许付费网页检索：{savedValue.allow_paid_calls ? "开启" : "关闭"} →{" "}
            {draft.allow_paid_calls ? "开启" : "关闭"}
          </div>
        ) : null}
        {draft.confirm_each_call !== savedValue.confirm_each_call ? (
          <div data-testid="web-retrieval-diff-confirm">
            每次调用前逐次确认：{savedValue.confirm_each_call ? "开启" : "关闭"}{" "}
            → {draft.confirm_each_call ? "开启" : "关闭"}
          </div>
        ) : null}
        {draft.max_calls_per_run !== savedValue.max_calls_per_run ? (
          <div data-testid="web-retrieval-diff-max-calls">
            单次模型调用检索上限：{savedValue.max_calls_per_run} 次 →{" "}
            {draft.max_calls_per_run} 次
          </div>
        ) : null}
        {draft.default_search_results !== savedValue.default_search_results ? (
          <div data-testid="web-retrieval-diff-results">
            每次搜索结果数：{savedValue.default_search_results} 条 →{" "}
            {draft.default_search_results} 条
          </div>
        ) : null}
        {impacts.length > 0 ? (
          <div
            data-testid="web-retrieval-diff-impact"
            style={{ color: "var(--ds-warning, #d97706)" }}
          >
            费用与审批影响：{impacts.join(" ")}
          </div>
        ) : null}
        <span style={{ color: "var(--ds-text-tertiary, #7f899c)" }}>
          仅草稿预览，尚未保存，未发起任何外部检索。点击「确认应用」后生效。
        </span>
      </div>
    );
  }, [draft, hasDiff, savedValue]);

  const isStepFinalized = mode === "onboarding" && onboardingOutcome !== null;

  const onboardingActions =
    mode === "onboarding" && !readOnly ? (
      <div className="flex flex-wrap items-center gap-2">
        {history.length > 0 ? (
          <Button
            disabled={busy || isStepFinalized}
            data-testid="chat-settings-undo"
            onClick={handleUndo}
          >
            撤销
          </Button>
        ) : null}
        <Button
          disabled={busy || isStepFinalized}
          data-testid="web-retrieval-onboarding-keep-current"
          onClick={() => handleOnboardingDecision("kept_current")}
        >
          保持现状
        </Button>
        <Button
          disabled={busy || isStepFinalized}
          data-testid="web-retrieval-onboarding-skip"
          onClick={() => handleOnboardingDecision("skipped")}
        >
          跳过
        </Button>
        <Button
          type="primary"
          loading={busy}
          disabled={busy || !hasDiff || isStepFinalized}
          data-testid="chat-settings-confirm-apply"
          onClick={() => void handleConfirmApply()}
        >
          确认应用
        </Button>
      </div>
    ) : undefined;

  const handleOpenKeyModal = useCallback(() => {
    if (onOpenKeyDialog) {
      onOpenKeyDialog();
      return;
    }
    setKeyModalOpen(true);
  }, [onOpenKeyDialog]);

  const handleKeyModalUpdated = useCallback((nextConfig: WebRetrievalConfig) => {
    setDeploymentConfig(nextConfig);
    deploymentConfigRef.current = nextConfig;
    const isDirty = !isSameDraft(draftRef.current, savedValueRef.current);
    const nextSaved: WebRetrievalDraftValue = {
      ...savedValueRef.current,
      max_calls_per_run: nextConfig.deployment.parameters.max_calls_per_run,
      default_search_results:
        nextConfig.deployment.parameters.default_search_results,
    };
    savedValueRef.current = nextSaved;
    setSavedValue(nextSaved);
    if (!isDirty) {
      draftRef.current = nextSaved;
      setDraft(nextSaved);
    }
  }, []);

  const bodyContent = (
    <>
      {scopeConfirmOpen && canRequestAiEdit && !isStepFinalized ? (
        <div
          data-testid="web-retrieval-grant-scope-confirm"
          className="mb-3 flex flex-col gap-2 rounded-xl border p-3 text-[12.5px]"
          style={{
            borderColor: "var(--ds-accent-border, #a3c7fa)",
            background: "var(--ds-accent-bg, #eaf1ff)",
          }}
        >
          <span className="font-medium" style={{ color: "var(--text-primary)" }}>
            确认允许 AI 临时调整的非敏感草稿字段（不会自动保存，不含 API Key）：
          </span>
          <Checkbox.Group
            value={selectedFields}
            onChange={(values) =>
              setSelectedFields(values as WebRetrievalEditableField[])
            }
          >
            <div className="flex flex-wrap gap-3">
              {WEB_RETRIEVAL_ALLOWED_FIELDS.map((field) => (
                <Checkbox key={field} value={field}>
                  {WEB_RETRIEVAL_FIELD_LABELS[field]}
                </Checkbox>
              ))}
            </div>
          </Checkbox.Group>
          <div className="flex items-center gap-2 pt-1">
            <Button
              type="primary"
              size="small"
              loading={busy}
              data-testid="web-retrieval-grant-confirm-button"
              onClick={() => void handleIssueGrant()}
            >
              确认授权调整
            </Button>
            <Button
              size="small"
              disabled={busy}
              onClick={() => setScopeConfirmOpen(false)}
            >
              暂不授权
            </Button>
          </div>
        </div>
      ) : null}

      <div className="space-y-3">
        <div
          data-testid="web-retrieval-card-key-boundary"
          className="flex flex-wrap items-center justify-between gap-2 rounded-xl border px-3 py-2.5 text-[12.5px]"
          style={{
            borderColor: "var(--border-subtle)",
            background: "var(--ds-surface-sunken)",
          }}
        >
          <div className="flex min-w-0 items-start gap-2">
            <KeyRound
              size={15}
              aria-hidden="true"
              className="mt-0.5 shrink-0"
              style={{ color: "var(--text-secondary)" }}
            />
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-1.5 font-medium">
                <span>DeepSeek API Key</span>
                <span className="inline-flex items-center gap-1 text-[11px] text-[var(--text-secondary)]">
                  {deployment?.configured ? (
                    <>
                      <ShieldCheck size={12} aria-hidden="true" />
                      已保存 · {WEB_RETRIEVAL_STATE_LABELS[deploymentState]}
                    </>
                  ) : (
                    WEB_RETRIEVAL_STATE_LABELS[deploymentState]
                  )}
                </span>
              </div>
              <p className="m-0 text-[12px] text-[var(--text-secondary)]">
                密钥新增、更换与移除仅限本人在专用弹窗操作，AI 无法读取或修改密钥。
              </p>
            </div>
          </div>
          {!readOnly ? (
            <Button
              size="small"
              data-testid="web-retrieval-card-open-key-dialog"
              disabled={busy}
              onClick={handleOpenKeyModal}
            >
              管理密钥（仅限本人）
            </Button>
          ) : null}
        </div>

        <div className="divide-y divide-[var(--border-subtle)] rounded-xl border border-[var(--border-subtle)] px-3">
          <div className="flex items-center justify-between gap-4 py-2.5">
            <div className="min-w-0">
              <div className="text-[13px] font-medium text-[var(--text-primary)]">
                允许付费网页检索
              </div>
              <p className="m-0 text-[12px] text-[var(--text-secondary)]">
                开启后实际检索会将搜索词与网址发送给 DeepSeek，可能产生费用（费用承担方：
                {formatBilledPrincipal(deployment?.billed_principal)}）。
              </p>
            </div>
            <Switch
              aria-label="允许付费网页检索"
              checked={draft.allow_paid_calls}
              disabled={readOnly || busy || isStepFinalized}
              onChange={(checked) =>
                updateDraftField({ allow_paid_calls: checked })
              }
            />
          </div>

          <div className="flex items-center justify-between gap-4 py-2.5">
            <div className="min-w-0">
              <div className="text-[13px] font-medium text-[var(--text-primary)]">
                每次调用前逐次确认
              </div>
              <p className="m-0 text-[12px] text-[var(--text-secondary)]">
                手动模式逐次确认，自动模式由模型审批，完全允许模式直接执行已授权检索。
              </p>
            </div>
            <Switch
              aria-label="每次调用前逐次确认"
              checked={draft.confirm_each_call}
              disabled={readOnly || busy || isStepFinalized}
              onChange={(checked) =>
                updateDraftField({ confirm_each_call: checked })
              }
            />
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 py-2.5">
            <div className="min-w-0 flex-1">
              <div className="text-[13px] font-medium text-[var(--text-primary)]">
                单次模型调用检索上限
              </div>
              <p className="m-0 text-[12px] text-[var(--text-secondary)]">
                Search 与 Fetch 共享额度（范围 {limits.max_calls_per_run.min}–
                {limits.max_calls_per_run.max} 次）。
              </p>
            </div>
            <InputNumber
              aria-label="单次模型调用检索上限"
              min={limits.max_calls_per_run.min}
              max={limits.max_calls_per_run.max}
              step={1}
              precision={0}
              value={draft.max_calls_per_run}
              disabled={
                readOnly || busy || isStepFinalized || !canEditDeploymentParams
              }
              onChange={(value) => {
                if (typeof value === "number" && Number.isInteger(value)) {
                  updateDraftField({ max_calls_per_run: value });
                }
              }}
            />
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 py-2.5">
            <div className="min-w-0 flex-1">
              <div className="text-[13px] font-medium text-[var(--text-primary)]">
                每次搜索结果数
              </div>
              <p className="m-0 text-[12px] text-[var(--text-secondary)]">
                单次搜索最多返回的条数（范围 {limits.default_search_results.min}–
                {limits.default_search_results.max} 条）。
              </p>
            </div>
            <InputNumber
              aria-label="每次搜索结果数"
              min={limits.default_search_results.min}
              max={limits.default_search_results.max}
              step={1}
              precision={0}
              value={draft.default_search_results}
              disabled={
                readOnly || busy || isStepFinalized || !canEditDeploymentParams
              }
              onChange={(value) => {
                if (typeof value === "number" && Number.isInteger(value)) {
                  updateDraftField({ default_search_results: value });
                }
              }}
            />
          </div>
        </div>

        {!readOnly && !canEditDeploymentParams && deployment ? (
          <Alert
            type="info"
            showIcon
            title="检索上限与结果数需先配置并启用密钥后方可修改"
          />
        ) : null}
      </div>
    </>
  );

  const keyModalElement = !onOpenKeyDialog ? (
    <WebRetrievalKeyModal
      open={keyModalOpen}
      config={deploymentConfig}
      onClose={() => setKeyModalOpen(false)}
      onUpdated={handleKeyModalUpdated}
    />
  ) : null;

  if (embeddedInModal && !readOnly) {
    return (
      <div
        className="flex flex-col gap-3"
        data-testid="web-retrieval-settings-card"
        data-card-mode={mode}
      >
        {diffSummary ? (
          <div
            className="rounded-xl border px-3 py-2"
            style={{
              borderColor: "var(--ds-accent-border, #a3c7fa)",
              background: "var(--ds-accent-bg, #eaf1ff)",
            }}
          >
            {diffSummary}
          </div>
        ) : null}
        {error ? <Alert type="error" showIcon title={error} /> : null}
        {bodyContent}
        {onboardingActions ? (
          <div className="flex justify-end border-t border-[var(--border-subtle)] pt-3">
            {onboardingActions}
          </div>
        ) : null}
        {keyModalElement}
      </div>
    );
  }

  return (
    <>
      <ChatSettingsCard
        cardId={cardId}
        targetId={targetId}
        title={title}
        status={cardStatus}
        readOnly={readOnly}
        icon={<Globe size={18} strokeWidth={2} />}
        helpSlot={
          <SettingsHelpButton
            topicId="help.web_retrieval"
            title="网页检索草稿与安全边界"
            content="草稿预览不会写入配置，也不会发起任何外部搜索或网页读取。DeepSeek API Key 仅限本人在专用弹窗中管理，AI 无法读取或修改密钥。"
            ariaLabel="查看网页检索卡片帮助"
          />
        }
        diffSummary={diffSummary}
        readOnlySummary={
          readOnlySummary ? (
            <p className="m-0 text-[13px]">{readOnlySummary}</p>
          ) : undefined
        }
        error={error}
        busy={busy}
        defaultCollapsed={defaultCollapsed}
        collapsed={collapsed}
        onCollapsedChange={onCollapsedChange}
        actions={onboardingActions}
        onRequestAiEdit={
          canRequestAiEdit && !isStepFinalized
            ? handleOpenScopeConfirm
            : undefined
        }
        onUndo={mode === "chat" ? handleUndo : undefined}
        canUndo={history.length > 0}
        onCancel={mode === "chat" ? handleCancel : undefined}
        onConfirmApply={mode === "chat" ? () => void handleConfirmApply() : undefined}
        canConfirmApply={hasDiff}
        testId="web-retrieval-settings-card"
      >
        {bodyContent}
      </ChatSettingsCard>
      {keyModalElement}
    </>
  );
});
