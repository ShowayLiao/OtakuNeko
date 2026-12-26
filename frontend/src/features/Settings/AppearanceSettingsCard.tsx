"use client";

import { Button, Checkbox } from "antd";
import { Palette } from "lucide-react";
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
import { useAppTheme } from "@/components/providers/LobeProvider";
import { IDENTITY_CHANGED_EVENT } from "@/services/agent/identity";
import { ApiError, idempotencyKeyFor } from "@/services/v2/http";
import { settingsService } from "@/services/v2/settings";
import type { SettingsEditGrant, SettingsEnvelope } from "@/services/v2/types";
import { useAuthStore } from "@/stores/useAuthStore";
import {
  APPEARANCE_ALLOWED_FIELDS,
  APPEARANCE_FIELD_LABELS,
  AppearanceControl,
  appearanceToBackendTheme,
  backendThemeToAppearance,
  computeAppearanceDiff,
  formatAppearanceLabel,
  formatPrimaryColorLabel,
  hasAppearanceDiff,
  isSameAppearanceValue,
  sanitizeAppearancePatch,
  type AppearanceEditableField,
  type AppearanceValue,
} from "./AppearanceControl";
import { SettingsHelpButton } from "./components/SettingsPrimitives";
import { SETTINGS_TARGET_IDS } from "./registry";

export type AppearanceCardMode = "chat" | "onboarding";

export type AppearanceOnboardingOutcome =
  | "saved"
  | "kept_current"
  | "skipped"
  | "failed"
  | "unverified"
  | "dismissed";

export interface AppearanceAiPatchRequest {
  grantId: string;
  draftId: string;
  draftVersion: number;
  patch: Record<string, unknown>;
}

export interface AppearanceAiPatchResult {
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

export interface AppearanceSettingsCardHandle {
  /**
   * 仅当 grantId、draftId 完全匹配且 draftVersion 严格大于当前版本时接受 AI 草稿补丁；
   * 只更新内存草稿与 `LobeProvider.previewOverride`（0 localStorage 写入、0 网络 PATCH）。
   */
  applyAiPatch: (request: AppearanceAiPatchRequest) => AppearanceAiPatchResult;
  /** 读取当前草稿元数据（仅供宿主编排或测试校验）。 */
  getDraftState: () => {
    draftId: string;
    draftVersion: number;
    grantId: string | null;
    value: AppearanceValue;
    savedValue: AppearanceValue;
    outcome: AppearanceOnboardingOutcome | null;
  };
}

export interface AppearanceSettingsCardProps {
  sessionId: string;
  cardId: string;
  /** 稳定草稿标识；省略时按 cardId 派生一次性默认值。 */
  draftId?: string;
  targetId?: string;
  title?: string;
  mode?: AppearanceCardMode;
  readOnly?: boolean;
  /** 历史回放摘要（仅 `readOnly` 模式显示）。 */
  readOnlySummary?: string;
  /** 是否允许展示「让 AI 帮我调整」授权入口（chat 默认 true；onboarding 默认 false，按 RFC-67 §3.1）。 */
  allowAiEdit?: boolean;
  /** 可选初始已保存值（缺省取 LobeProvider 当前已保存值，挂载零写入）。 */
  initialSavedValue?: AppearanceValue;
  /** 可选初始乐观锁版本（key -> revision timestamp | null）。 */
  initialRevisions?: Record<string, string | null>;
  /** 可选传给 `issueGrant` 的基准版本字符串。 */
  baseRevision?: string | null;
  /** 授权 TTL（秒），缺省由服务端默认（U2: 15 分钟）。 */
  grantTtlSeconds?: number;
  defaultCollapsed?: boolean;
  collapsed?: boolean;
  onCollapsedChange?: (collapsed: boolean) => void;
  onGrantIssued?: (grant: SettingsEditGrant) => void;
  onGrantRevoked?: (grantId: string) => void;
  onApplied?: (value: AppearanceValue, envelope: SettingsEnvelope) => void;
  onCancel?: () => void;
  /** 仅 `mode="onboarding"`：通知宿主本次引导单步的明确结果。 */
  onStepOutcome?: (
    outcome: AppearanceOnboardingOutcome,
    value: AppearanceValue,
  ) => void;
}

function makeFallbackDraftId(cardId: string): string {
  return `draft-${cardId}`;
}

function extractAppearanceRevisions(
  revisions: Partial<Record<string, string | null>> | undefined,
): Record<string, string | null> {
  return {
    theme: revisions?.theme ?? null,
    primary_color: revisions?.primary_color ?? null,
  };
}

/**
 * 场景 2 / 3 / 4 共用的非阻塞外观设置卡片（RFC-67 §2/§3/§4/§5 & ADR-0051）。
 *
 * - 复用 `ChatSettingsCard`（绝不设置 `sendPaused`）；
 * - 挂载同一受控 `AppearanceControl`；
 * - 严格隔离 `saved` / `draft` / `preview` 三态：
 *   纯打开 0 写入；AI 多轮调整仅写内存草稿与 `previewOverride`；
 *   仅在用户显式点击「确认应用」时携带 `expected_revisions` + `grant_id` + `idempotencyKey` 落盘；
 * - 切会话、切号、关闭、取消或卸载时自动撤销活跃 Grant 并清除预览。
 */
export const AppearanceSettingsCard = forwardRef<
  AppearanceSettingsCardHandle,
  AppearanceSettingsCardProps
>(function AppearanceSettingsCard(props, ref) {
  return (
    <AppearanceSettingsCardInner
      key={`${props.sessionId}:${props.cardId}`}
      ref={ref}
      {...props}
    />
  );
});

const AppearanceSettingsCardInner = forwardRef<
  AppearanceSettingsCardHandle,
  AppearanceSettingsCardProps
>(function AppearanceSettingsCardInner(
  {
    sessionId,
    cardId,
    draftId: draftIdProp,
    targetId = SETTINGS_TARGET_IDS.GENERAL_APPEARANCE,
    title = "外观设置",
    mode = "chat",
    readOnly = false,
    readOnlySummary,
    allowAiEdit,
    initialSavedValue,
    initialRevisions,
    baseRevision,
    grantTtlSeconds,
    defaultCollapsed = false,
    collapsed,
    onCollapsedChange,
    onGrantIssued,
    onGrantRevoked,
    onApplied,
    onCancel,
    onStepOutcome,
  },
  ref,
) {
  const {
    appearance,
    primaryColor,
    savedAppearance,
    savedPrimaryColor,
    setAppearance,
    setPrimaryColor,
    setPreviewOverride,
    clearPreviewOverride,
  } = useAppTheme();
  const identityEpoch = useAuthStore((state) => state.identityEpoch);

  const effectiveSavedAppearance = savedAppearance ?? appearance;
  const effectiveSavedPrimaryColor = savedPrimaryColor ?? primaryColor;
  const canRequestAiEdit = !readOnly && (allowAiEdit ?? mode === "chat");

  const resolvedInitialSaved: AppearanceValue = initialSavedValue ?? {
    appearance: effectiveSavedAppearance,
    primaryColor: effectiveSavedPrimaryColor,
  };

  const draftIdRef = useRef<string>(draftIdProp ?? makeFallbackDraftId(cardId));
  const draftVersionRef = useRef<number>(0);
  const revisionsRef = useRef<Record<string, string | null>>(
    extractAppearanceRevisions(initialRevisions),
  );
  const writeKeysRef = useRef<Map<string, string>>(new Map());
  const activeGrantRef = useRef<SettingsEditGrant | null>(null);
  const revokedGrantIdsRef = useRef<Set<string>>(new Set());
  const hasPreviewRef = useRef<boolean>(false);
  const stepFinalizedRef = useRef<boolean>(false);
  const pendingIntentRef = useRef<{
    opId: string;
    value: AppearanceValue;
    grantId?: string;
    expectedRevisions: Record<string, string | null>;
  } | null>(null);

  const [savedValue, setSavedValue] = useState<AppearanceValue>(resolvedInitialSaved);
  const [draft, setDraft] = useState<AppearanceValue>(resolvedInitialSaved);
  const [history, setHistory] = useState<AppearanceValue[]>([]);
  const [activeGrant, setActiveGrant] = useState<SettingsEditGrant | null>(null);
  const [scopeConfirmOpen, setScopeConfirmOpen] = useState(false);
  const [selectedFields, setSelectedFields] = useState<AppearanceEditableField[]>([
    ...APPEARANCE_ALLOWED_FIELDS,
  ]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [onboardingOutcome, setOnboardingOutcome] =
    useState<AppearanceOnboardingOutcome | null>(null);

  const savedValueRef = useRef<AppearanceValue>(savedValue);
  const draftRef = useRef<AppearanceValue>(draft);
  const historyRef = useRef<AppearanceValue[]>(history);

  // 保持 ref 与 state 同步（仅在事件与 effect 内更新）。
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

  const clearOwnedPreview = useCallback(() => {
    if (!hasPreviewRef.current) return;
    hasPreviewRef.current = false;
    clearPreviewOverride();
  }, [clearPreviewOverride]);

  const applyMemoryPreview = useCallback(
    (next: AppearanceValue) => {
      if (isSameAppearanceValue(next, savedValueRef.current)) {
        clearOwnedPreview();
        return;
      }
      hasPreviewRef.current = true;
      setPreviewOverride({
        appearance: next.appearance,
        primaryColor: next.primaryColor,
      });
    },
    [clearOwnedPreview, setPreviewOverride],
  );

  const revokeActiveGrant = useCallback(() => {
    const grant = activeGrantRef.current;
    activeGrantRef.current = null;
    setActiveGrant(null);
    if (!grant) return;
    if (grant.revoked_at || grant.consumed_at) return;
    if (revokedGrantIdsRef.current.has(grant.grant_id)) return;
    revokedGrantIdsRef.current.add(grant.grant_id);
    onGrantRevoked?.(grant.grant_id);
    void settingsService.revokeGrant(grant.grant_id).catch(() => {
      // 回收失败时不阻塞本地清理与预览回滚；服务端 TTL 与绑定期满后仍失效。
    });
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
    clearOwnedPreview();
  }, [clearOwnedPreview]);

  // 切会话、切身份或卸载时自动撤销活跃 Grant 并清除临时预览。
  useEffect(() => {
    return () => {
      revokeActiveGrant();
      clearOwnedPreview();
    };
  }, [sessionId, identityEpoch, revokeActiveGrant, clearOwnedPreview]);

  // 监听全局切号事件：立即丢弃草稿、撤销授权并清除预览。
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

  const diff = useMemo(() => computeAppearanceDiff(savedValue, draft), [savedValue, draft]);
  const hasDiff = hasAppearanceDiff(diff);

  const handleManualDraftChange = useCallback(
    (next: AppearanceValue) => {
      if (readOnly || busy) return;
      if (mode === "onboarding" && stepFinalizedRef.current) return;
      const previous = draftRef.current;
      if (isSameAppearanceValue(previous, next)) return;
      draftVersionRef.current += 1;
      draftRef.current = next;
      const nextHistory = [...historyRef.current, previous];
      historyRef.current = nextHistory;
      setHistory(nextHistory);
      setDraft(next);
      setError(null);
      pendingIntentRef.current = null;
      applyMemoryPreview(next);
    },
    [applyMemoryPreview, busy, mode, readOnly],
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
    applyMemoryPreview(previous);
  }, [applyMemoryPreview, busy, readOnly]);

  const handleOpenScopeConfirm = useCallback(() => {
    if (!canRequestAiEdit || busy) return;
    if (mode === "onboarding" && stepFinalizedRef.current) return;
    setError(null);
    setScopeConfirmOpen(true);
  }, [busy, canRequestAiEdit, mode]);

  const handleIssueGrant = useCallback(async () => {
    if (!canRequestAiEdit || busy) return;
    if (selectedFields.length === 0) {
      setError("请至少选择一个允许 AI 调整的字段。");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      // 扩大或重新授权前先撤销旧授权（ADR-0051 §3）。
      if (activeGrantRef.current) {
        revokeActiveGrant();
      }
      const revisionToken =
        baseRevision !== undefined
          ? baseRevision
          : (revisionsRef.current.theme ?? revisionsRef.current.primary_color ?? null);
      const envelope = await settingsService.issueGrant({
        session_id: sessionId,
        card_id: cardId,
        draft_id: draftIdRef.current,
        target_id: targetId,
        allowed_fields: [...selectedFields],
        base_revision: revisionToken,
        ...(grantTtlSeconds !== undefined ? { ttl_seconds: grantTtlSeconds } : {}),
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
      value: AppearanceValue;
      grantId?: string;
      expectedRevisions: Record<string, string | null>;
    }) => {
      setBusy(true);
      setError(null);
      const idempotencyKey = idempotencyKeyFor(writeKeysRef.current, intent.opId);
      try {
        const envelope = await settingsService.update(
          {
            theme: appearanceToBackendTheme(intent.value.appearance),
            primary_color: intent.value.primaryColor,
          },
          {
            idempotencyKey,
            expectedRevisions: intent.expectedRevisions,
            ...(intent.grantId ? { grantId: intent.grantId } : {}),
          },
        );
        writeKeysRef.current.delete(intent.opId);
        pendingIntentRef.current = null;
        // 授权随本次确认提交结束（ADR-0051 §3）。
        activeGrantRef.current = null;
        setActiveGrant(null);
        draftVersionRef.current += 1;

        const confirmedValue: AppearanceValue = {
          appearance: envelope.settings?.theme
            ? backendThemeToAppearance(envelope.settings.theme)
            : intent.value.appearance,
          primaryColor: envelope.settings?.primary_color ?? intent.value.primaryColor,
        };
        if (envelope.revisions) {
          revisionsRef.current = extractAppearanceRevisions(envelope.revisions);
        } else {
          try {
            const latest = await settingsService.get();
            if (latest.revisions) {
              revisionsRef.current = extractAppearanceRevisions(latest.revisions);
            }
          } catch {
            // Re-read is best-effort for updating expected_revisions on subsequent saves.
          }
        }
        savedValueRef.current = confirmedValue;
        draftRef.current = confirmedValue;
        historyRef.current = [];
        setSavedValue(confirmedValue);
        setDraft(confirmedValue);
        setHistory([]);
        setScopeConfirmOpen(false);
        // 仅在服务端确认成功后写入本地存储并清空内存预览。
        setAppearance(confirmedValue.appearance);
        setPrimaryColor(confirmedValue.primaryColor);
        clearOwnedPreview();

        if (mode === "onboarding") {
          stepFinalizedRef.current = true;
          setOnboardingOutcome("saved");
          onStepOutcome?.("saved", confirmedValue);
        }
        onApplied?.(confirmedValue, envelope);
      } catch (err: unknown) {
        // ADR-0051 §3：无论确认提交成功或失败，均结束本次授权，重开需再授权。
        activeGrantRef.current = null;
        setActiveGrant(null);
        if (err instanceof ApiError && err.status === 409) {
          writeKeysRef.current.delete(intent.opId);
          pendingIntentRef.current = null;
          setError(
            "设置已在其他位置更新（版本冲突），未覆盖现有配置。请重新核对最新当前值与建议值后再确认应用。",
          );
          try {
            const latest = await settingsService.get();
            const latestSaved: AppearanceValue = {
              appearance: latest.settings?.theme
                ? backendThemeToAppearance(latest.settings.theme)
                : savedValueRef.current.appearance,
              primaryColor:
                latest.settings?.primary_color ?? savedValueRef.current.primaryColor,
            };
            revisionsRef.current = extractAppearanceRevisions(latest.revisions);
            savedValueRef.current = latestSaved;
            setSavedValue(latestSaved);
            if (isSameAppearanceValue(latestSaved, draftRef.current)) {
              setError("设置已在其他位置更新，当前服务端值已与草稿一致，无需覆盖。");
              clearOwnedPreview();
            }
          } catch {
            // 无法立即读取最新版本时保留冲突提示，绝不静默覆盖。
          }
          return;
        }
        setError("保存结果未确认，未写入本地配置。请核实后重试同一确认请求。");
      } finally {
        setBusy(false);
      }
    },
    [
      clearOwnedPreview,
      mode,
      onApplied,
      onStepOutcome,
      setAppearance,
      setPrimaryColor,
    ],
  );

  const handleConfirmApply = useCallback(() => {
    if (readOnly || busy) return;
    if (mode === "onboarding" && stepFinalizedRef.current) return;
    if (pendingIntentRef.current) {
      void executeApply(pendingIntentRef.current);
      return;
    }
    if (!hasDiff) return;
    const valueToSave = draftRef.current;
    const grantAtSubmit = activeGrantRef.current;
    const opId = `appearance-apply:${draftIdRef.current}:v${draftVersionRef.current}`;
    const intent = {
      opId,
      value: valueToSave,
      grantId: grantAtSubmit?.grant_id,
      expectedRevisions: { ...revisionsRef.current },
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
    [busy, mode, onStepOutcome, readOnly, resetLocalDraftToSaved, revokeActiveGrant],
  );

  useImperativeHandle(
    ref,
    () => ({
      applyAiPatch(request: AppearanceAiPatchRequest): AppearanceAiPatchResult {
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
        const sanitized = sanitizeAppearancePatch(request.patch, grant.allowed_fields);
        if (!sanitized) {
          return {
            accepted: false,
            reason: "invalid_patch",
            draftVersion: draftVersionRef.current,
          };
        }

        const previous = draftRef.current;
        const next: AppearanceValue = { ...previous, ...sanitized };
        const nextHistory = [...historyRef.current, previous];
        draftVersionRef.current = request.draftVersion;
        draftRef.current = next;
        historyRef.current = nextHistory;
        setHistory(nextHistory);
        setDraft(next);
        setError(null);
        pendingIntentRef.current = null;
        applyMemoryPreview(next);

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
    [applyMemoryPreview, mode, onboardingOutcome, readOnly],
  );

  const cardStatus: ChatSettingsCardStatus = readOnly
    ? "read_only"
    : activeGrant || hasDiff
      ? "ai_editing"
      : "manual";

  const diffSummary = useMemo(() => {
    if (!hasDiff) return undefined;
    return (
      <div className="flex flex-col gap-1 text-[12px] leading-5">
        {diff.appearance ? (
          <div data-testid="appearance-diff-mode">
            显示模式：{formatAppearanceLabel(diff.appearance.from)} →{" "}
            {formatAppearanceLabel(diff.appearance.to)}
          </div>
        ) : null}
        {diff.primaryColor ? (
          <div data-testid="appearance-diff-color">
            主题颜色：{formatPrimaryColorLabel(diff.primaryColor.from)} →{" "}
            {formatPrimaryColorLabel(diff.primaryColor.to)}
          </div>
        ) : null}
        <span style={{ color: "var(--ds-text-tertiary, #7f899c)" }}>
          仅实时预览，尚未保存。点击「确认应用」后生效。
        </span>
      </div>
    );
  }, [diff, hasDiff]);

  const onboardingActions =
    mode === "onboarding" && !readOnly ? (
      <div className="flex flex-wrap items-center gap-2">
        {history.length > 0 ? (
          <Button
            disabled={busy || onboardingOutcome !== null}
            data-testid="chat-settings-undo"
            onClick={handleUndo}
          >
            撤销
          </Button>
        ) : null}
        <Button
          disabled={busy || onboardingOutcome !== null}
          data-testid="appearance-onboarding-keep-current"
          onClick={() => handleOnboardingDecision("kept_current")}
        >
          保持现状
        </Button>
        <Button
          disabled={busy || onboardingOutcome !== null}
          data-testid="appearance-onboarding-skip"
          onClick={() => handleOnboardingDecision("skipped")}
        >
          跳过
        </Button>
        <Button
          type="primary"
          loading={busy}
          disabled={busy || !hasDiff || onboardingOutcome !== null}
          data-testid="chat-settings-confirm-apply"
          onClick={handleConfirmApply}
        >
          确认应用
        </Button>
      </div>
    ) : undefined;

  const isStepFinalized = mode === "onboarding" && onboardingOutcome !== null;

  return (
    <ChatSettingsCard
      cardId={cardId}
      targetId={targetId}
      title={title}
      status={cardStatus}
      readOnly={readOnly}
      icon={<Palette size={18} strokeWidth={2} />}
      helpSlot={
        <SettingsHelpButton
          topicId="help.appearance"
          title="外观预览与确认说明"
          content="在此卡片中手动调整或授权 AI 调整草稿均仅更新内存态预览，不会写入本地存储或服务端配置。确认满意后点击「确认应用」才会保存。"
          ariaLabel="查看外观卡片帮助"
        />
      }
      diffSummary={diffSummary}
      readOnlySummary={
        readOnlySummary ? <p className="m-0 text-[13px]">{readOnlySummary}</p> : undefined
      }
      error={error}
      busy={busy}
      defaultCollapsed={defaultCollapsed}
      collapsed={collapsed}
      onCollapsedChange={onCollapsedChange}
      actions={onboardingActions}
      onRequestAiEdit={
        canRequestAiEdit && !isStepFinalized ? handleOpenScopeConfirm : undefined
      }
      onUndo={mode === "chat" ? handleUndo : undefined}
      canUndo={history.length > 0}
      onCancel={mode === "chat" ? handleCancel : undefined}
      onConfirmApply={mode === "chat" ? handleConfirmApply : undefined}
      canConfirmApply={hasDiff}
      testId="appearance-settings-card"
    >
      {scopeConfirmOpen && canRequestAiEdit && !isStepFinalized ? (
        <div
          data-testid="appearance-grant-scope-confirm"
          className="mb-2 flex flex-col gap-2 rounded-xl border p-3 text-[12.5px]"
          style={{
            borderColor: "var(--ds-accent-border, #a3c7fa)",
            background: "var(--ds-accent-bg, #eaf1ff)",
          }}
        >
          <span className="font-medium" style={{ color: "var(--text-primary)" }}>
            确认允许 AI 临时调整的草稿范围（不会自动保存）：
          </span>
          <Checkbox.Group
            value={selectedFields}
            onChange={(values) =>
              setSelectedFields(values as AppearanceEditableField[])
            }
          >
            <div className="flex flex-wrap gap-4">
              {APPEARANCE_ALLOWED_FIELDS.map((field) => (
                <Checkbox key={field} value={field}>
                  {APPEARANCE_FIELD_LABELS[field]}
                </Checkbox>
              ))}
            </div>
          </Checkbox.Group>
          <div className="flex items-center gap-2 pt-1">
            <Button
              type="primary"
              size="small"
              loading={busy}
              data-testid="appearance-grant-confirm"
              onClick={() => void handleIssueGrant()}
            >
              授权并开始协助
            </Button>
            <Button
              size="small"
              disabled={busy}
              data-testid="appearance-grant-cancel"
              onClick={() => setScopeConfirmOpen(false)}
            >
              暂不授权
            </Button>
          </div>
        </div>
      ) : null}

      {mode === "onboarding" && onboardingOutcome ? (
        <p
          role="status"
          data-testid="appearance-onboarding-outcome"
          className="m-0 rounded-lg border px-3 py-2 text-[12.5px]"
          style={{
            borderColor: "var(--ds-border-subtle, #e3e8f1)",
            background: "var(--ds-surface-sunken, #f5f7fb)",
            color: "var(--text-secondary)",
          }}
        >
          {onboardingOutcome === "saved"
            ? "已保存你的外观设置。"
            : onboardingOutcome === "kept_current"
              ? "已保持当前外观设置。"
              : "已跳过外观设置，保留原配置。"}
        </p>
      ) : null}

      <AppearanceControl
        layout="compact"
        value={draft}
        savedValue={savedValue}
        draftDiff={diff}
        readOnly={readOnly || isStepFinalized}
        disabled={busy}
        onChange={handleManualDraftChange}
      />
    </ChatSettingsCard>
  );
});
