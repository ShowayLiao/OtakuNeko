"use client";

import { Button, Checkbox, Switch } from "antd";
import { Brain, ShieldAlert } from "lucide-react";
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
import { SETTINGS_TARGET_IDS } from "@/features/Settings/registry";
import { SettingsHelpButton } from "@/features/Settings/components/SettingsPrimitives";
import { IDENTITY_CHANGED_EVENT } from "@/services/agent/identity";
import { ApiError, idempotencyKeyFor } from "@/services/v2/http";
import { settingsService } from "@/services/v2/settings";
import type {
  PrivacySettings,
  SettingsEditGrant,
  SettingsEnvelope,
} from "@/services/v2/types";
import { useAuthStore } from "@/stores/useAuthStore";

export const MEMORY_ALLOWED_FIELDS = [
  "privacy.memory",
  "privacy.activity",
  "privacy.analytics",
] as const;

export type MemoryEditableField = (typeof MEMORY_ALLOWED_FIELDS)[number];

export const MEMORY_FIELD_LABELS: Readonly<
  Record<MemoryEditableField, string>
> = {
  "privacy.memory": "个人记忆收集与参考",
  "privacy.activity": "活动记录收集",
  "privacy.analytics": "匿名使用分析",
};

export type MemoryCardMode = "chat" | "onboarding";

export type MemoryOnboardingOutcome =
  | "saved"
  | "kept_current"
  | "skipped"
  | "failed"
  | "unverified"
  | "dismissed";

export interface MemoryAiPatchRequest {
  grantId: string;
  draftId: string;
  draftVersion: number;
  patch: Record<string, unknown>;
}

export interface MemoryAiPatchResult {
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

export interface MemorySettingsCardHandle {
  /**
   * 仅当 grantId、draftId 完全匹配且 draftVersion 严格大于当前版本时接受 AI 草稿补丁；
   * 仅接受 `privacy.memory`/`privacy.activity`/`privacy.analytics` 布尔值，
   * 严格拒绝后台模型凭据或记忆正文，0 写入、0 外呼。
   */
  applyAiPatch: (request: MemoryAiPatchRequest) => MemoryAiPatchResult;
  getDraftState: () => {
    draftId: string;
    draftVersion: number;
    grantId: string | null;
    value: PrivacySettings;
    savedValue: PrivacySettings;
    outcome: MemoryOnboardingOutcome | null;
  };
}

export interface MemorySettingsCardProps {
  sessionId: string;
  cardId: string;
  draftId?: string;
  targetId?: string;
  title?: string;
  mode?: MemoryCardMode;
  readOnly?: boolean;
  readOnlySummary?: string;
  /** 是否允许发起 AI 草稿授权（chat 默认 true；onboarding 默认 false，按 RFC-67 §3.1）。 */
  allowAiEdit?: boolean;
  initialPrivacy?: PrivacySettings;
  initialRevision?: string | null;
  baseRevision?: string | null;
  grantTtlSeconds?: number;
  defaultCollapsed?: boolean;
  collapsed?: boolean;
  onCollapsedChange?: (collapsed: boolean) => void;
  onGrantIssued?: (grant: SettingsEditGrant) => void;
  onGrantRevoked?: (grantId: string) => void;
  onApplied?: (value: PrivacySettings, envelope: SettingsEnvelope) => void;
  onCancel?: () => void;
  onOpenFullSettings?: () => void;
  onStepOutcome?: (
    outcome: MemoryOnboardingOutcome,
    value: PrivacySettings,
  ) => void;
}

const DEFAULT_PRIVACY: PrivacySettings = {
  memory: false,
  activity: false,
  analytics: false,
};

function makeFallbackDraftId(cardId: string): string {
  return `draft-memory-${cardId}`;
}

function isSamePrivacy(a: PrivacySettings, b: PrivacySettings): boolean {
  return (
    a.memory === b.memory &&
    a.activity === b.activity &&
    a.analytics === b.analytics
  );
}

export function sanitizeMemoryPrivacyPatch(
  patch: unknown,
  allowedFields: readonly string[],
): Partial<PrivacySettings> | null {
  if (!patch || typeof patch !== "object" || Array.isArray(patch)) return null;
  const entries = Object.entries(patch as Record<string, unknown>);
  if (entries.length === 0) return null;

  const allowed = new Set<string>(
    allowedFields.filter((f) =>
      (MEMORY_ALLOWED_FIELDS as readonly string[]).includes(f),
    ),
  );
  const sanitized: Partial<PrivacySettings> = {};

  for (const [key, raw] of entries) {
    if (!allowed.has(key) || typeof raw !== "boolean") return null;
    if (key === "privacy.memory") sanitized.memory = raw;
    else if (key === "privacy.activity") sanitized.activity = raw;
    else if (key === "privacy.analytics") sanitized.analytics = raw;
    else return null;
  }
  return sanitized;
}

/**
 * 记忆与隐私对话设置卡片（RFC-67 §1.2/§2/§3/§4 & ADR-0051）。
 *
 * - 复用 `ChatSettingsCard`（绝不阻塞输入框）；
 * - 仅允许调整 `privacy.memory`、`privacy.activity`、`privacy.analytics` 草稿，
 *   明确标注数据收集与后台模型调用影响；
 * - 后台模型授权与偏好/便签正文管理严格限定用户本人操作。
 */
export const MemorySettingsCard = forwardRef<
  MemorySettingsCardHandle,
  MemorySettingsCardProps
>(function MemorySettingsCard(props, ref) {
  return (
    <MemorySettingsCardInner
      key={`${props.sessionId}:${props.cardId}`}
      ref={ref}
      {...props}
    />
  );
});

const MemorySettingsCardInner = forwardRef<
  MemorySettingsCardHandle,
  MemorySettingsCardProps
>(function MemorySettingsCardInner(
  {
    sessionId,
    cardId,
    draftId: draftIdProp,
    targetId = SETTINGS_TARGET_IDS.AI_MEMORY,
    title = "记忆与隐私设置",
    mode = "chat",
    readOnly = false,
    readOnlySummary,
    allowAiEdit,
    initialPrivacy,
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
    onOpenFullSettings,
    onStepOutcome,
  },
  ref,
) {
  const identityEpoch = useAuthStore((state) => state.identityEpoch);
  const canRequestAiEdit = !readOnly && (allowAiEdit ?? mode === "chat");

  const resolvedInitialSaved: PrivacySettings = initialPrivacy
    ? { ...initialPrivacy }
    : { ...DEFAULT_PRIVACY };

  const draftIdRef = useRef<string>(draftIdProp ?? makeFallbackDraftId(cardId));
  const draftVersionRef = useRef<number>(0);
  const revisionRef = useRef<string | null>(initialRevision ?? null);
  const writeKeysRef = useRef<Map<string, string>>(new Map());
  const activeGrantRef = useRef<SettingsEditGrant | null>(null);
  const revokedGrantIdsRef = useRef<Set<string>>(new Set());
  const stepFinalizedRef = useRef<boolean>(false);
  const pendingIntentRef = useRef<{
    opId: string;
    value: PrivacySettings;
    grantId?: string;
    expectedRevision: string | null;
  } | null>(null);

  const [savedValue, setSavedValue] =
    useState<PrivacySettings>(resolvedInitialSaved);
  const [draft, setDraft] = useState<PrivacySettings>(resolvedInitialSaved);
  const [history, setHistory] = useState<PrivacySettings[]>([]);
  const [activeGrant, setActiveGrant] = useState<SettingsEditGrant | null>(null);
  const [scopeConfirmOpen, setScopeConfirmOpen] = useState(false);
  const [selectedFields, setSelectedFields] = useState<MemoryEditableField[]>([
    ...MEMORY_ALLOWED_FIELDS,
  ]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [onboardingOutcome, setOnboardingOutcome] =
    useState<MemoryOnboardingOutcome | null>(null);

  const savedValueRef = useRef<PrivacySettings>(savedValue);
  const draftRef = useRef<PrivacySettings>(draft);
  const historyRef = useRef<PrivacySettings[]>(history);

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
    draftIdRef.current = draftIdProp ?? makeFallbackDraftId(cardId);
  }, [cardId, draftIdProp]);

  // 未注入初始值时只读拉取服务端已保存隐私开关（0 写入）。
  useEffect(() => {
    if (readOnly || initialPrivacy) return;
    let cancelled = false;
    void settingsService
      .get()
      .then((env) => {
        if (cancelled) return;
        revisionRef.current = env.revisions?.privacy ?? null;
        if (env.settings?.privacy) {
          const nextSaved: PrivacySettings = { ...env.settings.privacy };
          savedValueRef.current = nextSaved;
          setSavedValue(nextSaved);
          if (draftVersionRef.current === 0) {
            draftRef.current = nextSaved;
            setDraft(nextSaved);
          }
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [initialPrivacy, readOnly]);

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
    pendingIntentRef.current = null;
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

  const hasDiff = !isSamePrivacy(savedValue, draft);

  const updateDraftField = useCallback(
    (patch: Partial<PrivacySettings>) => {
      if (readOnly || busy) return;
      if (mode === "onboarding" && stepFinalizedRef.current) return;
      const previous = draftRef.current;
      const next: PrivacySettings = { ...previous, ...patch };
      if (isSamePrivacy(previous, next)) return;
      draftVersionRef.current += 1;
      draftRef.current = next;
      const nextHistory = [...historyRef.current, previous];
      historyRef.current = nextHistory;
      setHistory(nextHistory);
      setDraft(next);
      setError(null);
      pendingIntentRef.current = null;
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
    pendingIntentRef.current = null;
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
      setError("请至少选择一个允许 AI 调整的隐私开关。");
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
          baseRevision !== undefined ? baseRevision : revisionRef.current,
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

  const executeApply = useCallback(
    async (intent: {
      opId: string;
      value: PrivacySettings;
      grantId?: string;
      expectedRevision: string | null;
    }) => {
      setBusy(true);
      setError(null);
      const idempotencyKey = idempotencyKeyFor(writeKeysRef.current, intent.opId);
      try {
        const envelope = await settingsService.update(
          { privacy: intent.value },
          {
            idempotencyKey,
            expectedRevisions: { privacy: intent.expectedRevision },
            ...(intent.grantId ? { grantId: intent.grantId } : {}),
          },
        );
        writeKeysRef.current.delete(intent.opId);
        pendingIntentRef.current = null;
        activeGrantRef.current = null;
        setActiveGrant(null);
        draftVersionRef.current += 1;

        const confirmed: PrivacySettings = envelope.settings?.privacy
          ? { ...envelope.settings.privacy }
          : { ...intent.value };
        if (envelope.revisions?.privacy !== undefined) {
          revisionRef.current = envelope.revisions.privacy ?? null;
        }
        savedValueRef.current = confirmed;
        draftRef.current = confirmed;
        historyRef.current = [];
        setSavedValue(confirmed);
        setDraft(confirmed);
        setHistory([]);
        setScopeConfirmOpen(false);

        if (mode === "onboarding") {
          stepFinalizedRef.current = true;
          setOnboardingOutcome("saved");
          onStepOutcome?.("saved", confirmed);
        }
        onApplied?.(confirmed, envelope);
      } catch (err: unknown) {
        activeGrantRef.current = null;
        setActiveGrant(null);
        if (err instanceof ApiError && err.status === 409) {
          writeKeysRef.current.delete(intent.opId);
          pendingIntentRef.current = null;
          setError(
            "记忆与隐私设置已在其他位置更新（版本冲突），未覆盖现有配置。请重新核对最新当前值与建议值后再确认应用。",
          );
          try {
            const latest = await settingsService.get();
            revisionRef.current = latest.revisions?.privacy ?? null;
            if (latest.settings?.privacy) {
              const latestSaved: PrivacySettings = {
                ...latest.settings.privacy,
              };
              savedValueRef.current = latestSaved;
              setSavedValue(latestSaved);
            }
          } catch {
            // keep conflict error
          }
          return;
        }
        setError("保存结果未确认，请核实后重试同一确认请求。");
      } finally {
        setBusy(false);
      }
    },
    [mode, onApplied, onStepOutcome],
  );

  const handleConfirmApply = useCallback(() => {
    if (readOnly || busy) return;
    if (mode === "onboarding" && stepFinalizedRef.current) return;
    if (pendingIntentRef.current) {
      void executeApply(pendingIntentRef.current);
      return;
    }
    if (!hasDiff) return;
    const valueToSave = { ...draftRef.current };
    const grantAtSubmit = activeGrantRef.current;
    const opId = `memory-privacy-apply:${draftIdRef.current}:v${draftVersionRef.current}`;
    const intent = {
      opId,
      value: valueToSave,
      grantId: grantAtSubmit?.grant_id,
      expectedRevision: revisionRef.current,
    };
    pendingIntentRef.current = intent;
    void executeApply(intent);
  }, [busy, executeApply, hasDiff, mode, readOnly]);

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
      applyAiPatch(request: MemoryAiPatchRequest): MemoryAiPatchResult {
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
        const sanitized = sanitizeMemoryPrivacyPatch(
          request.patch,
          grant.allowed_fields,
        );
        if (!sanitized) {
          return {
            accepted: false,
            reason: "invalid_patch",
            draftVersion: draftVersionRef.current,
          };
        }

        const previous = draftRef.current;
        const next: PrivacySettings = { ...previous, ...sanitized };
        const nextHistory = [...historyRef.current, previous];
        draftVersionRef.current = request.draftVersion;
        draftRef.current = next;
        historyRef.current = nextHistory;
        setHistory(nextHistory);
        setDraft(next);
        setError(null);
        pendingIntentRef.current = null;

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
    if (draft.memory !== savedValue.memory) {
      impacts.push(
        draft.memory
          ? "开启个人记忆后，后续对话会参考已保存记忆；若同时启用后台学习，可能触发后台模型调用。"
          : "关闭个人记忆后，将停止新记忆收集与自动参考。",
      );
    }
    if (draft.activity !== savedValue.activity) {
      impacts.push(
        draft.activity
          ? "开启活动记录后，系统会收集作品与使用活动用于个性化参考。"
          : "关闭活动记录后，停止收集新的活动数据。",
      );
    }
    if (draft.analytics !== savedValue.analytics) {
      impacts.push(
        draft.analytics
          ? "开启匿名分析后，会收集非敏感体验统计数据。"
          : "关闭匿名分析后，停止上报使用统计。",
      );
    }

    return (
      <div className="flex flex-col gap-1 text-[12px] leading-5">
        {draft.memory !== savedValue.memory ? (
          <div data-testid="memory-diff-memory">
            个人记忆收集与参考：{savedValue.memory ? "开启" : "关闭"} →{" "}
            {draft.memory ? "开启" : "关闭"}
          </div>
        ) : null}
        {draft.activity !== savedValue.activity ? (
          <div data-testid="memory-diff-activity">
            活动记录收集：{savedValue.activity ? "开启" : "关闭"} →{" "}
            {draft.activity ? "开启" : "关闭"}
          </div>
        ) : null}
        {draft.analytics !== savedValue.analytics ? (
          <div data-testid="memory-diff-analytics">
            匿名使用分析：{savedValue.analytics ? "开启" : "关闭"} →{" "}
            {draft.analytics ? "开启" : "关闭"}
          </div>
        ) : null}
        {impacts.length > 0 ? (
          <div
            data-testid="memory-diff-impact"
            style={{ color: "var(--ds-warning, #d97706)" }}
          >
            数据收集与后台调用影响：{impacts.join(" ")}
          </div>
        ) : null}
        <span style={{ color: "var(--ds-text-tertiary, #7f899c)" }}>
          仅草稿预览，尚未保存，不会触发后台模型调用。点击「确认应用」后生效。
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
          data-testid="memory-onboarding-keep-current"
          onClick={() => handleOnboardingDecision("kept_current")}
        >
          保持现状
        </Button>
        <Button
          disabled={busy || isStepFinalized}
          data-testid="memory-onboarding-skip"
          onClick={() => handleOnboardingDecision("skipped")}
        >
          跳过
        </Button>
        <Button
          type="primary"
          loading={busy}
          disabled={busy || !hasDiff || isStepFinalized}
          data-testid="chat-settings-confirm-apply"
          onClick={handleConfirmApply}
        >
          确认应用
        </Button>
      </div>
    ) : undefined;

  return (
    <ChatSettingsCard
      cardId={cardId}
      targetId={targetId}
      title={title}
      status={cardStatus}
      readOnly={readOnly}
      icon={<Brain size={18} strokeWidth={2} />}
      helpSlot={
        <SettingsHelpButton
          topicId="help.memory"
          title="记忆隐私与后台模型边界"
          content="此卡片仅调整个人记忆、活动记录与匿名分析开关草稿。后台模型授权、凭据配置以及偏好/便签内容管理仅限用户本人在「记忆与个性化」页面操作。"
          ariaLabel="查看记忆与隐私卡片帮助"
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
      onConfirmApply={mode === "chat" ? handleConfirmApply : undefined}
      canConfirmApply={hasDiff}
      testId="memory-settings-card"
    >
      {scopeConfirmOpen && canRequestAiEdit && !isStepFinalized ? (
        <div
          data-testid="memory-grant-scope-confirm"
          className="mb-3 flex flex-col gap-2 rounded-xl border p-3 text-[12.5px]"
          style={{
            borderColor: "var(--ds-accent-border, #a3c7fa)",
            background: "var(--ds-accent-bg, #eaf1ff)",
          }}
        >
          <span className="font-medium" style={{ color: "var(--text-primary)" }}>
            确认允许 AI 临时调整的隐私开关（不会自动保存，不含后台模型凭据或记忆正文）：
          </span>
          <Checkbox.Group
            value={selectedFields}
            onChange={(values) =>
              setSelectedFields(values as MemoryEditableField[])
            }
          >
            <div className="flex flex-wrap gap-3">
              {MEMORY_ALLOWED_FIELDS.map((field) => (
                <Checkbox key={field} value={field}>
                  {MEMORY_FIELD_LABELS[field]}
                </Checkbox>
              ))}
            </div>
          </Checkbox.Group>
          <div className="flex items-center gap-2 pt-1">
            <Button
              type="primary"
              size="small"
              loading={busy}
              data-testid="memory-grant-confirm-button"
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
        <div className="divide-y divide-[var(--border-subtle)] rounded-xl border border-[var(--border-subtle)] px-3">
          <div className="flex items-center justify-between gap-4 py-2.5">
            <div className="min-w-0">
              <div className="text-[13px] font-medium text-[var(--text-primary)]">
                个人记忆收集与参考
              </div>
              <p className="m-0 text-[12px] text-[var(--text-secondary)]">
                控制是否收集并在后续对话中参考你的偏好与记忆；若已开启后台学习，相关整理会触发后台模型调用。
              </p>
            </div>
            <Switch
              aria-label="个人记忆收集与参考"
              checked={draft.memory}
              disabled={readOnly || busy || isStepFinalized}
              onChange={(checked) => updateDraftField({ memory: checked })}
            />
          </div>

          <div className="flex items-center justify-between gap-4 py-2.5">
            <div className="min-w-0">
              <div className="text-[13px] font-medium text-[var(--text-primary)]">
                活动记录收集
              </div>
              <p className="m-0 text-[12px] text-[var(--text-secondary)]">
                控制是否记录作品浏览、进度与学习活动数据用于个性化分析。
              </p>
            </div>
            <Switch
              aria-label="活动记录收集"
              checked={draft.activity}
              disabled={readOnly || busy || isStepFinalized}
              onChange={(checked) => updateDraftField({ activity: checked })}
            />
          </div>

          <div className="flex items-center justify-between gap-4 py-2.5">
            <div className="min-w-0">
              <div className="text-[13px] font-medium text-[var(--text-primary)]">
                匿名使用分析
              </div>
              <p className="m-0 text-[12px] text-[var(--text-secondary)]">
                控制是否收集不包含敏感正文与凭据的匿名功能使用统计。
              </p>
            </div>
            <Switch
              aria-label="匿名使用分析"
              checked={draft.analytics}
              disabled={readOnly || busy || isStepFinalized}
              onChange={(checked) => updateDraftField({ analytics: checked })}
            />
          </div>
        </div>

        <div
          data-testid="memory-card-owner-boundary"
          className="flex flex-wrap items-center justify-between gap-2 rounded-xl border px-3 py-2.5 text-[12px]"
          style={{
            borderColor: "var(--border-subtle)",
            background: "var(--ds-surface-sunken)",
          }}
        >
          <div className="flex min-w-0 items-start gap-2">
            <ShieldAlert
              size={15}
              aria-hidden="true"
              className="mt-0.5 shrink-0"
              style={{ color: "var(--text-secondary)" }}
            />
            <p className="m-0 text-[var(--text-secondary)]">
              后台模型授权、凭据配置以及偏好/便签正文管理仅限本人在「记忆与个性化」页操作，AI
              无法读取或修改后台模型凭据与记忆正文。
            </p>
          </div>
          {!readOnly && onOpenFullSettings ? (
            <Button
              size="small"
              data-testid="memory-card-open-settings"
              disabled={busy}
              onClick={onOpenFullSettings}
            >
              前往记忆与学习设置
            </Button>
          ) : null}
        </div>
      </div>
    </ChatSettingsCard>
  );
});
